"""Unit tests for Round 2 core fixes issues 1-3 (nested sub-containers, drops, handheld)."""

from __future__ import annotations

from onelife_schema import (
    TileAction,
)
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index

from packages.server.tests.test_r2_core_fixes_helpers import (
    bundle as _bundle,
)
from packages.server.tests.test_r2_core_fixes_helpers import (
    obj as _obj,
)
from packages.server.tests.test_r2_core_fixes_helpers import (
    rule as _rule,
)


def test_r2_issue1_use_preserves_and_migrates_nested_sub_containers() -> None:
    fuel = _obj(10, "Fuel")
    car_empty = _obj(20, "Car Empty", num_slots=4, slot_size=3.0)
    car_fueled = _obj(21, "Car Fueled", num_slots=4, slot_size=3.0, rideable=True, speed_mult=2.5)
    basket = _obj(30, "Basket", contain_size=2.0, num_slots=3, slot_size=1.0)
    berry = _obj(31, "Berry", contain_size=1.0)
    horse = _obj(40, "Horse", permanent=True)
    held_cart = _obj(41, "Held Cart", num_slots=4, slot_size=3.0)
    hitched_cart = _obj(
        42, "Hitched Cart", num_slots=4, slot_size=3.0, rideable=True, speed_mult=2.0
    )

    objs = {
        10: fuel,
        20: car_empty,
        21: car_fueled,
        30: basket,
        31: berry,
        40: horse,
        41: held_cart,
        42: hitched_cart,
    }
    rules = (
        _rule(10, 20, 0, 21),  # refuel car on ground
        _rule(41, 40, 0, 42),  # hitch held cart to horse on ground
        _rule(0, 42, 41, 40),  # unhitch cart back to hand
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)

    # 1a. Same-side transform (fueling car on tile) retains contained_sub_ids/etas_ms
    p1 = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=10)
    t1 = TileSnapshot(
        object_id=20,
        contained_ids=(30,),
        contained_decay_etas_ms=(50_000,),
        contained_sub_ids=((31, 31),),
        contained_sub_etas_ms=((60_000, 70_000),),
    )
    d1 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: p1},
        tiles={(1, 0): t1},
        world_objects=objs,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d1.tile_changes) == 1
    assert d1.tile_changes[0].new_object_id == 21
    assert d1.tile_changes[0].contained_ids == (30,)
    assert d1.tile_changes[0].contained_sub_ids == ((31, 31),)
    assert d1.tile_changes[0].contained_sub_etas_ms == ((60_000, 70_000),)

    # 1b. Cross-end migration: hitch held cart -> tile, then unhitch tile -> hand
    p2 = PlayerSnapshot(
        entity_id=2,
        x=0,
        y=0,
        facing=1,
        held_object_id=41,
        held_contained_ids=(30,),
        held_contained_etas_ms=(55_000,),
        held_contained_sub_ids=((31,),),
        held_contained_sub_etas_ms=((65_000,),),
    )
    d2 = evaluate_tick_commands(
        commands=(
            SimInputCommand(2, 2, TileAction(seq=1, action="use", x=1, y=0)),
            SimInputCommand(2, 2, TileAction(seq=2, action="use", x=1, y=0)),
        ),
        players={2: p2},
        tiles={(1, 0): TileSnapshot(object_id=40)},
        world_objects=objs,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d2.tile_changes) == 2
    assert d2.tile_changes[0].new_object_id == 42
    assert d2.tile_changes[0].contained_ids == (30,)
    assert d2.tile_changes[0].contained_sub_ids == ((31,),)
    assert d2.tile_changes[0].contained_sub_etas_ms == ((65_000,),)

    assert len(d2.held_changes) == 2
    assert d2.held_changes[1].new_held_object_id == 41
    assert d2.held_changes[1].new_held_contained_ids == (30,)
    assert d2.held_changes[1].new_held_contained_sub_ids == ((31,),)
    assert d2.held_changes[1].new_held_contained_sub_etas_ms == ((65_000,),)


