"""Consumer-isolated MessagePack bundle schemas (server_world, client_catalog, client_animations).

Split design guarantees strict separation of concerns:
1. `ServerWorldBundle` (`server_world.msgpack`): gameplay-only simulation state,
   transition lookup rules, categories, and biome ground heat. Zero rendering/audio/i18n.
2. `ClientCatalogBundle` (`client_catalog.msgpack`): visual metadata, base object
   sprite layers, `ClientDummyOverride` delta records for useDummy/variableDummy,
   atlas UVs, sound table, i18n, and ground textures.
3. `ClientAnimationsBundle` (`client_animations.msgpack`): top-level versioned Map-struct
   shell wrapping `CompactAnimationDef` records whose sprite/slot tracks store fixed-order
   23-element IEEE-754 float64 tuples defined by `ANIM_TRACK_FIELD_ORDER`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Literal

import msgspec

from onelife_schema.assets import (
    AnimationSound,
    AnimationTrack,
    AtlasEntry,
    CategoryDef,
    I18nBundle,
    ObjectSlot,
    ObjectTags,
    SoundAsset,
    SpriteLayer,
    SpriteMeta,
    TransitionRule,
    validate_safe_rel_path,
    validate_sha256_hex,
)

# Named tuple indices for ClientCatalogBundle.transitions 4-tuple hints.
TRANSITION_HINT_ACTOR: int = 0
TRANSITION_HINT_TARGET: int = 1
TRANSITION_HINT_NEW_ACTOR: int = 2
TRANSITION_HINT_NEW_TARGET: int = 3

# Canonical 23-float64 track tuple layout for CompactAnimationDef.sprite_tracks / slot_tracks.
# Evolution rule: appending new elements or changing semantics MUST increment
# `ANIM_TRACK_SCHEMA_VERSION` and `CLIENT_ANIMATIONS_SCHEMA_VERSION`.
ANIM_TRACK_FIELD_ORDER: tuple[str, ...] = (
    "offset_x",
    "offset_y",
    "start_pause_sec",
    "x_osc_per_sec",
    "x_amp",
    "x_phase",
    "y_osc_per_sec",
    "y_amp",
    "y_phase",
    "rot_center_x",
    "rot_center_y",
    "rot_per_sec",
    "rot_phase",
    "rock_osc_per_sec",
    "rock_amp",
    "rock_phase",
    "duration_sec",
    "pause_sec",
    "fade_osc_per_sec",
    "fade_hardness",
    "fade_min",
    "fade_max",
    "fade_phase",
)
ANIM_TRACK_FIELD_COUNT: int = len(ANIM_TRACK_FIELD_ORDER)


def _validate_track_floats(values: Sequence[float]) -> tuple[float, ...]:
    if len(values) != ANIM_TRACK_FIELD_COUNT:
        raise ValueError(f"Expected {ANIM_TRACK_FIELD_COUNT} floats per track, got {len(values)}")
    out: list[float] = []
    for idx, val in enumerate(values):
        if (
            isinstance(val, bool)
            or not isinstance(val, (int, float))  # pyright: ignore[reportUnnecessaryIsInstance]
            or not math.isfinite(val)
        ):
            field_name = ANIM_TRACK_FIELD_ORDER[idx]
            raise ValueError(
                f"AnimationTrack field {field_name}={val!r} is not a finite IEEE-754 float64"
            )
        out.append(float(val))
    return tuple(out)


def pack_animation_track(track: AnimationTrack) -> tuple[float, ...]:
    """Pack an AnimationTrack into the canonical 23-element finite IEEE-754 float64 tuple."""
    return _validate_track_floats(
        (
            track.offset_x,
            track.offset_y,
            track.start_pause_sec,
            track.x_osc_per_sec,
            track.x_amp,
            track.x_phase,
            track.y_osc_per_sec,
            track.y_amp,
            track.y_phase,
            track.rot_center_x,
            track.rot_center_y,
            track.rot_per_sec,
            track.rot_phase,
            track.rock_osc_per_sec,
            track.rock_amp,
            track.rock_phase,
            track.duration_sec,
            track.pause_sec,
            track.fade_osc_per_sec,
            track.fade_hardness,
            track.fade_min,
            track.fade_max,
            track.fade_phase,
        )
    )


def unpack_animation_track(values: Sequence[float]) -> AnimationTrack:
    """Unpack a 23-element finite float64 sequence into an AnimationTrack."""
    clean = _validate_track_floats(values)
    return AnimationTrack(
        offset_x=clean[0],
        offset_y=clean[1],
        start_pause_sec=clean[2],
        x_osc_per_sec=clean[3],
        x_amp=clean[4],
        x_phase=clean[5],
        y_osc_per_sec=clean[6],
        y_amp=clean[7],
        y_phase=clean[8],
        rot_center_x=clean[9],
        rot_center_y=clean[10],
        rot_per_sec=clean[11],
        rot_phase=clean[12],
        rock_osc_per_sec=clean[13],
        rock_amp=clean[14],
        rock_phase=clean[15],
        duration_sec=clean[16],
        pause_sec=clean[17],
        fade_osc_per_sec=clean[18],
        fade_hardness=clean[19],
        fade_min=clean[20],
        fade_max=clean[21],
        fade_phase=clean[22],
    )


# --- 1. Server World Bundle (Gameplay-only) ---


class ServerObjectDef(msgspec.Struct, frozen=True):
    """Authoritative gameplay-only object definition (zero rendering/audio/i18n fields)."""

    id: int
    raw_description: str
    base_name: str
    biomes: tuple[int, ...]
    permanent: bool
    min_pickup_age: int
    max_pickup_age: int
    containable: bool
    contain_size: float
    vert_slot_rot: float
    held_in_hand: bool
    rideable: bool
    blocks_walking: bool
    left_blocking_radius: int
    right_blocking_radius: int
    map_chance: float
    heat_value: int
    r_value: float
    food_value: int
    speed_mult: float
    clothing: str
    deadly_distance: int
    use_distance: int
    num_slots: int
    slot_size: float
    slot_time_stretch: float
    slots_locked: bool
    num_uses: int
    use_chance: float
    is_person: bool
    race: int
    person_no_spawn: bool
    male: bool
    death_marker: bool
    home_marker: bool
    floor: bool
    floor_hugging: bool
    wall_layer: bool
    apocalypse_trigger: bool
    monument_step: bool
    monument_done: bool
    monument_call: bool
    become_use_target: int
    var_is_numeral: bool
    use_var_serial_numbers: bool
    is_use_dummy: bool = False
    use_dummy_parent: int = 0
    use_dummy_index: int = -1
    use_dummy_ids: tuple[int, ...] = ()
    is_variable_dummy: bool = False
    variable_dummy_parent: int = 0
    variable_dummy_index: int = -1
    variable_dummy_ids: tuple[int, ...] = ()
    yum_parent_id: int = -1
    road_parent_id: int = -1
    alcohol: int = 0
    written: bool = False
    writable: bool = False
    may_have_metadata: bool = False
    force_biome: int = -1
    normal_only: bool = False
    side_access: bool = False
    never_drop: bool = False
    hungry_work_cost: int = 0
    can_fly: bool = False
    use_on_contained: bool = False
    cont_tags: tuple[str, ...] = ()


class TutorialTileSpec(msgspec.Struct, frozen=True, array_like=True):
    """Single tile specification from OneLifeData7 `tutorialMaps/*.txt`."""

    x: int
    y: int
    biome: int
    floor_id: int
    object_id: int
    contained_ids: tuple[int, ...] = ()


class ServerWorldBundle(msgspec.Struct, frozen=True):
    """Standalone gameplay-only MessagePack artifact loaded by packages/server."""

    schema_version: int
    data_version: int
    source_commit: str
    objects: dict[int, ServerObjectDef]
    categories: dict[int, CategoryDef]
    transitions: tuple[TransitionRule, ...]
    ground_heat: dict[int, float]
    content_settings: dict[str, str] = msgspec.field(default_factory=dict)
    tutorial_maps: dict[str, tuple[TutorialTileSpec, ...]] = msgspec.field(default_factory=dict)


# --- 2. Client Catalog Bundle (Visual metadata + inheritance deltas) ---


class ClientBaseObjectDef(msgspec.Struct, frozen=True):
    """Base object visual/presentation metadata (excludes synthetic dummies).

    Consistency invariant (schema_version=1 compatible):
    - Top-level `blocks_walking` and `side_access` are flat projections of
      `tags.blocks_walking` and `tags.side_access` for fast thin-client lookup.
      Producers MUST keep them consistent with `tags` (check via
      `validate_client_base_object_consistency`).
    """

    id: int
    tags: ObjectTags
    map_chance: float
    food_value: int
    speed_mult: float
    held_offset_x: float
    held_offset_y: float
    clothing: str
    clothing_offset_x: float
    clothing_offset_y: float
    num_slots: int
    slot_size: float
    slots: tuple[ObjectSlot, ...]
    num_uses: int
    layers: tuple[SpriteLayer, ...]
    creation_sound: str = ""
    using_sound: str = ""
    eating_sound: str = ""
    decay_sound: str = ""
    creation_sound_initial_only: bool = False
    creation_sound_force: bool = False
    cached_height: int = -1
    use_distance: int = 1
    deadly_distance: int = 0
    heat_value: int = 0
    r_value: float = 0.0
    blocks_walking: bool = False
    side_access: bool = False
    head_indices: tuple[int, ...] = ()
    body_indices: tuple[int, ...] = ()
    back_foot_indices: tuple[int, ...] = ()
    front_foot_indices: tuple[int, ...] = ()
    slots_locked: bool = False


def validate_client_base_object_consistency(obj: ClientBaseObjectDef) -> None:
    """Verify flat blocks_walking/side_access flags match embedded ObjectTags."""
    if obj.blocks_walking != obj.tags.blocks_walking:
        raise ValueError(
            f"ClientBaseObjectDef(id={obj.id}): blocks_walking ({obj.blocks_walking}) "
            f"diverges from tags.blocks_walking ({obj.tags.blocks_walking})"
        )
    if obj.side_access != obj.tags.side_access:
        raise ValueError(
            f"ClientBaseObjectDef(id={obj.id}): side_access ({obj.side_access}) "
            f"diverges from tags.side_access ({obj.tags.side_access})"
        )


class ClientDummyOverride(msgspec.Struct, frozen=True):
    """Delta record for synthesized useDummy / variableDummy client objects.

    Inheritance precedence (enforced by `resolve_client_object`):
    - `parent_id` points to the parent object (base or parent dummy).
    - Non-None override fields replace inherited parent values.
    - `hidden_layer_indices` marks specific inherited layers with `skip_drawing=True`.
    """

    id: int
    parent_id: int
    dummy_kind: Literal["use", "variable"]
    dummy_index: int
    raw_description: str
    base_name: str
    is_variable_hidden: bool = False
    map_chance_override: float | None = None
    creation_sound_override: str | None = None
    hidden_layer_indices: tuple[int, ...] = ()


class ClientCatalogBundle(msgspec.Struct, frozen=True):
    """Standalone client visual metadata & asset index MessagePack artifact."""

    schema_version: int
    data_version: int
    source_commit: str
    sprites: dict[int, SpriteMeta]
    base_objects: dict[int, ClientBaseObjectDef]
    dummy_overrides: dict[int, ClientDummyOverride]
    atlas_entries: dict[int, AtlasEntry]
    atlas_pages: tuple[str, ...]
    ground_textures: dict[str, str]
    sounds: dict[int, SoundAsset]
    i18n: I18nBundle
    transitions: tuple[tuple[int, int, int, int], ...] = ()
    content_settings: dict[str, str] = msgspec.field(default_factory=dict)
    music: dict[str, str] = msgspec.field(default_factory=dict)


# --- 3. Client Animations Bundle (Compact animation-only tracks) ---


class CompactAnimationDef(msgspec.Struct, frozen=True):
    """Animation record storing compact 23-float64 tuples per sprite/slot track."""

    object_id: int
    anim_type: int
    extra_index: int
    random_start_phase: bool
    force_zero_start: bool
    sounds: tuple[AnimationSound, ...]
    sprite_tracks: tuple[tuple[float, ...], ...]
    slot_tracks: tuple[tuple[float, ...], ...]


class ClientAnimationsBundle(msgspec.Struct, frozen=True):
    """Top-level Map-struct envelope for compact animation tracks."""

    schema_version: int
    data_version: int
    track_schema_version: int
    track_field_order: tuple[str, ...]
    animations: tuple[CompactAnimationDef, ...]


# --- 4. Split Manifest ---


class ArtifactEntry(msgspec.Struct, frozen=True):
    """Per-artifact checksum, schema version, size, and dependency declaration."""

    rel_path: str
    sha256: str
    size_bytes: int
    schema_version: int
    data_version: int
    depends_on: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        validate_safe_rel_path(self.rel_path, "ArtifactEntry.rel_path")
        validate_sha256_hex(self.sha256, "ArtifactEntry.sha256")
        if isinstance(self.size_bytes, bool) or self.size_bytes < 0:
            raise ValueError(f"ArtifactEntry.size_bytes={self.size_bytes!r} must be >= 0")


class SplitAssetManifest(msgspec.Struct, frozen=True):
    """Top-level manifest.json supporting independent consumer download & verification."""

    asset_schema_version: int
    data_version: int
    source_commit: str
    counts: dict[str, int]
    quirks_applied: int
    artifacts: dict[str, ArtifactEntry]
