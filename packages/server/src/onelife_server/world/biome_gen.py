"""Deterministic biome mapping and lazy chunk resource generation."""

from __future__ import annotations

import hashlib
import random

from onelife_schema import ServerObjectDef, ServerWorldBundle

from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkCoord, ChunkGrid, TileState

_DEFAULT_BIOMES: tuple[int, ...] = (0, 1, 2, 3, 4)

# Cache `(available_biomes, candidates_by_biome)` keyed by `id(world_bundle)`.
# Each candidate entry is `(obj, normalized_cumulative_prob)` for O(1) biome lookup.
_BiomeCacheEntry = tuple[tuple[int, ...], dict[int, tuple[tuple[int, float], ...]]]
_BUNDLE_BIOME_CACHE: dict[int, tuple[ServerWorldBundle, _BiomeCacheEntry]] = {}


def _get_biome_cache(world_bundle: ServerWorldBundle | None) -> _BiomeCacheEntry:
    if world_bundle is None:
        return (_DEFAULT_BIOMES, {})
    bid = id(world_bundle)
    cached = _BUNDLE_BIOME_CACHE.get(bid)
    if cached is not None and cached[0] is world_bundle:
        return cached[1]
    available = (
        tuple(sorted(world_bundle.ground_heat.keys()))
        if world_bundle.ground_heat
        else _DEFAULT_BIOMES
    )
    raw_by_biome: dict[int, list[ServerObjectDef]] = {}
    for obj in world_bundle.objects.values():
        if obj.map_chance > 0.0 and obj.biomes:
            for b in obj.biomes:
                raw_by_biome.setdefault(b, []).append(obj)
    cdf_by_biome: dict[int, tuple[tuple[int, float], ...]] = {}
    for b, lst in raw_by_biome.items():
        lst.sort(key=lambda o: o.id)
        weights = [o.map_chance * 0.05 for o in lst]
        total = sum(weights)
        scale = 1.0 / total if total > 1.0 else 1.0
        acc = 0.0
        cdf: list[tuple[int, float]] = []
        for obj, w in zip(lst, weights, strict=True):
            acc += w * scale
            cdf.append((obj.id, acc))
        cdf_by_biome[b] = tuple(cdf)
    if len(_BUNDLE_BIOME_CACHE) > 64:
        _BUNDLE_BIOME_CACHE.clear()
    entry: _BiomeCacheEntry = (available, cdf_by_biome)
    _BUNDLE_BIOME_CACHE[bid] = (world_bundle, entry)
    return entry


def _region_biome(rx: int, ry: int, world_seed: int, available: tuple[int, ...]) -> int:
    digest = hashlib.blake2b(
        f"{world_seed}:{rx}:{ry}".encode("ascii"),
        digest_size=8,
    ).digest()
    return available[int.from_bytes(digest, "little") % len(available)]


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
    if not grid.has_biome_quads(coord):
        grid.set_chunk_biome_quads(coord, get_chunk_biome_quads(coord, world_bundle, world_seed))
    if grid.has_chunk(coord):
        return False

    grid.ensure_chunk(coord)
    _available, cdf_by_biome = _get_biome_cache(world_bundle)
    if not cdf_by_biome:
        return True

    cx, cy = coord
    base_x = cx * CHUNK_SIZE
    base_y = cy * CHUNK_SIZE
    q00, q10, q01, q11 = get_chunk_biome_quads(coord, world_bundle, world_seed)
    quad_biomes = ((q00, q10), (q01, q11))
    seed_bytes = hashlib.blake2b(
        f"{world_seed}:chunk:{cx}:{cy}".encode("ascii"), digest_size=8
    ).digest()
    rng = random.Random(int.from_bytes(seed_bytes, "little"))  # noqa: S311

    for ly in range(CHUNK_SIZE):
        wy = base_y + ly
        qy = 0 if ly < 16 else 1
        for lx in range(CHUNK_SIZE):
            wx = base_x + lx
            if 0 <= wx <= 6 and 0 <= wy <= 2:
                continue
            biome = quad_biomes[qy][0 if lx < 16 else 1]
            cdf = cdf_by_biome.get(biome)
            if not cdf:
                continue
            roll = rng.random()
            for oid, threshold in cdf:
                if roll < threshold:
                    grid.set_tile(wx, wy, TileState(object_id=oid))
                    break
    return True
