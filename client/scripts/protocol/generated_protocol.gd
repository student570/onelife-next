# GENERATED FILE — DO NOT EDIT MANUALLY.
# Source: packages/schema/src/onelife_schema/protocol.py
@tool
class_name GeneratedProtocol
extends RefCounted

const ASSET_SCHEMA_VERSION: int = 1
const PROTOCOL_VERSION: int = 442
const TAG_FIELD: String = "t"

const CLIENT_TAGS: Dictionary = {
	"auth_login": ["protocol_version", "identifier", "key", "client_tag", "language", "data_version"],
	"player_move": ["seq", "target_x", "target_y"],
	"tile_action": ["seq", "action", "x", "y", "slot_index"],
	"say_chat": ["text"],
	"social_cmd": ["op", "bond_type", "target"],
	"admin_cmd": ["raw_command"],
	"ping": ["client_ts_ms"],
}

const SERVER_TAGS: Dictionary = {
	"auth_result": ["ok", "role", "soul_id", "error_code", "message"],
	"welcome": ["protocol_version", "data_version", "player_entity_id", "is_eve", "mother_name", "birth_x", "birth_y", "lineage_eve_id", "role", "home_x", "home_y", "has_home"],
	"chunk_delta": ["chunk_x", "chunk_y", "tiles", "biome_quads"],
	"entity_delta": ["server_tick", "entities", "removed_ids"],
	"stats_update": ["age", "food", "max_food", "temperature", "yum_bonus", "last_ate_id", "craving_id", "home_x", "home_y", "has_home", "bleeding", "dying"],
	"soul_awaken": ["entity_id", "soul_id"],
	"social_invite": ["from_entity_id", "from_label", "bond_type", "expires_in_sec"],
	"social_update": ["bonds", "status_message"],
	"chat_event": ["speaker_entity_id", "speaker_name", "text", "is_system", "is_curse"],
	"admin_resp": ["ok", "text"],
	"vog_state": ["enabled", "center_x", "center_y"],
	"death_summary": ["age_years", "character_name", "soul_id", "lineage_eve_id", "death_reason", "yum_bonus", "active_bond_count"],
	"pong": ["client_ts_ms", "server_ts_ms"],
}
