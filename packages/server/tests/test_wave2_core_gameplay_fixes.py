"""Wave 2 regression tests for core gameplay, container, movement, and transition fixes."""

from __future__ import annotations

from collections.abc import Mapping

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
)
from onelife_server.core.container_actions import apply_container_wear_mount_action
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index, lookup_transition

from packages.server.tests.test_physiology_net_audit_fixes_helpers import obj as _base_obj
from packages.server.tests.test_physiology_net_audit_fixes_helpers import rule as _base_rule


def _obj(
    oid: int,
    name: str = "Obj",
    *,
    permanent: bool = False,
    blocks_walking: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    wall_layer: bool = False,
    num_slots: int = 0,
    slot_size: float = 1.0,
    clothing: str = "n",
    rideable: bool = False,
    speed_mult: float = 1.0,
    food_value: int = 0,
    min_pickup_age: int = 0,
    num_uses: int = 1,
    is_use_dummy: bool = False,
    use_dummy_index: int = 0,
    may_have_metadata: bool = False,
) -> ServerObjectDef:
    return msgspec.structs.replace(
        _base_obj(
            oid,
            name,
            permanent=permanent,
            blocks_walking=blocks_walking,
            num_slots=num_slots,
            containable=True,
            clothing=clothing,
            rideable=rideable,
            speed_mult=speed_mult,
            food_value=food_value,
        ),
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        wall_layer=wall_layer,
        slot_size=slot_size,
        min_pickup_age=min_pickup_age,
        num_uses=num_uses,
        is_use_dummy=is_use_dummy,
        use_dummy_index=use_dummy_index,
        may_have_metadata=may_have_metadata,
    )


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    last_use_actor: bool = False,
    actor_min_use_fraction: float = 0.0,
) -> TransitionRule:
    return msgspec.structs.replace(
        _base_rule(actor, target, new_actor, new_target),
        last_use_actor=last_use_actor,
        actor_min_use_fraction=actor_min_use_fraction,
    )


def _bundle(
    objects: Mapping[int, ServerObjectDef], transitions: tuple[TransitionRule, ...] = ()
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="wave2-test",
        objects=dict(objects),
        categories={},
        transitions=transitions,
        ground_heat={0: 0.0},
    )


class _DenyGuard:
    def __init__(self, hint: str = "他人领地，禁止操作") -> None:
        self.hint = hint

    def can_pass_gate(
        self,
        entity_id: int,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> bool | None:
        del entity_id, x, y, local_tiles
        return None

    def check_tile_action(
        self,
        entity_id: int,
        action: str,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> str | None:
        del entity_id, action, x, y, local_tiles
        return self.hint


def test_held_container_unload_drop_rule_not_matched_and_nested_overflow() -> None:
    cart = _obj(10, num_slots=2, slot_size=2.0)
    dummy_crate = _obj(
        11,
        num_slots=1,
        slot_size=1.0,
        num_uses=2,
        is_use_dummy=True,
        use_dummy_index=0,
        min_pickup_age=30,
    )
    deployed = _obj(12, num_slots=0)
    objs = {10: cart, 11: dummy_crate, 12: deployed}
    tr = _rule(11, -1, 0, 12, last_use_actor=True)
    bundle = _bundle(objs, (tr,))
    t_idx = build_transition_index(bundle.transitions)
    p = PlayerSnapshot(1, 0, 0, 1, held_object_id=10, held_contained_ids=(11,), age=1.0)
    d_miss = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="take", x=1, y=0)),),
        players={1: p},
        tiles={},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert not d_miss.tile_changes and not d_miss.held_changes

    basket = _obj(11, num_slots=2, slot_size=1.0)
    deployed_small = _obj(12, num_slots=1, slot_size=1.0)
    objs2 = {10: cart, 11: basket, 12: deployed_small, 13: _obj(13)}
    bundle2 = _bundle(objs2, (_rule(11, -1, 0, 12, last_use_actor=True),))
    p2 = PlayerSnapshot(
        1,
        0,
        0,
        1,
        held_object_id=10,
        held_contained_ids=(11,),
        held_contained_sub_ids=((13, 13),),
        held_contained_sub_etas_ms=((5000, 6000),),
    )
    d_ok = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="take", x=1, y=0)),),
        players={1: p2},
        tiles={},
        world_objects=objs2,
        now_ms=1000,
        transition_index=build_transition_index(bundle2.transitions),
        world_bundle=bundle2,
    )
    tc = d_ok.tile_changes[0]
    assert tc.new_object_id == 12 and tc.contained_ids == (13,) and tc.actor_entity_id == 1
    assert len(tc.overflow_drops) == 1 and tc.overflow_drops[0][0] == 13


