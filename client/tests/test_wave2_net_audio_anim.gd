extends SceneTree
## Wave 2 regression tests for WSClient, AudioManager, and AnimationBundleLoader (P1-5..P1-8, P2-10).

var _done: bool = false
var _failed: bool = false


func _fail(msg: String) -> void:
	printerr("FAIL: " + msg)
	_failed = true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_fail(msg)


func _make_minimal_wav_bytes() -> PackedByteArray:
	var pcm: PackedByteArray = PackedByteArray()
	pcm.resize(160)
	for i: int in range(pcm.size()):
		pcm[i] = 0
	var byte_rate: int = 8000 * 1 * 2
	var block_align: int = 2
	var data_size: int = pcm.size()
	var riff_size: int = 36 + data_size
	var out: PackedByteArray = PackedByteArray()
	out.append_array("RIFF".to_ascii_buffer())
	var hdr1: PackedByteArray = PackedByteArray()
	hdr1.resize(4)
	hdr1.encode_u32(0, riff_size)
	out.append_array(hdr1)
	out.append_array("WAVEfmt ".to_ascii_buffer())
	var fmt: PackedByteArray = PackedByteArray()
	fmt.resize(20)
	fmt.encode_u32(0, 16)
	fmt.encode_u16(4, 1)
	fmt.encode_u16(6, 1)
	fmt.encode_u32(8, 8000)
	fmt.encode_u32(12, byte_rate)
	fmt.encode_u16(16, block_align)
	fmt.encode_u16(18, 16)
	out.append_array(fmt)
	out.append_array("data".to_ascii_buffer())
	var dsz: PackedByteArray = PackedByteArray()
	dsz.resize(4)
	dsz.encode_u32(0, data_size)
	out.append_array(dsz)
	out.append_array(pcm)
	return out


func _test_p1_5_ws_chunk_detection_order_and_bound() -> void:
	# False positive check: chat_event containing "chunk_delta" text must NOT match
	var chat_enc: MsgPack.EncodeResult = MsgPack.encode({"t": "chat_event", "text": "hello chunk_delta world"})
	_assert(chat_enc.ok, "P1-5: chat_event encode must succeed")
	_assert(not WSClient._is_raw_chunk_delta(chat_enc.bytes), "P1-5: chat_event mentioning chunk_delta must NOT be classified as chunk_delta")

	# True positive check: actual chunk_delta packet
	var small_chunk_enc: MsgPack.EncodeResult = MsgPack.encode({"t": "chunk_delta", "cx": 1, "cy": 2})
	_assert(small_chunk_enc.ok, "P1-5: small chunk_delta encode must succeed")
	_assert(WSClient._is_raw_chunk_delta(small_chunk_enc.bytes), "P1-5: real chunk_delta must be detected")

	# True positive check: str8-encoded "t" and str8-encoded "chunk_delta"
	var str8_pkt: PackedByteArray = PackedByteArray([0x81, 0xd9, 0x01, 0x74, 0xd9, 0x0b])
	str8_pkt.append_array("chunk_delta".to_ascii_buffer())
	_assert(WSClient._is_raw_chunk_delta(str8_pkt), "P1-5: str8-encoded chunk_delta must be detected")

	# Non-map raw bytes must not match
	var non_map: PackedByteArray = PackedByteArray([0x91])
	non_map.append_array(WSClient.CHUNK_KV_FIX_FIX)
	_assert(not WSClient._is_raw_chunk_delta(non_map), "P1-5: non-map msgpack must not match chunk_delta")

	# Large chunk followed by small chunk: small chunk MUST be deferred behind large chunk
	var big_pad: String = "x".repeat(WSClient.SMALL_CHUNK_DELTA_BYTES + 256)
	var big_chunk_enc: MsgPack.EncodeResult = MsgPack.encode({"t": "chunk_delta", "cx": 0, "cy": 0, "pad": big_pad})
	_assert(big_chunk_enc.ok and big_chunk_enc.bytes.size() > WSClient.SMALL_CHUNK_DELTA_BYTES, "P1-5: big chunk_delta must exceed threshold")

	var ws: WSClient = WSClient.new()
	root.add_child(ws)
	var priority_pkts: Array[PackedByteArray] = []
	ws._route_inbound_packet(big_chunk_enc.bytes, false, priority_pkts)
	ws._route_inbound_packet(small_chunk_enc.bytes, false, priority_pkts)
	_assert(priority_pkts.is_empty(), "P1-5: small chunk_delta must not overtake queued large chunk_delta")
	_assert(ws.get_deferred_chunk_count() == 2, "P1-5: both large and subsequent small chunk_delta must be queued in FIFO order")
	_assert(ws._deferred_chunk_packets[0] == big_chunk_enc.bytes, "P1-5: large chunk must stay first")
	_assert(ws._deferred_chunk_packets[1] == small_chunk_enc.bytes, "P1-5: small chunk must stay second")

	# Bounded queue protection
	ws._clear_deferred_chunks()
	ws._dropped_deferred_chunk_count = 0
	var total_enq: int = WSClient.MAX_DEFERRED_CHUNK_PACKETS + 50
	for i: int in range(total_enq):
		ws._enqueue_deferred_chunk(small_chunk_enc.bytes)
	_assert(ws.get_deferred_chunk_count() == WSClient.MAX_DEFERRED_CHUNK_PACKETS, "P1-5: deferred queue must be capped at MAX_DEFERRED_CHUNK_PACKETS")
	_assert(ws._deferred_chunk_packets.size() <= WSClient.MAX_DEFERRED_CHUNK_PACKETS, "P1-5: backing array must stay bounded")
	_assert(ws._dropped_deferred_chunk_count == 50, "P1-5: overflow drop counter must track evicted packets")
	ws.queue_free()


