"""Regression tests for R2 Track A core crafting, container, combat, and compiler fixes."""

from __future__ import annotations

import random

from onelife_asset_compiler.expanders.used_transition_expander import (
    expand_used_object_transitions,
)
from onelife_schema import (
    ObjectDef,
    ObjectTags,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
)
from onelife_server.core.container_mount_ops import try_put_mounted, try_take_mounted
from onelife_server.core.container_wear_ops import try_put_worn, try_take_worn
from onelife_server.core.container_worn_transitions import try_worn_clothing_transition
from onelife_server.core.step_combat_actions import try_pvp_attack
from onelife_server.core.step_kernel import evaluate_tick_commands
from onelife_server.core.step_pickup_swap import handle_swap
from onelife_server.core.step_types import (
    ClothingChangedDelta,
    CombatInjuryDelta,
    MountChangedDelta,
    PlayerSnapshot,
    SimInputCommand,
    StepContext,
    StepDeltas,
    TileSnapshot,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.world.chunk_grid import ChunkGrid
from onelife_server.world.delta_applier import apply_step_deltas
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel


def _rng() -> random.Random:
    return random.Random(1)  # noqa: S311


def _sobj(
    oid: int,
    name: str,
    *,
    permanent: bool = False,
    deadly_distance: int = 0,
    use_distance: int = 1,
    side_access: bool = False,
    blocking_radius: int = 0,
    num_slots: int = 0,
    slot_size: float = 1.0,
    clothing: str = "n",
    rideable: bool = False,
    speed_mult: float = 1.0,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=permanent,
        min_pickup_age=0,
        max_pickup_age=-1,
        containable=True,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=True,
        rideable=rideable,
        blocks_walking=False,
        left_blocking_radius=blocking_radius,
        right_blocking_radius=blocking_radius,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=0,
        speed_mult=speed_mult,
        clothing=clothing,
        deadly_distance=deadly_distance,
        use_distance=use_distance,
        num_slots=num_slots,
        slot_size=slot_size,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=False,
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=False,
        home_marker=False,
        floor=False,
        floor_hugging=False,
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=0,
        var_is_numeral=False,
        use_var_serial_numbers=False,
        side_access=side_access,
    )


def _bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...],
) -> ServerWorldBundle:
    return ServerWorldBundle(3, 437, "r2-test", objects, {}, transitions, {})


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    la: bool = False,
    lt: bool = False,
) -> TransitionRule:
    return TransitionRule(
        actor,
        target,
        new_actor,
        new_target,
        0,
        0,
        0.0,
        0.0,
        False,
        False,
        False,
        False,
        la,
        lt,
        0,
        1,
    )


def _player(
    eid: int,
    x: int = 0,
    y: int = 0,
    *,
    held_object_id: int = 0,
    clothing_slots: tuple[tuple[str, int], ...] = (),
    clothing_contained_ids: tuple[tuple[str, tuple[int, ...]], ...] = (),
    mounted_object_id: int = 0,
    speed_mult: float = 1.0,
) -> PlayerSnapshot:
    return PlayerSnapshot(
        entity_id=eid,
        x=x,
        y=y,
        facing=0,
        age=20.0,
        food=20,
        max_food=20,
        yum_bonus=0,
        held_object_id=held_object_id,
        speed_mult=speed_mult,
        move_budget_tiles=4.0,
        last_move_ms=0,
        clothing_slots=clothing_slots,
        clothing_contained_ids=clothing_contained_ids,
        mounted_object_id=mounted_object_id,
    )


def _make_ctx(
    players: dict[int, PlayerSnapshot],
    tiles: dict[tuple[int, int], TileSnapshot],
    objects: dict[int, ServerObjectDef],
    bundle: ServerWorldBundle,
) -> StepContext:
    return StepContext(
        players=players,
        tiles=tiles,
        world_objects=objects,
        now_ms=10_000,
        transition_index=build_transition_index(bundle.transitions),
        world_bundle=bundle,
        sim_rng=_rng(),
        epoch_seconds=100,
        property_guard=None,
    )


