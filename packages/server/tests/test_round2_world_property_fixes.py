"""Regression tests for Round 2 world AI, chunk budget, property, and carry-release fixes."""

from __future__ import annotations

import random
from pathlib import Path
from unittest.mock import MagicMock

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    StepDeltas,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.animal_motion_step import AnimalMotionTask
from onelife_server.world.broadcaster import MAX_FRESH_CHUNK_GENS_PER_TICK
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_tile import process_due_decays
from onelife_server.world.delta_applier_tiles import apply_tile_changes
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.property_ops_manager import PropertyManager
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_property_ownership_helpers import (
    make_independent_adult as _make_independent_adult,
)
from packages.server.tests.test_property_ownership_helpers import obj as make_obj
from packages.server.tests.test_property_ownership_helpers import rule as make_rule

FENCE_OID = 2959
GATE_CLOSED_OID = 2962
GATE_OPEN_OID = 2963
SHAKY_FENCE_OID = 2982
WALL_OID = 9001
STONE_OID = 33


RING_COORDS = ((30, 4), (31, 4), (32, 4), (30, 5), (32, 5), (30, 6), (31, 6), (32, 6))


def _claim_ring(
    grid: ChunkGrid, pm: PropertyManager, owner: PlayerEntity, bundle: ServerWorldBundle
) -> None:
    for rx, ry in RING_COORDS:
        grid.set_tile(rx, ry, TileState(object_id=FENCE_OID))
        pm.claim_tile(rx, ry, owner, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=1000)


def _spawn(
    entities: EntityTable, sid: int, x: int = 0, y: int = 0, *, name: str = "P", soul_id: str = ""
) -> PlayerEntity:
    ent = entities.spawn_player(
        sid,
        f"id_{sid}",
        x=x,
        y=y,
        object_id=19,
        character_name=name,
        soul_id=soul_id or f"soul_{sid}",
    )
    ent.age = 20.0
    return ent


def _make_move_decay_rule(oid: int) -> TransitionRule:
    return msgspec.structs.replace(
        make_rule(-1, oid, 0, oid),
        auto_decay_seconds=1,
        move=6,
        desired_move_dist=1,
        source_kind="decay",
    )


def _make_bundle(
    objects: dict[int, ServerObjectDef] | None = None,
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    objs: dict[int, ServerObjectDef] = {
        19: make_obj(19, "Female"),
        STONE_OID: make_obj(STONE_OID, "Stone"),
        FENCE_OID: make_obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True),
        GATE_CLOSED_OID: make_obj(
            GATE_CLOSED_OID, "Property Gate", permanent=True, blocks_walking=True
        ),
        GATE_OPEN_OID: make_obj(GATE_OPEN_OID, "Open Property Gate", permanent=True),
        SHAKY_FENCE_OID: make_obj(
            SHAKY_FENCE_OID, "Shaky Property Fence", permanent=True, blocks_walking=True
        ),
        WALL_OID: make_obj(WALL_OID, "Stone Wall", permanent=True, blocks_walking=True),
    }
    if objects:
        objs.update(objects)
    return ServerWorldBundle(
        SERVER_WORLD_SCHEMA_VERSION, 437, "round2-test", objs, {}, transitions, {0: 0.0}
    )


# Issue 1 [P0]: _LocalTilesGridView must check grid.has_chunk before local_tiles


def test_p0_local_tiles_grid_view_does_not_bypass_unloaded_chunk_property_fence() -> None:
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.ensure_chunk((1, 0))
    entities = EntityTable()
    owner = _spawn(entities, sid=1, x=30, y=5, name="ALICE", soul_id="alice")
    stranger = _spawn(entities, sid=2, x=31, y=5, name="BOB", soul_id="bob")

    pm = PropertyManager()
    _claim_ring(grid, pm, owner, bundle)

    # Unload east chunk (1, 0) where (32, 4..6) fences live
    grid.unload_chunk((1, 0))
    assert not grid.has_chunk((1, 0))

    guard = pm.build_step_guard(
        entities=entities, grid=grid, world_objects=bundle.objects, now_ms=1000
    )
    local_tiles = {(31, 5): TileSnapshot(0), (32, 5): TileSnapshot(0)}
    assert guard.check_tile_action(stranger.entity_id, "pickup", 31, 5, local_tiles) is not None
    assert guard.check_tile_action(stranger.entity_id, "pickup", 32, 5, local_tiles) is not None


# Issue 2 [P1]: decay_ops_tile & delta_applier_tiles property_manager sync


