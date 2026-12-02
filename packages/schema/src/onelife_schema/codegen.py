"""Pure codegen & golden-fixture builder for GDScript/Python protocol parity."""

from __future__ import annotations

import argparse
import difflib
import sys
from enum import StrEnum
from pathlib import Path
from typing import get_args, get_origin, get_type_hints

from onelife_schema.protocol import (
    MAX_ACTION_LEN,
    MAX_ADMIN_CMD_LEN,
    MAX_BOND_TYPE_LEN,
    MAX_CHAT_LEN,
    MAX_CLIENT_TAG_LEN,
    MAX_COORD_ABS,
    MAX_IDENTIFIER_LEN,
    MAX_KEY_LEN,
    MAX_LANGUAGE_LEN,
    MAX_SLOT_INDEX,
    MAX_SOCIAL_OP_LEN,
    MAX_SOCIAL_TARGET_LEN,
    MIN_SLOT_INDEX,
    AdminCommand,
    AdminResponse,
    AuthErrorCode,
    AuthLogin,
    AuthResult,
    ChatEvent,
    ChunkDeltaBatch,
    ClientMsg,
    DeathSummary,
    EntityDelta,
    EntityDeltaBatch,
    Ping,
    PlayerMove,
    PlayerStatsUpdate,
    Pong,
    RoleLevel,
    SayChat,
    ServerMsg,
    SocialBondInfo,
    SocialCommand,
    SocialInviteEvent,
    SocialUpdate,
    SoulAwaken,
    TileAction,
    TileDelta,
    VogStateUpdate,
    WelcomeSnapshot,
    encode_msg,
)
from onelife_schema.version import (
    ASSET_SCHEMA_VERSION,
    DEFAULT_DATA_VERSION,
    PROTOCOL_VERSION,
    assert_int64_recursive,
)


def _gd_type_name(py_type: object) -> str:
    if py_type is bool:
        return "bool"
    if py_type is int:
        return "int"
    if py_type is float:
        return "float"
    if py_type is str or (isinstance(py_type, type) and issubclass(py_type, StrEnum)):
        return "string"
    origin = get_origin(py_type)
    if origin in (tuple, list):
        return "array"
    if origin is dict:
        return "dictionary"
    raise ValueError(f"Unsupported required field type for GDScript codegen: {py_type!r}")


def _extract_union_tags(
    union_alias: object,
) -> list[tuple[str, tuple[str, ...], tuple[str, ...], dict[str, str]]]:
    args = get_args(union_alias)
    inner_union = args[0] if args else union_alias
    members = get_args(inner_union)
    result: list[tuple[str, tuple[str, ...], tuple[str, ...], dict[str, str]]] = []
    for member in members:
        raw_tag = getattr(member.__struct_config__, "tag", None)
        tag = str(raw_tag) if raw_tag is not None else ""
        if not tag.strip():
            raise ValueError(f"Protocol struct {member.__name__} is missing a non-empty tag")
        fields = tuple(str(f) for f in member.__struct_fields__)
        defaults = tuple(getattr(member, "__struct_defaults__", ()))
        n_required = len(fields) - len(defaults)
        required = fields[:n_required]
        hints = get_type_hints(member)
        req_types = {f: _gd_type_name(hints[f]) for f in required}
        result.append((tag, fields, required, req_types))
    return result


