"""Regression tests for P2 server item usability fixes."""

from __future__ import annotations

from onelife_schema import (
    PlayerMove,
    TileAction,
)
from onelife_server.core.containers import can_mount_object
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.world.chunk_grid import ChunkGrid
from onelife_server.world.entities import EntityTable
from onelife_server.world.lifecycle_ops import sample_nearby_heat, step_all_physiology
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
