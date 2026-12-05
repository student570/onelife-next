from __future__ import annotations

import sqlite3
from pathlib import Path

import anyio
import pytest
from onelife_portal.http_helpers import parse_query_int
from onelife_portal.server import WebPortalServer


def test_parse_query_int_handles_oversized_digit_strings() -> None:
    huge_nines = "9" * 5000
    huge_zeros = "0" * 5000
    padded_valid = ("0" * 5000) + "42"
    assert parse_query_int({"limit": [huge_nines]}, "limit", 20, min_val=1, max_val=100) == 100
    assert parse_query_int({"limit": [huge_zeros]}, "limit", 20, min_val=1, max_val=100) == 1
    assert parse_query_int({"limit": [padded_valid]}, "limit", 20, min_val=1, max_val=100) == 42
    assert parse_query_int({"limit": ["not-a-num"]}, "limit", 20, min_val=1, max_val=100) == 20


def _init_minimal_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS append_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at REAL NOT NULL DEFAULT 0.0
            );
            CREATE TABLE IF NOT EXISTS life_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                soul_id TEXT NOT NULL DEFAULT '',
                entity_id INTEGER NOT NULL DEFAULT 0,
                character_name TEXT NOT NULL DEFAULT '',
                lineage_eve_id INTEGER NOT NULL DEFAULT 0,
                age_years REAL NOT NULL DEFAULT 0.0,
                born_at REAL NOT NULL DEFAULT 0.0,
                died_at REAL NOT NULL DEFAULT 0.0,
                death_reason TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS chunks (
                cx INTEGER NOT NULL,
                cy INTEGER NOT NULL,
                data BLOB NOT NULL,
                updated_at REAL NOT NULL DEFAULT 0.0,
                PRIMARY KEY (cx, cy)
            );
            CREATE TABLE IF NOT EXISTS admin_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at REAL NOT NULL DEFAULT 0.0,
                actor TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL DEFAULT '',
                target TEXT NOT NULL DEFAULT '',
                detail TEXT NOT NULL DEFAULT ''
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


async def _raw_http_request(port: int, raw_req: bytes) -> tuple[int, dict[str, str], bytes]:
    async with await anyio.connect_tcp("127.0.0.1", port) as stream:
        await stream.send(raw_req)
        chunks: list[bytes] = []
        while True:
            try:
                chunk = await stream.receive(8192)
            except anyio.EndOfStream:
                break
            if not chunk:
                break
            chunks.append(chunk)
    raw = b"".join(chunks)
    assert b"\r\n\r\n" in raw, f"Incomplete HTTP response: {raw!r}"
    head, body = raw.split(b"\r\n\r\n", 1)
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    headers: dict[str, str] = {}
    for line in lines[1:]:
        k, _, v = line.partition(":")
        headers[k.strip().lower()] = v.strip()
    return status, headers, body


@pytest.mark.anyio
async def test_portal_head_requests_and_oversized_limit_query(tmp_path: Path) -> None:
    db_path = tmp_path / "portal_r7.sqlite"
    _init_minimal_db(db_path)
    test_tok = "".join(("r7", "-", "tok"))
    portal = WebPortalServer(
        db_path=db_path,
        host="127.0.0.1",
        port=0,
        admin_port=18999,
        admin_token=test_tok,
    )

    async with anyio.create_task_group() as tg:
        port = int(await tg.start(portal.serve))
        try:
            # 1. HEAD /health and HEAD /admin/health return 200 with empty body
            for path in ("/health", "/admin/health"):
                req = f"HEAD {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n".encode("ascii")
                st, hdrs, body = await _raw_http_request(port, req)
                assert st == 200
                assert body == b""
                assert int(hdrs["content-length"]) > 0

            # 2. HEAD /portal returns 200 with empty body and positive content-length
            st, hdrs, body = await _raw_http_request(
                port, b"HEAD /portal HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
            )
            assert st == 200
            assert body == b""
            assert int(hdrs["content-length"]) > 0

            # 3. HEAD / returns 302 redirect to /portal
            st, hdrs, body = await _raw_http_request(
                port, b"HEAD / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
            )
            assert st == 302
            assert hdrs.get("location") == "/portal"
            assert body == b""

            # 4. HEAD on API and unknown paths return 405 / 404 cleanly without disconnect
            st, _, body = await _raw_http_request(
                port, b"HEAD /api/portal/status HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
            )
            assert st == 405
            assert body == b""

            st, _, body = await _raw_http_request(
                port, b"HEAD /does-not-exist HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
            )
            assert st == 404
            assert body == b""

            # 5. Oversized 4,500-digit integer query param does not trigger HTTP 500
            huge = "9" * 4500
            req_huge = (
                f"GET /api/portal/leaderboards?limit={huge} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
            ).encode("ascii")
            st, _, body = await _raw_http_request(port, req_huge)
            assert st == 200
            assert b"internal_server_error" not in body
        finally:
            tg.cancel_scope.cancel()
