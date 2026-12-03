"""Deterministic per-tile continuous biome mapping, latitude bands, gridPlacement & chunk gen."""

from __future__ import annotations

import bisect
import math
import random
import re
import threading
import weakref
from collections import Counter
from dataclasses import dataclass

from onelife_schema import ServerObjectDef, ServerWorldBundle

from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkCoord, ChunkGrid, TileState

_DEFAULT_BIOMES: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)
_GRID_PLACEMENT_RE = re.compile(r"gridPlacement(\d+)(?:,(\d+))?")
_TARGET_BIOME_DENSITY: dict[int, float] = {
    0: 0.15,  # Grassland
    1: 0.14,  # Swamp
    2: 0.16,  # Yellow Prairie
    3: 0.16,  # Badlands
    4: 0.12,  # Arctic / Tundra
    5: 0.12,  # Desert
    6: 0.18,  # Jungle
}
_DEFAULT_TARGET_DENSITY: float = 0.15
_NOISE_SIGMA_SQRT2: float = 0.135 * math.sqrt(2.0)
_ORIGIN_TEMPERATE_RADIUS_SQ: int = 24 * 24
_BAND_PERIOD_Y: float = 800.0


@dataclass(frozen=True)
class _GridPlacementSpec:
    obj_id: int
    gx: int
    gy: int
    biomes: frozenset[int]
    blocks_walking: bool
    left_blocking_radius: int
    right_blocking_radius: int


# Each biome CDF entry: `(thresholds, items)` where item is `(oid, blocks_walking, l_rad, r_rad)`.
_BiomeCdfEntry = tuple[tuple[float, ...], tuple[tuple[int, bool, int, int], ...]]


@dataclass(frozen=True)
class _BiomeConfig:
    biome_order: tuple[int, ...]
    weight_cdf: tuple[float, ...]
    special_biomes: frozenset[int]
    temperate_biomes: tuple[int, ...]
    band_order: tuple[int, ...]
    band_y_centers: tuple[float, ...]
    band_thickness: float
    cdf_by_biome: dict[int, _BiomeCdfEntry]
    grid_placements: tuple[_GridPlacementSpec, ...]
    use_content_bands: bool


_BUNDLE_BIOME_CACHE_LOCK = threading.Lock()
_BUNDLE_BIOME_CACHE: weakref.WeakKeyDictionary[ServerWorldBundle, _BiomeConfig] = (
    weakref.WeakKeyDictionary()
)
_BUNDLE_BIOME_FALLBACK: dict[int, tuple[ServerWorldBundle, _BiomeConfig]] = {}


def _get_setting(settings: dict[str, str], filename: str) -> str:
    return settings.get(filename) or settings.get(filename.removesuffix(".ini")) or ""


def _parse_int_lines(raw: str) -> tuple[int, ...]:
    out: list[int] = []
    for line in raw.splitlines():
        token = line.strip()
        if not token or token.startswith("#"):
            continue
        try:
            out.append(int(token))
        except ValueError:
            continue
    return tuple(out)


def _parse_float_lines(raw: str) -> tuple[float, ...]:
    out: list[float] = []
    for line in raw.splitlines():
        token = line.strip()
        if not token or token.startswith("#"):
            continue
        try:
            val = float(token)
        except ValueError:
            continue
        if math.isfinite(val):
            out.append(val)
    return tuple(out)


def _build_weight_cdf(weights: tuple[float, ...], count: int) -> tuple[float, ...]:
    if count <= 0:
        return ()
    if len(weights) != count or sum(w for w in weights if w > 0.0) <= 0.0:
        step = 1.0 / float(count)
        return tuple((i + 1) * step for i in range(count))
    total = sum(max(0.0, w) for w in weights)
    acc = 0.0
    out: list[float] = []
    for w in weights:
        acc += max(0.0, w) / total
        out.append(acc)
    out[-1] = 1.0
    return tuple(out)


