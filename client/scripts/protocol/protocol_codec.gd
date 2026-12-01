class_name ProtocolCodec
extends RefCounted
## Map-based Tagged MessagePack protocol codec using GeneratedProtocol.
## Enforces `t` string tag discriminator and ignores unknown fields (forward-compatible).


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


static func decode_server_packet(payload: PackedByteArray) -> PacketResult:
	var res: MsgPack.DecodeResult = MsgPack.decode(payload)
	if not res.ok:
		return PacketResult.failure("msgpack_decode_failed:" + res.error)
	if typeof(res.value) != TYPE_DICTIONARY:
		return PacketResult.failure("expected_map_packet")
	var dict: Dictionary = res.value
	if not dict.has(GeneratedProtocol.TAG_FIELD):
		return PacketResult.failure("missing_tag_field")
	var tag_val: Variant = dict[GeneratedProtocol.TAG_FIELD]
	if typeof(tag_val) != TYPE_STRING:
		return PacketResult.failure("tag_must_be_string")
	var tag: String = tag_val
	if not GeneratedProtocol.SERVER_TAGS.has(tag):
		return PacketResult.failure("unknown_server_tag:" + tag)
	# Unknown fields in `dict` are preserved/ignored transparently for forward compatibility.
	return PacketResult.success(tag, dict)


static func encode_client_packet(tag: String, fields: Dictionary) -> MsgPack.EncodeResult:
	if not GeneratedProtocol.CLIENT_TAGS.has(tag):
		return MsgPack.EncodeResult.failure("unknown_client_tag:" + tag)
	var allowed_v: Variant = GeneratedProtocol.CLIENT_TAGS[tag]
	var allowed: Array = allowed_v if allowed_v is Array else []
	for k: Variant in fields.keys():
		var ks: String = str(k)
		if ks != GeneratedProtocol.TAG_FIELD and not allowed.has(ks):
			return MsgPack.EncodeResult.failure("unknown_client_field:" + ks)
	var out: Dictionary = fields.duplicate()
	out[GeneratedProtocol.TAG_FIELD] = tag
	return MsgPack.encode(out)


static func make_auth_login(identifier: String, key: String, data_version: int = 441) -> MsgPack.EncodeResult:
	return encode_client_packet("auth_login", {
		"protocol_version": GeneratedProtocol.PROTOCOL_VERSION,
		"identifier": identifier,
		"key": key,
		"client_tag": "godot4_thin",
		"language": "Chinese",
		"data_version": data_version,
	})


static func make_player_move(seq: int, target_x: int, target_y: int) -> MsgPack.EncodeResult:
	return encode_client_packet("player_move", {
		"seq": seq,
		"target_x": target_x,
		"target_y": target_y,
	})


static func make_tile_action(seq: int, action: String, x: int, y: int, slot_index: int = -1) -> MsgPack.EncodeResult:
	return encode_client_packet("tile_action", {
		"seq": seq,
		"action": action,
		"x": x,
		"y": y,
		"slot_index": slot_index,
	})


const MAX_TEXT_LEN: int = 512


static func make_ping(client_ts_ms: int) -> MsgPack.EncodeResult:
	return encode_client_packet("ping", {
		"client_ts_ms": client_ts_ms,
	})


static func make_say_chat(text: String) -> MsgPack.EncodeResult:
	if text.length() > MAX_TEXT_LEN:
		return MsgPack.EncodeResult.failure("say_chat_exceeds_512")
	return encode_client_packet("say_chat", {
		"text": text,
	})


static func make_social_cmd(op: String, bond_type: String = "", target: String = "") -> MsgPack.EncodeResult:
	if op.length() > 32 or bond_type.length() > 32 or target.length() > 128:
		return MsgPack.EncodeResult.failure("social_cmd_exceeds_bounds")
	return encode_client_packet("social_cmd", {
		"op": op,
		"bond_type": bond_type,
		"target": target,
	})


static func make_admin_cmd(raw_command: String) -> MsgPack.EncodeResult:
	if raw_command.length() > MAX_TEXT_LEN:
		return MsgPack.EncodeResult.failure("admin_cmd_exceeds_512")
	return encode_client_packet("admin_cmd", {
		"raw_command": raw_command,
	})
