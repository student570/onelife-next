"""Version-checked MessagePack bundle decoders with distinct version vs corruption errors."""

from __future__ import annotations

import hashlib
import hmac
import math

import msgspec

from onelife_schema.assets import (
    validate_atlas_entry,
    validate_safe_rel_path,
    validate_sha256_hex,
)
from onelife_schema.bundles import (
    ANIM_TRACK_FIELD_COUNT,
    ANIM_TRACK_FIELD_ORDER,
    ClientAnimationsBundle,
    ClientCatalogBundle,
    ServerWorldBundle,
    validate_client_base_object_consistency,
)
from onelife_schema.inheritance import resolve_all_client_objects
from onelife_schema.version import (
    ANIM_TRACK_SCHEMA_VERSION,
    CLIENT_ANIMATIONS_SCHEMA_VERSION,
    CLIENT_CATALOG_SCHEMA_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    BundleCorruptError,
    SchemaVersionError,
    assert_finite_float64,
)

MAX_BUNDLE_BYTES: int = 256 * 1024 * 1024

_SERVER_WORLD_DECODER = msgspec.msgpack.Decoder(ServerWorldBundle)
_CLIENT_CATALOG_DECODER = msgspec.msgpack.Decoder(ClientCatalogBundle)
_CLIENT_ANIMATIONS_DECODER = msgspec.msgpack.Decoder(ClientAnimationsBundle)


class _HeaderProbe(msgspec.Struct):
    schema_version: int | None = None
    data_version: int | None = None
    track_schema_version: int | None = None


_HEADER_PROBE_DECODER = msgspec.msgpack.Decoder(_HeaderProbe)


def _verify_size(raw: bytes, *, artifact_name: str, max_bytes: int) -> None:
    if isinstance(max_bytes, bool) or max_bytes <= 0 or len(raw) > max_bytes:
        raise BundleCorruptError(
            f"{artifact_name}: payload size {len(raw)} exceeds limit {max_bytes} bytes"
        )


def _verify_sha256(raw: bytes, *, artifact_name: str, expected_sha256: str | None) -> None:
    if expected_sha256 is None:
        return
    expected = expected_sha256.strip().lower()
    try:
        validate_sha256_hex(expected, f"{artifact_name}.expected_sha256")
    except ValueError as exc:
        raise BundleCorruptError(str(exc)) from exc
    actual = hashlib.sha256(raw).hexdigest().lower()
    if not hmac.compare_digest(actual, expected):
        raise BundleCorruptError(
            f"{artifact_name}: sha256 mismatch (got {actual}, expected {expected})"
        )


def _verify_header(
    raw: bytes,
    *,
    artifact_name: str,
    expected_schema_version: int,
    expected_data_version: int | None,
    expected_track_schema_version: int | None = None,
) -> None:
    try:
        header = _HEADER_PROBE_DECODER.decode(raw)
    except msgspec.DecodeError as exc:
        raise BundleCorruptError(f"{artifact_name}: invalid bundle header ({exc})") from exc

    if header.schema_version != expected_schema_version:
        raise SchemaVersionError(
            f"{artifact_name}: schema_version mismatch "
            f"(got {header.schema_version}, expected {expected_schema_version})"
        )
    if expected_data_version is not None and header.data_version != expected_data_version:
        raise SchemaVersionError(
            f"{artifact_name}: data_version mismatch "
            f"(got {header.data_version}, expected {expected_data_version})"
        )
    if (
        expected_track_schema_version is not None
        and header.track_schema_version != expected_track_schema_version
    ):
        raise SchemaVersionError(
            f"{artifact_name}: track_schema_version mismatch "
            f"(got {header.track_schema_version}, expected {expected_track_schema_version})"
        )


def decode_server_world(
    raw: bytes,
    *,
    expected_schema_version: int = SERVER_WORLD_SCHEMA_VERSION,
    expected_data_version: int | None = None,
    expected_sha256: str | None = None,
    max_bytes: int = MAX_BUNDLE_BYTES,
) -> ServerWorldBundle:
    """Decode server_world.msgpack after strict schema_version and integrity validation."""
    artifact_name = "server_world.msgpack"
    _verify_size(raw, artifact_name=artifact_name, max_bytes=max_bytes)
    _verify_sha256(raw, artifact_name=artifact_name, expected_sha256=expected_sha256)
    _verify_header(
        raw,
        artifact_name=artifact_name,
        expected_schema_version=expected_schema_version,
        expected_data_version=expected_data_version,
    )
    try:
        bundle = _SERVER_WORLD_DECODER.decode(raw)
    except (msgspec.DecodeError, ValueError) as exc:
        raise BundleCorruptError(f"{artifact_name}: invalid bundle payload ({exc})") from exc

    try:
        for oid, obj in bundle.objects.items():
            if obj.id != oid:
                raise ValueError(f"{artifact_name}: objects[{oid}].id={obj.id} mismatch")
        for cid, cat in bundle.categories.items():
            if cat.parent_id != cid:
                raise ValueError(f"{artifact_name}: categories[{cid}].parent_id={cat.parent_id}")
        for biome_id, heat in bundle.ground_heat.items():
            assert_finite_float64(heat, f"{artifact_name}.ground_heat[{biome_id}]")
    except ValueError as exc:
        raise BundleCorruptError(str(exc)) from exc
    return bundle