def test_property_deny_on_self_tile_falls_back_to_mounted_and_worn() -> None:
    objs = {20: _obj(20, num_slots=2), 21: _obj(21, num_slots=2, clothing="p"), 22: _obj(22)}
    guard = _DenyGuard()

    p_put = PlayerSnapshot(1, 5, 5, 1, held_object_id=22, clothing_slots=(("p", 21),))
    d_put = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="put", x=5, y=5)),),
        players={1: p_put},
        tiles={(5, 5): TileSnapshot(object_id=20)},
        world_objects=objs,
        now_ms=1000,
        property_guard=guard,
    )
    assert d_put.clothing_changes[0].new_clothing_contained_ids == (("p", (22,)),)
    assert not d_put.system_hints

    p_take = PlayerSnapshot(
        1, 5, 5, 1, 0, clothing_slots=(("p", 21),), clothing_contained_ids=(("p", (22,)),)
    )
    d_take = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="take", x=5, y=5)),),
        players={1: p_take},
        tiles={(5, 5): TileSnapshot(object_id=20, contained_ids=(22,))},
        world_objects=objs,
        now_ms=1000,
        property_guard=guard,
    )
    assert d_take.held_changes[0].new_held_object_id == 22 and not d_take.system_hints

    d_deny = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="put", x=5, y=5)),),
        players={1: PlayerSnapshot(1, 5, 5, 1, held_object_id=22)},
        tiles={(5, 5): TileSnapshot(object_id=20)},
        world_objects=objs,
        now_ms=1000,
        property_guard=guard,
    )
    assert d_deny.system_hints == ((1, guard.hint),)


def test_handle_use_redirect_uses_redirected_tile_metadata_and_audit_coord() -> None:
    objs = {
        30: _obj(30, may_have_metadata=True),
        31: _obj(31, blocks_walking=True, may_have_metadata=True),
    }
    bundle = _bundle(objs, (_rule(30, 0, 0, 31),))
    p = PlayerSnapshot(1, 0, 0, 1, held_object_id=30, held_metadata_id=0)
    tiles = {
        (0, 0): TileSnapshot(object_id=0, metadata_id=99, floor_id=5),
        (1, 0): TileSnapshot(object_id=0, metadata_id=0, floor_id=7),
    }
    deltas = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=0, y=0)),),
        players={1: p},
        tiles=tiles,
        world_objects=objs,
        now_ms=1000,
        transition_index=build_transition_index(bundle.transitions),
        world_bundle=bundle,
    )
    tc = deltas.tile_changes[0]
    assert (tc.x, tc.y) == (1, 0) and tc.metadata_id == 0 and tc.floor_id == 7
    assert (deltas.audit_events[0].x, deltas.audit_events[0].y) == (1, 0)


def test_same_tick_speed_mult_refreshed_on_pickup_and_worn_container() -> None:
    objs = {40: _obj(40, speed_mult=0.5), 41: _obj(41, num_slots=2, clothing="p", speed_mult=1.0)}
    p = PlayerSnapshot(
        1, 0, 0, 1, held_object_id=0, speed_mult=1.0, last_move_ms=1000, move_budget_tiles=0.0
    )
    deltas = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, TileAction(seq=1, action="pickup", x=1, y=0)),
            SimInputCommand(1, 1, PlayerMove(seq=2, target_x=2, target_y=0)),
        ),
        players={1: p},
        tiles={(1, 0): TileSnapshot(object_id=40)},
        world_objects=objs,
        now_ms=1500,
    )
    assert len(deltas.held_changes) == 1 and not deltas.moves and 1 in deltas.rejected_move_eids

    p_heavy = PlayerSnapshot(1, 0, 0, 1, 40, clothing_slots=(("p", 41),), speed_mult=0.5)
    d_put = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="put_worn", x=0, y=0)),),
        players={1: p_heavy},
        tiles={},
        world_objects=objs,
        now_ms=2000,
    )
    assert d_put.clothing_changes[0].new_speed_mult == 1.0

    p_pack = PlayerSnapshot(
        1, 0, 0, 1, 0, clothing_slots=(("p", 41),), clothing_contained_ids=(("p", (40,)),)
    )
    d_take = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="take_worn", x=0, y=0)),),
        players={1: p_pack},
        tiles={},
        world_objects=objs,
        now_ms=2000,
    )
    assert d_take.clothing_changes[0].new_speed_mult == 0.5


