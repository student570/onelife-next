"""Wave 2 regression tests for Web Portal security, proxy headers, rate limiting, and locking."""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import cast

import anyio
import h11
import msgspec
from onelife_portal.db_readonly import ReadOnlyPortalDB
from onelife_portal.pages import ADMIN_HTML, PORTAL_HTML
from onelife_portal.server import WebPortalServer
from onelife_portal.sessions import (
    ADMIN_COOKIE_NAME,
    PLAYER_COOKIE_NAME,
    issue_session_cookie,
    verify_session_cookie,
)
from onelife_schema import RoleLevel
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.internal_admin import AdminStatusSnapshot, InternalAdminServer
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker


async def _http_req(
    port: int,
    method: str,
    target: str,
    *,
    json_body: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict[str, object]]:
    body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    hdrs: list[tuple[bytes, bytes]] = [
        (b"host", f"127.0.0.1:{port}".encode("ascii")),
        (b"connection", b"close"),
    ]
    if json_body is not None:
        hdrs.append((b"content-type", b"application/json"))
        hdrs.append((b"content-length", str(len(body)).encode("ascii")))
    for k, v in (headers or {}).items():
        hdrs.append((k.encode("latin-1"), v.encode("latin-1")))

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
    parsed: dict[str, object] = {}
    if resp_body:
        raw_obj: object = json.loads(resp_body.decode("utf-8"))
        if isinstance(raw_obj, dict):
            parsed = {str(k): v for k, v in cast(dict[object, object], raw_obj).items()}
    return status, resp_hdrs, parsed


def test_p0_1_session_verify_non_ascii_no_typeerror() -> None:
    """Non-ASCII signature in cookie must return None without TypeError."""
    test_secret = "sec_key_12345678"  # noqa: S105
    _, hdr = issue_session_cookie(
        kind="player", subject="a@test.local", secret=test_secret, ttl_sec=3600
    )
    cookie_pair = hdr.split(";", 1)[0]
    payload_part = cookie_pair.split(".", 1)[0]
    assert (
        verify_session_cookie(
            f"{payload_part}.非ASCII签名",
            expected_kind="player",
            secret=test_secret,
        )
        is None
    )


def test_p1_4_proxy_headers_validate_cf_and_use_rightmost_xff_or_x_real_ip(
    tmp_path: Path,
) -> None:
    """Rate limiter validates CF-Connecting-IP, X-Real-IP, and rightmost X-Forwarded-For."""
    db_path = tmp_path / "proxy_rl.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    worker.start()
    store = AccountStore(tmp_path / "accounts.tsv", require_local_auth=True)

    async def _run() -> None:
        admin_srv = InternalAdminServer(
            host="127.0.0.1",
            port=0,
            admin_token="tok_proxy_rl",  # noqa: S106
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
                admin_token="tok_proxy_rl",  # noqa: S106
                trust_proxy_headers=True,
                rate_limit_max_requests=1,
            )
            portal_port = await tg.start(portal.serve)

            # 1. Valid CF-Connecting-IP is honored (same IP triggers 429); invalid falls back
            s1, _, _ = await _http_req(
                portal_port,
                "POST",
                "/api/activate",
                json_body={"token": "x", "soulId": "S1", "key": "k"},
                headers={"cf-connecting-ip": "1.1.1.1"},
            )
            assert s1 == 400
            s2, _, b2 = await _http_req(
                portal_port,
                "POST",
                "/api/activate",
                json_body={"token": "x", "soulId": "S1", "key": "k"},
                headers={"cf-connecting-ip": "1.1.1.1"},
            )
            assert s2 == 429 and b2.get("error") == "rate_limited"

            # 2. Spoofing leftmost XFF cannot bypass rightmost proxy-appended IP
            s3, _, _ = await _http_req(
                portal_port,
                "POST",
                "/api/activate",
                json_body={"token": "x", "soulId": "S1", "key": "k"},
                headers={"x-forwarded-for": "10.0.0.1, 198.51.100.25"},
            )
            assert s3 == 400
            s4, _, b4 = await _http_req(
                portal_port,
                "POST",
                "/api/activate",
                json_body={"token": "x", "soulId": "S1", "key": "k"},
                headers={"x-forwarded-for": "10.0.0.2, 198.51.100.25"},
            )
            assert s4 == 429 and b4.get("error") == "rate_limited"

            # 3. X-Real-IP takes priority over X-Forwarded-For
            s5, _, _ = await _http_req(
                portal_port,
                "POST",
                "/api/activate",
                json_body={"token": "x", "soulId": "S1", "key": "k"},
                headers={
                    "x-forwarded-for": "10.0.0.3, 198.51.100.25",
                    "x-real-ip": "198.51.100.77",
                },
            )
            assert s5 == 400
            s6, _, b6 = await _http_req(
                portal_port,
                "POST",
                "/api/activate",
                json_body={"token": "x", "soulId": "S1", "key": "k"},
                headers={"x-real-ip": "198.51.100.77"},
            )
            assert s6 == 429 and b6.get("error") == "rate_limited"

            tg.cancel_scope.cancel()

    try:
        anyio.run(_run)
    finally:
        worker.shutdown_and_flush()


