"""Regression tests for R4 Track B core gameplay, container, mount, movement & physiology fixes."""

from __future__ import annotations

import random
from collections.abc import Mapping

import msgspec
from onelife_schema import (
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
)
from onelife_server.core.containers import can_mount_object, can_put_in_container
from onelife_server.core.physiology import evaluate_eat
from onelife_server.core.step_helpers import absorb_overflow_into_container_with_subs
from onelife_server.core.step_kernel import evaluate_tick_commands
from onelife_server.core.step_types import (
    PlayerSnapshot,
    PropertyAccessGuard,
    SimInputCommand,
    StepDeltas,
    TileSnapshot,
)
from onelife_server.core.transition_engine import (
    TransitionIndex,
    build_transition_index,
    evaluate_transition,
)

_F = (
    "permanent rideable blocks_walking slots_locked is_person person_no_spawn male "
    "death_marker home_marker floor floor_hugging wall_layer apocalypse_trigger "
    "monument_step monument_done monument_call var_is_numeral use_var_serial_numbers"
).split()
_Z = (
    "min_pickup_age left_blocking_radius right_blocking_radius heat_value "
    "food_value deadly_distance num_slots race become_use_target"
).split()
_O = "contain_size speed_mult use_distance slot_size slot_time_stretch num_uses use_chance".split()
_ZF = "vert_slot_rot map_chance r_value".split()


def _obj(oid: int, name: str = "", **ov: object) -> ServerObjectDef:
    n = name or f"Obj{oid}"
    base: dict[str, object] = {
        **dict.fromkeys(_F, False),
        **dict.fromkeys(_Z, 0),
        **dict.fromkeys(_O, 1),
        **dict.fromkeys(_ZF, 0.0),
        "id": oid,
        "raw_description": n,
        "base_name": n.split("#", 1)[0].strip(),
        "biomes": (0,),
        "max_pickup_age": -1,
        "containable": True,
        "held_in_hand": True,
        "clothing": "n",
    }
    base.update(ov)
    return msgspec.convert(base, ServerObjectDef)


def _rule(a: int, t: int, na: int, nt: int, **kw: object) -> TransitionRule:
    bf = (
        "reverse_use_actor reverse_use_target no_use_actor "
        "no_use_target last_use_actor last_use_target"
    )
    zi = "auto_decay_seconds epoch_auto_decay move desired_move_dist"
    base: dict[str, object] = {
        **dict.fromkeys(bf.split(), False),
        **dict.fromkeys(zi.split(), 0),
        "actor": a,
        "target": t,
        "new_actor": na,
        "new_target": nt,
        "actor_min_use_fraction": 0.0,
        "target_min_use_fraction": 0.0,
        **kw,
    }
    return msgspec.convert(base, TransitionRule)


def _bundle(
    objs: dict[int, ServerObjectDef], rules: tuple[TransitionRule, ...]
) -> tuple[ServerWorldBundle, TransitionIndex]:
    b = ServerWorldBundle(1, 1, "test", objs, {}, rules, {})
    return b, build_transition_index(b.transitions)


def _act(
    action: str, x: int, y: int, *, seq: int = 1, eid: int = 1, slot: int = -1
) -> tuple[SimInputCommand, ...]:
    return (
        SimInputCommand(eid, eid, TileAction(seq=seq, action=action, x=x, y=y, slot_index=slot)),
    )


def _step(
    cmds: tuple[SimInputCommand, ...],
    p: PlayerSnapshot,
    tiles: Mapping[tuple[int, int], TileSnapshot],
    objs: Mapping[int, ServerObjectDef],
    *,
    now_ms: int = 1000,
    bundle: ServerWorldBundle | None = None,
    t_idx: TransitionIndex | None = None,
    guard: PropertyAccessGuard | None = None,
    serials: dict[int, int] | None = None,
) -> StepDeltas:
    return evaluate_tick_commands(
        commands=cmds,
        players={p.entity_id: p},
        tiles=tiles,
        world_objects=objs,
        now_ms=now_ms,
        transition_index=t_idx,
        world_bundle=bundle,
        property_guard=guard,
        var_serial_counters=serials,
    )


_TileMap = Mapping[tuple[int, int], TileSnapshot] | None


