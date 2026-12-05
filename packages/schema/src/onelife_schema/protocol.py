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

from onelife_schema.version import DEFAULT_DATA_VERSION

# Canonical client-message bounds shared with GDScript codegen.
MAX_IDENTIFIER_LEN: int = 128
MAX_KEY_LEN: int = 128
MAX_CLIENT_TAG_LEN: int = 64
MAX_LANGUAGE_LEN: int = 32
MAX_ACTION_LEN: int = 32
MAX_CHAT_LEN: int = 512
MAX_ADMIN_CMD_LEN: int = 512
MAX_SOCIAL_OP_LEN: int = 32
MAX_BOND_TYPE_LEN: int = 32
MAX_SOCIAL_TARGET_LEN: int = 128
MAX_COORD_ABS: int = 10_000_000
MIN_SLOT_INDEX: int = -1
MAX_SLOT_INDEX: int = 64


class RoleLevel(StrEnum):
    PLAYER = "player"
    ADMIN = "admin"


class AuthErrorCode(StrEnum):
    """Canonical authentication / handshake error codes returned in AuthResult.error_code."""

    NONE = ""
    AUTH_FAILED = "auth_failed"
    ACCOUNT_BANNED = "account_banned"
    ACCOUNT_INACTIVE = "account_inactive"
    VERSION_MISMATCH = "version_mismatch"
    SERVER_BUSY = "server_busy"
    RATE_LIMITED = "rate_limited"


class TileDelta(msgspec.Struct, frozen=True):
    x: int
    y: int
    object_id: int
    contained_ids: tuple[int, ...] = ()
    metadata_id: int = 0
    floor_id: int = 0
    from_x: int | None = None
    from_y: int | None = None
    move_duration_ms: int = 0
    facing: int = 0
    contained_sub_ids: tuple[tuple[int, ...], ...] = ()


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
    speed_mult: float = 1.0
    clothing_contained: tuple[tuple[int, ...], ...] = ()
    mounted_contained_ids: tuple[int, ...] = ()
    held_contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    fever: bool = False
    leader_entity_id: int = 0
    mounted_contained_sub_ids: tuple[tuple[int, ...], ...] = ()


class SocialBondInfo(msgspec.Struct, frozen=True):
    partner_entity_id: int
    partner_name: str
    bond_type: str
    partner_soul_id: str | None = None
    is_golden_couple: bool = False


# --- Client -> Server Messages ---


class AuthLogin(msgspec.Struct, tag_field="t", tag="auth_login", frozen=True):
    protocol_version: int
    identifier: str
    key: str
    client_tag: str = "godot4_thin"
    language: str = "Chinese"
    data_version: int = DEFAULT_DATA_VERSION
    tutorial_mode: int = 0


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
    tutorial_done: bool = False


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
    is_tutorial: bool = False
    tutorial_map: str = ""


class ChunkDeltaBatch(msgspec.Struct, tag_field="t", tag="chunk_delta", frozen=True):
    chunk_x: int
    chunk_y: int
    tiles: tuple[TileDelta, ...]
    biome_quads: tuple[int, ...] = ()
    biome_grid: bytes = b""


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
    fever: bool = False
    yum_chain: int = 0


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
    clear_invite: bool = False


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
    lineage_eve_id: int
    death_reason: str
    yum_bonus: int
    active_bond_count: int
    soul_id: str | None = None


class TutorialStateUpdate(msgspec.Struct, tag_field="t", tag="tutorial_state", frozen=True):
    active: bool = True
    map_name: str = ""
    step_tag: str = ""
    completed: bool = False
    message: str = ""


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
    | TutorialStateUpdate
    | Pong,
    msgspec.Meta(title="ServerMsg"),
]

_CLIENT_DECODER = msgspec.msgpack.Decoder(ClientMsg)
_SERVER_DECODER = msgspec.msgpack.Decoder(ServerMsg)


def encode_msg(msg: ClientMsg | ServerMsg) -> bytes:
    """Encode a protocol message to Map-based Tagged MessagePack bytes."""
    from onelife_schema.version import assert_int64_recursive

    assert_int64_recursive(msg, "protocol_msg")
    return msgspec.msgpack.encode(msg)


def decode_client_msg(payload: bytes, *, validate: bool = True) -> ClientMsg:
    """Decode Map-based Tagged MessagePack bytes into a ClientMsg."""
    msg = _CLIENT_DECODER.decode(payload)
    if validate:
        validate_client_msg_bounds(msg)
    return msg


