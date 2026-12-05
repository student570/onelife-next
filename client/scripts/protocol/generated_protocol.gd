# GENERATED FILE — DO NOT EDIT MANUALLY.
# Source: packages/schema/src/onelife_schema/protocol.py
@tool
class_name GeneratedProtocol
extends RefCounted

const ASSET_SCHEMA_VERSION: int = 1
const PROTOCOL_VERSION: int = 442
const DEFAULT_DATA_VERSION: int = 437
const TAG_FIELD: String = "t"

# Client message validation bounds
const MAX_IDENTIFIER_LEN: int = 128
const MAX_KEY_LEN: int = 128
const MAX_CLIENT_TAG_LEN: int = 64
const MAX_LANGUAGE_LEN: int = 32
const MAX_ACTION_LEN: int = 32
const MAX_CHAT_LEN: int = 512
const MAX_ADMIN_CMD_LEN: int = 512
const MAX_SOCIAL_OP_LEN: int = 32
const MAX_BOND_TYPE_LEN: int = 32
const MAX_SOCIAL_TARGET_LEN: int = 128
const MAX_COORD_ABS: int = 10000000
const MIN_SLOT_INDEX: int = -1
const MAX_SLOT_INDEX: int = 64

# Message tag constants
const TAG_AUTH_LOGIN: String = "auth_login"
const TAG_PLAYER_MOVE: String = "player_move"
const TAG_TILE_ACTION: String = "tile_action"
const TAG_SAY_CHAT: String = "say_chat"
const TAG_SOCIAL_CMD: String = "social_cmd"
const TAG_ADMIN_CMD: String = "admin_cmd"
const TAG_PING: String = "ping"
const TAG_AUTH_RESULT: String = "auth_result"
const TAG_WELCOME: String = "welcome"
const TAG_CHUNK_DELTA: String = "chunk_delta"
const TAG_ENTITY_DELTA: String = "entity_delta"
const TAG_STATS_UPDATE: String = "stats_update"
const TAG_SOUL_AWAKEN: String = "soul_awaken"
const TAG_SOCIAL_INVITE: String = "social_invite"
const TAG_SOCIAL_UPDATE: String = "social_update"
const TAG_CHAT_EVENT: String = "chat_event"
const TAG_ADMIN_RESP: String = "admin_resp"
const TAG_VOG_STATE: String = "vog_state"
const TAG_DEATH_SUMMARY: String = "death_summary"
const TAG_TUTORIAL_STATE: String = "tutorial_state"
const TAG_PONG: String = "pong"

# RoleLevel constants
const ROLE_PLAYER: String = "player"
const ROLE_ADMIN: String = "admin"

const ROLE_LEVELS: Dictionary = {
	"PLAYER": "player",
	"ADMIN": "admin",
}

# AuthErrorCode constants
const AUTH_ERROR_NONE: String = ""
const AUTH_ERROR_AUTH_FAILED: String = "auth_failed"
const AUTH_ERROR_ACCOUNT_BANNED: String = "account_banned"
const AUTH_ERROR_ACCOUNT_INACTIVE: String = "account_inactive"
const AUTH_ERROR_VERSION_MISMATCH: String = "version_mismatch"
const AUTH_ERROR_SERVER_BUSY: String = "server_busy"
const AUTH_ERROR_RATE_LIMITED: String = "rate_limited"

const AUTH_ERROR_CODES: Dictionary = {
	"NONE": "",
	"AUTH_FAILED": "auth_failed",
	"ACCOUNT_BANNED": "account_banned",
	"ACCOUNT_INACTIVE": "account_inactive",
	"VERSION_MISMATCH": "version_mismatch",
	"SERVER_BUSY": "server_busy",
	"RATE_LIMITED": "rate_limited",
}

const CLIENT_TAGS: Dictionary = {
	"auth_login": ["protocol_version", "identifier", "key", "client_tag", "language", "data_version", "tutorial_mode"],
	"player_move": ["seq", "target_x", "target_y"],
	"tile_action": ["seq", "action", "x", "y", "slot_index"],
	"say_chat": ["text"],
	"social_cmd": ["op", "bond_type", "target"],
	"admin_cmd": ["raw_command"],
	"ping": ["client_ts_ms"],
}

const CLIENT_REQUIRED_FIELDS: Dictionary = {
	"auth_login": ["protocol_version", "identifier", "key"],
	"player_move": ["seq", "target_x", "target_y"],
	"tile_action": ["seq", "action", "x", "y"],
	"say_chat": ["text"],
	"social_cmd": ["op"],
	"admin_cmd": ["raw_command"],
	"ping": ["client_ts_ms"],
}

