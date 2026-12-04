"""Unit tests for Round 2 core fixes issues 4-7 (worn slots, mounting, yum chain, P2 fixes)."""

from __future__ import annotations

import pytest
from onelife_schema import (
    PlayerMove,
    TileAction,
)
from onelife_server.core.containers import can_mount_object, compute_effective_speed_mult
from onelife_server.core.physiology import evaluate_eat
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


def test_r2_issue4_explicit_put_worn_and_take_worn_not_hijacked_by_ground_container() -> None:
    backpack = _obj(300, "Backpack", clothing="p", num_slots=4, slot_size=2.0)
    ground_basket = _obj(301, "Basket", num_slots=3, slot_size=2.0)
    berry = _obj(302, "Berry", contain_size=1.0)
    carrot = _obj(303, "Carrot", contain_size=1.0)
    objs = {300: backpack, 301: ground_basket, 302: berry, 303: carrot}

    p = PlayerSnapshot(
        entity_id=1,
        x=5,
        y=5,
        facing=1,
        held_object_id=302,
        clothing_slots=(("p", 300),),
    )
    ground_tile = TileSnapshot(object_id=301, contained_ids=(303,))

    # Standing directly on ground basket (5, 5): put_worn puts berry into backpack, not basket
    d1 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="put_worn", x=5, y=5)),),
        players={1: p},
        tiles={(5, 5): ground_tile},
        world_objects=objs,
        now_ms=10_000,
    )
    assert not d1.tile_changes
    assert len(d1.clothing_changes) == 1
    assert d1.clothing_changes[0].new_clothing_contained_ids == (("p", (302,)),)
    assert d1.held_changes[0].new_held_object_id == 0

    # Standing directly on non-empty ground basket (5, 5): take_worn takes berry from backpack
    p_empty_hand = PlayerSnapshot(
        entity_id=1,
        x=5,
        y=5,
        facing=1,
        held_object_id=0,
        clothing_slots=(("p", 300),),
        clothing_contained_ids=(("p", (302,)),),
    )
    d2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="take_worn", x=5, y=5)),),
        players={1: p_empty_hand},
        tiles={(5, 5): ground_tile},
        world_objects=objs,
        now_ms=10_000,
    )
    assert not d2.tile_changes
    assert len(d2.clothing_changes) == 1
    assert d2.clothing_changes[0].new_clothing_contained_ids == ()
    assert d2.held_changes[0].new_held_object_id == 302


def test_r2_issue5_can_mount_object_and_speed_mult() -> None:
    car_no_fuel = _obj(2400, "Car (No Fuel)", rideable=True, speed_mult=0.0)
    snake_horse = _obj(1129, "Snakebitten Horse", rideable=True, speed_mult=0.0)
    flipped_cart = _obj(1132, "Overturned Cart", rideable=True, speed_mult=0.0)
    chassis = _obj(4647, "Car Chassis", rideable=True, speed_mult=0.0)
    corn_pile = _obj(400, "Pile of Corn", rideable=True, speed_mult=1.0)
    edible_ride = _obj(401, "Weird Food", rideable=True, speed_mult=1.0, food_value=5)
    valid_horse = _obj(402, "Riding Horse", rideable=True, speed_mult=2.0)
    held_horse = _obj(403, "Held Horse", speed_mult=2.0)
    heavy_rock = _obj(404, "Heavy Boulder", speed_mult=0.25)
    shoe = _obj(405, "Shoe", clothing="s", speed_mult=1.2)

    assert not can_mount_object(car_no_fuel)
    assert not can_mount_object(snake_horse)
    assert not can_mount_object(flipped_cart)
    assert not can_mount_object(chassis)
    assert not can_mount_object(corn_pile)
    assert not can_mount_object(edible_ride)
    assert can_mount_object(valid_horse)

    objs = {
        2400: car_no_fuel,
        402: valid_horse,
        403: held_horse,
        404: heavy_rock,
        405: shoe,
    }
    # Mounted on 0-speed object returns 0.0 (not 1.0x!)
    assert compute_effective_speed_mult(objs, {"s": 405}, mounted_object_id=2400) == 0.0
    # Unmounted + held speed_mult applies (2.0x horse, 0.25x heavy boulder)
    assert compute_effective_speed_mult(objs, {}, mounted_object_id=0, held_object_id=403) == 2.0
    assert compute_effective_speed_mult(objs, {}, mounted_object_id=0, held_object_id=404) == 0.25
    assert compute_effective_speed_mult(
        objs, {"s": 405}, mounted_object_id=0, held_object_id=404
    ) == pytest.approx(0.3)

    # PlayerMove is blocked when speed_mult == 0.0
    p_stuck = PlayerSnapshot(
        entity_id=1, x=0, y=0, facing=1, held_object_id=0, mounted_object_id=2400, speed_mult=0.0
    )
    d_move = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, PlayerMove(seq=1, target_x=1, target_y=0)),),
        players={1: p_stuck},
        tiles={},
        world_objects=objs,
        now_ms=10_000,
    )
    assert not d_move.moves


