"""Regression tests for Track W2-3: chunk lifecycle, true LRU, and slot metadata persistence."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import msgspec
import pytest
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    TransitionRule,
)
from onelife_server.core.container_slot_meta import (
    append_contained_metadata_id,
    clear_contained_metadata_store,
    get_contained_metadata_ids,
    purge_chunk_contained_metadata,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.chunk_grid import (
    CHUNK_SIZE,
    CHUNK_SNAPSHOT_VERSION,
    ChunkCoord,
    ChunkGrid,
    TileState,
)
from onelife_server.world.entities import EntityTable
from onelife_server.world.tick_engine_chunks import (
    evict_cold_chunks,
    load_persisted_chunk_if_present,
    restore_initial_chunks,
)
from onelife_server.world.timing_wheel import DecayTimingWheel


class _DummyLog:
    def warning(self, *_args: object, **_kwargs: object) -> None:
        return None


def _obj(
    oid: int,
    name: str,
    *,
    num_slots: int = 0,
    floor: bool = False,
    containable: bool = True,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        base_name=name,
        raw_description=name,
        biomes=(0,),
        permanent=False,
        min_pickup_age=0,
        max_pickup_age=0,
        containable=containable,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=False,
        rideable=False,
        blocks_walking=False,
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
        num_slots=num_slots,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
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
        become_use_target=False,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _decay_rule(target: int, new_target: int, seconds: int) -> TransitionRule:
    return TransitionRule(
        actor=-1,
        target=target,
        new_actor=0,
        new_target=new_target,
        auto_decay_seconds=seconds,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
        move=0,
        desired_move_dist=0,
    )


def _mini_bundle() -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="r9-chunk-lifecycle",
        objects={
            53: _obj(53, "Milkweed Debris"),
            56: _obj(56, "Milkweed Stump"),
            87: _obj(87, "Fresh Grave", num_slots=15, containable=False),
            198: _obj(198, "Backpack", num_slots=4),
            418: _obj(418, "Wild Wolf", containable=False),
            1615: _obj(1615, "Paper with Charcoal Writing"),
            4772: _obj(4772, "Partially Dug Road", floor=True, containable=False),
            4426: _obj(4426, "Road", floor=True, containable=False),
        },
        categories={},
        transitions=(
            _decay_rule(53, 56, 60),
            _decay_rule(418, 418, 30),
            _decay_rule(4772, 4426, 120),
        ),
        ground_heat={0: 0.0},
    )


def test_p0_1_container_slot_metadata_persists_across_cold_restart_and_purges_on_unload(
    tmp_path: Path,
) -> None:
    """P0-1: Slot metadata persists in ChunkSnapshot v5, restores on restart, purges on unload."""
    clear_contained_metadata_store()
    db_path = tmp_path / "slot_meta.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05, eager_load_chunks=False)
    worker.start()
    try:
        grid = ChunkGrid()
        c0: ChunkCoord = (2, -1)
        c1: ChunkCoord = (3, -1)
        wx0, wy0 = c0[0] * CHUNK_SIZE + 4, c0[1] * CHUNK_SIZE + 7
        wx1, wy1 = c1[0] * CHUNK_SIZE + 5, c1[1] * CHUNK_SIZE + 8

        st0 = TileState(object_id=87, contained_ids=(1615, 53, 1615), metadata_id=9001)
        st1 = TileState(object_id=198, contained_ids=(1615,), metadata_id=0)
        grid.set_tile(wx0, wy0, st0, mark_dirty=True)
        grid.set_tile(wx1, wy1, st1, mark_dirty=True)
        append_contained_metadata_id(("ground", wx0, wy0), 87, (), 1615, 7001)
        append_contained_metadata_id(("ground", wx0, wy0), 87, (1615,), 53, 0)
        append_contained_metadata_id(("ground", wx0, wy0), 87, (1615, 53), 1615, 7002)
        append_contained_metadata_id(("ground", wx1, wy1), 198, (), 1615, 7003)

        assert CHUNK_SNAPSHOT_VERSION == 5
        raw0 = grid.encode_chunk(c0)
        raw1 = grid.encode_chunk(c1)
        worker.enqueue_chunk_snapshot(c0, raw0)
        worker.enqueue_chunk_snapshot(c1, raw1)
        grid.clear_dirty((c0, c1))

        # Unload c0: purges c0 slot metadata while keeping c1 intact
        grid.unload_chunk(c0)
        assert get_contained_metadata_ids(("ground", wx0, wy0), 87, st0.contained_ids) == (0, 0, 0)
        assert get_contained_metadata_ids(("ground", wx1, wy1), 198, st1.contained_ids) == (7003,)
        assert purge_chunk_contained_metadata(c0[0], c0[1], CHUNK_SIZE) == 0
    finally:
        worker.shutdown_and_flush()

    # Simulate cold restart: wipe process-global slot metadata registry
    clear_contained_metadata_store()
    worker2 = PersistenceWorker(db_path, flush_interval_sec=0.05, eager_load_chunks=False)
    worker2.start()
    try:
        grid2 = ChunkGrid()
        loaded0 = worker2.load_chunk_on_demand(c0)
        loaded1 = worker2.load_chunk_on_demand(c1)
        assert loaded0 is not None and loaded1 is not None
        grid2.restore_chunk_snapshot(c0, loaded0)
        grid2.restore_chunk_snapshot(c1, loaded1)
        assert get_contained_metadata_ids(("ground", wx0, wy0), 87, st0.contained_ids) == (
            7001,
            0,
            7002,
        )
        assert get_contained_metadata_ids(("ground", wx1, wy1), 198, st1.contained_ids) == (7003,)
    finally:
        worker2.shutdown_and_flush()
        clear_contained_metadata_store()


def test_p0_1_legacy_v4_snapshot_backward_compatibility() -> None:
    """ChunkGrid.restore_chunk_snapshot decodes legacy v4 payloads without slot metadata."""
    clear_contained_metadata_store()

    class _LegacyV4(msgspec.Struct, frozen=True):
        schema_version: int
        cx: int
        cy: int
        tiles: tuple[
            tuple[int, int, int, tuple[int, ...], int, int, float, tuple[int, ...], int],
            ...,
        ]
        tile_sub_contained: tuple[
            tuple[int, int, tuple[tuple[int, ...], ...], tuple[tuple[int, ...], ...]],
            ...,
        ] = ()
        tile_floor_decay_etas: tuple[tuple[int, int, int], ...] = ()

    raw_v4 = msgspec.msgpack.encode(
        _LegacyV4(
            schema_version=4,
            cx=1,
            cy=2,
            tiles=((3, 4, 198, (1615,), 0, 50_000, 1.0, (0,), 4772),),
            tile_floor_decay_etas=((3, 4, 90_000),),
        )
    )
    grid = ChunkGrid()
    grid.restore_chunk_snapshot((1, 2), raw_v4)
    st = grid.get_tile(35, 68)
    assert st.object_id == 198
    assert st.contained_ids == (1615,)
    assert st.floor_id == 4772
    assert st.floor_decay_eta_ms == 90_000
    assert get_contained_metadata_ids(("ground", 35, 68), 198, (1615,)) == (0,)


def test_p1_2_evict_cold_chunks_unloads_idle_persistent_timer_chunks_safely(tmp_path: Path) -> None:
    """P1-2: Idle chunks with persistent timers are flushed and evicted, then rebuilt on reload."""
    clear_contained_metadata_store()
    bundle = _mini_bundle()
    t_idx = build_transition_index(bundle.transitions)
    db_path = tmp_path / "persistent_evict.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05, eager_load_chunks=False)
    worker.start()
    try:
        grid = ChunkGrid()
        wheel = DecayTimingWheel()
        animals = AnimalMotionManager()
        entities = EntityTable()
        coord: ChunkCoord = (5, 5)
        wx, wy = coord[0] * CHUNK_SIZE + 3, coord[1] * CHUNK_SIZE + 4
        eta_ms = 5_000_000

        grid.set_tile(
            wx,
            wy,
            TileState(
                object_id=53,
                decay_eta_ms=eta_ms,
                floor_id=4772,
                floor_decay_eta_ms=eta_ms + 5000,
            ),
            mark_dirty=True,
        )
        grid.touch_chunk(coord, 100_000)
        wheel.schedule_tile(wx, wy, 53, eta_ms, slot_index=-1, ephemeral=False)
        wheel.schedule_tile(wx, wy, 4772, eta_ms + 5000, slot_index=-2, ephemeral=False)
        assert wheel.has_persistent_timers_in_chunk(coord)

        # Idle past threshold -> must flush dirty snapshot and evict chunk
        evicted = evict_cold_chunks(
            grid=grid,
            entities=entities,
            timing_wheel=wheel,
            animal_motion=animals,
            persistence=worker,
            chunk_idle_unload_ms=300_000,
            now_ms=500_000,
            max_evict=4,
        )
        assert evicted == 1
        assert not grid.has_chunk(coord)
        assert not wheel.has_timers_in_chunk(coord)

        # Reload on demand -> tile and both persistent timers are restored
        reloaded = load_persisted_chunk_if_present(
            grid=grid,
            timing_wheel=wheel,
            transition_index=t_idx,
            world_bundle=bundle,
            persistence=worker,
            epoch_seconds=3600,
            rng_seed=42,
            coord=coord,
            now_ms=600_000,
            is_ephemeral_fn=lambda oid: oid == 418,
            log=_DummyLog(),
        )
        assert reloaded is True
        assert grid.get_tile(wx, wy).decay_eta_ms == eta_ms
        assert grid.get_tile(wx, wy).floor_decay_eta_ms == eta_ms + 5000
        assert wheel.has_persistent_timers_in_chunk(coord)
    finally:
        worker.shutdown_and_flush()


def test_p1_3_cold_restart_pushes_expired_ephemeral_timers_forward_no_thundering_herd() -> None:
    """P1-3: restore_initial_chunks pushes expired ephemeral timers forward, keeps persistent."""
    bundle = _mini_bundle()
    t_idx = build_transition_index(bundle.transitions)
    src_grid = ChunkGrid()
    coord: ChunkCoord = (0, 0)
    t_save = 1_000_000
    # Ephemeral animal expired 1 hour ago
    src_grid.set_tile(2, 2, TileState(object_id=418, decay_eta_ms=t_save + 10_000), mark_dirty=True)
    # Persistent non-ephemeral item expired 1 hour ago
    src_grid.set_tile(4, 4, TileState(object_id=53, decay_eta_ms=t_save + 10_000), mark_dirty=True)
    persisted: dict[ChunkCoord, bytes] = {coord: src_grid.encode_chunk(coord)}

    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    t_restart = t_save + 3_600_000

    restore_initial_chunks(
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        rng_seed=12345,
        persisted_chunks=persisted,
        starter_items=(),
        init_now_ms=t_restart,
        is_ephemeral_fn=lambda oid: oid == 418,
        schedule_tile_fn=lambda _x, _y, _oid, _ms: 0,
        flush_dirty_fn=lambda: None,
        log=_DummyLog(),
    )

    assert grid.get_tile(2, 2).decay_eta_ms > t_restart
    assert grid.get_tile(4, 4).decay_eta_ms == t_save + 10_000
    due_tick0 = wheel.pop_due(t_restart, max_items=100)
    assert len(due_tick0) == 1
    assert (due_tick0[0].x, due_tick0[0].y, due_tick0[0].expected_object_id) == (4, 4, 53)


def test_p1_4_evict_cold_chunks_uses_true_lru_order() -> None:
    """P1-4: evict_cold_chunks evicts oldest last_access_ms first regardless of insert order."""
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    animals = AnimalMotionManager()
    entities = EntityTable()
    t0 = 1_000_000

    for i in range(10):
        c: ChunkCoord = (i, 0)
        grid.ensure_chunk(c, mark_dirty=False)
        # Insert 0..4 first with NEWER timestamps, 5..9 later with OLDER timestamps
        grid.touch_chunk(c, t0 + 200_000 if i < 5 else t0 + i * 1_000)

    class _NoopPers:
        def enqueue_chunk_snapshot(self, _coord: ChunkCoord, _raw: bytes) -> None:
            return None

    pers: Any = _NoopPers()
    evicted = evict_cold_chunks(
        grid=grid,
        entities=entities,
        timing_wheel=wheel,
        animal_motion=animals,
        persistence=pers,
        chunk_idle_unload_ms=300_000,
        now_ms=t0 + 600_000,
        max_evict=4,
    )
    assert evicted == 4
    evicted_coords = [c for c in [(i, 0) for i in range(10)] if not grid.has_chunk(c)]
    assert evicted_coords == [(5, 0), (6, 0), (7, 0), (8, 0)]


def test_p2_6_load_persisted_chunk_uses_sparse_iteration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2-6: load_persisted_chunk_if_present uses sparse iter_chunk_tiles (0 get_tile calls)."""
    bundle = _mini_bundle()
    t_idx = build_transition_index(bundle.transitions)
    db_path = tmp_path / "sparse_load.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05, eager_load_chunks=False)
    worker.start()
    try:
        src = ChunkGrid()
        coord: ChunkCoord = (4, 4)
        wx, wy = coord[0] * CHUNK_SIZE + 1, coord[1] * CHUNK_SIZE + 1
        src.set_tile(wx, wy, TileState(object_id=53, decay_eta_ms=999_000), mark_dirty=True)
        worker.enqueue_chunk_snapshot(coord, src.encode_chunk(coord))

        grid = ChunkGrid()
        wheel = DecayTimingWheel()
        get_tile_calls = 0
        orig_get_tile = grid.get_tile

        def _counting_get_tile(x: int, y: int) -> TileState:
            nonlocal get_tile_calls
            get_tile_calls += 1
            return orig_get_tile(x, y)

        monkeypatch.setattr(grid, "get_tile", _counting_get_tile)
        ok = load_persisted_chunk_if_present(
            grid=grid,
            timing_wheel=wheel,
            transition_index=t_idx,
            world_bundle=bundle,
            persistence=worker,
            epoch_seconds=3600,
            rng_seed=7,
            coord=coord,
            now_ms=100_000,
            is_ephemeral_fn=lambda oid: oid == 418,
            log=_DummyLog(),
        )
        assert ok is True
        assert get_tile_calls == 0
        assert wheel.has_timers_in_chunk(coord)
    finally:
        worker.shutdown_and_flush()