const CLIENT_REQUIRED_FIELD_TYPES: Dictionary = {
	"auth_login": {"protocol_version": "int", "identifier": "string", "key": "string"},
	"player_move": {"seq": "int", "target_x": "int", "target_y": "int"},
	"tile_action": {"seq": "int", "action": "string", "x": "int", "y": "int"},
	"say_chat": {"text": "string"},
	"social_cmd": {"op": "string"},
	"admin_cmd": {"raw_command": "string"},
	"ping": {"client_ts_ms": "int"},
}

const SERVER_TAGS: Dictionary = {
	"auth_result": ["ok", "role", "soul_id", "error_code", "message", "tutorial_done"],
	"welcome": ["protocol_version", "data_version", "player_entity_id", "is_eve", "mother_name", "birth_x", "birth_y", "lineage_eve_id", "role", "home_x", "home_y", "has_home", "is_tutorial", "tutorial_map"],
	"chunk_delta": ["chunk_x", "chunk_y", "tiles", "biome_quads", "biome_grid"],
	"entity_delta": ["server_tick", "entities", "removed_ids"],
	"stats_update": ["age", "food", "max_food", "temperature", "yum_bonus", "last_ate_id", "craving_id", "home_x", "home_y", "has_home", "bleeding", "dying", "fever", "yum_chain"],
	"soul_awaken": ["entity_id", "soul_id"],
	"social_invite": ["from_entity_id", "from_label", "bond_type", "expires_in_sec"],
	"social_update": ["bonds", "status_message", "clear_invite"],
	"chat_event": ["speaker_entity_id", "speaker_name", "text", "is_system", "is_curse"],
	"admin_resp": ["ok", "text"],
	"vog_state": ["enabled", "center_x", "center_y"],
	"death_summary": ["age_years", "character_name", "lineage_eve_id", "death_reason", "yum_bonus", "active_bond_count", "soul_id"],
	"tutorial_state": ["active", "map_name", "step_tag", "completed", "message"],
	"pong": ["client_ts_ms", "server_ts_ms"],
}

const SERVER_REQUIRED_FIELDS: Dictionary = {
	"auth_result": ["ok"],
	"welcome": ["protocol_version", "data_version", "player_entity_id", "is_eve", "mother_name", "birth_x", "birth_y", "lineage_eve_id", "role"],
	"chunk_delta": ["chunk_x", "chunk_y", "tiles"],
	"entity_delta": ["server_tick", "entities"],
	"stats_update": ["age", "food", "max_food", "temperature", "yum_bonus"],
	"soul_awaken": ["entity_id", "soul_id"],
	"social_invite": ["from_entity_id", "from_label", "bond_type", "expires_in_sec"],
	"social_update": ["bonds"],
	"chat_event": ["speaker_entity_id", "speaker_name", "text"],
	"admin_resp": ["ok", "text"],
	"vog_state": ["enabled", "center_x", "center_y"],
	"death_summary": ["age_years", "character_name", "lineage_eve_id", "death_reason", "yum_bonus", "active_bond_count"],
	"tutorial_state": [],
	"pong": ["client_ts_ms", "server_ts_ms"],
}

const SERVER_REQUIRED_FIELD_TYPES: Dictionary = {
	"auth_result": {"ok": "bool"},
	"welcome": {"protocol_version": "int", "data_version": "int", "player_entity_id": "int", "is_eve": "bool", "mother_name": "string", "birth_x": "int", "birth_y": "int", "lineage_eve_id": "int", "role": "string"},
	"chunk_delta": {"chunk_x": "int", "chunk_y": "int", "tiles": "array"},
	"entity_delta": {"server_tick": "int", "entities": "array"},
	"stats_update": {"age": "float", "food": "int", "max_food": "int", "temperature": "float", "yum_bonus": "int"},
	"soul_awaken": {"entity_id": "int", "soul_id": "string"},
	"social_invite": {"from_entity_id": "int", "from_label": "string", "bond_type": "string", "expires_in_sec": "float"},
	"social_update": {"bonds": "array"},
	"chat_event": {"speaker_entity_id": "int", "speaker_name": "string", "text": "string"},
	"admin_resp": {"ok": "bool", "text": "string"},
	"vog_state": {"enabled": "bool", "center_x": "int", "center_y": "int"},
	"death_summary": {"age_years": "int", "character_name": "string", "lineage_eve_id": "int", "death_reason": "string", "yum_bonus": "int", "active_bond_count": "int"},
	"tutorial_state": {},
	"pong": {"client_ts_ms": "int", "server_ts_ms": "int"},
}
