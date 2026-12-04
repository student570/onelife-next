"""Wave 3 regression tests for Web Portal proxy IP, pagination, 502, health, and audit fixes."""

from __future__ import annotations

import json
import socket
import sqlite3
import time
from pathlib import Path
from typing import cast

import anyio
import h11
import msgspec
from onelife_portal.db_readonly import ReadOnlyPortalDB
from onelife_portal.http_helpers import resolve_client_ip
from onelife_portal.pages import PORTAL_HTML
from onelife_portal.server import WebPortalServer
from onelife_schema import RoleLevel
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.internal_admin import AdminStatusSnapshot, InternalAdminServer
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker


def _unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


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


def test_fix1_resolve_client_ip_cf_connecting_ip_priority_and_validation() -> None:
    """CF-Connecting-IP is validated and prioritized over X-Real-IP and X-Forwarded-For."""
    hdrs = {
        "cf-connecting-ip": "203.0.113.10",
        "x-real-ip": "198.51.100.20",
        "x-forwarded-for": "10.0.0.1, 198.51.100.30",
    }
    assert (
        resolve_client_ip("127.0.0.1", hdrs, trust_proxy_headers=True, trust_cloudflare=True)
        == "203.0.113.10"
    )
    assert (
        resolve_client_ip("::1", hdrs, trust_proxy_headers=True, trust_cloudflare=True)
        == "203.0.113.10"
    )
    assert (
        resolve_client_ip("127.0.0.1", hdrs, trust_proxy_headers=False, trust_cloudflare=True)
        == "127.0.0.1"
    )
    assert (
        resolve_client_ip("10.0.0.5", hdrs, trust_proxy_headers=True, trust_cloudflare=True)
        == "10.0.0.5"
    )

    # Invalid CF-Connecting-IP falls back to X-Real-IP, then rightmost XFF, then peer_ip
    h1 = {
        "cf-connecting-ip": "not-an-ip",
        "x-real-ip": "198.51.100.20",
        "x-forwarded-for": "1.1.1.1",
    }
    h2 = {"cf-connecting-ip": "bad", "x-real-ip": "bad", "x-forwarded-for": "10.0.0.1, 2001:db8::1"}
    h3 = {"cf-connecting-ip": "bad", "x-real-ip": "bad", "x-forwarded-for": "bad"}
    assert resolve_client_ip("127.0.0.1", h1, trust_proxy_headers=True) == "198.51.100.20"
    assert resolve_client_ip("127.0.0.1", h2, trust_proxy_headers=True) == "2001:db8::1"
    assert resolve_client_ip("127.0.0.1", h3, trust_proxy_headers=True) == "127.0.0.1"


def test_fix1_cf_connecting_ip_rate_limit_isolation_e2e(tmp_path: Path) -> None:
    """Different valid CF-Connecting-IP values get separate rate-limit buckets behind loopback."""
    db_path = tmp_path / "cf_rl.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    worker.start()

    async def _run() -> None:
        async with anyio.create_task_group() as tg:
            portal = WebPortalServer(
                host="127.0.0.1",
                port=0,
                db_path=db_path,
                admin_port=_unused_local_port(),
                admin_token="tok_cf",  # noqa: S106
                trust_proxy_headers=True,
                trust_cloudflare=True,
                rate_limit_max_requests=1,
            )
            port = await tg.start(portal.serve)

            s1, _, _ = await _http_req(
                port,
                "POST",
                "/api/activate",
                json_body={"token": "x", "soulId": "S1", "key": "k"},
                headers={"cf-connecting-ip": "203.0.113.1", "x-real-ip": "198.51.100.9"},
            )
            assert s1 == 400

            # Different CF-Connecting-IP is not blocked even with same X-Real-IP
            s2, _, _ = await _http_req(
                port,
                "POST",
                "/api/activate",
                json_body={"token": "x", "soulId": "S1", "key": "k"},
                headers={"cf-connecting-ip": "203.0.113.2", "x-real-ip": "198.51.100.9"},
            )
            assert s2 == 400

            # Repeating first CF-Connecting-IP hits rate limit
            s3, _, b3 = await _http_req(
                port,
                "POST",
                "/api/activate",
                json_body={"token": "x", "soulId": "S1", "key": "k"},
                headers={"cf-connecting-ip": "203.0.113.1", "x-real-ip": "198.51.100.8"},
            )
            assert s3 == 429 and b3.get("error") == "rate_limited"
            tg.cancel_scope.cancel()

    try:
        anyio.run(_run)
    finally:
        worker.shutdown_and_flush()


