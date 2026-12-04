"""Regression tests for R3 Track B: world ecology, animal AI, chunk gen & lifecycle fixes."""

from __future__ import annotations

import logging
import random
from pathlib import Path
from typing import Any

import msgspec
from onelife_schema import ServerObjectDef, TileDelta, TransitionRule
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.animal_motion_path import is_cyclic_natural_decay
from onelife_server.world.biome_gen_chunk import generate_chunk_if_absent
from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_tile import process_due_decays
from onelife_server.world.entities import EntityTable
from onelife_server.world.tick_engine_chunks import (
    evict_cold_chunks,
    load_persisted_chunk_if_present,
    seed_chunk_auto_decays,
)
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
# Fix 1 (P1-1): Grizzly Bear (628) + 29 intermediate states (5375..5403) and
# generic wild sub-cycles are recognized as ephemeral without hurting livestock
# ---------------------------------------------------------------------------


def test_r3_fix1_grizzly_bear_intermediate_states_and_subcycles_are_ephemeral() -> None:
    objs: dict[int, ServerObjectDef] = {
        628: _obj(628, "Grizzly Bear", permanent=True),
        631: _obj(631, "Hungry Grizzly Bear", permanent=True),
        700: _obj(700, "Wild Cougar A", permanent=True),
        701: _obj(701, "Wild Cougar B", permanent=True),
        702: _obj(702, "Wild Cougar C", permanent=True),
        710: _obj(710, "Shot Grizzly Bear", permanent=True),
        711: _obj(711, "Domestic Sheep", permanent=True),
        712: _obj(712, "Escaped Horse", permanent=True),
        713: _obj(713, "Pack Mule", permanent=True, num_slots=2),
        714: _obj(714, "Rotten Bear", permanent=True),
        715: _obj(715, "Wild Calf", permanent=True),
    }
    rules: list[TransitionRule] = []
    # 628 -> 5375 -> 5376 -> ... -> 5403 -> 631 -> 631 (30 hops)
    chain = [628, *range(5375, 5404), 631]
    for oid in range(5375, 5404):
        objs[oid] = _obj(oid, f"Grizzly Bear#use{oid - 5374}", permanent=True)
    for idx in range(len(chain) - 1):
        rules.append(_rule(-1, chain[idx], 0, chain[idx + 1], auto_decay_seconds=3, move=3))
    rules.extend(
        [
            _rule(-1, 631, 0, 631, auto_decay_seconds=3, move=1),
            _rule(-1, 700, 0, 701, auto_decay_seconds=4, move=3),
            _rule(-1, 701, 0, 702, auto_decay_seconds=4, move=3),
            _rule(-1, 702, 0, 701, auto_decay_seconds=4, move=3),
            _rule(-1, 710, 0, 631, auto_decay_seconds=3, move=2),
            _rule(-1, 711, 0, 631, auto_decay_seconds=3, move=3),
            _rule(-1, 712, 0, 631, auto_decay_seconds=3, move=3),
            _rule(-1, 713, 0, 631, auto_decay_seconds=3, move=3),
            _rule(-1, 714, 0, 631, auto_decay_seconds=3, move=3),
            _rule(-1, 715, 0, 631, auto_decay_seconds=3, move=3),
        ]
    )
    tidx = build_transition_index(tuple(rules))
    by_t = {r.target: r for r in rules}

    for oid in (628, *range(5375, 5404), 631, 700, 701, 702):
        assert is_cyclic_natural_decay(oid, by_t[oid], tidx, world_objects=objs) is True

    for oid in (710, 711, 712, 713, 714, 715):
        assert is_cyclic_natural_decay(oid, by_t[oid], tidx, world_objects=objs) is False

    # Chunk containing Grizzly Bear 628 and intermediate 5375 has only ephemeral timers -> evictable
    grid = ChunkGrid()
    coord: ChunkCoord = (2, 0)
    grid.ensure_chunk(coord, mark_dirty=False)
    grid.touch_chunk(coord, 1_000)
    grid.set_tile(64, 1, TileState(object_id=628), mark_dirty=False)
    grid.set_tile(65, 1, TileState(object_id=5375), mark_dirty=False)
    wheel = DecayTimingWheel()
    seed_chunk_auto_decays(grid, wheel, tidx, 60, 42, coord, 1_000, world_objects=objs)
    assert wheel.has_timers_in_chunk(coord)
    assert not wheel.has_persistent_timers_in_chunk(coord)

    class _NoopPers:
        def enqueue_chunk_snapshot(self, c: ChunkCoord, raw: bytes) -> None:
            _ = (c, raw)

    pers: Any = _NoopPers()
    evicted = evict_cold_chunks(
        grid=grid,
        entities=EntityTable(),
        timing_wheel=wheel,
        animal_motion=AnimalMotionManager(),
        persistence=pers,
        chunk_idle_unload_ms=1_000,
        now_ms=10_000,
    )
    assert evicted == 1
    assert not grid.has_chunk(coord)


