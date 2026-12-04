"""Pure-stdlib Cloudflare R2 / S3 backup client (AWS4-HMAC-SHA256) & online SQLite snapshot."""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import urllib.parse
from pathlib import Path
from typing import cast

from onelife_server.persistence.r2_s3_client import (
    _BACKUP_FILENAME_RE as _BACKUP_FILENAME_RE,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.r2_s3_client import (
    _CHUNK_BYTES as _CHUNK_BYTES,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.r2_s3_client import (
    _CONTROL_CHARS_RE as _CONTROL_CHARS_RE,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.r2_s3_client import (
    _LOOPBACK_HOSTS as _LOOPBACK_HOSTS,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.r2_s3_client import (
    _MAX_LIST_PAGES as _MAX_LIST_PAGES,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.r2_s3_client import (
    _MAX_RESPONSE_BYTES as _MAX_RESPONSE_BYTES,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.r2_s3_client import (
    _MAX_RETRIES as _MAX_RETRIES,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.r2_s3_client import (
    _RETRY_BASE_DELAY_SEC as _RETRY_BASE_DELAY_SEC,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.r2_s3_client import (
    R2BackupClient as R2BackupClient,
)
from onelife_server.persistence.r2_s3_client import (
    R2Config as R2Config,
)
from onelife_server.persistence.r2_s3_client import (
    R2ObjectInfo as R2ObjectInfo,
)
from onelife_server.persistence.r2_s3_client import (
    _NoRedirectHandler as _NoRedirectHandler,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.r2_s3_client import (
    sha256_file as _sha256_file,
)
from onelife_server.persistence.r2_s3_client import (
    sign_aws4_request as sign_aws4_request,
)
from onelife_server.persistence.r2_s3_client import (
    to_utc as _to_utc,
)


def _fsync_dir(dir_path: Path) -> None:
    if os.name != "posix":
        return
    try:
        dir_fd = os.open(str(dir_path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def _write_json_atomic(path: Path, doc: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(doc, indent=2).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
        _fsync_dir(path.parent)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def create_online_sqlite_snapshot(db_path: Path, dest_path: Path) -> tuple[Path, str, int]:
    """Create a consistent point-in-time SQLite snapshot using stepped Connection.backup()."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    quoted_path = urllib.parse.quote(db_path.resolve().as_posix(), safe="/:")
    src_uri = f"file:{quoted_path}?mode=ro"
    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    ok = False
    try:
        src_conn = sqlite3.connect(src_uri, uri=True, timeout=10.0)
        dst_conn = sqlite3.connect(dest_path)
        src_conn.backup(dst_conn, pages=256, sleep=0.02)
        row = dst_conn.execute("PRAGMA quick_check;").fetchone()
        if row is None or row[0] != "ok":
            raise RuntimeError(f"SQLite snapshot quick_check failed: {row!r}")
        ok = True
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()
        if not ok:
            dest_path.unlink(missing_ok=True)

    digest, size_bytes = _sha256_file(dest_path)
    return dest_path, digest, size_bytes


def restore_and_verify_backup(
    gz_path: Path,
    dest_sqlite_path: Path,
    *,
    expected_gz_sha256: str | None = None,
    expected_raw_sha256: str | None = None,
) -> tuple[Path, str, str]:
    """Verify SHA-256, decompress gzipped SQLite backup, run quick_check, and atomically restore."""
    actual_gz_sha, _ = _sha256_file(gz_path)
    if expected_gz_sha256 is not None and not hmac.compare_digest(
        actual_gz_sha.lower(), expected_gz_sha256.strip().lower()
    ):
        raise ValueError(
            f"Backup gzip SHA-256 mismatch: expected {expected_gz_sha256}, got {actual_gz_sha}"
        )

    dest_sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(dest_sqlite_path.parent),
        prefix=f".{dest_sqlite_path.name}.",
        suffix=".restore.tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        h = hashlib.sha256()
        with os.fdopen(fd, "wb") as out_fh, gzip.GzipFile(gz_path, mode="rb") as gz_fh:
            while chunk := gz_fh.read(_CHUNK_BYTES):
                h.update(chunk)
                out_fh.write(chunk)
            out_fh.flush()
            os.fsync(out_fh.fileno())
        actual_raw_sha = h.hexdigest()
        if expected_raw_sha256 is not None and not hmac.compare_digest(
            actual_raw_sha.lower(), expected_raw_sha256.strip().lower()
        ):
            raise ValueError(
                f"Backup raw SQLite SHA-256 mismatch: expected {expected_raw_sha256}, "
                f"got {actual_raw_sha}"
            )
        quoted = urllib.parse.quote(tmp_path.resolve().as_posix(), safe="/:")
        conn = sqlite3.connect(f"file:{quoted}?mode=ro", uri=True, timeout=10.0)
        try:
            row = conn.execute("PRAGMA quick_check;").fetchone()
            if row is None or row[0] != "ok":
                raise RuntimeError(f"Restored SQLite quick_check failed: {row!r}")
        finally:
            conn.close()
        os.replace(tmp_path, dest_sqlite_path)
        for suffix in ("-wal", "-shm"):
            Path(f"{dest_sqlite_path}{suffix}").unlink(missing_ok=True)
        _fsync_dir(dest_sqlite_path.parent)
        return dest_sqlite_path, actual_gz_sha, actual_raw_sha
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def run_r2_backup(
    *,
    db_path: Path,
    client: R2BackupClient,
    status_path: Path,
    prefix: str | None = None,
    keep_latest: int = 7,
    now_utc: dt.datetime | None = None,
) -> dict[str, object]:
    """Execute online SQLite snapshot -> streaming gzip -> sha256 -> R2 -> prune -> status JSON."""
    if keep_latest < 1:
        raise ValueError(f"keep_latest must be >= 1, got {keep_latest}")
    t = _to_utc(now_utc)
    ts_ms = int(t.timestamp() * 1000)
    stamp = t.strftime("%Y%m%dT%H%M%SZ")
    eff_prefix = client.config.prefix if prefix is None else prefix
    clean_prefix = eff_prefix.rstrip("/") + "/" if eff_prefix else ""

    try:
        with tempfile.TemporaryDirectory() as td:
            snap_path = Path(td) / f"world_{stamp}.sqlite"
            gz_path = Path(td) / f"world_{stamp}.sqlite.gz"
            _, raw_sha, _ = create_online_sqlite_snapshot(db_path, snap_path)
            with (
                snap_path.open("rb") as src_f,
                gzip.GzipFile(gz_path, mode="wb", mtime=0) as gz_f,
            ):
                shutil.copyfileobj(src_f, gz_f, length=_CHUNK_BYTES)
            gz_sha, gz_size = _sha256_file(gz_path)

            key = f"{clean_prefix}world_{stamp}.sqlite.gz"
            sha_body = f"{gz_sha}  {Path(key).name}\nraw_sqlite_sha256={raw_sha}\n".encode()
            client.put_file(key, gz_path, content_type="application/gzip")
            client.put_object(f"{key}.sha256", sha_body, content_type="text/plain; charset=utf-8")

        pruned = client.prune_backups(prefix=clean_prefix, keep_latest=keep_latest)
        retained = [
            o
            for o in client.list_objects(clean_prefix)
            if _BACKUP_FILENAME_RE.match(o.key.rsplit("/", 1)[-1])
        ]
        retained.sort(key=lambda o: (o.key.rsplit("/", 1)[-1], o.key), reverse=True)

        status_doc: dict[str, object] = {
            "status": "ok",
            "lastBackupTsMs": ts_ms,
            "latestKey": key,
            "sha256": gz_sha,
            "rawSqliteSha256": raw_sha,
            "sizeBytes": gz_size,
            "retainedCount": len(retained),
            "prunedKeys": pruned,
            "backups": [
                {"key": o.key, "size": o.size, "lastModified": o.last_modified} for o in retained
            ],
        }
        _write_json_atomic(status_path, status_doc)
        return status_doc
    except BaseException as exc:
        err_doc: dict[str, object] = {
            "status": "error",
            "lastBackupTsMs": ts_ms,
            "error": f"{type(exc).__name__}: {exc}",
        }
        try:
            _write_json_atomic(status_path, err_doc)
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    """Lightweight CLI entrypoint for scheduled R2 backups."""
    parser = argparse.ArgumentParser(description="Run online SQLite backup to Cloudflare R2")
    parser.add_argument("--config", type=Path, required=True, help="JSON config file path")
    args = parser.parse_args(argv)

    try:
        st = args.config.stat()
        if os.name == "posix" and (st.st_mode & 0o077) != 0:
            print(
                f"warning: backup config {args.config} has overly permissive mode "
                f"{oct(st.st_mode & 0o777)}; recommend 0o600",
                file=sys.stderr,
            )
    except OSError:
        pass

    raw_cfg: object = json.loads(args.config.read_text(encoding="utf-8"))
    if not isinstance(raw_cfg, dict):
        raise ValueError("Backup config must be a JSON object")
    cfg = {str(k): v for k, v in cast(dict[object, object], raw_cfg).items()}

    access_key_id = str(cfg.get("access_key_id", "")).strip()
    secret_access_key = str(cfg.get("secret_access_key", "")).strip()
    if not access_key_id or not secret_access_key:
        raise ValueError(
            "R2 credentials missing in --config JSON (access_key_id/secret_access_key)"
        )

    raw_allow_insecure = cfg.get("allow_insecure_http", False)
    if not isinstance(raw_allow_insecure, bool):
        raise ValueError("allow_insecure_http must be a boolean")

    endpoint_url = str(cfg.get("endpoint_url", "")).strip()
    bucket = str(cfg.get("bucket", "")).strip()
    region = str(cfg.get("region", "auto")).strip() or "auto"
    prefix = str(cfg.get("prefix", "backups/"))
    r2 = R2BackupClient(
        R2Config(
            endpoint_url=endpoint_url,
            bucket=bucket,
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            region=region,
            prefix=prefix,
            timeout_sec=float(str(cfg.get("timeout_sec", 60.0))),
            allow_insecure_http=raw_allow_insecure,
        )
    )
    run_r2_backup(
        db_path=Path(str(cfg["db_path"])),
        client=r2,
        status_path=Path(str(cfg["status_path"])),
        keep_latest=int(str(cfg.get("keep_latest", 7))),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
