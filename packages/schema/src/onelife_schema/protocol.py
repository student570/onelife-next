"""Map-based Tagged MessagePack network protocol schemas (tag_field='t', NO array_like).

Wire format guarantees:
- All messages serialize as MessagePack maps with string tag discriminator key `"t"`.
- Unknown fields are ignored by decoders for forward compatibility.
- All integers fit signed int64; all floating-point fields use IEEE-754 float64.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, TypeAlias

import msgspec


class RoleLevel(StrEnum):
    PLAYER = "player"
    ADMIN = "admin"


class TileDelta(msgspec.Struct, frozen=True):
    x: int
    y: int
    object_id: int
    contained_ids: tuple[int, ...] = ()
    metadata_id: int = 0
    floor_id: int = 0


class EntityDelta(msgspec.Struct, frozen=True):
    entity_id: int
    object_id: int
    x: float
    y: float
    facing: int
    age: float
    held_object_id: int = 0
    clothing_ids: tuple[int, ...] = ()
    name: str = ""
    soul_id: str | None = None
    cursed: bool = False
    mounted_object_id: int = 0
    held_contained_ids: tuple[int, ...] = ()
    bleeding: bool = False
    emote: str = ""
    held_player_id: int = 0
    carried_by_entity_id: int = 0


class SocialBondInfo(msgspec.Struct, frozen=True):
    partner_entity_id: int
    partner_name: str
    partner_soul_id: str | None
    bond_type: str
    is_golden_couple: bool = False


# --- Client -> Server Messages ---


class AuthLogin(msgspec.Struct, tag_field="t", tag="auth_login", frozen=True):
    protocol_version: int
    identifier: str
    key: str
    client_tag: str = "godot4_thin"
    language: str = "Chinese"
    data_version: int = 441


class PlayerMove(msgspec.Struct, tag_field="t", tag="player_move", frozen=True):
    seq: int
    target_x: int
    target_y: int


class TileAction(msgspec.Struct, tag_field="t", tag="tile_action", frozen=True):
    seq: int
    action: str
    x: int
    y: int
    slot_index: int = -1


class SayChat(msgspec.Struct, tag_field="t", tag="say_chat", frozen=True):
    text: str


class SocialCommand(msgspec.Struct, tag_field="t", tag="social_cmd", frozen=True):
    op: str
    bond_type: str = ""
    target: str = ""


class AdminCommand(msgspec.Struct, tag_field="t", tag="admin_cmd", frozen=True):
    raw_command: str


class Ping(msgspec.Struct, tag_field="t", tag="ping", frozen=True):
    client_ts_ms: int


ClientMsg: TypeAlias = Annotated[
    AuthLogin | PlayerMove | TileAction | SayChat | SocialCommand | AdminCommand | Ping,
    msgspec.Meta(title="ClientMsg"),
]


# --- Server -> Client Messages ---


class AuthResult(msgspec.Struct, tag_field="t", tag="auth_result", frozen=True):
    ok: bool
    role: RoleLevel = RoleLevel.PLAYER
    soul_id: str | None = None
    error_code: str = ""
    message: str = ""


class WelcomeSnapshot(msgspec.Struct, tag_field="t", tag="welcome", frozen=True):
    protocol_version: int
    data_version: int
    player_entity_id: int
    is_eve: bool
    mother_name: str
    birth_x: int
    birth_y: int
    lineage_eve_id: int
    role: RoleLevel
    home_x: int = 0
    home_y: int = 0
    has_home: bool = False


class ChunkDeltaBatch(msgspec.Struct, tag_field="t", tag="chunk_delta", frozen=True):
    chunk_x: int
    chunk_y: int
    tiles: tuple[TileDelta, ...]
    biome_quads: tuple[int, ...] = ()


class EntityDeltaBatch(msgspec.Struct, tag_field="t", tag="entity_delta", frozen=True):
    server_tick: int
    entities: tuple[EntityDelta, ...]
    removed_ids: tuple[int, ...] = ()


class PlayerStatsUpdate(msgspec.Struct, tag_field="t", tag="stats_update", frozen=True):
    age: float
    food: int
    max_food: int
    temperature: float
    yum_bonus: int
    last_ate_id: int = 0
    craving_id: int = 0
    home_x: int = 0
    home_y: int = 0
    has_home: bool = False
    bleeding: bool = False
    dying: bool = False


class SoulAwaken(msgspec.Struct, tag_field="t", tag="soul_awaken", frozen=True):
    entity_id: int
    soul_id: str


class SocialInviteEvent(msgspec.Struct, tag_field="t", tag="social_invite", frozen=True):
    from_entity_id: int
    from_label: str
    bond_type: str
    expires_in_sec: float


class SocialUpdate(msgspec.Struct, tag_field="t", tag="social_update", frozen=True):
    bonds: tuple[SocialBondInfo, ...]
    status_message: str = ""


class ChatEvent(msgspec.Struct, tag_field="t", tag="chat_event", frozen=True):
    speaker_entity_id: int
    speaker_name: str
    text: str
    is_system: bool = False
    is_curse: bool = False


class AdminResponse(msgspec.Struct, tag_field="t", tag="admin_resp", frozen=True):
    ok: bool
    text: str


class VogStateUpdate(msgspec.Struct, tag_field="t", tag="vog_state", frozen=True):
    enabled: bool
    center_x: int
    center_y: int


class DeathSummary(msgspec.Struct, tag_field="t", tag="death_summary", frozen=True):
    age_years: int
    character_name: str
    soul_id: str | None
    lineage_eve_id: int
    death_reason: str
    yum_bonus: int
    active_bond_count: int


class Pong(msgspec.Struct, tag_field="t", tag="pong", frozen=True):
    client_ts_ms: int
    server_ts_ms: int


ServerMsg: TypeAlias = Annotated[
    AuthResult
    | WelcomeSnapshot
    | ChunkDeltaBatch
    | EntityDeltaBatch
    | PlayerStatsUpdate
    | SoulAwaken
    | SocialInviteEvent
    | SocialUpdate
    | ChatEvent
    | AdminResponse
    | VogStateUpdate
    | DeathSummary
    | Pong,
    msgspec.Meta(title="ServerMsg"),
]

_CLIENT_DECODER = msgspec.msgpack.Decoder(ClientMsg)
_SERVER_DECODER = msgspec.msgpack.Decoder(ServerMsg)


def encode_msg(msg: ClientMsg | ServerMsg) -> bytes:
    """Encode a protocol message to Map-based Tagged MessagePack bytes."""
    return msgspec.msgpack.encode(msg)


def decode_client_msg(payload: bytes) -> ClientMsg:
    """Decode Map-based Tagged MessagePack bytes into a ClientMsg."""
    return _CLIENT_DECODER.decode(payload)


def decode_server_msg(payload: bytes) -> ServerMsg:
    """Decode Map-based Tagged MessagePack bytes into a ServerMsg."""
    return _SERVER_DECODER.decode(payload)


def validate_client_msg_bounds(msg: ClientMsg) -> None:
    """Enforce strict numeric, coordinate, and string length bounds on ClientMsg."""
    from onelife_schema.version import assert_int64_recursive

    assert_int64_recursive(msg, "client_msg")
    if isinstance(msg, AuthLogin):
        if len(msg.identifier) > 128 or len(msg.key) > 128 or len(msg.client_tag) > 64:
            raise ValueError("AuthLogin field exceeds maximum length")
    elif isinstance(msg, PlayerMove):
        if abs(msg.target_x) > 10_000_000 or abs(msg.target_y) > 10_000_000:
            raise ValueError("PlayerMove target coordinates out of bounds")
    elif isinstance(msg, TileAction):
        if len(msg.action) > 32 or abs(msg.x) > 10_000_000 or abs(msg.y) > 10_000_000:
            raise ValueError("TileAction field out of bounds")
    elif isinstance(msg, SayChat):
        if len(msg.text) > 512:
            raise ValueError("SayChat text exceeds 512 characters")
    elif isinstance(msg, SocialCommand):
        if len(msg.op) > 32 or len(msg.bond_type) > 32 or len(msg.target) > 128:
            raise ValueError("SocialCommand field exceeds maximum length")
    elif isinstance(msg, AdminCommand) and len(msg.raw_command) > 512:
        raise ValueError("AdminCommand exceeds 512 characters")
