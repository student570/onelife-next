"""Tests for admin heal/give routing, validation, and social command branches."""

from __future__ import annotations

from pathlib import Path

import msgspec
from onelife_schema import (
    AdminResponse,
    ChatEvent,
    RoleLevel,
    SocialCommand,
    SocialUpdate,
    TileDelta,
    TransitionRule,
    decode_server_msg,
)
from onelife_server.world.admin_ops import handle_admin_command
from onelife_server.world.chunk_grid import ChunkCoord, TileState
from onelife_server.world.entities import PlayerEntity

from packages.server.tests.test_commands_and_emotes_fix_helpers import (
    chat_texts as _chat_texts,
)
from packages.server.tests.test_commands_and_emotes_fix_helpers import (
    dispatch_cmd as _dispatch,
)
from packages.server.tests.test_commands_and_emotes_fix_helpers import (
    make_env as _make_env,
)
from packages.server.tests.test_commands_and_emotes_fix_helpers import (
    make_obj as _obj,
)
from packages.server.tests.test_commands_and_emotes_fix_helpers import (
    spawn_player as _spawn,
)


def test_admin_heal_bandage_vs_empty_hand_routing(tmp_path: Path) -> None:
    entities, grid, wheel, base_bundle, accounts, social, advanced = _make_env(tmp_path)
    bundle = msgspec.structs.replace(
        base_bundle,
        objects={**base_bundle.objects, 1378: _obj(1378, "Sterile Wool Pad")},
    )
    admin = entities.spawn_player(
        1, "admin", x=0, y=0, age=25.0, role=RoleLevel.ADMIN, character_name="GM"
    )
    admin.max_food = 20
    admin.food = 5
    admin.bleeding_until_ms = 50_000
    admin.bleed_lethal_at_ms = 50_000
    admin.held_object_id = 1378

    # Holding bandage -> /bandage runs bandage logic (consumes bandage, does not restore food)
    dirty_b, out_b = _dispatch(
        1,
        "/bandage",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
        now_ms=10_000,
    )
    assert dirty_b is True
    assert admin.held_object_id == 0
    assert admin.bleed_lethal_at_ms == 0
    assert admin.food == 5
    assert any("包扎止血" in t for t in _chat_texts(out_b, 1))

    # Empty hand -> /heal falls back to admin full heal
    admin.bleeding_until_ms = 50_000
    admin.bleed_lethal_at_ms = 50_000
    dirty_a, out_a = _dispatch(
        1,
        "/heal",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
        now_ms=10_000,
    )
    assert dirty_a is True
    assert admin.food == admin.max_food
    assert admin.bleed_lethal_at_ms == 0
    resps = [m for m in out_a.get(1, []) if isinstance(m, AdminResponse)]
    assert resps and resps[0].ok is True


def test_social_rel_silent_and_find_soul_status_message(tmp_path: Path) -> None:
    entities, _grid, _wheel, _bundle, _accounts, social, _advanced = _make_env(tmp_path)
    p1 = _spawn(entities, 1, "p1", name="ALICE", x=0, y=0, age=20.0, soul_id="SoulAlice")
    p2 = _spawn(entities, 2, "p2", name="BOB", x=3, y=-2, age=20.0, soul_id="SoulBob")

    social.handle_command(
        p1, SocialCommand(op="invite", bond_type="bro", target="BOB"), entities, 1000, {}, []
    )
    social.handle_command(p2, SocialCommand(op="accept"), entities, 1100, {}, [])

    # op == "rel": pushes SocialUpdate only, no ChatEvent spam
    ps_rel: dict[int, list[bytes]] = {}
    social.handle_command(p1, SocialCommand(op="rel"), entities, 1200, ps_rel, [])
    rel_msgs = [decode_server_msg(raw) for raw in ps_rel.get(1, [])]
    assert any(isinstance(m, SocialUpdate) and len(m.bonds) == 1 for m in rel_msgs)
    assert not any(isinstance(m, ChatEvent) for m in rel_msgs)

    # op == "find": echoes result via SocialUpdate.status_message
    ps_find: dict[int, list[bytes]] = {}
    social.handle_command(p1, SocialCommand(op="find"), entities, 1300, ps_find, [])
    find_msgs = [decode_server_msg(raw) for raw in ps_find.get(1, [])]
    find_updates = [m for m in find_msgs if isinstance(m, SocialUpdate)]
    assert find_updates and "BOB(+3,-2)" in find_updates[0].status_message

    # op == "soul": echoes result via SocialUpdate.status_message
    ps_soul: dict[int, list[bytes]] = {}
    social.handle_command(p1, SocialCommand(op="soul"), entities, 1400, ps_soul, [])
    soul_msgs = [decode_server_msg(raw) for raw in ps_soul.get(1, [])]
    soul_updates = [m for m in soul_msgs if isinstance(m, SocialUpdate)]
    assert soul_updates and "SoulAlice" in soul_updates[0].status_message