def test_r2_p2_1_ephemeral_push_not_clobbered_by_missing_floor_decay(tmp_path: Path) -> None:
    """R2-P2-1: pushed ephemeral ETA stays synced with timing wheel when floor decay is seeded."""
    bundle = _mini_bundle()
    t_idx = build_transition_index(bundle.transitions)
    worker = PersistenceWorker(
        tmp_path / "r2_p2_1.sqlite", flush_interval_sec=0.05, eager_load_chunks=False
    )
    worker.start()
    try:
        src, coord = ChunkGrid(), (3, -2)
        wx, wy = coord[0] * CHUNK_SIZE + 5, coord[1] * CHUNK_SIZE + 6
        tile = TileState(object_id=418, decay_eta_ms=950_000, floor_id=4772)
        src.set_tile(wx, wy, tile, mark_dirty=True)
        worker.enqueue_chunk_snapshot(coord, src.encode_chunk(coord))
        grid, wheel, now_ms = ChunkGrid(), DecayTimingWheel(), 1_500_000
        ok = load_persisted_chunk_if_present(
            grid=grid,
            timing_wheel=wheel,
            transition_index=t_idx,
            world_bundle=bundle,
            persistence=worker,
            epoch_seconds=3600,
            rng_seed=42,
            coord=coord,
            now_ms=now_ms,
            is_ephemeral_fn=lambda oid: oid == 418,
            log=_DummyLog(),
        )
        st = grid.get_tile(wx, wy)
        assert ok and st.floor_decay_eta_ms == now_ms + 120_000 and st.decay_eta_ms > now_ms
        assert wheel.pop_due(st.decay_eta_ms - 1, max_items=10) == []
        due = wheel.pop_due(st.decay_eta_ms, max_items=10)
        assert len(due) == 1 and (due[0].x, due[0].y, due[0].slot_index, due[0].eta_ms) == (
            wx,
            wy,
            -1,
            st.decay_eta_ms,
        )
    finally:
        worker.shutdown_and_flush()


def test_r2_p2_2_legacy_v3_v2_v1_restore_purges_stale_container_metadata() -> None:
    """R2-P2-2: legacy v3/v2/v1 snapshot restores purge stale in-memory container metadata."""
    clear_contained_metadata_store()
    try:
        coord: ChunkCoord = (-2, 1)
        wx, wy = coord[0] * CHUNK_SIZE + 4, coord[1] * CHUNK_SIZE + 7
        rows = [
            (3, [[4, 7, 198, [1615], 0, 0, 1.0, []]]),
            (2, [[4, 7, 198, [1615], 0, 0, 1.0]]),
            (1, [[4, 7, 198, [1615], 0]]),
        ]
        for ver, tiles in rows:
            append_contained_metadata_id(("ground", wx, wy), 198, (), 1615, 900 + ver)
            assert get_contained_metadata_ids(("ground", wx, wy), 198, (1615,)) == (900 + ver,)
            raw = msgspec.msgpack.encode({"schema_version": ver, "cx": -2, "cy": 1, "tiles": tiles})
            ChunkGrid().restore_chunk_snapshot(coord, raw)
            assert get_contained_metadata_ids(("ground", wx, wy), 198, (1615,)) == (0,)
    finally:
        clear_contained_metadata_store()