def _build_biome_config(world_bundle: ServerWorldBundle | None) -> _BiomeConfig:
    if world_bundle is None:
        return _BiomeConfig(
            biome_order=_DEFAULT_BIOMES,
            weight_cdf=_build_weight_cdf((), len(_DEFAULT_BIOMES)),
            special_biomes=frozenset({4, 5, 6}),
            temperate_biomes=(0, 1, 2, 3),
            band_order=(),
            band_y_centers=(),
            band_thickness=200.0,
            cdf_by_biome={},
            grid_placements=(),
            use_content_bands=False,
        )

    cs = world_bundle.content_settings
    order = _parse_int_lines(_get_setting(cs, "biomeOrder.ini"))
    weights = _parse_float_lines(_get_setting(cs, "biomeWeights.ini"))
    special = frozenset(_parse_int_lines(_get_setting(cs, "specialBiomes.ini")))
    band_order = _parse_int_lines(_get_setting(cs, "specialBiomeBandOrder.ini"))
    band_centers = _parse_float_lines(_get_setting(cs, "specialBiomeBandYCenter.ini"))
    thick_vals = _parse_float_lines(_get_setting(cs, "specialBiomeBandThickness.ini"))
    band_thickness = thick_vals[0] if (thick_vals and thick_vals[0] > 0.0) else 200.0

    use_content_bands = bool(order and band_order and len(band_order) == len(band_centers))
    if not order:
        merged: set[int] = set(world_bundle.ground_heat.keys())
        for obj in world_bundle.objects.values():
            if obj.biomes and math.isfinite(obj.map_chance) and obj.map_chance > 0.0:
                merged.update(obj.biomes)
        if not merged:
            for obj in world_bundle.objects.values():
                if obj.biomes:
                    merged.update(obj.biomes)
        order = tuple(sorted(merged)) if merged else _DEFAULT_BIOMES

    temperate = tuple(b for b in order if b not in special and b <= 3)
    if not temperate:
        temperate = tuple(b for b in order if b not in special) or order

    raw_by_biome: dict[int, list[ServerObjectDef]] = {}
    grid_specs: list[_GridPlacementSpec] = []
    for obj in world_bundle.objects.values():
        m = _GRID_PLACEMENT_RE.search(obj.raw_description)
        if m is not None:
            gx = max(4, int(m.group(1)))
            gy = max(4, int(m.group(2))) if m.group(2) is not None else gx
            grid_specs.append(
                _GridPlacementSpec(
                    obj_id=obj.id,
                    gx=gx,
                    gy=gy,
                    biomes=frozenset(obj.biomes),
                    blocks_walking=obj.blocks_walking,
                    left_blocking_radius=obj.left_blocking_radius,
                    right_blocking_radius=obj.right_blocking_radius,
                )
            )
            continue
        if math.isfinite(obj.map_chance) and obj.map_chance > 0.0 and obj.biomes:
            for b in obj.biomes:
                raw_by_biome.setdefault(b, []).append(obj)

    grid_specs.sort(key=lambda s: s.obj_id)

    cdf_by_biome: dict[int, _BiomeCdfEntry] = {}
    for b, lst in raw_by_biome.items():
        lst.sort(key=lambda o: o.id)
        total_mc = sum(o.map_chance for o in lst)
        if total_mc <= 0.0:
            continue
        acc = 0.0
        thresholds: list[float] = []
        items: list[tuple[int, bool, int, int]] = []
        for obj in lst:
            acc += obj.map_chance / total_mc
            thresholds.append(acc)
            items.append(
                (
                    obj.id,
                    obj.blocks_walking,
                    obj.left_blocking_radius,
                    obj.right_blocking_radius,
                )
            )
        thresholds[-1] = 1.0
        cdf_by_biome[b] = (tuple(thresholds), tuple(items))

    return _BiomeConfig(
        biome_order=order,
        weight_cdf=_build_weight_cdf(weights, len(order)),
        special_biomes=special,
        temperate_biomes=temperate,
        band_order=band_order if use_content_bands else (),
        band_y_centers=band_centers if use_content_bands else (),
        band_thickness=band_thickness,
        cdf_by_biome=cdf_by_biome,
        grid_placements=tuple(grid_specs),
        use_content_bands=use_content_bands,
    )