class _LockedGateGuard:
    def can_pass_gate(
        self, entity_id: int, x: int, y: int, local_tiles: _TileMap = None
    ) -> bool | None:
        del entity_id, local_tiles
        return False if (x, y) == (1, 0) else None

    def check_tile_action(
        self, entity_id: int, action: str, x: int, y: int, local_tiles: _TileMap = None
    ) -> str | None:
        del entity_id, action, x, y, local_tiles
        return None


def test_r4_fix1_dismount_generic_drop_transition_and_move() -> None:
    """Fix 1: handle_dismount evaluates `(mounted_id, -1)` drop transition, move, trap & decay."""
    v = {"permanent": True, "rideable": True, "slot_size": 2.0}
    objs = {
        4655: _obj(4655, "Truck driving", **v, speed_mult=4.0, num_slots=24),
        4654: _obj(
            4654, "Truck parked", **v, blocks_walking=True, left_blocking_radius=1, num_slots=24
        ),
        778: _obj(778, "Horse Cart", **v, speed_mult=2.0, num_slots=4),
        1422: _obj(1422, "Escaped Cart", permanent=True, num_slots=4, slot_size=2.0),
        50: _obj(50, "Crate"),
    }
    b, ti = _bundle(
        objs,
        (
            _rule(4655, -1, 0, 4654),
            _rule(-1, 4654, 0, 4654, auto_decay_seconds=120),
            _rule(778, -1, 0, 1422, move=1, desired_move_dist=4),
            _rule(-1, 1422, 0, 1422, auto_decay_seconds=10),
        ),
    )
    p1 = PlayerSnapshot(
        1,
        5,
        5,
        1,
        0,
        mounted_object_id=4655,
        mounted_contained_ids=(50,),
        mounted_contained_etas_ms=(999_000,),
        mounted_decay_eta_ms=5000,
    )

    d1 = _step(_act("dismount", 6, 5), p1, {}, objs, now_ms=10_000, bundle=b, t_idx=ti)
    assert not d1.tile_changes and d1.system_hints

    d_far = _step(_act("dismount", 7, 5, seq=2), p1, {}, objs, now_ms=10_000, bundle=b, t_idx=ti)
    assert not d_far.tile_changes

    d2 = _step(_act("dismount", 4, 5, seq=3), p1, {}, objs, now_ms=10_000, bundle=b, t_idx=ti)
    tc = d2.tile_changes[0]
    assert tc.new_object_id == 4654 and tc.contained_ids == (50,) and tc.decay_eta_ms == 130_000

    p2 = PlayerSnapshot(
        2,
        5,
        5,
        1,
        0,
        mounted_object_id=778,
        mounted_contained_ids=(50,),
        mounted_contained_etas_ms=(888_000,),
    )
    d3 = _step(_act("dismount", 6, 5, eid=2), p2, {}, objs, now_ms=10_000, bundle=b, t_idx=ti)
    tc3 = d3.tile_changes[0]
    assert (
        tc3.new_object_id,
        tc3.move_mode,
        tc3.desired_move_dist,
        tc3.contained_ids,
        tc3.decay_eta_ms,
    ) == (1422, 1, 4, (50,), 20_000)


def test_r4_fix2_mount_blocks_permanent_but_use_boards() -> None:
    """Fix 2 (R6 P0-2): permanent rideables can mount; allow_permanent=False blocks."""
    parked = _obj(4654, "Delivery Truck", permanent=True, rideable=True, speed_mult=1.0)
    driving = _obj(4655, "Delivery Truck driving", permanent=True, rideable=True, speed_mult=4.0)
    static_prop = _obj(4600, "Fence", permanent=True, rideable=False, speed_mult=1.0)
    plane = _obj(
        2698, "Airplane# +fly", permanent=False, rideable=True, speed_mult=3.0, can_fly=True
    )

    assert can_mount_object(parked)
    assert not can_mount_object(parked, allow_permanent=False)
    assert not can_mount_object(static_prop)
    assert can_mount_object(plane)

    objs = {4654: parked, 4655: driving}
    b, ti = _bundle(objs, (_rule(0, 4654, 4655, 0),))
    p = PlayerSnapshot(1, 0, 0, 1, 0)
    tiles = {(1, 0): TileSnapshot(object_id=4654)}

    d_mount = _step(_act("mount", 1, 0), p, tiles, objs, bundle=b, t_idx=ti)
    assert d_mount.mount_changes[0].new_mounted_object_id == 4654
    d_use = _step(_act("use", 1, 0, seq=2), p, tiles, objs, bundle=b, t_idx=ti)
    assert d_use.mount_changes[0].new_mounted_object_id == 4655 and not d_use.held_changes


