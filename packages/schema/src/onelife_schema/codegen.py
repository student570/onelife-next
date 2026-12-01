"""Pure codegen & golden-fixture builder for GDScript/Python protocol parity."""

from __future__ import annotations

from typing import get_args

from onelife_schema.protocol import (
    AdminCommand,
    AdminResponse,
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
from onelife_schema.version import ASSET_SCHEMA_VERSION, PROTOCOL_VERSION, assert_int64_recursive


def _extract_union_tags(union_alias: object) -> list[tuple[str, tuple[str, ...]]]:
    args = get_args(union_alias)
    inner_union = args[0] if args else union_alias
    members = get_args(inner_union)
    result: list[tuple[str, tuple[str, ...]]] = []
    for member in members:
        tag = str(member.__struct_config__.tag)
        fields = tuple(str(f) for f in member.__struct_fields__)
        result.append((tag, fields))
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
        'const TAG_FIELD: String = "t"',
        "",
        "const CLIENT_TAGS: Dictionary = {",
    ]
    for tag, fields in client_tags:
        field_list = ", ".join(f'"{f}"' for f in fields)
        lines.append(f'\t"{tag}": [{field_list}],')
    lines.extend(["}", "", "const SERVER_TAGS: Dictionary = {"])
    for tag, fields in server_tags:
        field_list = ", ".join(f'"{f}"' for f in fields)
        lines.append(f'\t"{tag}": [{field_list}],')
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
            error_code="",
            message="ok",
        ),
        "server_welcome": WelcomeSnapshot(
            protocol_version=PROTOCOL_VERSION,
            data_version=441,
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
                TileDelta(x=96, y=-64, object_id=143, contained_ids=(31, 31), metadata_id=0),
                TileDelta(x=97, y=-64, object_id=0),
            ),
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
