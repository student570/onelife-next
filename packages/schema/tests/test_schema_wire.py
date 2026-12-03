"""Unit tests for Map-based Tagged MessagePack wire format, forward compat, and int64/float64."""

from __future__ import annotations

import math
from typing import cast

import msgspec
import pytest
from onelife_schema.codegen import build_golden_protocol_fixtures, generate_gdscript_protocol
from onelife_schema.protocol import (
    AuthLogin,
    PlayerMove,
    ServerMsg,
    decode_client_msg,
    decode_server_msg,
    encode_msg,
)
from onelife_schema.version import INT64_MAX, INT64_MIN, assert_int64_recursive


def test_map_based_tagged_wire_format_no_array_like() -> None:
    msg = AuthLogin(protocol_version=442, identifier="alice", key="K1")
    raw = encode_msg(msg)
    decoded_generic = cast(object, msgspec.msgpack.decode(raw))
    assert isinstance(decoded_generic, dict)
    decoded_map = cast(dict[str, object], decoded_generic)
    assert decoded_map["t"] == "auth_login"
    assert decoded_map["protocol_version"] == 442
    assert decode_client_msg(raw) == msg


def test_unknown_fields_ignored_for_forward_compatibility() -> None:
    payload_with_future_field = msgspec.msgpack.encode(
        {
            "t": "player_move",
            "seq": 9,
            "target_x": -10,
            "target_y": 20,
            "future_v450_hint": {"extra": True},
        }
    )
    decoded = decode_client_msg(payload_with_future_field)
    assert decoded == PlayerMove(seq=9, target_x=-10, target_y=20)


def test_int64_and_float64_bounds_enforced() -> None:
    ok_msg = PlayerMove(seq=INT64_MAX, target_x=INT64_MIN, target_y=0)
    assert_int64_recursive(ok_msg)

    overflow_msg = PlayerMove(seq=INT64_MAX + 1, target_x=0, target_y=0)
    with pytest.raises(ValueError, match="signed int64"):
        assert_int64_recursive(overflow_msg)

    nan_msg = {"val": math.nan}
    with pytest.raises(ValueError, match="float64"):
        assert_int64_recursive(nan_msg)


def test_golden_fixtures_round_trip_semantic_equality() -> None:
    fixtures = build_golden_protocol_fixtures()
    assert len(fixtures) >= 18
    for name, payload in fixtures.items():
        generic = cast(object, msgspec.msgpack.decode(payload))
        assert isinstance(generic, dict), f"{name} must encode as MessagePack map"
        generic_map = cast(dict[str, object], generic)
        assert isinstance(generic_map.get("t"), str), f"{name} must include string tag 't'"
        if name.startswith("client_"):
            parsed = decode_client_msg(payload)
            re_encoded = encode_msg(parsed)
            assert decode_client_msg(re_encoded) == parsed
        else:
            parsed_srv: ServerMsg = decode_server_msg(payload)
            re_encoded_srv = encode_msg(parsed_srv)
            assert decode_server_msg(re_encoded_srv) == parsed_srv


def test_gdscript_codegen_contains_all_tags() -> None:
    gd = generate_gdscript_protocol()
    assert 'const TAG_FIELD: String = "t"' in gd
    assert '"auth_login":' in gd
    assert '"soul_awaken":' in gd
    assert '"social_update":' in gd
    assert '"death_summary":' in gd


def test_schema_backward_compat_defaults_and_validation() -> None:
    from onelife_schema.assets import AtlasEntry, I18nBundle, SpriteMeta, validate_atlas_entry
    from onelife_schema.bundles import ClientCatalogBundle, ServerObjectDef
    from onelife_schema.loaders import decode_client_catalog
    from onelife_schema.version import CLIENT_CATALOG_SCHEMA_VERSION, BundleCorruptError

    sm = SpriteMeta(id=1, tag="T", multiplicative_blend=False, center_anchor_x=0, center_anchor_y=0)
    assert sm.hd_scale == 1.0

    ae = AtlasEntry(1, 0, 0, 0, 8, 8, 0.0, 0.0, 0.5, 0.5, "sprites_hd", scale=2.0)
    validate_atlas_entry(ae)
    bad_ae = AtlasEntry(1, 0, 0, 0, 8, 8, 0.0, 0.0, 0.5, 0.5, "sprites_hd", scale=0.0)
    with pytest.raises(ValueError, match="invalid scale"):
        validate_atlas_entry(bad_ae)

    so = ServerObjectDef(
        id=1,
        raw_description="Box",
        base_name="Box",
        biomes=(),
        permanent=False,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=False,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=False,
        rideable=False,
        blocks_walking=False,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=0,
        speed_mult=1.0,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=0,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=False,
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=False,
        home_marker=False,
        floor=False,
        floor_hugging=False,
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=-1,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )
    assert so.side_access is False

    cc = ClientCatalogBundle(
        schema_version=CLIENT_CATALOG_SCHEMA_VERSION,
        data_version=441,
        source_commit="abc",
        sprites={},
        base_objects={},
        dummy_overrides={},
        atlas_entries={},
        atlas_pages=(),
        ground_textures={},
        sounds={},
        i18n=I18nBundle({}, {}, {}),
    )
    assert cc.music == {}

    bad_cc = ClientCatalogBundle(
        schema_version=CLIENT_CATALOG_SCHEMA_VERSION,
        data_version=441,
        source_commit="abc",
        sprites={},
        base_objects={},
        dummy_overrides={},
        atlas_entries={},
        atlas_pages=(),
        ground_textures={},
        sounds={},
        i18n=I18nBundle({}, {}, {}),
        music={"bad": "../escape.ogg"},
    )
    with pytest.raises(BundleCorruptError):
        decode_client_catalog(msgspec.msgpack.encode(bad_cc))
