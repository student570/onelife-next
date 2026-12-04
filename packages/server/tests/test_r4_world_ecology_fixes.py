"""Regression tests for R4 Track C: world ecology, animal motion, indoors & nested decay."""

from __future__ import annotations

import random

import msgspec
import pytest
from onelife_schema import ServerObjectDef, TileDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.world.animal_motion_path import is_passable_doorway, plan_animal_path
from onelife_server.world.animal_motion_step import AnimalMotionTask, execute_one_step
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_player import process_player_item_decays
from onelife_server.world.decay_ops_player_slots import decay_slot_sequence
from onelife_server.world.decay_ops_tile_slots import process_contained_sub_slot_decay
from onelife_server.world.entities import EntityTable
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.timing_wheel import DecayTimingWheel, encode_sub_slot_index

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


def _door_obj(
    oid: int,
    name: str,
    *,
    blocks_walking: bool = False,
    wall_layer: bool = True,
    r_value: float = 0.0,
    raw_description: str = "",
) -> ServerObjectDef:
    return msgspec.structs.replace(
        _obj(oid, name, permanent=True, blocks_walking=blocks_walking, r_value=r_value),
        wall_layer=wall_layer,
        raw_description=raw_description or name,
    )


def _stretch_obj(
    oid: int,
    name: str,
    *,
    num_slots: int = 0,
    slot_size: float = 1.0,
    contain_size: float = 1.0,
    slot_time_stretch: float = 1.0,
) -> ServerObjectDef:
    return msgspec.structs.replace(
        _obj(oid, name, num_slots=num_slots, slot_size=slot_size, contain_size=contain_size),
        slot_time_stretch=slot_time_stretch,
    )


# Fix 1 (P0): Moving object collision fallback to origin leave rule (source_oid, -1)


