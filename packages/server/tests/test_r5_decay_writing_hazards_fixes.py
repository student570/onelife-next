"""Regression tests for R5 Track C: vehicle decay, L2 restretch, /write-/read, hazards & stretch."""

from __future__ import annotations

import random

import msgspec
from onelife_schema import ServerObjectDef, ServerWorldBundle, TileDelta
from onelife_server.core.transition_engine import TransitionIndex, build_transition_index
from onelife_server.world.advanced_ops import AdvancedWorldState, handle_advanced_chat
from onelife_server.world.advanced_ops_hazards import is_environmental_hazard
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_drop import filter_restretch_sub_slots
from onelife_server.world.decay_ops_player import process_player_item_decays
from onelife_server.world.decay_ops_player_slots import decay_slot_sequence
from onelife_server.world.decay_ops_tile_slots import process_contained_slot_decay
from onelife_server.world.entities import EntityTable, PlayerEntity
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


def _rng(seed: int = 1) -> random.Random:
    return random.Random(seed)  # noqa: S311


def _find_none(_actor: PlayerEntity, _name: str, _entities: EntityTable) -> PlayerEntity | None:
    return None


def _setup_grid(cx: int = 0, cy: int = 0) -> ChunkGrid:
    grid = ChunkGrid()
    grid.ensure_chunk((cx, cy))
    return grid


def _ext_obj(
    oid: int,
    name: str,
    *,
    raw_description: str = "",
    writable: bool = False,
    written: bool = False,
    containable: bool = False,
    contain_size: float = 1.0,
    num_slots: int = 0,
    slot_size: float = 1.0,
    slot_time_stretch: float = 1.0,
) -> ServerObjectDef:
    base = _obj(
        oid,
        name,
        containable=containable,
        contain_size=contain_size,
        num_slots=num_slots,
        slot_size=slot_size,
    )
    return msgspec.structs.replace(
        base,
        raw_description=raw_description or base.raw_description,
        writable=writable,
        written=written,
        slot_time_stretch=slot_time_stretch,
    )


def _run_player_decay(
    entities: EntityTable,
    grid: ChunkGrid,
    wheel: DecayTimingWheel,
    tidx: TransitionIndex,
    wb: ServerWorldBundle,
    now_ms: int,
) -> dict[ChunkCoord, list[TileDelta]]:
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    process_player_item_decays(
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=60,
        now_ms=now_ms,
        rng=_rng(),
        changed_tiles_by_chunk=changed,
        decay_events=[],
    )
    return changed


# 1. [P0] Permanent / zero-speed rideable vehicle decay stays mounted


