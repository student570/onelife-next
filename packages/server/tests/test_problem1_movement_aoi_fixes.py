"""Dedicated unit tests for Problem 1 server fixes:
1. Per-entity dirty tracking (dirty_entity_ids) AOI-scoped EntityDeltaBatch broadcasting
   with entity_dirty full-refresh backward compatibility.
2. Rejected PlayerMove (blocked tile / speed budget) authoritative rollback pushback
   via rejected_move_eids without spamming distant sessions.
"""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    EntityDeltaBatch,
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    decode_server_msg,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.broadcaster import build_tick_broadcast
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import EntityTable
from onelife_server.world.tick_engine import TickEngine


def _make_obj(
    oid: int,
    name: str,
    *,
    blocks_walking: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(),
        permanent=True,
        min_pickup_age=3,
        max_pickup_age=100,
        containable=False,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=False,
        rideable=False,
        blocks_walking=blocks_walking,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=0,
        speed_mult=1.0,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=0,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=False,
        race=1,
        person_no_spawn=False,
        male=False,
        death_marker=False,
        home_marker=False,
        floor=False,
        floor_hugging=False,
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=0,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _make_bundle() -> ServerWorldBundle:
    objs = {
        10: _make_obj(10, "Stone Wall", blocks_walking=True),
    }
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=1,
        source_commit="test_problem1",
        objects=objs,
        transitions=(),
        categories={},
        ground_heat={},
    )


def _decode_entity_batches(payloads: list[bytes]) -> list[EntityDeltaBatch]:
    out: list[EntityDeltaBatch] = []
    for raw in payloads:
        msg = decode_server_msg(raw)
        if isinstance(msg, EntityDeltaBatch):
            out.append(msg)
    return out


def test_dirty_entity_ids_only_broadcasts_to_affected_aoi_sessions() -> None:
    """Only sessions whose AOI contains a dirty entity receive EntityDeltaBatch."""
    grid = ChunkGrid()
    entities = EntityTable()
    ent_a = entities.spawn_player(session_id=1, identifier="alice@test", x=0, y=0)
    ent_b = entities.spawn_player(session_id=2, identifier="bob@test", x=500, y=500)

    # Tick 1: initial full sync so both sessions establish their AOI baselines.
    b1 = build_tick_broadcast(
        tick_number=1,
        grid=grid,
        entities=entities,
        entity_dirty=True,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
    )
    assert len(_decode_entity_batches(b1.per_session_packets.get(1, []))) == 1
    assert len(_decode_entity_batches(b1.per_session_packets.get(2, []))) == 1

    # Tick 2: only ent_a is dirty -> Session 1 gets update, distant Session 2 gets nothing.
    ent_a.x = 1
    b2 = build_tick_broadcast(
        tick_number=2,
        grid=grid,
        entities=entities,
        entity_dirty=False,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
        dirty_entity_ids={ent_a.entity_id},
    )
    batches_s1 = _decode_entity_batches(b2.per_session_packets.get(1, []))
    batches_s2 = _decode_entity_batches(b2.per_session_packets.get(2, []))
    assert len(batches_s1) == 1
    assert [e.entity_id for e in batches_s1[0].entities] == [ent_a.entity_id]
    assert batches_s2 == []

    # Tick 3: nothing dirty -> neither session receives an EntityDeltaBatch.
    b3 = build_tick_broadcast(
        tick_number=3,
        grid=grid,
        entities=entities,
        entity_dirty=False,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
        dirty_entity_ids=set(),
    )
    assert _decode_entity_batches(b3.per_session_packets.get(1, [])) == []
    assert _decode_entity_batches(b3.per_session_packets.get(2, [])) == []

    # Tick 4: entity_dirty=True compatibility -> both sessions receive full AOI refresh.
    b4 = build_tick_broadcast(
        tick_number=4,
        grid=grid,
        entities=entities,
        entity_dirty=True,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
        dirty_entity_ids=set(),
    )
    assert [
        e.entity_id for e in _decode_entity_batches(b4.per_session_packets.get(1, []))[0].entities
    ] == [ent_a.entity_id]
    assert [
        e.entity_id for e in _decode_entity_batches(b4.per_session_packets.get(2, []))[0].entities
    ] == [ent_b.entity_id]


def test_aoi_entry_and_exit_broadcast_even_without_dirty_flag() -> None:
    """Moving an entity into or out of a session's AOI still emits EntityDeltaBatch."""
    grid = ChunkGrid()
    entities = EntityTable()
    ent_a = entities.spawn_player(session_id=1, identifier="alice@test", x=0, y=0)
    ent_c = entities.spawn_player(session_id=3, identifier="carol@test", x=500, y=500)

    _ = build_tick_broadcast(
        tick_number=1,
        grid=grid,
        entities=entities,
        entity_dirty=True,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
    )

    # Teleport Carol into Alice's AOI without setting entity_dirty=True.
    ent_c.x = 2
    ent_c.y = 0
    b2 = build_tick_broadcast(
        tick_number=2,
        grid=grid,
        entities=entities,
        entity_dirty=False,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
        dirty_entity_ids=set(),
    )
    batches_s1 = _decode_entity_batches(b2.per_session_packets.get(1, []))
    assert len(batches_s1) == 1
    assert ent_c.entity_id in {e.entity_id for e in batches_s1[0].entities}

    # Teleport Carol back out of Alice's AOI -> removed_ids includes Carol.
    ent_c.x = 500
    ent_c.y = 500
    b3 = build_tick_broadcast(
        tick_number=3,
        grid=grid,
        entities=entities,
        entity_dirty=False,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
        dirty_entity_ids=set(),
    )
    batches_s1_exit = _decode_entity_batches(b3.per_session_packets.get(1, []))
    assert len(batches_s1_exit) == 1
    assert ent_c.entity_id in batches_s1_exit[0].removed_ids
    assert ent_a.entity_id not in batches_s1_exit[0].removed_ids