def test_r2_issue1_mount_and_dismount_preserve_nested_sub_containers() -> None:
    cart = _obj(50, "Horse Cart", num_slots=4, slot_size=3.0, rideable=True, speed_mult=2.0)
    basket = _obj(51, "Basket", contain_size=2.0, num_slots=3, slot_size=1.0)
    berry = _obj(52, "Berry", contain_size=1.0)
    objs = {50: cart, 51: basket, 52: berry}

    p = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0)
    t = TileSnapshot(
        object_id=50,
        contained_ids=(51,),
        contained_decay_etas_ms=(80_000,),
        contained_sub_ids=((52, 52),),
        contained_sub_etas_ms=((90_000, 95_000),),
    )
    deltas = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, TileAction(seq=1, action="mount", x=1, y=0)),
            SimInputCommand(1, 1, TileAction(seq=2, action="dismount", x=1, y=0)),
        ),
        players={1: p},
        tiles={(1, 0): t},
        world_objects=objs,
        now_ms=10_000,
    )
    assert len(deltas.mount_changes) == 2
    assert deltas.mount_changes[0].new_mounted_object_id == 50
    assert deltas.mount_changes[0].mounted_contained_sub_ids == ((52, 52),)
    assert deltas.mount_changes[0].mounted_contained_sub_etas_ms == ((90_000, 95_000),)

    assert deltas.mount_changes[1].new_mounted_object_id == 0
    assert deltas.mount_changes[1].mounted_contained_sub_ids == ()

    assert len(deltas.tile_changes) == 2
    assert deltas.tile_changes[1].new_object_id == 50
    assert deltas.tile_changes[1].contained_ids == (51,)
    assert deltas.tile_changes[1].contained_sub_ids == ((52, 52),)
    assert deltas.tile_changes[1].contained_sub_etas_ms == ((90_000, 95_000),)


def test_r2_issue2_drop_honors_generic_placement_and_preserves_normal_drop() -> None:
    held_perm_cart = _obj(100, "Held Perm Cart", permanent=True, num_slots=2, slot_size=2.0)
    ground_cart = _obj(101, "Ground Cart", permanent=False, num_slots=2, slot_size=2.0)
    basket = _obj(102, "Basket", contain_size=2.0, num_slots=2, slot_size=1.0)
    berry = _obj(103, "Berry", contain_size=1.0)
    blocking_wall = _obj(104, "Placed Wall", blocks_walking=True)
    wall_kit = _obj(105, "Wall Kit", permanent=True)
    empty_kit = _obj(106, "Empty Kit")
    pie = _obj(107, "Pie", food_value=8)

    objs = {
        100: held_perm_cart,
        101: ground_cart,
        102: basket,
        103: berry,
        104: blocking_wall,
        105: wall_kit,
        106: empty_kit,
        107: pie,
    }
    rules = (
        _rule(100, -1, 0, 101),  # drop permanent cart -> ground cart + empty hand
        _rule(105, -1, 106, 104),  # drop wall kit -> residue in hand + blocking wall on ground
        _rule(107, -1, 0, 0),  # eat-consume rule (new_target == 0) MUST NOT trigger on drop
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)

    # 2a. Permanent held cart converts via (100, -1) -> (0, 101) with nested container migration
    p1 = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=100,
        held_contained_ids=(102,),
        held_contained_etas_ms=(40_000,),
        held_contained_sub_ids=((103,),),
        held_contained_sub_etas_ms=((45_000,),),
    )
    d1 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="drop", x=1, y=0)),),
        players={1: p1},
        tiles={},
        world_objects=objs,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d1.tile_changes) == 1
    assert d1.tile_changes[0].new_object_id == 101
    assert d1.tile_changes[0].contained_ids == (102,)
    assert d1.tile_changes[0].contained_sub_ids == ((103,),)
    assert d1.held_changes[0].new_held_object_id == 0

    # 2b. Blocking placement checks would_trap_player: cannot drop on self tile (0,0),
    # spills to adjacent open tile and leaves residue 106 in hand
    p2 = PlayerSnapshot(entity_id=2, x=0, y=0, facing=1, held_object_id=105)
    d2 = evaluate_tick_commands(
        commands=(SimInputCommand(2, 2, TileAction(seq=1, action="drop", x=0, y=0)),),
        players={2: p2},
        tiles={},
        world_objects=objs,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d2.tile_changes) == 1
    assert (d2.tile_changes[0].x, d2.tile_changes[0].y) != (0, 0)
    assert d2.tile_changes[0].new_object_id == 104
    assert d2.held_changes[0].new_held_object_id == 106

    # 2c. Normal food with (107, -1) -> (0, 0) consume rule drops normally onto ground
    p3 = PlayerSnapshot(entity_id=3, x=0, y=0, facing=1, held_object_id=107)
    d3 = evaluate_tick_commands(
        commands=(SimInputCommand(3, 3, TileAction(seq=1, action="drop", x=1, y=0)),),
        players={3: p3},
        tiles={},
        world_objects=objs,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d3.tile_changes) == 1
    assert d3.tile_changes[0].new_object_id == 107
    assert d3.held_changes[0].new_held_object_id == 0