def test_decay_start_motion_passes_property_manager_and_clears_collided_claim() -> None:
    animal_oid = 610
    decay_rule = _make_move_decay_rule(animal_oid)
    collide_rule = make_rule(animal_oid, FENCE_OID, 0, animal_oid)
    bundle = _make_bundle(
        objects={animal_oid: make_obj(animal_oid, "Bear", permanent=True)},
        transitions=(decay_rule, collide_rule),
    )
    t_idx = build_transition_index(bundle.transitions)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(5, 5, TileState(object_id=animal_oid, decay_eta_ms=1000))
    for nx, ny in ((6, 5), (4, 5), (5, 4), (5, 6)):
        grid.set_tile(nx, ny, TileState(object_id=FENCE_OID))

    entities = EntityTable()
    owner = _spawn(entities, sid=1, x=0, y=0, name="ALICE", soul_id="alice")
    pm = PropertyManager()
    for nx, ny in ((6, 5), (4, 5), (5, 4), (5, 6)):
        pm.claim_tile(nx, ny, owner, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=500)

    tw = DecayTimingWheel()
    tw.schedule_tile(5, 5, animal_oid, 1000, slot_index=-1)
    am = AnimalMotionManager()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    process_due_decays(
        timing_wheel=tw,
        grid=grid,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=1,
        now_ms=1000,
        rng=random.Random(7),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=events,
        entities=entities,
        animal_motion=am,
        property_manager=pm,
    )
    # Exactly one of the 4 adjacent fences was destroyed by the bear and its claim cleared
    remaining = sum(1 for nx, ny in ((6, 5), (4, 5), (5, 4), (5, 6)) if pm.get_record(nx, ny))
    assert remaining == 3


def test_decay_and_delta_fallback_notify_origin_and_destination_property() -> None:
    animal_oid = 611
    decay_rule = _make_move_decay_rule(animal_oid)
    collide_rule = make_rule(animal_oid, FENCE_OID, 0, animal_oid)
    bundle = _make_bundle(
        objects={animal_oid: make_obj(animal_oid, "Bear", permanent=True)},
        transitions=(decay_rule, collide_rule),
    )
    t_idx = build_transition_index(bundle.transitions)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(5, 5, TileState(object_id=animal_oid, decay_eta_ms=1000))
    for nx, ny in ((6, 5), (4, 5), (5, 4), (5, 6)):
        grid.set_tile(nx, ny, TileState(object_id=FENCE_OID))

    entities = EntityTable()
    tw = DecayTimingWheel()
    tw.schedule_tile(5, 5, animal_oid, 1000, slot_index=-1)
    pm_mock = MagicMock(spec=PropertyManager)
    process_due_decays(
        timing_wheel=tw,
        grid=grid,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=1,
        now_ms=1000,
        rng=random.Random(3),  # noqa: S311
        changed_tiles_by_chunk={},
        decay_events=[],
        entities=entities,
        animal_motion=None,
        property_manager=pm_mock,
    )
    assert pm_mock.on_tile_decayed.call_count == 2
    orig_call, dest_call = pm_mock.on_tile_decayed.call_args_list
    assert orig_call.args == (5, 5)
    assert orig_call.kwargs["old_oid"] == animal_oid
    assert orig_call.kwargs["new_oid"] == 0
    assert dest_call.args != (5, 5)
    assert dest_call.kwargs["old_oid"] == FENCE_OID
    assert dest_call.kwargs["new_oid"] == animal_oid

    # Now verify delta_applier_tiles fallback branch (animal_motion=None)
    grid2 = ChunkGrid()
    grid2.ensure_chunk((0, 0))
    grid2.set_tile(10, 10, TileState(object_id=animal_oid))
    pm_mock2 = MagicMock(spec=PropertyManager)
    tc = TileChangedDelta(x=10, y=10, new_object_id=animal_oid, move_mode=6, desired_move_dist=1)
    deltas = StepDeltas((), (tc,), (), (), (), (), ())
    moved = apply_tile_changes(
        deltas=deltas,
        entities=entities,
        grid=grid2,
        timing_wheel=DecayTimingWheel(),
        transition_index=t_idx,
        world_bundle=bundle,
        rng_seed=9,
        epoch_seconds=1,
        now_ms=2000,
        changed_tiles_by_chunk={},
        animal_motion=None,
        property_manager=pm_mock2,
    )
    assert (10, 10) in moved
    dest_xy = moved[(10, 10)]
    assert pm_mock2.on_tile_changed.call_count == 2
    o_call, d_call = pm_mock2.on_tile_changed.call_args_list
    assert o_call.args == (10, 10)
    assert o_call.kwargs["old_oid"] == animal_oid
    assert o_call.kwargs["new_oid"] == 0
    assert d_call.args == dest_xy
    assert d_call.kwargs["old_oid"] == 0
    assert d_call.kwargs["new_oid"] == animal_oid


