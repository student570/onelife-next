class_name ProtocolCodec
extends RefCounted
## Map-based Tagged MessagePack protocol codec using GeneratedProtocol.
## Enforces `t` string tag discriminator, required fields & types, UTF-8/char bounds,
## forbidden control characters, and forward-compatible decoding.


class PacketResult:
	extends RefCounted
	var ok: bool = false
	var tag: String = ""
	var data: Dictionary = {}
	var error: String = ""

	static func success(t: String, d: Dictionary) -> PacketResult:
		var r: PacketResult = PacketResult.new()
		r.ok = true
		r.tag = t
		r.data = d
		return r

	static func failure(msg: String) -> PacketResult:
		var r: PacketResult = PacketResult.new()
		r.ok = false
		r.error = msg
		return r


static func _has_forbidden_ctl(text: String) -> bool:
	var buf: PackedByteArray = text.to_utf8_buffer()
	return buf.has(0) or buf.has(10) or buf.has(13)


static func _exceeds_len(text: String, max_len: int) -> bool:
	return text.length() > max_len or text.to_utf8_buffer().size() > max_len


static func _matches_field_type(val: Variant, expected_type: String) -> bool:
	var t: int = typeof(val)
	match expected_type:
		"bool":
			return t == TYPE_BOOL
		"int":
			return t == TYPE_INT
		"float":
			if t == TYPE_INT:
				return true
			if t == TYPE_FLOAT:
				return is_finite(float(val))
			return false
		"string":
			return t == TYPE_STRING
		"array":
			return t == TYPE_ARRAY
		"dictionary":
			return t == TYPE_DICTIONARY
		_:
			return false


static func decode_server_packet(payload: PackedByteArray) -> PacketResult:
	var res: MsgPack.DecodeResult = MsgPack.decode(payload)
	if not res.ok:
		return PacketResult.failure("msgpack_decode_failed:" + res.error)
	if typeof(res.value) != TYPE_DICTIONARY:
		return PacketResult.failure("expected_map_packet")
	var dict: Dictionary = res.value
	for k: Variant in dict.keys():
		if typeof(k) != TYPE_STRING:
			return PacketResult.failure("non_string_server_field_key")
	if not dict.has(GeneratedProtocol.TAG_FIELD):
		return PacketResult.failure("missing_tag_field")
	var tag_val: Variant = dict[GeneratedProtocol.TAG_FIELD]
	if typeof(tag_val) != TYPE_STRING:
		return PacketResult.failure("tag_must_be_string")
	var tag: String = tag_val
	if not GeneratedProtocol.SERVER_TAGS.has(tag):
		return PacketResult.failure("unknown_server_tag:" + tag)

	var req_v: Variant = GeneratedProtocol.SERVER_REQUIRED_FIELDS.get(tag, [])
	var req_fields: Array = req_v if req_v is Array else []
	var req_types_v: Variant = GeneratedProtocol.SERVER_REQUIRED_FIELD_TYPES.get(tag, {})
	var req_types: Dictionary = req_types_v if req_types_v is Dictionary else {}
	for req_name: Variant in req_fields:
		var req_key: String = str(req_name)
		if not dict.has(req_key):
			return PacketResult.failure("missing_server_field:" + req_key)
		if req_types.has(req_key):
			var exp_type: String = str(req_types[req_key])
			if not _matches_field_type(dict[req_key], exp_type):
				return PacketResult.failure("invalid_server_field_type:" + req_key)

	if tag == GeneratedProtocol.TAG_WELCOME:
		var pv: Variant = dict.get("protocol_version")
		if typeof(pv) != TYPE_INT or int(pv) != GeneratedProtocol.PROTOCOL_VERSION:
			return PacketResult.failure("protocol_version_mismatch:" + str(pv))

	# Unknown fields in `dict` are preserved/ignored transparently for forward compatibility.
	return PacketResult.success(tag, dict)


