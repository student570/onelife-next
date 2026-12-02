"""Deterministic smooth-noise biome mapping with latitude climate bands & lazy chunk generation."""

from __future__ import annotations

import bisect
import hashlib
import math
import random
import threading
import weakref

from onelife_schema import ServerObjectDef, ServerWorldBundle

from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkCoord, ChunkGrid, TileState

_DEFAULT_BIOMES: tuple[int, ...] = (0, 1, 2, 3, 4)

# Cache `(sorted_by_heat_biomes, cdf_by_biome)` per ServerWorldBundle.
# Each biome entry is `(thresholds, items)` where `items` is `(obj_id, blocks_walking)` for bisect.
_BiomeCdfEntry = tuple[tuple[float, ...], tuple[tuple[int, bool], ...]]
_BiomeCacheEntry = tuple[tuple[int, ...], dict[int, _BiomeCdfEntry]]
_BUNDLE_BIOME_CACHE_LOCK = threading.Lock()
_BUNDLE_BIOME_CACHE: weakref.WeakKeyDictionary[ServerWorldBundle, _BiomeCacheEntry] = (
    weakref.WeakKeyDictionary()
)
_BUNDLE_BIOME_FALLBACK: dict[int, tuple[ServerWorldBundle, _BiomeCacheEntry]] = {}


def _get_biome_cache(world_bundle: ServerWorldBundle | None) -> _BiomeCacheEntry:
    if world_bundle is None:
        return (_DEFAULT_BIOMES, {})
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

    if world_bundle.ground_heat:
        available = tuple(
            sorted(
                world_bundle.ground_heat.keys(),
                key=lambda b: (world_bundle.ground_heat[b], b),
            )
        )
    else:
        available = _DEFAULT_BIOMES
    raw_by_biome: dict[int, list[ServerObjectDef]] = {}
    for obj in world_bundle.objects.values():
        if math.isfinite(obj.map_chance) and obj.map_chance > 0.0 and obj.biomes:
            for b in obj.biomes:
                raw_by_biome.setdefault(b, []).append(obj)
    cdf_by_biome: dict[int, _BiomeCdfEntry] = {}
    for b, lst in raw_by_biome.items():
        lst.sort(key=lambda o: o.id)
        weights = [o.map_chance * 0.05 for o in lst]
        total = sum(weights)
        scale = 1.0 / total if total > 1.0 else 1.0
        acc = 0.0
        thresholds: list[float] = []
        items: list[tuple[int, bool]] = []
        for obj, w in zip(lst, weights, strict=True):
            acc += w * scale
            thresholds.append(acc)
            items.append((obj.id, obj.blocks_walking))
        cdf_by_biome[b] = (tuple(thresholds), tuple(items))

    entry: _BiomeCacheEntry = (available, cdf_by_biome)
    with _BUNDLE_BIOME_CACHE_LOCK:
        try:
            _BUNDLE_BIOME_CACHE[world_bundle] = entry
        except TypeError:
            if len(_BUNDLE_BIOME_FALLBACK) >= 32:
                _BUNDLE_BIOME_FALLBACK.clear()
            _BUNDLE_BIOME_FALLBACK[bid] = (world_bundle, entry)
    return entry


def _hash_unit(gx: int, gy: int, seed: int) -> float:
    digest = hashlib.blake2b(f"{seed}:{gx}:{gy}".encode("ascii"), digest_size=8).digest()
    return int.from_bytes(digest, "little") / float(1 << 64)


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


def _region_biome(rx: int, ry: int, world_seed: int, available: tuple[int, ...]) -> int:
    """Map 16x16 region `(rx, ry)` using smooth 2-octave value noise + latitude band gradient."""
    if not available:
        return 0
    if len(available) == 1:
        return available[0]
    # Base multi-octave continuous noise (natural biome blobs ~32-64 tiles wide)
    n_coarse = _value_noise_2d(rx / 2.5, ry / 2.5, world_seed)
    n_detail = _hash_unit(rx, ry, world_seed ^ 0x9E3779B9)
    noise_val = 0.72 * n_coarse + 0.28 * n_detail
    # Gentle north-south latitude climate gradient (north=colder, south=warmer)
    lat_shift = max(-0.22, min(0.22, math.sin(ry / 14.0) * 0.22))
    clim = max(0.0, min(0.999999, noise_val + lat_shift))
    idx = int(clim * len(available))
    return available[min(len(available) - 1, max(0, idx))]


