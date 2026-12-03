"""Regression tests for P0 server item usability fixes."""

from __future__ import annotations

from onelife_schema import (
    TileAction,
    TileDelta,
)
from onelife_server.core.containers import compute_effective_speed_mult
from onelife_server.core.movement import validate_player_move
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index, evaluate_transition
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops import process_due_decays, process_player_item_decays
from onelife_server.world.delta_applier import apply_step_deltas
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_item_usability_fixes_helpers import (
    make_bundle as _bundle,
)
from packages.server.tests.test_item_usability_fixes_helpers import (
    make_obj as _obj,
)
from packages.server.tests.test_item_usability_fixes_helpers import (
    make_rng as _rng,
)
from packages.server.tests.test_item_usability_fixes_helpers import (
    make_rule as _rule,
)


def test_p0_1_paver_leaves_floor_road_and_turns_on_marker() -> None:
    objs = {
        4425: _obj(4425, name="Running Paver West", speed_mult=1.0),
        4426: _obj(4426, name="Paved Road East West", floor=True, speed_mult=1.5),
        4432: _obj(4432, name="Paving Direction South", blocks_walking=True),
        4435: _obj(4435, name="Running Paver South", speed_mult=1.0),
    }
    rules = (
        _rule(-1, 4425, 0, 4425, auto_decay_seconds=1, move=7, desired_move_dist=1),
        _rule(4425, -1, 4426, 4425),
        _rule(4425, 4432, 0, 4435),
        _rule(-1, 4435, 0, 4435, auto_decay_seconds=1, move=5, desired_move_dist=1),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    entities = EntityTable()
    motion = AnimalMotionManager()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []

    # Place paver at (5, 5) and turning marker at (3, 5)
    grid.set_tile(5, 5, TileState(object_id=4425, decay_eta_ms=1000))
    grid.set_tile(3, 5, TileState(object_id=4432))
    wheel.schedule_tile(5, 5, 4425, 1000, slot_index=-1)

    # Step 1: (5, 5) -> (4, 5) empty tile -> leaves floor 4426 at (5, 5)
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=1000,
        rng=_rng(1),
        changed_tiles_by_chunk=changed,
        decay_events=events,
        entities=entities,
        animal_motion=motion,
    )
    assert grid.get_tile(5, 5).object_id == 0
    assert grid.get_tile(5, 5).floor_id == 4426
    assert grid.get_tile(4, 5).object_id == 4425

    # Step 2: (4, 5) -> (3, 5) hits marker 4432 -> transforms into 4435 Running Paver South
    next_eta = grid.get_tile(4, 5).decay_eta_ms
    assert next_eta > 1000
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=next_eta,
        rng=_rng(2),
        changed_tiles_by_chunk=changed,
        decay_events=events,
        entities=entities,
        animal_motion=motion,
    )
    assert grid.get_tile(4, 5).object_id == 0
    assert grid.get_tile(3, 5).object_id == 4435