def test_p1_4_per_identifier_login_rate_limit_across_multiple_ips(tmp_path: Path) -> None:
    """Distributed brute-force from different IPs against one identifier must be rate-limited."""
    db_path = tmp_path / "portal_rl.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    worker.start()
    store = AccountStore(tmp_path / "accounts.tsv", require_local_auth=True)
    store.upsert_account("target@test.local", "REAL_SECRET", role=RoleLevel.PLAYER, soul_id="Tgt")

    async def _run() -> None:
        admin_srv = InternalAdminServer(
            host="127.0.0.1",
            port=0,
            admin_token="tok_rl_123",  # noqa: S106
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
                admin_token="tok_rl_123",  # noqa: S106
                trust_proxy_headers=True,
                rate_limit_max_requests=50,
            )
            portal_port = await tg.start(portal.serve)

            # 5 failed logins for the same identifier from 5 distinct client IPs
            for i in range(5):
                st, _, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/portal/login",
                    json_body={"identifier": "target@test.local", "key": f"wrong_{i}"},
                    headers={"x-real-ip": f"198.51.100.{10 + i}"},
                )
                assert st == 401

            # 6th attempt from a 6th IP must be blocked with 429 rate_limited
            st6, _, b6 = await _http_req(
                portal_port,
                "POST",
                "/api/portal/login",
                json_body={"identifier": "target@test.local", "key": "REAL_SECRET"},
                headers={"x-real-ip": "198.51.100.99"},
            )
            assert st6 == 429 and b6.get("error") == "rate_limited"
            tg.cancel_scope.cancel()

    try:
        anyio.run(_run)
    finally:
        worker.shutdown_and_flush()


