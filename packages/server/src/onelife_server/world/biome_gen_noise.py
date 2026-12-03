"""Deterministic 2D value noise, domain warping, latitude bands, and chunk biome grids."""

from __future__ import annotations

import bisect
import math
from collections import Counter

from onelife_schema import ServerWorldBundle

from onelife_server.world.biome_gen_config import (
    BAND_PERIOD_Y,
    HALF_BAND_PERIOD_Y,
    INV_2_53,
    NOISE_SIGMA_SQRT2,
    ORIGIN_TEMPERATE_RADIUS_SQ,
    BiomeConfig,
    get_biome_config,
)
from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkCoord


def mix64(x: int) -> int:
    z = (x + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    return z ^ (z >> 31)


def hash_unit(gx: int, gy: int, seed: int) -> float:
    h = mix64((seed & 0xFFFFFFFFFFFFFFFF) ^ ((gx * 0x9E3779B9) & 0xFFFFFFFFFFFFFFFF))
    h = mix64(h ^ ((gy * 0x85EBCA6B) & 0xFFFFFFFFFFFFFFFF))
    return (h >> 11) * INV_2_53


def build_noise_lattice(
    ix0: int,
    ix1: int,
    iy0: int,
    iy1: int,
    seed: int,
) -> tuple[list[float], int]:
    """Precompute `hash_unit(ix, iy, seed)` on the integer lattice `[ix0..ix1] x [iy0..iy1]`."""
    mask = 0xFFFFFFFFFFFFFFFF
    c_add = 0x9E3779B97F4A7C15
    c_m1 = 0xBF58476D1CE4E5B9
    c_m2 = 0x94D049BB133111EB
    inv = INV_2_53
    s64 = seed & mask

    hx_vals: list[int] = []
    for ix in range(ix0, ix1 + 1):
        z = ((s64 ^ ((ix * 0x9E3779B9) & mask)) + c_add) & mask
        z = ((z ^ (z >> 30)) * c_m1) & mask
        z = ((z ^ (z >> 27)) * c_m2) & mask
        hx_vals.append(z ^ (z >> 31))

    stride = ix1 - ix0 + 1
    out: list[float] = []
    out_append = out.append
    for iy in range(iy0, iy1 + 1):
        gy_term = (iy * 0x85EBCA6B) & mask
        for hx in hx_vals:
            z = ((hx ^ gy_term) + c_add) & mask
            z = ((z ^ (z >> 30)) * c_m1) & mask
            z = ((z ^ (z >> 27)) * c_m2) & mask
            h = z ^ (z >> 31)
            out_append((h >> 11) * inv)
    return out, stride


def value_noise_2d(fx: float, fy: float, seed: int) -> float:
    """Deterministic smooth 2D value noise in `[0.0, 1.0]`."""
    ix = math.floor(fx)
    iy = math.floor(fy)
    dx = fx - ix
    dy = fy - iy
    tx = dx * dx * (3.0 - 2.0 * dx)
    ty = dy * dy * (3.0 - 2.0 * dy)
    v00 = hash_unit(ix, iy, seed)
    v10 = hash_unit(ix + 1, iy, seed)
    v01 = hash_unit(ix, iy + 1, seed)
    v11 = hash_unit(ix + 1, iy + 1, seed)
    a = v00 + (v10 - v00) * tx
    b = v01 + (v11 - v01) * tx
    return a + (b - a) * ty


def tile_biome(x: int, y: int, world_seed: int, cfg: BiomeConfig) -> int:
    """Per-tile continuous noise + domain warp + latitude bands + quantile biome mapping."""
    order = cfg.biome_order
    n_order = len(order)
    if n_order == 0:
        return 0
    if n_order == 1:
        return order[0]

    # Domain warping breaks grid-aligned artifacts for organic biome edges
    warp_x = (value_noise_2d(x / 48.0, y / 48.0, world_seed ^ 0x1A2B3C4D) - 0.5) * 28.0
    warp_y = (
        value_noise_2d(x / 48.0 + 31.7, y / 48.0 - 17.3, world_seed ^ 0x5E6F7A8B) - 0.5
    ) * 28.0
    wx = x + warp_x
    wy = y + warp_y

    # Multi-octave continuous value noise flattened via normal CDF to prevent middle-biome clumping
    n1 = value_noise_2d(wx / 42.0, wy / 42.0, world_seed)
    n2 = value_noise_2d(wx / 18.0, wy / 18.0, world_seed ^ 0x9E3779B9)
    n3 = value_noise_2d(wx / 8.0, wy / 8.0, world_seed ^ 0x7F4A7C15)
    raw = 0.65 * n1 + 0.25 * n2 + 0.10 * n3
    u = 0.5 * (1.0 + math.erf((raw - 0.5) / NOISE_SIGMA_SQRT2))
    if u < 0.0:
        u = 0.0
    elif u > 0.9999999:
        u = 0.9999999

    idx = bisect.bisect_right(cfg.weight_cdf, u)
    biome = order[idx if idx < n_order else n_order - 1]

    # Apply latitude special-biome bands when content_settings provides band definitions
    if cfg.use_content_bands and biome in cfg.special_biomes:
        if x * x + y * y <= ORIGIN_TEMPERATE_RADIUS_SQ:
            temp = cfg.temperate_biomes
            n_temp = len(temp)
            t_idx = int(u * n_temp)
            return temp[t_idx if t_idx < n_temp else n_temp - 1]
        band_y = ((wy + HALF_BAND_PERIOD_Y) % BAND_PERIOD_Y) - HALF_BAND_PERIOD_Y
        half_t = cfg.half_band_thickness
        best_b_id: int | None = None
        best_dist = float("inf")
        for b_id, center in cfg.band_pairs:
            raw_d = abs((band_y - center) % BAND_PERIOD_Y)
            d = raw_d if raw_d <= HALF_BAND_PERIOD_Y else BAND_PERIOD_Y - raw_d
            if d <= half_t and d < best_dist:
                best_dist = d
                best_b_id = b_id
        if best_b_id is not None:
            return best_b_id
        return 3
    return biome


def get_biome(
    x: int,
    y: int,
    world_seed: int = 0x5F3759DF,
    world_bundle: ServerWorldBundle | None = None,
) -> int:
    """Deterministically map `(x, y)` to a biome ID from `content_settings` or bundle fallback."""
    cfg = get_biome_config(world_bundle)
    return tile_biome(x, y, world_seed, cfg)


def get_chunk_biome_grid(
    coord: ChunkCoord,
    world_bundle: ServerWorldBundle | None,
    world_seed: int,
) -> bytes:
    """Return 1024-byte (32x32 uint8, row-major `ly * 32 + lx`) per-tile biome IDs for `coord`."""
    cfg = get_biome_config(world_bundle)
    order = cfg.biome_order
    n_order = len(order)
    if n_order == 0:
        return bytes(CHUNK_SIZE * CHUNK_SIZE)
    if n_order == 1:
        return bytes((order[0] & 0xFF,)) * (CHUNK_SIZE * CHUNK_SIZE)

    base_x = coord[0] * CHUNK_SIZE
    base_y = coord[1] * CHUNK_SIZE
    end_x = base_x + CHUNK_SIZE - 1
    end_y = base_y + CHUNK_SIZE - 1
    floor = math.floor
    erf = math.erf
    bisect_right = bisect.bisect_right

    # Precompute domain-warp lattices & 1D axis interpolation tables (32 entries per axis)
    wx_ix0 = floor(base_x / 48.0)
    wx_ix1 = floor(end_x / 48.0) + 1
    wx_iy0 = floor(base_y / 48.0)
    wx_iy1 = floor(end_y / 48.0) + 1
    wx_lat, wx_stride = build_noise_lattice(wx_ix0, wx_ix1, wx_iy0, wx_iy1, world_seed ^ 0x1A2B3C4D)
    wx_xs: list[tuple[int, float]] = []
    for lx in range(CHUNK_SIZE):
        fx = (base_x + lx) / 48.0
        ix = floor(fx)
        dx = fx - ix
        wx_xs.append((ix - wx_ix0, dx * dx * (3.0 - 2.0 * dx)))
    wx_ys: list[tuple[int, float]] = []
    for ly in range(CHUNK_SIZE):
        fy = (base_y + ly) / 48.0
        iy = floor(fy)
        dy = fy - iy
        wx_ys.append(((iy - wx_iy0) * wx_stride, dy * dy * (3.0 - 2.0 * dy)))

    wy_ix0 = floor(base_x / 48.0 + 31.7)
    wy_ix1 = floor(end_x / 48.0 + 31.7) + 1
    wy_iy0 = floor(base_y / 48.0 - 17.3)
    wy_iy1 = floor(end_y / 48.0 - 17.3) + 1
    wy_lat, wy_stride = build_noise_lattice(wy_ix0, wy_ix1, wy_iy0, wy_iy1, world_seed ^ 0x5E6F7A8B)
    wy_xs: list[tuple[int, float]] = []
    for lx in range(CHUNK_SIZE):
        fx = (base_x + lx) / 48.0 + 31.7
        ix = floor(fx)
        dx = fx - ix
        wy_xs.append((ix - wy_ix0, dx * dx * (3.0 - 2.0 * dx)))
    wy_ys: list[tuple[int, float]] = []
    for ly in range(CHUNK_SIZE):
        fy = (base_y + ly) / 48.0 - 17.3
        iy = floor(fy)
        dy = fy - iy
        wy_ys.append(((iy - wy_iy0) * wy_stride, dy * dy * (3.0 - 2.0 * dy)))

    # Warped coordinates stay strictly within `[base - 14.0, end + 14.0]`
    min_wx = base_x - 14.0
    max_wx = end_x + 14.0
    min_wy = base_y - 14.0
    max_wy = end_y + 14.0

    n1_ix0 = floor(min_wx / 42.0)
    n1_iy0 = floor(min_wy / 42.0)
    n1_lat, n1_stride = build_noise_lattice(
        n1_ix0, floor(max_wx / 42.0) + 1, n1_iy0, floor(max_wy / 42.0) + 1, world_seed
    )

    n2_ix0 = floor(min_wx / 18.0)
    n2_iy0 = floor(min_wy / 18.0)
    n2_lat, n2_stride = build_noise_lattice(
        n2_ix0,
        floor(max_wx / 18.0) + 1,
        n2_iy0,
        floor(max_wy / 18.0) + 1,
        world_seed ^ 0x9E3779B9,
    )

    n3_ix0 = floor(min_wx / 8.0)
    n3_iy0 = floor(min_wy / 8.0)
    n3_lat, n3_stride = build_noise_lattice(
        n3_ix0,
        floor(max_wx / 8.0) + 1,
        n3_iy0,
        floor(max_wy / 8.0) + 1,
        world_seed ^ 0x7F4A7C15,
    )

    weight_cdf = cfg.weight_cdf
    max_order_idx = n_order - 1
    use_bands = cfg.use_content_bands and bool(cfg.special_biomes)
    special_biomes = cfg.special_biomes
    temperate_biomes = cfg.temperate_biomes
    n_temp = len(temperate_biomes)
    max_temp_idx = n_temp - 1
    band_pairs = cfg.band_pairs
    half_t = cfg.half_band_thickness
    sigma = NOISE_SIGMA_SQRT2
    band_period = BAND_PERIOD_Y
    half_band_period = HALF_BAND_PERIOD_Y

    # Origin temperate override only applies if the chunk overlaps `x^2 + y^2 <= 24^2`
    nearest_x = 0 if base_x <= 0 <= end_x else (base_x if base_x > 0 else end_x)
    nearest_y = 0 if base_y <= 0 <= end_y else (base_y if base_y > 0 else end_y)
    check_origin = use_bands and (
        nearest_x * nearest_x + nearest_y * nearest_y <= ORIGIN_TEMPERATE_RADIUS_SQ
    )
    origin_r2 = ORIGIN_TEMPERATE_RADIUS_SQ

    buf = bytearray(CHUNK_SIZE * CHUNK_SIZE)
    for ly in range(CHUNK_SIZE):
        y = base_y + ly
        y2 = y * y
        row_off = ly * CHUNK_SIZE
        wx_yoff, wx_ty = wx_ys[ly]
        wy_yoff, wy_ty = wy_ys[ly]
        for lx in range(CHUNK_SIZE):
            x = base_x + lx
            # Domain warp X
            wx_xoff, wx_tx = wx_xs[lx]
            p0 = wx_yoff + wx_xoff
            p1 = p0 + wx_stride
            v00 = wx_lat[p0]
            a = v00 + (wx_lat[p0 + 1] - v00) * wx_tx
            v01 = wx_lat[p1]
            b = v01 + (wx_lat[p1 + 1] - v01) * wx_tx
            wx = x + (a + (b - a) * wx_ty - 0.5) * 28.0

            # Domain warp Y
            wy_xoff, wy_tx = wy_xs[lx]
            p0 = wy_yoff + wy_xoff
            p1 = p0 + wy_stride
            v00 = wy_lat[p0]
            a = v00 + (wy_lat[p0 + 1] - v00) * wy_tx
            v01 = wy_lat[p1]
            b = v01 + (wy_lat[p1 + 1] - v01) * wy_tx
            wy = y + (a + (b - a) * wy_ty - 0.5) * 28.0

            # Octave 1 (/ 42.0)
            fx = wx / 42.0
            fy = wy / 42.0
            ix = floor(fx)
            iy = floor(fy)
            dx = fx - ix
            dy = fy - iy
            tx = dx * dx * (3.0 - 2.0 * dx)
            ty = dy * dy * (3.0 - 2.0 * dy)
            p0 = (iy - n1_iy0) * n1_stride + (ix - n1_ix0)
            p1 = p0 + n1_stride
            v00 = n1_lat[p0]
            a = v00 + (n1_lat[p0 + 1] - v00) * tx
            v01 = n1_lat[p1]
            b = v01 + (n1_lat[p1 + 1] - v01) * tx
            n1 = a + (b - a) * ty

            # Octave 2 (/ 18.0)
            fx = wx / 18.0
            fy = wy / 18.0
            ix = floor(fx)
            iy = floor(fy)
            dx = fx - ix
            dy = fy - iy
            tx = dx * dx * (3.0 - 2.0 * dx)
            ty = dy * dy * (3.0 - 2.0 * dy)
            p0 = (iy - n2_iy0) * n2_stride + (ix - n2_ix0)
            p1 = p0 + n2_stride
            v00 = n2_lat[p0]
            a = v00 + (n2_lat[p0 + 1] - v00) * tx
            v01 = n2_lat[p1]
            b = v01 + (n2_lat[p1 + 1] - v01) * tx
            n2 = a + (b - a) * ty

            # Octave 3 (/ 8.0)
            fx = wx / 8.0
            fy = wy / 8.0
            ix = floor(fx)
            iy = floor(fy)
            dx = fx - ix
            dy = fy - iy
            tx = dx * dx * (3.0 - 2.0 * dx)
            ty = dy * dy * (3.0 - 2.0 * dy)
            p0 = (iy - n3_iy0) * n3_stride + (ix - n3_ix0)
            p1 = p0 + n3_stride
            v00 = n3_lat[p0]
            a = v00 + (n3_lat[p0 + 1] - v00) * tx
            v01 = n3_lat[p1]
            b = v01 + (n3_lat[p1 + 1] - v01) * tx
            n3 = a + (b - a) * ty

            raw = 0.65 * n1 + 0.25 * n2 + 0.10 * n3
            u = 0.5 * (1.0 + erf((raw - 0.5) / sigma))
            if u < 0.0:
                u = 0.0
            elif u > 0.9999999:
                u = 0.9999999

            idx = bisect_right(weight_cdf, u)
            biome = order[idx if idx <= max_order_idx else max_order_idx]

            if use_bands and biome in special_biomes:
                if check_origin and (x * x + y2 <= origin_r2):
                    t_idx = int(u * n_temp)
                    biome = temperate_biomes[t_idx if t_idx <= max_temp_idx else max_temp_idx]
                else:
                    band_y = ((wy + half_band_period) % band_period) - half_band_period
                    best_b_id = -1
                    best_dist = 1e30
                    for b_id, center in band_pairs:
                        raw_d = abs((band_y - center) % band_period)
                        d = raw_d if raw_d <= half_band_period else band_period - raw_d
                        if d <= half_t and d < best_dist:
                            best_dist = d
                            best_b_id = b_id
                    biome = best_b_id if best_b_id >= 0 else 3

            buf[row_off + lx] = biome & 0xFF
    return bytes(buf)


def derive_biome_quads_from_grid(biome_grid: bytes) -> tuple[int, int, int, int]:
    """Derive 4 legacy 16x16 quadrant majority biome IDs from a 1024-byte `biome_grid`."""
    if len(biome_grid) != CHUNK_SIZE * CHUNK_SIZE:
        return (0, 0, 0, 0)
    quads: list[int] = []
    for qy in (0, 16):
        for qx in (0, 16):
            counts: Counter[int] = Counter()
            for ly in range(qy, qy + 16):
                row_off = ly * CHUNK_SIZE + qx
                counts.update(biome_grid[row_off : row_off + 16])
            quads.append(counts.most_common(1)[0][0])
    return (quads[0], quads[1], quads[2], quads[3])


def get_chunk_biome_quads(
    coord: ChunkCoord,
    world_bundle: ServerWorldBundle | None,
    world_seed: int,
) -> tuple[int, int, int, int]:
    """Return `(q00, q10, q01, q11)` legacy quadrant biome IDs derived from `biome_grid`."""
    return derive_biome_quads_from_grid(get_chunk_biome_grid(coord, world_bundle, world_seed))
