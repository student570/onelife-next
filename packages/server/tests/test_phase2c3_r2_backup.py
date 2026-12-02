"""Phase 2C-3.5 tests: Independent SigV4 KAT, paginated Mock S3, error paths & CLI."""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import hmac
import http.server
import json
import sqlite3
import threading
import urllib.error
import urllib.parse
from pathlib import Path
from xml.sax.saxutils import escape

import msgspec
import pytest
from onelife_portal.db_readonly import ReadOnlyPortalDB
from onelife_server.persistence.r2_backup import (
    R2BackupClient,
    R2Config,
    run_r2_backup,
    sign_aws4_request,
)
from onelife_server.persistence.r2_backup import (
    main as r2_cli_main,
)
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker


def test_sigv4_independent_kat_vector() -> None:
    """Verify SigV4 against an independently precomputed KAT constant (no self-signing)."""
    hdrs = sign_aws4_request(
        method="GET",
        url=(
            "https://r2.example.com:443/my-bucket/folder%20name/file+1.sqlite.gz"
            "?list-type=2&prefix=backups%2F"
        ),
        payload=b"",
        access_key_id="AKIAIOSFODNN7EXAMPLE",
        secret_access_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",  # noqa: S106
        region="auto",
        now_utc=dt.datetime(2026, 11, 29, 12, 34, 56, tzinfo=dt.UTC),
    )
    assert hdrs["host"] == "r2.example.com"
    expected_auth = (
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20261129/auto/s3/aws4_request, "
        "SignedHeaders=host;x-amz-content-sha256;x-amz-date, "
        "Signature=aae37d3efbafc41e97046eb411ac95bb473d40d3305573cf35e5cde656030325"
    )
    assert hdrs["authorization"] == expected_auth


class _MockS3State:
    def __init__(self, access_key: str, secret_key: str, bucket: str, max_keys: int = 2) -> None:
        self.access_key = access_key
        self.secret_key = secret_key
        self.bucket = bucket
        self.max_keys = max_keys
        self.objects: dict[str, bytes] = {}
        self.last_modified: dict[str, str] = {}
        self.sig_checks = 0
        self.fail_put_with_500 = False


def _start_mock_s3(state: _MockS3State) -> tuple[http.server.ThreadingHTTPServer, int]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def _verify_sigv4(self, method: str, payload: bytes) -> bool:
            auth = self.headers.get("Authorization", "")
            amz_date = self.headers.get("x-amz-date", "")
            content_sha = self.headers.get("x-amz-content-sha256", "")
            if not auth.startswith("AWS4-HMAC-SHA256 ") or not amz_date:
                return False
            if content_sha != hashlib.sha256(payload).hexdigest():
                return False
            parsed_dt = dt.datetime.strptime(amz_date, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.UTC)
            url = f"http://{self.headers.get('Host', '127.0.0.1')}{self.path}"
            extra: dict[str, str] = {}
            if "Content-Type" in self.headers:
                extra["content-type"] = self.headers["Content-Type"]
            if "content-length" in auth and "Content-Length" in self.headers:
                extra["content-length"] = self.headers["Content-Length"]
            expected = sign_aws4_request(
                method=method,
                url=url,
                payload=payload,
                access_key_id=state.access_key,
                secret_access_key=state.secret_key,
                region="auto",
                now_utc=parsed_dt,
                extra_headers=extra or None,
            )
            state.sig_checks += 1
            return hmac.compare_digest(auth, expected["authorization"])

        def do_PUT(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            if state.fail_put_with_500:
                self.send_response(500)
                self.end_headers()
                return
            if not self._verify_sigv4("PUT", body):
                self.send_response(403)
                self.end_headers()
                return
            prefix = f"/{state.bucket}/"
            if not self.path.startswith(prefix):
                self.send_response(404)
                self.end_headers()
                return
            key = urllib.parse.unquote(self.path[len(prefix) :])
            state.objects[key] = body
            state.last_modified[key] = "2026-11-29T00:00:00Z"
            self.send_response(200)
            self.end_headers()

        def do_GET(self) -> None:
            if not self._verify_sigv4("GET", b""):
                self.send_response(403)
                self.end_headers()
                return
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if parsed.path != f"/{state.bucket}" or qs.get("list-type") != ["2"]:
                self.send_response(404)
                self.end_headers()
                return
            pref = qs.get("prefix", [""])[0]
            offset = int(qs.get("continuation-token", ["0"])[0])
            matching = [k for k in sorted(state.objects) if k.startswith(pref)]
            page = matching[offset : offset + state.max_keys]
            is_trunc = (offset + len(page)) < len(matching)
            parts = ['<?xml version="1.0" encoding="UTF-8"?><ListBucketResult>']
            parts.append(f"<IsTruncated>{'true' if is_trunc else 'false'}</IsTruncated>")
            if is_trunc:
                parts.append(f"<NextContinuationToken>{offset + len(page)}</NextContinuationToken>")
            for k in page:
                parts.append(
                    f"<Contents><Key>{escape(k)}</Key>"
                    f"<Size>{len(state.objects[k])}</Size>"
                    f"<LastModified>{state.last_modified[k]}</LastModified></Contents>"
                )
            parts.append("</ListBucketResult>")
            xml_bytes = "".join(parts).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(xml_bytes)))
            self.end_headers()
            self.wfile.write(xml_bytes)

        def do_DELETE(self) -> None:
            if not self._verify_sigv4("DELETE", b""):
                self.send_response(403)
                self.end_headers()
                return
            prefix = f"/{state.bucket}/"
            key = urllib.parse.unquote(self.path[len(prefix) :])
            if key not in state.objects:
                self.send_response(404)
                self.end_headers()
                return
            state.objects.pop(key, None)
            self.send_response(204)
            self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, int(srv.server_address[1])