def test_generic_drop_last_use_age_gate_and_stretch_preservation() -> None:
    item = _obj(50, num_uses=1)
    objs = {50: item, 51: _obj(51, min_pickup_age=14), 52: _obj(52)}
    tr_last = _rule(50, -1, 51, 52, last_use_actor=True)
    bundle = _bundle(objs, (tr_last,))
    t_idx = build_transition_index(bundle.transitions)

    assert lookup_transition(t_idx, 50, 0, actor_obj=item) == (tr_last, False)

    d_young = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="drop", x=1, y=0)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=50, age=5.0)},
        tiles={},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert not d_young.tile_changes and not d_young.held_changes

    d_swap = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="swap", x=1, y=0)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=50, age=20.0)},
        tiles={(1, 0): TileSnapshot(object_id=52)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert not d_swap.tile_changes

    bundle2 = _bundle(objs, (_rule(50, -1, 51, 50, last_use_actor=True),))
    p_str = PlayerSnapshot(1, 0, 0, 1, held_object_id=50, age=20.0, held_decay_time_stretch=2.5)
    d_str = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="drop", x=1, y=0)),),
        players={1: p_str},
        tiles={},
        world_objects=objs,
        now_ms=1000,
        transition_index=build_transition_index(bundle2.transitions),
        world_bundle=bundle2,
    )
    assert d_str.tile_changes[0].decay_time_stretch == 2.5


def test_eat_ground_wall_permanent_and_feed_disconnected() -> None:
    objs = {
        60: _obj(60, wall_layer=True, blocks_walking=True),
        61: _obj(61, food_value=4),
        62: _obj(62, food_value=4, permanent=True),
    }
    p = PlayerSnapshot(1, 0, 0, 1, held_object_id=0, food=5, max_food=18)
    d_wall = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="eat", x=1, y=1)),),
        players={1: p},
        tiles={
            (1, 0): TileSnapshot(object_id=60),
            (0, 1): TileSnapshot(object_id=60),
            (1, 1): TileSnapshot(object_id=61),
        },
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_wall.food_changes and not d_wall.tile_changes

    d_perm = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="eat", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): TileSnapshot(object_id=62)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_perm.food_changes and not d_perm.tile_changes

    d_ok = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="eat", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): TileSnapshot(object_id=61)},
        world_objects=objs,
        now_ms=1000,
    )
    assert d_ok.tile_changes[0].actor_entity_id == 1

    feeder = PlayerSnapshot(1, 0, 0, 1, held_object_id=61, food=10, max_food=18)
    offline = PlayerSnapshot(2, 1, 0, 1, 0, food=2, max_food=18, disconnected_at_ms=500)
    d_feed = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=4, action="feed", x=1, y=0)),),
        players={1: feeder, 2: offline},
        tiles={},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_feed.food_changes and not d_feed.held_changes


def test_gate_passable_retains_wide_blocker_check() -> None:
    objs = {
        70: _obj(70, blocks_walking=True),
        71: _obj(71, blocks_walking=True, right_blocking_radius=1),
    }
    assert not is_tile_blocked(
        1, 0, {(1, 0): TileSnapshot(object_id=70)}, objs, gate_passable_fn=lambda _x, _y: True
    )
    assert is_tile_blocked(
        1,
        0,
        {(0, 0): TileSnapshot(object_id=71), (1, 0): TileSnapshot(object_id=70)},
        objs,
        gate_passable_fn=lambda _x, _y: True,
    )


def test_dismount_anti_trap_fallback_and_hint() -> None:
    objs = {
        80: _obj(80, rideable=True, blocks_walking=True, speed_mult=1.5),
        81: _obj(81, blocks_walking=True),
    }
    p = PlayerSnapshot(1, 0, 0, 1, held_object_id=0, mounted_object_id=80, speed_mult=1.5)
    d_redir = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="dismount", x=0, y=0)),),
        players={1: p},
        tiles={},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_redir.mount_changes) == 1
    assert (d_redir.tile_changes[0].x, d_redir.tile_changes[0].y) == (1, 0)
    assert (d_redir.audit_events[0].x, d_redir.audit_events[0].y) == (1, 0)

    blocked = {
        (dx, dy): TileSnapshot(object_id=81)
        for dy in (-1, 0, 1)
        for dx in (-1, 0, 1)
        if (dx, dy) != (0, 0)
    }
    hints: list[tuple[int, str]] = []
    ok = apply_container_wear_mount_action(
        msg=TileAction(seq=2, action="dismount", x=0, y=0),
        p=p,
        coord=(0, 0),
        tile=TileSnapshot(object_id=0),
        world_objects=objs,
        now_ms=1000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players={1: p},
        local_tiles=dict(blocked),
        tile_changes=[],
        held_changes=[],
        clothing_changes=[],
        mount_changes=[],
        audit_events=[],
        system_hints=hints,
    )
    assert not ok and len(hints) == 1 and hints[0][0] == 1 and "下马" in hints[0][1]