def test_r4_fix1_moving_object_collision_applies_origin_leave_rule_oil_rig_and_paver() -> None:
    objs: dict[int, ServerObjectDef] = {
        2307: _obj(2307, "Gushing Oil Rig", permanent=True),
        2308: _obj(2308, "Oil Rig Cooling", permanent=True),
        4749: _obj(4749, "Wet Drilling Oil Rig", permanent=True),
        4750: _obj(4750, "Oil Rig Blocker Remover", permanent=True),
        4751: _obj(4751, "Gas Vent Blocker", permanent=True),
        4425: _obj(4425, "Running Paver West", permanent=True),
        4426: _obj(4426, "Paved Road", permanent=True, floor=True),
        4427: _obj(4427, "Cracked Road", permanent=True, floor=True),
        4432: _obj(4432, "Road Marker", permanent=True),
        4435: _obj(4435, "Stopped Paver", permanent=True),
    }
    rules = (
        _rule(4749, -1, 2307, 4750),
        _rule(4750, 4751, 0, 0),
        _rule(-1, 2307, 0, 2308, auto_decay_seconds=10),
        _rule(4425, -1, 4426, 4425),
        _rule(4425, 4432, 0, 4435),
        _rule(-1, 4426, 0, 4427, auto_decay_seconds=20),
    )
    wb = _bundle(objs, rules)
    tidx = build_transition_index(rules)

    # Case A: Oil rig 4749 spawns 4750 colliding with 4751 (new_actor=0 -> fallback 4749_-1)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(5, 5, TileState(object_id=4750))
    grid.set_tile(4, 5, TileState(object_id=4751))
    wheel = DecayTimingWheel()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    task = AnimalMotionTask(
        x=5,
        y=5,
        object_id=4750,
        path=[(4, 5)],
        step_duration_ms=250,
        next_step_at_ms=10_000,
        ephemeral=False,
        source_object_id=4749,
    )
    keep = execute_one_step(
        task,
        now_ms=10_000,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=3600,
        changed_tiles_by_chunk=changed,
        decay_events=[],
    )
    assert keep is False
    assert grid.get_tile(5, 5).object_id == 2307
    assert grid.get_tile(5, 5).decay_eta_ms == 20_000
    assert grid.get_tile(4, 5).object_id == 0
    due = wheel.pop_due(20_000)
    assert any(d.x == 5 and d.y == 5 and d.expected_object_id == 2307 for d in due)

    # Case B: Paver 4425 colliding with 4432 (new_actor=0) writes floor 4426 & schedules decay
    grid2 = ChunkGrid()
    grid2.ensure_chunk((0, 0))
    grid2.set_tile(8, 5, TileState(object_id=4425))
    grid2.set_tile(7, 5, TileState(object_id=4432))
    wheel2 = DecayTimingWheel()
    task2 = AnimalMotionTask(
        x=8,
        y=5,
        object_id=4425,
        path=[(7, 5)],
        step_duration_ms=250,
        next_step_at_ms=10_000,
        ephemeral=False,
        source_object_id=4425,
    )
    execute_one_step(
        task2,
        now_ms=10_000,
        grid=grid2,
        timing_wheel=wheel2,
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=3600,
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    orig_t = grid2.get_tile(8, 5)
    assert orig_t.object_id == 0
    assert orig_t.floor_id == 4426
    assert orig_t.floor_decay_eta_ms == 30_000
    assert grid2.get_tile(7, 5).object_id == 4435
    due_floor = wheel2.pop_due(30_000)
    assert any(
        d.x == 8 and d.y == 5 and d.expected_object_id == 4426 and d.slot_index == -2
        for d in due_floor
    )


# Fix 2 (P0): mode == 1 livestock with separation steps 1 tile even when player is adjacent


def test_r4_fix2_mode1_separation_livestock_steps_when_player_adjacent() -> None:
    objs: dict[int, ServerObjectDef] = {
        1265: _obj(1265, "Dung with Hatched Gosling", permanent=True),
        1264: _obj(1264, "Goose Dung", permanent=True),
        1255: _obj(1255, "Domestic Gosling", permanent=True),
        418: _obj(418, "Hungry Wolf", permanent=True),
    }
    goose_rule = _rule(-1, 1265, 0, 1255, auto_decay_seconds=2, move=1, desired_move_dist=1)
    wolf_rule = _rule(-1, 418, 0, 418, auto_decay_seconds=2, move=1, desired_move_dist=3)
    rules = (goose_rule, _rule(1265, -1, 1264, 1255), wolf_rule)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(5, 5, TileState(object_id=1265))

    entities = EntityTable()
    player = entities.spawn_player(1, "farmer", x=6, y=5, age=20.0)
    rng = _rng(7)

    # Adjacent player at (6, 5): goose with leave/state separation steps 1 tile avoiding (6, 5)
    path = plan_animal_path(
        x=5,
        y=5,
        rule=goose_rule,
        players=[player],
        grid=grid,
        world_objects=objs,
        rng=rng,
        moving_oid=1255,
        source_oid=1265,
        transition_index=tidx,
    )
    assert len(path) == 1
    assert path[0] != (6, 5)
    assert abs(path[0][0] - 5) + abs(path[0][1] - 5) == 1

    # Ordinary predator without separation (source_oid == moving_oid, no leave rule) still stops
    grid.set_tile(5, 5, TileState(object_id=418))
    wolf_path = plan_animal_path(
        x=5,
        y=5,
        rule=wolf_rule,
        players=[player],
        grid=grid,
        world_objects=objs,
        rng=rng,
        moving_oid=418,
        source_oid=418,
        transition_index=tidx,
    )
    assert wolf_path == []


# Fix 3 (P1): Springy wooden doors & snow doors count as indoor enclosure & insulation


@pytest.mark.parametrize(
    ("door_id", "name", "r_val", "desc"),
    [
        (2757, "Springy Wooden Door", 0.75, "Springy Wooden Door# Installed +blocksMoving"),
        (3269, "Snow Door", 0.5, "Snow Door# +horizontalDoorSnow"),
        (3801, "Track with Springy Door", 0.75, "Track with Springy Door# +blocksMoving"),
    ],
)
def test_r4_fix3_springy_and_snow_doors_enclose_indoors_with_r_value(
    door_id: int, name: str, r_val: float, desc: str
) -> None:
    wall = _door_obj(100, "Stone Wall", blocks_walking=True, wall_layer=True, r_value=1.0)
    open_doorway = _door_obj(101, "Open Doorway", blocks_walking=False, wall_layer=True)
    door_obj = _door_obj(door_id, name, r_value=r_val, raw_description=desc)
    objs = {100: wall, 101: open_doorway, door_id: door_obj}

    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    for wx, wy in ((4, 5), (5, 4), (5, 6)):
        grid.set_tile(wx, wy, TileState(object_id=100))
    grid.set_tile(6, 5, TileState(object_id=door_id))

    is_in, avg_r = compute_indoors_status(grid, objs, 5, 5)
    assert is_in is True
    assert avg_r == pytest.approx((3.0 + r_val) / 4.0)

    grid.set_tile(6, 5, TileState(object_id=101))
    is_in_open, _ = compute_indoors_status(grid, objs, 5, 5)
    assert is_in_open is False


# Fix 4 (P1): Predators/animals cannot pass through +blocksMoving or r_value > 0 doorways


def test_r4_fix4_animals_cannot_pass_blocks_moving_or_insulated_doorways() -> None:
    objs: dict[int, ServerObjectDef] = {
        100: _door_obj(100, "Stone Wall", blocks_walking=True, r_value=1.0),
        2757: _door_obj(2757, "Springy Door", r_value=0.75, raw_description="Door# +blocksMoving"),
        3269: _door_obj(3269, "Snow Door", r_value=0.5, raw_description="Snow Door# +snow"),
        900: _door_obj(900, "Spring Gate", r_value=0.0, raw_description="Gate# +blocksMoving"),
        901: _door_obj(901, "Open Wooden Doorway", r_value=0.0),
        418: _obj(418, "Hungry Wolf", permanent=True),
    }
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    for tx, oid in ((2, 2757), (3, 3269), (4, 900), (5, 901)):
        grid.set_tile(tx, 2, TileState(object_id=oid))

    assert is_passable_doorway(2, 2, grid, objs) is False
    assert is_passable_doorway(3, 2, grid, objs) is False
    assert is_passable_doorway(4, 2, grid, objs) is False
    assert is_passable_doorway(5, 2, grid, objs) is True

    corridor = ChunkGrid()
    corridor.ensure_chunk((0, 0))
    for wx, wy in ((4, 5), (5, 4), (5, 6)):
        corridor.set_tile(wx, wy, TileState(object_id=100))
    corridor.set_tile(6, 5, TileState(object_id=2757))
    corridor.set_tile(5, 5, TileState(object_id=418))

    entities = EntityTable()
    player = entities.spawn_player(1, "victim", x=8, y=5, age=20.0)
    wolf_rule = _rule(-1, 418, 0, 418, auto_decay_seconds=2, move=1, desired_move_dist=3)
    path = plan_animal_path(
        x=5,
        y=5,
        rule=wolf_rule,
        players=[player],
        grid=corridor,
        world_objects=objs,
        rng=_rng(1),
        moving_oid=418,
        source_oid=418,
    )
    assert path == []


# Fix 5 (P2): Level-2 nested container decay multiplies parent_stretch * inner_stretch


def test_r4_fix5_nested_l2_decay_multiplies_parent_and_inner_stretch() -> None:
    objs: dict[int, ServerObjectDef] = {
        100: _stretch_obj(100, "Outer Box", num_slots=2, slot_size=2.0, slot_time_stretch=2.0),
        101: _stretch_obj(101, "Inner Bowl", num_slots=2, slot_size=1.0, slot_time_stretch=3.0),
        201: _obj(201, "Fresh Berry", containable=True, contain_size=1.0),
        202: _obj(202, "Ripe Berry", containable=True, contain_size=1.0),
        203: _obj(203, "Rotten Berry", containable=True, contain_size=1.0),
    }
    rules = (
        _rule(-1, 201, 0, 202, auto_decay_seconds=5),
        _rule(-1, 202, 0, 203, auto_decay_seconds=10),
    )
    wb = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    now_ms = 10_000
    expected_next_eta = now_ms + round(10_000 / 6.0)  # 2.0 * 3.0 = 6.0x rate

    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    grid.set_tile(
        2,
        2,
        TileState(
            object_id=100,
            contained_ids=(101,),
            contained_decay_etas_ms=(0,),
            contained_sub_ids=((201,),),
            contained_sub_etas_ms=((now_ms,),),
        ),
    )
    process_contained_sub_slot_decay(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=3600,
        x=2,
        y=2,
        parent_idx=0,
        sub_idx=0,
        expected_oid=201,
        expected_eta_ms=now_ms,
        now_ms=now_ms,
        rng=_rng(1),
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    t = grid.get_tile(2, 2)
    assert t.contained_sub_ids == ((202,),)
    assert t.contained_sub_etas_ms == ((expected_next_eta,),)
    due = wheel.pop_due(expected_next_eta)
    assert any(
        d.x == 2
        and d.y == 2
        and d.expected_object_id == 202
        and d.slot_index == encode_sub_slot_index(0, 0)
        and d.eta_ms == expected_next_eta
        for d in due
    )

    changed, _, _, n_sub_ids, n_sub_etas = decay_slot_sequence(
        container_oid=100,
        contained_ids=(101,),
        contained_etas_ms=(0,),
        contained_sub_ids=((201,),),
        contained_sub_etas_ms=((now_ms,),),
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=3600,
        now_ms=now_ms,
        rng=_rng(1),
    )
    assert changed is True
    assert n_sub_ids == ((202,),)
    assert n_sub_etas == ((expected_next_eta,),)


# Fix 6 (P2): Spilled L1 sub-container from held/mounted container preserves L2 items & timers


def test_r4_fix6_player_held_and_mounted_l1_overflow_preserves_l2_sub_items() -> None:
    objs: dict[int, ServerObjectDef] = {
        100: _obj(100, "Outer Basket", num_slots=2, slot_size=1.0),
        101: _obj(101, "Small Pouch", num_slots=2, slot_size=1.0, contain_size=1.0),
        102: _stretch_obj(
            102,
            "Swollen Crate",
            num_slots=1,
            slot_size=1.0,
            contain_size=3.0,
            slot_time_stretch=2.0,
        ),
        201: _obj(201, "Berry A", containable=True, contain_size=1.0),
        202: _obj(202, "Berry B", containable=True, contain_size=1.0),
        203: _obj(203, "Spoiled Berry", containable=True, contain_size=1.0),
    }
    rules = (
        _rule(-1, 101, 0, 102, auto_decay_seconds=5),
        _rule(-1, 201, 0, 203, auto_decay_seconds=10),
        _rule(-1, 202, 0, 203, auto_decay_seconds=10),
    )
    wb = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    now_ms = 10_000

    # Held container overflow
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    entities = EntityTable()
    ent = entities.spawn_player(1, "carrier", x=4, y=4, age=20.0)
    ent.held_object_id = 100
    ent.held_contained_ids = (101,)
    ent.held_contained_etas_ms = (now_ms,)
    ent.held_contained_sub_ids = ((201, 202),)
    ent.held_contained_sub_etas_ms = ((15_000, 16_000),)

    changed_tiles: dict[ChunkCoord, list[TileDelta]] = {}
    dirty = process_player_item_decays(
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=3600,
        now_ms=now_ms,
        rng=_rng(1),
        changed_tiles_by_chunk=changed_tiles,
        decay_events=[],
    )
    assert dirty is True
    assert ent.held_contained_ids == ()
    assert ent.held_contained_sub_ids == ()

    dropped = [td for tds in changed_tiles.values() for td in tds]
    crate_td = next(td for td in dropped if td.object_id == 102)
    crate_tile = grid.get_tile(crate_td.x, crate_td.y)
    assert crate_tile.contained_ids == (201,)
    assert crate_tile.contained_decay_etas_ms == (12_500,)
    assert any(td.object_id == 202 for td in dropped)

    due = wheel.pop_due(12_500)
    assert any(
        d.x == crate_td.x
        and d.y == crate_td.y
        and d.expected_object_id == 201
        and d.slot_index == 0
        for d in due
    )

    # Mounted container overflow also preserves L2 sub-items
    grid_m = ChunkGrid()
    grid_m.ensure_chunk((0, 0))
    wheel_m = DecayTimingWheel()
    entities_m = EntityTable()
    rider = entities_m.spawn_player(2, "rider", x=6, y=6, age=20.0)
    rider.mounted_object_id = 100
    rider.mounted_contained_ids = (101,)
    rider.mounted_contained_etas_ms = (now_ms,)
    rider.mounted_contained_sub_ids = ((201,),)
    rider.mounted_contained_sub_etas_ms = ((15_000,),)

    changed_m: dict[ChunkCoord, list[TileDelta]] = {}
    dirty_m = process_player_item_decays(
        entities=entities_m,
        grid=grid_m,
        timing_wheel=wheel_m,
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=3600,
        now_ms=now_ms,
        rng=_rng(1),
        changed_tiles_by_chunk=changed_m,
        decay_events=[],
    )
    assert dirty_m is True
    assert rider.mounted_contained_ids == ()
    crate_m = next(td for tds in changed_m.values() for td in tds if td.object_id == 102)
    crate_m_tile = grid_m.get_tile(crate_m.x, crate_m.y)
    assert crate_m_tile.contained_ids == (201,)
    assert crate_m_tile.contained_decay_etas_ms == (12_500,)
