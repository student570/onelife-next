"""Regression tests for admin command normalization, /tp <player>, and multiline /help."""

from __future__ import annotations

from pathlib import Path

import msgspec
from onelife_schema import (
    AdminCommand,
    AdminResponse,
    ChatEvent,
    RoleLevel,
    SayChat,
    ServerWorldBundle,
    TileDelta,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.admin_ops import ADMIN_COMMAND_HELP, handle_admin_command
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.entities import EntityTable
from onelife_server.world.social_ops import SocialManager
from onelife_server.world.social_ops_dispatch import (
    PLAYER_COMMAND_HELP,
    dispatch_chat_social_admin,
)
from onelife_server.world.timing_wheel import DecayTimingWheel


def _setup_world(
    tmp_path: Path,
) -> tuple[
    EntityTable,
    ChunkGrid,
    DecayTimingWheel,
    ServerWorldBundle,
    AccountStore,
    SocialManager,
]:
    entities = EntityTable()
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    bundle = ServerWorldBundle(
        schema_version=1,
        data_version=1,
        source_commit="test",
        objects={},
        transitions=(),
        categories={},
        ground_heat={},
    )
    accounts = AccountStore(tmp_path / "accounts.sqlite3")
    social = SocialManager()
    return entities, grid, wheel, bundle, accounts, social


def test_admin_auto_slash_fullwidth_and_tp_player(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, _ = _setup_world(tmp_path)
    admin = entities.spawn_player(
        session_id=10,
        identifier="id_admin",
        role=RoleLevel.ADMIN,
        x=0,
        y=0,
        age=20.0,
        character_name="AdminOne",
    )
    entities.spawn_player(
        session_id=20,
        identifier="id_bob",
        role=RoleLevel.PLAYER,
        x=15,
        y=-8,
        age=20.0,
        character_name="Bob",
    )

    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    handle_admin_command(
        admin,
        "who",
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _o, _m: 0,
        account_store=accounts,
        now_ms=1000,
        per_session=per_session,
        append_events=append_events,
        changed_tiles_by_chunk=changed,
    )
    resp_who = msgspec.msgpack.decode(per_session[10][-1], type=AdminResponse)
    assert resp_who.ok and "Bob" in resp_who.text

    dirty, _ = handle_admin_command(
        admin,
        "／tp　Bob",
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _o, _m: 0,
        account_store=accounts,
        now_ms=2000,
        per_session=per_session,
        append_events=append_events,
        changed_tiles_by_chunk=changed,
    )
    resp_tp = msgspec.msgpack.decode(per_session[10][-1], type=AdminResponse)
    assert dirty and resp_tp.ok
    assert (admin.x, admin.y) == (15, -8)
    assert "Bob" in resp_tp.text


def test_multiline_help_and_fullwidth_say_chat(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, social = _setup_world(tmp_path)
    entities.spawn_player(
        session_id=10,
        identifier="id_admin",
        role=RoleLevel.ADMIN,
        x=0,
        y=0,
        age=20.0,
        character_name="AdminOne",
    )
    entities.spawn_player(
        session_id=20,
        identifier="id_alice",
        role=RoleLevel.PLAYER,
        x=1,
        y=1,
        age=20.0,
        character_name="Alice",
    )

    assert "\n" in PLAYER_COMMAND_HELP
    assert "\n" in ADMIN_COMMAND_HELP

    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    dispatch_chat_social_admin(
        [
            (10, SayChat(text="／help")),
            (20, SayChat(text="／help")),
            (10, AdminCommand(raw_command="pos")),
        ],
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _o, _m: 0,
        account_store=accounts,
        social=social,
        now_ms=1000,
        per_session=per_session,
        append_events=append_events,
        changed_tiles_by_chunk=changed,
    )

    admin_help_evt = msgspec.msgpack.decode(per_session[10][0], type=ChatEvent)
    assert admin_help_evt.is_system
    assert "可用指令列表:\n" in admin_help_evt.text
    assert "\n管理指令列表:\n" in admin_help_evt.text

    player_help_evt = msgspec.msgpack.decode(per_session[20][0], type=ChatEvent)
    assert player_help_evt.is_system
    assert "可用指令列表:\n" in player_help_evt.text
    assert "管理指令列表:" not in player_help_evt.text

    pos_resp = msgspec.msgpack.decode(per_session[10][1], type=AdminResponse)
    assert pos_resp.ok and "(0, 0)" in pos_resp.text
