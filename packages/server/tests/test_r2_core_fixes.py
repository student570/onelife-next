"""Unit tests for Round 2 core gameplay & container fixes."""

from __future__ import annotations

import pytest
from onelife_schema import (
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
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


def _obj(
    oid: int,
    name: str,
    *,
    permanent: bool = False,
    containable: bool = True,
    contain_size: float = 1.0,
    num_slots: int = 0,
    slot_size: float = 0.0,
    slot_time_stretch: float = 1.0,
    slots_locked: bool = False,
    rideable: bool = False,
    speed_mult: float = 1.0,
    food_value: int = 0,
    clothing: str = "n",
    floor: bool = False,
    blocks_walking: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    road_parent_id: int = 0,
    may_have_metadata: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(),
        permanent=permanent,
        min_pickup_age=0,
        max_pickup_age=-1,
        containable=containable,
        contain_size=contain_size,
        vert_slot_rot=0.0,
        held_in_hand=False,
        rideable=rideable,
        blocks_walking=blocks_walking,
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=food_value,
        speed_mult=speed_mult,
        clothing=clothing,
        deadly_distance=0,
        use_distance=1,
        num_slots=num_slots,
        slot_size=slot_size,
        slot_time_stretch=slot_time_stretch,
        slots_locked=slots_locked,
        num_uses=1,
        use_chance=1.0,
        is_person=False,
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=False,
        home_marker=False,
        floor=floor,
        floor_hugging=False,
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=0,
        var_is_numeral=False,
        use_var_serial_numbers=False,
        road_parent_id=road_parent_id,
        may_have_metadata=may_have_metadata,
    )


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=0,
        epoch_auto_decay=0,
        last_use_actor=False,
        last_use_target=False,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        move=0,
        desired_move_dist=0,
        actor_change_chance=1.0,
        target_change_chance=1.0,
        new_actor_no_change=-1,
        new_target_no_change=-1,
        source_kind="direct",
    )


def _bundle(
    objects: dict[int, ServerObjectDef],
    rules: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=1,
        data_version=1,
        source_commit="r2_test",
        objects=objects,
        categories={},
        transitions=rules,
        ground_heat={},
    )


# ---------------------------------------------------------------------------
# Issue 1 [P0]: 2-level nested containers across use & mount/dismount
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Issue 2 [P0]: drop honors (actor, -1) generic placement transitions
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Issue 3 [P0]: Handheld container take & put protocol
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Issue 4 [P1]: Explicit put_worn and take_worn bypass ground container
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Issue 5 [P1]: can_mount_object & compute_effective_speed_mult
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Issue 6 [P1]: Progressive yum_chain in physiology & step_kernel
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Issue 7 [P2]: floor_mult max(start, end), wide_blocker floor drop,
#               recipe floor overwrite guard, use held_decay_time_stretch
# ---------------------------------------------------------------------------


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

    # 7a. Stepping from wild (0,0) onto road (6,0) uses max(1.0, 2.0) = 2.0 floor_mult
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
        tiles={(6, 0): TileSnapshot(object_id=0, floor_id=600)},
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
