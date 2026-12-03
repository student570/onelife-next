"""Regression tests for CLI activation tokens, 5xx rollback, 503 capacity, and DB scan cap."""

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
