"""Regression tests for all 15 P0/P1/P2 server item usability fixes."""

from __future__ import annotations

import random

from onelife_schema import (
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.containers import can_mount_object, compute_effective_speed_mult
from onelife_server.core.movement import validate_player_move
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index, evaluate_transition
from onelife_server.world.advanced_ops import AdvancedWorldState
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops import process_due_decays, process_player_item_decays
from onelife_server.world.delta_applier import apply_step_deltas
from onelife_server.world.entities import EntityTable
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.lifecycle_ops import sample_nearby_heat, step_all_physiology
from onelife_server.world.timing_wheel import DecayTimingWheel, encode_sub_slot_index


def _rng(seed: int = 1) -> random.Random:
    return random.Random(seed)  # noqa: S311


def _obj(
    oid: int,
    *,
    name: str = "",
    raw_description: str = "",
    floor: bool = False,
    wall_layer: bool = False,
    blocks_walking: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    permanent: bool = False,
    num_slots: int = 0,
    slot_size: float = 0.0,
    slots_locked: bool = False,
    slot_time_stretch: float = 1.0,
    containable: bool = False,
    contain_size: float = 0.0,
    rideable: bool = False,
    speed_mult: float = 1.0,
    deadly_distance: int = 0,
    use_distance: int = 1,
    r_value: float = 0.0,
    food_value: int = 0,
    heat_value: int = 0,
    min_pickup_age: int = 3,
    writable: bool = False,
    may_have_metadata: bool = False,
    death_marker: bool = False,
    road_parent_id: int = 0,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        base_name=name or f"Obj{oid}",
        raw_description=raw_description or (name or f"Obj{oid}"),
        food_value=food_value,
        heat_value=heat_value,
        r_value=r_value,
        speed_mult=speed_mult,
        blocks_walking=blocks_walking,
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        permanent=permanent,
        containable=containable,
        contain_size=contain_size,
        num_slots=num_slots,
        slot_size=slot_size,
        slots_locked=slots_locked,
        slot_time_stretch=slot_time_stretch,
        floor=floor,
        wall_layer=wall_layer,
        rideable=rideable,
        deadly_distance=deadly_distance,
        use_distance=use_distance,
        min_pickup_age=min_pickup_age,
        writable=writable,
        may_have_metadata=may_have_metadata,
        death_marker=death_marker,
        road_parent_id=road_parent_id,
        biomes=(),
        max_pickup_age=-1,
        vert_slot_rot=0.0,
        held_in_hand=False,
        map_chance=0.0,
        clothing="n",
        num_uses=1,
        use_chance=1.0,
        is_person=False,
        race=0,
        person_no_spawn=False,
        male=False,
        home_marker=False,
        floor_hugging=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=False,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
    last_use_actor: bool = False,
    last_use_target: bool = False,
    move: int = 0,
    desired_move_dist: int = 0,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=auto_decay_seconds,
        epoch_auto_decay=0,
        last_use_actor=last_use_actor,
        last_use_target=last_use_target,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        move=move,
        desired_move_dist=desired_move_dist,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        actor_change_chance=1.0,
        target_change_chance=1.0,
        new_actor_no_change=-1,
        new_target_no_change=-1,
        source_kind="test",
    )


def _bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=1,
        data_version=437,
        source_commit="test",
        objects=objects,
        transitions=transitions,
        categories={},
        ground_heat={0: 0.0},
    )


# ---------------------------------------------------------------------------
# P0-1: Moving object leave-tile & collision transitions
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# P0-2: PvP weapon attack + block person-only (actor, 0) on empty ground
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# P0-3: Fuel-depleted vehicle auto-dismount + speed_mult=0.0 blocks movement
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# P1-1, P1-2, P1-3: Nested sub-container overflow, auto-decay & shrink alignment
# ---------------------------------------------------------------------------