def test_r5_p0_permanent_and_zero_speed_mounted_vehicles_stay_mounted() -> None:
    objs = {
        4737: _obj(
            4737, "Red Sports Car Mosquitoes", rideable=True, permanent=True, speed_mult=6.0
        ),
        4660: _obj(4660, "Red Sports Car", rideable=True, permanent=True, speed_mult=6.0),
        2698: _obj(2698, "Running Crude Airplane", rideable=True, permanent=False, speed_mult=3.0),
        2701: _obj(
            2701, "Airplane Empty Tank Flown", rideable=True, permanent=False, speed_mult=0.0
        ),
        2700: _obj(
            2700, "Airplane Empty Tank Parked", rideable=False, permanent=True, speed_mult=0.0
        ),
        4655: _obj(4655, "Delivery Truck", rideable=True, permanent=True, speed_mult=4.0),
        4657: _obj(
            4657, "Empty Tank Delivery Truck", rideable=True, permanent=False, speed_mult=0.0
        ),
        4643: _obj(4643, "Unfueled Delivery Truck", rideable=False, permanent=True, speed_mult=1.0),
        2396: _obj(2396, "Running Crude Car", rideable=True, permanent=False, speed_mult=4.0),
        2400: _obj(
            2400, "Crude Car Empty Tank Driven", rideable=True, permanent=False, speed_mult=0.0
        ),
        2395: _obj(
            2395, "Crude Car Empty Tank Parked", rideable=False, permanent=True, speed_mult=0.0
        ),
    }
    rules = (
        _rule(-1, 4737, 0, 4660, auto_decay_seconds=2),
        _rule(-1, 2698, 0, 2701, auto_decay_seconds=30),
        _rule(-1, 2701, 0, 2700, auto_decay_seconds=2),
        _rule(-1, 4655, 0, 4657, auto_decay_seconds=10),
        _rule(-1, 4657, 0, 4643, auto_decay_seconds=4),
        _rule(-1, 2396, 0, 2400, auto_decay_seconds=60),
        _rule(-1, 2400, 0, 2395, auto_decay_seconds=4),
    )
    wb = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid, wheel, entities = _setup_grid(), DecayTimingWheel(), EntityTable()

    # Sports car 4737 -> 4660 (permanent=True, rideable=True) stays mounted
    p1 = entities.spawn_player(1, "alice", x=2, y=2, age=20.0)
    p1.mounted_object_id, p1.mounted_decay_eta_ms = 4737, 1_000
    _run_player_decay(entities, grid, wheel, tidx, wb, 1_000)
    assert p1.mounted_object_id == 4660 and grid.get_tile(2, 2).object_id == 0

    # Airplane 2698 -> 2701 (speed=0, rideable=True) stays mounted -> 2700 dismounts
    p2 = entities.spawn_player(2, "bob", x=5, y=5, age=20.0)
    p2.mounted_object_id, p2.mounted_decay_eta_ms = 2698, 2_000
    _run_player_decay(entities, grid, wheel, tidx, wb, 2_000)
    assert p2.mounted_object_id == 2701 and p2.mounted_decay_eta_ms == 4_000
    assert grid.get_tile(5, 5).object_id == 0
    _run_player_decay(entities, grid, wheel, tidx, wb, 4_000)
    assert p2.mounted_object_id == 0 and grid.get_tile(5, 5).object_id == 2700

    # Delivery truck 4655 -> 4657 -> 4643 & Diesel car 2396 -> 2400 -> 2395
    p3 = entities.spawn_player(3, "carol", x=8, y=5, age=20.0)
    p3.mounted_object_id, p3.mounted_decay_eta_ms = 4655, 5_000
    p4 = entities.spawn_player(4, "dave", x=11, y=5, age=20.0)
    p4.mounted_object_id, p4.mounted_decay_eta_ms = 2396, 5_000
    _run_player_decay(entities, grid, wheel, tidx, wb, 5_000)
    assert p3.mounted_object_id == 4657 and p4.mounted_object_id == 2400
    _run_player_decay(entities, grid, wheel, tidx, wb, 9_000)
    assert p3.mounted_object_id == 0 and grid.get_tile(8, 5).object_id == 4643
    assert p4.mounted_object_id == 0 and grid.get_tile(11, 5).object_id == 2395


# 2. [P0] /write writable -> written transition + held /write & /read


