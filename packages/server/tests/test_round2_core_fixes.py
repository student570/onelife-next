"""Round 2 regression tests for core interaction and container module fixes."""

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
from onelife_server.core.step_helpers import has_wall_between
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
    permanent: bool = False,
    blocks_walking: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    wall_layer: bool = False,
    num_slots: int = 0,
    slot_size: float = 1.0,
    slots_locked: bool = False,
    clothing: str = "n",
    rideable: bool = False,
    speed_mult: float = 1.0,
    food_value: int = 0,
    min_pickup_age: int = 0,
    num_uses: int = 1,
    deadly_distance: int = 0,
    use_distance: int = 1,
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
        slots_locked=slots_locked,
        min_pickup_age=min_pickup_age,
        num_uses=num_uses,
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
) -> TransitionRule:
    return msgspec.structs.replace(
        _base_rule(actor, target, new_actor, new_target),
        last_use_actor=last_use_actor,
    )


def _bundle(
    objects: Mapping[int, ServerObjectDef], transitions: tuple[TransitionRule, ...] = ()
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="round2-test",
        objects=dict(objects),
        categories={},
        transitions=transitions,
        ground_heat={0: 0.0},
    )


class _CoordDenyGuard:
    def __init__(self, denied: set[tuple[int, int]], hint: str = "领地禁止") -> None:
        self.denied = denied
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
        del entity_id, action, local_tiles
        return self.hint if (x, y) in self.denied else None


def test_01_swap_allows_food_consume_rule_and_blocks_real_drop_transition() -> None:
    objs = {
        10: _obj(10, "Pie", food_value=5, num_uses=1),
        11: _obj(11, "Plate"),
        12: _obj(12, "Stone"),
        13: _obj(13, "TransformItem", num_uses=1),
        14: _obj(14, "Deployed"),
    }
    rules = (
        _rule(10, -1, 11, 0, last_use_actor=True),
        _rule(13, -1, 11, 0, last_use_actor=True),
        _rule(13, -1, 0, 14, last_use_actor=False),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(bundle.transitions)

    d_ok = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="swap", x=1, y=0)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=10)},
        tiles={(1, 0): TileSnapshot(object_id=12)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_ok.tile_changes) == 1 and d_ok.tile_changes[0].new_object_id == 10
    assert len(d_ok.held_changes) == 1 and d_ok.held_changes[0].new_held_object_id == 12

    d_block = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="swap", x=1, y=0)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=13)},
        tiles={(1, 0): TileSnapshot(object_id=12)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert not d_block.tile_changes and not d_block.held_changes


def test_02_pickup_rejects_disconnected_baby() -> None:
    adult = PlayerSnapshot(1, 0, 0, 1, held_object_id=0, age=20.0)
    offline_baby = PlayerSnapshot(2, 1, 0, 1, held_object_id=0, age=1.0, disconnected_at_ms=500)
    d_off = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="pickup", x=1, y=0)),),
        players={1: adult, 2: offline_baby},
        tiles={},
        world_objects={},
        now_ms=1000,
    )
    assert not d_off.carry_changes

    online_baby = PlayerSnapshot(2, 1, 0, 1, held_object_id=0, age=1.0, disconnected_at_ms=0)
    d_on = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="pickup", x=1, y=0)),),
        players={1: adult, 2: online_baby},
        tiles={},
        world_objects={},
        now_ms=1000,
    )
    assert len(d_on.carry_changes) == 1 and d_on.carry_changes[0].baby_entity_id == 2


def test_03_dismount_self_tile_occupied_or_blocked_falls_back_non_self_rejected() -> None:
    objs = {
        20: _obj(20, "Horse", rideable=True, blocks_walking=False, speed_mult=1.5),
        21: _obj(21, "Berry"),
        22: _obj(22, "WideWall", blocks_walking=True, left_blocking_radius=1),
    }
    p = PlayerSnapshot(1, 0, 0, 1, held_object_id=0, mounted_object_id=20, speed_mult=1.5)

    d_occ = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="dismount", x=0, y=0)),),
        players={1: p},
        tiles={(0, 0): TileSnapshot(object_id=21)},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_occ.mount_changes) == 1
    assert (d_occ.tile_changes[0].x, d_occ.tile_changes[0].y) == (1, 0)

    d_blk = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="dismount", x=0, y=0)),),
        players={1: p},
        tiles={(1, 0): TileSnapshot(object_id=22)},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_blk.mount_changes) == 1
    assert (d_blk.tile_changes[0].x, d_blk.tile_changes[0].y) not in {(0, 0), (1, 0)}

    d_other = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="dismount", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): TileSnapshot(object_id=21)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_other.mount_changes and not d_other.tile_changes