# Issue 3 [P1]: Solid gate toggle preserves grace expiry; shaky->solid clears it


def test_solid_gate_toggle_preserves_grace_expiry_while_shaky_upgrade_clears_it() -> None:
    bundle = _make_bundle()
    entities = EntityTable()
    owner = _spawn(entities, sid=1, x=1, y=1, name="ALICE", soul_id="alice")
    pm = PropertyManager()

    # Solid gate with active heirless grace expiry (e.g. 500_000)
    gate_rec = pm.claim_tile(
        2, 2, owner, object_id=GATE_CLOSED_OID, world_objects=bundle.objects, now_ms=1000
    )
    gate_rec.expires_ms = 500_000
    pm.on_tile_changed(
        2,
        2,
        old_oid=GATE_CLOSED_OID,
        new_oid=GATE_OPEN_OID,
        actor=owner,
        world_objects=bundle.objects,
        now_ms=2000,
    )
    assert pm.get_record(2, 2) is gate_rec
    assert gate_rec.expires_ms == 500_000

    # Shaky fence reinforced/upgraded to solid fence -> expires_ms cleared to 0
    shaky_rec = pm.claim_tile(
        3, 3, owner, object_id=SHAKY_FENCE_OID, world_objects=bundle.objects, now_ms=1000
    )
    assert shaky_rec.expires_ms > 0
    pm.on_tile_changed(
        3,
        3,
        old_oid=SHAKY_FENCE_OID,
        new_oid=FENCE_OID,
        actor=owner,
        world_objects=bundle.objects,
        now_ms=2000,
    )
    assert pm.get_record(3, 3) is shaky_rec
    assert shaky_rec.expires_ms == 0


# Issue 4 [P1]: Snapshot fresh-chunk budget & safe blocking of unloaded chunks


def test_snapshot_fresh_chunk_budget_blocks_unloaded_move_and_drop_safely(
    tmp_path: Path,
) -> None:
    bundle = _make_bundle()
    worker = PersistenceWorker(tmp_path / "budget_block.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks={},
            rng_seed=77,
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "p1", soul_id="s1")
        p2, _ = eng.spawn_player_session(2, "p2", soul_id="s2")
        p3, _ = eng.spawn_player_session(3, "p3", soul_id="s3")
        _make_independent_adult(p1, p2, p3)

        # Put all three players near different unloaded chunk borders
        p1.x, p1.y = 31, 0
        p2.x, p2.y = 0, 31
        p3.x, p3.y = 0, 1
        p3.held_object_id = STONE_OID
        for p in (p1, p2, p3):
            p.last_move_ms = 0
            p.move_budget_tiles = 10.0

        # Ensure target chunks (1, 0), (0, 1), (-1, 0) are not loaded
        for cc in ((1, 0), (0, 1), (-1, 0)):
            eng.grid.unload_chunk(cc)
            assert not eng.grid.has_chunk(cc)

        loaded_before = set(eng.grid.loaded_chunk_coords())
        eng.enqueue_command(1, PlayerMove(seq=1, target_x=33, target_y=0))
        eng.enqueue_command(2, PlayerMove(seq=1, target_x=0, target_y=33))
        eng.enqueue_command(3, TileAction(seq=1, action="drop", x=-1, y=1))
        eng.step_once()
        loaded_after = set(eng.grid.loaded_chunk_coords())

        # Fresh chunk generation across the entire tick must stay <= MAX_FRESH_CHUNK_GENS_PER_TICK
        assert len(loaded_after - loaded_before) <= MAX_FRESH_CHUNK_GENS_PER_TICK
        # Chunk (0, 1) and (-1, 0) remained unloaded -> p2 move & p3 drop were safely blocked
        if not eng.grid.has_chunk((0, 1)):
            assert (p2.x, p2.y) == (0, 31)
        if not eng.grid.has_chunk((-1, 0)):
            assert p3.held_object_id == STONE_OID
    finally:
        worker.shutdown_and_flush()


# Issue 5 [P1]: _release_carry_links loads persisted border chunk tiles first