func _test_p1_6_ws_auth_reentrancy() -> void:
	var ws: WSClient = WSClient.new()
	root.add_child(ws)

	# Case 1: ok == true -> state is already AUTHED inside auth_received listener
	ws._state = WSClient.State.AUTHENTICATING
	var seen_state_ok: Array[int] = []
	var cb_ok: Callable = func(_msg: Dictionary) -> void:
		seen_state_ok.append(int(ws.get_state()))
	var _c1: int = ws.auth_received.connect(cb_ok)
	var auth_ok_enc: MsgPack.EncodeResult = MsgPack.encode({"t": "auth_result", "ok": true})
	ws._handle_inbound_packet(auth_ok_enc.bytes)
	ws.auth_received.disconnect(cb_ok)
	_assert(seen_state_ok.size() == 1 and seen_state_ok[0] == int(WSClient.State.AUTHED), "P1-6: state must already be AUTHED when auth_received(ok=true) fires")

	# Case 2: ok == false -> listener reconnecting immediately must NOT be killed after emit
	ws._state = WSClient.State.AUTHENTICATING
	var reconnected_inside: Array[bool] = []
	var cb_fail: Callable = func(_msg: Dictionary) -> void:
		var st_before_reconnect: WSClient.State = ws.get_state()
		_assert(st_before_reconnect == WSClient.State.DISCONNECTED or st_before_reconnect == WSClient.State.CLOSING, "P1-6: disconnect must run before auth_received(ok=false)")
		var err: int = ws.connect_to_server("ws://127.0.0.1:1", "user1", "key1")
		reconnected_inside.append(err == OK)
	var _c2: int = ws.auth_received.connect(cb_fail)
	var auth_fail_enc: MsgPack.EncodeResult = MsgPack.encode({"t": "auth_result", "ok": false, "reason": "bad_key"})
	ws._handle_inbound_packet(auth_fail_enc.bytes)
	ws.auth_received.disconnect(cb_fail)
	_assert(reconnected_inside.size() == 1 and reconnected_inside[0], "P1-6: reconnect inside auth_received should initiate")
	_assert(ws.get_state() == WSClient.State.CONNECTING, "P1-6: reconnect initiated in auth_received must survive handler return")
	ws.disconnect_from_server("test_done")
	ws.queue_free()


func _test_p1_7_and_p2_10_audio_mute_decoupling_and_persist() -> void:
	var orig_sfx_off: int = ClientSettings.get_int("soundEffectsOff", 0)
	var orig_music_off: int = ClientSettings.get_int("musicOff", 0)
	var orig_music_vol: float = ClientSettings.get_float("musicLoudness", 1.0)

	var wav_path: String = "user://wave2_test_bgm.wav"
	var wf: FileAccess = FileAccess.open(wav_path, FileAccess.WRITE)
	wf.store_buffer(_make_minimal_wav_bytes())
	wf.close()

	ClientSettings.set_value("soundEffectsOff", 0, false)
	ClientSettings.set_value("musicOff", 0, false)
	ClientSettings.set_value("musicLoudness", 0.8, false)

	var am: AudioManager = AudioManager.new()
	root.add_child(am)
	am.configure("", {}, [wav_path])
	_assert(am.is_bgm_playing(), "P1-7: configure should start BGM")

	# Stop BGM, then toggle mute -> BGM must stay stopped
	am.stop_bgm(0.0)
	_assert(not am.is_bgm_playing(), "P1-7: BGM must be stopped after stop_bgm(0.0)")
	am.set_muted(true)
	_assert(not am.is_bgm_playing(), "P1-7: set_muted(true) must not restart stopped BGM")

	# P2-10: set_muted(true) must persist to disk
	ClientSettings._loaded = false
	_assert(ClientSettings.get_int("soundEffectsOff", 0) == 1, "P2-10: set_muted(true) must persist soundEffectsOff=1 to disk")

	am.set_muted(false)
	_assert(not am.is_bgm_playing(), "P1-7: set_muted(false) must not restart stopped BGM")
	ClientSettings._loaded = false
	_assert(ClientSettings.get_int("soundEffectsOff", 1) == 0, "P2-10: set_muted(false) must persist soundEffectsOff=0 to disk")

	# Start BGM and begin fade-out, then toggle mute -> fade-out must not be cancelled
	var started: bool = am.play_bgm(wav_path, 0.0)
	_assert(started and am.is_bgm_playing(), "P1-7: play_bgm must start BGM")
	am.stop_bgm(1.0)
	_assert(am._bgm_stop_after_fade and am._bgm_fade_duration > 0.0, "P1-7: stop_bgm(1.0) must start fade-out")
	am.set_muted(true)
	_assert(am._bgm_stop_after_fade and am._bgm_fade_duration > 0.0, "P1-7: set_muted() must not cancel ongoing BGM fade-out")

	am.queue_free()
	var _rmw: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(wav_path))
	ClientSettings.set_value("soundEffectsOff", orig_sfx_off, false)
	ClientSettings.set_value("musicOff", orig_music_off, false)
	ClientSettings.set_value("musicLoudness", orig_music_vol, true)