def _get_biome_config(world_bundle: ServerWorldBundle | None) -> _BiomeConfig:
    if world_bundle is None:
        return _build_biome_config(None)
    bid = id(world_bundle)
    with _BUNDLE_BIOME_CACHE_LOCK:
        try:
            cached = _BUNDLE_BIOME_CACHE.get(world_bundle)
            if cached is not None:
                return cached
        except TypeError:
            fb = _BUNDLE_BIOME_FALLBACK.get(bid)
            if fb is not None and fb[0] is world_bundle:
                return fb[1]

    cfg = _build_biome_config(world_bundle)
    with _BUNDLE_BIOME_CACHE_LOCK:
        try:
            _BUNDLE_BIOME_CACHE[world_bundle] = cfg
        except TypeError:
            if len(_BUNDLE_BIOME_FALLBACK) >= 32:
                _BUNDLE_BIOME_FALLBACK.clear()
            _BUNDLE_BIOME_FALLBACK[bid] = (world_bundle, cfg)
    return cfg


def _mix64(x: int) -> int:
    z = (x + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
    return z ^ (z >> 31)


def _hash_unit(gx: int, gy: int, seed: int) -> float:
    h = _mix64((seed & 0xFFFFFFFFFFFFFFFF) ^ ((gx * 0x9E3779B9) & 0xFFFFFFFFFFFFFFFF))
    h = _mix64(h ^ ((gy * 0x85EBCA6B) & 0xFFFFFFFFFFFFFFFF))
    return (h >> 11) * (1.0 / float(1 << 53))


def _smoothstep(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def _value_noise_2d(fx: float, fy: float, seed: int) -> float:
    """Deterministic smooth 2D value noise in `[0.0, 1.0]`."""
    ix = math.floor(fx)
    iy = math.floor(fy)
    tx = _smoothstep(fx - ix)
    ty = _smoothstep(fy - iy)
    v00 = _hash_unit(ix, iy, seed)
    v10 = _hash_unit(ix + 1, iy, seed)
    v01 = _hash_unit(ix, iy + 1, seed)
    v11 = _hash_unit(ix + 1, iy + 1, seed)
    a = v00 + (v10 - v00) * tx
    b = v01 + (v11 - v01) * tx
    return a + (b - a) * ty


def _tile_biome(x: int, y: int, world_seed: int, cfg: _BiomeConfig) -> int:
    """Per-tile continuous noise + domain warp + latitude bands + quantile biome mapping."""
    order = cfg.biome_order
    if not order:
        return 0
    if len(order) == 1:
        return order[0]

    # Domain warping breaks grid-aligned artifacts for organic biome edges
    warp_x = (_value_noise_2d(x / 48.0, y / 48.0, world_seed ^ 0x1A2B3C4D) - 0.5) * 28.0
    warp_y = (
        _value_noise_2d(x / 48.0 + 31.7, y / 48.0 - 17.3, world_seed ^ 0x5E6F7A8B) - 0.5
    ) * 28.0
    wx = x + warp_x
    wy = y + warp_y

    # Multi-octave continuous value noise flattened via normal CDF to prevent middle-biome clumping
    n1 = _value_noise_2d(wx / 42.0, wy / 42.0, world_seed)
    n2 = _value_noise_2d(wx / 18.0, wy / 18.0, world_seed ^ 0x9E3779B9)
    n3 = _value_noise_2d(wx / 8.0, wy / 8.0, world_seed ^ 0x7F4A7C15)
    raw = 0.65 * n1 + 0.25 * n2 + 0.10 * n3
    u = 0.5 * (1.0 + math.erf((raw - 0.5) / _NOISE_SIGMA_SQRT2))
    u = max(0.0, min(0.9999999, u))

    idx = bisect.bisect_right(cfg.weight_cdf, u)
    biome = order[min(len(order) - 1, idx)]

    # Apply latitude special-biome bands when content_settings provides band definitions
    if cfg.use_content_bands and cfg.special_biomes:
        if x * x + y * y <= _ORIGIN_TEMPERATE_RADIUS_SQ and biome in cfg.special_biomes:
            t_idx = min(len(cfg.temperate_biomes) - 1, int(u * len(cfg.temperate_biomes)))
            return cfg.temperate_biomes[t_idx]
        if biome in cfg.special_biomes:
            band_y = ((wy + _BAND_PERIOD_Y * 0.5) % _BAND_PERIOD_Y) - (_BAND_PERIOD_Y * 0.5)
            half_t = cfg.band_thickness * 0.5
            best_b_id: int | None = None
            best_dist = float("inf")
            for b_id, center in zip(cfg.band_order, cfg.band_y_centers, strict=True):
                raw_d = abs((band_y - center) % _BAND_PERIOD_Y)
                d = min(raw_d, _BAND_PERIOD_Y - raw_d)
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
    cfg = _get_biome_config(world_bundle)
    return _tile_biome(x, y, world_seed, cfg)


def get_chunk_biome_grid(
    coord: ChunkCoord,
    world_bundle: ServerWorldBundle | None,
    world_seed: int,
) -> bytes:
    """Return 1024-byte (32x32 uint8, row-major `ly * 32 + lx`) per-tile biome IDs for `coord`."""
    cfg = _get_biome_config(world_bundle)
    base_x = coord[0] * CHUNK_SIZE
    base_y = coord[1] * CHUNK_SIZE
    buf = bytearray(CHUNK_SIZE * CHUNK_SIZE)
    for ly in range(CHUNK_SIZE):
        wy = base_y + ly
        row_off = ly * CHUNK_SIZE
        for lx in range(CHUNK_SIZE):
            buf[row_off + lx] = _tile_biome(base_x + lx, wy, world_seed, cfg) & 0xFF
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


def _has_blocking_conflict(
    grid: ChunkGrid,
    world_objects: dict[int, ServerObjectDef],
    wx: int,
    wy: int,
    l_rad: int,
    r_rad: int,
) -> bool:
    """Check cross-chunk and wide-blocking clearance around `(wx, wy)` to prevent sealing paths."""
    span_l = max(1, l_rad + 1)
    span_r = max(1, r_rad + 1)
    for dy in (-1, 0, 1):
        ny = wy + dy
        for dx in range(-span_l, span_r + 1):
            if dx == 0 and dy == 0:
                continue
            st = grid.get_tile(wx + dx, ny)
            if st.object_id <= 0:
                continue
            obj = world_objects.get(st.object_id)
            if obj is not None and obj.blocks_walking:
                return True
    # Also check if a wide obstacle farther left/right reaches into `[wx - l_rad, wx + r_rad]`
    for r in range(span_l + 1, span_l + 4):
        st = grid.get_tile(wx - r, wy)
        if st.object_id > 0:
            obj = world_objects.get(st.object_id)
            if obj is not None and obj.blocks_walking and obj.right_blocking_radius >= r - l_rad:
                return True
    for r in range(span_r + 1, span_r + 4):
        st = grid.get_tile(wx + r, wy)
        if st.object_id > 0:
            obj = world_objects.get(st.object_id)
            if obj is not None and obj.blocks_walking and obj.left_blocking_radius >= r - r_rad:
                return True
    return False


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
    cfg = _get_biome_config(world_bundle)
    if not cfg.cdf_by_biome and not cfg.grid_placements:
        return True

    cx, cy = coord
    base_x = cx * CHUNK_SIZE
    base_y = cy * CHUNK_SIZE
    world_objs = world_bundle.objects

    # 1. Deterministic periodic `gridPlacement` resources (springs, iron, tar, waystones)
    for spec in cfg.grid_placements:
        cell_x0 = math.floor(base_x / spec.gx)
        cell_x1 = math.floor((base_x + CHUNK_SIZE - 1) / spec.gx)
        cell_y0 = math.floor(base_y / spec.gy)
        cell_y1 = math.floor((base_y + CHUNK_SIZE - 1) / spec.gy)
        for cy_cell in range(cell_y0, cell_y1 + 1):
            for cx_cell in range(cell_x0, cell_x1 + 1):
                base_h = _mix64(
                    (world_seed ^ (spec.obj_id * 0x517CC1B7))
                    ^ ((cx_cell * 0x9E3779B9) & 0xFFFFFFFFFFFFFFFF)
                    ^ ((cy_cell * 0x85EBCA6B) & 0xFFFFFFFFFFFFFFFF)
                )
                for attempt in range(16):
                    h_x = (
                        base_h if attempt == 0 else _mix64(base_h ^ (attempt * 0x9E3779B97F4A7C15))
                    )
                    h_y = _mix64(h_x ^ 0xD6E8FEB86659FD93)
                    tx = cx_cell * spec.gx + (h_x % spec.gx)
                    ty = cy_cell * spec.gy + (h_y % spec.gy)
                    if tx == 0 and ty == 0:
                        continue
                    lx = tx - base_x
                    ly = ty - base_y
                    in_chunk = 0 <= lx < CHUNK_SIZE and 0 <= ly < CHUNK_SIZE
                    tile_biome = (
                        biome_grid[ly * CHUNK_SIZE + lx]
                        if in_chunk
                        else _tile_biome(tx, ty, world_seed, cfg)
                    )
                    if spec.biomes and tile_biome not in spec.biomes:
                        continue
                    if not in_chunk:
                        break
                    if grid.get_tile(tx, ty).object_id != 0:
                        continue
                    if spec.blocks_walking and _has_blocking_conflict(
                        grid,
                        world_objs,
                        tx,
                        ty,
                        spec.left_blocking_radius,
                        spec.right_blocking_radius,
                    ):
                        continue
                    grid.set_tile(tx, ty, TileState(object_id=spec.obj_id), mark_dirty=False)
                    break

    if not cfg.cdf_by_biome:
        return True

    # 2. Normalized per-biome natural objects modulated by low-frequency clustering noise
    chunk_seed = _mix64(
        (world_seed & 0xFFFFFFFFFFFFFFFF)
        ^ ((cx * 0x9E3779B9) & 0xFFFFFFFFFFFFFFFF)
        ^ ((cy * 0x85EBCA6B) & 0xFFFFFFFFFFFFFFFF)
    )
    rng = random.Random(chunk_seed)  # noqa: S311
    cluster_seed = world_seed ^ 0x2C1B3C6D

    for ly in range(CHUNK_SIZE):
        wy = base_y + ly
        row_off = ly * CHUNK_SIZE
        for lx in range(CHUNK_SIZE):
            wx = base_x + lx
            if wx == 0 and wy == 0:
                continue
            if grid.get_tile(wx, wy).object_id != 0:
                continue
            biome = biome_grid[row_off + lx]
            cdf_entry = cfg.cdf_by_biome.get(biome)
            if not cdf_entry:
                continue
            target_density = _TARGET_BIOME_DENSITY.get(biome, _DEFAULT_TARGET_DENSITY)
            cluster = _value_noise_2d(wx / 10.0, wy / 10.0, cluster_seed)
            spawn_prob = min(0.30, target_density * (0.5 + cluster))
            if rng.random() >= spawn_prob:
                continue
            thresholds, items = cdf_entry
            idx = bisect.bisect_right(thresholds, rng.random())
            oid, blocks_walk, l_rad, r_rad = items[min(len(items) - 1, idx)]
            if blocks_walk and _has_blocking_conflict(grid, world_objs, wx, wy, l_rad, r_rad):
                continue
            grid.set_tile(wx, wy, TileState(object_id=oid), mark_dirty=False)
    return True