def test_release_carry_links_loads_persisted_border_chunk_before_placing_baby(
    tmp_path: Path,
) -> None:
    bundle = _make_bundle()
    db_path = tmp_path / "carry_border.sqlite"
    seed_w = PersistenceWorker(db_path, flush_interval_sec=5.0)
    seed_w.start()
    seed_grid = ChunkGrid()
    seed_grid.ensure_chunk((1, 0))
    # Wall off (32, 0), (32, 1), (32, -1) in persisted chunk (1, 0)
    for wy in (-1, 0, 1):
        seed_grid.set_tile(32, wy, TileState(object_id=WALL_OID))
    raw_1_0 = seed_grid.unload_chunk((1, 0))
    assert raw_1_0 is not None
    seed_w.enqueue_chunk_snapshot((1, 0), raw_1_0)
    seed_w.shutdown_and_flush()

    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks={},
            rng_seed=11,
            clock_fn=lambda: 200.0,
        )
        assert not eng.grid.has_chunk((1, 0))
        mom, _ = eng.spawn_player_session(1, "mom", soul_id="s-mom")
        baby, _ = eng.spawn_player_session(2, "baby", soul_id="s-baby")
        mom.x, mom.y = 31, 0
        baby.x, baby.y = 31, 0
        mom.held_player_id = baby.entity_id
        baby.carried_by_entity_id = mom.entity_id
        # Block carrier's own tile so release must search neighbors (checking (32, 0) first)
        eng.grid.set_tile(31, 0, TileState(object_id=WALL_OID))

        eng._release_carry_links(mom)  # pyright: ignore[reportPrivateUsage]

        assert eng.grid.has_chunk((1, 0))
        assert eng.grid.get_tile(32, 0).object_id == WALL_OID
        assert (baby.x, baby.y) != (32, 0)
        assert eng.grid.get_tile(baby.x, baby.y).object_id != WALL_OID
        assert baby.carried_by_entity_id == 0
    finally:
        worker.shutdown_and_flush()


# Issue 6 [P2]: start_motion & step_all pop stale destination task even if keep=False


def test_animal_motion_clears_stale_destination_task_when_keep_is_false() -> None:
    animal_a = 620
    animal_b = 621
    bundle = _make_bundle(
        objects={
            animal_a: make_obj(animal_a, "Wolf", permanent=True),
            animal_b: make_obj(animal_b, "Rabbit", permanent=True),
        },
        transitions=(make_rule(animal_a, animal_b, 0, animal_a),),
    )
    t_idx = build_transition_index(bundle.transitions)

    # 1. start_motion moves A from (1, 1) onto B at (2, 1) with single-step path (keep=False)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(1, 1, TileState(object_id=animal_a))
    grid.set_tile(2, 1, TileState(object_id=animal_b))
    am = AnimalMotionManager()
    am._tasks[(2, 1)] = AnimalMotionTask(  # pyright: ignore[reportPrivateUsage]
        x=2, y=1, object_id=animal_b, path=[(3, 1)], step_duration_ms=100, next_step_at_ms=5000
    )
    am.start_motion(
        x=1,
        y=1,
        object_id=animal_a,
        path=[(2, 1)],
        now_ms=1000,
        time_stretch=1.0,
        ephemeral=False,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=1,
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert not am.has_task_at(2, 1)

    # 2. step_all moves A from (4, 1) onto B at (5, 1) with single-step path (keep=False)
    grid.set_tile(4, 1, TileState(object_id=animal_a))
    grid.set_tile(5, 1, TileState(object_id=animal_b))
    am._tasks[(4, 1)] = AnimalMotionTask(  # pyright: ignore[reportPrivateUsage]
        x=4, y=1, object_id=animal_a, path=[(5, 1)], step_duration_ms=100, next_step_at_ms=1000
    )
    am._tasks[(5, 1)] = AnimalMotionTask(  # pyright: ignore[reportPrivateUsage]
        x=5, y=1, object_id=animal_b, path=[(6, 1)], step_duration_ms=100, next_step_at_ms=5000
    )
    am.step_all(
        now_ms=1000,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=1,
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert not am.has_task_at(5, 1)


# Issue 7 [P2]: find_enclosing_record skips positive cache when saw_unloaded_chunk


def test_find_enclosing_record_does_not_cache_positive_result_across_unloaded_chunk() -> None:
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.ensure_chunk((1, 0))
    entities = EntityTable()
    owner = _spawn(entities, sid=1, x=30, y=5, name="ALICE", soul_id="alice")
    pm = PropertyManager()

    _claim_ring(grid, pm, owner, bundle)

    grid.unload_chunk((1, 0))
    assert not grid.has_chunk((1, 0))

    enc = pm.find_enclosing_record(31, 5, grid, bundle.objects, now_ms=1000, use_cache=True)
    assert enc is not None
    assert enc.owner_account_id == "alice"
    assert (31, 5) not in pm._enclosure_cache  # pyright: ignore[reportPrivateUsage]
