"""World decay drop & slot-timer helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from onelife_schema import ServerObjectDef, TileDelta

from onelife_server.core.containers import (
    restretch_eta_on_transform,
    unstretch_eta_on_remove,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.transition_engine import TransitionIndex, lookup_auto_decay
from onelife_server.observability.logging import get_logger
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.timing_wheel import (
    DecayTimingWheel,
    compute_decay_duration_ms,
    encode_sub_slot_index,
)

DEFAULT_MAX_DECAYS_PER_TICK: int = 2048
DEFAULT_DROP_SEARCH_RADIUS: int = 8
FLOOR_DECAY_SLOT_INDEX: int = -2

_log = get_logger("decay_ops_drop")


def find_nearest_empty_tile(
    grid: ChunkGrid,
    cx: int,
    cy: int,
    *,
    max_radius: int = DEFAULT_DROP_SEARCH_RADIUS,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
) -> tuple[int, int] | None:
    """Return `(cx, cy)` if empty and unblocked, else nearest empty tile in Chebyshev spiral."""
    from onelife_server.world.advanced_ops import GridTileView

    tile_view = GridTileView(grid) if world_objects is not None else None

    def _check(tx: int, ty: int) -> bool:
        cc, _ = world_to_chunk(tx, ty)
        if not grid.has_chunk(cc):
            if ensure_chunk_fn is None:
                return False
            ensure_chunk_fn(cc)
            if not grid.has_chunk(cc):
                return False
        if grid.get_tile(tx, ty).object_id != 0:
            return False
        if world_objects is not None and tile_view is not None:
            if is_tile_blocked(tx, ty, tile_view, world_objects):
                return False
        return True

    if _check(cx, cy):
        return (cx, cy)
    for r in range(1, max_radius + 1):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if abs(dx) != r and abs(dy) != r:
                    continue
                tx, ty = cx + dx, cy + dy
                if _check(tx, ty):
                    return (tx, ty)
    return None


def find_nearest_empty_floor_tile(
    grid: ChunkGrid,
    cx: int,
    cy: int,
    *,
    max_radius: int = DEFAULT_DROP_SEARCH_RADIUS,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
) -> tuple[int, int] | None:
    """Return `(cx, cy)` if `floor_id == 0` and unblocked, else nearest match in spiral."""
    from onelife_server.world.advanced_ops import GridTileView

    tile_view = GridTileView(grid) if world_objects is not None else None

    def _check(tx: int, ty: int) -> bool:
        cc, _ = world_to_chunk(tx, ty)
        if not grid.has_chunk(cc):
            if ensure_chunk_fn is None:
                return False
            ensure_chunk_fn(cc)
            if not grid.has_chunk(cc):
                return False
        if grid.get_tile(tx, ty).floor_id != 0:
            return False
        if world_objects is not None and tile_view is not None:
            if is_tile_blocked(tx, ty, tile_view, world_objects):
                return False
        return True

    if _check(cx, cy):
        return (cx, cy)
    for r in range(1, max_radius + 1):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if abs(dx) != r and abs(dy) != r:
                    continue
                tx, ty = cx + dx, cy + dy
                if _check(tx, ty):
                    return (tx, ty)
    return None


def filter_restretch_sub_slots(
    world_objects: Mapping[int, ServerObjectDef],
    new_slot_obj: ServerObjectDef,
    old_subs: tuple[int, ...],
    old_sub_etas: tuple[int, ...],
    old_slot_stretch: float,
    now_ms: int,
) -> tuple[tuple[int, ...], tuple[int, ...], list[tuple[int, int]]]:
    """Filter, restretch, or spill L2 sub-items when an L1 container transforms."""
    keep_n = max(0, new_slot_obj.num_slots)
    new_stretch = new_slot_obj.slot_time_stretch
    kept_ids: list[int] = []
    kept_etas: list[int] = []
    spilled: list[tuple[int, int]] = []
    for s_idx, s_oid in enumerate(old_subs):
        if s_oid <= 0:
            continue
        s_eta = old_sub_etas[s_idx] if s_idx < len(old_sub_etas) else 0
        s_obj = world_objects.get(s_oid)
        fits = s_obj is None or (
            s_obj.containable
            and not s_obj.permanent
            and s_obj.contain_size <= new_slot_obj.slot_size
        )
        if len(kept_ids) < keep_n and fits:
            kept_ids.append(s_oid)
            kept_etas.append(
                restretch_eta_on_transform(s_eta, now_ms, old_slot_stretch, new_stretch)
            )
        else:
            spilled.append((s_oid, unstretch_eta_on_remove(s_eta, now_ms, old_slot_stretch)))
    return tuple(kept_ids), tuple(kept_etas), spilled


def drop_item_to_world(
    *,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    epoch_seconds: int,
    cx: int,
    cy: int,
    oid: int,
    eta_ms: int,
    contained_ids: tuple[int, ...] = (),
    contained_etas_ms: tuple[int, ...] = (),
    contained_sub_ids: tuple[tuple[int, ...], ...] = (),
    contained_sub_etas_ms: tuple[tuple[int, ...], ...] = (),
    metadata_id: int = 0,
    decay_time_stretch: float = 1.0,
    max_radius: int = DEFAULT_DROP_SEARCH_RADIUS,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
    now_ms: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    fallback_to_center: bool = False,
) -> tuple[int, int] | None:
    """Place a dropped item (or floor/container) onto nearest available tile and schedule timers."""
    drop_obj = world_objects.get(oid) if world_objects is not None else None
    is_floor = drop_obj is not None and drop_obj.floor
    finder = find_nearest_empty_floor_tile if is_floor else find_nearest_empty_tile
    spot = finder(
        grid,
        cx,
        cy,
        max_radius=max_radius,
        ensure_chunk_fn=ensure_chunk_fn,
        world_objects=world_objects,
    )
    if spot is None and fallback_to_center:
        expanded_radius = max(max_radius * 2, 16)
        spot = finder(
            grid,
            cx,
            cy,
            max_radius=expanded_radius,
            ensure_chunk_fn=ensure_chunk_fn,
            world_objects=world_objects,
        )
        if spot is None and world_objects is not None:
            spot = finder(
                grid,
                cx,
                cy,
                max_radius=expanded_radius,
                ensure_chunk_fn=ensure_chunk_fn,
                world_objects=None,
            )
        if spot is None:
            cc_center, _ = world_to_chunk(cx, cy)
            if not grid.has_chunk(cc_center) and ensure_chunk_fn is not None:
                ensure_chunk_fn(cc_center)
            if grid.has_chunk(cc_center):
                center_tile = grid.get_tile(cx, cy)
                center_empty = center_tile.floor_id == 0 if is_floor else center_tile.object_id == 0
                if center_empty:
                    spot = (cx, cy)
            if spot is None:
                _log.warning(
                    "drop_item_to_world_center_occupied",
                    cx=cx,
                    cy=cy,
                    oid=oid,
                    is_floor=is_floor,
                )
    if spot is None:
        return None
    dx, dy = spot
    existing = grid.get_tile(dx, dy)
    resolved_eta = eta_ms
    if resolved_eta <= 0:
        rule = lookup_auto_decay(transition_index, oid)
        if rule is not None:
            dur = compute_decay_duration_ms(
                rule, epoch_seconds=epoch_seconds, time_stretch=decay_time_stretch
            )
            if dur > 0:
                resolved_eta = now_ms + dur
    c_coord, _ = world_to_chunk(dx, dy)
    if is_floor:
        resolved_meta = metadata_id if metadata_id > 0 else existing.metadata_id
        grid.set_tile(
            dx,
            dy,
            TileState(
                object_id=existing.object_id,
                contained_ids=existing.contained_ids,
                metadata_id=resolved_meta,
                decay_eta_ms=existing.decay_eta_ms,
                decay_time_stretch=existing.decay_time_stretch,
                contained_decay_etas_ms=existing.contained_decay_etas_ms,
                floor_id=oid,
                contained_sub_ids=existing.contained_sub_ids,
                contained_sub_etas_ms=existing.contained_sub_etas_ms,
                floor_decay_eta_ms=resolved_eta,
            ),
        )
        if resolved_eta > 0:
            timing_wheel.schedule_tile(dx, dy, oid, resolved_eta, slot_index=FLOOR_DECAY_SLOT_INDEX)
        else:
            timing_wheel.cancel_tile(dx, dy, slot_index=FLOOR_DECAY_SLOT_INDEX)
        changed_tiles_by_chunk.setdefault(c_coord, []).append(
            TileDelta(
                x=dx,
                y=dy,
                object_id=existing.object_id,
                contained_ids=existing.contained_ids,
                metadata_id=resolved_meta,
                floor_id=oid,
                contained_sub_ids=existing.contained_sub_ids,
            )
        )
        return (dx, dy)
    obj_meta = metadata_id if metadata_id > 0 else 0
    eff_sub_ids = contained_sub_ids if contained_ids and any(contained_sub_ids) else ()
    eff_sub_etas = contained_sub_etas_ms if eff_sub_ids else ()
    grid.set_tile(
        dx,
        dy,
        TileState(
            object_id=oid,
            contained_ids=contained_ids,
            metadata_id=obj_meta,
            decay_eta_ms=resolved_eta,
            decay_time_stretch=decay_time_stretch,
            contained_decay_etas_ms=contained_etas_ms,
            floor_id=existing.floor_id,
            contained_sub_ids=eff_sub_ids,
            contained_sub_etas_ms=eff_sub_etas,
            floor_decay_eta_ms=existing.floor_decay_eta_ms,
        ),
    )
    if resolved_eta > 0:
        timing_wheel.schedule_tile(
            dx, dy, oid, resolved_eta, slot_index=-1, time_stretch=decay_time_stretch
        )
    else:
        timing_wheel.cancel_tile(dx, dy, slot_index=-1)
    timing_wheel.cancel_all_slots(dx, dy)
    schedule_tile_slot_timers(
        timing_wheel, dx, dy, contained_ids, contained_etas_ms, eff_sub_ids, eff_sub_etas
    )
    changed_tiles_by_chunk.setdefault(c_coord, []).append(
        TileDelta(
            x=dx,
            y=dy,
            object_id=oid,
            contained_ids=contained_ids,
            metadata_id=obj_meta,
            floor_id=existing.floor_id,
            contained_sub_ids=eff_sub_ids,
        )
    )
    return (dx, dy)


def schedule_tile_slot_timers(
    timing_wheel: DecayTimingWheel,
    x: int,
    y: int,
    contained_ids: tuple[int, ...],
    contained_etas_ms: tuple[int, ...],
    contained_sub_ids: tuple[tuple[int, ...], ...] = (),
    contained_sub_etas_ms: tuple[tuple[int, ...], ...] = (),
) -> None:
    """Schedule both level-1 and level-2 contained-slot decay timers at `(x, y)`."""
    for idx, (c_oid, c_eta) in enumerate(zip(contained_ids, contained_etas_ms, strict=False)):
        if c_oid > 0 and c_eta > 0:
            timing_wheel.schedule_tile(x, y, c_oid, c_eta, slot_index=idx)
    for p_idx, (s_ids, s_etas) in enumerate(
        zip(contained_sub_ids, contained_sub_etas_ms, strict=False)
    ):
        for s_idx, (s_oid, s_eta) in enumerate(zip(s_ids, s_etas, strict=False)):
            if s_oid > 0 and s_eta > 0:
                timing_wheel.schedule_tile(
                    x, y, s_oid, s_eta, slot_index=encode_sub_slot_index(p_idx, s_idx)
                )


def normalize_sub_tuples(
    sub_ids: list[tuple[int, ...]] | tuple[tuple[int, ...], ...],
    sub_etas: list[tuple[int, ...]] | tuple[tuple[int, ...], ...],
) -> tuple[tuple[tuple[int, ...], ...], tuple[tuple[int, ...], ...]]:
    if not sub_ids or not any(sub_ids):
        return (), ()
    t_ids = tuple(sub_ids)
    t_etas = tuple(sub_etas[: len(t_ids)])
    if len(t_etas) < len(t_ids):
        t_etas = t_etas + ((),) * (len(t_ids) - len(t_etas))
    return t_ids, t_etas