def test_r5_p0_write_metadata_transitions_ground_and_held_items() -> None:
    objs = {
        1616: _ext_obj(
            1616,
            "Blank Paper with Charcoal",
            raw_description="Blank Paper with Charcoal# &writable",
            writable=True,
        ),
        1621: _ext_obj(
            1621,
            "Written Paper",
            raw_description="Written Paper# writing happening &written",
            written=True,
        ),
        1618: _ext_obj(1618, "Written Paper Done", written=True),
        3181: _ext_obj(
            3181,
            "Blank Map with Charcoal",
            raw_description="Blank Map with Charcoal# &writable +map",
        ),
        3182: _ext_obj(3182, "Marked Map", written=True),
        3186: _ext_obj(3186, "Marked Map Done", written=True),
    }
    rules = (
        _rule(0, 1616, 0, 1621),
        _rule(-1, 1621, 0, 1618, auto_decay_seconds=2),
        _rule(0, 3181, 0, 3182),
        _rule(-1, 3182, 0, 3186, auto_decay_seconds=3),
    )
    tidx = build_transition_index(rules)
    grid, wheel, adv, entities = (
        _setup_grid(),
        DecayTimingWheel(),
        AdvancedWorldState(),
        EntityTable(),
    )

    # Ground write_metadata transitions 1616 -> 1621, inherits metadata_id, schedules decay
    grid.set_tile(3, 3, TileState(object_id=1616))
    deltas: dict[ChunkCoord, list[TileDelta]] = {}
    mid = adv.write_metadata(
        grid,
        3,
        3,
        "HELLO GROUND",
        world_objects=objs,
        changed_tiles_by_chunk=deltas,
        transition_index=tidx,
        timing_wheel=wheel,
        now_ms=10_000,
    )
    assert mid > 0
    tile = grid.get_tile(3, 3)
    assert tile.object_id == 1621 and tile.metadata_id == mid and tile.decay_eta_ms == 12_000
    assert adv.read_metadata(grid, 3, 3) == "HELLO GROUND"
    due = wheel.pop_due(12_000)
    assert len(due) == 1 and due[0].expected_object_id == 1621
    flat_deltas = [td for lst in deltas.values() for td in lst]
    assert flat_deltas[-1].object_id == 1621 and flat_deltas[-1].metadata_id == mid

    # Ground /write via handle_advanced_chat on raw_description &writable (3181 -> 3182)
    grid.set_tile(6, 6, TileState(object_id=3181))
    actor = entities.spawn_player(1, "writer", x=6, y=6, age=20.0)
    handled, dirty, reply = handle_advanced_chat(
        adv,
        actor,
        "/write NORTH ROAD",
        entities,
        grid,
        _find_none,
        world_objects=objs,
        now_ms=20_000,
        transition_index=tidx,
        timing_wheel=wheel,
    )
    assert handled and not dirty and reply is not None and "NORTH ROAD" in reply
    assert grid.get_tile(6, 6).object_id == 3182 and grid.get_tile(6, 6).decay_eta_ms == 23_000

    # Held /write prioritizes held_object_id over ground writable, transitions 1616 -> 1621
    actor.held_object_id = 1616
    handled_h, dirty_h, reply_h = handle_advanced_chat(
        adv,
        actor,
        "/write SECRET NOTE",
        entities,
        grid,
        _find_none,
        world_objects=objs,
        now_ms=30_000,
        transition_index=tidx,
        timing_wheel=wheel,
    )
    assert handled_h and dirty_h and reply_h is not None and "SECRET NOTE" in reply_h
    assert actor.held_object_id == 1621 and actor.held_metadata_id > 0
    assert actor.held_decay_eta_ms == 32_000
    assert adv.metadata_texts[actor.held_metadata_id] == "SECRET NOTE"
    assert adv.read_metadata(grid, 6, 6) == "NORTH ROAD"

    # Held /read prioritizes held_metadata_id; explicit /read x y reads ground tile
    h_r, _, r_r = handle_advanced_chat(
        adv, actor, "/read", entities, grid, _find_none, world_objects=objs
    )
    assert h_r and r_r == "铭文内容: SECRET NOTE"
    h_rc, _, r_rc = handle_advanced_chat(
        adv, actor, "/read 6 6", entities, grid, _find_none, world_objects=objs
    )
    assert h_rc and r_rc == "铭文内容: NORTH ROAD"


# 3. [P1] L2 nested container unstretch / restretch with outer slot_time_stretch


