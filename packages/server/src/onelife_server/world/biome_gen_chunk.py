"""Deterministic lazy chunk resource generation with gridPlacement and clustering."""

from __future__ import annotations

import bisect
import math
import random

from onelife_schema import ServerWorldBundle

from onelife_server.world.biome_gen_config import DENSITY_TABLE_256, get_biome_config
from onelife_server.world.biome_gen_noise import (
    build_noise_lattice,
    derive_biome_quads_from_grid,
    get_chunk_biome_grid,
    mix64,
)
from onelife_server.world.biome_gen_noise import (
    tile_biome as compute_tile_biome,
)
from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkCoord, ChunkGrid, TileState


def _violates_stateless_seam(tx: int, ty: int, l_rad: int, r_rad: int) -> bool:
    """Stateless chunk-seam clearance rule identical across all neighboring chunks."""
    lx = tx % CHUNK_SIZE
    ly = ty % CHUNK_SIZE
    if lx == 0 or ly == 0:
        return True
    if (l_rad > 0 or r_rad > 0) and (lx <= 0 or lx >= CHUNK_SIZE - 1):
        return True
    if l_rad > 0 and lx - l_rad <= 0:
        return True
    return r_rad > 0 and lx + r_rad >= CHUNK_SIZE


def has_blocking_conflict(
    wx: int,
    wy: int,
    l_rad: int,
    r_rad: int,
    base_x: int,
    base_y: int,
    local_blocking: dict[int, tuple[int, int]],
) -> bool:
    """Check intra-chunk clearance and stateless chunk-seam rules (independent of load order)."""
    lx = wx - base_x
    ly = wy - base_y
    if lx == 0 or ly == 0:
        return True
    if (l_rad > 0 or r_rad > 0) and (lx <= 0 or lx >= CHUNK_SIZE - 1):
        return True
    if l_rad > 0 and lx - l_rad <= 0:
        return True
    if r_rad > 0 and lx + r_rad >= CHUNK_SIZE:
        return True

    span_l = l_rad + 1 if l_rad > 0 else 1
    span_r = r_rad + 1 if r_rad > 0 else 1
    end_x = base_x + CHUNK_SIZE
    end_y = base_y + CHUNK_SIZE

    for dy in (-1, 0, 1):
        ny = wy + dy
        if not (base_y <= ny < end_y):
            continue
        row_off = (ny - base_y) * CHUNK_SIZE
        for dx in range(-span_l, span_r + 1):
            if dx == 0 and dy == 0:
                continue
            nx = wx + dx
            if base_x <= nx < end_x and (row_off + (nx - base_x)) in local_blocking:
                return True

    # Also check if a wide obstacle farther left/right reaches into `[wx - l_rad, wx + r_rad]`
    wy_row = ly * CHUNK_SIZE
    for r in range(span_l + 1, span_l + 4):
        nx = wx - r
        if base_x <= nx < end_x:
            radii = local_blocking.get(wy_row + (nx - base_x))
            if radii is not None and radii[1] >= r - l_rad:
                return True
    for r in range(span_r + 1, span_r + 4):
        nx = wx + r
        if base_x <= nx < end_x:
            radii = local_blocking.get(wy_row + (nx - base_x))
            if radii is not None and radii[0] >= r - r_rad:
                return True
    return False


def _has_occupied_span(occupied: set[int], row_off: int, lx: int, l_rad: int, r_rad: int) -> bool:
    start = max(0, lx - l_rad)
    end = min(CHUNK_SIZE - 1, lx + r_rad)
    return any((row_off + nx) in occupied for nx in range(start, end + 1))


def _mark_occupied_span(occupied: set[int], row_off: int, lx: int, l_rad: int, r_rad: int) -> None:
    start = max(0, lx - l_rad)
    end = min(CHUNK_SIZE - 1, lx + r_rad)
    for nx in range(start, end + 1):
        occupied.add(row_off + nx)