def test_p1_3_p1_5_p2_7_portal_update_by_soul_audit_503_revoke_and_bind_soul(
    tmp_path: Path,
) -> None:
    """Verify canonical email update, 503 session revocation, token min len, and bind-soul."""
    db_path = tmp_path / "portal_sec.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    worker.start()
    store = AccountStore(tmp_path / "accounts.tsv", require_local_auth=True)
    store.upsert_account("admin@test.local", "ADM_KEY", role=RoleLevel.ADMIN, soul_id="AdmSoul")
    store.upsert_account("alice@test.local", "ALICE_KEY", role=RoleLevel.PLAYER, soul_id="AliceS")
    store.upsert_account("bob@test.local", "BOB_KEY", role=RoleLevel.PLAYER)

    async def _run() -> None:
        admin_srv = InternalAdminServer(
            host="127.0.0.1",
            port=0,
            admin_token="tok_w2_sec",  # noqa: S106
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
                admin_token="tok_w2_sec",  # noqa: S106
                rate_limit_max_requests=3,
            )
            portal_port = await tg.start(portal.serve)

            # Login admin & alice & bob
            st_a, hdrs_a, _ = await _http_req(
                portal_port,
                "POST",
                "/api/admin/login",
                json_body={"identifier": "admin@test.local", "key": "ADM_KEY"},
            )
            assert st_a == 200
            admin_cookie = hdrs_a["set-cookie"].split(";", 1)[0]
            assert ADMIN_COOKIE_NAME in admin_cookie

            st_al, hdrs_al, _ = await _http_req(
                portal_port,
                "POST",
                "/api/portal/login",
                json_body={"identifier": "alice@test.local", "key": "ALICE_KEY"},
            )
            assert st_al == 200
            alice_cookie = hdrs_al["set-cookie"].split(";", 1)[0]
            assert PLAYER_COOKIE_NAME in alice_cookie

            st_b, hdrs_b, _ = await _http_req(
                portal_port,
                "POST",
                "/api/portal/login",
                json_body={"identifier": "bob@test.local", "key": "BOB_KEY"},
            )
            assert st_b == 200
            bob_cookie = hdrs_b["set-cookie"].split(";", 1)[0]

            # P1-3: Admin update passing soul_id in 'email' updates canonical email, not new row
            st_upd, _, b_upd = await _http_req(
                portal_port,
                "POST",
                "/api/accounts/update",
                json_body={"email": "AliceS", "note": "canon_updated"},
                headers={"cookie": admin_cookie},
            )
            assert st_upd == 200 and b_upd.get("ok") is True
            assert store.get_by_email("alices") is None
            alice_rec = store.get_by_email("alice@test.local")
            assert alice_rec is not None and alice_rec.note == "canon_updated"

            # P2-7: Activation token shorter than 16 chars rejected; >=16 accepted
            st_short, _, b_short = await _http_req(
                portal_port,
                "POST",
                "/api/activation-tokens",
                json_body={"email": "new@test.local", "token": "short_tok_12345"},
                headers={"cookie": admin_cookie},
            )
            assert st_short == 400 and b_short.get("error") == "invalid_token"
            st_long, _, b_long = await _http_req(
                portal_port,
                "POST",
                "/api/activation-tokens",
                json_body={"email": "new@test.local", "token": "valid_token_16ch"},
                headers={"cookie": admin_cookie},
            )
            assert st_long == 200 and b_long.get("ok") is True

            # P2-7: /api/portal/bind-soul unifies error message, passes actor, and rate-limits
            # Bob tries to bind Alice's already-taken soul_id -> unified error 'bind_soul_failed'
            st_dup, _, b_dup = await _http_req(
                portal_port,
                "POST",
                "/api/portal/bind-soul",
                json_body={"soulId": "AliceS"},
                headers={"cookie": bob_cookie},
            )
            assert st_dup == 400 and b_dup == {"error": "bind_soul_failed"}

            # Bob binds a valid soul_id
            st_ok, _, b_ok = await _http_req(
                portal_port,
                "POST",
                "/api/portal/bind-soul",
                json_body={"soulId": "BobSoul"},
                headers={"cookie": bob_cookie},
            )
            assert st_ok == 200 and b_ok.get("ok") is True

            # Third call fails with unified error, 4th hits rate_limit (max=3)
            st_again, _, b_again = await _http_req(
                portal_port,
                "POST",
                "/api/portal/bind-soul",
                json_body={"soulId": "BobSoul2"},
                headers={"cookie": bob_cookie},
            )
            assert st_again == 409 and b_again == {"error": "bind_soul_failed"}
            st_rl, _, b_rl = await _http_req(
                portal_port,
                "POST",
                "/api/portal/bind-soul",
                json_body={"soulId": "BobSoul3"},
                headers={"cookie": bob_cookie},
            )
            assert st_rl == 429 and b_rl.get("error") == "rate_limited"

            # P1-5: Simulate audit backpressure returning 503 after account status change;
            # portal MUST still revoke Alice's session!
            orig_enqueue = worker.enqueue_critical_event

            def _fail_audit(_ev: AppendEvent) -> bool:
                return False

            worker.enqueue_critical_event = _fail_audit  # type: ignore[method-assign]
            try:
                st_ban, _, b_ban = await _http_req(
                    portal_port,
                    "POST",
                    "/api/accounts/status",
                    json_body={"identifier": "alice@test.local", "status": "banned"},
                    headers={"cookie": admin_cookie},
                )
                assert st_ban == 503 and b_ban.get("error") == "persistence_backpressure"
            finally:
                worker.enqueue_critical_event = orig_enqueue  # type: ignore[method-assign]

            # Even if alice were reactivated in store, her old session cookie MUST be revoked
            store.set_status("alice@test.local", "active")
            st_me, _, _ = await _http_req(
                portal_port,
                "GET",
                "/api/portal/me",
                headers={"cookie": alice_cookie},
            )
            assert st_me == 401

            tg.cancel_scope.cancel()

    try:
        anyio.run(_run)
    finally:
        worker.shutdown_and_flush()


def test_p2_8_leaderboard_rebuild_single_flight_lock(tmp_path: Path) -> None:
    """Concurrent get_leaderboards on cold cache must only rebuild once (single-flight)."""
    db_path = tmp_path / "lb_sf.sqlite"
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
                        "soul_id": "SoloSoul",
                        "character_name": "Eve",
                        "is_eve": True,
                        "age_years": 60,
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

    db = ReadOnlyPortalDB(db_path)
    connect_calls = 0
    scan_lock = threading.Lock()
    orig_connect = db.connect_ro

    def _slow_connect():
        nonlocal connect_calls
        with scan_lock:
            connect_calls += 1
        time.sleep(0.05)
        return orig_connect()

    db.connect_ro = _slow_connect  # type: ignore[method-assign]

    barrier = threading.Barrier(6)

    def _worker(_idx: int) -> dict[str, object]:
        barrier.wait()
        return db.get_leaderboards(limit=10, cache_ttl_sec=10.0)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_worker, range(6)))

    assert len(results) == 6
    # Single rebuild opens RO connection twice (life_history + relation_history) vs 12 without lock
    assert connect_calls == 2
    for res in results:
        assert cast(dict[str, object], res["summary"])["totalLives"] == 1


def test_p2_9_pages_is_safe_url_blocks_slash_backslash() -> None:
    """Both PORTAL_HTML and ADMIN_HTML isSafeUrl must reject '/\\' protocol-relative bypass."""
    expected_snippet = "return u.startsWith('/') && !u.startsWith('//') && !u.startsWith('/\\\\');"
    assert expected_snippet in PORTAL_HTML
    assert expected_snippet in ADMIN_HTML
