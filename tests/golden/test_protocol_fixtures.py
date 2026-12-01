"""Golden cross-language MessagePack fixture parity tests."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import msgspec
from onelife_schema.codegen import build_golden_protocol_fixtures, generate_gdscript_protocol
from onelife_schema.protocol import (
    ClientMsg,
    ServerMsg,
    decode_client_msg,
    decode_server_msg,
    encode_msg,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def test_golden_msgpack_fixtures_match_schema_round_trip() -> None:
    expected = build_golden_protocol_fixtures()
    assert FIXTURES_DIR.is_dir(), "tests/golden/fixtures directory must exist"

    for name, expected_bytes in expected.items():
        fixture_path = FIXTURES_DIR / f"{name}.msgpack"
        assert fixture_path.is_file(), f"Missing committed fixture {fixture_path.name}"
        disk_bytes = fixture_path.read_bytes()

        generic = cast(object, msgspec.msgpack.decode(disk_bytes))
        assert isinstance(generic, dict)
        generic_map = cast(dict[str, object], generic)
        assert isinstance(generic_map.get("t"), str)

        if name.startswith("client_"):
            parsed: ClientMsg = decode_client_msg(disk_bytes)
            assert encode_msg(parsed) == expected_bytes
        else:
            parsed_srv: ServerMsg = decode_server_msg(disk_bytes)
            assert encode_msg(parsed_srv) == expected_bytes


def test_generated_gdscript_constants_in_sync() -> None:
    gd_code = generate_gdscript_protocol()
    assert 'const TAG_FIELD: String = "t"' in gd_code
    assert '"auth_login"' in gd_code
    assert '"chunk_delta"' in gd_code
    assert '"social_invite"' in gd_code