def test_r4_fix3_fly_mount_ignores_walls_gates_and_floor_mult() -> None:
    """Fix 3: +fly mount ignores walls, locked gates, and floor speed_mult."""
    objs = {
        2698: _obj(2698, "Airplane", rideable=True, speed_mult=3.0, can_fly=True),
        2699: _obj(2699, "Airplane# +fly", rideable=True, speed_mult=3.0, can_fly=False),
        100: _obj(100, "Stone Wall", blocks_walking=True, wall_layer=True, permanent=True),
        101: _obj(101, "Mud Floor", floor=True, speed_mult=0.5),
        770: _obj(770, "Horse", rideable=True, speed_mult=2.0),
    }
    tiles = {
        (0, 0): TileSnapshot(0, floor_id=101),
        (1, 0): TileSnapshot(100, floor_id=101),
        (2, 0): TileSnapshot(0, floor_id=101),
    }
    guard = _LockedGateGuard()

    for mid in (2698, 2699):
        pf = PlayerSnapshot(
            1,
            0,
            0,
            1,
            0,
            mounted_object_id=mid,
            speed_mult=3.0,
            last_move_ms=0,
            move_budget_tiles=8.0,
        )
        d = _step(
            (SimInputCommand(1, 1, PlayerMove(seq=1, target_x=2, target_y=0)),),
            pf,
            tiles,
            objs,
            guard=guard,
        )
        assert (d.moves[0].new_x, d.moves[0].new_y) == (2, 0) and not d.rejected_move_eids

    pg = PlayerSnapshot(
        2, 0, 0, 1, 0, mounted_object_id=770, speed_mult=2.0, last_move_ms=0, move_budget_tiles=8.0
    )
    db = _step(
        (SimInputCommand(2, 2, PlayerMove(seq=1, target_x=2, target_y=0)),),
        pg,
        tiles,
        objs,
        guard=guard,
    )
    assert not db.moves and 2 in db.rejected_move_eids


def test_r4_fix4_feast_plate_overflow_to_yum_bonus() -> None:
    """Fix 4: Feast Plate (food_value > max_food) carries overflow into yum_bonus (cap 100)."""
    feast = _obj(3375, "Feast Plate# +contFoodDish", food_value=60)
    berry = _obj(30, "Berry", food_value=10)

    r1 = evaluate_eat(feast, current_food=10, max_food=18, yum_bonus=0, eaten_food_ids=frozenset())
    assert r1.ate and r1.new_food == 18 and r1.new_yum_bonus == 52
    r2 = evaluate_eat(feast, current_food=10, max_food=18, yum_bonus=60, eaten_food_ids=frozenset())
    assert r2.ate and r2.new_yum_bonus == 100
    assert not evaluate_eat(
        feast, current_food=18, max_food=18, yum_bonus=0, eaten_food_ids=frozenset()
    ).ate
    r3 = evaluate_eat(berry, current_food=15, max_food=18, yum_bonus=0, eaten_food_ids=frozenset())
    assert r3.ate and r3.new_food == 18 and r3.new_yum_bonus == 0