def test_r5_p1_nested_l2_restretch_and_unstretch_tile_and_player() -> None:
    objs = {
        10: _ext_obj(10, "Outer Box", num_slots=2, slot_size=3.0, slot_time_stretch=2.0),
        20: _ext_obj(
            20,
            "Inner Big Bag",
            containable=True,
            contain_size=2.0,
            num_slots=2,
            slot_size=2.0,
            slot_time_stretch=3.0,
        ),
        21: _ext_obj(
            21,
            "Inner Small Bag",
            containable=True,
            contain_size=2.0,
            num_slots=1,
            slot_size=2.0,
            slot_time_stretch=5.0,
        ),
        22: _ext_obj(
            22,
            "Oversized Bag",
            containable=True,
            contain_size=4.0,
            num_slots=1,
            slot_size=2.0,
            slot_time_stretch=4.0,
        ),
        30: _obj(30, "Berry A", containable=True, contain_size=1.0),
        31: _obj(31, "Berry B", containable=True, contain_size=1.0),
    }
    now = 1_000

    # In-place restretch: offset 6000ms under 2*3=6x -> base 36000ms -> kept 36000/10, spilled 36000
    kept_ids, kept_etas, spilled = filter_restretch_sub_slots(
        objs, objs[21], (30, 31), (now + 6_000, now + 6_000), 3.0, now, outer_stretch=2.0
    )
    assert kept_ids == (30,) and kept_etas == (now + 3_600,) and spilled == [(31, now + 36_000)]

    # Ground tile: L1 disappears (20 -> 0) -> L2 unstretched by outer(2.0) * inner(3.0) = 6.0
    rules_v = (_rule(-1, 20, 0, 0, auto_decay_seconds=1),)
    wb_v = _bundle(objs, rules_v)
    tidx_v = build_transition_index(rules_v)
    grid, wheel = _setup_grid(), DecayTimingWheel()
    grid.set_tile(
        4,
        4,
        TileState(
            object_id=10,
            contained_ids=(20,),
            contained_decay_etas_ms=(now,),
            contained_sub_ids=((30,),),
            contained_sub_etas_ms=((now + 6_000,),),
        ),
    )
    process_contained_slot_decay(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx_v,
        world_bundle=wb_v,
        epoch_seconds=60,
        x=4,
        y=4,
        slot_idx=0,
        expected_oid=20,
        expected_eta_ms=now,
        now_ms=now,
        rng=_rng(),
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    dropped = [
        grid.get_tile(tx, ty)
        for tx in range(2, 7)
        for ty in range(2, 7)
        if grid.get_tile(tx, ty).object_id == 30
    ]
    assert len(dropped) == 1 and dropped[0].decay_eta_ms == now + 36_000

    # Player container: L1 spills to ground (20 -> 22, size 4 > 3); kept L2 uses 1*4=4x, overflow 1x
    rules_s = (_rule(-1, 20, 0, 22, auto_decay_seconds=1),)
    wb_s = _bundle(objs, rules_s)
    tidx_s = build_transition_index(rules_s)
    spilled_with_subs: list[tuple[int, int, tuple[int, ...], tuple[int, ...]]] = []
    changed, n_ids, _, _, _ = decay_slot_sequence(
        container_oid=10,
        contained_ids=(20,),
        contained_etas_ms=(now,),
        contained_sub_ids=((30, 31),),
        contained_sub_etas_ms=((now + 6_000, now + 6_000),),
        transition_index=tidx_s,
        world_bundle=wb_s,
        epoch_seconds=60,
        now_ms=now,
        rng=_rng(),
        spilled_with_subs=spilled_with_subs,
    )
    assert changed and n_ids == ()
    assert spilled_with_subs[0] == (22, 0, (30,), (now + 9_000,))
    assert spilled_with_subs[1] == (31, now + 36_000, (), ())


# 4. [P1] is_environmental_hazard excludes sleeping bear (4762) & rideables (4741)


def test_r5_p1_environmental_hazard_excludes_sleeping_bear_and_rideables() -> None:
    sleepy_bear = _obj(4762, "Sleepy Grizzly Bear", permanent=True, deadly_distance=1)
    headless_mount = _obj(
        4741, "Headless Horseman Mount", permanent=True, deadly_distance=1, rideable=True
    )
    awake_wolf = _obj(418, "Wolf", permanent=True, deadly_distance=1)

    assert is_environmental_hazard(sleepy_bear) is False
    assert is_environmental_hazard(headless_mount) is False
    assert is_environmental_hazard(awake_wolf) is True

    objs = {4762: sleepy_bear, 4741: headless_mount, 418: awake_wolf}
    grid, entities, adv = _setup_grid(), EntityTable(), AdvancedWorldState()
    grid.set_tile(2, 2, TileState(object_id=4762))
    grid.set_tile(6, 2, TileState(object_id=4741))
    p1 = entities.spawn_player(1, "p1", x=2, y=3, age=20.0)
    p2 = entities.spawn_player(2, "p2", x=6, y=3, age=20.0)
    assert adv.check_deadly_hazards(entities, grid, objs, now_ms=10_000) == []
    assert p1.bleed_lethal_at_ms == 0 and p2.bleed_lethal_at_ms == 0


# 5. [P2] Held & mounted multi-stage auto-decay preserves decay_time_stretch


def test_r5_p2_held_and_mounted_decay_preserves_time_stretch() -> None:
    objs = {
        100: _obj(100, "Stage 1 Held"),
        101: _obj(101, "Stage 2 Held"),
        102: _obj(102, "Stage 3 Permanent", permanent=True),
        200: _obj(200, "Mount Stage 1", rideable=True, speed_mult=2.0),
        201: _obj(201, "Mount Stage 2", rideable=True, speed_mult=2.0),
        202: _obj(202, "Mount Stage 3 Parked", rideable=False, permanent=True),
    }
    rules = (
        _rule(-1, 100, 0, 101, auto_decay_seconds=1),
        _rule(-1, 101, 0, 102, auto_decay_seconds=2),
        _rule(-1, 102, 0, 0, auto_decay_seconds=4),
        _rule(-1, 200, 0, 201, auto_decay_seconds=1),
        _rule(-1, 201, 0, 202, auto_decay_seconds=2),
        _rule(-1, 202, 0, 0, auto_decay_seconds=4),
    )
    wb = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid, wheel, entities = _setup_grid(), DecayTimingWheel(), EntityTable()

    p = entities.spawn_player(1, "holder", x=3, y=3, age=20.0)
    p.held_object_id, p.held_decay_eta_ms, p.held_decay_time_stretch = 100, 1_000, 0.5
    _run_player_decay(entities, grid, wheel, tidx, wb, 1_000)
    assert p.held_object_id == 101 and p.held_decay_time_stretch == 0.5
    assert p.held_decay_eta_ms == 5_000

    _run_player_decay(entities, grid, wheel, tidx, wb, 5_000)
    assert p.held_object_id == 0 and p.held_decay_time_stretch == 1.0
    t_held = grid.get_tile(3, 3)
    assert t_held.object_id == 102 and t_held.decay_time_stretch == 0.5
    assert t_held.decay_eta_ms == 13_000

    p2 = entities.spawn_player(2, "rider", x=7, y=3, age=20.0)
    p2.mounted_object_id, p2.mounted_decay_eta_ms, p2.mounted_decay_time_stretch = 200, 2_000, 0.25
    _run_player_decay(entities, grid, wheel, tidx, wb, 2_000)
    assert p2.mounted_object_id == 201 and p2.mounted_decay_time_stretch == 0.25
    assert p2.mounted_decay_eta_ms == 10_000

    _run_player_decay(entities, grid, wheel, tidx, wb, 10_000)
    assert p2.mounted_object_id == 0 and p2.mounted_decay_time_stretch == 1.0
    t_mount = grid.get_tile(7, 3)
    assert t_mount.object_id == 202 and t_mount.decay_time_stretch == 0.25
    assert t_mount.decay_eta_ms == 26_000