def test_p1_1_and_p1_3_overflow_preserves_sub_containers_and_shrink_aligns_indices() -> None:
    objs = {
        10: _obj(10, name="Large Cart", num_slots=2, slot_size=3.0),
        11: _obj(11, name="Small Cart", num_slots=1, slot_size=1.0),
        20: _obj(
            20, name="Big Crate", containable=True, contain_size=2.5, num_slots=2, slot_size=1.0
        ),
        21: _obj(
            21, name="Small Basket", containable=True, contain_size=1.0, num_slots=2, slot_size=1.0
        ),
        30: _obj(30, name="Apple", containable=True, contain_size=0.5),
        31: _obj(31, name="Carrot", containable=True, contain_size=0.5),
    }
    rules = (
        _rule(-1, 10, 0, 11, auto_decay_seconds=5),
        _rule(-1, 30, 0, 0, auto_decay_seconds=10),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []

    # Slot 0 is Big Crate (Apple 30, overflows), Slot 1 is Small Basket (Carrot 31, kept)
    grid.set_tile(
        5,
        5,
        TileState(
            object_id=10,
            decay_eta_ms=1000,
            contained_ids=(20, 21),
            contained_decay_etas_ms=(0, 0),
            contained_sub_ids=((30,), (31,)),
            contained_sub_etas_ms=((9000,), (0,)),
        ),
    )
    wheel.schedule_tile(5, 5, 10, 1000, slot_index=-1)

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
    )
    # P1-3: Small Cart kept Small Basket (index 1 -> index 0) with its Carrot 31 intact!
    tile = grid.get_tile(5, 5)
    assert tile.object_id == 11
    assert tile.contained_ids == (21,)
    assert tile.contained_sub_ids == ((31,),)

    # P1-1: Overflowed Big Crate landed nearby with Apple 30 and its timer preserved!
    crate_tiles = [(x, y, st) for x, y, st in grid.iter_non_empty_tiles() if st.object_id == 20]
    assert len(crate_tiles) == 1
    cx, cy, crate_st = crate_tiles[0]
    assert crate_st.contained_ids == (30,)
    assert crate_st.contained_decay_etas_ms == (9000,)
    due = wheel.pop_due(9000)
    assert any(d.x == cx and d.y == cy and d.expected_object_id == 30 for d in due)