def test_a1_1_pvp_permanent_wound_not_dropped_to_tile() -> None:
    """A1-1: Permanent wound object must not pollute tiles; CombatInjuryDelta still records it."""
    objects = {
        10: _sobj(10, "Knife", deadly_distance=1),
        11: _sobj(11, "Bloody Knife", deadly_distance=1),
        20: _sobj(20, "Knife Wound", permanent=True),
        30: _sobj(30, "Loaded Bow", deadly_distance=5),
        31: _sobj(31, "Empty Bow"),
        32: _sobj(32, "Arrow", permanent=False),
    }
    bundle = _bundle(objects, (_rule(10, 0, 11, 20, la=True), _rule(30, 0, 31, 32, la=True)))

    attacker, victim = _player(1, 0, 0, held_object_id=10), _player(2, 1, 0)
    ctx = _make_ctx({1: attacker, 2: victim}, {(1, 0): TileSnapshot(object_id=0)}, objects, bundle)
    assert try_pvp_attack(ctx, attacker, TileAction(1, "use", 1, 0), objects[10], cheb_dist=1)
    assert ctx.local_tiles[(1, 0)].object_id == 0
    assert ctx.tile_changes == []
    assert len(ctx.combat_injuries) == 1 and ctx.combat_injuries[0].wound_object_id == 20

    archer, victim2 = _player(1, 0, 0, held_object_id=30), _player(2, 3, 0)
    ctx2 = _make_ctx({1: archer, 2: victim2}, {(3, 0): TileSnapshot(object_id=0)}, objects, bundle)
    assert try_pvp_attack(ctx2, archer, TileAction(2, "use", 3, 0), objects[30], cheb_dist=3)
    assert ctx2.local_tiles[(3, 0)].object_id == 32 and len(ctx2.tile_changes) == 1


def test_a1_2_pvp_immunity_persists_and_preserves_active_snake_venom() -> None:
    """A1-2: apply_step_deltas persists 3s immunity and keeps snake hazard 764 while bleeding."""
    bundle = _bundle({}, ())
    entities, grid, wheel = EntityTable(), ChunkGrid(), DecayTimingWheel()

    victim = entities.spawn_player(1, "v1", x=5, y=5, age=20.0, food=20)
    victim.last_hazard_object_id, victim.bleed_lethal_at_ms = 764, 25_000
    victim2 = entities.spawn_player(2, "v2", x=6, y=5, age=20.0, food=20)
    victim2.last_hazard_object_id, victim2.bleed_lethal_at_ms = 418, 25_000

    deltas = StepDeltas(
        moves=(),
        held_changes=(),
        tile_changes=(),
        food_changes=(),
        clothing_changes=(),
        mount_changes=(),
        carry_changes=(),
        home_changes=(),
        combat_injuries=(
            CombatInjuryDelta(99, victim.entity_id, 560, 0, 5, 5),
            CombatInjuryDelta(99, victim2.entity_id, 560, 0, 6, 5),
        ),
        audit_events=(),
    )
    apply_step_deltas(
        deltas=deltas,
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=build_transition_index(bundle.transitions),
        world_bundle=bundle,
        rng_seed=1,
        epoch_seconds=100,
        now_ms=10_000,
        changed_tiles_by_chunk={},
    )
    assert victim.hazard_immune_until_ms == 13_000
    assert victim.last_attacker_entity_id == 99 and victim.last_hazard_object_id == 764
    assert victim2.hazard_immune_until_ms == 13_000 and victim2.last_hazard_object_id == 0


def test_a1_3_compiler_preserve_pvp_last_use_narrows_to_single_use_non_permanent_la() -> None:
    """A1-3: Only (actor, 0, LA=True, LT=False) on non-permanent deadly weapons is preserved."""

    def _cobj(oid: int, *, deadly: int, permanent: bool) -> ObjectDef:
        return ObjectDef(
            oid,
            ObjectTags(raw_description=f"O{oid}", base_name=f"O{oid}", permanent=permanent),
            0.0,
            0,
            0.0,
            0,
            1.0,
            0.0,
            0.0,
            "n",
            0.0,
            0.0,
            deadly,
            1,
            num_slots=0,
            slot_size=1.0,
            slot_time_stretch=1.0,
            slots_locked=False,
            slots=(),
            num_uses=1,
            use_chance=1.0,
            layers=(),
        )

    objs = {1: _cobj(1, deadly=5, permanent=False), 2: _cobj(2, deadly=1, permanent=True)}
    rules = [
        _rule(1, 0, 10, 11, la=True, lt=False),
        _rule(1, 0, 10, 12, la=False, lt=True),
        _rule(1, 0, 10, 13, la=True, lt=True),
        _rule(2, 0, 10, 14, la=True, lt=False),
    ]
    to_delete, _ = expand_used_object_transitions(rules, objs)
    assert (1, 0, True, False) not in to_delete
    assert {(1, 0, False, True), (1, 0, True, True), (2, 0, True, False)}.issubset(to_delete)


