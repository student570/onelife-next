"""Security tests for WebPortalServer: Cookie attributes, XSS safety, oversized & invalid params."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import cast

import anyio
import h11
import msgspec
from onelife_portal.server import WebPortalServer
from onelife_portal.sessions import (
    ADMIN_COOKIE_NAME,
    PLAYER_COOKIE_NAME,
    clear_session_cookie,
    issue_session_cookie,
    verify_session_cookie,
)
from onelife_schema import RoleLevel
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.internal_admin import AdminStatusSnapshot, InternalAdminServer
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker


async def _raw_http(
    port: int,
    method: str,
    target: str,
    *,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    hdrs: list[tuple[bytes, bytes]] = [
        (b"host", f"127.0.0.1:{port}".encode("ascii")),
        (b"connection", b"close"),
    ]
    for k, v in (headers or {}).items():
        hdrs.append((k.encode("latin-1"), v.encode("latin-1")))
    if body:
        hdrs.append((b"content-length", str(len(body)).encode("ascii")))

    conn = h11.Connection(h11.CLIENT)
    wire = conn.send(
        h11.Request(method=method.encode("ascii"), target=target.encode("ascii"), headers=hdrs)
    )
    if body:
        wire += conn.send(h11.Data(data=body))
    wire += conn.send(h11.EndOfMessage())

    stream = await anyio.connect_tcp("127.0.0.1", port)
    status = 0
    resp_hdrs: dict[str, str] = {}
    resp_body = bytearray()
    async with stream:
        await stream.send(wire)
        while True:
            ev = conn.next_event()
            if ev is h11.NEED_DATA:
                chunk = await stream.receive(4096)
                if not chunk:
                    break
                conn.receive_data(chunk)
                continue
            if isinstance(ev, h11.Response):
                status = ev.status_code
                resp_hdrs = {
                    k.decode("latin-1").lower(): v.decode("latin-1") for k, v in ev.headers
                }
            elif isinstance(ev, h11.Data):
                resp_body.extend(ev.data)
            elif isinstance(ev, h11.EndOfMessage):
                break
    return status, resp_hdrs, bytes(resp_body)


def test_cookie_security_attributes_and_isolation() -> None:
    secret = "test_secret_key_12345"  # noqa: S105
    now = int(time.time())

    p_name, p_hdr = issue_session_cookie(
        kind="player", subject="alice@test.local", secret=secret, ttl_sec=3600, now_sec=now
    )
    a_name, a_hdr = issue_session_cookie(
        kind="admin", subject="admin@test.local", secret=secret, ttl_sec=3600, now_sec=now
    )
    assert p_name == PLAYER_COOKIE_NAME
    assert a_name == ADMIN_COOKIE_NAME

    for hdr in (p_hdr, a_hdr):
        assert "HttpOnly" in hdr
        assert ("SameSite=Lax" in hdr) or ("SameSite=Strict" in hdr)
        assert "Path=/" in hdr
        assert "Max-Age=3600" in hdr

    # Clear cookie must immediately expire and preserve HttpOnly + SameSite
    clr = clear_session_cookie("player")
    assert "Max-Age=0" in clr and "HttpOnly" in clr
    assert ("SameSite=Lax" in clr) or ("SameSite=Strict" in clr)

    # Cross-kind isolation: player cookie fails admin verification even with same secret
    p_cookie_pair = p_hdr.split(";", 1)[0]
    a_cookie_pair = a_hdr.split(";", 1)[0]
    assert (
        verify_session_cookie(p_cookie_pair, expected_kind="player", secret=secret, now_sec=now)
        is not None
    )
    assert (
        verify_session_cookie(p_cookie_pair, expected_kind="admin", secret=secret, now_sec=now)
        is None
    )
    assert (
        verify_session_cookie(a_cookie_pair, expected_kind="player", secret=secret, now_sec=now)
        is None
    )

    # Tampered signature and expired cookie must be rejected
    tampered = p_cookie_pair[:-2] + ("AA" if not p_cookie_pair.endswith("AA") else "BB")
    assert (
        verify_session_cookie(tampered, expected_kind="player", secret=secret, now_sec=now) is None
    )
    assert (
        verify_session_cookie(
            p_cookie_pair, expected_kind="player", secret=secret, now_sec=now + 7200
        )
        is None
    )


def test_portal_xss_isolation_and_param_bounds(tmp_path: Path) -> None:
    db_path = tmp_path / "sec.sqlite"
    xss_name = '<script>alert("xss")</script>'
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    worker.start()
    try:
        worker.enqueue_accepted_event(
            AppendEvent(
                "life_history",
                1000,
                msgspec.msgpack.encode(
                    {
                        "entity_id": 1,
                        "soul_id": "SafeSoul",
                        "character_name": xss_name,
                        "is_eve": True,
                        "age_years": 40,
                        "cause": "old_age",
                        "death_x": 0,
                        "death_y": 0,
                        "lineage_eve_id": 1,
                        "ts_ms": 1000,
                    }
                ),
            )
        )
    finally:
        worker.shutdown_and_flush()

    store = AccountStore()
    store.upsert_account(
        "player@test.local", "PLAYER_KEY", role=RoleLevel.PLAYER, soul_id="SafeSoul"
    )
    store.upsert_account("admin@test.local", "ADMIN_KEY", role=RoleLevel.ADMIN, soul_id="AdminSoul")

    async def _run() -> None:
        admin_srv = InternalAdminServer(
            host="127.0.0.1",
            port=0,
            admin_token="tok_sec_123",  # noqa: S106
            account_store=store,
            persistence=worker,
            status_provider=lambda: AdminStatusSnapshot(tick=0, connections=0),
        )
        async with anyio.create_task_group() as tg:
            admin_port = await tg.start(admin_srv.serve)
            portal = WebPortalServer(
                host="127.0.0.1",
                port=0,
                db_path=db_path,
                admin_port=admin_port,
                admin_token="tok_sec_123",  # noqa: S106
                player_session_secret="player_sec_key",  # noqa: S106
                admin_session_secret="admin_sec_key",  # noqa: S106
            )
            portal_port = await tg.start(portal.serve)

            # 1. Login returns HttpOnly + SameSite cookie and Cache-Control: no-store
            st, hdrs, _raw = await _raw_http(
                portal_port,
                "POST",
                "/api/portal/login",
                body=json.dumps({"identifier": "player@test.local", "key": "PLAYER_KEY"}).encode(),
                headers={"content-type": "application/json"},
            )
            assert st == 200
            set_cookie = hdrs.get("set-cookie", "")
            assert PLAYER_COOKIE_NAME in set_cookie
            assert "HttpOnly" in set_cookie
            assert ("SameSite=Lax" in set_cookie) or ("SameSite=Strict" in set_cookie)
            assert hdrs.get("cache-control") == "no-store"
            player_cookie = set_cookie.split(";", 1)[0]

            # 2. Oversized body (>64 KiB) rejected with 413
            st_big, _, raw_big = await _raw_http(
                portal_port,
                "POST",
                "/api/portal/login",
                body=b"A" * 70000,
                headers={"content-type": "application/json"},
            )
            assert st_big == 413
            assert json.loads(raw_big.decode("utf-8")).get("error") == "payload_too_large"

            # 3. Malformed JSON rejected with 400
            st_bad, _, raw_bad = await _raw_http(
                portal_port,
                "POST",
                "/api/portal/login",
                body=b"{not-valid-json",
                headers={"content-type": "application/json"},
            )
            assert st_bad == 400
            assert json.loads(raw_bad.decode("utf-8")).get("error") == "invalid_json"

            # 4. Invalid / hostile query params handled safely without 500
            st_lb, hdrs_lb, _ = await _raw_http(
                portal_port,
                "GET",
                "/api/portal/leaderboards?limit=notanumber;DROP%20TABLE",
            )
            assert st_lb == 200
            assert hdrs_lb.get("content-type", "").startswith("application/json")

            # 5. XSS payload in history query/record is returned strictly as JSON
            st_h, hdrs_h, raw_h = await _raw_http(
                portal_port,
                "GET",
                "/api/portal/history?page=abc&pageSize=-5&minAge=xyz&q=%3Cscript%3Ealert(1)%3C/script%3E",
                headers={"cookie": player_cookie},
            )
            assert st_h == 200
            assert hdrs_h.get("content-type", "").startswith("application/json")
            hist_data = cast(dict[str, object], json.loads(raw_h.decode("utf-8")))
            assert "items" in hist_data

            # 6. Player cookie cannot access admin API
            st_adm, _, _ = await _raw_http(
                portal_port,
                "GET",
                "/api/overview",
                headers={"cookie": player_cookie},
            )
            assert st_adm == 401

            # 7. HTML portal page does not reflect query-string XSS payloads
            st_page, hdrs_page, raw_page = await _raw_http(
                portal_port,
                "GET",
                "/portal?q=%3Cimg%20src=x%20onerror=alert(1)%3E",
            )
            assert st_page == 200
            assert hdrs_page.get("content-type", "").startswith("text/html")
            assert b"onerror=alert(1)" not in raw_page

            tg.cancel_scope.cancel()

    anyio.run(_run)