def get_biome(
    x: int,
    y: int,
    world_seed: int = 0x5F3759DF,
    world_bundle: ServerWorldBundle | None = None,
) -> int:
    """Deterministically map `(x, y)` to a biome ID present in `world_bundle.ground_heat`."""
    available, _ = _get_biome_cache(world_bundle)
    return _region_biome(x // 16, y // 16, world_seed, available)


def get_chunk_biome_quads(
    coord: ChunkCoord,
    world_bundle: ServerWorldBundle | None,
    world_seed: int,
) -> tuple[int, int, int, int]:
    """Return (q00, q10, q01, q11) biome IDs for the 4 16x16 quadrants of a 32x32 chunk."""
    available, _ = _get_biome_cache(world_bundle)
    cx, cy = coord
    rx0 = cx * 2
    ry0 = cy * 2
    return (
        _region_biome(rx0, ry0, world_seed, available),
        _region_biome(rx0 + 1, ry0, world_seed, available),
        _region_biome(rx0, ry0 + 1, world_seed, available),
        _region_biome(rx0 + 1, ry0 + 1, world_seed, available),
    )


def generate_chunk_if_absent(
    grid: ChunkGrid,
    coord: ChunkCoord,
    world_bundle: ServerWorldBundle,
    world_seed: int,
) -> bool:
    """Lazily generate natural resources for an unpersisted/unvisited chunk.

    Returns True if newly generated, False if already present (from SQLite or prior visit).
    """
    if grid.has_chunk(coord) and grid.has_biome_quads(coord):
        return False
    quads = get_chunk_biome_quads(coord, world_bundle, world_seed)
    if not grid.has_biome_quads(coord):
        grid.set_chunk_biome_quads(coord, quads)
    if grid.has_chunk(coord):
        return False

    grid.ensure_chunk(coord)
    _available, cdf_by_biome = _get_biome_cache(world_bundle)
    if not cdf_by_biome:
        return True

    cx, cy = coord
    base_x = cx * CHUNK_SIZE
    base_y = cy * CHUNK_SIZE
    q00, q10, q01, q11 = quads
    quad_biomes = ((q00, q10), (q01, q11))
    seed_bytes = hashlib.blake2b(
        f"{world_seed}:chunk:{cx}:{cy}".encode("ascii"), digest_size=8
    ).digest()
    rng = random.Random(int.from_bytes(seed_bytes, "little"))  # noqa: S311

    blocking_placed: set[tuple[int, int]] = set()
    for ly in range(CHUNK_SIZE):
        wy = base_y + ly
        qy = 0 if ly < 16 else 1
        for lx in range(CHUNK_SIZE):
            wx = base_x + lx
            if 0 <= wx <= 6 and 0 <= wy <= 2:
                continue
            biome = quad_biomes[qy][0 if lx < 16 else 1]
            cdf_entry = cdf_by_biome.get(biome)
            if not cdf_entry:
                continue
            thresholds, items = cdf_entry
            roll = rng.random()
            idx = bisect.bisect_right(thresholds, roll)
            if idx < len(items):
                oid, blocks_walk = items[idx]
                # Avoid clumping impassable obstacles orthogonally/diagonally
                if blocks_walk and any(
                    (lx + dx, ly + dy) in blocking_placed
                    for dx, dy in ((-1, 0), (0, -1), (-1, -1), (1, -1))
                ):
                    continue
                grid.set_tile(wx, wy, TileState(object_id=oid))
                if blocks_walk:
                    blocking_placed.add((lx, ly))
    return True
