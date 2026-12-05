"""Regression tests for R8 deep gameplay audit fixes (GP-P0-1, GP-P0-2, GP-P1-1..P1-3)."""

from __future__ import annotations

import random
from pathlib import Path

import msgspec
import pytest
from onelife_schema import ServerWorldBundle, TileAction, TileDelta
from onelife_server.core.containers import (
    can_mount_object,
    get_contained_metadata_ids,
    set_contained_metadata_ids,
)
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_player_slots import decay_slot_sequence
from onelife_server.world.decay_ops_tile import process_due_decays
from onelife_server.world.decay_ops_tile_slots import process_contained_slot_decay
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.lifecycle_ops_death import drop_player_belongings
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_r2_world_net_fixes_helpers import (
    bundle as _bundle,
)
from packages.server.tests.test_r2_world_net_fixes_helpers import (
    obj as _obj,
)
from packages.server.tests.test_r2_world_net_fixes_helpers import (
    rule as _rule,
)

REAL_BUNDLE_PATH = Path(__file__).resolve().parents[3] / "dist/assets/server_world.msgpack"


def _rng() -> random.Random:
    return random.SystemRandom()


def test_gp_p0_1_unfinished_vehicle_parts_not_mountable_synthetic() -> None:
    chassis = _obj(
        4647, "Truck Chassis", rideable=True, speed_mult=1.0, num_slots=0, blocks_walking=True
    )
    car_body = _obj(
        4666,
        "Red Sports Car Body",
        rideable=True,
        speed_mult=1.0,
        num_slots=0,
        blocks_walking=True,
    )
    parked_truck = _obj(
        4654,
        "Delivery Truck",
        rideable=True,
        speed_mult=1.0,
        num_slots=24,
        blocks_walking=True,
    )
    parked_car = _obj(
        4659,
        "Red Sports Car $30",
        rideable=True,
        speed_mult=1.0,
        num_slots=1,
        blocks_walking=True,
    )
    horse = _obj(770, "Riding Horse", rideable=True, speed_mult=2.0, num_slots=0)
    driving_car = _obj(4660, "Red Sports Car $30", rideable=True, speed_mult=6.0, num_slots=1)

    assert not can_mount_object(chassis)
    assert not can_mount_object(car_body)
    assert can_mount_object(parked_truck)
    assert can_mount_object(parked_car)
    assert can_mount_object(horse)
    assert can_mount_object(driving_car)


@pytest.mark.skipif(not REAL_BUNDLE_PATH.exists(), reason="Real v437 bundle not built")
def test_gp_p0_1_real_v437_unfinished_vehicle_stages_blocked() -> None:
    world_bundle = msgspec.msgpack.decode(REAL_BUNDLE_PATH.read_bytes(), type=ServerWorldBundle)
    unfinished_ids = (4644, 4646, 4647, 4648, 4649, 4661, 4662, 4666, 4667, 4668, 4679, 4686)
    for oid in unfinished_ids:
        assert not can_mount_object(world_bundle.objects[oid]), (
            f"Unfinished vehicle #{oid} must not be mountable"
        )
    for oid in (770, 775, 778, 1421, 1422, 2396, 2698, 3158, 4654, 4655, 4659, 4660):
        assert can_mount_object(world_bundle.objects[oid]), (
            f"Real vehicle/mount #{oid} must remain mountable"
        )