# ---------------------------------------------------------------------------
# Fix 2 (P1-2): Pure wild rabbit hole natural regeneration chains (terminal 173)
# are ephemeral; snared/baited/dug rabbit holes remain persistent
# ---------------------------------------------------------------------------


def test_r3_fix2_wild_rabbit_hole_regeneration_chain_ephemeral_and_intervened_persistent() -> None:
    objs: dict[int, ServerObjectDef] = {
        161: _obj(161, "Rabbit Hole#hiding,single", permanent=True),
        164: _obj(164, "Rabbit Hole#out,single", permanent=True),
        165: _obj(165, "Rabbit Hole#peeking2,single", permanent=True),
        166: _obj(166, "Rabbit Hole#peeking1,single", permanent=True),
        167: _obj(167, "Rabbit Family Hole#hiding", permanent=True),
        168: _obj(168, "Snared Rabbit Hole#peeking2,single", permanent=True),
        169: _obj(169, "Baited Snared Rabbit Hole#peeking1,single", permanent=True),
        173: _obj(173, "Rabbit Family Hole#out", permanent=True),
        174: _obj(174, "Snared Rabbit#alive", permanent=True),
        176: _obj(176, "Snared Rabbit#dead", permanent=True),
        193: _obj(193, "Rabbit Family Hole#peeking1", permanent=True),
        194: _obj(194, "Rabbit Family Hole#peeking2", permanent=True),
        195: _obj(195, "Abandoned Rabbit Hole", permanent=True),
        196: _obj(196, "Rabbit Hole#growing", permanent=True),
        3177: _obj(3177, "Baited Snared Rabbit Hole#hiding", permanent=True),
        4821: _obj(4821, "Dug Rabbit Hole", permanent=True),
    }
    rules = (
        _rule(-1, 195, 0, 196, auto_decay_seconds=60),
        _rule(-1, 196, 0, 161, auto_decay_seconds=60),
        _rule(-1, 161, 0, 166, auto_decay_seconds=5),
        _rule(-1, 166, 0, 165, auto_decay_seconds=5),
        _rule(-1, 165, 0, 164, auto_decay_seconds=5),
        _rule(-1, 164, 0, 173, auto_decay_seconds=600),
        _rule(-1, 167, 0, 193, auto_decay_seconds=5),
        _rule(-1, 193, 0, 194, auto_decay_seconds=5),
        _rule(-1, 194, 0, 173, auto_decay_seconds=5),
        _rule(-1, 3177, 0, 169, auto_decay_seconds=5),
        _rule(-1, 169, 0, 168, auto_decay_seconds=5),
        _rule(-1, 168, 0, 174, auto_decay_seconds=5),
        _rule(-1, 174, 0, 176, auto_decay_seconds=10),
        _rule(-1, 4821, 0, 0, auto_decay_seconds=3),
    )
    tidx = build_transition_index(rules)
    by_t = {r.target: r for r in rules}

    for oid in (195, 196, 161, 166, 165, 164, 167, 193, 194):
        assert is_cyclic_natural_decay(oid, by_t[oid], tidx, world_objects=objs) is True

    for oid in (3177, 169, 168, 174, 4821):
        assert is_cyclic_natural_decay(oid, by_t[oid], tidx, world_objects=objs) is False

    # Wild rabbit hole chunk seeds ephemeral timers without dirtying or blocking eviction
    grid = ChunkGrid()
    coord: ChunkCoord = (3, 0)
    grid.ensure_chunk(coord, mark_dirty=False)
    grid.set_tile(96, 2, TileState(object_id=164), mark_dirty=False)
    wheel = DecayTimingWheel()
    seed_chunk_auto_decays(grid, wheel, tidx, 60, 7, coord, 2_000, world_objects=objs)
    assert grid.get_tile(96, 2).decay_eta_ms > 2_000
    assert not grid.is_dirty(coord)
    assert not wheel.has_persistent_timers_in_chunk(coord)