def test_p1_2_level2_sub_container_auto_decay_player_and_ground() -> None:
    objs = {
        10: _obj(10, name="Cart", num_slots=2, slot_size=2.0),
        20: _obj(20, name="Basket", containable=True, contain_size=1.0, num_slots=2, slot_size=1.0),
        30: _obj(30, name="Hot Pie", containable=True, contain_size=0.5),
        31: _obj(31, name="Cold Pie", containable=True, contain_size=0.5),
    }
    rules = (_rule(-1, 30, 0, 31, auto_decay_seconds=5),)
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []

    # 1. Player held container level-2 decay
    entities = EntityTable()
    ent = entities.spawn_player(session_id=1, identifier="p1", x=2, y=2)
    ent.held_object_id = 10
    ent.held_contained_ids = (20,)
    ent.held_contained_etas_ms = (0,)
    ent.held_contained_sub_ids = ((30,),)
    ent.held_contained_sub_etas_ms = ((2000,),)
    dirty = process_player_item_decays(
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=2000,
        rng=_rng(1),
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    assert dirty
    assert ent.held_contained_sub_ids == ((31,),)

    # 2. Ground container level-2 decay (including rebuild_from_grid)
    grid.set_tile(
        4,
        4,
        TileState(
            object_id=10,
            contained_ids=(20,),
            contained_decay_etas_ms=(0,),
            contained_sub_ids=((30,),),
            contained_sub_etas_ms=((3000,),),
        ),
    )
    restored = wheel.rebuild_from_grid(grid)
    assert restored >= 1
    assert encode_sub_slot_index(0, 0) >= 1024
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=3000,
        rng=_rng(1),
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    assert grid.get_tile(4, 4).contained_sub_ids == ((31,),)


# ---------------------------------------------------------------------------
# P1-4: compute_indoors_status excludes trees & zero-r fallback
# ---------------------------------------------------------------------------


def test_p1_4_indoors_excludes_trees_and_accepts_walls_and_doors() -> None:
    objs = {
        45: _obj(
            45, name="Lombardy Poplar Tree", blocks_walking=True, wall_layer=False, r_value=0.0
        ),
        100: _obj(100, name="Adobe Wall", blocks_walking=True, wall_layer=True, r_value=0.8),
        114: _obj(114, name="Pine Door", blocks_walking=True, wall_layer=False, r_value=0.0),
        101: _obj(101, name="Thin Wall", blocks_walking=True, wall_layer=True, r_value=0.0),
    }

    # Ring of trees around (5, 5) -> NOT indoors
    grid_trees = ChunkGrid()
    grid_trees.ensure_chunk((0, 0))
    for x in range(4, 7):
        for y in range(4, 7):
            if (x, y) != (5, 5):
                grid_trees.set_tile(x, y, TileState(object_id=45))
    is_indoors_trees, indoor_r_trees = compute_indoors_status(grid_trees, objs, 5, 5)
    assert not is_indoors_trees
    assert indoor_r_trees == 0.0

    # Ring of real walls + Pine Door 114 -> indoors with r > 0
    grid_house = ChunkGrid()
    grid_house.ensure_chunk((0, 0))
    for x in range(4, 7):
        for y in range(4, 7):
            if (x, y) != (5, 5):
                oid = 114 if (x, y) == (5, 4) else 100
                grid_house.set_tile(x, y, TileState(object_id=oid))
    is_indoors_house, indoor_r_house = compute_indoors_status(grid_house, objs, 5, 5)
    assert is_indoors_house
    assert indoor_r_house > 0.7

    # Ring of zero-r walls -> indoors=True, but indoor_r == 0.0 (not 0.5)
    grid_zero = ChunkGrid()
    grid_zero.ensure_chunk((0, 0))
    for x in range(4, 7):
        for y in range(4, 7):
            if (x, y) != (5, 5):
                grid_zero.set_tile(x, y, TileState(object_id=101))
    is_indoors_zero, indoor_r_zero = compute_indoors_status(grid_zero, objs, 5, 5)
    assert is_indoors_zero
    assert indoor_r_zero == 0.0


# ---------------------------------------------------------------------------
# P1-5: Target use_distance (Snowman 2414..2418)
# ---------------------------------------------------------------------------


def test_p1_5_target_use_distance_snowman_at_distance_4() -> None:
    objs = {
        2414: _obj(2414, name="Snowman Stage 1", use_distance=4),
        2415: _obj(2415, name="Snowman Stage 2", use_distance=4),
        2407: _obj(2407, name="Snowball", use_distance=1),
    }
    rules = (_rule(2407, 2414, 0, 2415),)
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)
    p = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=2407, age=20.0)

    # Distance 4 succeeds
    d_ok = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=4, y=0)),),
        players={1: p},
        tiles={(4, 0): TileSnapshot(object_id=2414)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
        rng=_rng(1),
    )
    assert len(d_ok.tile_changes) == 1
    assert d_ok.tile_changes[0].new_object_id == 2415

    # Distance 5 rejected
    d_far = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="use", x=5, y=0)),),
        players={1: p},
        tiles={(5, 0): TileSnapshot(object_id=2414)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
        rng=_rng(1),
    )
    assert len(d_far.tile_changes) == 0


# ---------------------------------------------------------------------------
# P1-6: /write allows signs & non-Fresh graves, and grave decay preserves metadata
# ---------------------------------------------------------------------------