def test_gp_p0_2_pickup_swap_drop_preserve_contained_metadata() -> None:
    basket = _obj(292, "Basket", num_slots=3, slot_size=1.0)
    note = _obj(1615, "Paper with Charcoal Writing", containable=True, contain_size=0.5)
    objs = {292: basket, 1615: note}
    tidx = build_transition_index(())

    # Put note (meta=777) into ground basket at (5, 5).
    p1 = PlayerSnapshot(
        entity_id=101,
        x=5,
        y=5,
        facing=0,
        age=20.0,
        food=10,
        max_food=20,
        held_object_id=1615,
        held_metadata_id=777,
    )
    evaluate_tick_commands(
        now_ms=1000,
        players={101: p1},
        tiles={(5, 5): TileSnapshot(object_id=292)},
        commands=(
            SimInputCommand(
                session_id=1, entity_id=101, msg=TileAction(seq=1, action="put", x=5, y=5)
            ),
        ),
        world_objects=objs,
        transition_index=tidx,
    )
    assert get_contained_metadata_ids(("ground", 5, 5), 292, (1615,)) == (777,)

    # Pickup basket -> metadata migrates to ("held", 101, 0).
    p_empty = msgspec.structs.replace(p1, held_object_id=0, held_metadata_id=0)
    evaluate_tick_commands(
        now_ms=2000,
        players={101: p_empty},
        tiles={
            (5, 5): TileSnapshot(object_id=292, contained_ids=(1615,), contained_decay_etas_ms=(0,))
        },
        commands=(
            SimInputCommand(
                session_id=1, entity_id=101, msg=TileAction(seq=2, action="pickup", x=5, y=5)
            ),
        ),
        world_objects=objs,
        transition_index=tidx,
    )
    assert get_contained_metadata_ids(("held", 101, 0), 292, (1615,)) == (777,)

    # Swap held basket (meta=777) with ground basket (meta=888) at (6, 5).
    set_contained_metadata_ids(("ground", 6, 5), 292, (1615,), (888,))
    p_holding = msgspec.structs.replace(
        p_empty, held_object_id=292, held_contained_ids=(1615,), held_contained_etas_ms=(0,)
    )
    evaluate_tick_commands(
        now_ms=3000,
        players={101: p_holding},
        tiles={
            (6, 5): TileSnapshot(object_id=292, contained_ids=(1615,), contained_decay_etas_ms=(0,))
        },
        commands=(
            SimInputCommand(
                session_id=1, entity_id=101, msg=TileAction(seq=3, action="swap", x=6, y=5)
            ),
        ),
        world_objects=objs,
        transition_index=tidx,
    )
    assert get_contained_metadata_ids(("ground", 6, 5), 292, (1615,)) == (777,)
    assert get_contained_metadata_ids(("held", 101, 0), 292, (1615,)) == (888,)

    # Drop held basket (meta=888) onto (5, 6) and take note out -> keeps metadata_id=888.
    evaluate_tick_commands(
        now_ms=4000,
        players={101: p_holding},
        tiles={(5, 6): TileSnapshot(object_id=0)},
        commands=(
            SimInputCommand(
                session_id=1, entity_id=101, msg=TileAction(seq=4, action="drop", x=5, y=6)
            ),
        ),
        world_objects=objs,
        transition_index=tidx,
    )
    assert get_contained_metadata_ids(("ground", 5, 6), 292, (1615,)) == (888,)
    res_take = evaluate_tick_commands(
        now_ms=5000,
        players={101: p_empty},
        tiles={
            (5, 6): TileSnapshot(object_id=292, contained_ids=(1615,), contained_decay_etas_ms=(0,))
        },
        commands=(
            SimInputCommand(
                session_id=1, entity_id=101, msg=TileAction(seq=5, action="take", x=5, y=6)
            ),
        ),
        world_objects=objs,
        transition_index=tidx,
    )
    assert res_take.held_changes and res_take.held_changes[0].held_metadata_id == 888


def test_gp_p1_3_use_action_vehicle_enter_preserves_contained_metadata() -> None:
    parked = _obj(
        4654, "Delivery Truck", rideable=True, speed_mult=1.0, num_slots=24, slot_size=2.0
    )
    driving = _obj(
        4655, "Delivery Truck", rideable=True, speed_mult=4.0, num_slots=24, slot_size=2.0
    )
    note = _obj(1615, "Paper with Charcoal Writing", containable=True, contain_size=0.5)
    tr = _rule(0, 4654, 4655, 0)
    objs = {4654: parked, 4655: driving, 1615: note}
    wb = _bundle(objs, (tr,))
    tidx = build_transition_index(wb.transitions)

    set_contained_metadata_ids(("ground", 8, 8), 4654, (1615,), (912,))
    p = PlayerSnapshot(
        entity_id=102, x=8, y=8, facing=0, age=20.0, food=10, max_food=20, held_object_id=0
    )
    res = evaluate_tick_commands(
        now_ms=1000,
        players={102: p},
        tiles={
            (8, 8): TileSnapshot(
                object_id=4654, contained_ids=(1615,), contained_decay_etas_ms=(0,)
            )
        },
        commands=(
            SimInputCommand(
                session_id=2, entity_id=102, msg=TileAction(seq=1, action="use", x=8, y=8)
            ),
        ),
        world_objects=objs,
        transition_index=tidx,
        world_bundle=wb,
    )
    assert res.mount_changes and res.mount_changes[0].new_mounted_object_id == 4655
    assert get_contained_metadata_ids(("mounted", 102, 0), 4655, (1615,)) == (912,)


