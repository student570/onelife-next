"""Chunk initialization, persistence loading, auto-decay seeding, AOI, and cold eviction."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from onelife_schema import ServerObjectDef, ServerWorldBundle

from onelife_server.core.transition_engine import TransitionIndex, lookup_auto_decay
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.animal_motion import AnimalMotionManager, is_cyclic_natural_decay
from onelife_server.world.biome_gen import (
    derive_biome_quads_from_grid,
    generate_chunk_if_absent,
    get_chunk_biome_grid,
)
from onelife_server.world.chunk_grid import (
    CHUNK_SIZE,
    ChunkCoord,
    ChunkCorruptError,
    ChunkGrid,
    TileState,
)
from onelife_server.world.decay_ops import FLOOR_DECAY_SLOT_INDEX
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import (
    DecayTimingWheel,
    compute_decay_duration_ms,
    encode_sub_slot_index,
)

DEFAULT_CHUNK_IDLE_UNLOAD_MS: int = 300_000
CHUNK_UNLOAD_CHECK_INTERVAL_TICKS: int = 40
CHUNK_EVICT_BASE_MAX: int = 4
CHUNK_EVICT_SOFT_WATERMARK: int = 64
CHUNK_EVICT_PRESSURE_MAX: int = 12


def ensure_chunk_biomes(
    grid: ChunkGrid,
    world_bundle: ServerWorldBundle,
    rng_seed: int,
    coord: ChunkCoord,
) -> None:
    if not grid.has_biome_grid(coord):
        bgrid = get_chunk_biome_grid(coord, world_bundle, rng_seed)
        grid.set_chunk_biome_grid(coord, bgrid)
        if not grid.get_chunk_biome_quads(coord):
            grid.set_chunk_biome_quads(coord, derive_biome_quads_from_grid(bgrid))
    elif not grid.get_chunk_biome_quads(coord):
        bgrid = grid.get_chunk_biome_grid(coord)
        grid.set_chunk_biome_quads(coord, derive_biome_quads_from_grid(bgrid))


def seed_chunk_auto_decays(
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    epoch_seconds: int,
    rng_seed: int,
    coord: ChunkCoord,
    now_ms: int,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
) -> None:
    """Register jittered ephemeral auto-decay timers for spawned animals & rabbit holes."""
    for wx, wy, st in grid.iter_chunk_tiles(coord):
        if st.object_id <= 0 or st.decay_eta_ms > 0 or st.contained_ids or st.metadata_id > 0:
            continue
        rule = lookup_auto_decay(transition_index, st.object_id)
        if rule is None or not is_cyclic_natural_decay(
            st.object_id, rule, transition_index, world_objects=world_objects
        ):
            continue
        dur_ms = compute_decay_duration_ms(rule, epoch_seconds=epoch_seconds)
        if dur_ms <= 0:
            continue
        h = (
            (rng_seed & 0xFFFFFFFF)
            ^ ((wx * 0x9E3779B1) & 0xFFFFFFFF)
            ^ ((wy * 0x85EBCA77) & 0xFFFFFFFF)
            ^ (st.object_id * 0xC2B2AE3D)
        ) & 0xFFFFFFFF
        jitter_ms = max(100, (h % dur_ms) + 1)
        eta_ms = now_ms + jitter_ms
        grid.set_tile(
            wx,
            wy,
            TileState(
                object_id=st.object_id,
                contained_ids=st.contained_ids,
                metadata_id=st.metadata_id,
                decay_eta_ms=eta_ms,
                decay_time_stretch=st.decay_time_stretch,
                contained_decay_etas_ms=st.contained_decay_etas_ms,
                floor_id=st.floor_id,
                contained_sub_ids=st.contained_sub_ids,
                contained_sub_etas_ms=st.contained_sub_etas_ms,
                floor_decay_eta_ms=st.floor_decay_eta_ms,
            ),
            mark_dirty=False,
        )
        timing_wheel.schedule_tile(
            wx,
            wy,
            st.object_id,
            eta_ms,
            slot_index=-1,
            time_stretch=st.decay_time_stretch,
            ephemeral=True,
        )


def _schedule_missing_floor_decay(
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    epoch_seconds: int,
    wx: int,
    wy: int,
    st: TileState,
    now_ms: int,
) -> int:
    floor_eta = st.floor_decay_eta_ms
    if floor_eta <= 0:
        fl_rule = lookup_auto_decay(transition_index, st.floor_id)
        if fl_rule is not None:
            fl_dur = compute_decay_duration_ms(fl_rule, epoch_seconds=epoch_seconds)
            if fl_dur > 0:
                floor_eta = now_ms + fl_dur
                grid.set_tile(
                    wx,
                    wy,
                    TileState(
                        object_id=st.object_id,
                        contained_ids=st.contained_ids,
                        metadata_id=st.metadata_id,
                        decay_eta_ms=st.decay_eta_ms,
                        decay_time_stretch=st.decay_time_stretch,
                        contained_decay_etas_ms=st.contained_decay_etas_ms,
                        floor_id=st.floor_id,
                        contained_sub_ids=st.contained_sub_ids,
                        contained_sub_etas_ms=st.contained_sub_etas_ms,
                        floor_decay_eta_ms=floor_eta,
                    ),
                    mark_dirty=False,
                )
    if floor_eta > 0:
        timing_wheel.schedule_tile(
            wx, wy, st.floor_id, floor_eta, slot_index=FLOOR_DECAY_SLOT_INDEX
        )
    return floor_eta


def restore_initial_chunks(
    *,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    rng_seed: int,
    persisted_chunks: dict[ChunkCoord, bytes] | None,
    starter_items: tuple[tuple[int, int, int], ...],
    init_now_ms: int,
    is_ephemeral_fn: Callable[[int], bool],
    schedule_tile_fn: Callable[[int, int, int, int], int],
    flush_dirty_fn: Callable[[], None],
    log: Any,
) -> None:
    if persisted_chunks:
        for coord, raw in persisted_chunks.items():
            try:
                grid.restore_chunk_snapshot(coord, raw)
            except ChunkCorruptError as exc:
                log.warning("corrupt_persisted_chunk_skipped", coord=coord, error=str(exc))
                continue
            ensure_chunk_biomes(grid, world_bundle, rng_seed, coord)
            grid.touch_chunk(coord, init_now_ms)
        timing_wheel.rebuild_from_grid(grid, is_ephemeral_fn=is_ephemeral_fn)
        for coord in grid.loaded_chunk_coords():
            for wx, wy, st in grid.iter_chunk_tiles(coord):
                if st.floor_id > 0 and st.floor_decay_eta_ms <= 0:
                    _schedule_missing_floor_decay(
                        grid,
                        timing_wheel,
                        transition_index,
                        epoch_seconds,
                        wx,
                        wy,
                        st,
                        init_now_ms,
                    )
            seed_chunk_auto_decays(
                grid,
                timing_wheel,
                transition_index,
                epoch_seconds,
                rng_seed,
                coord,
                init_now_ms,
                world_objects=world_bundle.objects,
            )
    else:
        generate_chunk_if_absent(grid, (0, 0), world_bundle, rng_seed)
        grid.touch_chunk((0, 0), init_now_ms)
        seed_chunk_auto_decays(
            grid,
            timing_wheel,
            transition_index,
            epoch_seconds,
            rng_seed,
            (0, 0),
            init_now_ms,
            world_objects=world_bundle.objects,
        )
        for sx, sy, oid in starter_items:
            if oid in world_bundle.objects:
                schedule_tile_fn(sx, sy, oid, init_now_ms)
        flush_dirty_fn()


def load_persisted_chunk_if_present(
    *,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    persistence: PersistenceWorker,
    epoch_seconds: int,
    rng_seed: int,
    coord: ChunkCoord,
    now_ms: int,
    is_ephemeral_fn: Callable[[int], bool],
    log: Any,
) -> bool:
    """Attach chunk if already in memory or persisted on disk; never generate fresh chunks."""
    if grid.has_chunk(coord):
        ensure_chunk_biomes(grid, world_bundle, rng_seed, coord)
        grid.touch_chunk(coord, now_ms)
        return True
    raw = persistence.load_chunk_on_demand(coord)
    if raw is None:
        return False
    try:
        grid.restore_chunk_snapshot(coord, raw)
    except ChunkCorruptError as exc:
        log.warning("corrupt_on_demand_chunk_regenerated", coord=coord, error=str(exc))
        return False
    ensure_chunk_biomes(grid, world_bundle, rng_seed, coord)
    grid.touch_chunk(coord, now_ms)
    cx, cy = coord
    base_x, base_y = cx * CHUNK_SIZE, cy * CHUNK_SIZE
    for lx in range(CHUNK_SIZE):
        for ly in range(CHUNK_SIZE):
            wx, wy = base_x + lx, base_y + ly
            st = grid.get_tile(wx, wy)
            if st.object_id > 0 and st.decay_eta_ms > 0:
                is_ephemeral = (
                    not st.contained_ids
                    and st.metadata_id == 0
                    and bool(is_ephemeral_fn(st.object_id))
                )
                eta_ms = st.decay_eta_ms
                if is_ephemeral and eta_ms <= now_ms:
                    rule = lookup_auto_decay(transition_index, st.object_id)
                    delay_ms = (
                        compute_decay_duration_ms(
                            rule,
                            epoch_seconds=epoch_seconds,
                            time_stretch=st.decay_time_stretch,
                        )
                        if rule is not None
                        else 0
                    )
                    h = (
                        (rng_seed & 0xFFFFFFFF)
                        ^ ((wx * 0x9E3779B1) & 0xFFFFFFFF)
                        ^ ((wy * 0x85EBCA77) & 0xFFFFFFFF)
                        ^ (st.object_id * 0xC2B2AE3D)
                    ) & 0xFFFFFFFF
                    jitter_ms = (h % 1500) + 1
                    eta_ms = now_ms + delay_ms + jitter_ms
                    grid.set_tile(
                        wx,
                        wy,
                        TileState(
                            object_id=st.object_id,
                            contained_ids=st.contained_ids,
                            metadata_id=st.metadata_id,
                            decay_eta_ms=eta_ms,
                            decay_time_stretch=st.decay_time_stretch,
                            contained_decay_etas_ms=st.contained_decay_etas_ms,
                            floor_id=st.floor_id,
                            contained_sub_ids=st.contained_sub_ids,
                            contained_sub_etas_ms=st.contained_sub_etas_ms,
                            floor_decay_eta_ms=st.floor_decay_eta_ms,
                        ),
                        mark_dirty=False,
                    )
                timing_wheel.schedule_tile(
                    wx,
                    wy,
                    st.object_id,
                    eta_ms,
                    slot_index=-1,
                    time_stretch=st.decay_time_stretch,
                    ephemeral=is_ephemeral,
                )
            for idx, (cid, ceta) in enumerate(
                zip(st.contained_ids, st.contained_decay_etas_ms, strict=False)
            ):
                if cid > 0 and ceta > 0:
                    timing_wheel.schedule_tile(wx, wy, cid, ceta, slot_index=idx)
            for p_idx, (sub_ids, sub_etas) in enumerate(
                zip(st.contained_sub_ids, st.contained_sub_etas_ms, strict=False)
            ):
                for s_idx, (sub_oid, sub_eta) in enumerate(zip(sub_ids, sub_etas, strict=False)):
                    if sub_oid > 0 and sub_eta > 0:
                        timing_wheel.schedule_tile(
                            wx,
                            wy,
                            sub_oid,
                            sub_eta,
                            slot_index=encode_sub_slot_index(p_idx, s_idx),
                        )
            if st.floor_id > 0:
                _schedule_missing_floor_decay(
                    grid, timing_wheel, transition_index, epoch_seconds, wx, wy, st, now_ms
                )
    seed_chunk_auto_decays(
        grid,
        timing_wheel,
        transition_index,
        epoch_seconds,
        rng_seed,
        coord,
        now_ms,
        world_objects=world_bundle.objects,
    )
    return True


def prepare_login_aoi(
    x: int,
    y: int,
    now_ms: int,
    *,
    ensure_chunk_fn: Callable[[ChunkCoord, int], None],
    load_persisted_fn: Callable[[ChunkCoord, int], bool],
) -> set[ChunkCoord]:
    """Synchronously ensure only the center chunk; attach already-loaded/persisted neighbors."""
    center_cc: ChunkCoord = (x // CHUNK_SIZE, y // CHUNK_SIZE)
    ensure_chunk_fn(center_cc, now_ms)
    ready_aoi: set[ChunkCoord] = {center_cc}
    for coord in sorted(ChunkGrid.iter_aoi_coords(x, y)):
        if coord == center_cc:
            continue
        if load_persisted_fn(coord, now_ms):
            ready_aoi.add(coord)
    return ready_aoi


def evict_cold_chunks(
    *,
    grid: ChunkGrid,
    entities: EntityTable,
    timing_wheel: DecayTimingWheel,
    animal_motion: AnimalMotionManager,
    persistence: PersistenceWorker,
    chunk_idle_unload_ms: int,
    now_ms: int,
    max_evict: int | None = None,
) -> int:
    if chunk_idle_unload_ms <= 0:
        return 0
    loaded_coords = grid.loaded_chunk_coords()
    if max_evict is None:
        effective_max_evict = (
            CHUNK_EVICT_PRESSURE_MAX
            if len(loaded_coords) > CHUNK_EVICT_SOFT_WATERMARK
            else CHUNK_EVICT_BASE_MAX
        )
    else:
        effective_max_evict = max_evict
    if effective_max_evict <= 0:
        return 0
    active_chunks: set[ChunkCoord] = set()
    for ent in entities.all_entities():
        active_chunks.update(ChunkGrid.iter_aoi_coords(ent.x, ent.y))
    for coord in active_chunks:
        if grid.has_chunk(coord):
            grid.touch_chunk(coord, now_ms)
    motion_protected_chunks: set[ChunkCoord] = set()
    for cx, cy in animal_motion.active_task_chunks():
        for dcx in (-1, 0, 1):
            for dcy in (-1, 0, 1):
                motion_protected_chunks.add((cx + dcx, cy + dcy))
    evicted = 0
    for coord in loaded_coords:
        if evicted >= effective_max_evict:
            break
        if coord in active_chunks or coord in motion_protected_chunks:
            continue
        if timing_wheel.has_persistent_timers_in_chunk(coord):
            continue
        last_ms = grid.chunk_last_access_ms(coord)
        if last_ms <= 0:
            grid.touch_chunk(coord, now_ms)
            continue
        if (now_ms - last_ms) >= chunk_idle_unload_ms:
            is_deferred_dirty = animal_motion.is_deferred_dirty_chunk(coord)
            if grid.is_dirty(coord) or is_deferred_dirty:
                raw = grid.encode_chunk(coord)
                persistence.enqueue_chunk_snapshot(coord, raw)
                grid.clear_dirty((coord,))
            if is_deferred_dirty:
                animal_motion.pop_deferred_dirty_chunk(coord)
            animal_motion.cancel_chunk(coord)
            timing_wheel.cancel_chunk_timers(coord)
            grid.unload_chunk(coord)
            evicted += 1
    return evicted


def schedule_tile_with_decay_impl(
    *,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    epoch_seconds: int,
    x: int,
    y: int,
    object_id: int,
    base_ms: int,
    time_stretch: float = 1.0,
    preserve_metadata: bool = False,
    ephemeral_if_cyclic: bool = False,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
) -> int:
    """Place an object and schedule its auto-decay timer if applicable; returns eta_ms."""
    existing_tile = grid.get_tile(x, y)
    if object_id == 0:
        next_meta = 0
    elif preserve_metadata or existing_tile.object_id == object_id:
        next_meta = existing_tile.metadata_id
    else:
        next_meta = 0
    rule = lookup_auto_decay(transition_index, object_id)
    eta_ms = 0
    is_ephemeral = False
    if rule is not None:
        dur_ms = compute_decay_duration_ms(
            rule, epoch_seconds=epoch_seconds, time_stretch=time_stretch
        )
        if dur_ms > 0:
            eta_ms = base_ms + dur_ms
            if ephemeral_if_cyclic and next_meta == 0:
                is_ephemeral = is_cyclic_natural_decay(
                    object_id, rule, transition_index, world_objects=world_objects
                )
    grid.set_tile(
        x,
        y,
        TileState(
            object_id=object_id,
            metadata_id=next_meta,
            decay_eta_ms=eta_ms,
            decay_time_stretch=time_stretch,
            floor_id=existing_tile.floor_id,
            floor_decay_eta_ms=existing_tile.floor_decay_eta_ms,
        ),
    )
    timing_wheel.cancel_all_slots(x, y)
    if eta_ms > 0:
        timing_wheel.schedule_tile(
            x,
            y,
            object_id,
            eta_ms,
            slot_index=-1,
            time_stretch=time_stretch,
            ephemeral=is_ephemeral,
        )
    else:
        timing_wheel.cancel_tile(x, y, slot_index=-1)
    return eta_ms
