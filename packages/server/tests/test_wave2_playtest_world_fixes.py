"""Regression tests for Wave 2 Track B: animal AI, natural decay, and hazard healing fixes."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import pytest
from onelife_schema import TileDelta
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops_hazards import (
    HEAL_EMPTY_CONTAINER_MAP,
    heal_bleeding_impl,
    is_antivenom_item,
    is_healing_item,
)
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.animal_motion_path import is_cyclic_natural_decay
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_tile import process_due_decays
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.tick_engine_chunks import (
    evict_cold_chunks,
    schedule_tile_with_decay_impl,
    seed_chunk_auto_decays,
)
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

# ---------------------------------------------------------------------------
# Fix 1: Blocked spawner with (oid, -1) leave-behind rule is NOT overwritten
# ---------------------------------------------------------------------------


def test_fix1_blocked_spawner_preserves_source_and_reschedules_retry() -> None:
    objs = {
        100: _obj(100, "Stone Wall", permanent=True, blocks_walking=True),
        634: _obj(634, "Bear Cave", permanent=True),
        635: _obj(635, "Grizzly Bear", permanent=True, deadly_distance=2),
        636: _obj(636, "Empty Bear Cave", permanent=True),
    }
    rules = (
        _rule(-1, 634, 0, 635, auto_decay_seconds=5, move=3, desired_move_dist=2),
        _rule(634, -1, 636, 635),
        _rule(-1, 635, 0, 635, auto_decay_seconds=2, move=1, desired_move_dist=2),
    )
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    grid.set_tile(5, 5, TileState(object_id=634, decay_eta_ms=10_000), mark_dirty=False)
    for nx, ny in ((6, 5), (4, 5), (5, 6), (5, 4)):
        grid.set_tile(nx, ny, TileState(object_id=100), mark_dirty=False)

    wheel = DecayTimingWheel()
    wheel.schedule_tile(5, 5, 634, 10_000, slot_index=-1)
    ents = EntityTable()
    motion = AnimalMotionManager()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []

    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=60,
        now_ms=10_000,
        rng=random.Random(1),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=events,
        entities=ents,
        animal_motion=motion,
    )

    tile = grid.get_tile(5, 5)
    assert tile.object_id == 634
    assert tile.decay_eta_ms == 15_000
    assert changed == {}
    assert events == []

    # Same guarantee when animal_motion is None (compute_animal_step fallback)
    changed2: dict[ChunkCoord, list[TileDelta]] = {}
    events2: list[AuditEventDelta] = []
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=60,
        now_ms=15_000,
        rng=random.Random(2),  # noqa: S311
        changed_tiles_by_chunk=changed2,
        decay_events=events2,
        entities=ents,
        animal_motion=None,
    )
    assert grid.get_tile(5, 5).object_id == 634
    assert grid.get_tile(5, 5).decay_eta_ms == 20_000
    assert changed2 == {}
    assert events2 == []


# ---------------------------------------------------------------------------
# Fix 2: is_cyclic_natural_decay excludes domestic/evolving & requires true cycle
# ---------------------------------------------------------------------------


def test_fix2_is_cyclic_natural_decay_domestic_evolving_and_true_cycles() -> None:
    objs = {
        161: _obj(161, "Rabbit Hole", permanent=True),
        162: _obj(162, "Family Rabbit Hole", permanent=True),
        418: _obj(418, "Wolf", permanent=True),
        575: _obj(575, "Domestic Sheep", permanent=True),
        576: _obj(576, "Domestic Lamb", permanent=True),
        577: _obj(577, "Fed Mouflon", permanent=True),
        578: _obj(578, "Shot Wolf", permanent=True),
        579: _obj(579, "Dying Bear", permanent=True),
        580: _obj(580, "Wild Calf", permanent=True),
        581: _obj(581, "Wild Piglet", permanent=True),
        582: _obj(582, "Wild Puppy", permanent=True),
        900: _obj(900, "Wild Boar Idle", permanent=True),
        901: _obj(901, "Wild Boar Alert", permanent=True),
        902: _obj(902, "One-Way Seed", permanent=True),
    }
    rules = (
        _rule(-1, 161, 0, 162, auto_decay_seconds=30),
        _rule(-1, 162, 0, 161, auto_decay_seconds=30),
        _rule(-1, 418, 0, 418, auto_decay_seconds=2, move=3),
        _rule(-1, 575, 0, 575, auto_decay_seconds=5, move=3),
        _rule(-1, 576, 0, 575, auto_decay_seconds=30, move=3),
        _rule(-1, 577, 0, 575, auto_decay_seconds=10, move=3),
        _rule(-1, 578, 0, 579, auto_decay_seconds=5, move=2),
        _rule(-1, 579, 0, 418, auto_decay_seconds=5, move=2),
        _rule(-1, 580, 0, 580, auto_decay_seconds=5, move=3),
        _rule(-1, 581, 0, 581, auto_decay_seconds=5, move=3),
        _rule(-1, 582, 0, 582, auto_decay_seconds=5, move=3),
        _rule(-1, 900, 0, 901, auto_decay_seconds=5, move=3),
        _rule(-1, 901, 0, 900, auto_decay_seconds=5, move=3),
        _rule(-1, 902, 0, 418, auto_decay_seconds=5, move=0),
    )
    tidx = build_transition_index(rules)
    by_target = {r.target: r for r in rules}

    # Domestic and evolving states must NOT be treated as ephemeral
    for oid in (575, 576, 577, 578, 579, 580, 581, 582):
        assert is_cyclic_natural_decay(oid, by_target[oid], tidx, world_objects=objs) is False
    # Non-cyclic one-way transition into a moving animal is NOT cyclic
    assert is_cyclic_natural_decay(902, by_target[902], tidx, world_objects=objs) is False

    # True wild cycles and rabbit holes remain cyclic
    assert is_cyclic_natural_decay(418, by_target[418], tidx, world_objects=objs) is True
    assert is_cyclic_natural_decay(161, by_target[161], tidx, world_objects=objs) is True
    assert is_cyclic_natural_decay(900, by_target[900], tidx, world_objects=objs) is True

    # seed_chunk_auto_decays skips domestic sheep, seeds wild wolf
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    grid.set_tile(1, 1, TileState(object_id=575), mark_dirty=False)
    grid.set_tile(2, 2, TileState(object_id=418), mark_dirty=False)
    wheel = DecayTimingWheel()
    seed_chunk_auto_decays(grid, wheel, tidx, 60, 1, (0, 0), 1_000, world_objects=objs)
    assert grid.get_tile(1, 1).decay_eta_ms == 0
    assert grid.get_tile(2, 2).decay_eta_ms > 1_000
    assert not wheel.has_persistent_timers_in_chunk((0, 0))

    # schedule_tile_with_decay_impl with world_objects marks domestic sheep persistent
    schedule_tile_with_decay_impl(
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        epoch_seconds=60,
        x=1,
        y=1,
        object_id=575,
        base_ms=1_000,
        ephemeral_if_cyclic=True,
        world_objects=objs,
    )
    assert wheel.has_persistent_timers_in_chunk((0, 0))


# ---------------------------------------------------------------------------
# Fix 3: Antivenom Knife (1374 -> 1372), Sealed (3677) excluded, wound isolation
# ---------------------------------------------------------------------------


def test_fix3_antivenom_knife_preservation_sealed_exclusion_and_wound_isolation() -> None:
    objs = {
        192: _obj(192, "Sterile Wool Pad"),
        191: _obj(191, "Used Wool Pad"),
        1372: _obj(1372, "Knife"),
        1374: _obj(1374, "Antivenom Knife"),
        3605: _obj(3605, "Antivenom Blood Bottle"),
        3617: _obj(3617, "Empty Bottle"),
        3677: _obj(3677, "Sealed Antivenom Blood Bottle"),
    }
    assert HEAL_EMPTY_CONTAINER_MAP.get(1374) == 1372
    assert 3677 not in HEAL_EMPTY_CONTAINER_MAP
    assert is_antivenom_item(objs[3677]) is False
    assert is_healing_item(objs[3677]) is False

    now_ms = 20_000
    healer = PlayerEntity(1, "medic", 19, 5, 5, session_id=1, age=20.0)
    victim = PlayerEntity(2, "victim", 19, 6, 5, session_id=2, age=20.0)

    # 1. Rattlesnake bite (764) rejects sterile wool pad without consuming it
    victim.bleeding_until_ms = victim.bleed_lethal_at_ms = now_ms + 30_000
    victim.last_hazard_object_id = 764
    healer.held_object_id = 192
    ok, _ = heal_bleeding_impl(healer, victim, objs, now_ms)
    assert ok is False
    assert healer.held_object_id == 192
    assert victim.bleed_lethal_at_ms > 0

    # 2. Rattlesnake bite healed by Antivenom Knife (1374) returns Knife (1372)
    healer.held_object_id = 1374
    ok, msg = heal_bleeding_impl(healer, victim, objs, now_ms)
    assert ok is True and "抗蛇毒" in msg
    assert healer.held_object_id == 1372
    assert victim.bleeding_until_ms == 0 and victim.last_hazard_object_id == 0

    # 3. Wolf bite (418) rejects Antivenom Knife without consuming it
    victim.bleeding_until_ms = victim.bleed_lethal_at_ms = now_ms + 30_000
    victim.last_hazard_object_id = 418
    healer.held_object_id = 1374
    ok, _ = heal_bleeding_impl(healer, victim, objs, now_ms)
    assert ok is False
    assert healer.held_object_id == 1374

    # 4. PvP bleeding rejects Antivenom Blood Bottle without consuming it
    victim.last_hazard_object_id = 0
    victim.last_attacker_entity_id = 99
    healer.held_object_id = 3605
    ok, _ = heal_bleeding_impl(healer, victim, objs, now_ms)
    assert ok is False
    assert healer.held_object_id == 3605

    # 5. Yellow Fever is self-healing: rejects both Antivenom and Sterile Wool Pad
    victim.bleeding_until_ms = victim.bleed_lethal_at_ms = 0
    victim.last_attacker_entity_id = 0
    victim.fever_until_ms = now_ms + 35_000
    healer.held_object_id = 3605
    ok, _ = heal_bleeding_impl(healer, victim, objs, now_ms)
    assert ok is False
    assert healer.held_object_id == 3605
    assert victim.fever_until_ms > now_ms

    healer.held_object_id = 192
    ok, msg = heal_bleeding_impl(healer, victim, objs, now_ms)
    assert ok is False and "黄热病" in msg
    assert victim.fever_until_ms > now_ms
    assert healer.held_object_id == 192


# ---------------------------------------------------------------------------
# Fix 4: Graceful shutdown flushes _deferred_dirty_chunks & active_task_chunks
# ---------------------------------------------------------------------------


def test_fix4_shutdown_flushes_deferred_dirty_chunks(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        418: _obj(418, "Wolf", permanent=True),
    }
    rules = (_rule(-1, 418, 0, 418, auto_decay_seconds=2, move=3, desired_move_dist=2),)
    bundle = _bundle(objs, rules)
    db_path = tmp_path / "shutdown_deferred.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle, persistence=worker, persisted_chunks={}, clock_fn=lambda: clk[0]
        )
        # Clear dirty state after initial chunk creation, then simulate intra-chunk wild move
        eng._flush_dirty_chunks()  # pyright: ignore[reportPrivateUsage]
        eng.grid.set_tile(10, 10, TileState(object_id=418), mark_dirty=False)
        am = eng._animal_motion  # pyright: ignore[reportPrivateUsage]
        am.start_motion(
            x=10,
            y=10,
            object_id=418,
            path=[(11, 10)],
            now_ms=100_000,
            time_stretch=1.0,
            ephemeral=True,
            grid=eng.grid,
            timing_wheel=eng.timing_wheel,
            transition_index=eng._transition_index,  # pyright: ignore[reportPrivateUsage]
            world_bundle=bundle,
            epoch_seconds=60,
            changed_tiles_by_chunk={},
            decay_events=[],
        )
        assert not eng.grid.is_dirty((0, 0))
        assert am.is_deferred_dirty_chunk((0, 0))

        eng.shutdown_drop_all_players()
        assert not am.is_deferred_dirty_chunk((0, 0))
    finally:
        worker.shutdown_and_flush()

    worker2 = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker2.start()
    try:
        raw = worker2.load_chunk_on_demand((0, 0))
        assert raw is not None
        check_grid = ChunkGrid()
        check_grid.restore_chunk_snapshot((0, 0), raw)
        assert check_grid.get_tile(11, 10).object_id == 418
    finally:
        worker2.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix 5: Trapped animal skips unchanged deltas & evict_cold_chunks optimization
# ---------------------------------------------------------------------------


def test_fix5_trapped_animal_no_delta_and_evict_cold_chunks_deferred_safety(
    tmp_path: Path,
) -> None:
    objs = {
        100: _obj(100, "Wall", permanent=True, blocks_walking=True),
        418: _obj(418, "Wolf", permanent=True),
    }
    rules = (_rule(-1, 418, 0, 418, auto_decay_seconds=2, move=3, desired_move_dist=2),)
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    grid.set_tile(5, 5, TileState(object_id=418, decay_eta_ms=5_000), mark_dirty=False)
    for nx, ny in ((6, 5), (4, 5), (5, 6), (5, 4)):
        grid.set_tile(nx, ny, TileState(object_id=100), mark_dirty=False)

    wheel = DecayTimingWheel()
    wheel.schedule_tile(5, 5, 418, 5_000, slot_index=-1, ephemeral=True)
    ents = EntityTable()
    motion = AnimalMotionManager()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []

    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=60,
        now_ms=5_000,
        rng=random.Random(7),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=events,
        entities=ents,
        animal_motion=motion,
    )
    assert grid.get_tile(5, 5).object_id == 418
    assert grid.get_tile(5, 5).decay_eta_ms == 7_000
    assert changed == {}
    assert events == []

    # active_task_chunks protects chunk and neighbors; failed enqueue preserves deferred dirty
    grid.ensure_chunk((3, 0), mark_dirty=False)
    grid.touch_chunk((3, 0), 1_000)
    grid.set_tile(96, 0, TileState(object_id=418), mark_dirty=False)
    motion.start_motion(
        x=96,
        y=0,
        object_id=418,
        path=[(97, 0), (98, 0)],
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
    assert motion.active_task_chunks() == {(3, 0)}

    class _FailingPersistence:
        def __init__(self) -> None:
            self.fail = True
            self.enqueued: list[ChunkCoord] = []

        def enqueue_chunk_snapshot(self, coord: ChunkCoord, raw: bytes) -> None:
            _ = raw
            if self.fail:
                raise RuntimeError("disk full")
            self.enqueued.append(coord)

    fake_pers: Any = _FailingPersistence()
    # Chunk (3, 0) is protected by active task -> 0 evicted
    ev0 = evict_cold_chunks(
        grid=grid,
        entities=ents,
        timing_wheel=wheel,
        animal_motion=motion,
        persistence=fake_pers,
        chunk_idle_unload_ms=1_000,
        now_ms=10_000,
    )
    assert ev0 == 0 and grid.has_chunk((3, 0))

    # Cancel active task so (3, 0) becomes eligible; enqueue failure keeps deferred dirty intact
    motion.cancel_chunk((3, 0))
    assert motion.is_deferred_dirty_chunk((3, 0))
    with pytest.raises(RuntimeError, match="disk full"):
        evict_cold_chunks(
            grid=grid,
            entities=ents,
            timing_wheel=wheel,
            animal_motion=motion,
            persistence=fake_pers,
            chunk_idle_unload_ms=1_000,
            now_ms=10_000,
        )
    assert motion.is_deferred_dirty_chunk((3, 0))
    assert grid.has_chunk((3, 0))

    # Once enqueue succeeds, deferred dirty is popped and chunk is evicted
    fake_pers.fail = False
    ev1 = evict_cold_chunks(
        grid=grid,
        entities=ents,
        timing_wheel=wheel,
        animal_motion=motion,
        persistence=fake_pers,
        chunk_idle_unload_ms=1_000,
        now_ms=10_000,
    )
    assert ev1 == 1
    assert (3, 0) in fake_pers.enqueued
    assert not motion.is_deferred_dirty_chunk((3, 0))
    assert not grid.has_chunk((3, 0))
    _ = tmp_path
