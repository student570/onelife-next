"""Regression tests for Wave 2 Track A core crafting, worn container, and PvP combat fixes."""

from __future__ import annotations

import random

import msgspec
from onelife_asset_compiler.expanders.probset import resolve_prob_set_pick
from onelife_schema import (
    CategoryDef,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
)
from onelife_server.core.container_worn_transitions import CLOTHING_SLOT_ORDER
from onelife_server.core.step_kernel import evaluate_tick_commands
from onelife_server.core.step_types import PlayerSnapshot, SimInputCommand, TileSnapshot
from onelife_server.core.transition_engine import (
    TransitionIndex,
    build_transition_index,
    pick_from_prob_set,
)
from onelife_server.world.entities import CLOTHING_SLOT_ORDER as ENTITIES_CLOTHING_SLOT_ORDER
from test_r2_world_net_fixes_helpers import bundle as make_bundle
from test_r2_world_net_fixes_helpers import obj as make_obj


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    last_use_actor: bool = False,
    last_use_target: bool = False,
    reverse_use_target: bool = False,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=0,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=reverse_use_target,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=last_use_actor,
        last_use_target=last_use_target,
        move=0,
        desired_move_dist=1,
    )


def _obj(
    oid: int,
    name: str,
    *,
    clothing: str = "n",
    num_uses: int = 1,
    use_distance: int = 1,
    deadly_distance: int = 0,
    min_pickup_age: int = 0,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    side_access: bool = False,
) -> ServerObjectDef:
    base = make_obj(
        oid,
        name,
        clothing=clothing,
        deadly_distance=deadly_distance,
    )
    return msgspec.structs.replace(
        base,
        num_uses=num_uses,
        use_distance=use_distance,
        min_pickup_age=min_pickup_age,
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        side_access=side_access,
    )


def _make_quiver_world() -> tuple[ServerWorldBundle, TransitionIndex]:
    objs = {
        151: _obj(151, "Yew Bow"),
        152: _obj(152, "Bow and Arrow", use_distance=5, deadly_distance=3),
        493: _obj(493, "Yew Bow#just shot"),
        200: _obj(200, "Rabbit Fur Shoe", clothing="s"),
        201: _obj(201, "Dyed Shoe", clothing="s"),
        3948: _obj(3948, "Arrow Quiver", clothing="p", num_uses=5),
        4151: _obj(4151, "Arrow Quiver with Bow", clothing="p", num_uses=5),
    }
    rules = (
        _rule(0, 4151, 152, 3948),
        _rule(151, 3948, 152, 3948),
        _rule(0, 200, 151, 201),
    )
    return make_bundle(objs, rules), build_transition_index(rules)


def test_fix1_clothing_slot_order_preserves_s2_and_aligns_slot_index_5() -> None:
    assert CLOTHING_SLOT_ORDER == ENTITIES_CLOTHING_SLOT_ORDER == ("h", "t", "b", "s", "s2", "p")
    world_bundle, idx = _make_quiver_world()
    player = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=0,
        age=20.0,
        clothing_slots=(("s", 200), ("s2", 200), ("p", 4151)),
        clothing_decay_etas_ms=(("s", 5000), ("s2", 6000), ("p", 7000)),
    )
    tiles = {(0, 0): TileSnapshot(object_id=0)}

    # slot_index=5 targets "p" (quiver) and must preserve "s2" shoe intact
    d_p = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, TileAction(seq=1, action="take_worn", x=0, y=0, slot_index=5)),
        ),
        players={1: player},
        tiles=dict(tiles),
        world_objects=world_bundle.objects,
        now_ms=1000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(1),  # noqa: S311
    )
    assert len(d_p.held_changes) == 1
    assert d_p.held_changes[0].new_held_object_id == 152
    new_slots = dict(d_p.clothing_changes[0].new_clothing_slots)
    assert new_slots == {"s": 200, "s2": 200, "p": 3948}
    assert dict(d_p.clothing_changes[0].new_clothing_decay_etas_ms)["s2"] == 6000

    # slot_index=4 targets "s2" specifically rather than "p"
    d_s2 = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, TileAction(seq=2, action="take_worn", x=0, y=0, slot_index=4)),
        ),
        players={1: player},
        tiles=dict(tiles),
        world_objects=world_bundle.objects,
        now_ms=1000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(2),  # noqa: S311
    )
    assert d_s2.held_changes[0].new_held_object_id == 151
    assert dict(d_s2.clothing_changes[0].new_clothing_slots) == {"s": 200, "s2": 201, "p": 4151}


