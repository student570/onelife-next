"""Regression tests for P1 server item usability fixes."""

from __future__ import annotations

from onelife_schema import (
    TileAction,
    TileDelta,
)
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.world.advanced_ops import AdvancedWorldState
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops import process_due_decays, process_player_item_decays
from onelife_server.world.entities import EntityTable
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.timing_wheel import DecayTimingWheel, encode_sub_slot_index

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

    # Non-weapon target use_distance=4 is capped to adjacent interaction (dist <= 1)
    d_ok = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): TileSnapshot(object_id=2414)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
        rng=_rng(1),
    )
    assert len(d_ok.tile_changes) == 1
    assert d_ok.tile_changes[0].new_object_id == 2415

    # Distance 2 and 4 rejected (no remote non-weapon interaction)
    for seq_i, dist_x in ((2, 2), (3, 4)):
        d_far = evaluate_tick_commands(
            commands=(SimInputCommand(1, 1, TileAction(seq=seq_i, action="use", x=dist_x, y=0)),),
            players={1: p},
            tiles={(dist_x, 0): TileSnapshot(object_id=2414)},
            world_objects=objs,
            now_ms=1000,
            transition_index=t_idx,
            world_bundle=bundle,
            rng=_rng(1),
        )
        assert len(d_far.tile_changes) == 0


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
