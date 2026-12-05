"""Round 3 regression tests for core interaction and container module boundary fixes."""

from __future__ import annotations

from collections.abc import Mapping

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
)
from onelife_server.core.step_helpers import absorb_overflow_into_container_with_subs
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index

from packages.server.tests.test_physiology_net_audit_fixes_helpers import obj as _base_obj
from packages.server.tests.test_physiology_net_audit_fixes_helpers import rule as _base_rule


def _obj(
    oid: int,
    name: str = "Obj",
    *,
    blocks_walking: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    wall_layer: bool = False,
    floor: bool = False,
    num_slots: int = 0,
    slot_size: float = 1.0,
    slots_locked: bool = False,
    containable: bool = True,
    contain_size: float = 1.0,
    is_use_dummy: bool = False,
    use_dummy_parent: int = 0,
    deadly_distance: int = 0,
    use_distance: int = 1,
) -> ServerObjectDef:
    return msgspec.structs.replace(
        _base_obj(
            oid,
            name,
            blocks_walking=blocks_walking,
            num_slots=num_slots,
            containable=containable,
        ),
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        wall_layer=wall_layer,
        floor=floor,
        slot_size=slot_size,
        slots_locked=slots_locked,
        contain_size=contain_size,
        is_use_dummy=is_use_dummy,
        use_dummy_parent=use_dummy_parent,
        deadly_distance=deadly_distance,
        use_distance=use_distance,
    )


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    last_use_actor: bool = False,
    move: int = 0,
    desired_move_dist: int = 0,
) -> TransitionRule:
    return msgspec.structs.replace(
        _base_rule(actor, target, new_actor, new_target),
        last_use_actor=last_use_actor,
        move=move,
        desired_move_dist=desired_move_dist,
    )


def _bundle(
    objects: Mapping[int, ServerObjectDef], transitions: tuple[TransitionRule, ...] = ()
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="round3-test",
        objects=dict(objects),
        categories={},
        transitions=transitions,
        ground_heat={0: 0.0},
    )


def test_01_pvp_projectile_drop_blocked_by_diagonal_double_wall() -> None:
    objs = {
        10: _obj(10, "BowWithArrow", deadly_distance=4, use_distance=4),
        11: _obj(11, "EmptyBow"),
        12: _obj(12, "Arrow"),
        13: _obj(13, "Wall", wall_layer=True, blocks_walking=True),
        14: _obj(14, "Occupied"),
    }
    bundle = _bundle(objs, (_rule(10, 0, 11, 12, last_use_actor=True),))
    t_idx = build_transition_index(bundle.transitions)
    attacker = PlayerSnapshot(1, 0, 0, 1, held_object_id=10, age=20.0)
    victim = PlayerSnapshot(2, 3, 0, 1, held_object_id=0, age=20.0)

    # All neighbors around (3, 0) are occupied/walled except (4, 1), which is sealed by
    # diagonal double walls at (4, 0) and (3, 1).
    sealed_tiles: dict[tuple[int, int], TileSnapshot] = {
        (3 + dx, dy): TileSnapshot(object_id=14)
        for dy in (-1, 0, 1)
        for dx in (-1, 0, 1)
        if (dx, dy) != (1, 1)
    }
    sealed_tiles[(4, 0)] = TileSnapshot(object_id=13)
    sealed_tiles[(3, 1)] = TileSnapshot(object_id=13)

    d_sealed = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=3, y=0)),),
        players={1: attacker, 2: victim},
        tiles=sealed_tiles,
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_sealed.combat_injuries) == 1
    assert not d_sealed.tile_changes

    # Removing one corner wall allows the projectile to fall on (4, 1) (dist 4 from shooter)
    open_tiles = dict(sealed_tiles)
    open_tiles[(4, 0)] = TileSnapshot(object_id=14)
    d_open = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="use", x=3, y=0)),),
        players={1: attacker, 2: victim},
        tiles=open_tiles,
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_open.combat_injuries) == 1
    assert len(d_open.tile_changes) == 1
    assert (d_open.tile_changes[0].x, d_open.tile_changes[0].y) == (4, 1)
    assert d_open.tile_changes[0].new_object_id == 12