def test_r2_issue3_handheld_container_take_and_put() -> None:
    cart = _obj(200, "Cart", contain_size=3.0, num_slots=2, slot_size=2.0, slot_time_stretch=2.0)
    basket = _obj(201, "Basket", contain_size=2.0, num_slots=2, slot_size=1.0)
    berry = _obj(202, "Berry", contain_size=1.0)
    wall = _obj(203, "Wall", permanent=True, blocks_walking=True)
    objs = {200: cart, 201: basket, 202: berry, 203: wall}

    # 3a. Put pickupable ground basket (containing berries) into held cart
    p = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=200)
    ground_basket = TileSnapshot(
        object_id=201,
        contained_ids=(202,),
        contained_decay_etas_ms=(50_000,),
        decay_eta_ms=30_000,
    )
    d_put = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="put", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): ground_basket},
        world_objects=objs,
        now_ms=10_000,
    )
    assert len(d_put.tile_changes) == 1
    assert d_put.tile_changes[0].new_object_id == 0
    assert len(d_put.held_changes) == 1
    assert d_put.held_changes[0].new_held_object_id == 200
    assert d_put.held_changes[0].new_held_contained_ids == (201,)
    assert d_put.held_changes[0].new_held_contained_sub_ids == ((202,),)
    assert d_put.held_changes[0].new_held_contained_sub_etas_ms == ((50_000,),)

    # 3b. Reject 3-level nesting when ground tile already has contained_sub_ids
    deep_ground = TileSnapshot(
        object_id=201,
        contained_ids=(202,),
        contained_sub_ids=((202,),),
    )
    d_reject_nest = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="put", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): deep_ground},
        world_objects=objs,
        now_ms=10_000,
    )
    assert not d_reject_nest.held_changes
    assert not d_reject_nest.tile_changes

    # 3c. Take slot 0 (basket with berries) out of held cart onto empty ground tile
    p_loaded = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=200,
        held_contained_ids=(201, 202),
        held_contained_etas_ms=(20_000, 25_000),
        held_contained_sub_ids=((202,), ()),
        held_contained_sub_etas_ms=((50_000,), ()),
    )
    d_take = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="take", x=1, y=0, slot_index=0)),),
        players={1: p_loaded},
        tiles={},
        world_objects=objs,
        now_ms=10_000,
    )
    assert len(d_take.tile_changes) == 1
    assert d_take.tile_changes[0].new_object_id == 201
    assert d_take.tile_changes[0].contained_ids == (202,)
    assert d_take.tile_changes[0].contained_decay_etas_ms == (50_000,)
    assert len(d_take.held_changes) == 1
    assert d_take.held_changes[0].new_held_contained_ids == (202,)
    assert d_take.held_changes[0].new_held_contained_sub_ids == ()

    # 3d. Reject take from held container onto blocked tile
    d_blocked = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=4, action="take", x=1, y=0)),),
        players={1: p_loaded},
        tiles={(1, 0): TileSnapshot(object_id=203)},
        world_objects=objs,
        now_ms=10_000,
    )
    assert not d_blocked.tile_changes
    assert not d_blocked.held_changes
