"""Deterministic per-tile continuous biome mapping, latitude bands, gridPlacement & chunk gen."""

from __future__ import annotations

from onelife_server.world.biome_gen_chunk import (
    generate_chunk_if_absent,
)
from onelife_server.world.biome_gen_chunk import (
    has_blocking_conflict as _has_blocking_conflict,
)
from onelife_server.world.biome_gen_config import (
    BAND_PERIOD_Y as _BAND_PERIOD_Y,
)
from onelife_server.world.biome_gen_config import (
    BUNDLE_BIOME_CACHE as _BUNDLE_BIOME_CACHE,
)
from onelife_server.world.biome_gen_config import (
    BUNDLE_BIOME_CACHE_LOCK as _BUNDLE_BIOME_CACHE_LOCK,
)
from onelife_server.world.biome_gen_config import (
    BUNDLE_BIOME_FALLBACK as _BUNDLE_BIOME_FALLBACK,
)
from onelife_server.world.biome_gen_config import (
    DEFAULT_BIOME_CONFIG as _DEFAULT_BIOME_CONFIG,
)
from onelife_server.world.biome_gen_config import (
    DEFAULT_BIOMES as _DEFAULT_BIOMES,
)
from onelife_server.world.biome_gen_config import (
    DEFAULT_TARGET_DENSITY as _DEFAULT_TARGET_DENSITY,
)
from onelife_server.world.biome_gen_config import (
    DENSITY_TABLE_256 as _DENSITY_TABLE_256,
)
from onelife_server.world.biome_gen_config import (
    EMPTY_CDF_TABLE as _EMPTY_CDF_TABLE,
)
from onelife_server.world.biome_gen_config import (
    GRID_PLACEMENT_RE as _GRID_PLACEMENT_RE,
)
from onelife_server.world.biome_gen_config import (
    HALF_BAND_PERIOD_Y as _HALF_BAND_PERIOD_Y,
)
from onelife_server.world.biome_gen_config import (
    INV_2_53 as _INV_2_53,
)
from onelife_server.world.biome_gen_config import (
    NOISE_SIGMA_SQRT2 as _NOISE_SIGMA_SQRT2,
)
from onelife_server.world.biome_gen_config import (
    ORIGIN_TEMPERATE_RADIUS_SQ as _ORIGIN_TEMPERATE_RADIUS_SQ,
)
from onelife_server.world.biome_gen_config import (
    TARGET_BIOME_DENSITY as _TARGET_BIOME_DENSITY,
)
from onelife_server.world.biome_gen_config import (
    BiomeCdfEntry as _BiomeCdfEntry,
)
from onelife_server.world.biome_gen_config import (
    BiomeConfig as _BiomeConfig,
)
from onelife_server.world.biome_gen_config import (
    GridPlacementSpec as _GridPlacementSpec,
)
from onelife_server.world.biome_gen_config import (
    build_biome_config as _build_biome_config,
)
from onelife_server.world.biome_gen_config import (
    build_weight_cdf as _build_weight_cdf,
)
from onelife_server.world.biome_gen_config import (
    get_biome_config as _get_biome_config,
)
from onelife_server.world.biome_gen_config import (
    get_setting as _get_setting,
)
from onelife_server.world.biome_gen_config import (
    parse_float_lines as _parse_float_lines,
)
from onelife_server.world.biome_gen_config import (
    parse_int_lines as _parse_int_lines,
)
from onelife_server.world.biome_gen_noise import (
    build_noise_lattice as _build_noise_lattice,
)
from onelife_server.world.biome_gen_noise import (
    derive_biome_quads_from_grid,
    get_biome,
    get_chunk_biome_grid,
    get_chunk_biome_quads,
)
from onelife_server.world.biome_gen_noise import (
    hash_unit as _hash_unit,
)
from onelife_server.world.biome_gen_noise import (
    mix64 as _mix64,
)
from onelife_server.world.biome_gen_noise import (
    tile_biome as _tile_biome,
)
from onelife_server.world.biome_gen_noise import (
    value_noise_2d as _value_noise_2d,
)

__all__ = [
    "_BAND_PERIOD_Y",
    "_BUNDLE_BIOME_CACHE",
    "_BUNDLE_BIOME_CACHE_LOCK",
    "_BUNDLE_BIOME_FALLBACK",
    "_DEFAULT_BIOMES",
    "_DEFAULT_BIOME_CONFIG",
    "_DEFAULT_TARGET_DENSITY",
    "_DENSITY_TABLE_256",
    "_EMPTY_CDF_TABLE",
    "_GRID_PLACEMENT_RE",
    "_HALF_BAND_PERIOD_Y",
    "_INV_2_53",
    "_NOISE_SIGMA_SQRT2",
    "_ORIGIN_TEMPERATE_RADIUS_SQ",
    "_TARGET_BIOME_DENSITY",
    "_BiomeCdfEntry",
    "_BiomeConfig",
    "_GridPlacementSpec",
    "_build_biome_config",
    "_build_noise_lattice",
    "_build_weight_cdf",
    "_get_biome_config",
    "_get_setting",
    "_has_blocking_conflict",
    "_hash_unit",
    "_mix64",
    "_parse_float_lines",
    "_parse_int_lines",
    "_tile_biome",
    "_value_noise_2d",
    "derive_biome_quads_from_grid",
    "generate_chunk_if_absent",
    "get_biome",
    "get_chunk_biome_grid",
    "get_chunk_biome_quads",
]