# ---------------------------------------------------------------------------
# Fix 3 (P2-1): Cold chunk reload staggers expired ephemeral timers with
# deterministic coordinate jitter so animals do not thundering-herd on frame 1
# ---------------------------------------------------------------------------


def test_r3_fix3_cold_chunk_reload_staggers_expired_ephemeral_timers(tmp_path: Path) -> None:
    objs: dict[int, ServerObjectDef] = {
        418: _obj(418, "Wolf", permanent=True),
        575: _obj(575, "Domestic Sheep", permanent=True),
    }
    rules = (
        _rule(-1, 418, 0, 418, auto_decay_seconds=3, move=3),
        _rule(-1, 575, 0, 575, auto_decay_seconds=5, move=3),
    )
    wb = _bundle(objs, rules)
    tidx = build_transition_index(rules)

    coord: ChunkCoord = (1, 1)
    src_grid = ChunkGrid()
    src_grid.ensure_chunk(coord, mark_dirty=True)
    wolf_coords = [(32 + i * 3, 32 + i * 2) for i in range(6)]
    for wx, wy in wolf_coords:
        src_grid.set_tile(wx, wy, TileState(object_id=418, decay_eta_ms=1_000), mark_dirty=True)
    sheep_coord = (35, 40)
    src_grid.set_tile(
        sheep_coord[0],
        sheep_coord[1],
        TileState(object_id=575, decay_eta_ms=1_000),
        mark_dirty=True,
    )
    raw = src_grid.encode_chunk(coord)

    db_path = tmp_path / "stagger.sqlite"
    w_init = PersistenceWorker(db_path, flush_interval_sec=5.0)
    w_init.start()
    w_init.enqueue_chunk_snapshot(coord, raw)
    w_init.shutdown_and_flush()

    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    try:

        def _is_eph(oid: int) -> bool:
            r = next((x for x in rules if x.target == oid), None)
            return r is not None and is_cyclic_natural_decay(oid, r, tidx, world_objects=objs)

        now_ms = 100_000
        grid1 = ChunkGrid()
        wheel1 = DecayTimingWheel()
        loaded = load_persisted_chunk_if_present(
            grid=grid1,
            timing_wheel=wheel1,
            transition_index=tidx,
            world_bundle=wb,
            persistence=worker,
            epoch_seconds=60,
            rng_seed=12345,
            coord=coord,
            now_ms=now_ms,
            is_ephemeral_fn=_is_eph,
            log=logging.getLogger(__name__),
        )
        assert loaded is True
        assert not grid1.is_dirty(coord)

        # Only persistent domestic sheep fires immediately on frame 1; wolves are staggered
        due_now = wheel1.pop_due(now_ms)
        assert len(due_now) == 1
        assert (due_now[0].x, due_now[0].y) == sheep_coord

        wolf_etas_1: list[int] = []
        for wx, wy in wolf_coords:
            eta = grid1.get_tile(wx, wy).decay_eta_ms
            assert now_ms + 3_000 + 1 <= eta <= now_ms + 3_000 + 1_500
            wolf_etas_1.append(eta)
        assert len(set(wolf_etas_1)) >= 2

        # All 6 staggered wolves fire cleanly at their rescheduled ETAs matching grid state
        due_later = wheel1.pop_due(now_ms + 5_000)
        assert len(due_later) == len(wolf_coords)
        for entry in due_later:
            assert grid1.get_tile(entry.x, entry.y).decay_eta_ms == entry.eta_ms

        # Reloading with the same seed yields 100% deterministic ETAs
        grid2 = ChunkGrid()
        wheel2 = DecayTimingWheel()
        load_persisted_chunk_if_present(
            grid=grid2,
            timing_wheel=wheel2,
            transition_index=tidx,
            world_bundle=wb,
            persistence=worker,
            epoch_seconds=60,
            rng_seed=12345,
            coord=coord,
            now_ms=now_ms,
            is_ephemeral_fn=_is_eph,
            log=logging.getLogger(__name__),
        )
        wolf_etas_2 = [grid2.get_tile(wx, wy).decay_eta_ms for wx, wy in wolf_coords]
        assert wolf_etas_2 == wolf_etas_1
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix 4 (P2-2): Reload & cold-restart ephemeral classification checks
# contained_ids and metadata_id consistently with runtime
# ---------------------------------------------------------------------------


