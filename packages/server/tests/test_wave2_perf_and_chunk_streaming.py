"""Regression tests for Wave 2 server perf, progressive login chunk streaming, and cold eviction."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import ServerObjectDef, ServerWorldBundle
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.biome_gen import (
    generate_chunk_if_absent,
    get_biome,
    get_chunk_biome_grid,
)
from onelife_server.world.broadcaster import MAX_FRESH_CHUNK_GENS_PER_TICK
from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkCoord, ChunkGrid, TileState
from onelife_server.world.tick_engine import (
    CHUNK_EVICT_BASE_MAX,
    CHUNK_EVICT_PRESSURE_MAX,
    CHUNK_EVICT_SOFT_WATERMARK,
    CHUNK_UNLOAD_CHECK_INTERVAL_TICKS,
    TickEngine,
)


def _make_obj(
    oid: int,
    name: str,
    *,
    biomes: tuple[int, ...] = (0,),
    map_chance: float = 0.0,
    is_person: bool = False,
    blocks_walking: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    permanent: bool = False,
    death_marker: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=biomes,
        permanent=permanent,
        min_pickup_age=0,
        max_pickup_age=-1,
        containable=not permanent,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=False,
        rideable=False,
        blocks_walking=blocks_walking,
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        map_chance=map_chance,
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
        is_person=is_person,
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=death_marker,
        home_marker=False,
        floor=False,
        floor_hugging=False,
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=-1,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _make_bundle(*, with_content_bands: bool = False) -> ServerWorldBundle:
    objs: dict[int, ServerObjectDef] = {
        19: _make_obj(19, "Female", is_person=True),
        87: _make_obj(87, "Fresh Grave", death_marker=True),
        201: _make_obj(201, "Wild Berry Bush", biomes=(0, 2, 6), map_chance=0.4),
        202: _make_obj(
            202,
            "Boulder",
            biomes=(0, 1, 2, 3, 4, 5, 6),
            map_chance=0.3,
            blocks_walking=True,
            left_blocking_radius=1,
            right_blocking_radius=1,
            permanent=True,
        ),
        203: _make_obj(203, "Cactus", biomes=(3, 5), map_chance=0.3, blocks_walking=True),
        204: _make_obj(
            204,
            "Natural Spring gridPlacement32,32",
            biomes=(0, 1, 2),
            permanent=True,
            blocks_walking=True,
        ),
        205: _make_obj(
            205,
            "Iron Vein gridPlacement48,48",
            biomes=(3, 4, 5),
            permanent=True,
            blocks_walking=True,
        ),
    }
    content_settings: dict[str, str] = {}
    if with_content_bands:
        content_settings = {
            "biomeOrder.ini": "0\n1\n2\n3\n4\n5\n6\n",
            "biomeWeights.ini": "1\n1\n1\n1\n1\n1\n1\n",
            "specialBiomes.ini": "4\n5\n6\n",
            "specialBiomeBandOrder.ini": "4\n5\n3\n6\n",
            "specialBiomeBandYCenter.ini": "300\n100\n0\n-200\n",
            "specialBiomeBandThickness.ini": "160\n",
        }
    return ServerWorldBundle(
        schema_version=1,
        data_version=441,
        source_commit="wave2-test",
        objects=objs,
        transitions=(),
        categories={},
        ground_heat={0: 0.5, 1: 0.4, 2: 0.6, 3: 0.5, 4: 0.0, 5: 1.0, 6: 0.8},
        content_settings=content_settings,
    )


def test_login_streams_surrounding_chunks_progressively_without_sync_9chunk_stall(
    tmp_path: Path,
) -> None:
    """Fix #1: Login only synchronously loads center chunk; remaining 8 stream over ticks."""
    bundle = _make_bundle()
    db_path = tmp_path / "login_stream.sqlite"
    worker = PersistenceWorker(db_path)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            clock_fn=lambda: clk[0],
            rng_seed=4242,
        )
        # Startup only generates (0, 0)
        assert set(eng.grid.loaded_chunk_coords()) == {(0, 0)}

        ent, initial_batches = eng.spawn_player_session(1, "alice", soul_id="SOUL_ALICE")
        center_cc: ChunkCoord = (ent.x // CHUNK_SIZE, ent.y // CHUNK_SIZE)
        # Login must not synchronously generate all 9 AOI chunks
        assert center_cc in ent.aoi_chunks
        assert len(ent.aoi_chunks) == 1
        assert len(initial_batches) == 1
        assert (initial_batches[0].chunk_x, initial_batches[0].chunk_y) == center_cc
        assert len(eng.grid.loaded_chunk_coords()) <= 2

        # Subsequent ticks progressively stream remaining 8 chunks within per-tick budget
        desired_aoi = set(ChunkGrid.iter_aoi_coords(ent.x, ent.y))
        for _ in range(10):
            clk[0] += 0.05
            before_loaded = set(eng.grid.loaded_chunk_coords())
            eng.step_once()
            after_loaded = set(eng.grid.loaded_chunk_coords())
            assert len(after_loaded - before_loaded) <= MAX_FRESH_CHUNK_GENS_PER_TICK
            if ent.aoi_chunks == desired_aoi:
                break

        assert ent.aoi_chunks == desired_aoi
    finally:
        worker.shutdown_and_flush()


def test_login_attaches_persisted_neighbors_and_reconnect_avoids_sync_generation(
    tmp_path: Path,
) -> None:
    """Fix #1: Persisted neighbors attach immediately; reconnect skips ungenerated neighbors."""
    bundle = _make_bundle()
    db_path = tmp_path / "reconnect_stream.sqlite"
    worker = PersistenceWorker(db_path)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            clock_fn=lambda: clk[0],
            rng_seed=9001,
            reconnect_grace_ms=30_000,
        )
        # Persist neighbor chunk (1, 0) and then unload it from RAM
        eng.grid.set_tile(33, 1, TileState(object_id=201), mark_dirty=True)
        raw_1_0 = eng.grid.encode_chunk((1, 0))
        worker.enqueue_chunk_snapshot((1, 0), raw_1_0)
        worker.shutdown_and_flush()
    except Exception:
        worker.shutdown_and_flush()
        raise

    # Restart worker with persisted (1, 0) on disk, keeping only (0, 0) in memory
    worker2 = PersistenceWorker(db_path)
    worker2.start()
    try:
        eng2 = TickEngine(
            world_bundle=bundle,
            persistence=worker2,
            persisted_chunks=None,
            clock_fn=lambda: clk[0],
            rng_seed=9001,
            reconnect_grace_ms=30_000,
        )
        assert (1, 0) not in eng2.grid.loaded_chunk_coords()
        ent, batches = eng2.spawn_player_session(1, "bob", soul_id="SOUL_BOB")
        center_cc: ChunkCoord = (ent.x // CHUNK_SIZE, ent.y // CHUNK_SIZE)
        # Center chunk + persisted (1, 0) should be attached if (1, 0) is in bob's AOI
        if (1, 0) in set(ChunkGrid.iter_aoi_coords(ent.x, ent.y)):
            assert (1, 0) in ent.aoi_chunks
            assert eng2.grid.get_tile(33, 1).object_id == 201
            assert len(batches) == 2
        else:
            assert center_cc in ent.aoi_chunks
            assert len(batches) == 1

        # Move entity far away to untouched chunks, disconnect into grace, then reconnect
        ent.x, ent.y = 640, 640
        eng2.handle_player_disconnect(1)
        loaded_before_reconn = set(eng2.grid.loaded_chunk_coords())
        reattached, reconn_batches = eng2.spawn_player_session(2, "bob", soul_id="SOUL_BOB")
        assert reattached.entity_id == ent.entity_id
        loaded_after_reconn = set(eng2.grid.loaded_chunk_coords())
        assert loaded_after_reconn - loaded_before_reconn == {(20, 20)}
        assert reattached.aoi_chunks == {(20, 20)}
        assert len(reconn_batches) == 1

        # Duplicate login takeover also does not synchronously generate ungenerated neighbors
        loaded_before_dup = set(eng2.grid.loaded_chunk_coords())
        dup_ent, dup_batches = eng2.spawn_player_session(3, "bob", soul_id="SOUL_BOB")
        assert dup_ent.entity_id == ent.entity_id
        assert set(eng2.grid.loaded_chunk_coords()) == loaded_before_dup
        assert dup_ent.aoi_chunks == {(20, 20)}
        assert len(dup_batches) == 1
    finally:
        worker2.shutdown_and_flush()


def test_biome_grid_matches_per_tile_get_biome_and_chunk_gen_is_deterministic() -> None:
    """Fix #2: Optimized chunk biome grid and chunk generation match exact per-tile determinism."""
    bundle = _make_bundle(with_content_bands=True)
    seed = 0x5F3759DF
    coords: tuple[ChunkCoord, ...] = ((0, 0), (-1, -1), (3, -2), (-5, 7), (12, 15))

    for coord in coords:
        bgrid = get_chunk_biome_grid(coord, bundle, seed)
        assert len(bgrid) == CHUNK_SIZE * CHUNK_SIZE
        base_x = coord[0] * CHUNK_SIZE
        base_y = coord[1] * CHUNK_SIZE
        for ly in range(CHUNK_SIZE):
            for lx in range(CHUNK_SIZE):
                expected = get_biome(base_x + lx, base_y + ly, seed, bundle) & 0xFF
                assert bgrid[ly * CHUNK_SIZE + lx] == expected

    # Two independent grids must produce byte-for-byte identical chunk generation
    g1 = ChunkGrid()
    g2 = ChunkGrid()
    for coord in coords:
        assert generate_chunk_if_absent(g1, coord, bundle, seed) is True
        assert generate_chunk_if_absent(g2, coord, bundle, seed) is True
        assert g1.get_chunk_biome_grid(coord) == g2.get_chunk_biome_grid(coord)
        assert g1.get_chunk_biome_quads(coord) == g2.get_chunk_biome_quads(coord)
        assert g1.iter_chunk_tiles(coord) == g2.iter_chunk_tiles(coord)


def test_cold_chunk_eviction_interval_and_dynamic_soft_watermark_scaling(tmp_path: Path) -> None:
    """Fix #3: Eviction runs every 40 ticks and scales max_evict above soft watermark (64)."""
    assert CHUNK_UNLOAD_CHECK_INTERVAL_TICKS == 40
    assert CHUNK_EVICT_SOFT_WATERMARK == 64
    assert CHUNK_EVICT_PRESSURE_MAX > CHUNK_EVICT_BASE_MAX

    bundle = _make_bundle()
    db_path = tmp_path / "cold_evict.sqlite"
    worker = PersistenceWorker(db_path)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            clock_fn=lambda: clk[0],
            rng_seed=777,
            chunk_idle_unload_ms=10_000,
        )
        # Load 10 cold chunks (below soft watermark 64)
        for i in range(1, 11):
            c = (100 + i, 0)
            eng.grid.ensure_chunk(c, mark_dirty=False)
            eng.grid.touch_chunk(c, 100_000)

        loaded_before = len(eng.grid.loaded_chunk_coords())
        # Advance clock past idle threshold and run 40 ticks -> eviction triggers automatically
        clk[0] = 120.0
        for _ in range(CHUNK_UNLOAD_CHECK_INTERVAL_TICKS):
            clk[0] += 0.05
            eng.step_once()
        # Below watermark: base eviction cap (4) removes 4 cold chunks on tick 40
        assert loaded_before - len(eng.grid.loaded_chunk_coords()) == CHUNK_EVICT_BASE_MAX

        # Now load 75 cold chunks (above soft watermark 64)
        for i in range(1, 76):
            c = (200 + i, 0)
            eng.grid.ensure_chunk(c, mark_dirty=False)
            eng.grid.touch_chunk(c, 100_000)
        assert len(eng.grid.loaded_chunk_coords()) > CHUNK_EVICT_SOFT_WATERMARK

        # Single eviction pass above watermark should evict CHUNK_EVICT_PRESSURE_MAX (12) chunks
        evicted = eng._evict_cold_chunks(now_ms=200_000)  # pyright: ignore[reportPrivateUsage]
        assert evicted == CHUNK_EVICT_PRESSURE_MAX
    finally:
        worker.shutdown_and_flush()