def test_a1_4_ranged_weapon_and_side_access_distance_guards() -> None:
    """A1-4: side_access needs side_access & same row; non-animal use ignores deadly_distance."""
    objects = {
        10: _sobj(10, "Bow", deadly_distance=5, use_distance=1),
        20: _sobj(20, "Crafting Table", permanent=True),
        21: _sobj(21, "Crafted Result", permanent=True),
        30: _sobj(30, "Bear", permanent=True, deadly_distance=1),
        31: _sobj(31, "Dead Bear", permanent=True),
        40: _sobj(40, "Wide NoSA", permanent=True, side_access=False, blocking_radius=3),
        41: _sobj(41, "Wide SA", permanent=True, side_access=True, blocking_radius=3),
        42: _sobj(42, "Used Wide", permanent=True),
    }
    rules = (
        _rule(10, 20, 10, 21),
        _rule(10, 30, 10, 31),
        _rule(-2, 40, -1, 42),
        _rule(-2, 41, -1, 42),
    )
    bundle = _bundle(objects, rules)
    t_idx = build_transition_index(bundle.transitions)
    p = _player(1, 0, 0, held_object_id=10)

    def _run(tx: int, ty: int, oid: int) -> StepDeltas:
        return evaluate_tick_commands(
            commands=(SimInputCommand(1, 1, TileAction(1, "use", tx, ty)),),
            players={1: p},
            tiles={(tx, ty): TileSnapshot(object_id=oid)},
            world_objects=objects,
            now_ms=10_000,
            transition_index=t_idx,
            world_bundle=bundle,
            rng=_rng(),
        )

    assert _run(2, 0, 20).tile_changes == ()
    assert _run(3, 0, 20).tile_changes == ()
    assert _run(4, 0, 20).tile_changes == ()
    assert _run(4, 0, 30).tile_changes == ()
    hunt = _run(3, 0, 30)
    assert len(hunt.tile_changes) == 1 and hunt.tile_changes[0].new_object_id == 31
    assert _run(4, 0, 40).tile_changes == ()
    sa_same = _run(4, 0, 41)
    assert len(sa_same.tile_changes) == 1 and sa_same.tile_changes[0].new_object_id == 42
    assert _run(0, 4, 41).tile_changes == ()


def test_a1_5_put_take_worn_slot_index_not_hijacked_by_other_slot_container() -> None:
    """A1-5: Explicit slot_index runs target slot's transition before other slots' containers."""
    objects = {
        100: _sobj(100, "Arrow"),
        200: _sobj(200, "Empty Quiver", clothing="t"),
        201: _sobj(201, "Loaded Quiver", clothing="t"),
        300: _sobj(300, "Backpack", clothing="b", num_slots=4, slot_size=2.0),
        301: _sobj(301, "Berry"),
    }
    bundle = _bundle(objects, (_rule(100, 200, 0, 201), _rule(0, 201, 100, 200)))
    t_idx = build_transition_index(bundle.transitions)

    p_put = _player(1, held_object_id=100, clothing_slots=(("t", 200), ("b", 300)))
    lp: dict[int, PlayerSnapshot] = {1: p_put}
    assert try_put_worn(
        msg=TileAction(1, "put_worn", 0, 0, slot_index=1),
        p=p_put,
        i_obj=objects[100],
        has_sub=False,
        world_objects=objects,
        now_ms=10_000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=lp,
        held_changes=[],
        clothing_changes=[],
        audit_events=[],
        transition_index=t_idx,
        world_bundle=bundle,
        sim_rng=_rng(),
    )
    assert dict(lp[1].clothing_slots)["t"] == 201 and lp[1].clothing_contained_ids == ()

    p_take = _player(
        1,
        clothing_slots=(("t", 201), ("b", 300)),
        clothing_contained_ids=(("b", (301,)),),
    )
    lp2: dict[int, PlayerSnapshot] = {1: p_take}
    assert try_take_worn(
        msg=TileAction(2, "take_worn", 0, 0, slot_index=1),
        p=p_take,
        world_objects=objects,
        now_ms=10_000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=lp2,
        held_changes=[],
        clothing_changes=[],
        audit_events=[],
        transition_index=t_idx,
        world_bundle=bundle,
        sim_rng=_rng(),
    )
    assert lp2[1].held_object_id == 100
    assert dict(lp2[1].clothing_slots)["t"] == 200
    assert dict(lp2[1].clothing_contained_ids)["b"] == (301,)