def test_r3_fix4_reload_and_rebuild_check_contained_ids_and_metadata_id(tmp_path: Path) -> None:
    objs: dict[int, ServerObjectDef] = {
        418: _obj(418, "Wolf", permanent=True),
        99: _obj(99, "Berry", containable=True),
    }
    rules = (_rule(-1, 418, 0, 418, auto_decay_seconds=3, move=3),)
    wb = _bundle(objs, rules)
    tidx = build_transition_index(rules)

    def _is_eph(oid: int) -> bool:
        return oid == 418

    # 1. rebuild_from_grid (cold restart): plain wolf -> ephemeral; contained/metadata -> persistent
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    grid.ensure_chunk((1, 0), mark_dirty=False)
    grid.ensure_chunk((2, 0), mark_dirty=False)
    grid.set_tile(1, 1, TileState(object_id=418, decay_eta_ms=50_000), mark_dirty=False)
    grid.set_tile(
        33, 1, TileState(object_id=418, contained_ids=(99,), decay_eta_ms=50_000), mark_dirty=False
    )
    grid.set_tile(
        65, 1, TileState(object_id=418, metadata_id=7, decay_eta_ms=50_000), mark_dirty=False
    )
    wheel = DecayTimingWheel()
    wheel.rebuild_from_grid(grid, is_ephemeral_fn=_is_eph)
    assert wheel.has_timers_in_chunk((0, 0))
    assert not wheel.has_persistent_timers_in_chunk((0, 0))
    assert wheel.has_persistent_timers_in_chunk((1, 0))
    assert wheel.has_persistent_timers_in_chunk((2, 0))

    # 2. load_persisted_chunk_if_present (on-demand reload) matches rebuild_from_grid
    db_path = tmp_path / "meta_eph.sqlite"
    w_init = PersistenceWorker(db_path, flush_interval_sec=5.0)
    w_init.start()
    for cc in ((0, 0), (1, 0), (2, 0)):
        w_init.enqueue_chunk_snapshot(cc, grid.encode_chunk(cc))
    w_init.shutdown_and_flush()

    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    try:
        grid_r = ChunkGrid()
        wheel_r = DecayTimingWheel()
        for cc in ((0, 0), (1, 0), (2, 0)):
            assert load_persisted_chunk_if_present(
                grid=grid_r,
                timing_wheel=wheel_r,
                transition_index=tidx,
                world_bundle=wb,
                persistence=worker,
                epoch_seconds=60,
                rng_seed=9,
                coord=cc,
                now_ms=10_000,
                is_ephemeral_fn=_is_eph,
                log=logging.getLogger(__name__),
            )
        assert not wheel_r.has_persistent_timers_in_chunk((0, 0))
        assert wheel_r.has_persistent_timers_in_chunk((1, 0))
        assert wheel_r.has_persistent_timers_in_chunk((2, 0))
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix 5 (P2-3): biome_gen_chunk is 100% deterministic across any 4x4 load order
# ---------------------------------------------------------------------------


