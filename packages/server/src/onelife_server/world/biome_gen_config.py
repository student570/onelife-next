"""Biome configuration parsing, CDF tables, gridPlacement specs, and bundle cache."""

from __future__ import annotations

import math
import re
import threading
import weakref
from dataclasses import dataclass, field

from onelife_schema import ServerObjectDef, ServerWorldBundle

DEFAULT_BIOMES: tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)
GRID_PLACEMENT_RE = re.compile(r"gridPlacement(\d+)(?:,(\d+))?")
TARGET_BIOME_DENSITY: dict[int, float] = {
    0: 0.15,  # Grassland
    1: 0.14,  # Swamp
    2: 0.16,  # Yellow Prairie
    3: 0.16,  # Badlands
    4: 0.12,  # Arctic / Tundra
    5: 0.12,  # Desert
    6: 0.18,  # Jungle
}
DEFAULT_TARGET_DENSITY: float = 0.15
NOISE_SIGMA_SQRT2: float = 0.135 * math.sqrt(2.0)
ORIGIN_TEMPERATE_RADIUS_SQ: int = 24 * 24
BAND_PERIOD_Y: float = 800.0
HALF_BAND_PERIOD_Y: float = BAND_PERIOD_Y * 0.5
INV_2_53: float = 1.0 / float(1 << 53)
DENSITY_TABLE_256: tuple[float, ...] = tuple(
    TARGET_BIOME_DENSITY.get(b, DEFAULT_TARGET_DENSITY) for b in range(256)
)


@dataclass(frozen=True)
class GridPlacementSpec:
    obj_id: int
    gx: int
    gy: int
    biomes: frozenset[int]
    blocks_walking: bool
    left_blocking_radius: int
    right_blocking_radius: int


# Each biome CDF entry: `(thresholds, items)` where item is `(oid, blocks_walking, l_rad, r_rad)`.
BiomeCdfEntry = tuple[tuple[float, ...], tuple[tuple[int, bool, int, int], ...]]


