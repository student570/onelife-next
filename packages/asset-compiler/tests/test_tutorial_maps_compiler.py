"""Regression tests for tutorialMaps compilation, ServerWorldBundle, and tutorial protocol."""

from __future__ import annotations

import os
from pathlib import Path
from typing import cast

import msgspec
import pytest
from onelife_asset_compiler.packers.bundle_writer import write_compiled_bundle
from onelife_asset_compiler.parsers.tutorial_maps_parser import (
    load_tutorial_maps,
    parse_tutorial_map_file,
)
from onelife_schema import (
    AuthLogin,
    AuthResult,
    I18nBundle,
    RoleLevel,
    ServerWorldBundle,
    TutorialStateUpdate,
    TutorialTileSpec,
    WelcomeSnapshot,
    decode_client_msg,
    decode_server_msg,
    decode_server_world,
    encode_msg,
    validate_client_msg_bounds,
)
from onelife_schema.codegen import generate_gdscript_protocol
from onelife_schema.version import (
    DEFAULT_DATA_VERSION,
    PROTOCOL_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
)


def test_parse_synthetic_tutorial_map_clamps_biome_and_parses_containers(tmp_path: Path) -> None:
    maps_dir = tmp_path / "tutorialMaps"
    maps_dir.mkdir()
    map_file = maps_dir / "tutorial_custom.txt"
    map_file.write_text(
        "\n-3 -2 -1 0 0\n0 0 -5 101 202\n142 1 2 0 3065,34,34,807\n   \n",
        encoding="utf-8",
    )

    loaded = load_tutorial_maps(tmp_path)
    assert list(loaded.keys()) == ["tutorial_custom"]
    tiles = loaded["tutorial_custom"]
    assert tiles == (
        TutorialTileSpec(x=-3, y=-2, biome=0, floor_id=0, object_id=0, contained_ids=()),
        TutorialTileSpec(x=0, y=0, biome=0, floor_id=101, object_id=202, contained_ids=()),
        TutorialTileSpec(
            x=142, y=1, biome=2, floor_id=0, object_id=3065, contained_ids=(34, 34, 807)
        ),
    )


def test_load_tutorial_maps_missing_directory_returns_empty(tmp_path: Path) -> None:
    assert load_tutorial_maps(tmp_path) == {}