def test_gp_p1_1_death_drops_dismounted_vehicle_and_preserves_container_metadata() -> None:
    basket = _obj(292, "Basket", num_slots=3, slot_size=1.0)
    note = _obj(1615, "Paper with Charcoal Writing", containable=True, contain_size=0.5)
    cart_riding = _obj(
        778, "Horse-Drawn Cart", rideable=True, speed_mult=2.0, num_slots=4, slot_size=2.0
    )
    cart_escaped = _obj(
        1422,
        "Escaped Horse-Drawn Cart",
        rideable=True,
        speed_mult=2.0,
        num_slots=4,
        slot_size=2.0,
    )
    tr_dismount = _rule(778, -1, 0, 1422)
    objs = {292: basket, 1615: note, 778: cart_riding, 1422: cart_escaped}
    tidx = build_transition_index((tr_dismount,))

    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            grid.set_tile(10 + dx, 10 + dy, TileState(object_id=0))
    tw = DecayTimingWheel()
    set_contained_metadata_ids(("held", 201, 0), 292, (1615,), (888,))
    set_contained_metadata_ids(("mounted", 201, 0), 778, (1615,), (555,))
    ent = PlayerEntity(
        entity_id=201,
        session_id=201,
        identifier="u201",
        object_id=19,
        x=10,
        y=10,
        held_object_id=292,
        held_contained_ids=(1615,),
        held_contained_etas_ms=(0,),
        mounted_object_id=778,
        mounted_contained_ids=(1615,),
        mounted_contained_etas_ms=(0,),
    )
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    drop_player_belongings(
        ent,
        grid=grid,
        timing_wheel=tw,
        transition_index=tidx,
        world_objects=objs,
        epoch_seconds=0,
        now_ms=1000,
        changed_tiles_by_chunk=changed,
    )
    dropped = [td for tds in changed.values() for td in tds]
    by_oid = {td.object_id: td for td in dropped}
    assert 292 in by_oid
    assert 1422 in by_oid and 778 not in by_oid
    td_basket = by_oid[292]
    td_cart = by_oid[1422]
    assert get_contained_metadata_ids(
        ("ground", td_basket.x, td_basket.y), 292, td_basket.contained_ids
    ) == (888,)
    assert get_contained_metadata_ids(
        ("ground", td_cart.x, td_cart.y), 1422, td_cart.contained_ids
    ) == (555,)


def test_gp_p1_2_contained_slot_and_container_decay_keep_metadata_aligned() -> None:
    basket = _obj(292, "Basket", num_slots=3, slot_size=1.0)
    truck_a = _obj(4658, "Delivery Truck", num_slots=24, slot_size=2.0)
    truck_b = _obj(4654, "Delivery Truck", num_slots=24, slot_size=2.0)
    note = _obj(1615, "Paper with Charcoal Writing", containable=True, contain_size=0.5)
    tr_note_decay = _rule(-1, 1615, 0, 0, auto_decay_seconds=5)
    tr_truck_decay = _rule(-1, 4658, 0, 4654, auto_decay_seconds=5)
    wb = _bundle(
        {292: basket, 4658: truck_a, 4654: truck_b, 1615: note},
        (tr_note_decay, tr_truck_decay),
    )
    tidx = build_transition_index(wb.transitions)

    # Duplicate OIDs in ground basket: slot0 (meta=111) decays -> slot1 (meta=222) shifts to 0.
    grid = ChunkGrid()
    tw = DecayTimingWheel()
    grid.set_tile(
        20,
        20,
        TileState(object_id=292, contained_ids=(1615, 1615), contained_decay_etas_ms=(500, 0)),
    )
    set_contained_metadata_ids(("ground", 20, 20), 292, (1615, 1615), (111, 222))
    process_contained_slot_decay(
        timing_wheel=tw,
        grid=grid,
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=0,
        x=20,
        y=20,
        slot_idx=0,
        expected_oid=1615,
        expected_eta_ms=500,
        now_ms=1000,
        rng=_rng(),
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    st = grid.get_tile(20, 20)
    assert st.contained_ids == (1615,)
    assert get_contained_metadata_ids(("ground", 20, 20), 292, st.contained_ids) == (222,)

    # Held basket duplicate OIDs: slot0 (meta=333) decays -> remaining slot keeps meta=444.
    set_contained_metadata_ids(("held", 301, 0), 292, (1615, 1615), (333, 444))
    ch, n_ids, _, _, _ = decay_slot_sequence(
        container_oid=292,
        contained_ids=(1615, 1615),
        contained_etas_ms=(500, 0),
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=0,
        now_ms=1000,
        rng=_rng(),
        meta_key=("held", 301, 0),
    )
    assert ch and n_ids == (1615,)
    assert get_contained_metadata_ids(("held", 301, 0), 292, n_ids) == (444,)

    # Ground container auto-decay (4658 -> 4654) keeps contained metadata under new oid.
    grid.set_tile(
        25,
        25,
        TileState(
            object_id=4658, contained_ids=(1615,), contained_decay_etas_ms=(0,), decay_eta_ms=500
        ),
    )
    set_contained_metadata_ids(("ground", 25, 25), 4658, (1615,), (666,))
    tw.schedule_tile(25, 25, 4658, 500, slot_index=-1)
    process_due_decays(
        timing_wheel=tw,
        grid=grid,
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=0,
        now_ms=1000,
        rng=_rng(),
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    st_truck = grid.get_tile(25, 25)
    assert st_truck.object_id == 4654
    assert get_contained_metadata_ids(("ground", 25, 25), 4654, st_truck.contained_ids) == (666,)