def test_p1_6_write_metadata_signs_and_aged_graves() -> None:
    objs = {
        977: _obj(977, name="Small Sign", writable=False, may_have_metadata=False),
        88: _obj(88, name="Fresh Grave", death_marker=True),
        89: _obj(89, name="Old Grave", raw_description="Old Grave #origGrave", death_marker=False),
        33: _obj(33, name="Sharp Stone"),
    }
    rules = (_rule(-1, 88, 0, 89, auto_decay_seconds=10),)
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    adv = AdvancedWorldState()

    grid.set_tile(1, 1, TileState(object_id=977))
    grid.set_tile(2, 1, TileState(object_id=89))
    grid.set_tile(3, 1, TileState(object_id=33))
    grid.set_tile(4, 1, TileState(object_id=88, decay_eta_ms=2000))

    assert adv.write_metadata(grid, 1, 1, "NORTH TO TOWN", world_objects=objs) > 0
    assert adv.read_metadata(grid, 1, 1) == "NORTH TO TOWN"
    assert adv.write_metadata(grid, 2, 1, "HERE LIES EVE", world_objects=objs) > 0
    assert adv.read_metadata(grid, 2, 1) == "HERE LIES EVE"
    assert adv.write_metadata(grid, 3, 1, "NOPE", world_objects=objs) == 0

    # Decay Fresh Grave 88 -> Old Grave 89 preserves metadata_id
    mid = adv.write_metadata(grid, 4, 1, "BELOVED FOUNDER", world_objects=objs)
    assert mid > 0
    wheel = DecayTimingWheel()
    wheel.schedule_tile(4, 1, 88, 2000, slot_index=-1)
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=2000,
        rng=_rng(1),
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert grid.get_tile(4, 1).object_id == 89
    assert grid.get_tile(4, 1).metadata_id == mid
    assert adv.read_metadata(grid, 4, 1) == "BELOVED FOUNDER"


# ---------------------------------------------------------------------------
# P1-7: wide_blocker would_trap_player fallback & step-back hint
# ---------------------------------------------------------------------------


def test_p1_7_wide_blocker_empty_ground_fallback_and_trap_hint() -> None:
    objs = {
        500: _obj(500, name="Wide Car Item"),
        501: _obj(
            501,
            name="Wide Car",
            blocks_walking=True,
            left_blocking_radius=1,
            right_blocking_radius=1,
        ),
        502: _obj(502, name="Narrow Frame"),
    }
    rules = (
        _rule(500, -1, 0, 501),
        _rule(500, 502, 0, 501),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)
    p = PlayerSnapshot(entity_id=1, x=5, y=5, facing=1, held_object_id=500, age=20.0)

    # 1. Empty-ground (actor, -1) on player's own tile falls back to adjacent empty tile (e.g. y=6)
    d_fb = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=5, y=5)),),
        players={1: p},
        tiles={(5, 5): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
        rng=_rng(1),
    )
    assert len(d_fb.tile_changes) == 1
    assert d_fb.tile_changes[0].new_object_id == 501
    assert d_fb.tile_changes[0].y != 5

    # 2. Narrow-to-wide upgrade at (6, 5) while player stands at (5, 5) -> blocked + hint!
    d_hint = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="use", x=6, y=5)),),
        players={1: p},
        tiles={(6, 5): TileSnapshot(object_id=502)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
        rng=_rng(1),
    )
    assert len(d_hint.tile_changes) == 0
    assert any("后退" in msg for eid, msg in d_hint.system_hints if eid == 1)


# ---------------------------------------------------------------------------
# P2-1: Baby can pickup/swap 2170 Rubber Ball (min_pickup_age=0)
# ---------------------------------------------------------------------------


