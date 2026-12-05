"""Spawn-safety and Eve relocation helpers with persisted-only neighbor checks."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping

from onelife_schema import ServerObjectDef

from onelife_server.core.movement import is_tile_blocked
from onelife_server.world.advanced_ops import GridTileView, is_environmental_hazard
from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkCoord, ChunkGrid
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.lineage import EVE_SPIRAL_STEP_TILES
from onelife_server.world.property_ops import PropertyManager

EVE_LINEAR_FALLBACK_STEP_TILES: int = 16
EVE_LINEAR_FALLBACK_MAX_STEPS: int = 64


def has_hazard_within_radius_grid(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    cx: int,
    cy: int,
    *,
    radius: int = 2,
) -> bool:
    """Return True if any environmental hazard exists within Chebyshev radius of (cx, cy)."""
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            t = grid.get_tile(cx + dx, cy + dy)
            if t.object_id > 0 and is_environmental_hazard(world_objects.get(t.object_id)):
                return True
    return False


def load_persisted_chunks_in_radius(
    grid: ChunkGrid,
    load_persisted_fn: Callable[[ChunkCoord], bool],
    tx: int,
    ty: int,
    radius: int,
) -> None:
    """Load only persisted chunks intersecting the square radius around (tx, ty)."""
    min_cx = (tx - radius) // CHUNK_SIZE
    max_cx = (tx + radius) // CHUNK_SIZE
    min_cy = (ty - radius) // CHUNK_SIZE
    max_cy = (ty + radius) // CHUNK_SIZE
    for cy in range(min_cy, max_cy + 1):
        for cx in range(min_cx, max_cx + 1):
            cc = (cx, cy)
            if not grid.has_chunk(cc):
                load_persisted_fn(cc)


def load_persisted_chunk_neighbors(
    grid: ChunkGrid,
    load_persisted_fn: Callable[[ChunkCoord], bool],
    tx: int,
    ty: int,
    *,
    chunk_radius: int = 1,
) -> None:
    """Load only already-persisted neighbor chunks around (tx, ty) without generating wilderness."""
    base_cx = tx // CHUNK_SIZE
    base_cy = ty // CHUNK_SIZE
    for dcy in range(-chunk_radius, chunk_radius + 1):
        for dcx in range(-chunk_radius, chunk_radius + 1):
            cc = (base_cx + dcx, base_cy + dcy)
            if not grid.has_chunk(cc):
                load_persisted_fn(cc)


def is_eve_tile_safe(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    property_manager: PropertyManager,
    tx: int,
    ty: int,
    now_ms: int,
    ent: PlayerEntity,
    *,
    ensure_chunk_fn: Callable[[ChunkCoord], None],
    load_persisted_fn: Callable[[ChunkCoord], bool],
) -> bool:
    """Verify an Eve spawn tile is empty, unblocked, hazard-free, outdoors, and not locked property.

    Uses ``load_persisted_fn`` for cross-chunk indoors, hazard, and property boundary checks so
    cold-restarted persisted structures are recognized without synchronously generating new
    wilderness chunks.
    """
    cc = (tx // CHUNK_SIZE, ty // CHUNK_SIZE)
    if not grid.has_chunk(cc):
        ensure_chunk_fn(cc)

    def _load_persisted_only(ncc: ChunkCoord) -> None:
        if not grid.has_chunk(ncc):
            load_persisted_fn(ncc)

    load_persisted_chunks_in_radius(grid, load_persisted_fn, tx, ty, radius=2)
    if (
        grid.get_tile(tx, ty).object_id != 0
        or is_tile_blocked(tx, ty, GridTileView(grid), world_objects)
        or has_hazard_within_radius_grid(grid, world_objects, tx, ty, radius=2)
    ):
        return False
    if compute_indoors_status(grid, world_objects, tx, ty, ensure_chunk_fn=_load_persisted_only)[0]:
        return False
    load_persisted_chunk_neighbors(grid, load_persisted_fn, tx, ty, chunk_radius=1)
    encl = property_manager.find_enclosing_record(tx, ty, grid, world_objects, now_ms=now_ms)
    return encl is None or property_manager.is_authorized(encl, ent)


def find_reachable_safe_birth_tile_grid(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    cx: int,
    cy: int,
    *,
    ensure_chunk_fn: Callable[[ChunkCoord], None],
    max_radius: int = 8,
) -> tuple[int, int] | None:
    """BFS within connected non-blocking tiles so newborns never teleport through solid walls."""
    tile_view = GridTileView(grid)
    visited: set[tuple[int, int]] = {(cx, cy)}
    queue: deque[tuple[int, int]] = deque([(cx, cy)])
    while queue:
        qx, qy = queue.popleft()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = qx + dx, qy + dy
            if (nx, ny) in visited or max(abs(nx - cx), abs(ny - cy)) > max_radius:
                continue
            visited.add((nx, ny))
            cc = (nx // CHUNK_SIZE, ny // CHUNK_SIZE)
            if not grid.has_chunk(cc):
                ensure_chunk_fn(cc)
            if is_tile_blocked(nx, ny, tile_view, world_objects):
                continue
            if grid.get_tile(nx, ny).object_id == 0 and not has_hazard_within_radius_grid(
                grid, world_objects, nx, ny, radius=2
            ):
                return (nx, ny)
            queue.append((nx, ny))
    return None


def find_unblocked_spawn_tile_grid(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    property_manager: PropertyManager,
    cx: int,
    cy: int,
    now_ms: int,
    *,
    ensure_chunk_fn: Callable[[ChunkCoord], None],
    load_persisted_fn: Callable[[ChunkCoord], bool],
    max_radius: int = 12,
    eve_ent: PlayerEntity | None = None,
) -> tuple[int, int] | None:
    """Search expanding Chebyshev rings around (cx, cy) for a valid spawn tile."""
    tile_view = GridTileView(grid)
    for r in range(1, max_radius + 1):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if abs(dx) != r and abs(dy) != r:
                    continue
                tx, ty = cx + dx, cy + dy
                if eve_ent is not None:
                    if is_eve_tile_safe(
                        grid,
                        world_objects,
                        property_manager,
                        tx,
                        ty,
                        now_ms,
                        eve_ent,
                        ensure_chunk_fn=ensure_chunk_fn,
                        load_persisted_fn=load_persisted_fn,
                    ):
                        return (tx, ty)
                    continue
                cc = (tx // CHUNK_SIZE, ty // CHUNK_SIZE)
                if not grid.has_chunk(cc):
                    ensure_chunk_fn(cc)
                if (
                    grid.get_tile(tx, ty).object_id == 0
                    and not is_tile_blocked(tx, ty, tile_view, world_objects)
                    and not has_hazard_within_radius_grid(grid, world_objects, tx, ty, radius=2)
                ):
                    return (tx, ty)
    return None


def find_safe_eve_spawn(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    property_manager: PropertyManager,
    rx: int,
    ry: int,
    now_ms: int,
    ent: PlayerEntity,
    *,
    ensure_chunk_fn: Callable[[ChunkCoord], None],
    load_persisted_fn: Callable[[ChunkCoord], bool],
) -> tuple[int, int] | None:
    """Relocate an Eve via local ring, 16-step spiral, then westward linear walk."""
    clear_spot = find_unblocked_spawn_tile_grid(
        grid,
        world_objects,
        property_manager,
        rx,
        ry,
        now_ms,
        ensure_chunk_fn=ensure_chunk_fn,
        load_persisted_fn=load_persisted_fn,
        max_radius=12,
        eve_ent=ent,
    )
    if clear_spot is not None:
        return clear_spot

    for step in range(1, 17):
        sx = rx - step * EVE_SPIRAL_STEP_TILES
        sy = ry + ((step % 5) - 2) * 32
        if is_eve_tile_safe(
            grid,
            world_objects,
            property_manager,
            sx,
            sy,
            now_ms,
            ent,
            ensure_chunk_fn=ensure_chunk_fn,
            load_persisted_fn=load_persisted_fn,
        ):
            return (sx, sy)
        clear_spot = find_unblocked_spawn_tile_grid(
            grid,
            world_objects,
            property_manager,
            sx,
            sy,
            now_ms,
            ensure_chunk_fn=ensure_chunk_fn,
            load_persisted_fn=load_persisted_fn,
            max_radius=12,
            eve_ent=ent,
        )
        if clear_spot is not None:
            return clear_spot

    # All 16 spiral steps exhausted: step linearly westward to avoid falling back inside walls.
    def _load_persisted_only(ncc: ChunkCoord) -> None:
        if not grid.has_chunk(ncc):
            load_persisted_fn(ncc)

    tile_view = GridTileView(grid)
    hazard_free_spot: tuple[int, int] | None = None
    relaxed_spot: tuple[int, int] | None = None
    for step in range(1, EVE_LINEAR_FALLBACK_MAX_STEPS + 1):
        wx = rx - step * EVE_LINEAR_FALLBACK_STEP_TILES
        wy = ry
        if is_eve_tile_safe(
            grid,
            world_objects,
            property_manager,
            wx,
            wy,
            now_ms,
            ent,
            ensure_chunk_fn=ensure_chunk_fn,
            load_persisted_fn=load_persisted_fn,
        ):
            return (wx, wy)
        if hazard_free_spot is None:
            cc = (wx // CHUNK_SIZE, wy // CHUNK_SIZE)
            if not grid.has_chunk(cc):
                ensure_chunk_fn(cc)
            if (
                not is_tile_blocked(wx, wy, tile_view, world_objects)
                and not compute_indoors_status(
                    grid, world_objects, wx, wy, ensure_chunk_fn=_load_persisted_only
                )[0]
            ):
                if not has_hazard_within_radius_grid(grid, world_objects, wx, wy, radius=2):
                    hazard_free_spot = (wx, wy)
                elif relaxed_spot is None:
                    relaxed_spot = (wx, wy)
    return hazard_free_spot if hazard_free_spot is not None else relaxed_spot