def test_02_handle_use_floor_placement_blocked_on_empty_blocked_tile() -> None:
    objs = {
        20: _obj(20, "FloorStake"),
        21: _obj(21, "StoneFloor", floor=True),
        22: _obj(22, "WideRock", blocks_walking=True, left_blocking_radius=1),
        23: _obj(23, "FloorBase"),
    }
    bundle = _bundle(objs, (_rule(20, 0, 0, 21), _rule(20, 23, 0, 21)))
    t_idx = build_transition_index(bundle.transitions)
    p = PlayerSnapshot(1, 0, 0, 1, held_object_id=20, age=20.0)

    # Empty tile (1, 0) is blocked by WideRock at (2, 0) -> floor placement must be rejected
    d_blocked = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: p},
        tiles={(2, 0): TileSnapshot(object_id=22)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert not d_blocked.tile_changes and not d_blocked.held_changes

    # Unblocked empty tile (1, 0) -> floor placement succeeds
    d_ok = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="use", x=1, y=0)),),
        players={1: p},
        tiles={},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_ok.tile_changes) == 1 and d_ok.tile_changes[0].floor_id == 21
    assert len(d_ok.held_changes) == 1 and d_ok.held_changes[0].new_held_object_id == 0

    # Non-empty tile transition (cur_obj == 23 -> floor 21) is not blocked by cur_obj == 0 guard
    d_from_obj = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="use", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): TileSnapshot(object_id=23), (2, 0): TileSnapshot(object_id=22)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_from_obj.tile_changes) == 1 and d_from_obj.tile_changes[0].floor_id == 21


def test_03_absorb_overflow_skips_locked_container_and_self_nesting() -> None:
    objs = {
        30: _obj(30, "LockedBox", num_slots=2, slot_size=2.0, slots_locked=True),
        31: _obj(31, "Basket", num_slots=4, slot_size=2.0, contain_size=1.0),
        32: _obj(
            32,
            "BasketUse1",
            num_slots=4,
            slot_size=2.0,
            contain_size=1.0,
            is_use_dummy=True,
            use_dummy_parent=31,
        ),
        33: _obj(
            33,
            "BasketUse2",
            num_slots=4,
            slot_size=2.0,
            contain_size=1.0,
            is_use_dummy=True,
            use_dummy_parent=31,
        ),
        34: _obj(34, "Berry", contain_size=1.0),
    }
    incoming = (
        (34, 0, (), ()),
        (31, 0, (), ()),
        (32, 0, (), ()),
        (33, 0, (), ()),
    )

    # 1. Locked destination container must reject all incoming overflow untouched
    ids_l, _, _, _, rem_l = absorb_overflow_into_container_with_subs(
        world_objects=objs,
        dest_obj_id=30,
        dest_ids=(),
        dest_etas=(),
        dest_sub_ids=(),
        dest_sub_etas=(),
        incoming_overflow=((34, 0, (), ()),),
        now_ms=1000,
    )
    assert ids_l == ()
    assert rem_l == ((34, 0, (), ()),)

    # 2. Parent container skips itself and all its use-dummies, absorbing only Berry (34)
    ids_p, _, _, _, rem_p = absorb_overflow_into_container_with_subs(
        world_objects=objs,
        dest_obj_id=31,
        dest_ids=(),
        dest_etas=(),
        dest_sub_ids=(),
        dest_sub_etas=(),
        incoming_overflow=incoming,
        now_ms=1000,
    )
    assert ids_p == (34,)
    assert [entry[0] for entry in rem_p] == [31, 32, 33]

    # 3. Use-dummy destination skips parent, itself, and sibling use-dummy
    ids_d, _, _, _, rem_d = absorb_overflow_into_container_with_subs(
        world_objects=objs,
        dest_obj_id=32,
        dest_ids=(),
        dest_etas=(),
        dest_sub_ids=(),
        dest_sub_etas=(),
        incoming_overflow=incoming,
        now_ms=1000,
    )
    assert ids_d == (34,)
    assert [entry[0] for entry in rem_d] == [31, 32, 33]


def test_04_handle_take_unload_propagates_move_mode_and_desired_move_dist() -> None:
    objs = {
        40: _obj(40, "Crate", num_slots=2, slot_size=2.0),
        41: _obj(41, "PackagedCritter"),
        42: _obj(42, "FleeingCritter"),
        43: _obj(43, "RollingItem"),
    }
    rules = (
        _rule(41, -1, 0, 42, move=2, desired_move_dist=5),
        _rule(43, -1, 0, 43, move=1, desired_move_dist=3),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(bundle.transitions)

    # Case A: unload transforms 41 -> 42 with move=2, desired_move_dist=5
    d_transform = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="take", x=1, y=0)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=40, held_contained_ids=(41,))},
        tiles={},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_transform.tile_changes) == 1
    tc_a = d_transform.tile_changes[0]
    assert tc_a.new_object_id == 42
    assert tc_a.move_mode == 2
    assert tc_a.desired_move_dist == 5

    # Case B: unload keeps same object 43 -> 43 with move=1, desired_move_dist=3
    d_same = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="take", x=1, y=0)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=40, held_contained_ids=(43,))},
        tiles={},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_same.tile_changes) == 1
    tc_b = d_same.tile_changes[0]
    assert tc_b.new_object_id == 43
    assert tc_b.move_mode == 1
    assert tc_b.desired_move_dist == 3