def decode_server_msg(payload: bytes) -> ServerMsg:
    """Decode Map-based Tagged MessagePack bytes into a ServerMsg."""
    return _SERVER_DECODER.decode(payload)


def _has_forbidden_ctl(text: str) -> bool:
    return "\x00" in text or "\r" in text or "\n" in text


def _exceeds_max_len(text: str, max_len: int) -> bool:
    return len(text) > max_len or len(text.encode("utf-8")) > max_len


def validate_client_msg_bounds(msg: ClientMsg) -> None:
    """Enforce strict numeric, coordinate, control-char, and string length bounds on ClientMsg."""
    from onelife_schema.version import assert_int64_recursive

    assert_int64_recursive(msg, "client_msg")
    if isinstance(msg, AuthLogin):
        if msg.protocol_version <= 0:
            raise ValueError("AuthLogin.protocol_version must be positive")
        if msg.data_version < 0:
            raise ValueError("AuthLogin.data_version must be non-negative")
        if msg.tutorial_mode < 0 or msg.tutorial_mode > 2:
            raise ValueError("AuthLogin.tutorial_mode must be in 0..2")
        if not msg.identifier.strip():
            raise ValueError("AuthLogin identifier must be non-empty")
        if (
            _exceeds_max_len(msg.identifier, MAX_IDENTIFIER_LEN)
            or _exceeds_max_len(msg.key, MAX_KEY_LEN)
            or _exceeds_max_len(msg.client_tag, MAX_CLIENT_TAG_LEN)
            or _exceeds_max_len(msg.language, MAX_LANGUAGE_LEN)
        ):
            raise ValueError("AuthLogin field exceeds maximum length")
        if (
            _has_forbidden_ctl(msg.identifier)
            or _has_forbidden_ctl(msg.key)
            or _has_forbidden_ctl(msg.client_tag)
            or _has_forbidden_ctl(msg.language)
        ):
            raise ValueError("AuthLogin field must not contain NUL or CR/LF control characters")
    elif isinstance(msg, PlayerMove):
        if msg.seq < 0:
            raise ValueError("PlayerMove.seq must be non-negative")
        if abs(msg.target_x) > MAX_COORD_ABS or abs(msg.target_y) > MAX_COORD_ABS:
            raise ValueError("PlayerMove target coordinates out of bounds")
    elif isinstance(msg, TileAction):
        if msg.seq < 0:
            raise ValueError("TileAction.seq must be non-negative")
        if (
            not msg.action.strip()
            or _exceeds_max_len(msg.action, MAX_ACTION_LEN)
            or _has_forbidden_ctl(msg.action)
            or abs(msg.x) > MAX_COORD_ABS
            or abs(msg.y) > MAX_COORD_ABS
            or not (MIN_SLOT_INDEX <= msg.slot_index <= MAX_SLOT_INDEX)
        ):
            raise ValueError("TileAction field out of bounds")
    elif isinstance(msg, SayChat):
        if _has_forbidden_ctl(msg.text):
            raise ValueError("SayChat text must not contain NUL or CR/LF control characters")
        if _exceeds_max_len(msg.text, MAX_CHAT_LEN):
            raise ValueError(f"SayChat text exceeds {MAX_CHAT_LEN} bytes/characters")
    elif isinstance(msg, SocialCommand):
        if not msg.op.strip():
            raise ValueError("SocialCommand.op must be non-empty")
        if (
            _has_forbidden_ctl(msg.op)
            or _has_forbidden_ctl(msg.bond_type)
            or _has_forbidden_ctl(msg.target)
        ):
            raise ValueError("SocialCommand field must not contain NUL or CR/LF control characters")
        if (
            _exceeds_max_len(msg.op, MAX_SOCIAL_OP_LEN)
            or _exceeds_max_len(msg.bond_type, MAX_BOND_TYPE_LEN)
            or _exceeds_max_len(msg.target, MAX_SOCIAL_TARGET_LEN)
        ):
            raise ValueError("SocialCommand field exceeds maximum length")
    elif isinstance(msg, AdminCommand):
        if _has_forbidden_ctl(msg.raw_command):
            raise ValueError("AdminCommand must not contain NUL or CR/LF control characters")
        if _exceeds_max_len(msg.raw_command, MAX_ADMIN_CMD_LEN):
            raise ValueError(f"AdminCommand exceeds {MAX_ADMIN_CMD_LEN} bytes/characters")
    elif msg.client_ts_ms < 0:
        raise ValueError("Ping.client_ts_ms must be non-negative")