def test_parse_tutorial_map_rejects_malformed_lines(tmp_path: Path) -> None:
    bad_cols = tmp_path / "bad_cols.txt"
    bad_cols.write_text("0 0 1 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="expected 5 columns"):
        parse_tutorial_map_file(bad_cols)

    bad_obj = tmp_path / "bad_obj.txt"
    bad_obj.write_text("0 0 1 0 3065,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid object_spec"):
        parse_tutorial_map_file(bad_obj)

    bad_int = tmp_path / "bad_int.txt"
    bad_int.write_text("0 0 abc 0 10\n", encoding="utf-8")
    with pytest.raises(ValueError, match="non-integer"):
        parse_tutorial_map_file(bad_int)


def test_server_world_bundle_tutorial_maps_roundtrip_and_legacy_compat(tmp_path: Path) -> None:
    sample_maps: dict[str, tuple[TutorialTileSpec, ...]] = {
        "tutorial1": (
            TutorialTileSpec(x=0, y=0, biome=0, floor_id=0, object_id=0),
            TutorialTileSpec(
                x=10, y=-2, biome=2, floor_id=50, object_id=977, contained_ids=(960, 961)
            ),
        ),
    }
    write_compiled_bundle(
        tmp_path,
        data_version=DEFAULT_DATA_VERSION,
        source_commit="testcommit",
        sprites={},
        authored_object_count=0,
        objects={},
        categories={},
        authored_transition_count=0,
        transitions=(),
        animations=(),
        atlas_entries={},
        atlas_pages=(),
        ground_textures={},
        ground_heat={},
        sounds={},
        i18n=I18nBundle({}, {}, {}),
        quirks_applied=0,
        content_settings={"tutorialEnabled": "1"},
        tutorial_maps=sample_maps,
    )
    decoded = decode_server_world((tmp_path / "server_world.msgpack").read_bytes())
    assert decoded.tutorial_maps == sample_maps
    assert decoded.content_settings == {"tutorialEnabled": "1"}

    # Legacy payload without `tutorial_maps` field must decode cleanly to `{}`.
    legacy_payload = msgspec.msgpack.encode(
        {
            "schema_version": SERVER_WORLD_SCHEMA_VERSION,
            "data_version": DEFAULT_DATA_VERSION,
            "source_commit": "legacy",
            "objects": {},
            "categories": {},
            "transitions": [],
            "ground_heat": {},
            "content_settings": {},
        }
    )
    legacy_bundle = decode_server_world(legacy_payload)
    assert isinstance(legacy_bundle, ServerWorldBundle)
    assert legacy_bundle.tutorial_maps == {}


def test_real_onelife_data7_tutorial_maps() -> None:
    env_dir = os.environ.get("ONELIFE_DATA7_DIR")
    repo_root = Path(__file__).resolve().parents[3]
    candidates = [
        Path(env_dir) if env_dir else None,
        repo_root / "OneLifeData7",
        repo_root.parent / "OneLifeData7",
    ]
    data_dir = next((p for p in candidates if p is not None and p.is_dir()), None)
    if data_dir is None:
        pytest.skip("OneLifeData7 directory not found; set ONELIFE_DATA7_DIR to run")

    maps = load_tutorial_maps(data_dir)
    assert "tutorial1" in maps
    assert "tutorial2" in maps

    t1 = maps["tutorial1"]
    t2 = maps["tutorial2"]
    assert len(t1) == 2800
    assert len(t2) == 161
    assert all(tile.biome >= 0 for tile in t1)
    assert all(tile.biome >= 0 for tile in t2)

    t1_by_xy = {(tile.x, tile.y): tile for tile in t1}
    assert len(t1_by_xy) == 2800
    box_tile = t1_by_xy[(142, 1)]
    assert box_tile.object_id == 3065
    assert box_tile.contained_ids == (34, 34, 34, 34, 807, 34, 34)

    t2_by_xy = {(tile.x, tile.y): tile for tile in t2}
    assert len(t2_by_xy) == 161
    sign_tile = t2_by_xy[(-1, -2)]
    assert sign_tile.object_id == 977
    assert len(sign_tile.contained_ids) > 0


def test_tutorial_protocol_roundtrip_bounds_and_backward_compat() -> None:
    # AuthLogin tutorial_mode round-trip & bounds
    login = AuthLogin(
        protocol_version=PROTOCOL_VERSION,
        identifier="player1",
        key="K-1",
        tutorial_mode=1,
    )
    validate_client_msg_bounds(login)
    assert decode_client_msg(encode_msg(login)) == login

    for bad_mode in (-1, 3):
        bad_login = AuthLogin(
            protocol_version=PROTOCOL_VERSION,
            identifier="player1",
            key="K-1",
            tutorial_mode=bad_mode,
        )
        with pytest.raises(ValueError, match="tutorial_mode"):
            validate_client_msg_bounds(bad_login)

    # Legacy AuthLogin payload without tutorial_mode
    legacy_login_raw = msgspec.msgpack.encode(
        {
            "t": "auth_login",
            "protocol_version": PROTOCOL_VERSION,
            "identifier": "player1",
            "key": "K-1",
        }
    )
    legacy_login = decode_client_msg(legacy_login_raw)
    assert isinstance(legacy_login, AuthLogin)
    assert legacy_login.tutorial_mode == 0

    # AuthResult tutorial_done round-trip & legacy compat
    auth_res = AuthResult(ok=True, role=RoleLevel.PLAYER, soul_id="s1", tutorial_done=True)
    assert decode_server_msg(encode_msg(auth_res)) == auth_res
    legacy_res = decode_server_msg(msgspec.msgpack.encode({"t": "auth_result", "ok": True}))
    assert isinstance(legacy_res, AuthResult)
    assert legacy_res.tutorial_done is False

    # WelcomeSnapshot is_tutorial / tutorial_map round-trip & legacy compat
    welcome = WelcomeSnapshot(
        protocol_version=PROTOCOL_VERSION,
        data_version=DEFAULT_DATA_VERSION,
        player_entity_id=7,
        is_eve=True,
        mother_name="",
        birth_x=0,
        birth_y=0,
        lineage_eve_id=7,
        role=RoleLevel.PLAYER,
        is_tutorial=True,
        tutorial_map="tutorial1",
    )
    assert decode_server_msg(encode_msg(welcome)) == welcome
    legacy_welcome = decode_server_msg(
        msgspec.msgpack.encode(
            {
                "t": "welcome",
                "protocol_version": PROTOCOL_VERSION,
                "data_version": DEFAULT_DATA_VERSION,
                "player_entity_id": 7,
                "is_eve": True,
                "mother_name": "",
                "birth_x": 0,
                "birth_y": 0,
                "lineage_eve_id": 7,
                "role": "player",
            }
        )
    )
    assert isinstance(legacy_welcome, WelcomeSnapshot)
    assert legacy_welcome.is_tutorial is False
    assert legacy_welcome.tutorial_map == ""

    # TutorialStateUpdate round-trip & wire tag
    tut_state = TutorialStateUpdate(
        active=True,
        map_name="tutorial1",
        step_tag="torch_lit",
        completed=False,
        message="点亮火把",
    )
    raw_tut = encode_msg(tut_state)
    decoded_map = cast(dict[str, object], msgspec.msgpack.decode(raw_tut))
    assert decoded_map["t"] == "tutorial_state"
    assert decode_server_msg(raw_tut) == tut_state

    # GDScript codegen includes new tutorial protocol symbols
    gd = generate_gdscript_protocol()
    assert 'const TAG_TUTORIAL_STATE: String = "tutorial_state"' in gd
    assert '"tutorial_mode"' in gd
    assert '"tutorial_done"' in gd
    assert '"is_tutorial"' in gd
    assert '"tutorial_map"' in gd
