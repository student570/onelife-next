"""Unit tests for Round 2 world/net fixes 01-05 (sub-containers decay, biomes, safe spawn)."""

from __future__ import annotations

import random
from pathlib import Path

import msgspec
from onelife_schema import (
    TileDelta,
)
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    FoodChangedDelta,
    HeldChangedDelta,
    StepDeltas,
    TileChangedDelta,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world import delta_applier
from onelife_server.world.biome_gen import (
    _TARGET_BIOME_DENSITY,  # pyright: ignore[reportPrivateUsage]
    _tile_biome,  # pyright: ignore[reportPrivateUsage]
    generate_chunk_if_absent,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops import (
    FLOOR_DECAY_SLOT_INDEX,
    process_due_decays,
)
from onelife_server.world.delta_applier import apply_step_deltas
from onelife_server.world.entities import EntityTable
from onelife_server.world.lifecycle_ops import drop_player_belongings
from onelife_server.world.tick_engine import TickEngine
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
# Fix #1: Nested sub-containers & floor decay persistence, no WeakKeyDictionary
# ---------------------------------------------------------------------------
def test_r2_fix01_sub_containers_floor_decay_persistence_and_delta_applier(tmp_path: Path) -> None:
    assert not hasattr(delta_applier, "_TILE_SUB_CONTAINED")
    assert not hasattr(delta_applier, "_ENTITY_HELD_SUB_CONTAINED")

    # 1. ChunkSnapshot round-trip preserves sub-contained & floor_decay_eta_ms, plus legacy compat
    grid = ChunkGrid()
    grid.set_tile(
        2,
        3,
        TileState(
            object_id=50,
            contained_ids=(60, 61),
            contained_decay_etas_ms=(10_000, 20_000),
            floor_id=3290,
            contained_sub_ids=((70, 71), ()),
            contained_sub_etas_ms=((15_000, 16_000), ()),
            floor_decay_eta_ms=99_000,
        ),
    )
    batch = grid.build_chunk_delta_batch((0, 0))
    td = next(t for t in batch.tiles if (t.x, t.y) == (2, 3))
    assert td.contained_sub_ids == ((70, 71), ())

    raw = grid.encode_chunk((0, 0))
    grid2 = ChunkGrid()
    grid2.restore_chunk_snapshot((0, 0), raw)
    restored = grid2.get_tile(2, 3)
    assert restored.contained_sub_ids == ((70, 71), ())
    assert restored.contained_sub_etas_ms == ((15_000, 16_000), ())
    assert restored.floor_decay_eta_ms == 99_000

    # Legacy snapshot without tile_sub_contained / tile_floor_decay_etas still restores
    from onelife_server.world.chunk_grid import CHUNK_SNAPSHOT_VERSION

    legacy_raw = msgspec.msgpack.encode(
        {
            "schema_version": CHUNK_SNAPSHOT_VERSION,
            "cx": 0,
            "cy": 0,
            "tiles": [(1, 1, 50, [60], 0, 0, 1.0, [0], 3290)],
        }
    )
    grid3 = ChunkGrid()
    grid3.restore_chunk_snapshot((0, 0), legacy_raw)
    assert grid3.get_tile(1, 1).floor_id == 3290
    assert grid3.get_tile(1, 1).contained_sub_ids == ()
    assert grid3.get_tile(1, 1).floor_decay_eta_ms == 0

    # rebuild_from_grid restores FLOOR_DECAY_SLOT_INDEX (-2)
    tw = DecayTimingWheel()
    tw.rebuild_from_grid(grid2)
    due = tw.pop_due(100_000)
    assert any(
        e.x == 2 and e.y == 3 and e.slot_index == FLOOR_DECAY_SLOT_INDEX and e.eta_ms == 99_000
        for e in due
    )

    # 2. delta_applier: held heavy speed_mult, yum_chain, floor cancel, sub_contained
    objs = {
        19: _obj(19, "Eve", is_person=True),
        50: _obj(50, "Cart", num_slots=2, speed_mult=0.75),
        60: _obj(60, "Basket", num_slots=2, containable=True),
        70: _obj(70, "Berry", containable=True),
        3290: _obj(3290, "Pine Floor", floor=True),
    }
    b = _bundle(objs)
    t_idx = build_transition_index(())
    ents = EntityTable()
    p = ents.spawn_player(1, "p1", x=5, y=5)
    wheel = DecayTimingWheel()
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    wheel.schedule_tile(2, 3, 3290, 99_000, slot_index=FLOOR_DECAY_SLOT_INDEX)
    deltas = StepDeltas(
        moves=(),
        tile_changes=(
            TileChangedDelta(x=2, y=3, new_object_id=0, floor_id=0, floor_decay_eta_ms=0),
        ),
        held_changes=(
            HeldChangedDelta(
                entity_id=p.entity_id,
                new_held_object_id=50,
                new_held_contained_ids=(60,),
                new_held_contained_etas_ms=(0,),
                new_held_decay_eta_ms=0,
                new_held_contained_sub_ids=((70,),),
                new_held_contained_sub_etas_ms=((12_000,),),
            ),
        ),
        food_changes=(
            FoodChangedDelta(
                entity_id=p.entity_id,
                new_food=10,
                new_yum_bonus=2,
                last_ate_id=70,
                new_eaten_food_ids=frozenset({70}),
            ),
        ),
        clothing_changes=(),
        mount_changes=(),
        audit_events=(),
    )
    apply_step_deltas(
        deltas=deltas,
        entities=ents,
        grid=grid2,
        timing_wheel=wheel,
        transition_index=t_idx,
        world_bundle=b,
        rng_seed=1,
        epoch_seconds=60,
        now_ms=10_000,
        changed_tiles_by_chunk=changed,
    )
    assert abs(p.speed_mult - 0.75) < 1e-6
    assert p.held_contained_sub_ids == ((70,),)
    assert grid2.get_tile(2, 3).floor_decay_eta_ms == 0
    assert not any(e.slot_index == FLOOR_DECAY_SLOT_INDEX for e in wheel.pop_due(200_000))

    # 3. drop_player_belongings migrates held & mounted sub-contained
    p.mounted_object_id = 50
    p.mounted_contained_ids = (60,)
    p.mounted_contained_etas_ms = (0,)
    p.mounted_contained_sub_ids = ((70,),)
    p.mounted_contained_sub_etas_ms = ((14_000,),)
    drop_player_belongings(
        p,
        grid=grid2,
        timing_wheel=wheel,
        transition_index=t_idx,
        epoch_seconds=60,
        now_ms=10_000,
        changed_tiles_by_chunk=changed,
        world_objects=objs,
    )
    assert p.held_contained_sub_ids == ()
    assert p.mounted_contained_sub_ids == ()
    dropped_tiles = [st for _, _, st in grid2.iter_chunk_tiles((0, 0)) if st.object_id == 50]
    assert len(dropped_tiles) == 2
    assert all(st.contained_sub_ids == ((70,),) for st in dropped_tiles)

    # 4. decay_ops: extra etas doesn't crash strict=True, popping slot pops sub_contained
    objs_dec = {
        **objs,
        51: _obj(51, "Cart2", num_slots=2),
        61: _obj(61, "RottingBasket", num_slots=2, containable=True),
    }
    b_dec = _bundle(
        objs_dec,
        transitions=(
            _rule(-1, 61, 0, 0, auto_decay_seconds=1),
            _rule(-1, 50, 0, 51, auto_decay_seconds=2),
        ),
    )
    t_dec = build_transition_index(b_dec.transitions)
    g_dec = ChunkGrid()
    w_dec = DecayTimingWheel()
    g_dec.set_tile(
        4,
        4,
        TileState(
            object_id=50,
            contained_ids=(61, 60),
            # Deliberately longer etas tuple to test truncation guard
            contained_decay_etas_ms=(1000, 0, 9999),
            contained_sub_ids=((70,), (70, 70)),
            contained_sub_etas_ms=((5000,), (6000, 7000)),
        ),
    )
    w_dec.schedule_tile(4, 4, 61, 1000, slot_index=0)
    evts: list[AuditEventDelta] = []
    process_due_decays(
        timing_wheel=w_dec,
        grid=g_dec,
        transition_index=t_dec,
        world_bundle=b_dec,
        epoch_seconds=60,
        now_ms=2000,
        rng=random.Random(1),  # noqa: S311
        changed_tiles_by_chunk={},
        decay_events=evts,
    )
    st4 = g_dec.get_tile(4, 4)
    assert st4.contained_ids == (60,)
    assert st4.contained_sub_ids == ((70, 70),)

    # Outer container transform preserves contained_sub_ids
    g_dec.set_tile(
        4,
        4,
        TileState(
            object_id=50,
            contained_ids=(60,),
            contained_decay_etas_ms=(0,),
            decay_eta_ms=3000,
            contained_sub_ids=((70, 70),),
            contained_sub_etas_ms=((6000, 7000),),
        ),
    )
    w_dec.schedule_tile(4, 4, 50, 3000, slot_index=-1)
    process_due_decays(
        timing_wheel=w_dec,
        grid=g_dec,
        transition_index=t_dec,
        world_bundle=b_dec,
        epoch_seconds=60,
        now_ms=3500,
        rng=random.Random(1),  # noqa: S311
        changed_tiles_by_chunk={},
        decay_events=evts,
    )
    assert g_dec.get_tile(4, 4).object_id == 51
    assert g_dec.get_tile(4, 4).contained_sub_ids == ((70, 70),)

    # 5. TickEngine._ensure_chunk_loaded restores FLOOR_DECAY_SLOT_INDEX from persisted SQLite
    db = tmp_path / "floor_restore.sqlite"
    fl_bundle = _bundle(
        {19: _obj(19, "Eve", is_person=True), 3290: _obj(3290, "Pine Floor", floor=True)},
        transitions=(_rule(-1, 3290, 0, 0, auto_decay_seconds=10),),
    )
    g_save = ChunkGrid()
    g_save.set_tile(33, 33, TileState(object_id=0, floor_id=3290, floor_decay_eta_ms=55_000))
    w_init = PersistenceWorker(db, flush_interval_sec=5.0)
    w_init.start()
    w_init.enqueue_chunk_snapshot((1, 1), g_save.encode_chunk((1, 1)))
    w_init.shutdown_and_flush()

    worker = PersistenceWorker(db, flush_interval_sec=5.0)
    worker.start()
    try:
        eng = TickEngine(
            world_bundle=fl_bundle,
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: 50.0,
        )
        eng._ensure_chunk_loaded((1, 1), 50_000)  # pyright: ignore[reportPrivateUsage]
        due_fl = eng.timing_wheel.pop_due(60_000)
        assert any(
            e.x == 33 and e.y == 33 and e.slot_index == FLOOR_DECAY_SLOT_INDEX for e in due_fl
        )
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fixes #2, #3, #4: Biome latitude bands, density swap, gridPlacement retries
# ---------------------------------------------------------------------------
def test_r2_fix02_03_04_biome_bands_densities_and_grid_placement_retry() -> None:
    from onelife_server.world.biome_gen import _BiomeConfig  # pyright: ignore[reportPrivateUsage]

    # Fix #3: Desert (5) = 0.12, Jungle (6) = 0.18
    assert _TARGET_BIOME_DENSITY[5] == 0.12
    assert _TARGET_BIOME_DENSITY[6] == 0.18

    # Fix #2: Unconditional band match (including non-special band 3) & no [-400, -382) blind spot
    cfg = _BiomeConfig(  # pyright: ignore[reportPrivateUsage]
        biome_order=(4, 5, 6),
        weight_cdf=(0.33, 0.66, 1.0),
        special_biomes=frozenset({4, 5, 6}),
        temperate_biomes=(0, 1, 2, 3),
        use_content_bands=True,
        band_order=(4, 5, 3, 6),
        band_y_centers=(380.0, 180.0, 0.0, -240.0),
        band_thickness=160.0,
        cdf_by_biome={},
        grid_placements=(),
    )
    # Band 3 (not in special_biomes) must still return 3 unconditionally at y=0 (far from origin)
    assert _tile_biome(200, 0, 42, cfg) == 3
    # Center of desert band (+180) returns 5
    assert _tile_biome(200, 180, 42, cfg) == 5
    # Center of jungle band (-240) returns 6
    assert _tile_biome(200, -240, 42, cfg) == 6
    # [-400, -382) cyclic wrap around +380 (distance 20 <= 80) maps to arctic band 4, not blind spot
    for y in (-399, -395, -390, -385, -383):
        assert _tile_biome(200, y, 42, cfg) == 4

    # Fix #4: gridPlacement retries within gx x gy cell to find matching biome
    iron_vein = _obj(
        555,
        "Iron Vein",
        raw_description="Iron Vein +gridPlacement8x8",
        permanent=True,
        biomes=(1,),
    )
    b = _bundle(
        {555: iron_vein},
        ground_heat={0: 0.0, 1: 0.0, 2: 0.0, 3: 0.0},
    )
    grid = ChunkGrid()
    placed_iron = 0
    for cy in range(-1, 2):
        for cx in range(-1, 2):
            generate_chunk_if_absent(grid, (cx, cy), b, 12345)
            for _, _, st in grid.iter_chunk_tiles((cx, cy)):
                if st.object_id == 555:
                    placed_iron += 1
    assert placed_iron > 0


# ---------------------------------------------------------------------------
# Fix #5: Spawn hazard avoidance (radius 2) + 4000ms hazard immunity
# ---------------------------------------------------------------------------
def test_r2_fix05_spawn_avoids_nearby_hazard_and_grants_4s_immunity(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        418: _obj(418, "Wolf", permanent=True, deadly_distance=1),
    }
    worker = PersistenceWorker(tmp_path / "spawn.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: clk[0],
        )
        # Place a wolf 1 tile away from (0, 0)
        eng.grid.set_tile(1, 0, TileState(object_id=418))
        eve, _ = eng.spawn_player_session(1, "eve1")
        assert eve.hazard_immune_until_ms == 104_000
        # Eve must be relocated outside radius 2 of (1, 0)
        assert max(abs(eve.x - 1), abs(eve.y - 0)) > 2

        # Baby born to mother near a wolf also gets 4s immunity and relocates away from wolf
        eve.age = 22.0
        eve.food = 18
        eve.x, eve.y = 10, 10
        eng.grid.set_tile(11, 10, TileState(object_id=418))
        baby, _ = eng.spawn_player_session(2, "baby1")
        assert baby.mother_entity_id == eve.entity_id
        assert baby.hazard_immune_until_ms == 104_000
        assert max(abs(baby.x - 11), abs(baby.y - 10)) > 2
    finally:
        worker.shutdown_and_flush()
