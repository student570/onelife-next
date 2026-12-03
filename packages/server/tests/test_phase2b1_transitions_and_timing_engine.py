"""Phase 2B-1.5 prob-set RNG, timing wheel compaction, and tick engine transition tests."""

from __future__ import annotations

import random
from pathlib import Path

from onelife_schema import (
    PlayerMove,
    TileAction,
)
from onelife_server.core.transition_engine import (
    build_transition_index,
    evaluate_transition,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import TileState
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_phase2b1_transitions_and_timing_helpers import (
    build_golden_world as _build_golden_world,
)


def test_prob_set_does_not_consume_rng_for_non_probset() -> None:
    """Confirm rng.random() is NOT called when new_actor/new_target are not probSets."""
    world = _build_golden_world()
    index = build_transition_index(world.transitions)
    rng_a = random.Random(123)  # noqa: S311
    rng_b = random.Random(123)  # noqa: S311
    out = evaluate_transition(index, world, actor_id=34, target_id=101, rng=rng_a)
    assert out.matched is True
    assert rng_a.random() == rng_b.random()


def test_timing_wheel_lazy_heap_compaction() -> None:
    """High-frequency timer overwrites must compact stale heap entries cleanly."""
    wheel = DecayTimingWheel(compaction_factor=4, min_compaction_heap_size=8)
    for i in range(1, 201):
        wheel.schedule_tile(0, 0, 1001, eta_ms=1000 + i)
    assert wheel.active_count() == 1
    assert wheel.heap_size <= 32
    due = wheel.pop_due(1200)
    assert len(due) == 1 and due[0].eta_ms == 1200


def test_tick_engine_chained_decay_and_cold_restart_recovery(tmp_path: Path) -> None:
    """Verify ChunkSnapshot v2 persists decay ETA + time_stretch across cold SQLite restart."""
    db_path = tmp_path / "decay_restart.sqlite"
    world = _build_golden_world()

    w1 = PersistenceWorker(db_path, flush_interval_sec=0.05)
    p1 = w1.start()
    clk1 = [1000.0]
    e1 = TickEngine(
        world_bundle=world, persistence=w1, persisted_chunks=p1, clock_fn=lambda: clk1[0]
    )
    eta = e1.schedule_tile_with_decay(6, 6, 1001, time_stretch=2.0, now_ms=1_000_000)
    assert eta == 1_005_000
    e1.step_once()
    assert w1.shutdown_and_flush().clean_shutdown is True

    w2 = PersistenceWorker(db_path, flush_interval_sec=0.05)
    p2 = w2.start()
    try:
        clk2 = [1004.0]
        e2 = TickEngine(
            world_bundle=world, persistence=w2, persisted_chunks=p2, clock_fn=lambda: clk2[0]
        )
        assert e2.timing_wheel.active_count() == 1
        assert e2.grid.get_tile(6, 6).object_id == 1001

        e2.step_once()
        assert e2.grid.get_tile(6, 6).object_id == 1001

        clk2[0] = 1005.0
        e2.step_once()
        assert e2.grid.get_tile(6, 6).object_id == 1002
        assert e2.timing_wheel.active_count() == 1

        clk2[0] = 1015.0
        e2.step_once()
        assert e2.grid.get_tile(6, 6).object_id == 1003
        assert e2.timing_wheel.active_count() == 0
    finally:
        assert w2.shutdown_and_flush().clean_shutdown is True


def test_tick_engine_use_action_with_transitions(tmp_path: Path) -> None:
    """Verify TileAction('use') executes TransitionEngine inside TickEngine.step_once()."""
    worker = PersistenceWorker(tmp_path / "use_action.sqlite", flush_interval_sec=0.05)
    persisted = worker.start()
    try:
        engine = TickEngine(
            world_bundle=_build_golden_world(),
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: 2000.0,
        )
        engine.grid.set_tile(4, 1, TileState(object_id=101))
        ent, _ = engine.spawn_player_session(1, "crafter")
        assert engine.get_birth_context(ent).is_eve is True

        engine.enqueue_command(1, PlayerMove(seq=1, target_x=4, target_y=0))
        engine.enqueue_command(1, TileAction(seq=2, action="pickup", x=4, y=0))
        engine.enqueue_command(1, TileAction(seq=3, action="use", x=4, y=1))
        engine.step_once()

        assert ent.held_object_id == 34
        assert engine.grid.get_tile(4, 1).object_id == 102
    finally:
        assert worker.shutdown_and_flush().clean_shutdown is True