def test_r4_fix5_use_on_contained_table_interact_and_eat() -> None:
    """Fix 5: Table (+useOnContained) supports direct use on slot items and direct ground eat."""
    t_kw = {
        "permanent": True,
        "num_slots": 3,
        "slot_size": 2.0,
        "slot_time_stretch": 0.5,
        "use_on_contained": True,
    }
    objs = {
        3371: _obj(3371, "Table# +contFoodDish +useOnContained", **t_kw),
        200: _obj(200, "Knife"),
        201: _obj(201, "Whole Pie", food_value=8),
        202: _obj(202, "Sliced Pie", food_value=8),
        203: _obj(203, "Empty Plate"),
    }
    b, ti = _bundle(
        objs,
        (
            _rule(200, 201, 200, 202),
            _rule(-1, 202, 0, 202, auto_decay_seconds=60),
            _rule(202, -1, 203, 0, last_use_actor=True),
        ),
    )

    p = PlayerSnapshot(1, 0, 0, 1, held_object_id=200, food=10, max_food=18)
    d_use = _step(
        _act("use", 1, 0, slot=0),
        p,
        {(1, 0): TileSnapshot(3371, contained_ids=(201,), contained_decay_etas_ms=(0,))},
        objs,
        now_ms=10_000,
        bundle=b,
        t_idx=ti,
    )
    assert d_use.tile_changes[0].contained_ids == (202,)
    assert d_use.tile_changes[0].contained_decay_etas_ms == (130_000,)

    p_eat = PlayerSnapshot(1, 0, 0, 1, held_object_id=0, food=10, max_food=18)
    d_eat = _step(
        _act("eat", 1, 0, seq=2, slot=0),
        p_eat,
        {(1, 0): TileSnapshot(3371, contained_ids=(202,), contained_decay_etas_ms=(130_000,))},
        objs,
        now_ms=20_000,
        bundle=b,
        t_idx=ti,
    )
    assert d_eat.food_changes[0].new_food == 18 and d_eat.tile_changes[0].contained_ids == (203,)


def test_r4_fix6_hungry_work_cost_guard_and_deduction() -> None:
    """Fix 6: +hungryWork<N> rejects when food+yum < cost, else deducts yum first then food."""
    objs = {
        300: _obj(300, "Shovel"),
        301: _obj(301, "Pond", permanent=True),
        3143: _obj(3143, "Filled Pond# +hungryWork10", permanent=True, hungry_work_cost=10),
    }
    b, ti = _bundle(objs, (_rule(300, 301, 300, 3143),))
    tiles = {(1, 0): TileSnapshot(object_id=301)}

    p_low = PlayerSnapshot(1, 0, 0, 1, held_object_id=300, food=5, max_food=18, yum_bonus=3)
    d_low = _step(_act("use", 1, 0), p_low, tiles, objs, bundle=b, t_idx=ti)
    assert not d_low.tile_changes and not d_low.food_changes and d_low.system_hints

    p_ok = PlayerSnapshot(1, 0, 0, 1, held_object_id=300, food=8, max_food=18, yum_bonus=4)
    d_ok = _step(_act("use", 1, 0, seq=2), p_ok, tiles, objs, bundle=b, t_idx=ti)
    assert d_ok.tile_changes[0].new_object_id == 3143
    assert (d_ok.food_changes[0].new_yum_bonus, d_ok.food_changes[0].new_food) == (0, 2)
    assert any(ev.event_type == "hungry_work" for ev in d_ok.audit_events)


def test_r4_fix7_container_cont_tags_validation() -> None:
    """Fix 7: can_put_in_container requires cont_tags intersection when container has cont_tags."""
    table = _obj(
        3371, "Table", num_slots=3, slot_size=2.0, cont_tags=("+contFoodDish", "+contAnyTable")
    )
    lab_table = _obj(
        3894, "Lab Table# +contLabDish +contAnyTable +useOnContained", num_slots=3, slot_size=2.0
    )
    basket = _obj(292, "Basket", num_slots=3, slot_size=2.0)
    food_dish = _obj(
        3375, "Feast Plate", containable=True, contain_size=1.0, cont_tags=("contFoodDish",)
    )
    lab_dish = _obj(1226, "Salt Water# +contLabDish", containable=True, contain_size=1.0)
    rock = _obj(33, "Stone", containable=True, contain_size=1.0)

    assert can_put_in_container(table, food_dish, (), container_id=3371, item_id=3375)
    assert not can_put_in_container(table, lab_dish, (), container_id=3371, item_id=1226)
    assert not can_put_in_container(table, rock, (), container_id=3371, item_id=33)
    assert can_put_in_container(lab_table, lab_dish, (), container_id=3894, item_id=1226)
    assert not can_put_in_container(lab_table, food_dish, (), container_id=3894, item_id=3375)
    assert can_put_in_container(basket, rock, (), container_id=292, item_id=33)