def test_fix2_portal_history_pagination_uses_max_of_lives_and_relations(tmp_path: Path) -> None:
    """Pagination total pages uses Math.max(total, relationsTotal) and serves relation page 2."""
    assert "Math.max(total, relationsTotal)" in PORTAL_HTML
    assert "条关系，" in PORTAL_HTML

    db_path = tmp_path / "hist_rel.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    worker.start()
    try:
        now_ms = int(time.time() * 1000)
        # Only 2 lives (<= pageSize=20), but 25 relation records (> pageSize=20)
        for i in range(2):
            worker.try_enqueue_event(
                AppendEvent(
                    event_type="life_history",
                    payload=msgspec.msgpack.encode(
                        {
                            "soul_id": "AliceSoul",
                            "character_name": f"Alice_{i}",
                            "is_eve": i == 0,
                            "age_years": 40 + i,
                            "ts_ms": now_ms + i,
                            "death_x": 0,
                            "death_y": 0,
                            "cause": "old_age",
                            "lineage_eve_id": 1,
                        }
                    ),
                    ts_ms=now_ms + i,
                )
            )
        for i in range(25):
            worker.try_enqueue_event(
                AppendEvent(
                    event_type="relation_history",
                    payload=msgspec.msgpack.encode(
                        {
                            "ts_ms": now_ms + 100 + i,
                            "soul_a": "AliceSoul",
                            "soul_b": f"Partner_{i}",
                            "bond_type": "friend",
                            "event": "formed",
                        }
                    ),
                    ts_ms=now_ms + 100 + i,
                )
            )
    finally:
        worker.shutdown_and_flush()

    db = ReadOnlyPortalDB(db_path)
    p1 = db.query_history(soul_id="AliceSoul", relations_soul_id="AliceSoul", page=1, page_size=20)
    p2 = db.query_history(soul_id="AliceSoul", relations_soul_id="AliceSoul", page=2, page_size=20)
    assert p1["total"] == 2
    assert p1["relationsTotal"] == 25
    assert len(cast(list[object], p1["items"])) == 2
    assert len(cast(list[object], p1["relations"])) == 20
    assert p2["total"] == 2
    assert p2["relationsTotal"] == 25
    assert len(cast(list[object], p2["items"])) == 0
    assert len(cast(list[object], p2["relations"])) == 5


def test_fix3_login_propagates_502_when_admin_upstream_unreachable(tmp_path: Path) -> None:
    """Both player and admin login return 502 admin_upstream_unreachable when upstream is down."""
    db_path = tmp_path / "upstream_down.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    worker.start()
    dead_port = _unused_local_port()

    async def _run() -> None:
        async with anyio.create_task_group() as tg:
            portal = WebPortalServer(
                host="127.0.0.1",
                port=0,
                db_path=db_path,
                admin_port=dead_port,
                admin_token="tok_502",  # noqa: S106
            )
            port = await tg.start(portal.serve)

            sp, _, bp = await _http_req(
                port,
                "POST",
                "/api/portal/login",
                json_body={"identifier": "player@test.local", "key": "secret"},
            )
            assert sp == 502
            assert bp == {"error": "admin_upstream_unreachable"}

            sa, _, ba = await _http_req(
                port,
                "POST",
                "/api/admin/login",
                json_body={"identifier": "admin@test.local", "key": "secret"},
            )
            assert sa == 502
            assert ba == {"error": "admin_upstream_unreachable"}
            tg.cancel_scope.cancel()

    try:
        anyio.run(_run)
    finally:
        worker.shutdown_and_flush()