def generate_gdscript_protocol() -> str:
    """Generate strictly typed GDScript constants and schema metadata from protocol.py."""
    client_tags = _extract_union_tags(ClientMsg)
    server_tags = _extract_union_tags(ServerMsg)

    lines = [
        "# GENERATED FILE — DO NOT EDIT MANUALLY.",
        "# Source: packages/schema/src/onelife_schema/protocol.py",
        "@tool",
        "class_name GeneratedProtocol",
        "extends RefCounted",
        "",
        f"const ASSET_SCHEMA_VERSION: int = {ASSET_SCHEMA_VERSION}",
        f"const PROTOCOL_VERSION: int = {PROTOCOL_VERSION}",
        f"const DEFAULT_DATA_VERSION: int = {DEFAULT_DATA_VERSION}",
        'const TAG_FIELD: String = "t"',
        "",
        "# Client message validation bounds",
        f"const MAX_IDENTIFIER_LEN: int = {MAX_IDENTIFIER_LEN}",
        f"const MAX_KEY_LEN: int = {MAX_KEY_LEN}",
        f"const MAX_CLIENT_TAG_LEN: int = {MAX_CLIENT_TAG_LEN}",
        f"const MAX_LANGUAGE_LEN: int = {MAX_LANGUAGE_LEN}",
        f"const MAX_ACTION_LEN: int = {MAX_ACTION_LEN}",
        f"const MAX_CHAT_LEN: int = {MAX_CHAT_LEN}",
        f"const MAX_ADMIN_CMD_LEN: int = {MAX_ADMIN_CMD_LEN}",
        f"const MAX_SOCIAL_OP_LEN: int = {MAX_SOCIAL_OP_LEN}",
        f"const MAX_BOND_TYPE_LEN: int = {MAX_BOND_TYPE_LEN}",
        f"const MAX_SOCIAL_TARGET_LEN: int = {MAX_SOCIAL_TARGET_LEN}",
        f"const MAX_COORD_ABS: int = {MAX_COORD_ABS}",
        f"const MIN_SLOT_INDEX: int = {MIN_SLOT_INDEX}",
        f"const MAX_SLOT_INDEX: int = {MAX_SLOT_INDEX}",
        "",
        "# Message tag constants",
    ]
    for tag, _fields, _req, _rtypes in client_tags + server_tags:
        const_name = f"TAG_{tag.upper()}"
        lines.append(f'const {const_name}: String = "{tag}"')

    lines.extend(["", "# RoleLevel constants"])
    for role in RoleLevel:
        lines.append(f'const ROLE_{role.name}: String = "{role.value}"')

    lines.extend(["", "const ROLE_LEVELS: Dictionary = {"])
    for role in RoleLevel:
        lines.append(f'\t"{role.name}": "{role.value}",')

    lines.extend(["}", "", "# AuthErrorCode constants"])
    for err in AuthErrorCode:
        lines.append(f'const AUTH_ERROR_{err.name}: String = "{err.value}"')

    lines.extend(["", "const AUTH_ERROR_CODES: Dictionary = {"])
    for err in AuthErrorCode:
        lines.append(f'\t"{err.name}": "{err.value}",')
    lines.extend(["}", "", "const CLIENT_TAGS: Dictionary = {"])
    for tag, fields, _req, _rtypes in client_tags:
        field_list = ", ".join(f'"{f}"' for f in fields)
        lines.append(f'\t"{tag}": [{field_list}],')
    lines.extend(["}", "", "const CLIENT_REQUIRED_FIELDS: Dictionary = {"])
    for tag, _fields, req, _rtypes in client_tags:
        req_list = ", ".join(f'"{f}"' for f in req)
        lines.append(f'\t"{tag}": [{req_list}],')
    lines.extend(["}", "", "const CLIENT_REQUIRED_FIELD_TYPES: Dictionary = {"])
    for tag, _fields, _req, rtypes in client_tags:
        type_pairs = ", ".join(f'"{k}": "{v}"' for k, v in rtypes.items())
        lines.append(f'\t"{tag}": {{{type_pairs}}},')
    lines.extend(["}", "", "const SERVER_TAGS: Dictionary = {"])
    for tag, fields, _req, _rtypes in server_tags:
        field_list = ", ".join(f'"{f}"' for f in fields)
        lines.append(f'\t"{tag}": [{field_list}],')
    lines.extend(["}", "", "const SERVER_REQUIRED_FIELDS: Dictionary = {"])
    for tag, _fields, req, _rtypes in server_tags:
        req_list = ", ".join(f'"{f}"' for f in req)
        lines.append(f'\t"{tag}": [{req_list}],')
    lines.extend(["}", "", "const SERVER_REQUIRED_FIELD_TYPES: Dictionary = {"])
    for tag, _fields, _req, rtypes in server_tags:
        type_pairs = ", ".join(f'"{k}": "{v}"' for k, v in rtypes.items())
        lines.append(f'\t"{tag}": {{{type_pairs}}},')
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def build_golden_protocol_fixtures() -> dict[str, bytes]:
    """Build canonical golden MessagePack payloads for cross-language round-trip verification."""
    samples: dict[str, ClientMsg | ServerMsg] = {
        "client_auth_login": AuthLogin(
            protocol_version=PROTOCOL_VERSION,
            identifier="soul_alice",
            key="ABCD-EFGH-JKLM-NPQR-STUV",
            client_tag="godot4_thin",
            language="Chinese",
            data_version=DEFAULT_DATA_VERSION,
        ),
        "client_player_move": PlayerMove(seq=42, target_x=-128, target_y=64),
        "client_tile_action": TileAction(seq=43, action="use", x=10, y=-5, slot_index=0),
        "client_say_chat": SayChat(text="你好，篝火已经生好了！"),
        "client_social_cmd": SocialCommand(op="invite", bond_type="lover", target="Bob"),
        "client_admin_cmd": AdminCommand(raw_command="/tp 12 -34"),
        "client_ping": Ping(client_ts_ms=1764390000123),
        "server_auth_result": AuthResult(
            ok=True,
            role=RoleLevel.ADMIN,
            soul_id="Alice",
            error_code=AuthErrorCode.NONE,
            message="ok",
        ),
        "server_welcome": WelcomeSnapshot(
            protocol_version=PROTOCOL_VERSION,
            data_version=DEFAULT_DATA_VERSION,
            player_entity_id=1001,
            is_eve=False,
            mother_name="EVE LYN",
            birth_x=120,
            birth_y=-45,
            lineage_eve_id=88,
            role=RoleLevel.PLAYER,
            home_x=100,
            home_y=-40,
            has_home=True,
        ),
        "server_chunk_delta": ChunkDeltaBatch(
            chunk_x=3,
            chunk_y=-2,
            tiles=(
                TileDelta(
                    x=96,
                    y=-64,
                    object_id=143,
                    contained_ids=(31, 31),
                    metadata_id=5,
                    floor_id=50,
                ),
                TileDelta(x=97, y=-64, object_id=0),
            ),
            biome_quads=(0, 1, 2, 3),
        ),
        "server_entity_delta": EntityDeltaBatch(
            server_tick=123456,
            entities=(
                EntityDelta(
                    entity_id=1001,
                    object_id=19,
                    x=120.5,
                    y=-45.25,
                    facing=1,
                    age=18.5,
                    held_object_id=549,
                    clothing_ids=(214, 0, 0, 0, 0, 0),
                    name="ALICE",
                    soul_id="Alice",
                    cursed=False,
                    mounted_object_id=77,
                    held_contained_ids=(31,),
                    bleeding=True,
                    emote="happy",
                    held_player_id=1002,
                    carried_by_entity_id=0,
                ),
            ),
            removed_ids=(999,),
        ),
        "server_stats_update": PlayerStatsUpdate(
            age=18.5,
            food=12,
            max_food=20,
            temperature=0.52,
            yum_bonus=4,
            last_ate_id=31,
            craving_id=40,
            home_x=100,
            home_y=-40,
            has_home=True,
            bleeding=True,
            dying=False,
        ),
        "server_soul_awaken": SoulAwaken(entity_id=1001, soul_id="Alice"),
        "server_social_invite": SocialInviteEvent(
            from_entity_id=1002,
            from_label="BOB",
            bond_type="bro",
            expires_in_sec=30.0,
        ),
        "server_social_update": SocialUpdate(
            bonds=(
                SocialBondInfo(
                    partner_entity_id=1002,
                    partner_name="BOB",
                    partner_soul_id="BobSoul",
                    bond_type="bro",
                    is_golden_couple=False,
                ),
            ),
            status_message="已结为基友",
        ),
        "server_chat_event": ChatEvent(
            speaker_entity_id=1001,
            speaker_name="ALICE",
            text="欢迎来到部落",
            is_system=False,
            is_curse=False,
        ),
        "server_admin_resp": AdminResponse(ok=True, text="已传送至 (12, -34)"),
        "server_vog_state": VogStateUpdate(enabled=True, center_x=120, center_y=-45),
        "server_death_summary": DeathSummary(
            age_years=60,
            character_name="ALICE",
            soul_id="Alice",
            lineage_eve_id=88,
            death_reason="老死",
            yum_bonus=12,
            active_bond_count=2,
        ),
        "server_pong": Pong(client_ts_ms=1764390000123, server_ts_ms=1764390000145),
    }

    fixtures: dict[str, bytes] = {}
    for name, msg in samples.items():
        assert_int64_recursive(msg, name)
        fixtures[name] = encode_msg(msg)
    return fixtures


def main(argv: list[str] | None = None) -> int:
    """CLI for checking drift or regenerating client/scripts/protocol/generated_protocol.gd."""
    parser = argparse.ArgumentParser(
        description="Generate or drift-check GDScript protocol definitions from protocol.py"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--check",
        type=Path,
        metavar="PATH",
        help="Verify PATH matches generated GDScript protocol (exit 1 on drift)",
    )
    group.add_argument(
        "--write",
        type=Path,
        metavar="PATH",
        help="Write generated GDScript protocol to PATH",
    )
    args = parser.parse_args(argv)
    generated = generate_gdscript_protocol()

    if args.write is not None:
        target: Path = args.write
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(generated, encoding="utf-8", newline="\n")
        return 0

    check_path: Path = args.check
    if not check_path.is_file():
        print(f"Missing generated protocol file: {check_path}", file=sys.stderr)
        return 1
    existing = check_path.read_text(encoding="utf-8")
    if existing != generated:
        diff = "".join(
            difflib.unified_diff(
                existing.splitlines(keepends=True),
                generated.splitlines(keepends=True),
                fromfile=str(check_path),
                tofile="generated",
            )
        )
        print(f"Protocol codegen drift detected in {check_path}:\n{diff}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