def test_r4_fix8_reject_nonempty_container_shrink_except_dismantle() -> None:
    """Fix 8: Reject shrinking a non-empty container unless target==0 or +tool dismantle."""
    objs = {
        3371: _obj(3371, "Table", permanent=True, num_slots=3, slot_size=2.0),
        252: _obj(252, "Bowl of Dough"),
        235: _obj(235, "Clay Bowl"),
        4086: _obj(4086, "Table with Dough", permanent=True, num_slots=0),
        461: _obj(461, "Bow Saw# +tool"),
        3372: _obj(3372, "Boards", num_slots=0),
        3375: _obj(3375, "Feast Plate", containable=True),
    }
    b, ti = _bundle(objs, (_rule(252, 3371, 235, 4086), _rule(461, 3371, 461, 3372)))

    p_d = PlayerSnapshot(1, 0, 0, 1, held_object_id=252)
    d_rej = _step(
        _act("use", 1, 0),
        p_d,
        {(1, 0): TileSnapshot(3371, contained_ids=(3375,))},
        objs,
        bundle=b,
        t_idx=ti,
    )
    assert not d_rej.tile_changes and d_rej.system_hints

    d_ok = _step(
        _act("use", 1, 0, seq=2), p_d, {(1, 0): TileSnapshot(3371)}, objs, bundle=b, t_idx=ti
    )
    assert d_ok.tile_changes[0].new_object_id == 4086

    p_s = PlayerSnapshot(1, 0, 0, 1, held_object_id=461)
    d_saw = _step(
        _act("use", 1, 0, seq=3),
        p_s,
        {(1, 0): TileSnapshot(3371, contained_ids=(3375,))},
        objs,
        bundle=b,
        t_idx=ti,
    )
    assert (
        d_saw.tile_changes[0].new_object_id == 3372
        and d_saw.tile_changes[0].overflow_drops[0][0] == 3375
    )


def test_r4_fix9_sub_decay_stretch_and_var_serial_instantiation() -> None:
    """Fix 9: absorb_overflow stretches sub_decay_ms; +varSerialNumber instantiates dummy IDs."""
    objs = {
        500: _obj(500, "Cart", num_slots=4, slot_size=2.0, slot_time_stretch=0.5),
        501: _obj(501, "Basket", containable=True, contain_size=1.0, num_slots=3),
    }
    ids, etas, sub_ids, sub_etas, rem = absorb_overflow_into_container_with_subs(
        world_objects=objs,
        dest_obj_id=500,
        dest_ids=(),
        dest_etas=(),
        dest_sub_ids=(),
        dest_sub_etas=(),
        incoming_overflow=((501, 20_000, (600,), (15_000,)),),
        now_ms=10_000,
    )
    assert (
        not rem
        and ids == (501,)
        and etas == (30_000,)
        and sub_ids == ((600,),)
        and sub_etas == ((20_000,),)
    )

    car_objs = {
        700: _obj(700, "Wrench"),
        701: _obj(701, "Car Kit", permanent=True),
        4673: _obj(
            4673,
            "Sports Car $30# +varSerialNumber1",
            permanent=True,
            use_var_serial_numbers=True,
            variable_dummy_ids=(9001, 9002, 9003),
        ),
        9001: _obj(9001, "Car #1", permanent=True),
        9002: _obj(9002, "Car #2", permanent=True),
        9003: _obj(9003, "Car #3", permanent=True),
    }
    b, ti = _bundle(car_objs, (_rule(700, 701, 700, 4673),))
    counters: dict[int, int] = {}
    rng = random.Random(1)  # noqa: S311
    outs = [
        evaluate_transition(
            ti, b, actor_id=700, target_id=701, rng=rng, var_serial_counters=counters
        ).new_target
        for _ in range(4)
    ]
    assert outs == [9001, 9002, 9003, 9001]

    p = PlayerSnapshot(1, 0, 0, 1, held_object_id=700)
    d_car = _step(
        (*_act("use", 1, 0, seq=1), *_act("use", 0, 1, seq=2)),
        p,
        {(1, 0): TileSnapshot(701), (0, 1): TileSnapshot(701)},
        car_objs,
        bundle=b,
        t_idx=ti,
        serials={},
    )
    assert [tc.new_object_id for tc in d_car.tile_changes] == [9001, 9002]
