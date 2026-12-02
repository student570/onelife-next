"""Pure-stdlib Cloudflare R2 / S3 backup client (AWS4-HMAC-SHA256) & online SQLite snapshot."""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import hmac
import http.client
import json
import math
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, cast

_CHUNK_BYTES: int = 65536
_MAX_RESPONSE_BYTES: int = 16 * 1024 * 1024
_MAX_LIST_PAGES: int = 1000
_MAX_RETRIES: int = 4
_RETRY_BASE_DELAY_SEC: float = 0.2
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})
_BACKUP_FILENAME_RE = re.compile(r"^world_\d{8}T\d{6}Z\.sqlite\.gz$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class R2Config:
    """Configuration for Cloudflare R2 (S3-compatible) backup storage."""

    endpoint_url: str
    bucket: str
    access_key_id: str
    secret_access_key: str = field(repr=False)
    region: str = "auto"
    prefix: str = "backups/"
    timeout_sec: float = 60.0
    allow_insecure_http: bool = False

    def __post_init__(self) -> None:
        if (
            not self.bucket
            or "/" in self.bucket
            or ".." in self.bucket
            or "?" in self.bucket
            or "#" in self.bucket
            or any(c.isspace() for c in self.bucket)
            or _CONTROL_CHARS_RE.search(self.bucket) is not None
        ):
            raise ValueError(f"Invalid R2 bucket name: {self.bucket!r}")
        if not self.access_key_id or _CONTROL_CHARS_RE.search(self.access_key_id) is not None:
            raise ValueError("Invalid R2 access_key_id")
        if (
            not self.secret_access_key
            or _CONTROL_CHARS_RE.search(self.secret_access_key) is not None
        ):
            raise ValueError("Invalid R2 secret_access_key")
        if (
            not self.region
            or any(c.isspace() for c in self.region)
            or _CONTROL_CHARS_RE.search(self.region) is not None
        ):
            raise ValueError(f"Invalid R2 region: {self.region!r}")
        if isinstance(self.timeout_sec, bool) or not (
            math.isfinite(self.timeout_sec) and self.timeout_sec > 0.0
        ):
            raise ValueError(f"Invalid R2 timeout_sec: {self.timeout_sec!r}")
        parsed = urllib.parse.urlparse(self.endpoint_url)
        scheme = parsed.scheme.lower()
        hostname = (parsed.hostname or "").lower()
        if not hostname:
            raise ValueError(f"Invalid R2 endpoint_url (missing host): {self.endpoint_url!r}")
        if scheme == "https":
            return
        if scheme == "http" and self.allow_insecure_http and hostname in _LOOPBACK_HOSTS:
            return
        raise ValueError(
            f"R2 endpoint_url {self.endpoint_url!r} must use https:// "
            "(http:// is only permitted for loopback hosts with allow_insecure_http=True)"
        )

    @classmethod
    def from_env(cls) -> R2Config:
        """Build R2Config from standard R2_* environment variables."""
        allow_raw = os.environ.get("R2_ALLOW_INSECURE_HTTP", "").strip().lower()
        return cls(
            endpoint_url=os.environ.get("R2_ENDPOINT_URL", "").strip(),
            bucket=os.environ.get("R2_BUCKET", "").strip(),
            access_key_id=os.environ.get("R2_ACCESS_KEY_ID", "").strip(),
            secret_access_key=os.environ.get("R2_SECRET_ACCESS_KEY", "").strip(),
            region=os.environ.get("R2_REGION", "auto").strip() or "auto",
            prefix=os.environ.get("R2_PREFIX", "backups/"),
            timeout_sec=float(os.environ.get("R2_TIMEOUT_SEC", "60.0")),
            allow_insecure_http=allow_raw in ("1", "true", "yes"),
        )


@dataclass(frozen=True)
class R2ObjectInfo:
    """Metadata for a stored R2 backup object."""

    key: str
    size: int
    last_modified: str


def _sha256_file(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    total = 0
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK_BYTES):
            h.update(chunk)
            total += len(chunk)
    return h.hexdigest(), total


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


def _is_retryable_http_error(exc: urllib.error.HTTPError) -> bool:
    return exc.code == 429 or 500 <= exc.code < 600


def _to_utc(now_utc: dt.datetime | None) -> dt.datetime:
    if now_utc is None:
        return dt.datetime.now(dt.UTC)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=dt.UTC)
    return now_utc.astimezone(dt.UTC)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Disable HTTP 3xx redirects so AWS4 Authorization headers are never leaked."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"HTTP redirect ({code}) disabled for R2 requests",
            headers,
            fp,
        )


