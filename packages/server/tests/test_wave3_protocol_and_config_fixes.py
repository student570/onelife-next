"""Wave 3 F1 tests: EntityDelta.mounted_contained_sub_ids & ServerConfig data_version."""

from __future__ import annotations

from pathlib import Path

import anyio
import msgspec
import pytest
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    EntityDelta,
    EntityDeltaBatch,
    SchemaVersionError,
    ServerWorldBundle,
    decode_server_msg,
    encode_msg,
)
from onelife_server import cli as server_cli
from onelife_server.config import ServerConfig, load_server_world_bundle
from onelife_server.world.entities import PlayerEntity


def _make_minimal_world_bundle(data_version: int) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=data_version,
        source_commit="wave3-f1-test",
        objects={},
        categories={},
        transitions=(),
        ground_heat={},
    )


def test_entity_delta_mounted_contained_sub_ids_roundtrip_and_default() -> None:
    """EntityDelta defaults mounted_contained_sub_ids to () and round-trips via MsgPack."""
    default_delta = EntityDelta(
        entity_id=1,
        object_id=19,
        x=0.0,
        y=0.0,
        facing=1,
        age=20.0,
    )
    assert default_delta.mounted_contained_sub_ids == ()

    nested_subs: tuple[tuple[int, ...], ...] = ((52, 52), (), (31,))
    delta = EntityDelta(
        entity_id=7,
        object_id=19,
        x=12.0,
        y=-4.0,
        facing=2,
        age=25.5,
        mounted_object_id=770,
        mounted_contained_ids=(292, 31, 292),
        mounted_contained_sub_ids=nested_subs,
    )
    batch = EntityDeltaBatch(server_tick=99, entities=(delta,))
    decoded = decode_server_msg(encode_msg(batch))
    assert isinstance(decoded, EntityDeltaBatch)
    assert len(decoded.entities) == 1
    assert decoded.entities[0].mounted_contained_ids == (292, 31, 292)
    assert decoded.entities[0].mounted_contained_sub_ids == nested_subs

    # Forward/backward compatibility: legacy payload without mounted_contained_sub_ids decodes to ()
    legacy_payload = msgspec.msgpack.encode(
        {
            "t": "entity_delta",
            "server_tick": 100,
            "entities": [
                {
                    "entity_id": 8,
                    "object_id": 19,
                    "x": 1.0,
                    "y": 2.0,
                    "facing": 1,
                    "age": 18.0,
                    "mounted_object_id": 770,
                    "mounted_contained_ids": [292],
                }
            ],
        }
    )
    legacy_decoded = decode_server_msg(legacy_payload)
    assert isinstance(legacy_decoded, EntityDeltaBatch)
    assert legacy_decoded.entities[0].mounted_contained_sub_ids == ()


def test_player_entity_to_delta_serializes_mounted_contained_sub_ids() -> None:
    """PlayerEntity.to_delta() forwards mounted_contained_sub_ids onto EntityDelta."""
    ent = PlayerEntity(
        entity_id=42,
        identifier="rider",
        object_id=19,
        x=5,
        y=-3,
        mounted_object_id=770,
        mounted_contained_ids=(292, 292),
        mounted_contained_sub_ids=((52, 52), (31,)),
    )
    delta = ent.to_delta(now_ms=1000)
    assert delta.mounted_object_id == 770
    assert delta.mounted_contained_ids == (292, 292)
    assert delta.mounted_contained_sub_ids == ((52, 52), (31,))

    empty_ent = PlayerEntity(entity_id=43, identifier="walker", object_id=19, x=0, y=0)
    assert empty_ent.to_delta(now_ms=1000).mounted_contained_sub_ids == ()


def test_server_config_default_expected_data_version_trusts_bundle_header(tmp_path: Path) -> None:
    """Default ServerConfig.expected_data_version is None and accepts any bundle data_version."""
    world_path = tmp_path / "server_world_437.msgpack"
    world_path.write_bytes(msgspec.msgpack.encode(_make_minimal_world_bundle(data_version=437)))

    cfg_default = ServerConfig(server_world_path=world_path, db_path=tmp_path / "world.sqlite")
    assert cfg_default.expected_data_version is None

    loaded = load_server_world_bundle(cfg_default)
    assert loaded.data_version == 437


def test_server_config_explicit_expected_data_version_enforced(tmp_path: Path) -> None:
    """Explicit expected_data_version enforces exact match and rejects negative values."""
    world_path = tmp_path / "server_world_437.msgpack"
    world_path.write_bytes(msgspec.msgpack.encode(_make_minimal_world_bundle(data_version=437)))

    cfg_match = ServerConfig(
        server_world_path=world_path,
        db_path=tmp_path / "world.sqlite",
        expected_data_version=437,
    )
    assert load_server_world_bundle(cfg_match).data_version == 437

    cfg_mismatch = ServerConfig(
        server_world_path=world_path,
        db_path=tmp_path / "world.sqlite",
        expected_data_version=441,
    )
    with pytest.raises(SchemaVersionError, match="data_version mismatch"):
        load_server_world_bundle(cfg_mismatch)

    with pytest.raises(ValueError, match="expected_data_version"):
        ServerConfig(
            server_world_path=world_path,
            db_path=tmp_path / "world.sqlite",
            expected_data_version=-1,
        )


def test_cli_data_version_defaults_to_none_and_accepts_explicit_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CLI --data-version defaults to None and forwards explicit integers to ServerConfig."""
    captured: list[ServerConfig] = []

    class _DummyRuntime:
        def __init__(self, config: ServerConfig) -> None:
            captured.append(config)

        async def run(self) -> None:
            return None

    def _fake_anyio_run(func: object, *args: object, **kwargs: object) -> None:
        del func, args, kwargs

    monkeypatch.setattr(server_cli, "ServerRuntime", _DummyRuntime)
    monkeypatch.setattr(anyio, "run", _fake_anyio_run)

    world_path = tmp_path / "w.msgpack"
    db_path = tmp_path / "d.sqlite"

    rc_default = server_cli.main(["--world", str(world_path), "--db", str(db_path)])
    assert rc_default == 0
    assert len(captured) == 1
    assert captured[0].expected_data_version is None

    rc_explicit = server_cli.main(
        ["--world", str(world_path), "--db", str(db_path), "--data-version", "437"]
    )
    assert rc_explicit == 0
    assert len(captured) == 2
    assert captured[1].expected_data_version == 437