def test_admin_give_into_hand_or_ground_fallback(tmp_path: Path) -> None:
    entities, grid, wheel, base_bundle, accounts, _social, _advanced = _make_env(tmp_path)
    bundle = msgspec.structs.replace(
        base_bundle,
        objects={**base_bundle.objects, 31: _obj(31, "Wild Gooseberry")},
    )
    admin = entities.spawn_player(
        1, "admin", x=5, y=5, age=25.0, role=RoleLevel.ADMIN, character_name="GM"
    )

    # Empty hand -> /give puts object directly in hand and marks entity dirty
    ps1: dict[int, list[bytes]] = {}
    changed1: dict[ChunkCoord, list[TileDelta]] = {}
    dirty1, _ = handle_admin_command(
        admin,
        "/give 31",
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda x, y, oid, _ts: (
            grid.set_tile(x, y, TileState(object_id=oid)),
            0,
        )[1],
        account_store=accounts,
        now_ms=1000,
        per_session=ps1,
        append_events=[],
        changed_tiles_by_chunk=changed1,
    )
    assert dirty1 is True
    assert admin.held_object_id == 31
    assert changed1 == {}
    r1 = [decode_server_msg(raw) for raw in ps1.get(1, [])]
    assert any(isinstance(m, AdminResponse) and m.ok for m in r1)

    # Already holding item -> /give falls back to spawning on nearby ground tile
    ps2: dict[int, list[bytes]] = {}
    changed2: dict[ChunkCoord, list[TileDelta]] = {}
    dirty2, _ = handle_admin_command(
        admin,
        "/give 31",
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda x, y, oid, _ts: (
            grid.set_tile(x, y, TileState(object_id=oid)),
            0,
        )[1],
        account_store=accounts,
        now_ms=1000,
        per_session=ps2,
        append_events=[],
        changed_tiles_by_chunk=changed2,
    )
    assert dirty2 is False
    assert admin.held_object_id == 31
    assert grid.get_tile(6, 5).object_id == 31
    assert any(delta.object_id == 31 for deltas in changed2.values() for delta in deltas)


def test_social_accept_and_decline_failure_branches_emit_social_update(tmp_path: Path) -> None:
    entities, _grid, _wheel, _bundle, _accounts, social, _advanced = _make_env(tmp_path)
    p1 = _spawn(entities, 1, "p1", name="ALICE", x=0, y=0, age=20.0, soul_id="SoulA")
    p2 = _spawn(entities, 2, "p2", name="BOB", x=1, y=0, age=20.0, soul_id="SoulB")

    def _run_cmd(
        actor: PlayerEntity, op: str, now_ms: int
    ) -> tuple[list[ChatEvent], list[SocialUpdate]]:
        ps: dict[int, list[bytes]] = {}
        social.handle_command(actor, SocialCommand(op=op), entities, now_ms, ps, [])
        decoded = [decode_server_msg(raw) for raw in ps.get(actor.session_id, [])]
        chats = [m for m in decoded if isinstance(m, ChatEvent)]
        updates = [m for m in decoded if isinstance(m, SocialUpdate)]
        return chats, updates

    # 1. accept with no pending invite
    chats1, upd1 = _run_cmd(p2, "accept", 1_000)
    assert chats1 and upd1 and upd1[0].status_message == chats1[0].text

    # 2. decline with no pending invite
    chats2, upd2 = _run_cmd(p2, "decline", 1_000)
    assert chats2 and upd2 and upd2[0].status_message == chats2[0].text

    # 3. accept with expired invite
    social.handle_command(
        p1, SocialCommand(op="invite", bond_type="bro", target="BOB"), entities, 1_000, {}, []
    )
    chats3, upd3 = _run_cmd(p2, "accept", 1_000_000)
    assert chats3 and upd3 and "过期" in upd3[0].status_message

    # 4. decline with expired invite
    social.handle_command(
        p1, SocialCommand(op="invite", bond_type="bro", target="BOB"), entities, 2_000, {}, []
    )
    chats4, upd4 = _run_cmd(p2, "decline", 2_000_000)
    assert chats4 and upd4 and "过期" in upd4[0].status_message

    # 5. accept when inviter went offline
    social.handle_command(
        p1, SocialCommand(op="invite", bond_type="bro", target="BOB"), entities, 3_000, {}, []
    )
    p1.session_id = 0
    chats5, upd5 = _run_cmd(p2, "accept", 3_100)
    assert chats5 and upd5 and "离线" in upd5[0].status_message
    p1.session_id = 1

    # 6. accept when can_form_bond fails (e.g., age dropped below 14 for lover)
    social.handle_command(
        p1, SocialCommand(op="invite", bond_type="lover", target="BOB"), entities, 4_000, {}, []
    )
    p2.age = 10.0
    chats6, upd6 = _run_cmd(p2, "accept", 4_100)
    assert chats6 and upd6 and "无法结缘" in upd6[0].status_message


