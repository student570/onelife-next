"""Phase 2C-2 contract & security tests for InternalAdminServer and WebPortalServer."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import anyio
import h11
import msgspec
from onelife_portal.db_readonly import ReadOnlyPortalDB
from onelife_portal.server import WebPortalServer
from onelife_portal.sessions import ADMIN_COOKIE_NAME, PLAYER_COOKIE_NAME, issue_session_cookie
from onelife_schema import RoleLevel
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.internal_admin import AdminStatusSnapshot, InternalAdminServer
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker


async def _http_req(
    port: int,
    method: str,
    path: str,
    *,
    json_body: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict[str, object]]:
    body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    hdrs: list[tuple[bytes, bytes]] = [
        (b"host", f"127.0.0.1:{port}".encode("ascii")),
        (b"connection", b"close"),
    ]
    for k, v in (headers or {}).items():
        hdrs.append((k.encode("latin-1"), v.encode("latin-1")))
    if json_body is not None:
        hdrs.append((b"content-type", b"application/json"))
        hdrs.append((b"content-length", str(len(body)).encode("ascii")))

    conn = h11.Connection(h11.CLIENT)
    wire = conn.send(
        h11.Request(method=method.encode("ascii"), target=path.encode("ascii"), headers=hdrs)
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
                data = await stream.receive(4096)
                if not data:
                    break
                conn.receive_data(data)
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
    try:
        raw_dec: object = json.loads(resp_body.decode("utf-8")) if resp_body else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        raw_dec = {}
    if isinstance(raw_dec, dict):
        from typing import cast

        out: dict[str, object] = {str(k): v for k, v in cast(dict[object, object], raw_dec).items()}
        return status, resp_hdrs, out
    return status, resp_hdrs, {}


def test_readonly_portal_db_enforces_mode_ro_and_leaderboards(tmp_path: Path) -> None:
    db_path = tmp_path / "ro.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.1)
    worker.start()
    try:
        worker.enqueue_accepted_event(
            AppendEvent(
                "life_history",
                1000,
                msgspec.msgpack.encode(
                    {
                        "entity_id": 1,
                        "soul_id": "ElderOne",
                        "character_name": "ALICE",
                        "is_eve": True,
                        "age_years": 60,
                        "cause": "old_age",
                        "death_x": 5,
                        "death_y": 5,
                        "lineage_eve_id": 1,
                        "ts_ms": 1000,
                    }
                ),
            )
        )
        worker.enqueue_accepted_event(
            AppendEvent(
                "relation_history",
                1100,
                msgspec.msgpack.encode(
                    {
                        "ts_ms": 1100,
                        "event": "golden_couple",
                        "bond_type": "lover",
                        "entity_a": 1,
                        "entity_b": 2,
                        "soul_a": "ElderOne",
                        "soul_b": "PartnerTwo",
                    }
                ),
            )
        )
    finally:
        worker.shutdown_and_flush()

    ro = ReadOnlyPortalDB(db_path)
    conn = ro.connect_ro()
    assert conn is not None
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM append_events;")
    finally:
        conn.close()

    lb = ro.get_leaderboards(limit=10)
    assert lb["longevity"][0]["soulId"] == "ElderOne"  # type: ignore[index]
    assert lb["evergreen"][0]["totalYears"] == 60  # type: ignore[index]
    assert lb["bonds"][0]["goldenCoupleCount"] == 1  # type: ignore[index]

    hist = ro.query_history(page=1, page_size=500)
    assert hist["pageSize"] == 100  # Clamped to MAX_HISTORY_PAGE_SIZE
    assert hist["total"] == 1


import pytest  # noqa: E402


def test_internal_admin_and_web_portal_cookie_isolation_and_contracts(tmp_path: Path) -> None:
    db_path = tmp_path / "portal.sqlite"
    tsv_path = tmp_path / "accounts.tsv"
    store = AccountStore(tsv_path=tsv_path, require_local_auth=True)
    store.upsert_account("admin@test.local", "ADMINKEY", role=RoleLevel.ADMIN, soul_id="管理")

    worker = PersistenceWorker(db_path, flush_interval_sec=0.1)
    worker.start()
    try:

        async def _scenario() -> None:
            admin_srv = InternalAdminServer(
                host="127.0.0.1",
                port=0,
                admin_token="secret-internal-tok",  # noqa: S106
                persistence=worker,
                status_provider=lambda: AdminStatusSnapshot(tick=10, connections=1),
                account_store=store,
            )
            async with anyio.create_task_group() as tg:
                admin_port = int(await tg.start(admin_srv.serve))
                portal_srv = WebPortalServer(
                    host="127.0.0.1",
                    port=0,
                    db_path=db_path,
                    admin_port=admin_port,
                    admin_token="secret-internal-tok",  # noqa: S106
                    player_session_secret="player-secret-123",  # noqa: S106
                    admin_session_secret="admin-secret-456",  # noqa: S106
                    activation_tokens={"tok-1": "newbie@test.local"},
                )
                portal_port = int(await tg.start(portal_srv.serve))

                # 1. Missing/wrong token on InternalAdminServer -> 401
                s, _, _ = await _http_req(admin_port, "GET", "/internal/accounts")
                assert s == 401
                s, _, _ = await _http_req(
                    admin_port,
                    "GET",
                    "/internal/accounts",
                    headers={"x-internal-token": "wrong"},
                )
                assert s == 401

                # 2. Activate account via /api/activate
                s, _, body = await _http_req(
                    portal_port,
                    "POST",
                    "/api/activate",
                    json_body={"token": "tok-1", "soulId": "新灵魂", "key": "PLAYERKEY"},
                )
                assert s == 200 and body["soulId"] == "新灵魂"
                # Re-using one-time token fails
                s, _, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/activate",
                    json_body={"token": "tok-1", "soulId": "他灵魂"},
                )
                assert s == 400

                # 3. Player login -> gets ol_player_sess, blocked from admin APIs
                s, hdrs, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/portal/login",
                    json_body={"identifier": "新灵魂", "key": "PLAYERKEY"},
                )
                assert s == 200
                player_cookie = hdrs["set-cookie"].split(";", 1)[0]
                assert player_cookie.startswith(f"{PLAYER_COOKIE_NAME}=")

                s, _, _ = await _http_req(
                    portal_port, "GET", "/api/overview", headers={"cookie": player_cookie}
                )
                assert s == 401
                # Tampered cookie rejected
                s, _, _ = await _http_req(
                    portal_port,
                    "GET",
                    "/api/portal/me",
                    headers={"cookie": player_cookie + "tamper"},
                )
                assert s == 401

                # 4. Admin login -> gets ol_admin_sess, blocked from player-only APIs
                s, hdrs, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/admin/login",
                    json_body={"identifier": "admin@test.local", "key": "ADMINKEY"},
                )
                assert s == 200
                admin_cookie = hdrs["set-cookie"].split(";", 1)[0]
                assert admin_cookie.startswith(f"{ADMIN_COOKIE_NAME}=")

                s, _, _ = await _http_req(
                    portal_port, "GET", "/api/portal/me", headers={"cookie": admin_cookie}
                )
                assert s == 401

                # Cross-signing attempt: signing admin cookie with player secret fails
                _, forged = issue_session_cookie(
                    kind="admin",
                    subject="admin@test.local",
                    secret="player-secret-123",  # noqa: S106
                )
                s, _, _ = await _http_req(
                    portal_port, "GET", "/api/overview", headers={"cookie": forged.split(";", 1)[0]}
                )
                assert s == 401

                # 5. Admin <= 5 cap enforcement + portal modules + overview/audit/backup-status
                for idx in range(4):
                    s, _, _ = await _http_req(
                        portal_port,
                        "POST",
                        "/api/accounts/create",
                        headers={"cookie": admin_cookie},
                        json_body={"email": f"adm{idx}@test.local", "key": "K", "role": "admin"},
                    )
                    assert s == 200
                # 6th admin rejected
                s, _, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/accounts/create",
                    headers={"cookie": admin_cookie},
                    json_body={"email": "adm_extra@test.local", "key": "K", "role": "admin"},
                )
                assert s == 400

                s, _, mods = await _http_req(
                    portal_port,
                    "POST",
                    "/api/portal-modules",
                    headers={"cookie": admin_cookie},
                    json_body={
                        "modules": [
                            {"id": "rules", "title": "服规", "type": "markdown", "content": "OK"}
                        ]
                    },
                )
                assert s == 200 and len(mods["modules"]) == 1  # type: ignore[arg-type]

                s, _, ov = await _http_req(
                    portal_port, "GET", "/api/overview", headers={"cookie": admin_cookie}
                )
                assert s == 200 and "totalLives" in ov
                s, _, bk = await _http_req(
                    portal_port, "GET", "/api/backup-status", headers={"cookie": admin_cookie}
                )
                assert s == 200 and bk["status"] == "not_configured"

                tg.cancel_scope.cancel()

        anyio.run(_scenario)
    finally:
        worker.shutdown_and_flush()
