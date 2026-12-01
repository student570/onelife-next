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
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import cast

_CHUNK_BYTES: int = 65536


@dataclass(frozen=True)
class R2Config:
    """Configuration for Cloudflare R2 (S3-compatible) backup storage."""

    endpoint_url: str
    bucket: str
    access_key_id: str
    secret_access_key: str
    region: str = "auto"
    prefix: str = "backups/"
    timeout_sec: float = 60.0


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


def create_online_sqlite_snapshot(db_path: Path, dest_path: Path) -> tuple[Path, str, int]:
    """Create a consistent point-in-time SQLite snapshot using stepped Connection.backup()."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    quoted_path = urllib.parse.quote(db_path.resolve().as_posix(), safe="/")
    src_uri = f"file:{quoted_path}?mode=ro"
    src_conn = sqlite3.connect(src_uri, uri=True, timeout=10.0)
    dst_conn = sqlite3.connect(dest_path)
    try:
        src_conn.backup(dst_conn, pages=256, sleep=0.02)
        row = dst_conn.execute("PRAGMA quick_check;").fetchone()
        if row is None or row[0] != "ok":
            raise RuntimeError(f"SQLite snapshot quick_check failed: {row!r}")
    finally:
        dst_conn.close()
        src_conn.close()

    digest, size_bytes = _sha256_file(dest_path)
    return dest_path, digest, size_bytes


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
    t = now_utc or dt.datetime.now(dt.UTC)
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
            headers[k.lower()] = v.strip()

    decoded_path = urllib.parse.unquote(parsed.path or "/")
    canonical_uri = urllib.parse.quote(decoded_path, safe="/-_.~")
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    query_pairs.sort(key=lambda kv: (kv[0], kv[1]))
    canonical_qs = "&".join(
        f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(v, safe='-_.~')}"
        for k, v in query_pairs
    )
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
    ) -> bytes:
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
        with urllib.request.urlopen(req, timeout=self._cfg.timeout_sec) as resp:  # noqa: S310
            return bytes(resp.read())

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
        """Upload a file using streaming SHA-256 pre-hash + file handle body."""
        sha_hex, size_bytes = _sha256_file(file_path)
        url = self._object_url(key)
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
        with file_path.open("rb") as fh:
            req = urllib.request.Request(url, data=fh, method="PUT")  # noqa: S310
            for k, v in hdrs.items():
                req.add_header(k, v)
            with urllib.request.urlopen(req, timeout=self._cfg.timeout_sec) as resp:  # noqa: S310
                resp.read()

    def list_objects(self, prefix: str | None = None) -> list[R2ObjectInfo]:
        pref = self._cfg.prefix if prefix is None else prefix
        out: list[R2ObjectInfo] = []
        token: str | None = None
        while True:
            params: dict[str, str] = {"list-type": "2", "prefix": pref}
            if token is not None:
                params["continuation-token"] = token
            qs = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
            url = f"{self._base}/{self._cfg.bucket}?{qs}"
            raw_xml = self._send("GET", url)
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
            if not is_truncated or not next_token:
                break
            token = next_token
        return out

    def delete_object(self, key: str) -> None:
        self._send("DELETE", self._object_url(key))

    def prune_backups(self, *, prefix: str | None = None, keep_latest: int = 7) -> list[str]:
        items = [obj for obj in self.list_objects(prefix) if not obj.key.endswith(".sha256")]
        items.sort(key=lambda o: o.key, reverse=True)
        deleted: list[str] = []
        for stale in items[max(1, keep_latest) :]:
            self.delete_object(stale.key)
            deleted.append(stale.key)
            sha_key = f"{stale.key}.sha256"
            try:
                self.delete_object(sha_key)
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    raise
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
    t = now_utc or dt.datetime.now(dt.UTC)
    ts_ms = int(t.timestamp() * 1000)
    stamp = t.strftime("%Y%m%dT%H%M%SZ")
    eff_prefix = client.config.prefix if prefix is None else prefix
    clean_prefix = eff_prefix.rstrip("/") + "/" if eff_prefix else ""

    with tempfile.TemporaryDirectory() as td:
        snap_path = Path(td) / f"world_{stamp}.sqlite"
        gz_path = Path(td) / f"world_{stamp}.sqlite.gz"
        _, raw_sha, _ = create_online_sqlite_snapshot(db_path, snap_path)
        with snap_path.open("rb") as src_f, gzip.GzipFile(gz_path, mode="wb", mtime=0) as gz_f:
            shutil.copyfileobj(src_f, gz_f, length=_CHUNK_BYTES)
        gz_sha, gz_size = _sha256_file(gz_path)

        key = f"{clean_prefix}world_{stamp}.sqlite.gz"
        sha_body = f"{gz_sha}  {Path(key).name}\nraw_sqlite_sha256={raw_sha}\n".encode()
        client.put_file(key, gz_path, content_type="application/gzip")
        client.put_object(f"{key}.sha256", sha_body, content_type="text/plain; charset=utf-8")

    pruned = client.prune_backups(prefix=clean_prefix, keep_latest=keep_latest)
    retained = [o for o in client.list_objects(clean_prefix) if not o.key.endswith(".sha256")]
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
    status_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_status = status_path.with_suffix(".json.tmp")
    tmp_status.write_text(json.dumps(status_doc, indent=2), encoding="utf-8")
    os.replace(tmp_status, status_path)
    return status_doc


def main(argv: list[str] | None = None) -> int:
    """Lightweight CLI entrypoint for scheduled R2 backups."""
    parser = argparse.ArgumentParser(description="Run online SQLite backup to Cloudflare R2")
    parser.add_argument("--config", type=Path, required=True, help="JSON config file path")
    args = parser.parse_args(argv)
    raw_cfg: object = json.loads(args.config.read_text(encoding="utf-8"))
    if not isinstance(raw_cfg, dict):
        raise ValueError("Backup config must be a JSON object")
    cfg = {str(k): v for k, v in cast(dict[object, object], raw_cfg).items()}
    r2 = R2BackupClient(
        R2Config(
            endpoint_url=str(cfg["endpoint_url"]),
            bucket=str(cfg["bucket"]),
            access_key_id=str(cfg["access_key_id"]),
            secret_access_key=str(cfg["secret_access_key"]),
            region=str(cfg.get("region", "auto")),
            prefix=str(cfg.get("prefix", "backups/")),
            timeout_sec=float(str(cfg.get("timeout_sec", 60.0))),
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