def test_r2_issue6_progressive_yum_chain_in_physiology_and_step_kernel() -> None:
    f1 = _obj(501, "Berry", food_value=2)
    f2 = _obj(502, "Carrot", food_value=2)
    f3 = _obj(503, "Pie", food_value=2)
    f4 = _obj(504, "Bread", food_value=2)
    objs = {501: f1, 502: f2, 503: f3, 504: f4}

    # Direct evaluate_eat progressive chain: +0, +1 (total 1), +2 (total 3), +3 (total 6)
    e1 = evaluate_eat(f1, current_food=1, max_food=20, yum_bonus=0, eaten_food_ids=frozenset())
    assert e1.new_yum_chain == 0 and e1.new_yum_bonus == 0

    e2 = evaluate_eat(
        f2,
        current_food=e1.new_food,
        max_food=20,
        yum_bonus=e1.new_yum_bonus,
        eaten_food_ids=e1.new_eaten_food_ids,
        yum_chain=e1.new_yum_chain,
    )
    assert e2.new_yum_chain == 1 and e2.new_yum_bonus == 1

    e3 = evaluate_eat(
        f3,
        current_food=e2.new_food,
        max_food=20,
        yum_bonus=e2.new_yum_bonus,
        eaten_food_ids=e2.new_eaten_food_ids,
        yum_chain=e2.new_yum_chain,
    )
    assert e3.new_yum_chain == 2 and e3.new_yum_bonus == 3

    e4 = evaluate_eat(
        f4,
        current_food=e3.new_food,
        max_food=20,
        yum_bonus=e3.new_yum_bonus,
        eaten_food_ids=e3.new_eaten_food_ids,
        yum_chain=e3.new_yum_chain,
        yum_bonus_cap=5,
    )
    assert e4.new_yum_chain == 3 and e4.new_yum_bonus == 5  # capped at 5

    # step_kernel eat & feed pass yum_chain and populate FoodChangedDelta.new_yum_chain
    eater = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=503,
        food=5,
        max_food=20,
        yum_bonus=1,
        eaten_food_ids=frozenset({501, 502}),
        yum_chain=1,
    )
    d_eat = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="eat", x=0, y=0)),),
        players={1: eater},
        tiles={},
        world_objects=objs,
        now_ms=10_000,
    )
    assert len(d_eat.food_changes) == 1
    assert d_eat.food_changes[0].new_yum_chain == 2
    assert d_eat.food_changes[0].new_yum_bonus == 3

    feeder = PlayerSnapshot(entity_id=2, x=0, y=0, facing=1, held_object_id=504)
    baby = PlayerSnapshot(
        entity_id=3,
        x=1,
        y=0,
        facing=1,
        held_object_id=0,
        age=1.0,
        food=2,
        max_food=6,
        yum_bonus=3,
        eaten_food_ids=frozenset({501, 502, 503}),
        yum_chain=2,
    )
    d_feed = evaluate_tick_commands(
        commands=(SimInputCommand(2, 2, TileAction(seq=1, action="feed", x=1, y=0)),),
        players={2: feeder, 3: baby},
        tiles={},
        world_objects=objs,
        now_ms=10_000,
    )
    assert len(d_feed.food_changes) == 1
    assert d_feed.food_changes[0].entity_id == 3
    assert d_feed.food_changes[0].new_yum_chain == 3
    assert d_feed.food_changes[0].new_yum_bonus == 6