def generate_chunk_if_absent(
    grid: ChunkGrid,
    coord: ChunkCoord,
    world_bundle: ServerWorldBundle,
    world_seed: int,
) -> bool:
    """Lazily generate natural resources for an unpersisted/unvisited chunk.

    Returns True if newly generated, False if already present (from SQLite or prior visit).
    Deterministic newly generated chunks are NOT marked dirty until modified.
    """
    if grid.has_chunk(coord) and grid.has_biome_grid(coord) and grid.has_biome_quads(coord):
        return False

    biome_grid = (
        grid.get_chunk_biome_grid(coord)
        if grid.has_biome_grid(coord)
        else get_chunk_biome_grid(coord, world_bundle, world_seed)
    )
    if not grid.has_biome_grid(coord):
        grid.set_chunk_biome_grid(coord, biome_grid)
    if not grid.has_biome_quads(coord):
        grid.set_chunk_biome_quads(coord, derive_biome_quads_from_grid(biome_grid))
    if grid.has_chunk(coord):
        return False

    grid.ensure_chunk(coord, mark_dirty=False)
    cfg = get_biome_config(world_bundle)
    if not cfg.cdf_by_biome and not cfg.grid_placements:
        return True

    cx, cy = coord
    base_x = cx * CHUNK_SIZE
    base_y = cy * CHUNK_SIZE
    occupied: set[int] = set()
    local_blocking: dict[int, tuple[int, int]] = {}
    set_tile = grid.set_tile

    # 1. Deterministic periodic `gridPlacement` resources (springs, iron, tar, waystones)
    get_cached_biome = grid.get_cached_biome
    for spec in cfg.grid_placements:
        gx = spec.gx
        gy = spec.gy
        cell_x0 = math.floor(base_x / gx)
        cell_x1 = math.floor((base_x + CHUNK_SIZE - 1) / gx)
        cell_y0 = math.floor(base_y / gy)
        cell_y1 = math.floor((base_y + CHUNK_SIZE - 1) / gy)
        spec_biomes = spec.biomes
        spec_seed = world_seed ^ (spec.obj_id * 0x517CC1B7)
        for cy_cell in range(cell_y0, cell_y1 + 1):
            cy_base = cy_cell * gy
            cy_hash = (cy_cell * 0x85EBCA6B) & 0xFFFFFFFFFFFFFFFF
            for cx_cell in range(cell_x0, cell_x1 + 1):
                cx_base = cx_cell * gx
                base_h = mix64(spec_seed ^ ((cx_cell * 0x9E3779B9) & 0xFFFFFFFFFFFFFFFF) ^ cy_hash)
                candidates: list[tuple[int, int, int, int, bool]] = []
                last_in_chunk = -1
                for attempt in range(16):
                    h_x = base_h if attempt == 0 else mix64(base_h ^ (attempt * 0x9E3779B97F4A7C15))
                    h_y = mix64(h_x ^ 0xD6E8FEB86659FD93)
                    tx = cx_base + (h_x % gx)
                    ty = cy_base + (h_y % gy)
                    if tx == 0 and ty == 0:
                        continue
                    if spec.blocks_walking and _violates_stateless_seam(
                        tx, ty, spec.left_blocking_radius, spec.right_blocking_radius
                    ):
                        continue
                    lx = tx - base_x
                    ly = ty - base_y
                    in_chunk = 0 <= lx < CHUNK_SIZE and 0 <= ly < CHUNK_SIZE
                    if in_chunk:
                        last_in_chunk = len(candidates)
                    candidates.append((tx, ty, lx, ly, in_chunk))
                if last_in_chunk < 0:
                    continue
                for tx, ty, lx, ly, in_chunk in candidates[: last_in_chunk + 1]:
                    if spec_biomes:
                        if in_chunk:
                            tile_biome = biome_grid[ly * CHUNK_SIZE + lx]
                        else:
                            cached_b = get_cached_biome(tx, ty)
                            tile_biome = (
                                cached_b
                                if cached_b is not None
                                else compute_tile_biome(tx, ty, world_seed, cfg)
                            )
                        if tile_biome not in spec_biomes:
                            continue
                    if not in_chunk:
                        break
                    flat_idx = ly * CHUNK_SIZE + lx
                    if flat_idx in occupied:
                        continue
                    if spec.blocks_walking and (
                        has_blocking_conflict(
                            tx,
                            ty,
                            spec.left_blocking_radius,
                            spec.right_blocking_radius,
                            base_x,
                            base_y,
                            local_blocking,
                        )
                        or (
                            (spec.left_blocking_radius > 0 or spec.right_blocking_radius > 0)
                            and _has_occupied_span(
                                occupied,
                                ly * CHUNK_SIZE,
                                lx,
                                spec.left_blocking_radius,
                                spec.right_blocking_radius,
                            )
                        )
                    ):
                        continue
                    set_tile(tx, ty, TileState(object_id=spec.obj_id), mark_dirty=False)
                    occupied.add(flat_idx)
                    if spec.blocks_walking:
                        local_blocking[flat_idx] = (
                            spec.left_blocking_radius,
                            spec.right_blocking_radius,
                        )
                        if spec.left_blocking_radius > 0 or spec.right_blocking_radius > 0:
                            _mark_occupied_span(
                                occupied,
                                ly * CHUNK_SIZE,
                                lx,
                                spec.left_blocking_radius,
                                spec.right_blocking_radius,
                            )
                    break

    if not cfg.cdf_by_biome:
        return True

    # 2. Normalized per-biome natural objects modulated by low-frequency clustering noise
    chunk_seed = mix64(
        (world_seed & 0xFFFFFFFFFFFFFFFF)
        ^ ((cx * 0x9E3779B9) & 0xFFFFFFFFFFFFFFFF)
        ^ ((cy * 0x85EBCA6B) & 0xFFFFFFFFFFFFFFFF)
    )
    rng_random = random.Random(chunk_seed).random  # noqa: S311
    cluster_seed = world_seed ^ 0x2C1B3C6D

    floor = math.floor
    cl_ix0 = floor(base_x / 10.0)
    cl_ix1 = floor((base_x + CHUNK_SIZE - 1) / 10.0) + 1
    cl_iy0 = floor(base_y / 10.0)
    cl_iy1 = floor((base_y + CHUNK_SIZE - 1) / 10.0) + 1
    cl_lat, cl_stride = build_noise_lattice(cl_ix0, cl_ix1, cl_iy0, cl_iy1, cluster_seed)
    cl_xs: list[tuple[int, float]] = []
    for lx in range(CHUNK_SIZE):
        fx = (base_x + lx) / 10.0
        ix = floor(fx)
        dx = fx - ix
        cl_xs.append((ix - cl_ix0, dx * dx * (3.0 - 2.0 * dx)))
    cl_ys: list[tuple[int, float]] = []
    for ly in range(CHUNK_SIZE):
        fy = (base_y + ly) / 10.0
        iy = floor(fy)
        dy = fy - iy
        cl_ys.append(((iy - cl_iy0) * cl_stride, dy * dy * (3.0 - 2.0 * dy)))

    cdf_table = cfg.cdf_table
    density_table = DENSITY_TABLE_256
    bisect_right = bisect.bisect_right
    origin_in_chunk = (base_x <= 0 < base_x + CHUNK_SIZE) and (base_y <= 0 < base_y + CHUNK_SIZE)

    for ly in range(CHUNK_SIZE):
        wy = base_y + ly
        row_off = ly * CHUNK_SIZE
        cl_yoff, cl_ty = cl_ys[ly]
        for lx in range(CHUNK_SIZE):
            wx = base_x + lx
            if origin_in_chunk and wx == 0 and wy == 0:
                continue
            flat_idx = row_off + lx
            if flat_idx in occupied:
                continue
            biome = biome_grid[flat_idx]
            cdf_entry = cdf_table[biome]
            if cdf_entry is None:
                continue
            cl_xoff, cl_tx = cl_xs[lx]
            p0 = cl_yoff + cl_xoff
            p1 = p0 + cl_stride
            v00 = cl_lat[p0]
            a = v00 + (cl_lat[p0 + 1] - v00) * cl_tx
            v01 = cl_lat[p1]
            b = v01 + (cl_lat[p1 + 1] - v01) * cl_tx
            cluster = a + (b - a) * cl_ty
            spawn_prob = density_table[biome] * (0.5 + cluster)
            if spawn_prob > 0.30:
                spawn_prob = 0.30
            if rng_random() >= spawn_prob:
                continue
            thresholds, items = cdf_entry
            idx = bisect_right(thresholds, rng_random())
            oid, blocks_walk, l_rad, r_rad = items[idx if idx < len(items) else len(items) - 1]
            if blocks_walk and (
                has_blocking_conflict(
                    wx,
                    wy,
                    l_rad,
                    r_rad,
                    base_x,
                    base_y,
                    local_blocking,
                )
                or (
                    (l_rad > 0 or r_rad > 0)
                    and _has_occupied_span(occupied, row_off, lx, l_rad, r_rad)
                )
            ):
                continue
            set_tile(wx, wy, TileState(object_id=oid), mark_dirty=False)
            occupied.add(flat_idx)
            if blocks_walk:
                local_blocking[flat_idx] = (l_rad, r_rad)
                if l_rad > 0 or r_rad > 0:
                    _mark_occupied_span(occupied, row_off, lx, l_rad, r_rad)
    return True