def test_fix2_self_tile_put_and_take_forward_worn_transition_params() -> None:
    world_bundle, idx = _make_quiver_world()
    tiles = {(0, 0): TileSnapshot(object_id=0)}

    # In-place `take` on empty self tile forwards transition params to try_take_worn
    p_draw = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=0,
        age=20.0,
        clothing_slots=(("p", 4151),),
    )
    d_take = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="take", x=0, y=0, slot_index=5)),),
        players={1: p_draw},
        tiles=dict(tiles),
        world_objects=world_bundle.objects,
        now_ms=1000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(1),  # noqa: S311
    )
    assert len(d_take.held_changes) == 1
    assert d_take.held_changes[0].new_held_object_id == 152
    assert dict(d_take.clothing_changes[0].new_clothing_slots)["p"] == 3948

    # In-place `put` on empty self tile forwards transition params to try_put_worn
    p_reload = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=493,
        age=20.0,
        clothing_slots=(("p", 3948),),
    )
    d_put = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="put", x=0, y=0, slot_index=5)),),
        players={1: p_reload},
        tiles=dict(tiles),
        world_objects=world_bundle.objects,
        now_ms=2000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(2),  # noqa: S311
    )
    assert len(d_put.held_changes) == 1
    assert d_put.held_changes[0].new_held_object_id == 152


def test_fix3_ranged_weapon_blocks_remote_default_transition_beyond_melee_dist() -> None:
    objs = {
        152: _obj(152, "Bow and Arrow", use_distance=5, deadly_distance=3),
        500: _obj(500, "Closed Door", use_distance=1),
        501: _obj(501, "Open Door", use_distance=1),
        510: _obj(510, "Wide Gate", use_distance=1, left_blocking_radius=2, side_access=True),
        511: _obj(511, "Open Wide Gate", use_distance=1, left_blocking_radius=2, side_access=True),
    }
    rules = (
        _rule(-2, 500, -2, 501),
        _rule(-2, 510, -2, 511),
    )
    world_bundle = make_bundle(objs, rules)
    idx = build_transition_index(rules)
    player = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=152, age=20.0)

    # Distance 5 (within bow use_distance=5, but > door default max_dist=2) must be rejected
    d_far = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=5, y=0)),),
        players={1: player},
        tiles={(5, 0): TileSnapshot(object_id=500)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(1),  # noqa: S311
    )
    assert not d_far.tile_changes

    # Distance 2 rejected (default transition requires adjacent dist <= 1)
    d_mid = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="use", x=2, y=0)),),
        players={1: player},
        tiles={(2, 0): TileSnapshot(object_id=500)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(2),  # noqa: S311
    )
    assert not d_mid.tile_changes

    # Distance 1 (adjacent melee interaction range) succeeds
    d_near = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=5, action="use", x=1, y=0)),),
        players={1: player},
        tiles={(1, 0): TileSnapshot(object_id=500)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(2),  # noqa: S311
    )
    assert len(d_near.tile_changes) == 1
    assert d_near.tile_changes[0].new_object_id == 501

    # Wide object with left_blocking_radius=2 allows 1 + 2 = 3, rejects 4
    d_wide_ok = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="use", x=3, y=0)),),
        players={1: player},
        tiles={(3, 0): TileSnapshot(object_id=510)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(3),  # noqa: S311
    )
    assert len(d_wide_ok.tile_changes) == 1
    assert d_wide_ok.tile_changes[0].new_object_id == 511

    d_wide_far = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=4, action="use", x=4, y=0)),),
        players={1: player},
        tiles={(4, 0): TileSnapshot(object_id=510)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(4),  # noqa: S311
    )
    assert not d_wide_far.tile_changes