static func encode_client_packet(tag: String, fields: Dictionary) -> MsgPack.EncodeResult:
	if not GeneratedProtocol.CLIENT_TAGS.has(tag):
		return MsgPack.EncodeResult.failure("unknown_client_tag:" + tag)
	var allowed_v: Variant = GeneratedProtocol.CLIENT_TAGS[tag]
	var allowed: Array = allowed_v if allowed_v is Array else []
	var out: Dictionary = {}
	for k: Variant in fields.keys():
		if typeof(k) != TYPE_STRING:
			return MsgPack.EncodeResult.failure("non_string_client_field_key")
		var ks: String = k
		if ks != GeneratedProtocol.TAG_FIELD and not allowed.has(ks):
			return MsgPack.EncodeResult.failure("unknown_client_field:" + ks)
		out[ks] = fields[k]
	out[GeneratedProtocol.TAG_FIELD] = tag

	var req_v: Variant = GeneratedProtocol.CLIENT_REQUIRED_FIELDS.get(tag, [])
	var req_fields: Array = req_v if req_v is Array else []
	var req_types_v: Variant = GeneratedProtocol.CLIENT_REQUIRED_FIELD_TYPES.get(tag, {})
	var req_types: Dictionary = req_types_v if req_types_v is Dictionary else {}
	for req_name: Variant in req_fields:
		var req_key: String = str(req_name)
		if not out.has(req_key):
			return MsgPack.EncodeResult.failure("missing_client_field:" + req_key)
		if req_types.has(req_key):
			var exp_type: String = str(req_types[req_key])
			if not _matches_field_type(out[req_key], exp_type):
				return MsgPack.EncodeResult.failure("invalid_client_field_type:" + req_key)

	return MsgPack.encode(out)


static func make_auth_login(
	identifier: String,
	key: String,
	data_version: int = GeneratedProtocol.DEFAULT_DATA_VERSION,
	language: String = "Chinese",
	client_tag: String = "godot4_thin",
	tutorial_mode: int = 0
) -> MsgPack.EncodeResult:
	if identifier.strip_edges().is_empty():
		return MsgPack.EncodeResult.failure("auth_login_empty_credentials")
	if (
		_exceeds_len(identifier, GeneratedProtocol.MAX_IDENTIFIER_LEN)
		or _exceeds_len(key, GeneratedProtocol.MAX_KEY_LEN)
		or _exceeds_len(language, GeneratedProtocol.MAX_LANGUAGE_LEN)
		or _exceeds_len(client_tag, GeneratedProtocol.MAX_CLIENT_TAG_LEN)
	):
		return MsgPack.EncodeResult.failure("auth_login_exceeds_bounds")
	if (
		_has_forbidden_ctl(identifier)
		or _has_forbidden_ctl(key)
		or _has_forbidden_ctl(language)
		or _has_forbidden_ctl(client_tag)
	):
		return MsgPack.EncodeResult.failure("auth_login_invalid_ctl")
	if data_version < 0:
		return MsgPack.EncodeResult.failure("auth_login_invalid_data_version")
	var payload: Dictionary = {
		"protocol_version": GeneratedProtocol.PROTOCOL_VERSION,
		"identifier": identifier,
		"key": key,
		"client_tag": client_tag,
		"language": language,
		"data_version": data_version,
	}
	if tutorial_mode != 0:
		payload["tutorial_mode"] = clampi(tutorial_mode, 0, 2)
	return encode_client_packet(GeneratedProtocol.TAG_AUTH_LOGIN, payload)


static func make_player_move(seq: int, target_x: int, target_y: int) -> MsgPack.EncodeResult:
	if seq < 0:
		return MsgPack.EncodeResult.failure("player_move_negative_seq")
	if (
		target_x < -GeneratedProtocol.MAX_COORD_ABS
		or target_x > GeneratedProtocol.MAX_COORD_ABS
		or target_y < -GeneratedProtocol.MAX_COORD_ABS
		or target_y > GeneratedProtocol.MAX_COORD_ABS
	):
		return MsgPack.EncodeResult.failure("player_move_coord_out_of_bounds")
	return encode_client_packet(GeneratedProtocol.TAG_PLAYER_MOVE, {
		"seq": seq,
		"target_x": target_x,
		"target_y": target_y,
	})