def test_r2_issue7_p2_fixes() -> None:
    road = _obj(600, "Stone Road", floor=True, speed_mult=2.0)
    wide_blocker = _obj(
        601, "Wide Gate", blocks_walking=True, left_blocking_radius=1, right_blocking_radius=1
    )
    floor_tile = _obj(602, "Pine Floor", floor=True)
    tool = _obj(603, "Mallet")
    stake = _obj(604, "Floor Stake")
    existing_floor = _obj(605, "Existing Floor", floor=True)
    bucket = _obj(606, "Water Bucket", num_slots=1, slot_size=1.0)
    berry = _obj(607, "Berry", contain_size=1.0)
    dry_soil = _obj(608, "Dry Soil")
    wet_soil = _obj(609, "Wet Soil")

    objs = {
        600: road,
        601: wide_blocker,
        602: floor_tile,
        603: tool,
        604: stake,
        605: existing_floor,
        606: bucket,
        607: berry,
        608: dry_soil,
        609: wet_soil,
    }
    rules = (
        _rule(603, 604, 603, 602),  # mallet + stake -> pine floor
        _rule(606, 608, 606, 609),  # bucket + dry soil -> same bucket + wet soil
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)

    # 7a. Walking along a paved road (0,0)..(6,0) applies 2.0 floor_mult across steps
    p_move = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=0,
        last_move_ms=10_000,
        move_budget_tiles=0.0,
    )
    d_move = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, PlayerMove(seq=1, target_x=6, target_y=0)),),
        players={1: p_move},
        tiles={(x, 0): TileSnapshot(object_id=0, floor_id=600) for x in range(7)},
        world_objects=objs,
        now_ms=11_000,  # 1s * 4 tps * 2.0 = 8 tiles budget (wild 1.0 would only refill 4 tiles)
    )
    assert len(d_move.moves) == 1
    assert d_move.moves[0].new_x == 6

    # 7b. Dropping floor onto wide_blocker flank (2,0) is rejected via is_tile_blocked
    p_floor = PlayerSnapshot(entity_id=2, x=2, y=1, facing=1, held_object_id=602)
    d_floor_blocked = evaluate_tick_commands(
        commands=(SimInputCommand(2, 2, TileAction(seq=1, action="drop", x=2, y=0)),),
        players={2: p_floor},
        tiles={(1, 0): TileSnapshot(object_id=601)},
        world_objects=objs,
        now_ms=10_000,
    )
    assert not d_floor_blocked.tile_changes

    # 7c. Recipe producing floor on a tile that already has floor_id != 0 is rejected
    p_build = PlayerSnapshot(entity_id=3, x=0, y=0, facing=1, held_object_id=603)
    d_floor_overwrite = evaluate_tick_commands(
        commands=(SimInputCommand(3, 3, TileAction(seq=1, action="use", x=1, y=0)),),
        players={3: p_build},
        tiles={(1, 0): TileSnapshot(object_id=604, floor_id=605)},
        world_objects=objs,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert not d_floor_overwrite.tile_changes

    # 7d. use with unchanged held_object_id preserves held_decay_time_stretch
    p_stretch = PlayerSnapshot(
        entity_id=4,
        x=0,
        y=0,
        facing=1,
        held_object_id=606,
        held_decay_time_stretch=3.5,
        held_metadata_id=99,
    )
    # Trigger held_changed via metadata/container update while new_actor == held_object_id
    d_stretch = evaluate_tick_commands(
        commands=(SimInputCommand(4, 4, TileAction(seq=1, action="use", x=1, y=0)),),
        players={4: p_stretch},
        tiles={(1, 0): TileSnapshot(object_id=608, contained_ids=(607,))},
        world_objects=objs,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_stretch.held_changes) == 1
    assert d_stretch.held_changes[0].new_held_object_id == 606
    assert d_stretch.held_changes[0].new_held_decay_time_stretch == pytest.approx(3.5)
