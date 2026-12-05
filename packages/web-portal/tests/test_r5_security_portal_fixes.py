"""Round 5 Track E web-portal tests: dissolved bonds, modules filter, bind-soul & CLI flag."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import cast

import anyio
import msgspec
import pytest
from onelife_portal.cli import build_parser, create_portal_from_args
from onelife_portal.db_leaderboards import build_leaderboard_snapshot
from onelife_portal.db_readonly import ReadOnlyPortalDB
from onelife_portal.server import WebPortalServer
from onelife_portal.sessions import issue_session_cookie


def _make_rel_db(db_path: Path, events: list[tuple[int, dict[str, object]]]) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE append_events ("
        "seq INTEGER PRIMARY KEY AUTOINCREMENT, event_type TEXT NOT NULL, "
        "ts_ms INTEGER NOT NULL, payload BLOB NOT NULL)"
    )
    for ts_ms, rec in events:
        conn.execute(
            "INSERT INTO append_events (event_type, ts_ms, payload) VALUES (?, ?, ?)",
            ("relation_history", ts_ms, msgspec.msgpack.encode(rec)),
        )
    conn.commit()
    conn.close()


def test_r5_e1_dissolved_bonds_revoke_history_access_and_leaderboard_counts(tmp_path: Path) -> None:
    """Dissolved bonds must return False in are_souls_bonded and not count in uniquePartners."""
    db_path = tmp_path / "world.db"
    _make_rel_db(
        db_path,
        [
            (
                1000,
                {"event": "formed", "bond_type": "bestie", "soul_a": "SOUL_A", "soul_b": "SOUL_B"},
            ),
            (
                2000,
                {
                    "event": "dissolved",
                    "bond_type": "bestie",
                    "soul_a": "SOUL_A",
                    "soul_b": "SOUL_B",
                },
            ),
            (
                3000,
                {"event": "formed", "bond_type": "lover", "soul_a": "SOUL_A", "soul_b": "SOUL_C"},
            ),
        ],
    )
    ro = ReadOnlyPortalDB(db_path)
    assert ro.are_souls_bonded("SOUL_A", "SOUL_B") is False
    assert ro.are_souls_bonded("SOUL_A", "SOUL_C") is True

    # Re-forming after dissolve restores access
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO append_events (event_type, ts_ms, payload) VALUES (?, ?, ?)",
        (
            "relation_history",
            4000,
            msgspec.msgpack.encode(
                {"event": "formed", "bond_type": "bestie", "soul_a": "SOUL_A", "soul_b": "SOUL_B"}
            ),
        ),
    )
    conn.commit()
    conn.close()
    assert ro.are_souls_bonded("SOUL_A", "SOUL_B") is True

    # Leaderboard: a dissolved-only event must NOT increment uniquePartners
    snap = build_leaderboard_snapshot(
        [],
        [
            (
                1,
                1000,
                {"event": "dissolved", "bond_type": "bestie", "soul_a": "S1", "soul_b": "S2"},
            ),
        ],
        max_limit=20,
    )
    bonds = cast(list[dict[str, object]], snap["bonds"])
    for row in bonds:
        assert row["uniquePartners"] == 0


def test_r5_e6_cli_trust_cloudflare_flag(tmp_path: Path) -> None:
    """onelife-portal CLI exposes --trust-cloudflare and forwards it to WebPortalServer."""
    parser = build_parser()
    args = parser.parse_args(
        [
            "--db",
            str(tmp_path / "w.db"),
            "--admin-token",
            "tok123",
            "--trust-proxy-headers",
            "--trust-cloudflare",
        ]
    )
    assert args.trust_cloudflare is True
    portal = create_portal_from_args(args)
    assert portal._trust_cloudflare is True  # pyright: ignore[reportPrivateUsage]


@pytest.mark.anyio
async def test_r5_e4_e5_modules_filter_and_bind_soul_whitelist(tmp_path: Path) -> None:
    """Portal modules filters enabled=false; bind-soul strips note/createdAtMs."""
    db_path = tmp_path / "world.db"
    _make_rel_db(db_path, [])

    class _FakeAdmin:
        async def request_json(
            self, method: str, path: str, payload: dict[str, object] | None = None
        ) -> tuple[int, dict[str, object]]:
            if path == "/internal/portal-modules":
                return 200, {
                    "modules": [
                        {"id": "m1", "title": "Public", "enabled": True},
                        {"id": "m2", "title": "Draft", "enabled": False},
                    ]
                }
            if path == "/internal/accounts/get":
                return 200, {
                    "account": {
                        "email": "p@example.com",
                        "soulId": None,
                        "role": "player",
                        "status": "active",
                        "note": "SECRET ADMIN NOTE",
                        "createdAtMs": 123456789,
                    }
                }
            if path == "/internal/bind-soul":
                return 200, {
                    "ok": True,
                    "email": "p@example.com",
                    "soulId": "明月",
                    "account": {
                        "email": "p@example.com",
                        "soulId": "明月",
                        "role": "player",
                        "status": "active",
                        "note": "SECRET ADMIN NOTE",
                        "createdAtMs": 123456789,
                    },
                }
            return 404, {"error": "not_found"}

    portal = WebPortalServer(
        host="127.0.0.1",
        port=0,
        db_path=db_path,
        admin_port=1,
        admin_token="tok",  # noqa: S106
        player_session_secret="psec",  # noqa: S106
        admin_session_secret="asec",  # noqa: S106
    )
    portal._admin_client = _FakeAdmin()  # type: ignore[assignment]  # pyright: ignore[reportPrivateUsage]
    cookie = issue_session_cookie(
        kind="player",
        subject="p@example.com",
        secret="psec",  # noqa: S106
        secure=False,
    )[1].split(";")[0]

    import h11

    async def _http(req_bytes: bytes, port: int) -> tuple[int, dict[str, object]]:
        stream = await anyio.connect_tcp("127.0.0.1", port)
        client = h11.Connection(h11.CLIENT)
        status_code = 0
        body_parts: list[bytes] = []
        async with stream:
            await stream.send(req_bytes)
            while True:
                try:
                    data = await stream.receive(4096)
                except anyio.EndOfStream:
                    break
                if not data:
                    break
                client.receive_data(data)
                done = False
                while True:
                    ev = client.next_event()
                    if ev is h11.NEED_DATA:
                        break
                    if isinstance(ev, h11.Response):
                        status_code = ev.status_code
                    elif isinstance(ev, h11.Data):
                        body_parts.append(bytes(ev.data))
                    elif isinstance(ev, h11.EndOfMessage):
                        done = True
                        break
                if done:
                    break
        return status_code, msgspec.json.decode(b"".join(body_parts))

    async with anyio.create_task_group() as tg:
        bound_port = await tg.start(portal.serve)
        st_m, body_m = await _http(
            b"GET /api/portal/modules HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n",
            bound_port,
        )
        assert st_m == 200
        mods = cast(list[dict[str, object]], body_m["modules"])
        assert [m["id"] for m in mods] == ["m1"]

        payload = b'{"soulId":"\xe6\x98\x8e\xe6\x9c\x88"}'
        req_bind = (
            b"POST /api/portal/bind-soul HTTP/1.1\r\n"
            b"Host: 127.0.0.1:" + str(bound_port).encode() + b"\r\n"
            b"Origin: http://127.0.0.1:" + str(bound_port).encode() + b"\r\n"
            b"Content-Type: application/json\r\n"
            b"Cookie: " + cookie.encode() + b"\r\n"
            b"Content-Length: " + str(len(payload)).encode() + b"\r\n"
            b"Connection: close\r\n\r\n" + payload
        )
        st_b, body_b = await _http(req_bind, bound_port)
        assert st_b == 200 and body_b["ok"] is True
        acc = cast(dict[str, object], body_b["account"])
        assert "note" not in acc and "createdAtMs" not in acc
        assert acc == {
            "email": "p@example.com",
            "soulId": "明月",
            "role": "player",
            "status": "active",
        }
        tg.cancel_scope.cancel()