def test_rejected_move_pushes_authoritative_position_back_to_client(tmp_path: Path) -> None:
    """Blocked or over-speed PlayerMove triggers authoritative pushback to the rejected player."""
    bundle = _make_bundle()
    clk = [100.0]
    worker = PersistenceWorker(tmp_path / "world.sqlite3")
    worker.start()
    try:
        engine = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: clk[0],
        )
        ent_a, _chunks_a = engine.spawn_player_session(session_id=10, identifier="walker@test")
        ent_a.x = 0
        ent_a.y = 0
        ent_b, _chunks_b = engine.spawn_player_session(session_id=20, identifier="observer@test")
        ent_b.x = 500
        ent_b.y = 500

        # Place a blocking Stone Wall at (1, 0).
        engine.grid.set_tile(1, 0, TileState(object_id=10))

        # Tick 1 & 2: initial sync + settle initial physiology tick.
        _ = engine.step_once()
        _ = engine.step_once()

        # Tick 3: Walker tries to move into the blocking wall at (1, 0).
        assert engine.enqueue_command(10, PlayerMove(seq=1, target_x=1, target_y=0))
        b_blocked = engine.step_once()

        assert (ent_a.x, ent_a.y) == (0, 0)
        batches_walker = _decode_entity_batches(b_blocked.per_session_packets.get(10, []))
        assert len(batches_walker) == 1
        assert len(batches_walker[0].entities) == 1
        snap = batches_walker[0].entities[0]
        assert snap.entity_id == ent_a.entity_id
        assert (snap.x, snap.y) == (0, 0)
        # Distant observer should NOT receive an entity delta for Walker's rejected move.
        assert _decode_entity_batches(b_blocked.per_session_packets.get(20, [])) == []

        # Tick 4: Walker tries to jump 10 tiles in a single tick (exceeds speed budget).
        assert engine.enqueue_command(10, PlayerMove(seq=2, target_x=10, target_y=0))
        b_overspeed = engine.step_once()
        assert (ent_a.x, ent_a.y) == (0, 0)
        batches_overspeed = _decode_entity_batches(b_overspeed.per_session_packets.get(10, []))
        assert len(batches_overspeed) == 1
        assert batches_overspeed[0].entities[0].entity_id == ent_a.entity_id
        assert (batches_overspeed[0].entities[0].x, batches_overspeed[0].entities[0].y) == (0, 0)
        assert _decode_entity_batches(b_overspeed.per_session_packets.get(20, [])) == []
    finally:
        worker.shutdown_and_flush()


def test_evict_cold_chunks_respects_max_evict_quota(tmp_path: Path) -> None:
    """_evict_cold_chunks caps evictions per call via max_evict to prevent tick encode spikes."""
    bundle = _make_bundle()
    clk = [100.0]
    worker = PersistenceWorker(tmp_path / "world_evict.sqlite3")
    worker.start()
    try:
        engine = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: clk[0],
            chunk_idle_unload_ms=5_000,
        )
        cold_coords = [(10 + i, 0) for i in range(10)]
        for coord in cold_coords:
            wx = coord[0] * 32
            engine.grid.set_tile(wx, 0, TileState(object_id=10))
            engine.grid.touch_chunk(coord, 100_000)

        far_future_ms = 200_000
        engine.grid.touch_chunk((0, 0), far_future_ms)
        # Default quota is 4 chunks per eviction pass.
        evicted_1 = engine._evict_cold_chunks(far_future_ms)  # pyright: ignore[reportPrivateUsage]
        assert evicted_1 == 4
        remaining_1 = [c for c in cold_coords if engine.grid.has_chunk(c)]
        assert len(remaining_1) == 6

        # Explicit quota of 2 caps eviction at 2 chunks.
        evicted_2 = engine._evict_cold_chunks(  # pyright: ignore[reportPrivateUsage]
            far_future_ms, max_evict=2
        )
        assert evicted_2 == 2
        remaining_2 = [c for c in cold_coords if engine.grid.has_chunk(c)]
        assert len(remaining_2) == 4

        # Next default pass evicts the remaining 4 cold chunks.
        evicted_3 = engine._evict_cold_chunks(far_future_ms)  # pyright: ignore[reportPrivateUsage]
        assert evicted_3 == 4
        remaining_3 = [c for c in cold_coords if engine.grid.has_chunk(c)]
        assert remaining_3 == []
    finally:
        worker.shutdown_and_flush()
