"""Regression tests for the 4 web-portal security and reliability audit fixes."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import cast

import anyio
import h11
import msgspec
import pytest
from anyio.abc import SocketStream
from onelife_portal.cli import build_parser, create_portal_from_args
from onelife_portal.db_readonly import ReadOnlyPortalDB
from onelife_portal.server import WebPortalServer
from onelife_schema import RoleLevel
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.internal_admin import AdminStatusSnapshot, InternalAdminServer
from onelife_server.persistence.sqlite_writer import PersistenceWorker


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
        return (
            status,
            resp_hdrs,
            {str(k): v for k, v in cast(dict[object, object], raw_dec).items()},
        )
    return status, resp_hdrs, {}


def test_cli_activation_tokens_json_file_and_inline_args(tmp_path: Path) -> None:
    db_path = tmp_path / "portal.sqlite"
    tok_json = tmp_path / "tokens.json"
    tok_json.write_text(
        json.dumps({"tok-a": "a@local", "tok-override": "old@local"}), encoding="utf-8"
    )

    parser = build_parser()
    args = parser.parse_args(
        [
            "--db",
            str(db_path),
            "--admin-token",
            "adm-tok",
            "--activation-tokens-file",
            str(tok_json),
            "--activation-token",
            "tok-b=b@local",
            "--activation-token",
            "tok-override=new@local",
            "--activation-token-ttl",
            "1800",
        ]
    )
    portal = create_portal_from_args(args)
    loaded_emails = portal.activation_token_emails
    assert loaded_emails == {
        "tok-a": "a@local",
        "tok-b": "b@local",
        "tok-override": "new@local",
    }
    assert portal.activation_token_ttl_sec == 1800.0

    tok_lines = tmp_path / "tokens.txt"
    tok_lines.write_text("# comment\ntok-c=c@local\ntok-d\td@local\n", encoding="utf-8")
    args_lines = parser.parse_args(
        [
            "--db",
            str(db_path),
            "--admin-token",
            "adm-tok",
            "--activation-tokens-file",
            str(tok_lines),
        ]
    )
    portal_lines = create_portal_from_args(args_lines)
    assert portal_lines.activation_token_emails == {
        "tok-c": "c@local",
        "tok-d": "d@local",
    }

    bad_ttl = parser.parse_args(
        ["--db", str(db_path), "--admin-token", "adm-tok", "--activation-token-ttl", "0"]
    )
    with pytest.raises(ValueError, match="activation-token-ttl"):
        create_portal_from_args(bad_ttl)

    bad_pair = parser.parse_args(
        ["--db", str(db_path), "--admin-token", "adm-tok", "--activation-token", "missing-eq"]
    )
    with pytest.raises(ValueError, match="TOKEN=EMAIL"):
        create_portal_from_args(bad_pair)


def test_activate_5xx_preserves_token_and_200_consumes_it(tmp_path: Path) -> None:
    db_path = tmp_path / "activate.sqlite"
    calls: list[dict[str, object]] = []

    async def _scenario() -> None:
        async def _fake_admin(stream: SocketStream) -> None:
            conn = h11.Connection(h11.SERVER)
            body = bytearray()
            async with stream:
                while True:
                    ev = conn.next_event()
                    if ev is h11.NEED_DATA:
                        chunk = await stream.receive(4096)
                        if not chunk:
                            return
                        conn.receive_data(chunk)
                        continue
                    if isinstance(ev, h11.Data):
                        body.extend(ev.data)
                    elif isinstance(ev, h11.EndOfMessage):
                        break
                req_obj = cast(dict[str, object], json.loads(body.decode("utf-8")))
                calls.append(req_obj)
                if len(calls) == 1:
                    status_code = 503
                    resp_obj: dict[str, object] = {"error": "persistence_backpressure"}
                else:
                    status_code = 200
                    resp_obj = {
                        "ok": True,
                        "email": req_obj["email"],
                        "soulId": req_obj["soulId"],
                        "role": "player",
                        "status": "active",
                    }
                raw = json.dumps(resp_obj).encode("utf-8")
                hdrs = [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(raw)).encode("ascii")),
                    (b"connection", b"close"),
                ]
                await stream.send(
                    conn.send(h11.Response(status_code=status_code, headers=hdrs))
                    + conn.send(h11.Data(data=raw))
                    + conn.send(h11.EndOfMessage())
                )

        listener = await anyio.create_tcp_listener(local_host="127.0.0.1", local_port=0)
        sock_addr = listener.extra(anyio.abc.SocketAttribute.local_address)  # noqa: S610
        fake_admin_port = int(sock_addr[1])

        async with listener, anyio.create_task_group() as tg:
            tg.start_soon(listener.serve, _fake_admin)
            portal = WebPortalServer(
                host="127.0.0.1",
                port=0,
                db_path=db_path,
                admin_port=fake_admin_port,
                admin_token="tok-int",  # noqa: S106
                activation_tokens={"act-once": "player@local"},
            )
            portal_port = int(await tg.start(portal.serve))

            # First attempt hits upstream 503 -> token must be rolled back (not burned)
            s1, _, b1 = await _http_req(
                portal_port,
                "POST",
                "/api/activate",
                json_body={"token": "act-once", "soulId": "HeroSoul", "key": "SECRET1"},
            )
            assert s1 == 503 and b1.get("error") == "persistence_backpressure"

            # Second attempt succeeds with 200 -> token is now consumed
            s2, _, b2 = await _http_req(
                portal_port,
                "POST",
                "/api/activate",
                json_body={"token": "act-once", "soulId": "HeroSoul", "key": "SECRET1"},
            )
            assert s2 == 200 and b2.get("ok") is True and b2.get("soulId") == "HeroSoul"

            # Third attempt with same token must fail with 400
            s3, _, b3 = await _http_req(
                portal_port,
                "POST",
                "/api/activate",
                json_body={"token": "act-once", "soulId": "HeroSoul", "key": "SECRET1"},
            )
            assert s3 == 400 and b3.get("error") == "invalid_or_expired_token"

            tg.cancel_scope.cancel()

    anyio.run(_scenario)
    assert len(calls) == 2


def test_portal_full_capacity_returns_valid_http_503(tmp_path: Path) -> None:
    db_path = tmp_path / "busy.sqlite"

    async def _scenario() -> None:
        portal = WebPortalServer(
            host="127.0.0.1",
            port=0,
            db_path=db_path,
            admin_port=1,
            admin_token="tok-busy",  # noqa: S106
            max_concurrent_connections=1,
        )
        async with anyio.create_task_group() as tg:
            portal_port = int(await tg.start(portal.serve))
            # Occupy the sole connection slot with an incomplete HTTP request
            holder = await anyio.connect_tcp("127.0.0.1", portal_port)
            async with holder:
                await holder.send(b"GET /portal HTTP/1.1\r\n")
                await anyio.sleep(0.05)

                # Second client must receive a valid HTTP/1.1 503 JSON response
                st, hdrs, body = await _http_req(portal_port, "GET", "/portal")
                assert st == 503
                assert body == {"error": "server_busy"}
                assert hdrs.get("content-type", "").startswith("application/json")
                assert hdrs.get("retry-after") == "1"

            tg.cancel_scope.cancel()

    anyio.run(_scenario)


def test_admin_audit_actor_partial_update_and_session_revocation(tmp_path: Path) -> None:
    db_path = tmp_path / "audit_sess.sqlite"
    tsv_path = tmp_path / "accounts.tsv"
    store = AccountStore(tsv_path=tsv_path, require_local_auth=True)
    store.upsert_account("boss@local", "BOSSKEY", role=RoleLevel.ADMIN, soul_id="BossSoul")
    store.upsert_account("subadmin@local", "SUBKEY", role=RoleLevel.ADMIN, soul_id="SubSoul")
    store.upsert_account(
        "alice@local", "ALICEKEY", role=RoleLevel.PLAYER, soul_id="AliceSoul", note="vip"
    )

    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    worker.start()
    try:

        async def _scenario() -> None:
            admin_srv = InternalAdminServer(
                host="127.0.0.1",
                port=0,
                admin_token="int-tok-audit",  # noqa: S106
                persistence=worker,
                status_provider=lambda: AdminStatusSnapshot(tick=1, connections=0),
                account_store=store,
            )
            async with anyio.create_task_group() as tg:
                admin_port = int(await tg.start(admin_srv.serve))
                portal = WebPortalServer(
                    host="127.0.0.1",
                    port=0,
                    db_path=db_path,
                    admin_port=admin_port,
                    admin_token="int-tok-audit",  # noqa: S106
                    player_session_secret="p-sec",  # noqa: S106
                    admin_session_secret="a-sec",  # noqa: S106
                )
                portal_port = int(await tg.start(portal.serve))

                # Login primary admin, secondary admin, and player
                s, hdrs, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/admin/login",
                    json_body={"identifier": "boss@local", "key": "BOSSKEY"},
                )
                assert s == 200
                boss_cookie = hdrs["set-cookie"].split(";", 1)[0]

                s, hdrs, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/admin/login",
                    json_body={"identifier": "subadmin@local", "key": "SUBKEY"},
                )
                assert s == 200
                sub_cookie = hdrs["set-cookie"].split(";", 1)[0]

                s, hdrs, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/portal/login",
                    json_body={"identifier": "alice@local", "key": "ALICEKEY"},
                )
                assert s == 200
                alice_cookie_v0 = hdrs["set-cookie"].split(";", 1)[0]

                # 1. Partial update WITHOUT password: ban alice via /api/accounts/update
                s, _, upd_ban = await _http_req(
                    portal_port,
                    "POST",
                    "/api/accounts/update",
                    headers={"cookie": boss_cookie},
                    json_body={"email": "alice@local", "status": "banned"},
                )
                assert s == 200
                upd_acc = cast(dict[str, object], upd_ban["account"])
                assert upd_acc["status"] == "banned"
                assert upd_acc["soulId"] == "AliceSoul"
                assert upd_acc["note"] == "vip"

                # Unban alice without password -> old pre-ban cookie MUST STILL be revoked
                s, _, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/accounts/update",
                    headers={"cookie": boss_cookie},
                    json_body={"email": "alice@local", "status": "active"},
                )
                assert s == 200
                s, _, _ = await _http_req(
                    portal_port,
                    "GET",
                    "/api/portal/me",
                    headers={"cookie": alice_cookie_v0},
                )
                assert s == 401

                # 2. Alice re-logs in -> gets v1 cookie, then admin rotates Alice's password
                s, hdrs, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/portal/login",
                    json_body={"identifier": "alice@local", "key": "ALICEKEY"},
                )
                assert s == 200
                alice_cookie_v1 = hdrs["set-cookie"].split(";", 1)[0]
                s, _, _ = await _http_req(
                    portal_port, "GET", "/api/portal/me", headers={"cookie": alice_cookie_v1}
                )
                assert s == 200

                s, _, upd_pw = await _http_req(
                    portal_port,
                    "POST",
                    "/api/accounts/update",
                    headers={"cookie": boss_cookie},
                    json_body={"email": "alice@local", "key": "ALICEKEY_NEW"},
                )
                assert s == 200
                pw_acc = cast(dict[str, object], upd_pw["account"])
                assert pw_acc["soulId"] == "AliceSoul"
                assert pw_acc["note"] == "vip"

                # Old v1 session is immediately kicked after password change
                s, _, _ = await _http_req(
                    portal_port, "GET", "/api/portal/me", headers={"cookie": alice_cookie_v1}
                )
                assert s == 401

                # New login with rotated password succeeds
                s, hdrs, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/portal/login",
                    json_body={"identifier": "alice@local", "key": "ALICEKEY_NEW"},
                )
                assert s == 200
                alice_cookie_v2 = hdrs["set-cookie"].split(";", 1)[0]
                s, _, _ = await _http_req(
                    portal_port, "GET", "/api/portal/me", headers={"cookie": alice_cookie_v2}
                )
                assert s == 200

                # 3. Demote subadmin -> old admin session revoked even if re-promoted later
                s, _, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/accounts/update",
                    headers={"cookie": boss_cookie},
                    json_body={"email": "subadmin@local", "key": "SUBKEY", "role": "player"},
                )
                assert s == 200
                s, _, _ = await _http_req(
                    portal_port, "GET", "/api/overview", headers={"cookie": sub_cookie}
                )
                assert s == 401

                # 4. Update portal modules & verify GET /api/audit includes real actor
                s, _, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/portal-modules",
                    headers={"cookie": boss_cookie},
                    json_body={
                        "modules": [
                            {"id": "news", "title": "公告", "type": "markdown", "content": "Hi"}
                        ]
                    },
                )
                assert s == 200

                await anyio.sleep(0.15)
                s, _, audit_resp = await _http_req(
                    portal_port, "GET", "/api/audit?limit=20", headers={"cookie": boss_cookie}
                )
                assert s == 200
                items = cast(list[dict[str, object]], audit_resp["items"])
                assert len(items) >= 4
                for item in items:
                    assert item.get("actor") == "boss@local"

                tg.cancel_scope.cancel()

        anyio.run(_scenario)
    finally:
        worker.shutdown_and_flush()


def test_admin_partial_update_omits_key_for_supporting_upstream(tmp_path: Path) -> None:
    db_path = tmp_path / "partial_mock.sqlite"
    received_upserts: list[dict[str, object]] = []

    async def _scenario() -> None:
        async def _fake_admin(stream: SocketStream) -> None:
            conn = h11.Connection(h11.SERVER)
            req: h11.Request | None = None
            body = bytearray()
            async with stream:
                while True:
                    ev = conn.next_event()
                    if ev is h11.NEED_DATA:
                        chunk = await stream.receive(4096)
                        if not chunk:
                            return
                        conn.receive_data(chunk)
                        continue
                    if isinstance(ev, h11.Request):
                        req = ev
                    elif isinstance(ev, h11.Data):
                        body.extend(ev.data)
                    elif isinstance(ev, h11.EndOfMessage):
                        break
                assert req is not None
                target = req.target.decode("ascii")
                payload = cast(dict[str, object], json.loads(body.decode("utf-8"))) if body else {}
                if target == "/internal/auth/verify":
                    resp: dict[str, object] = {
                        "ok": True,
                        "email": "boss@local",
                        "role": "admin",
                        "soulId": "BossSoul",
                    }
                elif target == "/internal/accounts/get":
                    ident = str(payload.get("identifier", ""))
                    if ident == "boss@local":
                        resp = {
                            "ok": True,
                            "account": {
                                "email": "boss@local",
                                "role": "admin",
                                "status": "active",
                                "soulId": "BossSoul",
                                "note": "",
                            },
                        }
                    else:
                        resp = {
                            "ok": True,
                            "account": {
                                "email": "bob@local",
                                "role": "player",
                                "status": "active",
                                "soulId": "BobSoul",
                                "note": "old-note",
                            },
                        }
                elif target == "/internal/accounts/upsert":
                    received_upserts.append(payload)
                    resp = {"ok": True, "account": payload}
                else:
                    resp = {"ok": True}
                raw = json.dumps(resp).encode("utf-8")
                hdrs = [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(raw)).encode("ascii")),
                    (b"connection", b"close"),
                ]
                await stream.send(
                    conn.send(h11.Response(status_code=200, headers=hdrs))
                    + conn.send(h11.Data(data=raw))
                    + conn.send(h11.EndOfMessage())
                )

        listener = await anyio.create_tcp_listener(local_host="127.0.0.1", local_port=0)
        sock_addr = listener.extra(anyio.abc.SocketAttribute.local_address)  # noqa: S610
        fake_port = int(sock_addr[1])

        async with listener, anyio.create_task_group() as tg:
            tg.start_soon(listener.serve, _fake_admin)
            portal = WebPortalServer(
                host="127.0.0.1",
                port=0,
                db_path=db_path,
                admin_port=fake_port,
                admin_token="tok-mock",  # noqa: S106
            )
            portal_port = int(await tg.start(portal.serve))

            s, hdrs, _ = await _http_req(
                portal_port,
                "POST",
                "/api/admin/login",
                json_body={"identifier": "boss@local", "key": "BOSS"},
            )
            assert s == 200
            boss_cookie = hdrs["set-cookie"].split(";", 1)[0]

            # Update only note without sending key
            s, _, _ = await _http_req(
                portal_port,
                "POST",
                "/api/accounts/update",
                headers={"cookie": boss_cookie},
                json_body={"email": "bob@local", "note": "new-note"},
            )
            assert s == 200
            tg.cancel_scope.cancel()

    anyio.run(_scenario)
    assert len(received_upserts) == 1
    assert "key" not in received_upserts[0]
    assert received_upserts[0]["actor"] == "boss@local"
    assert received_upserts[0]["note"] == "new-note"
    assert received_upserts[0]["soulId"] == "BobSoul"
    assert received_upserts[0]["role"] == "player"


def test_db_readonly_enforces_scan_cap_and_sql_pagination(tmp_path: Path) -> None:
    db_path = tmp_path / "bounded.sqlite"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE append_events (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
        "event_type TEXT NOT NULL, ts_ms INTEGER NOT NULL, payload BLOB NOT NULL)"
    )
    for idx in range(250):
        conn.execute(
            "INSERT INTO append_events(event_type, ts_ms, payload) VALUES (?, ?, ?)",
            (
                "life_history",
                1000 + idx,
                msgspec.msgpack.encode(
                    {
                        "soul_id": f"Soul{idx % 10}",
                        "character_name": f"CHAR_{idx}",
                        "age_years": 10 + (idx % 50),
                        "is_eve": idx % 2 == 0,
                        "ts_ms": 1000 + idx,
                    }
                ),
            ),
        )
        conn.execute(
            "INSERT INTO append_events(event_type, ts_ms, payload) VALUES (?, ?, ?)",
            (
                "relation_history",
                2000 + idx,
                msgspec.msgpack.encode(
                    {
                        "soul_a": f"Soul{idx % 10}",
                        "soul_b": f"Peer{idx}",
                        "bond_type": "lover",
                        "event": "formed",
                        "ts_ms": 2000 + idx,
                    }
                ),
            ),
        )
    conn.commit()
    conn.close()

    db = ReadOnlyPortalDB(db_path, max_event_scan_rows=50)

    assert db.max_event_scan_rows == 50

    # Unfiltered query_history uses SQL LIMIT/OFFSET and caps totals at max_event_scan_rows
    h1 = db.query_history(page=1, page_size=10)
    h2 = db.query_history(page=2, page_size=10)
    assert h1["total"] == 50
    assert h1["relationsTotal"] == 50
    items1 = cast(list[dict[str, object]], h1["items"])
    items2 = cast(list[dict[str, object]], h2["items"])
    assert len(items1) == 10 and len(items2) == 10
    assert items1[0]["lifeId"] != items2[0]["lifeId"]

    # Out-of-range page beyond cap returns empty cleanly
    h_far = db.query_history(page=100, page_size=10)
    assert h_far["items"] == []
    assert h_far["relations"] == []

    # Filtered query, player stats, bond check, and leaderboards all respect the 50-row cap
    # Newest 50 rows are idx 200..249 (each Soul0..Soul9 appears 5 times)
    stats = db.get_player_stats("Soul0")
    assert stats["lifeCount"] == 5

    # Peer240 is within newest 50 rows -> bonded; Peer0 is outside newest 50 rows -> False
    assert db.are_souls_bonded("Soul0", "Peer240") is True
    assert db.are_souls_bonded("Soul0", "Peer0") is False

    lb = db.get_leaderboards(limit=10)
    summary = cast(dict[str, object], lb["summary"])
    assert summary["totalLives"] == 50
    assert summary["totalRelations"] == 50
