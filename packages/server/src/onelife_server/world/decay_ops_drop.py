"""World decay drop & slot-timer helpers."""

from __future__ import annotations

from collections import deque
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


def find_drop_tile(
    grid: ChunkGrid,
    cx: int,
    cy: int,
    *,
    is_floor: bool = False,
    max_radius: int = DEFAULT_DROP_SEARCH_RADIUS,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
    tile_filter: Callable[[int, int], bool] | None = None,
    require_reachable: bool = False,
) -> tuple[int, int] | None:
    """Find nearest empty unblocked drop tile, optionally filtered or 4-connected reachable."""
    from onelife_server.world.advanced_ops import GridTileView

    tile_view = GridTileView(grid) if world_objects is not None else None

    def _is_passable(tx: int, ty: int) -> bool:
        cc, _ = world_to_chunk(tx, ty)
        if not grid.has_chunk(cc):
            if ensure_chunk_fn is None:
                return False
            ensure_chunk_fn(cc)
            if not grid.has_chunk(cc):
                return False
        if world_objects is not None and tile_view is not None:
            if is_tile_blocked(tx, ty, tile_view, world_objects):
                return False
        return True

    def _is_empty_target(tx: int, ty: int) -> bool:
        if not _is_passable(tx, ty):
            return False
        tile = grid.get_tile(tx, ty)
        if (tile.floor_id != 0) if is_floor else (tile.object_id != 0):
            return False
        return tile_filter is None or tile_filter(tx, ty)

    if _is_empty_target(cx, cy):
        return (cx, cy)

    if require_reachable and world_objects is not None:
        visited: set[tuple[int, int]] = {(cx, cy)}
        queue: deque[tuple[int, int]] = deque([(cx, cy)])
        while queue:
            qx, qy = queue.popleft()
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = qx + dx, qy + dy
                if (nx, ny) in visited or max(abs(nx - cx), abs(ny - cy)) > max_radius:
                    continue
                visited.add((nx, ny))
                if not _is_passable(nx, ny):
                    continue
                tile = grid.get_tile(nx, ny)
                empty = tile.floor_id == 0 if is_floor else tile.object_id == 0
                if empty and (tile_filter is None or tile_filter(nx, ny)):
                    return (nx, ny)
                queue.append((nx, ny))
        return None

    for r in range(1, max_radius + 1):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if abs(dx) != r and abs(dy) != r:
                    continue
                tx, ty = cx + dx, cy + dy
                if _is_empty_target(tx, ty):
                    return (tx, ty)
    return None


def find_nearest_empty_tile(
    grid: ChunkGrid,
    cx: int,
    cy: int,
    *,
    max_radius: int = DEFAULT_DROP_SEARCH_RADIUS,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
    tile_filter: Callable[[int, int], bool] | None = None,
    require_reachable: bool = False,
) -> tuple[int, int] | None:
    """Return `(cx, cy)` if empty and unblocked, else nearest empty tile in spiral/BFS."""
    return find_drop_tile(
        grid,
        cx,
        cy,
        is_floor=False,
        max_radius=max_radius,
        ensure_chunk_fn=ensure_chunk_fn,
        world_objects=world_objects,
        tile_filter=tile_filter,
        require_reachable=require_reachable,
    )


def find_nearest_empty_floor_tile(
    grid: ChunkGrid,
    cx: int,
    cy: int,
    *,
    max_radius: int = DEFAULT_DROP_SEARCH_RADIUS,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
    tile_filter: Callable[[int, int], bool] | None = None,
    require_reachable: bool = False,
) -> tuple[int, int] | None:
    """Return `(cx, cy)` if `floor_id == 0` and unblocked, else nearest match in spiral/BFS."""
    return find_drop_tile(
        grid,
        cx,
        cy,
        is_floor=True,
        max_radius=max_radius,
        ensure_chunk_fn=ensure_chunk_fn,
        world_objects=world_objects,
        tile_filter=tile_filter,
        require_reachable=require_reachable,
    )


def filter_restretch_sub_slots(
    world_objects: Mapping[int, ServerObjectDef],
    new_slot_obj: ServerObjectDef,
    old_subs: tuple[int, ...],
    old_sub_etas: tuple[int, ...],
    old_slot_stretch: float,
    now_ms: int,
    *,
    outer_stretch: float = 1.0,
    new_outer_stretch: float | None = None,
) -> tuple[tuple[int, ...], tuple[int, ...], list[tuple[int, int]]]:
    """Filter, restretch, or spill L2 sub-items when an L1 container transforms."""
    keep_n = max(0, new_slot_obj.num_slots)
    eff_old_stretch = outer_stretch * old_slot_stretch
    eff_new_outer = outer_stretch if new_outer_stretch is None else new_outer_stretch
    eff_new_stretch = eff_new_outer * new_slot_obj.slot_time_stretch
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
                restretch_eta_on_transform(s_eta, now_ms, eff_old_stretch, eff_new_stretch)
            )
        else:
            spilled.append((s_oid, unstretch_eta_on_remove(s_eta, now_ms, eff_old_stretch)))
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
    tile_filter: Callable[[int, int], bool] | None = None,
    require_reachable: bool = False,
) -> tuple[int, int] | None:
    """Place a dropped item (or floor/container) onto nearest available tile and schedule timers."""
    drop_obj = world_objects.get(oid) if world_objects is not None else None
    is_floor = drop_obj is not None and drop_obj.floor
    spot = find_drop_tile(
        grid,
        cx,
        cy,
        is_floor=is_floor,
        max_radius=max_radius,
        ensure_chunk_fn=ensure_chunk_fn,
        world_objects=world_objects,
        tile_filter=tile_filter,
        require_reachable=require_reachable,
    )
    if spot is None and fallback_to_center:
        expanded_radius = max(max_radius * 2, 16)
        spot = find_drop_tile(
            grid,
            cx,
            cy,
            is_floor=is_floor,
            max_radius=expanded_radius,
            ensure_chunk_fn=ensure_chunk_fn,
            world_objects=world_objects,
            tile_filter=tile_filter,
            require_reachable=require_reachable,
        )
        if (
            spot is None
            and world_objects is not None
            and not require_reachable
            and tile_filter is None
        ):
            spot = find_drop_tile(
                grid,
                cx,
                cy,
                is_floor=is_floor,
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
                if center_empty and (tile_filter is None or tile_filter(cx, cy)):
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
