"""Version-checked MessagePack bundle decoders with explicit SchemaVersionError rejection."""

from __future__ import annotations

import msgspec

from onelife_schema.bundles import (
    ANIM_TRACK_FIELD_COUNT,
    ANIM_TRACK_FIELD_ORDER,
    ClientAnimationsBundle,
    ClientCatalogBundle,
    ServerWorldBundle,
)
from onelife_schema.version import (
    ANIM_TRACK_SCHEMA_VERSION,
    CLIENT_ANIMATIONS_SCHEMA_VERSION,
    CLIENT_CATALOG_SCHEMA_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    SchemaVersionError,
)

_SERVER_WORLD_DECODER = msgspec.msgpack.Decoder(ServerWorldBundle)
_CLIENT_CATALOG_DECODER = msgspec.msgpack.Decoder(ClientCatalogBundle)
_CLIENT_ANIMATIONS_DECODER = msgspec.msgpack.Decoder(ClientAnimationsBundle)


class _HeaderProbe(msgspec.Struct):
    schema_version: int | None = None
    data_version: int | None = None
    track_schema_version: int | None = None


_HEADER_PROBE_DECODER = msgspec.msgpack.Decoder(_HeaderProbe)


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
        raise SchemaVersionError(f"{artifact_name}: invalid bundle header ({exc})") from exc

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
) -> ServerWorldBundle:
    """Decode server_world.msgpack after strict schema_version and data_version validation."""
    _verify_header(
        raw,
        artifact_name="server_world.msgpack",
        expected_schema_version=expected_schema_version,
        expected_data_version=expected_data_version,
    )
    return _SERVER_WORLD_DECODER.decode(raw)


def decode_client_catalog(
    raw: bytes,
    *,
    expected_schema_version: int = CLIENT_CATALOG_SCHEMA_VERSION,
    expected_data_version: int | None = None,
) -> ClientCatalogBundle:
    """Decode client_catalog.msgpack after strict schema_version and data_version validation."""
    _verify_header(
        raw,
        artifact_name="client_catalog.msgpack",
        expected_schema_version=expected_schema_version,
        expected_data_version=expected_data_version,
    )
    return _CLIENT_CATALOG_DECODER.decode(raw)


def decode_client_animations(
    raw: bytes,
    *,
    expected_schema_version: int = CLIENT_ANIMATIONS_SCHEMA_VERSION,
    expected_track_schema_version: int = ANIM_TRACK_SCHEMA_VERSION,
    expected_data_version: int | None = None,
) -> ClientAnimationsBundle:
    """Decode client_animations.msgpack and validate track schema & field count."""
    _verify_header(
        raw,
        artifact_name="client_animations.msgpack",
        expected_schema_version=expected_schema_version,
        expected_data_version=expected_data_version,
        expected_track_schema_version=expected_track_schema_version,
    )
    bundle = _CLIENT_ANIMATIONS_DECODER.decode(raw)
    if bundle.track_field_order != ANIM_TRACK_FIELD_ORDER:
        raise SchemaVersionError(
            "client_animations.msgpack: track_field_order mismatch with schema definition"
        )
    for anim in bundle.animations:
        for tr in anim.sprite_tracks:
            if len(tr) != ANIM_TRACK_FIELD_COUNT:
                raise SchemaVersionError(
                    f"Animation ({anim.object_id}, {anim.anim_type}) sprite track length "
                    f"{len(tr)} != {ANIM_TRACK_FIELD_COUNT}"
                )
        for tr in anim.slot_tracks:
            if len(tr) != ANIM_TRACK_FIELD_COUNT:
                raise SchemaVersionError(
                    f"Animation ({anim.object_id}, {anim.anim_type}) slot track length "
                    f"{len(tr)} != {ANIM_TRACK_FIELD_COUNT}"
                )
    return bundle