static func make_tile_action(seq: int, action: String, x: int, y: int, slot_index: int = -1) -> MsgPack.EncodeResult:
	if seq < 0:
		return MsgPack.EncodeResult.failure("tile_action_negative_seq")
	if (
		action.strip_edges().is_empty()
		or _exceeds_len(action, GeneratedProtocol.MAX_ACTION_LEN)
		or _has_forbidden_ctl(action)
	):
		return MsgPack.EncodeResult.failure("tile_action_invalid_action")
	if (
		x < -GeneratedProtocol.MAX_COORD_ABS
		or x > GeneratedProtocol.MAX_COORD_ABS
		or y < -GeneratedProtocol.MAX_COORD_ABS
		or y > GeneratedProtocol.MAX_COORD_ABS
	):
		return MsgPack.EncodeResult.failure("tile_action_coord_out_of_bounds")
	if slot_index < GeneratedProtocol.MIN_SLOT_INDEX or slot_index > GeneratedProtocol.MAX_SLOT_INDEX:
		return MsgPack.EncodeResult.failure("tile_action_slot_out_of_bounds")
	return encode_client_packet(GeneratedProtocol.TAG_TILE_ACTION, {
		"seq": seq,
		"action": action,
		"x": x,
		"y": y,
		"slot_index": slot_index,
	})


static func make_ping(client_ts_ms: int) -> MsgPack.EncodeResult:
	if client_ts_ms < 0:
		return MsgPack.EncodeResult.failure("ping_negative_ts")
	return encode_client_packet(GeneratedProtocol.TAG_PING, {
		"client_ts_ms": client_ts_ms,
	})


static func make_say_chat(text: String) -> MsgPack.EncodeResult:
	if text.strip_edges().is_empty():
		return MsgPack.EncodeResult.failure("say_chat_empty")
	if _has_forbidden_ctl(text):
		return MsgPack.EncodeResult.failure("say_chat_invalid_ctl")
	if _exceeds_len(text, GeneratedProtocol.MAX_CHAT_LEN):
		return MsgPack.EncodeResult.failure("say_chat_exceeds_bounds")
	return encode_client_packet(GeneratedProtocol.TAG_SAY_CHAT, {
		"text": text,
	})


static func make_social_cmd(op: String, bond_type: String = "", target: String = "") -> MsgPack.EncodeResult:
	if op.strip_edges().is_empty():
		return MsgPack.EncodeResult.failure("social_cmd_empty_op")
	if (
		_exceeds_len(op, GeneratedProtocol.MAX_SOCIAL_OP_LEN)
		or _exceeds_len(bond_type, GeneratedProtocol.MAX_BOND_TYPE_LEN)
		or _exceeds_len(target, GeneratedProtocol.MAX_SOCIAL_TARGET_LEN)
	):
		return MsgPack.EncodeResult.failure("social_cmd_exceeds_bounds")
	if _has_forbidden_ctl(op) or _has_forbidden_ctl(bond_type) or _has_forbidden_ctl(target):
		return MsgPack.EncodeResult.failure("social_cmd_invalid_ctl")
	return encode_client_packet(GeneratedProtocol.TAG_SOCIAL_CMD, {
		"op": op,
		"bond_type": bond_type,
		"target": target,
	})


static func make_admin_cmd(raw_command: String) -> MsgPack.EncodeResult:
	if raw_command.strip_edges().is_empty():
		return MsgPack.EncodeResult.failure("admin_cmd_empty")
	if _has_forbidden_ctl(raw_command):
		return MsgPack.EncodeResult.failure("admin_cmd_invalid_ctl")
	if _exceeds_len(raw_command, GeneratedProtocol.MAX_ADMIN_CMD_LEN):
		return MsgPack.EncodeResult.failure("admin_cmd_exceeds_bounds")
	return encode_client_packet(GeneratedProtocol.TAG_ADMIN_CMD, {
		"raw_command": raw_command,
	})