def test_admin_give_validation_decay_eta_and_spawn_floor(tmp_path: Path) -> None:
    entities, grid, wheel, base_bundle, accounts, _social, _advanced = _make_env(tmp_path)
    perm_obj = msgspec.structs.replace(_obj(201, "Stone Wall"), permanent=True)
    floor_obj = msgspec.structs.replace(_obj(202, "Pine Floor"), floor=True)
    decay_obj = _obj(203, "Hot Coal")
    decay_rule = TransitionRule(
        actor=-1,
        target=203,
        new_actor=0,
        new_target=0,
        auto_decay_seconds=12,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
        move=0,
        desired_move_dist=1,
    )
    floor_decay_rule = TransitionRule(
        actor=-1,
        target=202,
        new_actor=0,
        new_target=0,
        auto_decay_seconds=30,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
        move=0,
        desired_move_dist=1,
    )
    bundle = msgspec.structs.replace(
        base_bundle,
        objects={
            **base_bundle.objects,
            201: perm_obj,
            202: floor_obj,
            203: decay_obj,
        },
        transitions=(decay_rule, floor_decay_rule),
    )
    admin = entities.spawn_player(
        1, "admin", x=5, y=5, age=25.0, role=RoleLevel.ADMIN, character_name="GM"
    )

    def _run(
        raw: str, now_ms: int = 10_000
    ) -> tuple[bool, list[object], dict[ChunkCoord, list[TileDelta]]]:
        ps: dict[int, list[bytes]] = {}
        changed: dict[ChunkCoord, list[TileDelta]] = {}
        dirty, _ = handle_admin_command(
            admin,
            raw,
            entities=entities,
            grid=grid,
            timing_wheel=wheel,
            world_bundle=bundle,
            world_seed=1,
            schedule_tile_fn=lambda x, y, oid, _ts: (
                grid.set_tile(x, y, TileState(object_id=oid)),
                0,
            )[1],
            account_store=accounts,
            now_ms=now_ms,
            per_session=ps,
            append_events=[],
            changed_tiles_by_chunk=changed,
        )
        return dirty, [decode_server_msg(b) for b in ps.get(1, [])], changed

    # 1. /give rejects permanent object
    dirty_p, msgs_p, _ = _run("/give 201")
    assert dirty_p is False
    assert admin.held_object_id == 0
    assert any(isinstance(m, AdminResponse) and not m.ok for m in msgs_p)

    # 2. /give rejects floor object
    dirty_f, msgs_f, _ = _run("/give 202")
    assert dirty_f is False
    assert admin.held_object_id == 0
    assert any(isinstance(m, AdminResponse) and not m.ok for m in msgs_f)

    # 3. /give decaying item initializes held_decay_eta_ms
    dirty_d, msgs_d, _ = _run("/give 203", now_ms=10_000)
    assert dirty_d is True
    assert admin.held_object_id == 203
    assert admin.held_decay_eta_ms == 10_000 + 12_000
    assert any(isinstance(m, AdminResponse) and m.ok for m in msgs_d)

    # 4. /spawn floor object writes to tile.floor_id and preserves existing object_id
    grid.set_tile(6, 5, TileState(object_id=203))
    dirty_sf, msgs_sf, changed_sf = _run("/spawn 202", now_ms=10_000)
    assert dirty_sf is False
    assert any(isinstance(m, AdminResponse) and m.ok for m in msgs_sf)
    t_after = grid.get_tile(6, 5)
    assert t_after.floor_id == 202
    assert t_after.object_id == 203
    assert t_after.floor_decay_eta_ms == 10_000 + 30_000
    assert any(
        d.x == 6 and d.y == 5 and d.floor_id == 202 and d.object_id == 203
        for deltas in changed_sf.values()
        for d in deltas
    )

    # 5. /spawn floor on tile that already has a floor returns error without overwriting
    dirty_sf2, msgs_sf2, changed_sf2 = _run("/spawn 202", now_ms=11_000)
    assert dirty_sf2 is False
    assert any(isinstance(m, AdminResponse) and not m.ok for m in msgs_sf2)
    assert changed_sf2 == {}
    assert grid.get_tile(6, 5).floor_id == 202
