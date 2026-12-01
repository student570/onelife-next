"""Phase B web-portal tests: /admin/api prefix, 502 handling, db_readonly case & pagination."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import cast

import anyio
import msgspec
from onelife_portal.admin_client import InternalAdminClient
from onelife_portal.db_readonly import ReadOnlyPortalDB
from onelife_portal.pages import ACTIVATE_HTML, ADMIN_HTML, PORTAL_HTML


def _seed_db(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE append_events (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
        "event_type TEXT, ts_ms INTEGER, payload BLOB)"
    )
    lives = [
        {
            "soul_id": "SoulA",
            "character_name": "ALICE",
            "age_years": 25,
            "is_eve": True,
            "ts_ms": 1,
        },
        {
            "soul_id": "soula",
            "character_name": "ALICE2",
            "age_years": 40,
            "is_eve": False,
            "ts_ms": 2,
        },
    ]
    for life in lives:
        conn.execute(
            "INSERT INTO append_events(event_type, ts_ms, payload) VALUES (?, ?, ?)",
            ("life_history", life["ts_ms"], msgspec.msgpack.encode(life)),
        )
    rels = [
        {
            "soul_a": "SoulA",
            "soul_b": f"Peer{i}",
            "bond_type": "lover",
            "event": "formed",
            "ts_ms": i,
        }
        for i in range(5)
    ]
    for rel in rels:
        conn.execute(
            "INSERT INTO append_events(event_type, ts_ms, payload) VALUES (?, ?, ?)",
            ("relation_history", rel["ts_ms"], msgspec.msgpack.encode(rel)),
        )
    conn.commit()
    conn.close()


def test_db_readonly_case_aggregation_and_relation_pagination(tmp_path: Path) -> None:
    db_path = tmp_path / "world.sqlite"
    _seed_db(db_path)
    db = ReadOnlyPortalDB(db_path)

    boards = db.get_leaderboards(limit=10)
    longevity = cast(list[dict[str, object]], boards["longevity"])
    assert len(longevity) == 1
    assert longevity[0]["totalLives"] == 2
    assert longevity[0]["totalYears"] == 65
    assert longevity[0]["bestAge"] == 40

    h1 = db.query_history(page=1, page_size=2)
    h2 = db.query_history(page=2, page_size=2)
    r1 = cast(list[dict[str, object]], h1["relations"])
    r2 = cast(list[dict[str, object]], h2["relations"])
    assert len(r1) == 2 and len(r2) == 2
    assert r1[0]["soulB"] != r2[0]["soulB"]


def test_admin_client_unreachable_returns_502() -> None:
    async def _run() -> tuple[int, dict[str, object]]:
        client = InternalAdminClient(admin_port=1, admin_token="tok")  # noqa: S106
        return await client.request_json("GET", "/internal/overview")

    status, resp = anyio.run(_run)
    assert status == 502
    assert resp["error"] in ("admin_server_unreachable", "admin_server_error")


def test_portal_pages_have_interactive_fetch() -> None:
    for html in (PORTAL_HTML, ACTIVATE_HTML, ADMIN_HTML):
        assert "fetch(" in html
        assert "<script>" in html