def test_a1_6_mount_put_take_recomputes_speed_mult() -> None:
    """A1-6: try_put_mounted and try_take_mounted recompute effective speed_mult."""
    objects = {
        500: _sobj(500, "Horse Cart", rideable=True, num_slots=2, slot_size=2.0, speed_mult=1.5),
        501: _sobj(501, "Heavy Crate", speed_mult=0.5),
    }
    p = _player(1, held_object_id=501, mounted_object_id=500, speed_mult=0.75)
    lp: dict[int, PlayerSnapshot] = {1: p}
    mc: list[MountChangedDelta] = []
    assert try_put_mounted(
        p=p,
        i_obj=objects[501],
        has_sub=False,
        world_objects=objects,
        now_ms=10_000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=lp,
        held_changes=[],
        mount_changes=mc,
        audit_events=[],
    )
    assert lp[1].speed_mult == 1.5 and mc[-1].new_speed_mult == 1.5

    stale = _player(1, mounted_object_id=500, speed_mult=0.75)
    stale_with_item = PlayerSnapshot(
        **{f: getattr(lp[1], f) for f in lp[1].__struct_fields__ if f != "speed_mult"},
        speed_mult=stale.speed_mult,
    )
    lp[1] = stale_with_item
    mc2: list[MountChangedDelta] = []
    assert try_take_mounted(
        msg=TileAction(1, "take_mounted", 0, 0, slot_index=0),
        p=lp[1],
        world_objects=objects,
        now_ms=10_000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=lp,
        held_changes=[],
        mount_changes=mc2,
        audit_events=[],
    )
    assert lp[1].speed_mult == 0.75 and mc2[-1].new_speed_mult == 0.75


def test_a1_7_worn_transition_filters_zero_decay_etas() -> None:
    """A1-7: try_worn_clothing_transition omits 0-value ETAs from clothing_decay_etas_ms."""
    objects = {
        100: _sobj(100, "Arrow"),
        200: _sobj(200, "Empty Quiver", clothing="t"),
        201: _sobj(201, "Loaded Quiver", clothing="t"),
        300: _sobj(300, "Hat", clothing="h"),
    }
    bundle = _bundle(objects, (_rule(100, 200, 0, 201),))
    p = _player(1, held_object_id=100, clothing_slots=(("h", 300), ("t", 200)))
    lp: dict[int, PlayerSnapshot] = {1: p}
    cc: list[ClothingChangedDelta] = []
    assert try_worn_clothing_transition(
        p=p,
        world_objects=objects,
        now_ms=10_000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=lp,
        held_changes=[],
        clothing_changes=cc,
        audit_events=[],
        transition_index=build_transition_index(bundle.transitions),
        world_bundle=bundle,
        sim_rng=_rng(),
    )
    assert lp[1].clothing_decay_etas_ms == () and cc[-1].new_clothing_decay_etas_ms == ()


def test_a1_8_tattoo_needle_non_lethal_and_swap_unknown_held_blocked() -> None:
    """A1-8: Tattoo needle is non-lethal in PvP; handle_swap rejects unknown held object ID."""
    objects = {600: _sobj(600, "Tattoo Needle", deadly_distance=1), 601: _sobj(601, "Stone")}
    bundle = _bundle(objects, ())

    attacker, victim = _player(1, 0, 0, held_object_id=600), _player(2, 1, 0)
    ctx = _make_ctx({1: attacker, 2: victim}, {(1, 0): TileSnapshot(object_id=0)}, objects, bundle)
    assert not try_pvp_attack(ctx, attacker, TileAction(1, "use", 1, 0), objects[600], cheb_dist=1)
    assert ctx.combat_injuries == []

    swapper = _player(1, 0, 0, held_object_id=99999)
    swap_ctx = _make_ctx({1: swapper}, {(1, 0): TileSnapshot(object_id=601)}, objects, bundle)
    handle_swap(
        swap_ctx, swapper, TileAction(2, "swap", 1, 0), (1, 0), swap_ctx.local_tiles[(1, 0)]
    )
    assert swap_ctx.local_tiles[(1, 0)].object_id == 601
    assert swap_ctx.local_players[1].held_object_id == 99999
    assert swap_ctx.tile_changes == [] and swap_ctx.held_changes == []