def decode_client_catalog(
    raw: bytes,
    *,
    expected_schema_version: int = CLIENT_CATALOG_SCHEMA_VERSION,
    expected_data_version: int | None = None,
    expected_sha256: str | None = None,
    validate_inheritance: bool = True,
    max_bytes: int = MAX_BUNDLE_BYTES,
) -> ClientCatalogBundle:
    """Decode client_catalog.msgpack after strict version, path, atlas, and cycle validation."""
    artifact_name = "client_catalog.msgpack"
    _verify_size(raw, artifact_name=artifact_name, max_bytes=max_bytes)
    _verify_sha256(raw, artifact_name=artifact_name, expected_sha256=expected_sha256)
    _verify_header(
        raw,
        artifact_name=artifact_name,
        expected_schema_version=expected_schema_version,
        expected_data_version=expected_data_version,
    )
    try:
        bundle = _CLIENT_CATALOG_DECODER.decode(raw)
    except (msgspec.DecodeError, ValueError) as exc:
        raise BundleCorruptError(f"{artifact_name}: invalid bundle payload ({exc})") from exc

    try:
        for oid, base_obj in bundle.base_objects.items():
            if base_obj.id != oid:
                raise ValueError(f"{artifact_name}: base_objects[{oid}].id={base_obj.id} mismatch")
            validate_client_base_object_consistency(base_obj)
        for page_idx, page_path in enumerate(bundle.atlas_pages):
            validate_safe_rel_path(page_path, f"{artifact_name}.atlas_pages[{page_idx}]")
        for ground_key, tex_path in bundle.ground_textures.items():
            validate_safe_rel_path(tex_path, f"{artifact_name}.ground_textures[{ground_key!r}]")
        for music_key, music_path in bundle.music.items():
            validate_safe_rel_path(music_path, f"{artifact_name}.music[{music_key!r}]")
        for sound_id, sound in bundle.sounds.items():
            if sound.sound_id != sound_id:
                raise ValueError(
                    f"{artifact_name}: sounds[{sound_id}].sound_id={sound.sound_id} mismatch"
                )
            validate_safe_rel_path(sound.rel_path, f"{artifact_name}.sounds[{sound_id}].rel_path")
        num_pages = len(bundle.atlas_pages)
        for sprite_id, entry in bundle.atlas_entries.items():
            if entry.sprite_id != sprite_id:
                raise ValueError(
                    f"{artifact_name}: atlas_entries[{sprite_id}].sprite_id="
                    f"{entry.sprite_id} mismatch"
                )
            validate_atlas_entry(entry)
            if entry.atlas_index >= num_pages:
                raise ValueError(
                    f"{artifact_name}: atlas_entries[{sprite_id}].atlas_index="
                    f"{entry.atlas_index} out of range for {num_pages} atlas_pages"
                )
    except ValueError as exc:
        raise BundleCorruptError(str(exc)) from exc

    if validate_inheritance:
        resolve_all_client_objects(bundle.base_objects, bundle.dummy_overrides)
    return bundle


def decode_client_animations(
    raw: bytes,
    *,
    expected_schema_version: int = CLIENT_ANIMATIONS_SCHEMA_VERSION,
    expected_track_schema_version: int = ANIM_TRACK_SCHEMA_VERSION,
    expected_data_version: int | None = None,
    expected_sha256: str | None = None,
    max_bytes: int = MAX_BUNDLE_BYTES,
) -> ClientAnimationsBundle:
    """Decode client_animations.msgpack and validate track schema, length, and float finiteness."""
    artifact_name = "client_animations.msgpack"
    _verify_size(raw, artifact_name=artifact_name, max_bytes=max_bytes)
    _verify_sha256(raw, artifact_name=artifact_name, expected_sha256=expected_sha256)
    _verify_header(
        raw,
        artifact_name=artifact_name,
        expected_schema_version=expected_schema_version,
        expected_data_version=expected_data_version,
        expected_track_schema_version=expected_track_schema_version,
    )
    try:
        bundle = _CLIENT_ANIMATIONS_DECODER.decode(raw)
    except (msgspec.DecodeError, ValueError) as exc:
        raise BundleCorruptError(f"{artifact_name}: invalid bundle payload ({exc})") from exc
    if bundle.track_field_order != ANIM_TRACK_FIELD_ORDER:
        raise SchemaVersionError(
            "client_animations.msgpack: track_field_order mismatch with schema definition"
        )
    for anim in bundle.animations:
        for snd_idx, snd in enumerate(anim.sounds):
            for fname, fval in (
                ("repeat_per_sec", snd.repeat_per_sec),
                ("repeat_phase", snd.repeat_phase),
                ("age_start", snd.age_start),
                ("age_end", snd.age_end),
            ):
                if isinstance(fval, bool) or not math.isfinite(fval):
                    raise BundleCorruptError(
                        f"Animation ({anim.object_id}, {anim.anim_type}) sound[{snd_idx}] "
                        f"{fname}={fval!r} is not finite float64"
                    )
        for tr_kind, tracks in (
            ("sprite", anim.sprite_tracks),
            ("slot", anim.slot_tracks),
        ):
            for tr in tracks:
                if len(tr) != ANIM_TRACK_FIELD_COUNT:
                    raise BundleCorruptError(
                        f"Animation ({anim.object_id}, {anim.anim_type}) {tr_kind} track length "
                        f"{len(tr)} != {ANIM_TRACK_FIELD_COUNT}"
                    )
                for idx, val in enumerate(tr):
                    if isinstance(val, bool) or not math.isfinite(val):
                        raise BundleCorruptError(
                            f"Animation ({anim.object_id}, {anim.anim_type}) {tr_kind} track "
                            f"value[{idx}]={val!r} is not finite float64"
                        )
    return bundle