def test_04_take_mounted_skips_ground_container_and_takes_slot() -> None:
    objs = {
        30: _obj(30, "Cart", rideable=True, num_slots=2, slot_size=2.0),
        31: _obj(31, "GroundBasket", num_slots=2, slot_size=2.0),
        32: _obj(32, "Apple"),
        33: _obj(33, "Carrot"),
        34: _obj(34, "Rock"),
    }
    p = PlayerSnapshot(
        1,
        5,
        5,
        1,
        held_object_id=0,
        mounted_object_id=30,
        mounted_contained_ids=(32, 33),
        mounted_contained_etas_ms=(0, 0),
    )
    tiles = {(5, 5): TileSnapshot(object_id=31, contained_ids=(34,))}

    d_ok = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, TileAction(seq=1, action="take_mounted", x=5, y=5, slot_index=0)),
        ),
        players={1: p},
        tiles=tiles,
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_ok.held_changes) == 1 and d_ok.held_changes[0].new_held_object_id == 32
    assert len(d_ok.mount_changes) == 1 and d_ok.mount_changes[0].new_mounted_contained_ids == (33,)
    assert not d_ok.tile_changes

    d_far = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, TileAction(seq=2, action="take_mounted", x=6, y=5, slot_index=0)),
        ),
        players={1: p},
        tiles=tiles,
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_far.held_changes and not d_far.mount_changes


def test_05_diagonal_double_wall_blocks_actions_and_adjacent_fallbacks() -> None:
    objs = {
        40: _obj(40, "Wall", wall_layer=True, blocks_walking=True),
        41: _obj(41, "Berry"),
        42: _obj(42, "Horse", rideable=True, blocks_walking=True),
    }
    corner_walls = {(1, 0): TileSnapshot(object_id=40), (0, 1): TileSnapshot(object_id=40)}
    assert has_wall_between(0, 0, 1, 1, corner_walls, objs)
    assert not has_wall_between(0, 0, 1, 1, {(1, 0): TileSnapshot(object_id=40)}, objs)

    d_pick = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="pickup", x=1, y=1)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=0)},
        tiles={**corner_walls, (1, 1): TileSnapshot(object_id=41)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_pick.held_changes

    # Only (1, 1) is empty in 3x3, blocked by diagonal double walls at (1, 0) & (0, 1)
    surrounded = {
        (dx, dy): TileSnapshot(object_id=40)
        for dy in (-1, 0, 1)
        for dx in (-1, 0, 1)
        if (dx, dy) not in {(0, 0), (1, 1)}
    }
    surrounded[(0, 0)] = TileSnapshot(object_id=41)
    d_drop = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="drop", x=0, y=0)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=41)},
        tiles=surrounded,
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_drop.tile_changes

    d_dismount = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="dismount", x=0, y=0)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=0, mounted_object_id=42)},
        tiles=surrounded,
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_dismount.mount_changes


def test_06_generic_drop_and_unload_fallback_to_non_last_use_rule() -> None:
    objs = {
        50: _obj(50, "Crate", num_slots=2, slot_size=2.0),
        51: _obj(51, "SpecialItem", num_uses=1),
        52: _obj(52, "Residue"),
        53: _obj(53, "DeployedGround"),
    }
    rules = (
        _rule(51, -1, 52, 0, last_use_actor=True),
        _rule(51, -1, 0, 53, last_use_actor=False),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(bundle.transitions)

    d_drop = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="drop", x=1, y=0)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=51)},
        tiles={},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_drop.tile_changes) == 1 and d_drop.tile_changes[0].new_object_id == 53
    assert len(d_drop.held_changes) == 1 and d_drop.held_changes[0].new_held_object_id == 0

    d_unload = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="take", x=1, y=0)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=50, held_contained_ids=(51,))},
        tiles={},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_unload.tile_changes) == 1 and d_unload.tile_changes[0].new_object_id == 53


def test_07_handle_use_empty_tile_blocked_redirects_to_adjacent() -> None:
    objs = {
        60: _obj(60, "Seed"),
        61: _obj(61, "Sprout", blocks_walking=False),
        62: _obj(62, "WideRock", blocks_walking=True, left_blocking_radius=1),
    }
    bundle = _bundle(objs, (_rule(60, 0, 0, 61),))
    t_idx = build_transition_index(bundle.transitions)
    d = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: PlayerSnapshot(1, 0, 0, 1, held_object_id=60)},
        tiles={(2, 0): TileSnapshot(object_id=62)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d.tile_changes) == 1
    tc = d.tile_changes[0]
    assert tc.new_object_id == 61 and (tc.x, tc.y) != (1, 0) and (tc.x, tc.y) != (2, 0)


