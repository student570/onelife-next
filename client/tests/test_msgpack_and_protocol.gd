extends SceneTree
## Headless GDScript test for pure MsgPack + ProtocolCodec + golden fixture bidirectional parity.


func _init() -> void:
	var ok: bool = _run_all()
	quit(0 if ok else 1)


func _assert_true(cond: bool, msg: String) -> bool:
	if not cond:
		push_error("ASSERT_FAILED: " + msg)
		return false
	return true


func _run_all() -> bool:
	# 1. Primitive & boundary round-trip tests
	var samples: Array = [
		null,
		true,
		false,
		0,
		127,
		-1,
		-32,
		-33,
		-128,
		-32768,
		-2147483648,
		-9876543210,
		255,
		65535,
		4294967295,
		1764400000123,
		3.141592653589793,
		-0.000125,
		"Hello 世界 🌍",
		PackedByteArray([0, 1, 127, 128, 255]),
		[1, -5, "x", true, null, {"nested": [10, 20]}],
	]
	for s: Variant in samples:
		var enc: MsgPack.EncodeResult = MsgPack.encode(s)
		if not _assert_true(enc.ok, "encode failed: " + enc.error):
			return false
		var dec: MsgPack.DecodeResult = MsgPack.decode(enc.bytes)
		if not _assert_true(dec.ok, "decode failed: " + dec.error):
			return false
		if typeof(s) == TYPE_FLOAT:
			if not _assert_true(absf(float(dec.value) - float(s)) < 1e-9, "float mismatch"):
				return false
		elif typeof(s) != TYPE_ARRAY:
			if not _assert_true(dec.value == s, "value mismatch for " + str(s)):
				return false
		else:
			if not _assert_true(dec.value is Array and str(dec.value) == str(s), "array value mismatch for " + str(s)):
				return false

	# 2. Structured errors on malformed & malicious buffers
	if not _assert_true(not MsgPack.decode(PackedByteArray()).ok, "empty should fail"):
		return false
	if not _assert_true(not MsgPack.decode(PackedByteArray([0xC1])).ok, "0xC1 unused tag should fail"):
		return false
	if not _assert_true(not MsgPack.decode(PackedByteArray([0xD3, 1, 2])).ok, "truncated s64 should fail"):
		return false
	var arr_oom: MsgPack.DecodeResult = MsgPack.decode(PackedByteArray([0xDD, 0x00, 0x0F, 0x42, 0x40]))
	if not _assert_true(not arr_oom.ok and arr_oom.error == "array_exceeds_remaining", "array32 OOM guard"):
		return false
	var map_oom: MsgPack.DecodeResult = MsgPack.decode(PackedByteArray([0xDF, 0x00, 0x0F, 0x42, 0x40]))
	if not _assert_true(not map_oom.ok and map_oom.error == "map_exceeds_remaining", "map32 OOM guard"):
		return false
	var u64_ov: MsgPack.DecodeResult = MsgPack.decode(PackedByteArray([0xCF, 0x80, 0, 0, 0, 0, 0, 0, 1]))
	if not _assert_true(not u64_ov.ok and u64_ov.error == "uint64_overflow", "uint64 overflow guard"):
		return false
	var bad_field: MsgPack.EncodeResult = ProtocolCodec.encode_client_packet("player_move", {"seq": 1, "typo": 2})
	if not _assert_true(not bad_field.ok and bad_field.error.begins_with("unknown_client_field:"), "whitelist guard"):
		return false

	# 3. Decode all Python-generated golden fixtures & re-encode for Python verification
	var args: PackedStringArray = OS.get_cmdline_user_args()
	var fixtures_dir: String = ProjectSettings.globalize_path("res://../tests/golden/fixtures/protocol_msgpack")
	var out_dir: String = "/tmp/gd_roundtrip"
	for i: int in range(args.size() - 1):
		if args[i] == "--fixtures-dir":
			fixtures_dir = args[i + 1]
		elif args[i] == "--out-dir":
			out_dir = args[i + 1]

	var _mk_err: Error = DirAccess.make_dir_recursive_absolute(out_dir)
	var da: DirAccess = DirAccess.open(fixtures_dir)
	if not _assert_true(da != null, "cannot open fixtures_dir: " + fixtures_dir):
		return false

	var files: PackedStringArray = da.get_files()
	var count: int = 0
	for fname: String in files:
		if not fname.ends_with(".msgpack"):
			continue
		var raw: PackedByteArray = FileAccess.get_file_as_bytes(fixtures_dir.path_join(fname))
		var dec: MsgPack.DecodeResult = MsgPack.decode(raw)
		if not _assert_true(dec.ok and typeof(dec.value) == TYPE_DICTIONARY, "fixture decode failed: " + fname):
			return false
		var dict: Dictionary = dec.value
		if not _assert_true(dict.has("t") and typeof(dict["t"]) == TYPE_STRING, "missing tag t in " + fname):
			return false
		if not fname.begins_with("client_"):
			var pkt: ProtocolCodec.PacketResult = ProtocolCodec.decode_server_packet(raw)
			if not _assert_true(pkt.ok, "decode_server_packet failed for " + fname + ": " + pkt.error):
				return false
		var re_enc: MsgPack.EncodeResult = MsgPack.encode(dict)
		if not _assert_true(re_enc.ok, "re-encode failed: " + fname):
			return false
		var f: FileAccess = FileAccess.open(out_dir.path_join(fname), FileAccess.WRITE)
		if not _assert_true(f != null, "cannot open output file: " + fname):
			return false
		f.store_buffer(re_enc.bytes)
		f.close()
		count += 1

	if not _assert_true(count >= 10, "expected >= 10 fixtures, got %d" % count):
		return false
	print("MSGPACK_PROTOCOL_OK count=%d" % count)
	return true