def test_fix4_health_and_db_ping_verify_core_sqlite_tables(tmp_path: Path) -> None:
    """ReadOnlyPortalDB.ping() and GET /health detect missing chunks/append_events tables."""
    empty_db = tmp_path / "empty.sqlite"
    sqlite3.connect(empty_db).close()

    partial_db = tmp_path / "partial.sqlite"
    conn = sqlite3.connect(partial_db)
    conn.execute("CREATE TABLE chunks (cx INTEGER, cy INTEGER)")
    conn.commit()
    conn.close()

    missing_db = tmp_path / "does_not_exist.sqlite"

    valid_db = tmp_path / "valid.sqlite"
    worker = PersistenceWorker(valid_db, flush_interval_sec=0.05)
    worker.start()
    worker.shutdown_and_flush()

    assert ReadOnlyPortalDB(empty_db).ping() is False
    assert ReadOnlyPortalDB(partial_db).ping() is False
    assert ReadOnlyPortalDB(missing_db).ping() is False
    assert ReadOnlyPortalDB(valid_db).ping() is True

    async def _run() -> None:
        async with anyio.create_task_group() as tg:
            tok = "tok"
            srv_empty = WebPortalServer(
                host="127.0.0.1", port=0, db_path=empty_db, admin_port=1, admin_token=tok
            )
            srv_partial = WebPortalServer(
                host="127.0.0.1", port=0, db_path=partial_db, admin_port=1, admin_token=tok
            )
            srv_valid = WebPortalServer(
                host="127.0.0.1", port=0, db_path=valid_db, admin_port=1, admin_token=tok
            )
            p_empty = await tg.start(srv_empty.serve)
            p_partial = await tg.start(srv_partial.serve)
            p_valid = await tg.start(srv_valid.serve)

            s1, _, b1 = await _http_req(p_empty, "GET", "/health")
            assert s1 == 503 and b1 == {"status": "degraded", "db": "schema_missing"}

            s2, _, b2 = await _http_req(p_partial, "GET", "/health")
            assert s2 == 503 and b2 == {"status": "degraded", "db": "schema_missing"}

            s3, _, b3 = await _http_req(p_valid, "GET", "/health")
            assert s3 == 200 and b3 == {"status": "ok", "db": "ok"}
            tg.cancel_scope.cancel()

    anyio.run(_run)


def test_fix5_activation_token_issue_audit_visible_and_sorted_in_api_audit(
    tmp_path: Path,
) -> None:
    """Issuing an activation token appears in GET /api/audit merged and sorted newest-first."""
    db_path = tmp_path / "audit_merge.sqlite"
    store = AccountStore(tmp_path / "accounts.tsv", require_local_auth=True)
    store.upsert_account("boss@test.local", "BOSS_KEY", role=RoleLevel.ADMIN, soul_id="Boss")
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    worker.start()

    async def _run() -> None:
        older_ts = int(time.time() * 1000) - 60_000
        worker.try_enqueue_event(
            AppendEvent(
                event_type="admin_audit",
                payload=msgspec.msgpack.encode(
                    {
                        "action": "account_upsert",
                        "actor": "boss@test.local",
                        "email": "old@test.local",
                    }
                ),
                ts_ms=older_ts,
            )
        )
        await anyio.sleep(0.15)
        admin_srv = InternalAdminServer(
            host="127.0.0.1",
            port=0,
            admin_token="tok_audit_m",  # noqa: S106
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
                admin_token="tok_audit_m",  # noqa: S106
            )
            portal_port = await tg.start(portal.serve)

            st_login, hdrs_login, _ = await _http_req(
                portal_port,
                "POST",
                "/api/admin/login",
                json_body={"identifier": "boss@test.local", "key": "BOSS_KEY"},
            )
            assert st_login == 200
            admin_cookie = hdrs_login["set-cookie"].split(";", 1)[0]

            st_issue, _, b_issue = await _http_req(
                portal_port,
                "POST",
                "/api/activation-tokens",
                json_body={"email": "invitee@test.local"},
                headers={"cookie": admin_cookie},
            )
            assert st_issue == 200 and b_issue.get("ok") is True

            st_aud, _, b_aud = await _http_req(
                portal_port,
                "GET",
                "/api/audit?limit=10",
                headers={"cookie": admin_cookie},
            )
            assert st_aud == 200
            items = cast(list[dict[str, object]], b_aud["items"])
            assert len(items) >= 2
            assert items[0]["action"] == "activation_token_issue"
            assert items[0]["actor"] == "boss@test.local"
            assert items[0]["email"] == "invitee@test.local"
            assert items[0]["source"] == "web_portal"
            assert items[1]["action"] == "account_upsert"
            assert cast(int, items[0]["tsMs"]) >= cast(int, items[1]["tsMs"])

            # Verify limit truncation works across merged sources
            st_lim, _, b_lim = await _http_req(
                portal_port,
                "GET",
                "/api/audit?limit=1",
                headers={"cookie": admin_cookie},
            )
            assert st_lim == 200
            lim_items = cast(list[dict[str, object]], b_lim["items"])
            assert len(lim_items) == 1
            assert lim_items[0]["action"] == "activation_token_issue"
            tg.cancel_scope.cancel()

    try:
        anyio.run(_run)
    finally:
        worker.shutdown_and_flush()
