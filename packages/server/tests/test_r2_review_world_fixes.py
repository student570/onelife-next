"""Regression tests for R2 Track B: animal AI, natural decay, hazards, and world ecology fixes."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import msgspec
import pytest
from onelife_schema import ChatEvent, ServerObjectDef, TileDelta, TransitionRule
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.animal_motion_path import is_cyclic_natural_decay
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_tile import process_due_decays
from onelife_server.world.decay_ops_tile_slots import process_contained_slot_decay
from onelife_server.world.entities import EntityTable
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.tick_engine_chunks import evict_cold_chunks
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

# ---------------------------------------------------------------------------
# Defect 1 (P0): animal_motion_step passes world_objects so livestock / shot
# animals keep persistent timers & dirty chunks after stepping
# ---------------------------------------------------------------------------


def test_r2_fix1_post_motion_and_origin_decay_preserve_persistence() -> None:
    objs: dict[int, ServerObjectDef] = {
        575: _obj(575, "Domestic Sheep", permanent=True),
        578: _obj(578, "Shot Wolf", permanent=True),
        579: _obj(579, "Dying Wolf", permanent=True),
        577: _obj(577, "Fed Mouflon", permanent=True),
    }
    rules = (
        _rule(-1, 575, 0, 575, auto_decay_seconds=5, move=3, desired_move_dist=2),
        _rule(-1, 578, 0, 579, auto_decay_seconds=5, move=2, desired_move_dist=2),
        _rule(-1, 579, 0, 579, auto_decay_seconds=5, move=2, desired_move_dist=2),
        _rule(-1, 577, 0, 575, auto_decay_seconds=10, move=3),
        _rule(578, -1, 577, 578),
    )
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    wheel = DecayTimingWheel()
    motion = AnimalMotionManager()

    # Domestic Sheep moves 1 step -> post-motion decay must stay persistent (non-ephemeral)
    grid.set_tile(5, 5, TileState(object_id=575), mark_dirty=False)
    motion.start_motion(
        x=5,
        y=5,
        object_id=575,
        path=[(6, 5)],
        now_ms=1_000,
        time_stretch=1.0,
        ephemeral=False,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=60,
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert grid.get_tile(6, 5).object_id == 575
    assert grid.get_tile(6, 5).decay_eta_ms == 6_000
    assert grid.is_dirty((0, 0))
    assert wheel.has_persistent_timers_in_chunk((0, 0))

    # Shot Wolf moves 1 step and leaves Fed Mouflon at origin -> both origin & dest persistent
    wheel2 = DecayTimingWheel()
    grid.set_tile(10, 10, TileState(object_id=578), mark_dirty=False)
    motion.start_motion(
        x=10,
        y=10,
        object_id=578,
        path=[(11, 10)],
        now_ms=2_000,
        time_stretch=1.0,
        ephemeral=False,
        grid=grid,
        timing_wheel=wheel2,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=60,
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert grid.get_tile(10, 10).object_id == 577
    assert grid.get_tile(11, 10).object_id == 578
    assert wheel2.has_persistent_timers_in_chunk((0, 0))
    wheel2.cancel_tile(11, 10, slot_index=-1)
    assert wheel2.has_persistent_timers_in_chunk((0, 0))


# ---------------------------------------------------------------------------
# Defect 2 (P1): 36-hop wild breeding cycles, escaped mounts/carts, predator
# cooldowns (653, 1333, 2157), and container carts
# ---------------------------------------------------------------------------


def test_r2_fix2_cyclic_decay_long_wild_cycles_mounts_carts_and_predator_cooldowns() -> None:
    objs: dict[int, ServerObjectDef] = {
        1000: _obj(1000, "Wild Mouflon", permanent=True),
        1001: _obj(1001, "Wild Mouflon with Lamb", permanent=True),
        1050: _obj(1050, "Wild Boar with Piglet", permanent=True),
        1051: _obj(1051, "Wild Boar", permanent=True),
        1060: _obj(1060, "Wild Bison with Calf", permanent=True),
        1061: _obj(1061, "Wild Bison", permanent=True),
        2001: _obj(2001, "Domestic Sheep with Lamb", permanent=True),
        2002: _obj(2002, "Escaped Horse", permanent=True),
        2003: _obj(2003, "Escaped Horse-Drawn Cart", permanent=True, num_slots=4),
        2004: _obj(2004, "Crowned Bear", permanent=True),
        2005: _obj(2005, "Dead Wolf", permanent=True),
        2006: _obj(2006, "Rotten Bear", permanent=True),
        2007: _obj(2007, "Pack Mule", permanent=True, num_slots=2),
        635: _obj(635, "Grizzly Bear", permanent=True),
        653: _obj(653, "Grizzly Bear#just attacked", permanent=True),
        764: _obj(764, "Rattlesnake", permanent=True),
        765: _obj(765, "Rattlesnake Coiled", permanent=True),
        1333: _obj(1333, "Rattlesnake#just bit", permanent=True),
        2156: _obj(2156, "Mosquito Swarm", permanent=True),
        2157: _obj(2157, "Mosquito Swarm#just bit", permanent=True),
    }
    cycle_rules: list[TransitionRule] = []
    for idx in range(2, 24):
        objs[1000 + idx] = _obj(1000 + idx, f"Wild Mouflon with Lamb#{idx}", permanent=True)
    for idx in range(24):
        src = 1000 + idx
        dst = 1000 + ((idx + 1) % 24)
        cycle_rules.append(_rule(-1, src, 0, dst, auto_decay_seconds=10, move=3))

    extra_rules: list[TransitionRule] = [
        _rule(-1, 1050, 0, 1051, auto_decay_seconds=10, move=3),
        _rule(-1, 1051, 0, 1050, auto_decay_seconds=10, move=3),
        _rule(-1, 1060, 0, 1061, auto_decay_seconds=10, move=3),
        _rule(-1, 1061, 0, 1060, auto_decay_seconds=10, move=3),
        _rule(-1, 2001, 0, 2001, auto_decay_seconds=10, move=3),
        _rule(-1, 2002, 0, 2002, auto_decay_seconds=10, move=3),
        _rule(-1, 2003, 0, 2003, auto_decay_seconds=10, move=3),
        _rule(-1, 2004, 0, 2004, auto_decay_seconds=10, move=3),
        _rule(-1, 2005, 0, 2005, auto_decay_seconds=10, move=3),
        _rule(-1, 2006, 0, 2006, auto_decay_seconds=10, move=3),
        _rule(-1, 2007, 0, 2007, auto_decay_seconds=10, move=3),
        _rule(-1, 635, 0, 635, auto_decay_seconds=2, move=1),
        _rule(-1, 653, 0, 635, auto_decay_seconds=5, move=0),
        _rule(-1, 764, 0, 765, auto_decay_seconds=3, move=3),
        _rule(-1, 765, 0, 764, auto_decay_seconds=3, move=3),
        _rule(-1, 1333, 0, 764, auto_decay_seconds=5, move=0),
        _rule(-1, 2156, 0, 2156, auto_decay_seconds=2, move=3),
        _rule(-1, 2157, 0, 2156, auto_decay_seconds=5, move=0),
    ]
    all_rules: tuple[TransitionRule, ...] = tuple(cycle_rules + extra_rules)
    tidx = build_transition_index(all_rules)
    by_t: dict[int, TransitionRule] = {r.target: r for r in all_rules}

    for oid in (1000, 1001, 1050, 1060):
        assert is_cyclic_natural_decay(oid, by_t[oid], tidx, world_objects=objs) is True
    for oid in (2001, 2002, 2003, 2004, 2005, 2006, 2007):
        assert is_cyclic_natural_decay(oid, by_t[oid], tidx, world_objects=objs) is False
    for oid in (653, 1333, 2157):
        assert is_cyclic_natural_decay(oid, by_t[oid], tidx, world_objects=objs) is True


# ---------------------------------------------------------------------------
# Defect 3 (P1): Blocked non-permanent moving animals (5269, 1864) evolve
# in-place instead of getting stuck; self-preserving spawners still retry
# ---------------------------------------------------------------------------


def test_r2_fix3_blocked_non_permanent_livestock_evolves_in_place() -> None:
    objs: dict[int, ServerObjectDef] = {
        100: _obj(100, "Fence Wall", permanent=True, blocks_walking=True),
        5269: _obj(5269, "Fed Domestic Lamb", permanent=False),
        575: _obj(575, "Domestic Sheep", permanent=True),
        1864: _obj(1864, "Domestic Calf with Rope", permanent=False),
        1865: _obj(1865, "Domestic Cow", permanent=True),
        800: _obj(800, "Self-Preserving Nest", permanent=False),
        801: _obj(801, "Wild Chick", permanent=False),
    }
    rules = (
        _rule(-1, 5269, 0, 575, auto_decay_seconds=10, move=3, desired_move_dist=2),
        _rule(5269, -1, 0, 575),
        _rule(-1, 1864, 0, 1865, auto_decay_seconds=10, move=3, desired_move_dist=2),
        _rule(1864, -1, 0, 1865),
        _rule(-1, 800, 0, 801, auto_decay_seconds=10, move=3, desired_move_dist=2),
        _rule(800, -1, 800, 801),
    )
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    wheel = DecayTimingWheel()
    ents = EntityTable()
    motion = AnimalMotionManager()

    for cx, cy, oid in ((5, 5, 5269), (10, 5, 1864), (15, 5, 800)):
        grid.set_tile(cx, cy, TileState(object_id=oid, decay_eta_ms=10_000), mark_dirty=False)
        wheel.schedule_tile(cx, cy, oid, 10_000, slot_index=-1)
        for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
            grid.set_tile(nx, ny, TileState(object_id=100), mark_dirty=False)

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=60,
        now_ms=10_000,
        rng=random.Random(3),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=events,
        entities=ents,
        animal_motion=motion,
    )
    assert grid.get_tile(5, 5).object_id == 575
    assert grid.get_tile(10, 5).object_id == 1865
    assert grid.get_tile(15, 5).object_id == 800
    assert grid.get_tile(15, 5).decay_eta_ms == 20_000


# ---------------------------------------------------------------------------
# Defect 4 (P1): evict_cold_chunks preserves timers when persistence fails
# ---------------------------------------------------------------------------


def test_r2_fix4_evict_cold_chunks_preserves_timers_on_persistence_failure() -> None:
    grid = ChunkGrid()
    coord: ChunkCoord = (4, 0)
    grid.ensure_chunk(coord, mark_dirty=True)
    grid.touch_chunk(coord, 1_000)
    wx, wy = 4 * 32 + 2, 2
    grid.set_tile(wx, wy, TileState(object_id=418, decay_eta_ms=15_000), mark_dirty=True)

    wheel = DecayTimingWheel()
    wheel.schedule_tile(wx, wy, 418, 15_000, slot_index=-1, ephemeral=True)
    ents = EntityTable()
    motion = AnimalMotionManager()

    class _FailingPersistence:
        def __init__(self) -> None:
            self.fail = True
            self.saved: list[ChunkCoord] = []

        def enqueue_chunk_snapshot(self, c: ChunkCoord, raw: bytes) -> None:
            _ = raw
            if self.fail:
                raise OSError("sqlite busy")
            self.saved.append(c)

    pers: Any = _FailingPersistence()
    with pytest.raises(OSError, match="sqlite busy"):
        evict_cold_chunks(
            grid=grid,
            entities=ents,
            timing_wheel=wheel,
            animal_motion=motion,
            persistence=pers,
            chunk_idle_unload_ms=1_000,
            now_ms=10_000,
        )

    assert grid.has_chunk(coord)
    assert grid.is_dirty(coord)
    due = wheel.pop_due(15_000)
    assert len(due) == 1 and (due[0].x, due[0].y) == (wx, wy)

    wheel.schedule_tile(wx, wy, 418, 25_000, slot_index=-1, ephemeral=True)
    pers.fail = False
    evicted = evict_cold_chunks(
        grid=grid,
        entities=ents,
        timing_wheel=wheel,
        animal_motion=motion,
        persistence=pers,
        chunk_idle_unload_ms=1_000,
        now_ms=10_000,
    )
    assert evicted == 1
    assert coord in pers.saved
    assert not grid.has_chunk(coord)
    assert wheel.pop_due(25_000) == []


# ---------------------------------------------------------------------------
# Defect 5a (P2): Demolished doorway (mid_tile.object_id <= 0) is passable
# ---------------------------------------------------------------------------


def test_r2_fix5a_demolished_doorway_is_passable_for_animal_step() -> None:
    objs: dict[int, ServerObjectDef] = {
        418: _obj(418, "Wolf", permanent=True),
        100: _obj(100, "Closed Door", permanent=True, wall_layer=True, blocks_walking=True),
    }
    rules = (_rule(-1, 418, 0, 418, auto_decay_seconds=2, move=1, desired_move_dist=2),)
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    wheel = DecayTimingWheel()
    motion = AnimalMotionManager()

    grid.set_tile(5, 5, TileState(object_id=418), mark_dirty=False)
    grid.set_tile(6, 5, TileState(object_id=0), mark_dirty=False)
    moved = motion.start_motion(
        x=5,
        y=5,
        object_id=418,
        path=[(7, 5)],
        now_ms=1_000,
        time_stretch=1.0,
        ephemeral=True,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=60,
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert moved is True
    assert grid.get_tile(7, 5).object_id == 418
    assert grid.get_tile(5, 5).object_id == 0

    grid.set_tile(6, 5, TileState(object_id=100), mark_dirty=False)
    moved_back = motion.start_motion(
        x=7,
        y=5,
        object_id=418,
        path=[(5, 5)],
        now_ms=2_000,
        time_stretch=1.0,
        ephemeral=True,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=60,
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert moved_back is False
    assert grid.get_tile(7, 5).object_id == 418


# ---------------------------------------------------------------------------
# Defect 5b (P2): Rattlesnake (764) hazard warning guides antivenom treatment
# ---------------------------------------------------------------------------


def test_r2_fix5b_rattlesnake_hazard_warning_mentions_antivenom(tmp_path: Path) -> None:
    objs: dict[int, ServerObjectDef] = {
        19: _obj(19, "Eve", is_person=True),
        764: _obj(764, "Rattlesnake", permanent=True, deadly_distance=1),
        1333: _obj(1333, "Rattlesnake#just bit", permanent=True, deadly_distance=0),
    }
    rules = (
        _rule(764, 0, 1333, 0),
        _rule(-1, 1333, 0, 764, auto_decay_seconds=5),
    )
    bundle = _bundle(objs, rules)
    worker = PersistenceWorker(tmp_path / "snake_warn.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "victim")
        p1.x, p1.y = 5, 5
        p1.hazard_immune_until_ms = 0
        eng.grid.set_tile(6, 5, TileState(object_id=764))
        out = eng.step_once()
        msgs = [
            msgspec.msgpack.decode(pkt, type=ChatEvent).text
            for pkt in out.per_session_packets.get(1, ())
            if b"SYSTEM" in pkt
        ]
        assert any("响尾蛇" in m and "抗蛇毒" in m for m in msgs)
        assert not any("/bandage" in m for m in msgs)
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Defect 5c (P2): Overflowing L1 container preserves compatible L2 sub-items
# ---------------------------------------------------------------------------


def test_r2_fix5c_l1_container_overflow_preserves_compatible_l2_sub_items() -> None:
    objs: dict[int, ServerObjectDef] = {
        10: _obj(10, "Small Cart", num_slots=2, slot_size=1.0),
        20: _obj(
            20, "Small Basket", containable=True, contain_size=1.0, num_slots=3, slot_size=2.0
        ),
        21: msgspec.structs.replace(
            _obj(
                21,
                "Expanded Basket",
                containable=True,
                contain_size=2.0,
                num_slots=2,
                slot_size=1.0,
            ),
            slot_time_stretch=2.0,
        ),
        30: _obj(30, "Small Berry", containable=True, contain_size=1.0),
        31: _obj(31, "Large Rock", containable=True, contain_size=2.0),
    }
    rules = (
        _rule(-1, 20, 0, 21, auto_decay_seconds=5),
        _rule(-1, 30, 0, 0, auto_decay_seconds=10),
    )
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    grid.set_tile(
        5,
        5,
        TileState(
            object_id=10,
            contained_ids=(20,),
            contained_decay_etas_ms=(10_000,),
            contained_sub_ids=((30, 31, 30, 30),),
            contained_sub_etas_ms=((15_000, 0, 15_000, 15_000),),
        ),
        mark_dirty=False,
    )
    wheel = DecayTimingWheel()
    wheel.schedule_tile(5, 5, 20, 10_000, slot_index=0)
    wheel.schedule_tile(5, 5, 30, 15_000, slot_index=encode_sub_slot_index(0, 0))
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []

    process_contained_slot_decay(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=60,
        x=5,
        y=5,
        slot_idx=0,
        expected_oid=20,
        expected_eta_ms=10_000,
        now_ms=10_000,
        rng=random.Random(1),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )

    assert grid.get_tile(5, 5).contained_ids == ()
    dropped_baskets: list[TileState] = []
    scattered_oids: list[int] = []
    for wx, wy, st in grid.iter_chunk_tiles((0, 0)):
        if (wx, wy) == (5, 5) or st.object_id <= 0:
            continue
        if st.object_id == 21:
            dropped_baskets.append(st)
        else:
            scattered_oids.append(st.object_id)

    assert len(dropped_baskets) == 1
    basket = dropped_baskets[0]
    assert basket.contained_ids == (30, 30)
    assert basket.contained_decay_etas_ms == (12_500, 12_500)
    assert sorted(scattered_oids) == [30, 31]
