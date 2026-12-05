class_name WSPacketCodec
extends RefCounted
## Binary chunk_delta packet sniffing, outbound/inbound protocol codec helpers,
## and inbound packet validation/tag-signal mapping for WSClient.

const CHUNK_TAG_BYTES: PackedByteArray = [99, 104, 117, 110, 107, 95, 100, 101, 108, 116, 97]
## MsgPack exact key-value byte patterns for {"t": "chunk_delta"}:
## fixstr("t") = [0xa1, 0x74], str8("t") = [0xd9, 0x01, 0x74]
## fixstr("chunk_delta") = [0xab, ...], str8("chunk_delta") = [0xd9, 0x0b, ...]
const CHUNK_KV_FIX_FIX: PackedByteArray = [0xa1, 0x74, 0xab, 99, 104, 117, 110, 107, 95, 100, 101, 108, 116, 97]
const CHUNK_KV_FIX_STR8: PackedByteArray = [0xa1, 0x74, 0xd9, 0x0b, 99, 104, 117, 110, 107, 95, 100, 101, 108, 116, 97]
const CHUNK_KV_STR8_FIX: PackedByteArray = [0xd9, 0x01, 0x74, 0xab, 99, 104, 117, 110, 107, 95, 100, 101, 108, 116, 97]
const CHUNK_KV_STR8_STR8: PackedByteArray = [0xd9, 0x01, 0x74, 0xd9, 0x0b, 99, 104, 117, 110, 107, 95, 100, 101, 108, 116, 97]
const CHUNK_TYPE_FIX_FIX: PackedByteArray = [0xa4, 0x74, 0x79, 0x70, 0x65, 0xab, 99, 104, 117, 110, 107, 95, 100, 101, 108, 116, 97]
const CHUNK_TYPE_FIX_STR8: PackedByteArray = [0xa4, 0x74, 0x79, 0x70, 0x65, 0xd9, 0x0b, 99, 104, 117, 110, 107, 95, 100, 101, 108, 116, 97]

const SIMPLE_TAG_SIGNALS: Dictionary = {
	"chunk_delta": "chunk_delta_received",
	"entity_delta": "entity_delta_received",
	"stats_update": "stats_received",
	"death_summary": "death_received",
	"soul_awaken": "soul_awaken_received",
	"social_invite": "social_invite_received",
	"social_update": "social_update_received",
	"chat_event": "chat_event_received",
	"admin_resp": "admin_resp_received",
	"vog_state": "vog_state_received",
}


static func contains_pattern_in_prefix(raw: PackedByteArray, pat: PackedByteArray, max_offset: int) -> bool:
	var n: int = raw.size()
	var plen: int = pat.size()
	if n < plen + 1:
		return false
	var scan_limit: int = mini(n - plen, max_offset)
	var first_b: int = pat[0]
	for i: int in range(1, scan_limit + 1):
		if raw[i] != first_b:
			continue
		var matched: bool = true
		for j: int in range(1, plen):
			if raw[i + j] != pat[j]:
				matched = false
				break
		if matched:
			return true
	return false


static func is_raw_chunk_delta(raw: PackedByteArray) -> bool:
	var n: int = raw.size()
	if n < CHUNK_KV_FIX_FIX.size() + 1:
		return false
	var header: int = raw[0]
	var is_map: bool = (header & 0xf0) == 0x80 or header == 0xde or header == 0xdf
	if not is_map:
		return false
	if contains_pattern_in_prefix(raw, CHUNK_KV_FIX_FIX, 96):
		return true
	if contains_pattern_in_prefix(raw, CHUNK_KV_FIX_STR8, 96):
		return true
	if contains_pattern_in_prefix(raw, CHUNK_KV_STR8_FIX, 96):
		return true
	if contains_pattern_in_prefix(raw, CHUNK_KV_STR8_STR8, 96):
		return true
	if contains_pattern_in_prefix(raw, CHUNK_TYPE_FIX_FIX, 96):
		return true
	if contains_pattern_in_prefix(raw, CHUNK_TYPE_FIX_STR8, 96):
		return true
	return false


static func should_defer_chunk_packet(raw: PackedByteArray, small_chunk_delta_bytes: int, has_deferred: bool = false) -> bool:
	## Defer large bulk chunk snapshots, and while any deferred chunk is queued,
	## also enqueue subsequent small chunk_delta packets to preserve strict FIFO order.
	if not is_raw_chunk_delta(raw):
		return false
	return has_deferred or raw.size() > small_chunk_delta_bytes


static func validate_inbound_frame(pkt_err: Error, was_string: bool, pkt_size: int, max_frame_bytes: int) -> Dictionary:
	if pkt_err != OK:
		return {"ok": false, "err": "ws_packet_error:%d" % pkt_err, "reason": "ws_packet_error"}
	if was_string:
		return {"ok": false, "err": "unexpected_text_frame", "reason": "unexpected_text_frame"}
	if pkt_size > max_frame_bytes:
		return {"ok": false, "err": "inbound_frame_exceeds_64kib", "reason": "frame_too_large"}
	return {"ok": true}


static func get_simple_signal_name(tag: String) -> String:
	return str(SIMPLE_TAG_SIGNALS.get(tag, ""))


static func encode_auth_login(identifier: String, key: String, data_version: int, tutorial_mode: int = 0) -> MsgPack.EncodeResult:
	return ProtocolCodec.make_auth_login(identifier, key, data_version, "Chinese", "godot4_thin", tutorial_mode)


static func encode_player_move(seq: int, target_x: int, target_y: int) -> MsgPack.EncodeResult:
	return ProtocolCodec.make_player_move(seq, target_x, target_y)


static func encode_tile_action(seq: int, action: String, x: int, y: int, slot_index: int = -1) -> MsgPack.EncodeResult:
	return ProtocolCodec.make_tile_action(seq, action, x, y, slot_index)


static func encode_ping(now_ms: int) -> MsgPack.EncodeResult:
	return ProtocolCodec.make_ping(now_ms)


static func encode_say_chat(text: String) -> MsgPack.EncodeResult:
	return ProtocolCodec.make_say_chat(text)


static func encode_social_cmd(op: String, bond_type: String = "", target: String = "") -> MsgPack.EncodeResult:
	return ProtocolCodec.make_social_cmd(op, bond_type, target)


static func encode_admin_cmd(raw_command: String) -> MsgPack.EncodeResult:
	return ProtocolCodec.make_admin_cmd(raw_command)


static func decode_server_packet(raw: PackedByteArray) -> ProtocolCodec.PacketResult:
	return ProtocolCodec.decode_server_packet(raw)
