"""Canonical immutable msgspec.Struct schemas for compiled OneLifeData7 assets.

Immutability contract:
- All structs use `frozen=True` so field attributes cannot be reassigned after decode.
- Nested `dict` fields (e.g. `I18nBundle.*`, `CompiledAssetManifest.file_sha256`,
  `CompiledAssetBundle.*`) are logically read-only after load and MUST NOT be mutated
  in place by consumers. Use `as_readonly_mapping` when exposing read-only views.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from types import MappingProxyType

import msgspec

_HEX_CHARS: frozenset[str] = frozenset("0123456789abcdefABCDEF")


def as_readonly_mapping[K, V](mapping: Mapping[K, V]) -> MappingProxyType[K, V]:
    """Return a read-only MappingProxyType view over an asset bundle dictionary."""
    return MappingProxyType(mapping)


def validate_safe_rel_path(path: str, field_name: str = "rel_path") -> str:
    """Validate a safe relative POSIX path (no empty, absolute, drive, backslash, '..' or ctl)."""
    if not path or not path.strip():
        raise ValueError(f"{field_name}: relative path must be non-empty")
    if path.startswith("/") or "\\" in path or "\x00" in path or "\r" in path or "\n" in path:
        raise ValueError(f"{field_name}={path!r}: unsafe relative path")
    parts = path.split("/")
    if ":" in parts[0] or any(seg in ("", ".", "..") for seg in parts):
        raise ValueError(f"{field_name}={path!r}: invalid path segment or traversal")
    return path


def validate_sha256_hex(digest: str, field_name: str = "sha256") -> str:
    """Validate that a SHA-256 digest is exactly 64 hexadecimal characters."""
    if len(digest) != 64 or any(ch not in _HEX_CHARS for ch in digest):
        raise ValueError(f"{field_name}={digest!r}: must be a 64-character hex SHA-256 digest")
    return digest


class SpriteMeta(msgspec.Struct, frozen=True):
    """Metadata for a single sprite from sprites/*.txt plus optional sprites_hd."""

    id: int
    tag: str
    multiplicative_blend: bool
    center_anchor_x: int
    center_anchor_y: int
    no_flip: bool = False
    remappable: bool = True
    remap_target: bool = True
    author_tag: str | None = None
    has_hd_png: bool = False
    hd_scale: float = 1.0


class SpriteLayer(msgspec.Struct, frozen=True):
    """One sprite layer inside an ObjectDef."""

    sprite_id: int
    x: float
    y: float
    rot: float
    h_flip: bool
    r: float
    g: float
    b: float
    age_start: float
    age_end: float
    parent: int
    invis_holding: bool
    invis_worn: int
    behind_slots: bool
    invis_contained: int = 0
    behind_player: bool = False
    additive_blend: bool = False
    use_vanish: bool = False
    use_appear: bool = False


class ObjectSlot(msgspec.Struct, frozen=True):
    """Container slot placement on an ObjectDef."""

    x: float
    y: float
    vertical: bool
    parent_layer: int


class ObjectTags(msgspec.Struct, frozen=True):
    """Declarative behavior tags extracted from object description/flags."""

    raw_description: str
    base_name: str
    inline_tags: tuple[str, ...] = ()
    biomes: tuple[int, ...] = ()
    permanent: bool = False
    min_pickup_age: int = 3
    max_pickup_age: int = -1
    no_flip: bool = False
    side_access: bool = False
    containable: bool = False
    contain_size: float = 1.0
    vert_slot_rot: float = 0.0
    held_in_hand: bool = False
    rideable: bool = False
    blocks_walking: bool = False
    left_blocking_radius: int = 0
    right_blocking_radius: int = 0
    draw_behind_player: bool = False
    wall_layer: bool = False
    floor: bool = False
    floor_hugging: bool = False
    home_marker: bool = False
    death_marker: bool = False
    is_person: bool = False
    race: int = 0
    person_no_spawn: bool = False
    male: bool = False
    apocalypse_trigger: bool = False
    monument_step: bool = False
    monument_done: bool = False
    monument_call: bool = False
    become_use_target: int = -1
    var_is_numeral: bool = False
    use_var_serial_numbers: bool = False
    is_variable_hidden: bool = False
    yum_parent_id: int = -1
    road_parent_id: int = -1
    alcohol: int = 0
    written: bool = False
    writable: bool = False
    may_have_metadata: bool = False
    force_biome: int = -1
    normal_only: bool = False
    never_drop: bool = False
    hungry_work_cost: int = 0
    can_fly: bool = False
    use_on_contained: bool = False
    cont_tags: tuple[str, ...] = ()


class ObjectDef(msgspec.Struct, frozen=True):
    """Compiled object definition including synthesized useDummy / variableDummy records."""

    id: int
    tags: ObjectTags
    map_chance: float
    heat_value: int
    r_value: float
    food_value: int
    speed_mult: float
    held_offset_x: float
    held_offset_y: float
    clothing: str
    clothing_offset_x: float
    clothing_offset_y: float
    deadly_distance: int
    use_distance: int
    num_slots: int
    slot_size: float
    slot_time_stretch: float
    slots_locked: bool
    slots: tuple[ObjectSlot, ...]
    num_uses: int
    use_chance: float
    layers: tuple[SpriteLayer, ...]
    creation_sound: str = ""
    using_sound: str = ""
    eating_sound: str = ""
    decay_sound: str = ""
    creation_sound_initial_only: bool = False
    creation_sound_force: bool = False
    cached_height: int = -1
    author_tag: str | None = None
    is_use_dummy: bool = False
    use_dummy_parent: int = 0
    use_dummy_index: int = -1
    use_dummy_ids: tuple[int, ...] = ()
    is_variable_dummy: bool = False
    variable_dummy_parent: int = 0
    variable_dummy_index: int = -1
    variable_dummy_ids: tuple[int, ...] = ()
    head_indices: tuple[int, ...] = ()
    body_indices: tuple[int, ...] = ()
    back_foot_indices: tuple[int, ...] = ()
    front_foot_indices: tuple[int, ...] = ()


class CategoryDef(msgspec.Struct, frozen=True):
    """Category / Pattern / ProbabilitySet definition from categories/*.txt."""

    parent_id: int
    is_pattern: bool
    is_probability_set: bool
    object_ids: tuple[int, ...]
    object_weights: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.object_weights) != len(self.object_ids):
            raise ValueError(
                f"CategoryDef(parent_id={self.parent_id}): object_weights length "
                f"({len(self.object_weights)}) != object_ids length ({len(self.object_ids)})"
            )
        for idx, weight in enumerate(self.object_weights):
            if isinstance(weight, bool) or not math.isfinite(weight) or weight < 0.0:
                raise ValueError(
                    f"CategoryDef(parent_id={self.parent_id}): invalid weight[{idx}]={weight}"
                )


class TransitionRule(msgspec.Struct, frozen=True):
    """Compiled transition rule after category, pattern, generic-use, useDummy & var expansion."""

    actor: int
    target: int
    new_actor: int
    new_target: int
    auto_decay_seconds: int
    epoch_auto_decay: int
    actor_min_use_fraction: float
    target_min_use_fraction: float
    reverse_use_actor: bool
    reverse_use_target: bool
    no_use_actor: bool
    no_use_target: bool
    last_use_actor: bool
    last_use_target: bool
    move: int
    desired_move_dist: int
    actor_change_chance: float = 1.0
    target_change_chance: float = 1.0
    new_actor_no_change: int = -1
    new_target_no_change: int = -1
    comment: str = ""
    author_tag: str | None = None
    source_kind: str = "authored"


class AnimationSound(msgspec.Struct, frozen=True):
    """Sound trigger bound to an animation."""

    sound_spec: str
    repeat_per_sec: float
    repeat_phase: float
    age_start: float
    age_end: float
    footstep: int


class AnimationTrack(msgspec.Struct, frozen=True):
    """Single sprite or slot keyframe oscillation track inside AnimationDef."""

    offset_x: float
    offset_y: float
    start_pause_sec: float
    x_osc_per_sec: float
    x_amp: float
    x_phase: float
    y_osc_per_sec: float
    y_amp: float
    y_phase: float
    rot_center_x: float
    rot_center_y: float
    rot_per_sec: float
    rot_phase: float
    rock_osc_per_sec: float
    rock_amp: float
    rock_phase: float
    duration_sec: float
    pause_sec: float
    fade_osc_per_sec: float
    fade_hardness: float
    fade_min: float
    fade_max: float
    fade_phase: float


class AnimationDef(msgspec.Struct, frozen=True):
    """Parsed animation record from animations/*.txt."""

    object_id: int
    anim_type: int
    extra_index: int
    random_start_phase: bool
    force_zero_start: bool
    sounds: tuple[AnimationSound, ...]
    sprite_tracks: tuple[AnimationTrack, ...]
    slot_tracks: tuple[AnimationTrack, ...]
    author_tag: str = ""


class AtlasEntry(msgspec.Struct, frozen=True):
    """Packed sprite UV rectangle inside a PNG texture atlas."""

    sprite_id: int
    atlas_index: int
    x: int
    y: int
    width: int
    height: int
    u0: float
    v0: float
    u1: float
    v1: float
    source_kind: str
    scale: float = 1.0


def validate_atlas_entry(entry: AtlasEntry) -> None:
    """Validate pixel geometry and normalized UV coordinates of an AtlasEntry."""
    if isinstance(entry.atlas_index, bool) or entry.atlas_index < 0:
        raise ValueError(f"AtlasEntry(sprite_id={entry.sprite_id}): atlas_index must be >= 0")
    if (
        isinstance(entry.x, bool)
        or isinstance(entry.y, bool)
        or isinstance(entry.width, bool)
        or isinstance(entry.height, bool)
        or entry.x < 0
        or entry.y < 0
        or entry.width <= 0
        or entry.height <= 0
    ):
        raise ValueError(
            f"AtlasEntry(sprite_id={entry.sprite_id}): invalid rect "
            f"({entry.x}, {entry.y}, {entry.width}, {entry.height})"
        )
    for name, val in (
        ("u0", entry.u0),
        ("v0", entry.v0),
        ("u1", entry.u1),
        ("v1", entry.v1),
    ):
        if isinstance(val, bool) or not math.isfinite(val) or not (0.0 <= val <= 1.0):
            raise ValueError(
                f"AtlasEntry(sprite_id={entry.sprite_id}): {name}={val} out of [0.0, 1.0]"
            )
    if entry.u0 > entry.u1 or entry.v0 > entry.v1:
        raise ValueError(
            f"AtlasEntry(sprite_id={entry.sprite_id}): inverted UV bounds "
            f"({entry.u0}, {entry.v0})..({entry.u1}, {entry.v1})"
        )
    if not entry.source_kind.strip():
        raise ValueError(f"AtlasEntry(sprite_id={entry.sprite_id}): source_kind must be non-empty")
    if isinstance(entry.scale, bool) or not math.isfinite(entry.scale) or entry.scale <= 0.0:
        raise ValueError(f"AtlasEntry(sprite_id={entry.sprite_id}): invalid scale={entry.scale}")


class SoundAsset(msgspec.Struct, frozen=True):
    """Compiled audio asset metadata (Ogg Vorbis or PCM WAV)."""

    sound_id: int
    rel_path: str
    format: str
    source_ext: str

    def __post_init__(self) -> None:
        validate_safe_rel_path(self.rel_path, f"SoundAsset(sound_id={self.sound_id}).rel_path")


class I18nBundle(msgspec.Struct, frozen=True):
    """Validated localization tables (English, Chinese, and Chinese object names).

    Nested dict attributes are logically immutable after load; do not mutate in place.
    """

    english_ui: dict[str, str]
    chinese_ui: dict[str, str]
    objects_chinese: dict[int, str]


class CompiledAssetManifest(msgspec.Struct, frozen=True):
    """Manifest header with schema version, provenance, counts, and SHA-256 checksums.

    `file_sha256` is logically immutable after load; do not mutate in place.
    """

    asset_schema_version: int
    data_version: int
    source_commit: str
    object_count: int
    authored_object_count: int
    transition_count: int
    authored_transition_count: int
    category_count: int
    animation_count: int
    sprite_count: int
    atlas_pages: tuple[str, ...]
    sound_count: int
    quirks_applied: int
    file_sha256: dict[str, str]


class CompiledAssetBundle(msgspec.Struct, frozen=True):
    """Top-level MessagePack bundle loaded at startup by server and thin client.

    All nested dict attributes are logically immutable after load; do not mutate in place.
    """

    manifest: CompiledAssetManifest
    sprites: dict[int, SpriteMeta]
    objects: dict[int, ObjectDef]
    categories: dict[int, CategoryDef]
    transitions: tuple[TransitionRule, ...]
    animations: tuple[AnimationDef, ...]
    atlas_entries: dict[int, AtlasEntry]
    sounds: dict[int, SoundAsset]
    i18n: I18nBundle


def validate_compiled_asset_bundle(bundle: CompiledAssetBundle) -> None:
    """Validate counts, categories, and atlas invariants of a CompiledAssetBundle."""
    m = bundle.manifest
    expected_counts = (
        ("object_count", m.object_count, len(bundle.objects)),
        ("sprite_count", m.sprite_count, len(bundle.sprites)),
        ("category_count", m.category_count, len(bundle.categories)),
        ("transition_count", m.transition_count, len(bundle.transitions)),
        ("animation_count", m.animation_count, len(bundle.animations)),
        ("sound_count", m.sound_count, len(bundle.sounds)),
    )
    for field_name, declared, actual in expected_counts:
        if declared != actual:
            raise ValueError(
                f"CompiledAssetBundle manifest.{field_name}={declared} != actual {actual}"
            )
    for cat_id, cat in bundle.categories.items():
        if cat.parent_id != cat_id:
            raise ValueError(
                f"CompiledAssetBundle categories[{cat_id}].parent_id={cat.parent_id} mismatch"
            )
        if len(cat.object_weights) != len(cat.object_ids):
            raise ValueError(
                f"CategoryDef(parent_id={cat.parent_id}): object_weights length mismatch"
            )
    for page_idx, page_path in enumerate(m.atlas_pages):
        validate_safe_rel_path(page_path, f"manifest.atlas_pages[{page_idx}]")
    for rel_path, digest in m.file_sha256.items():
        validate_safe_rel_path(rel_path, "manifest.file_sha256.key")
        validate_sha256_hex(digest, f"manifest.file_sha256[{rel_path!r}]")
    for sound_id, sound in bundle.sounds.items():
        if sound.sound_id != sound_id:
            raise ValueError(
                f"CompiledAssetBundle sounds[{sound_id}].sound_id={sound.sound_id} mismatch"
            )
        validate_safe_rel_path(sound.rel_path, f"sounds[{sound_id}].rel_path")
    num_pages = len(m.atlas_pages)
    for sprite_id, entry in bundle.atlas_entries.items():
        if entry.sprite_id != sprite_id:
            raise ValueError(
                f"CompiledAssetBundle atlas_entries[{sprite_id}] "
                f"sprite_id={entry.sprite_id} mismatch"
            )
        validate_atlas_entry(entry)
        if entry.atlas_index >= num_pages:
            raise ValueError(
                f"AtlasEntry(sprite_id={entry.sprite_id}): atlas_index={entry.atlas_index} "
                f"out of range for {num_pages} atlas_pages"
            )