def create_online_sqlite_snapshot(db_path: Path, dest_path: Path) -> tuple[Path, str, int]:
    """Create a consistent point-in-time SQLite snapshot using stepped Connection.backup()."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    quoted_path = urllib.parse.quote(db_path.resolve().as_posix(), safe="/")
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
        quoted = urllib.parse.quote(tmp_path.resolve().as_posix(), safe="/")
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


def _normalized_host_header(parsed: urllib.parse.ParseResult) -> str:
    hostname = parsed.hostname or ""
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    port = parsed.port
    if port is None:
        return hostname
    if (parsed.scheme == "https" and port == 443) or (parsed.scheme == "http" and port == 80):
        return hostname
    return f"{hostname}:{port}"


def _hmac_sha256(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _signing_key(secret: str, date_stamp: str, region: str, service: str) -> bytes:
    k_date = _hmac_sha256(("AWS4" + secret).encode("utf-8"), date_stamp)
    k_region = hmac.new(k_date, region.encode("utf-8"), hashlib.sha256).digest()
    k_service = hmac.new(k_region, service.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(k_service, b"aws4_request", hashlib.sha256).digest()


def sign_aws4_request(
    *,
    method: str,
    url: str,
    payload: bytes,
    access_key_id: str,
    secret_access_key: str,
    region: str = "auto",
    service: str = "s3",
    now_utc: dt.datetime | None = None,
    extra_headers: dict[str, str] | None = None,
    payload_sha256_hex: str | None = None,
) -> dict[str, str]:
    """Build AWS4-HMAC-SHA256 signed HTTP headers for an S3/R2 request."""
    parsed = urllib.parse.urlparse(url)
    t = _to_utc(now_utc)
    amz_date = t.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = t.strftime("%Y%m%d")
    payload_hash = (
        payload_sha256_hex
        if payload_sha256_hex is not None
        else hashlib.sha256(payload).hexdigest()
    )

    headers: dict[str, str] = {
        "host": _normalized_host_header(parsed),
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    if extra_headers:
        for k, v in extra_headers.items():
            if _CONTROL_CHARS_RE.search(k) is not None or _CONTROL_CHARS_RE.search(v) is not None:
                raise ValueError(f"Header {k!r} contains forbidden control characters")
            norm_k = k.strip().lower()
            if not norm_k or ":" in norm_k or any(c.isspace() for c in norm_k):
                raise ValueError(f"Invalid HTTP header name: {k!r}")
            headers[norm_k] = re.sub(r"[ \t]+", " ", v.strip())

    decoded_path = urllib.parse.unquote(parsed.path or "/")
    canonical_uri = urllib.parse.quote(decoded_path, safe="/-_.~")
    query_pairs: list[tuple[str, str]] = []
    if parsed.query:
        for raw_pair in parsed.query.split("&"):
            if not raw_pair:
                continue
            if "=" in raw_pair:
                raw_k, raw_v = raw_pair.split("=", 1)
            else:
                raw_k, raw_v = raw_pair, ""
            query_pairs.append((urllib.parse.unquote(raw_k), urllib.parse.unquote(raw_v)))
    encoded_pairs = sorted(
        (urllib.parse.quote(k, safe="-_.~"), urllib.parse.quote(v, safe="-_.~"))
        for k, v in query_pairs
    )
    canonical_qs = "&".join(f"{k}={v}" for k, v in encoded_pairs)
    signed_keys = sorted(headers.keys())
    canonical_headers = "".join(f"{k}:{headers[k]}\n" for k in signed_keys)
    signed_headers = ";".join(signed_keys)

    canonical_request = "\n".join(
        [
            method.upper(),
            canonical_uri,
            canonical_qs,
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )
    credential_scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    sig_key = _signing_key(secret_access_key, date_stamp, region, service)
    signature = hmac.new(sig_key, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    headers["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key_id}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return headers


class R2BackupClient:
    """S3-compatible R2 backup client using only Python stdlib urllib + AWS4 SigV4."""

    def __init__(self, config: R2Config) -> None:
        self._cfg = config
        self._base = config.endpoint_url.rstrip("/")
        self._opener = urllib.request.build_opener(_NoRedirectHandler)

    @property
    def config(self) -> R2Config:
        return self._cfg

    def _object_url(self, key: str) -> str:
        clean_key = key.lstrip("/")
        return f"{self._base}/{self._cfg.bucket}/{urllib.parse.quote(clean_key, safe='/-_.~')}"

    def _send(
        self,
        method: str,
        url: str,
        payload: bytes = b"",
        *,
        extra_headers: dict[str, str] | None = None,
        max_response_bytes: int = _MAX_RESPONSE_BYTES,
    ) -> bytes:
        for attempt in range(_MAX_RETRIES):
            hdrs = sign_aws4_request(
                method=method,
                url=url,
                payload=payload,
                access_key_id=self._cfg.access_key_id,
                secret_access_key=self._cfg.secret_access_key,
                region=self._cfg.region,
                extra_headers=extra_headers,
            )
            req = urllib.request.Request(  # noqa: S310
                url, data=payload if method == "PUT" else None, method=method
            )
            for k, v in hdrs.items():
                req.add_header(k, v)
            try:
                with self._opener.open(req, timeout=self._cfg.timeout_sec) as resp:
                    data = bytes(resp.read(max_response_bytes + 1))
                    if len(data) > max_response_bytes:
                        raise ValueError(
                            f"R2 response exceeded maximum size of {max_response_bytes} bytes"
                        )
                    return data
            except urllib.error.HTTPError as exc:
                if _is_retryable_http_error(exc) and attempt + 1 < _MAX_RETRIES:
                    exc.close()
                    time.sleep(_RETRY_BASE_DELAY_SEC * (2**attempt))
                    continue
                raise
            except (urllib.error.URLError, TimeoutError, OSError):
                if attempt + 1 < _MAX_RETRIES:
                    time.sleep(_RETRY_BASE_DELAY_SEC * (2**attempt))
                    continue
                raise
        raise RuntimeError("R2 _send exhausted retries")

    def put_object(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> None:
        self._send(
            "PUT",
            self._object_url(key),
            data,
            extra_headers={"content-type": content_type},
        )

    def put_file(
        self,
        key: str,
        file_path: Path,
        *,
        content_type: str = "application/octet-stream",
    ) -> None:
        """Upload a file using streaming SHA-256 pre-hash + file handle body with retry."""
        sha_hex, size_bytes = _sha256_file(file_path)
        url = self._object_url(key)
        for attempt in range(_MAX_RETRIES):
            hdrs = sign_aws4_request(
                method="PUT",
                url=url,
                payload=b"",
                payload_sha256_hex=sha_hex,
                access_key_id=self._cfg.access_key_id,
                secret_access_key=self._cfg.secret_access_key,
                region=self._cfg.region,
                extra_headers={"content-type": content_type, "content-length": str(size_bytes)},
            )
            try:
                with file_path.open("rb") as fh:
                    req = urllib.request.Request(url, data=fh, method="PUT")  # noqa: S310
                    for k, v in hdrs.items():
                        req.add_header(k, v)
                    with self._opener.open(req, timeout=self._cfg.timeout_sec) as resp:
                        resp.read(_MAX_RESPONSE_BYTES)
                return
            except urllib.error.HTTPError as exc:
                if _is_retryable_http_error(exc) and attempt + 1 < _MAX_RETRIES:
                    exc.close()
                    time.sleep(_RETRY_BASE_DELAY_SEC * (2**attempt))
                    continue
                raise
            except (urllib.error.URLError, TimeoutError, OSError):
                if attempt + 1 < _MAX_RETRIES:
                    time.sleep(_RETRY_BASE_DELAY_SEC * (2**attempt))
                    continue
                raise

    def list_objects(self, prefix: str | None = None) -> list[R2ObjectInfo]:
        pref = self._cfg.prefix if prefix is None else prefix
        out: list[R2ObjectInfo] = []
        token: str | None = None
        seen_tokens: set[str] = set()
        for _page in range(_MAX_LIST_PAGES):
            params: dict[str, str] = {"list-type": "2", "prefix": pref}
            if token is not None:
                params["continuation-token"] = token
            qs = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
            url = f"{self._base}/{self._cfg.bucket}?{qs}"
            raw_xml = self._send("GET", url, max_response_bytes=_MAX_RESPONSE_BYTES)
            root = ET.fromstring(raw_xml)  # noqa: S314
            is_truncated = False
            next_token: str | None = None
            for elem in root:
                tag = elem.tag.rsplit("}", 1)[-1]
                if tag == "IsTruncated" and elem.text:
                    is_truncated = elem.text.strip().lower() == "true"
                elif tag == "NextContinuationToken" and elem.text:
                    next_token = elem.text.strip()
                elif tag == "Contents":
                    key_txt, size_val, lm_txt = "", 0, ""
                    for child in elem:
                        ctag = child.tag.rsplit("}", 1)[-1]
                        if ctag == "Key" and child.text:
                            key_txt = child.text
                        elif ctag == "Size" and child.text:
                            size_val = int(child.text)
                        elif ctag == "LastModified" and child.text:
                            lm_txt = child.text
                    if key_txt:
                        out.append(R2ObjectInfo(key=key_txt, size=size_val, last_modified=lm_txt))
            if not is_truncated:
                return out
            if not next_token:
                raise RuntimeError("R2 list_objects truncated without NextContinuationToken")
            if next_token == token or next_token in seen_tokens:
                raise RuntimeError("R2 list_objects pagination loop detected (duplicate token)")
            seen_tokens.add(next_token)
            token = next_token
        raise RuntimeError(f"R2 list_objects exceeded maximum page limit ({_MAX_LIST_PAGES})")

    def delete_object(self, key: str) -> None:
        self._send("DELETE", self._object_url(key))

    def prune_backups(self, *, prefix: str | None = None, keep_latest: int = 7) -> list[str]:
        if keep_latest < 1:
            raise ValueError(f"keep_latest must be >= 1, got {keep_latest}")
        items = [
            obj
            for obj in self.list_objects(prefix)
            if _BACKUP_FILENAME_RE.match(obj.key.rsplit("/", 1)[-1])
        ]
        items.sort(key=lambda o: o.key, reverse=True)
        deleted: list[str] = []
        for stale in items[keep_latest:]:
            self.delete_object(stale.key)
            deleted.append(stale.key)
            sha_key = f"{stale.key}.sha256"
            try:
                self.delete_object(sha_key)
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    raise
                exc.close()
        return deleted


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
        retained.sort(key=lambda o: o.key, reverse=True)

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

    access_key_id = os.environ.get("R2_ACCESS_KEY_ID") or str(cfg.get("access_key_id", ""))
    secret_access_key = os.environ.get("R2_SECRET_ACCESS_KEY") or str(
        cfg.get("secret_access_key", "")
    )
    if not access_key_id or not secret_access_key:
        raise ValueError("R2 credentials missing (set R2_ACCESS_KEY_ID/R2_SECRET_ACCESS_KEY)")

    raw_allow_insecure = cfg.get("allow_insecure_http", False)
    if not isinstance(raw_allow_insecure, bool):
        raise ValueError("allow_insecure_http must be a boolean")

    endpoint_url = os.environ.get("R2_ENDPOINT_URL") or str(cfg.get("endpoint_url", ""))
    bucket = os.environ.get("R2_BUCKET") or str(cfg.get("bucket", ""))
    region = os.environ.get("R2_REGION") or str(cfg.get("region", "auto"))
    prefix = os.environ.get("R2_PREFIX") or str(cfg.get("prefix", "backups/"))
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