def test_p0_1_bear_cave_spawns_bear_and_leaves_cave_only_on_first_step() -> None:
    objs = {
        648: _obj(648, name="Bear Cave", permanent=True),
        649: _obj(649, name="Bear Cave Empty", permanent=True),
        4762: _obj(4762, name="Sleepy Grizzly Bear", speed_mult=1.0),
    }
    rules = (
        _rule(-1, 648, 0, 4762, auto_decay_seconds=1, move=5, desired_move_dist=2),
        _rule(648, -1, 649, 4762),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    entities = EntityTable()
    motion = AnimalMotionManager()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []

    grid.set_tile(6, 6, TileState(object_id=648, decay_eta_ms=1000))
    wheel.schedule_tile(6, 6, 648, 1000, slot_index=-1)

    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=1000,
        rng=_rng(1),
        changed_tiles_by_chunk=changed,
        decay_events=events,
        entities=entities,
        animal_motion=motion,
    )
    # Step 1: cave 649 left at (6, 6), bear 4762 at (6, 5)
    assert grid.get_tile(6, 6).object_id == 649
    assert grid.get_tile(6, 5).object_id == 4762

    # Step 2: bear steps to (6, 4), clearing (6, 5) without spawning another cave
    motion.step_all(
        now_ms=5000,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    assert grid.get_tile(6, 5).object_id == 0
    assert grid.get_tile(6, 4).object_id == 4762


def test_p0_1_sheep_eats_carrot_row_via_fallback_motion() -> None:
    objs = {
        575: _obj(575, name="Domestic Sheep"),
        400: _obj(400, name="Carrot Row"),
        616: _obj(616, name="Sheep Eating Carrot Row"),
    }
    rules = (
        _rule(-1, 575, 0, 575, auto_decay_seconds=1, move=6, desired_move_dist=1),
        _rule(575, 400, 0, 616),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    entities = EntityTable()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []

    grid.set_tile(2, 2, TileState(object_id=575, decay_eta_ms=1000))
    grid.set_tile(3, 2, TileState(object_id=400))
    wheel.schedule_tile(2, 2, 575, 1000, slot_index=-1)

    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=1000,
        rng=_rng(1),
        changed_tiles_by_chunk=changed,
        decay_events=events,
        entities=entities,
        animal_motion=None,
    )
    assert grid.get_tile(2, 2).object_id == 0
    assert grid.get_tile(3, 2).object_id == 616


def test_p0_2_pvp_weapon_attack_and_block_empty_ground_person_rules() -> None:
    objs = {
        152: _obj(152, name="Bow and Arrow", deadly_distance=3, use_distance=5),
        749: _obj(749, name="Bow"),
        798: _obj(798, name="Arrow Wound"),
        3282: _obj(3282, name="Tattoo Needle"),
        191: _obj(191, name="Empty Needle"),
        900: _obj(900, name="Stone Wall", wall_layer=True, blocks_walking=True),
    }
    rules = (
        _rule(152, 0, 749, 798, last_use_actor=True),
        _rule(3282, 0, 191, 0, last_use_actor=False),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)

    # 1. Tattoo needle on empty ground must NOT match
    out_empty = evaluate_transition(
        t_idx, bundle, actor_id=3282, target_id=0, rng=_rng(1), allow_person_target=False
    )
    assert not out_empty.matched

    # 2. PvP bow shot within deadly_distance=3 with clear LOS succeeds and causes bleeding
    attacker = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=152, age=20.0)
    victim = PlayerSnapshot(entity_id=2, x=3, y=0, facing=-1, held_object_id=0, age=20.0)
    deltas = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=3, y=0)),),
        players={1: attacker, 2: victim},
        tiles={(3, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=5000,
        transition_index=t_idx,
        world_bundle=bundle,
        rng=_rng(1),
    )
    assert len(deltas.combat_injuries) == 1
    assert deltas.combat_injuries[0].victim_entity_id == 2
    assert deltas.held_changes[0].new_held_object_id == 749

    # Apply to EntityTable -> victim begins bleeding
    entities = EntityTable()
    e1 = entities.spawn_player(session_id=1, identifier="a", x=0, y=0)
    e1.held_object_id = 152
    e2 = entities.spawn_player(session_id=2, identifier="b", x=3, y=0)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    apply_step_deltas(
        deltas=deltas,
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_idx,
        world_bundle=bundle,
        rng_seed=1,
        epoch_seconds=3600,
        now_ms=5000,
        changed_tiles_by_chunk={},
    )
    assert e2.bleeding_until_ms > 5000
    assert e2.bleed_lethal_at_ms > 5000

    # 3. Wall blocking LOS prevents PvP hit
    blocked_deltas = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="use", x=3, y=0)),),
        players={1: attacker, 2: victim},
        tiles={(1, 0): TileSnapshot(object_id=900), (3, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=6000,
        transition_index=t_idx,
        world_bundle=bundle,
        rng=_rng(1),
    )
    assert len(blocked_deltas.combat_injuries) == 0


def test_p0_3_fuel_depleted_vehicle_auto_dismount_and_zero_speed_cannot_move() -> None:
    objs = {
        2396: _obj(
            2396, name="Running Car", rideable=True, speed_mult=2.5, num_slots=4, slot_size=2.0
        ),
        2400: _obj(
            2400, name="Empty Car", rideable=True, speed_mult=0.0, num_slots=4, slot_size=2.0
        ),
        50: _obj(50, name="Basket", containable=True, contain_size=1.0, num_slots=3, slot_size=1.0),
        60: _obj(60, name="Berry", containable=True, contain_size=0.5),
    }
    rules = (_rule(-1, 2396, 0, 2400, auto_decay_seconds=10),)
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)

    # speed_mult=0.0 mount must compute 0.0 (not clamped to 0.1) and block PlayerMove
    assert compute_effective_speed_mult(objs, {}, mounted_object_id=2400) == 0.0
    mv = validate_player_move(
        cur_x=0,
        cur_y=0,
        cur_facing=1,
        target_x=1,
        target_y=0,
        now_ms=2000,
        speed_mult=0.0,
    )
    assert not mv.allowed

    # Mounted car decaying to 2400 auto-dismounts and preserves 1st & 2nd level nested contents
    entities = EntityTable()
    ent = entities.spawn_player(session_id=1, identifier="driver", x=4, y=4)
    ent.mounted_object_id = 2396
    ent.mounted_decay_eta_ms = 1000
    ent.mounted_contained_ids = (50,)
    ent.mounted_contained_etas_ms = (0,)
    ent.mounted_contained_sub_ids = ((60,),)
    ent.mounted_contained_sub_etas_ms = ((0,),)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []

    dirty = process_player_item_decays(
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=1000,
        rng=_rng(1),
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    assert dirty
    assert ent.mounted_object_id == 0
    dropped = grid.get_tile(4, 4)
    assert dropped.object_id == 2400
    assert dropped.contained_ids == (50,)
    assert dropped.contained_sub_ids == ((60,),)