@dataclass(frozen=True)
class BiomeConfig:
    biome_order: tuple[int, ...]
    weight_cdf: tuple[float, ...]
    special_biomes: frozenset[int]
    temperate_biomes: tuple[int, ...]
    band_order: tuple[int, ...]
    band_y_centers: tuple[float, ...]
    band_thickness: float
    cdf_by_biome: dict[int, BiomeCdfEntry]
    grid_placements: tuple[GridPlacementSpec, ...]
    use_content_bands: bool
    band_pairs: tuple[tuple[int, float], ...] = ()
    half_band_thickness: float = 0.0
    cdf_table: tuple[BiomeCdfEntry | None, ...] = ()
    blocking_radii: dict[int, tuple[int, int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (
            not self.band_pairs
            and self.band_order
            and len(self.band_order) == len(self.band_y_centers)
        ):
            object.__setattr__(
                self, "band_pairs", tuple(zip(self.band_order, self.band_y_centers, strict=True))
            )
        if self.half_band_thickness <= 0.0 and self.band_thickness > 0.0:
            object.__setattr__(self, "half_band_thickness", self.band_thickness * 0.5)
        if not self.cdf_table:
            if not self.cdf_by_biome:
                object.__setattr__(self, "cdf_table", EMPTY_CDF_TABLE)
            else:
                tbl: list[BiomeCdfEntry | None] = [None] * 256
                for b, entry in self.cdf_by_biome.items():
                    if 0 <= b < 256:
                        tbl[b] = entry
                object.__setattr__(self, "cdf_table", tuple(tbl))


BUNDLE_BIOME_CACHE_LOCK = threading.Lock()
BUNDLE_BIOME_CACHE: weakref.WeakKeyDictionary[ServerWorldBundle, BiomeConfig] = (
    weakref.WeakKeyDictionary()
)
BUNDLE_BIOME_FALLBACK: dict[int, tuple[ServerWorldBundle, BiomeConfig]] = {}
EMPTY_CDF_TABLE: tuple[BiomeCdfEntry | None, ...] = (None,) * 256


def get_setting(settings: dict[str, str], filename: str) -> str:
    return settings.get(filename) or settings.get(filename.removesuffix(".ini")) or ""


def parse_int_lines(raw: str) -> tuple[int, ...]:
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


def parse_float_lines(raw: str) -> tuple[float, ...]:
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


def build_weight_cdf(weights: tuple[float, ...], count: int) -> tuple[float, ...]:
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


def build_biome_config(world_bundle: ServerWorldBundle | None) -> BiomeConfig:
    if world_bundle is None:
        return BiomeConfig(
            biome_order=DEFAULT_BIOMES,
            weight_cdf=build_weight_cdf((), len(DEFAULT_BIOMES)),
            special_biomes=frozenset({4, 5, 6}),
            temperate_biomes=(0, 1, 2, 3),
            band_order=(),
            band_y_centers=(),
            band_pairs=(),
            band_thickness=200.0,
            half_band_thickness=100.0,
            cdf_by_biome={},
            cdf_table=EMPTY_CDF_TABLE,
            blocking_radii={},
            grid_placements=(),
            use_content_bands=False,
        )

    cs = world_bundle.content_settings
    order = parse_int_lines(get_setting(cs, "biomeOrder.ini"))
    weights = parse_float_lines(get_setting(cs, "biomeWeights.ini"))
    special = frozenset(parse_int_lines(get_setting(cs, "specialBiomes.ini")))
    band_order = parse_int_lines(get_setting(cs, "specialBiomeBandOrder.ini"))
    band_centers = parse_float_lines(get_setting(cs, "specialBiomeBandYCenter.ini"))
    thick_vals = parse_float_lines(get_setting(cs, "specialBiomeBandThickness.ini"))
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
        order = tuple(sorted(merged)) if merged else DEFAULT_BIOMES

    temperate = tuple(b for b in order if b not in special and b <= 3)
    if not temperate:
        temperate = tuple(b for b in order if b not in special) or order

    raw_by_biome: dict[int, list[ServerObjectDef]] = {}
    grid_specs: list[GridPlacementSpec] = []
    blocking_radii: dict[int, tuple[int, int]] = {}
    for obj in world_bundle.objects.values():
        if obj.blocks_walking:
            blocking_radii[obj.id] = (obj.left_blocking_radius, obj.right_blocking_radius)
        m = GRID_PLACEMENT_RE.search(obj.raw_description)
        if m is not None:
            gx = max(4, int(m.group(1)))
            gy = max(4, int(m.group(2))) if m.group(2) is not None else gx
            grid_specs.append(
                GridPlacementSpec(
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

    cdf_by_biome: dict[int, BiomeCdfEntry] = {}
    cdf_list: list[BiomeCdfEntry | None] = [None] * 256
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
        entry: BiomeCdfEntry = (tuple(thresholds), tuple(items))
        cdf_by_biome[b] = entry
        if 0 <= b < 256:
            cdf_list[b] = entry

    eff_band_order = band_order if use_content_bands else ()
    eff_band_centers = band_centers if use_content_bands else ()
    return BiomeConfig(
        biome_order=order,
        weight_cdf=build_weight_cdf(weights, len(order)),
        special_biomes=special,
        temperate_biomes=temperate,
        band_order=eff_band_order,
        band_y_centers=eff_band_centers,
        band_pairs=tuple(zip(eff_band_order, eff_band_centers, strict=True)),
        band_thickness=band_thickness,
        half_band_thickness=band_thickness * 0.5,
        cdf_by_biome=cdf_by_biome,
        cdf_table=tuple(cdf_list),
        blocking_radii=blocking_radii,
        grid_placements=tuple(grid_specs),
        use_content_bands=use_content_bands,
    )


DEFAULT_BIOME_CONFIG: BiomeConfig = build_biome_config(None)


def get_biome_config(world_bundle: ServerWorldBundle | None) -> BiomeConfig:
    if world_bundle is None:
        return DEFAULT_BIOME_CONFIG
    bid = id(world_bundle)
    with BUNDLE_BIOME_CACHE_LOCK:
        try:
            cached = BUNDLE_BIOME_CACHE.get(world_bundle)
            if cached is not None:
                return cached
        except TypeError:
            fb = BUNDLE_BIOME_FALLBACK.get(bid)
            if fb is not None and fb[0] is world_bundle:
                return fb[1]

    cfg = build_biome_config(world_bundle)
    with BUNDLE_BIOME_CACHE_LOCK:
        try:
            BUNDLE_BIOME_CACHE[world_bundle] = cfg
        except TypeError:
            if len(BUNDLE_BIOME_FALLBACK) >= 32:
                BUNDLE_BIOME_FALLBACK.clear()
            BUNDLE_BIOME_FALLBACK[bid] = (world_bundle, cfg)
    return cfg