def test_fix4_pvp_multi_use_last_use_age_block_and_same_tick_immunity() -> None:
    objs = {
        900: _obj(900, "Multi-Use Spear", num_uses=3, deadly_distance=1),
        901: _obj(901, "Multi-Use Spear (2 left)", num_uses=2, deadly_distance=1),
        910: _obj(910, "Heavy Blade", num_uses=1, deadly_distance=1),
        911: _obj(911, "Bloody Heavy Blade", num_uses=1, deadly_distance=1, min_pickup_age=18),
    }
    rules = (
        _rule(900, 0, 901, 0, last_use_actor=False),
        _rule(900, 0, 0, 0, last_use_actor=True),
        _rule(910, 0, 911, 0, last_use_actor=True),
    )
    world_bundle = make_bundle(objs, rules)
    idx = build_transition_index(rules)

    # 1. Multi-use weapon (num_uses=3) must NOT use last_use_actor=True rule
    a1 = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=900, age=20.0)
    a2 = PlayerSnapshot(entity_id=2, x=2, y=0, facing=1, held_object_id=900, age=20.0)
    victim = PlayerSnapshot(entity_id=3, x=1, y=0, facing=1, held_object_id=0, age=20.0)
    d_multi = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),
            SimInputCommand(2, 2, TileAction(seq=1, action="use", x=1, y=0)),
        ),
        players={1: a1, 2: a2, 3: victim},
        tiles={(1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=10_000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(1),  # noqa: S311
    )
    # Only the first attacker hits; second attacker is blocked by same-tick immunity
    assert len(d_multi.combat_injuries) == 1
    assert d_multi.combat_injuries[0].attacker_entity_id == 1
    assert len(d_multi.held_changes) == 1
    assert d_multi.held_changes[0].new_held_object_id == 901

    # 2. blocked_by_age must short-circuit instead of falling through deadly_distance == 1 fallback
    young_attacker = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=910, age=10.0)
    d_age = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: young_attacker, 3: victim},
        tiles={(1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=10_000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(2),  # noqa: S311
    )
    assert not d_age.combat_injuries
    assert not d_age.held_changes


def test_fix5_pick_from_prob_set_matches_probset_under_and_over_unit_weights() -> None:
    under_cat = CategoryDef(
        parent_id=700,
        is_pattern=False,
        is_probability_set=True,
        object_ids=(701, 702),
        object_weights=(0.3, 0.2),
    )
    full_cat = CategoryDef(
        parent_id=710,
        is_pattern=False,
        is_probability_set=True,
        object_ids=(711, 712),
        object_weights=(0.6, 0.4),
    )
    over_cat = CategoryDef(
        parent_id=720,
        is_pattern=False,
        is_probability_set=True,
        object_ids=(721, 722),
        object_weights=(1.0, 0.5),
    )
    cats = {700: under_cat, 710: full_cat, 720: over_cat}

    # Under-unit (total=0.5): [0, 0.3] -> 701, (0.3, 0.5] -> 702, (0.5, 1.0] -> parent_id 700
    for sample, expected in ((0.0, 701), (0.29, 701), (0.31, 702), (0.51, 700), (0.99, 700)):
        assert pick_from_prob_set(700, cats, sample) == expected
        assert resolve_prob_set_pick(under_cat, sample) == expected

    # Full-unit (total=1.0): never falls back to parent_id even at 1.0
    assert pick_from_prob_set(710, cats, 0.59) == 711
    assert pick_from_prob_set(710, cats, 0.61) == 712
    assert pick_from_prob_set(710, cats, 1.0) == 712

    # Over-unit (total=1.5): normalized by total_weight=1.5
    assert pick_from_prob_set(720, cats, 0.5) == 721  # 0.5 * 1.5 = 0.75 <= 1.0
    assert pick_from_prob_set(720, cats, 0.8) == 722  # 0.8 * 1.5 = 1.20 > 1.0