def test_p2_1_baby_pickup_and_swap_rubber_ball() -> None:
    objs = {
        2170: _obj(2170, name="Rubber Ball", min_pickup_age=0),
        2171: _obj(2171, name="Toy Rattle", min_pickup_age=0),
        33: _obj(33, name="Sharp Stone", min_pickup_age=3),
    }
    baby = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0, age=1.0)
    other_baby = PlayerSnapshot(entity_id=2, x=1, y=0, facing=1, held_object_id=0, age=0.5)

    # Pickup 2170 succeeds for 1-year-old
    d1 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="pickup", x=0, y=0)),),
        players={1: baby},
        tiles={(0, 0): TileSnapshot(object_id=2170)},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d1.held_changes) == 1
    assert d1.held_changes[0].new_held_object_id == 2170

    # Swap 2170 with 2171 succeeds for 1-year-old
    baby_holding = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=2170, age=1.0)
    d2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="swap", x=0, y=0)),),
        players={1: baby_holding},
        tiles={(0, 0): TileSnapshot(object_id=2171)},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d2.held_changes) == 1
    assert d2.held_changes[0].new_held_object_id == 2171

    # Adult item (min_pickup_age=3) and carrying another baby remain blocked
    d3 = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, TileAction(seq=3, action="pickup", x=0, y=0)),
            SimInputCommand(1, 1, TileAction(seq=4, action="pickup", x=1, y=0)),
        ),
        players={1: baby, 2: other_baby},
        tiles={(0, 0): TileSnapshot(object_id=33), (1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d3.held_changes) == 0
    assert len(d3.carry_changes) == 0


# ---------------------------------------------------------------------------
# P2-2: Direct put/take on mounted vehicle container
# ---------------------------------------------------------------------------


def test_p2_2_mounted_vehicle_direct_put_and_take() -> None:
    objs = {
        700: _obj(
            700, name="Horse Cart", rideable=True, speed_mult=1.5, num_slots=4, slot_size=2.0
        ),
        50: _obj(50, name="Basket", containable=True, contain_size=1.0, num_slots=3, slot_size=1.0),
        60: _obj(60, name="Berry", containable=True, contain_size=0.5),
    }
    rider = PlayerSnapshot(
        entity_id=1,
        x=3,
        y=3,
        facing=1,
        held_object_id=50,
        held_contained_ids=(60,),
        held_contained_etas_ms=(0,),
        mounted_object_id=700,
        age=20.0,
    )
    # Put basket (containing berry) directly into mounted vehicle on self tile
    d_put = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="put", x=3, y=3)),),
        players={1: rider},
        tiles={(3, 3): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_put.mount_changes) == 1
    assert d_put.mount_changes[0].new_mounted_contained_ids == (50,)
    assert d_put.mount_changes[0].mounted_contained_sub_ids == ((60,),)
    assert d_put.held_changes[0].new_held_object_id == 0

    # Take basket back out of mounted vehicle on self tile
    rider_loaded = PlayerSnapshot(
        entity_id=1,
        x=3,
        y=3,
        facing=1,
        held_object_id=0,
        mounted_object_id=700,
        mounted_contained_ids=(50,),
        mounted_contained_etas_ms=(0,),
        mounted_contained_sub_ids=((60,),),
        mounted_contained_sub_etas_ms=((0,),),
        age=20.0,
    )
    d_take = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="take", x=3, y=3)),),
        players={1: rider_loaded},
        tiles={(3, 3): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_take.mount_changes) == 1
    assert d_take.mount_changes[0].new_mounted_contained_ids == ()
    assert d_take.held_changes[0].new_held_object_id == 50
    assert d_take.held_changes[0].new_held_contained_ids == (60,)


# ---------------------------------------------------------------------------
# P2-3: Bare-handed ground eat leaves residue
# ---------------------------------------------------------------------------


