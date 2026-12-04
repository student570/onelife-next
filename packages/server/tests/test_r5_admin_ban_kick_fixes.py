"""Round 5 Track E server tests: /ban by post-login soul_id & key-rotation WS kick."""

from __future__ import annotations

from pathlib import Path

import msgspec
from onelife_schema import RoleLevel
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.admin_handlers import AdminRouteContext, dispatch_internal_admin_route
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.admin_ops import handle_admin_command
from onelife_server.world.entities import EntityTable


def test_r5_e2_ban_by_post_login_soul_id_kicks_online_player(tmp_path: Path) -> None:
    """Banning an account by a soul_id bound after login must still kick the online player."""
    store = AccountStore(tmp_path / "accounts.json")
    store.upsert_account(
        "admin@example.com", "admin-key-1234", role=RoleLevel.ADMIN, soul_id="SOUL_ADM"
    )
    store.upsert_account(
        "victim@example.com", "victim-key-1234", role=RoleLevel.PLAYER, soul_id="SOUL_NEW"
    )

    entities = EntityTable()
    admin = entities.spawn_player(
        1, "Admin", role=RoleLevel.ADMIN, soul_id="SOUL_ADM", account_email="admin@example.com"
    )
    # Victim logged in before binding SOUL_NEW, so entity.soul_id is None
    victim = entities.spawn_player(
        2, "Victim", role=RoleLevel.PLAYER, soul_id=None, account_email="victim@example.com"
    )

    per_session: dict[int, list[bytes]] = {}
    kicked_offline: list[int] = []
    dirty, kicked_sids = handle_admin_command(
        admin,
        "/ban SOUL_NEW",
        entities=entities,
        grid=None,  # type: ignore[arg-type]
        timing_wheel=None,  # type: ignore[arg-type]
        world_bundle=None,  # type: ignore[arg-type]
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _o, _t: 0,
        account_store=store,
        now_ms=1_000,
        per_session=per_session,
        append_events=[],
        changed_tiles_by_chunk={},
        kicked_eids_out=kicked_offline,
    )
    assert dirty is True
    assert victim.session_id in kicked_sids
    assert store.get_by_email("victim@example.com").status == "banned"  # type: ignore[union-attr]


def test_r5_e3_key_rotation_upsert_kicks_active_sessions(tmp_path: Path) -> None:
    """Key rotation via /internal/accounts/upsert must invoke kick_account_fn."""
    store = AccountStore(tmp_path / "accounts.json")
    store.upsert_account(
        "user@example.com", "old-key-123456", role=RoleLevel.PLAYER, soul_id="SOUL_U"
    )
    pw = PersistenceWorker(tmp_path / "world.db")
    pw.start()
    kicked: list[tuple[str, str | None]] = []
    try:
        ctx = AdminRouteContext(
            account_store=store,
            persistence=pw,
            kick_account_fn=lambda email, soul: kicked.append((email, soul)),
        )
        res = dispatch_internal_admin_route(
            "POST",
            "/internal/accounts/upsert",
            msgspec.json.encode(
                {"email": "user@example.com", "key": "new-key-987654", "partial": True}
            ),
            ctx,
        )
        assert res is not None
        status, resp = res
        assert status == 200 and resp.get("ok") is True
        assert ("user@example.com", "SOUL_U") in kicked
    finally:
        pw.shutdown_and_flush()