def test_08_pvp_attack_updates_speed_mult_on_held_change() -> None:
    objs = {
        70: _obj(70, "HeavyBow", deadly_distance=2, use_distance=2, speed_mult=0.5),
        71: _obj(71, "LightBow", deadly_distance=0, speed_mult=1.0),
    }
    bundle = _bundle(objs, (_rule(70, 0, 71, 0, last_use_actor=True),))
    t_idx = build_transition_index(bundle.transitions)
    attacker = PlayerSnapshot(
        1,
        0,
        0,
        1,
        held_object_id=70,
        speed_mult=0.5,
        last_move_ms=1000,
        move_budget_tiles=0.0,
    )
    victim = PlayerSnapshot(2, 1, 0, 1, held_object_id=0, age=20.0)
    # In 0.35s: mult=0.5 -> ~0.7 tiles (rejected); mult=1.0 -> ~1.4 tiles (allowed)
    d = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),
            SimInputCommand(1, 1, PlayerMove(seq=2, target_x=0, target_y=1)),
        ),
        players={1: attacker, 2: victim},
        tiles={},
        world_objects=objs,
        now_ms=1350,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d.combat_injuries) == 1
    assert len(d.moves) == 1 and (d.moves[0].new_x, d.moves[0].new_y) == (0, 1)


def test_09_pvp_projectile_drop_searches_target_8_neighbors_beyond_dist_2() -> None:
    objs = {
        80: _obj(80, "BowWithArrow", deadly_distance=4, use_distance=4),
        81: _obj(81, "EmptyBow"),
        82: _obj(82, "Arrow"),
        83: _obj(83, "Occupied"),
    }
    bundle = _bundle(objs, (_rule(80, 0, 81, 82, last_use_actor=True),))
    t_idx = build_transition_index(bundle.transitions)
    attacker = PlayerSnapshot(1, 0, 0, 1, held_object_id=80, age=20.0)
    victim = PlayerSnapshot(2, 3, 0, 1, held_object_id=0, age=20.0)
    guard = _CoordDenyGuard(denied={(4, 0)})
    d = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=3, y=0)),),
        players={1: attacker, 2: victim},
        tiles={(3, 0): TileSnapshot(object_id=83)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
        property_guard=guard,
    )
    assert len(d.combat_injuries) == 1
    assert len(d.tile_changes) == 1
    tc = d.tile_changes[0]
    assert tc.new_object_id == 82
    assert (tc.x, tc.y) != (3, 0) and (tc.x, tc.y) != (4, 0)
    assert max(abs(tc.x - 3), abs(tc.y - 0)) == 1


def test_10_handle_take_self_tile_locked_or_unpickupable_falls_back_to_mounted_and_worn() -> None:
    objs = {
        90: _obj(90, "LockedBox", num_slots=2, slots_locked=True),
        91: _obj(91, "OpenBox", num_slots=2),
        92: _obj(92, "AdultOnlyItem", min_pickup_age=30),
        93: _obj(93, "MountCart", rideable=True, num_slots=2),
        94: _obj(94, "Backpack", num_slots=2, clothing="p"),
        95: _obj(95, "Apple"),
    }

    p_mount = PlayerSnapshot(
        1,
        5,
        5,
        1,
        held_object_id=0,
        age=15.0,
        mounted_object_id=93,
        mounted_contained_ids=(95,),
    )
    d_locked = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="take", x=5, y=5)),),
        players={1: p_mount},
        tiles={(5, 5): TileSnapshot(object_id=90, contained_ids=(95,))},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_locked.held_changes) == 1 and d_locked.held_changes[0].new_held_object_id == 95
    assert len(d_locked.mount_changes) == 1 and not d_locked.tile_changes

    p_worn = PlayerSnapshot(
        1,
        5,
        5,
        1,
        held_object_id=0,
        age=10.0,
        clothing_slots=(("p", 94),),
        clothing_contained_ids=(("p", (95,)),),
    )
    d_age = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="take", x=5, y=5)),),
        players={1: p_worn},
        tiles={(5, 5): TileSnapshot(object_id=91, contained_ids=(92,))},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_age.held_changes) == 1 and d_age.held_changes[0].new_held_object_id == 95
    assert len(d_age.clothing_changes) == 1 and not d_age.tile_changes
