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