def test_p2_3_bare_handed_ground_eat_leaves_residue() -> None:
    objs = {
        300: _obj(300, name="Bowl of Stew", food_value=6),
        301: _obj(301, name="Empty Bowl"),
    }
    rules = (_rule(300, -1, 301, 0, last_use_actor=True),)
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)
    p = PlayerSnapshot(
        entity_id=1, x=2, y=2, facing=1, held_object_id=0, age=20.0, food=5, max_food=18
    )

    # Adjacent ground eat succeeds and leaves Empty Bowl 301 on ground
    d_eat = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="eat", x=3, y=2)),),
        players={1: p},
        tiles={(3, 2): TileSnapshot(object_id=300)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
        rng=_rng(1),
    )
    assert len(d_eat.food_changes) == 1
    assert d_eat.food_changes[0].new_food > 5
    assert len(d_eat.tile_changes) == 1
    assert d_eat.tile_changes[0].new_object_id == 301

    # Too far (cheb_dist == 2) rejected
    d_far = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="eat", x=4, y=2)),),
        players={1: p},
        tiles={(4, 2): TileSnapshot(object_id=300)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
        rng=_rng(1),
    )
    assert len(d_far.food_changes) == 0


# ---------------------------------------------------------------------------
# P2-4: Held heat/cold source affects player temperature
# ---------------------------------------------------------------------------


def test_p2_4_held_cold_source_cools_player_temperature() -> None:
    objs = {
        2411: _obj(2411, name="Huge Snowball", heat_value=-7),
    }
    bundle = _bundle(objs)
    t_idx = build_transition_index(())
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()

    assert sample_nearby_heat(grid, objs, 0, 0, held_object_id=0) == 0.0
    assert sample_nearby_heat(grid, objs, 0, 0, held_object_id=2411) < 0.0

    entities = EntityTable()
    p_bare = entities.spawn_player(session_id=1, identifier="bare", x=0, y=0)
    p_bare.temperature = 0.5
    p_snow = entities.spawn_player(session_id=2, identifier="snow", x=0, y=0)
    p_snow.temperature = 0.5
    p_snow.held_object_id = 2411

    step_all_physiology(
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_idx,
        world_bundle=bundle,
        world_seed=1,
        epoch_seconds=3600,
        grave_object_id=88,
        now_ms=10_000,
        dt_sec=1.0,
        seconds_per_year=60.0,
        schedule_tile_fn=lambda x, y, oid, now: 0,
        remove_session_fn=lambda sid: None,
        changed_tiles_by_chunk={},
        phys_events=[],
        per_session={},
    )
    assert p_snow.temperature < p_bare.temperature


# ---------------------------------------------------------------------------
# P2-5: Block anomalous test/effect rideables & clean dead object_id road check
# ---------------------------------------------------------------------------


def test_p2_5_block_anomalous_rideables_and_floor_only_road_speed() -> None:
    for bad_id in (4735, 4960, 4963):
        assert not can_mount_object(_obj(bad_id, rideable=True, speed_mult=2.0))
    assert can_mount_object(_obj(770, name="Horse", rideable=True, speed_mult=2.0))

    objs = {
        4426: _obj(4426, name="Paved Road", floor=True, speed_mult=1.5),
        9999: _obj(9999, name="Road Marker", road_parent_id=4426, speed_mult=2.0),
    }
    # Verify PlayerMove ignores dead object_id road_parent_id while honoring floor_id road speed
    base_player = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=0,
        age=20.0,
        last_move_ms=1000,
        move_budget_tiles=0.0,
    )
    d_plain = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, PlayerMove(seq=1, target_x=1, target_y=0)),),
        players={1: base_player},
        tiles={(0, 0): TileSnapshot(object_id=0), (1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1400,
    )
    d_marker = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, PlayerMove(seq=1, target_x=1, target_y=0)),),
        players={1: base_player},
        tiles={(0, 0): TileSnapshot(object_id=9999), (1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1400,
    )
    d_floor = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, PlayerMove(seq=1, target_x=1, target_y=0)),),
        players={1: base_player},
        tiles={(0, 0): TileSnapshot(object_id=0, floor_id=4426), (1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1400,
    )
    assert len(d_plain.moves) == 1 and len(d_marker.moves) == 1 and len(d_floor.moves) == 1
    assert d_marker.moves[0].new_move_budget_tiles == d_plain.moves[0].new_move_budget_tiles
    assert d_floor.moves[0].new_move_budget_tiles > d_plain.moves[0].new_move_budget_tiles