def test_r3_fix5_biome_chunk_generation_is_load_order_independent_4x4() -> None:
    objs: dict[int, ServerObjectDef] = {
        10: msgspec.structs.replace(
            _obj(10, "Pine Tree", permanent=True, blocks_walking=True),
            map_chance=0.5,
            biomes=(0, 1, 2, 3, 4, 5, 6),
        ),
        11: msgspec.structs.replace(
            _obj(11, "Wide Boulder", permanent=True, blocks_walking=True),
            map_chance=0.5,
            biomes=(0, 1, 2, 3, 4, 5, 6),
            left_blocking_radius=1,
            right_blocking_radius=1,
        ),
        12: msgspec.structs.replace(
            _obj(12, "Wild Grass", permanent=False, blocks_walking=False),
            map_chance=0.5,
            biomes=(0, 1, 2, 3, 4, 5, 6),
        ),
    }
    wb = _bundle(objs, ())
    coords: list[ChunkCoord] = [(cx, cy) for cy in range(4) for cx in range(4)]

    def _gen_snapshot(order: list[ChunkCoord]) -> dict[tuple[int, int], int]:
        g = ChunkGrid()
        for cc in order:
            generate_chunk_if_absent(g, cc, wb, world_seed=20261204)
        snap: dict[tuple[int, int], int] = {}
        for cc in coords:
            for wx, wy, st in g.iter_chunk_tiles(cc):
                snap[(wx, wy)] = st.object_id
        return snap

    forward = _gen_snapshot(coords)
    reverse = _gen_snapshot(list(reversed(coords)))
    shuffled_coords = list(coords)
    random.Random(99).shuffle(shuffled_coords)  # noqa: S311
    shuffled = _gen_snapshot(shuffled_coords)

    assert forward == reverse == shuffled
    assert any(oid in (10, 11) for oid in forward.values())

    # No two blocking objects are adjacent across any chunk seam
    blocking_ids = {10, 11}
    for cx in range(3):
        seam_left_x = (cx + 1) * CHUNK_SIZE - 1
        seam_right_x = (cx + 1) * CHUNK_SIZE
        for wy in range(4 * CHUNK_SIZE):
            if forward.get((seam_left_x, wy), 0) in blocking_ids:
                assert forward.get((seam_right_x, wy), 0) not in blocking_ids
    for cy in range(3):
        seam_bot_y = (cy + 1) * CHUNK_SIZE - 1
        seam_top_y = (cy + 1) * CHUNK_SIZE
        for wx in range(4 * CHUNK_SIZE):
            if forward.get((wx, seam_bot_y), 0) in blocking_ids:
                assert forward.get((wx, seam_top_y), 0) not in blocking_ids


# ---------------------------------------------------------------------------
# Fix 6 (P2-4): When moved_first=False in process_due_decays, contained slot
# and nested sub-slot timers at the origin tile are preserved/rescheduled
# ---------------------------------------------------------------------------


def test_r3_fix6_moved_first_false_preserves_contained_slot_timers() -> None:
    objs: dict[int, ServerObjectDef] = {
        500: _obj(500, "Escaped Horse Cart", permanent=True, num_slots=2, slot_size=2.0),
        501: _obj(501, "Basket", containable=True, contain_size=1.0, num_slots=2, slot_size=1.0),
        502: _obj(502, "Hot Pie", containable=True, contain_size=1.0),
    }
    rules = (
        _rule(-1, 500, 0, 500, auto_decay_seconds=5, move=3, desired_move_dist=2),
        _rule(-1, 501, 0, 501, auto_decay_seconds=10),
        _rule(-1, 502, 0, 0, auto_decay_seconds=10),
    )
    wb = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    grid.set_tile(
        5,
        5,
        TileState(
            object_id=500,
            decay_eta_ms=10_000,
            contained_ids=(501,),
            contained_decay_etas_ms=(15_000,),
            contained_sub_ids=((502,),),
            contained_sub_etas_ms=((18_000,),),
        ),
        mark_dirty=False,
    )
    wheel = DecayTimingWheel()
    wheel.schedule_tile(5, 5, 500, 10_000, slot_index=-1)
    wheel.schedule_tile(5, 5, 501, 15_000, slot_index=0)
    sub_slot = encode_sub_slot_index(0, 0)
    wheel.schedule_tile(5, 5, 502, 18_000, slot_index=sub_slot)

    class _BlockedFirstStepMotion(AnimalMotionManager):
        def start_motion(self, **kwargs: Any) -> bool:
            _ = kwargs
            return False

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=60,
        now_ms=10_000,
        rng=random.Random(1),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=events,
        entities=EntityTable(),
        animal_motion=_BlockedFirstStepMotion(),
    )

    # Cart stayed at (5, 5) and both L1 slot & L2 sub-slot timers remain scheduled
    assert grid.get_tile(5, 5).object_id == 500
    due_15 = wheel.pop_due(15_000)
    assert [(e.x, e.y, e.slot_index, e.expected_object_id) for e in due_15] == [(5, 5, 0, 501)]
    due_18 = wheel.pop_due(18_000)
    assert [(e.x, e.y, e.slot_index, e.expected_object_id) for e in due_18] == [
        (5, 5, sub_slot, 502)
    ]