def test_r2_online_sqlite_backup_pagination_cli_and_errors(tmp_path: Path) -> None:
    db_path = tmp_path / "live world #1.sqlite"
    status_path = tmp_path / "backup_status.json"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    worker.start()
    try:
        worker.enqueue_chunk_snapshot((0, 0), b"chunk-0-0-payload")
        worker.enqueue_accepted_event(
            AppendEvent("life_history", 1000, msgspec.msgpack.encode({"soul_id": "BackupSoul"}))
        )
        import time

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and worker.pending_counts() != (0, 0):
            time.sleep(0.05)

        state = _MockS3State("AKID_TEST", "SECRET_TEST_KEY", "onelife-backups", max_keys=2)
        srv, port = _start_mock_s3(state)
        try:
            client = R2BackupClient(
                R2Config(
                    endpoint_url=f"http://127.0.0.1:{port}",
                    bucket="onelife-backups",
                    access_key_id="AKID_TEST",
                    secret_access_key="SECRET_TEST_KEY",  # noqa: S106
                    prefix="custom-pref/",
                    allow_insecure_http=True,
                )
            )
            t0 = dt.datetime(2026, 11, 29, 1, 0, 0, tzinfo=dt.UTC)
            doc: dict[str, object] = {}
            for i in range(4):
                doc = run_r2_backup(
                    db_path=db_path,
                    client=client,
                    status_path=status_path,
                    keep_latest=2,
                    now_utc=t0 + dt.timedelta(minutes=i),
                )
            assert doc["status"] == "ok"
            assert str(doc["latestKey"]).startswith("custom-pref/")
            assert doc["retainedCount"] == 2
            assert len(client.list_objects("custom-pref/")) == 4  # 2 gz + 2 sha256 across pages

            # Verify downloaded gzipped snapshot integrity
            latest_key = str(doc["latestKey"])
            gz_data = state.objects[latest_key]
            assert hashlib.sha256(gz_data).hexdigest() == doc["sha256"]
            restored_db = tmp_path / "restored.sqlite"
            restored_db.write_bytes(gzip.decompress(gz_data))
            ro_snap = sqlite3.connect(f"file:{restored_db}?mode=ro", uri=True)
            try:
                row = ro_snap.execute("SELECT payload FROM chunks WHERE cx=0 AND cy=0").fetchone()
                assert row is not None and bytes(row[0]) == b"chunk-0-0-payload"
            finally:
                ro_snap.close()

            # Negative auth: wrong secret key returns 403
            bad_client = R2BackupClient(
                R2Config(
                    endpoint_url=f"http://127.0.0.1:{port}",
                    bucket="onelife-backups",
                    access_key_id="AKID_TEST",
                    secret_access_key="WRONG_KEY",  # noqa: S106
                    allow_insecure_http=True,
                )
            )
            with pytest.raises(urllib.error.HTTPError) as exc_403:
                bad_client.list_objects("custom-pref/")
            assert exc_403.value.code == 403

            # Upload 500 failure records error status atomically in backup_status.json
            state.fail_put_with_500 = True
            with pytest.raises(urllib.error.HTTPError) as exc_500:
                run_r2_backup(
                    db_path=db_path,
                    client=client,
                    status_path=status_path,
                    keep_latest=2,
                    now_utc=t0 + dt.timedelta(minutes=10),
                )
            assert exc_500.value.code == 500
            err_doc = json.loads(status_path.read_text(encoding="utf-8"))
            assert err_doc["status"] == "error"
            state.fail_put_with_500 = False

            # CLI entrypoint works end-to-end
            cfg_path = tmp_path / "r2_cfg.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "endpoint_url": f"http://127.0.0.1:{port}",
                        "bucket": "onelife-backups",
                        "access_key_id": "AKID_TEST",
                        "secret_access_key": "SECRET_TEST_KEY",
                        "prefix": "custom-pref/",
                        "db_path": str(db_path),
                        "status_path": str(status_path),
                        "keep_latest": 2,
                        "allow_insecure_http": True,
                    }
                ),
                encoding="utf-8",
            )
            assert r2_cli_main(["--config", str(cfg_path)]) == 0
            portal_db = ReadOnlyPortalDB(db_path, backup_status_path=status_path)
            assert portal_db.get_backup_status()["status"] == "ok"
        finally:
            srv.shutdown()
            srv.server_close()
    finally:
        worker.shutdown_and_flush()