func _test_p1_8_animation_loader_corrupt_fields() -> void:
	var valid_track: Array = []
	for i: int in range(AnimationBundleLoader.EXPECTED_TRACK_FIELD_COUNT):
		valid_track.append(0.5)
	var base_dict: Dictionary = {
		"schema_version": AnimationBundleLoader.EXPECTED_SCHEMA_VERSION,
		"track_schema_version": AnimationBundleLoader.EXPECTED_TRACK_SCHEMA_VERSION,
		"track_field_order": Array(AnimationBundleLoader.EXPECTED_TRACK_FIELD_ORDER),
		"data_version": 441,
		"animations": [
			{
				"object_id": 100,
				"anim_type": 0,
				"extra_index": -1,
				"sprite_tracks": [valid_track],
			},
		],
	}

	var tmp_path: String = "user://wave2_test_anim.msgpack"
	var cases: Array[Dictionary] = []

	var c1: Dictionary = base_dict.duplicate(true)
	c1["schema_version"] = {"corrupt": true}
	cases.append({"name": "bad_schema_version_dict", "data": c1})

	var c2: Dictionary = base_dict.duplicate(true)
	c2["track_schema_version"] = [1, 2]
	cases.append({"name": "bad_track_schema_version_arr", "data": c2})

	var c3: Dictionary = base_dict.duplicate(true)
	c3["data_version"] = {"corrupt": 1}
	cases.append({"name": "bad_data_version_dict", "data": c3})

	var c4: Dictionary = base_dict.duplicate(true)
	c4["animations"] = [{"object_id": [100], "anim_type": 0, "sprite_tracks": [valid_track]}]
	cases.append({"name": "bad_object_id_arr", "data": c4})

	var c5: Dictionary = base_dict.duplicate(true)
	c5["animations"] = [{"object_id": 100, "anim_type": {"x": 1}, "sprite_tracks": [valid_track]}]
	cases.append({"name": "bad_anim_type_dict", "data": c5})

	var bad_track: Array = valid_track.duplicate()
	bad_track[3] = "not_a_number"
	var c6: Dictionary = base_dict.duplicate(true)
	c6["animations"] = [{"object_id": 100, "anim_type": 0, "sprite_tracks": [bad_track]}]
	cases.append({"name": "bad_track_string_elem", "data": c6})

	for tc: Dictionary in cases:
		var enc: MsgPack.EncodeResult = MsgPack.encode(tc["data"])
		_assert(enc.ok, "P1-8: encode test case %s must succeed" % str(tc["name"]))
		var f: FileAccess = FileAccess.open(tmp_path, FileAccess.WRITE)
		f.store_buffer(enc.bytes)
		f.close()
		var res: Dictionary = AnimationBundleLoader.decode_animations_payload(tmp_path)
		_assert(not bool(res.get("ok", true)), "P1-8: corrupt case %s must return ok=false" % str(tc["name"]))
		_assert(str(res.get("error", "")) != "", "P1-8: corrupt case %s must include error string" % str(tc["name"]))

	# Valid case still succeeds
	var ok_enc: MsgPack.EncodeResult = MsgPack.encode(base_dict)
	var fok: FileAccess = FileAccess.open(tmp_path, FileAccess.WRITE)
	fok.store_buffer(ok_enc.bytes)
	fok.close()
	var ok_res: Dictionary = AnimationBundleLoader.decode_animations_payload(tmp_path)
	_assert(bool(ok_res.get("ok", false)) and int(ok_res.get("anim_count", 0)) == 1, "P1-8: valid animations payload must succeed")
	var _rm: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(tmp_path))


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_p1_5_ws_chunk_detection_order_and_bound()
	_test_p1_6_ws_auth_reentrancy()
	_test_p1_7_and_p2_10_audio_mute_decoupling_and_persist()
	_test_p1_8_animation_loader_corrupt_fields()

	if _failed:
		quit(1)
		return true
	print("PASS: test_wave2_net_audio_anim")
	quit(0)
	return true
