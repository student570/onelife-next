extends SceneTree
## Headless verification test covering Round-2 UX, control feel, protocol, and UI fixes (R2-8 to R2-13).

const HelperScript = preload("res://tests/r2_ux_protocol_test_helper.gd")

var _failures: Array[String] = []
var _done: bool = false


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("ASSERT FAILED: " + msg)


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true

	var ctx: Dictionary = HelperScript.build_test_main(root)
	var m: OneLifeMain = ctx["main"]
	var ws: WSClient = ctx["ws"]
	var wv: WorldView = ctx["wv"]
	m._force_input_ready = true
	m._on_login_requested("ws://127.0.0.1:8765", "alice", "r2_secret")
	ws.set("mock_state", WSClient.State.READY)
	m._on_welcome_received({"player_entity_id": 10, "role": "player", "birth_x": 0, "birth_y": 0})
	var sent_actions: Array[Dictionary] = ws.get("sent_actions")
	var sent_chats: Array[String] = ws.get("sent_chats")

	# --- R2-8: Reconnect & new welcome resets session panels ---
	m.hud.chat_panel.append_chat({"speaker_name": "Bob", "text": "Stale msg", "is_system": false})
	m._on_stats_received({"food": 10, "max_food": 20, "temperature": 0.5, "age": 20.0, "fever": true, "bleeding": true})
	m._on_vog_state({"enabled": true, "center_x": 5, "center_y": 5})
	ws.set("mock_state", WSClient.State.DISCONNECTED)
	m._on_disconnected("network_drop")
	_assert(m.hud.reconnect_modal.is_modal_open(), "R2-8: unexpected disconnect must open reconnect_modal")
	_assert(not m.hud._is_fever and not m.hud._is_bleeding and not m.hud._vog_banner.visible, "R2-8: disconnect must reset HUD fever/bleeding/VoG")
	ws.set("mock_state", WSClient.State.READY)
	m._on_welcome_received({"player_entity_id": 11, "role": "player", "birth_x": 2, "birth_y": 2})
	_assert(not m.hud._is_fever and not m.hud._is_bleeding, "R2-8: new welcome must keep clean session state")

	# --- R2-9: Music paths & single sync_from_settings ---
	var spy_audio: AudioManager = HelperScript.SpyAudioManager.new()
	m.add_child(spy_audio)
	var prev_audio: AudioManager = m.audio_manager
	m.audio_manager = spy_audio
	spy_audio.configure("res://assets", m.asset_loader.sounds, ["audio/music/theme.ogg"])
	_assert(spy_audio.get_music_tracks().size() == 1 and spy_audio.get_music_tracks()[0] == "audio/music/theme.ogg", "R2-9: audio_manager.configure must accept music_paths")
	spy_audio.set("sync_call_count", 0)
	m._apply_settings_to_world_and_audio()
	_assert(int(spy_audio.get("sync_call_count")) == 1, "R2-9: _apply_settings_to_world_and_audio must call sync_from_settings exactly once")
	spy_audio.set("sync_call_count", 0)
	m._apply_settings_to_world_and_audio(false)
	_assert(int(spy_audio.get("sync_call_count")) == 0, "R2-9: startup _apply_settings_to_world_and_audio(false) must skip duplicate sync")
	m.audio_manager = prev_audio
	m.remove_child(spy_audio)
	spy_audio.queue_free()

	# --- R2-10: DeathModal apocalypse label ---
	_assert(str(DeathModal.REASON_LABELS.get("apocalypse", "")) == "末日降临", "R2-10: REASON_LABELS must map apocalypse to 末日降临")
	m.hud.death_modal.show_death({"character_name": "Eve", "age_years": 30, "death_reason": "apocalypse"})
	_assert(m.hud.death_modal.get_summary_text().contains("末日降临"), "R2-10: death summary must render 末日降临")
	m.hud.death_modal.reset()

	# --- R2-11: /disconnect keeps manual disconnect text ---
	ws.set("mock_state", WSClient.State.READY)
	m._on_welcome_received({"player_entity_id": 12, "role": "player", "birth_x": 0, "birth_y": 0})
	m._on_chat_submitted("/disconnect")
	_assert(m.hud._status_label.text == "已手动断开连接", "R2-11: /disconnect must preserve 已手动断开连接 status")
	_assert(m.hud._login_status_lbl.text == "已手动断开连接", "R2-11: /disconnect must preserve 已手动断开连接 login feedback")

	# Re-enter ready state for R2-12 & R2-13
	ws.set("mock_state", WSClient.State.READY)
	m._on_welcome_received({"player_entity_id": 13, "role": "player", "birth_x": 0, "birth_y": 0})

	# --- R2-12: Relaxed mounted right-click dismount ---
	wv.apply_tile_delta({"x": 0, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 2, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [], 500)
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "dismount" and int(sent_actions[0]["x"]) == 1, "R2-12: mounted right-click adjacent empty tile (dist=1) must dismount")
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "dismount", "R2-12: mounted right-click self tile must dismount")
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(2, 0))
	_assert(sent_actions.is_empty(), "R2-12: mounted right-click empty tile at dist=2 must not dismount")

	# --- R2-13: KeybindsModal /kin & /fam + auto /read on inscribed gravestone ---
	var has_kin_entry: bool = false
	var has_fixed_fam: bool = false
	for grp: Dictionary in KeybindsModal.SHORTCUT_GROUPS:
		var items_v: Variant = grp.get("items", [])
		if items_v is Array:
			var items_arr: Array = items_v
			for pair_v: Variant in items_arr:
				if pair_v is Array:
					var pair: Array = pair_v
					if pair.size() >= 2:
						var k_str: String = str(pair[0])
						var d_str: String = str(pair[1])
						if k_str.contains("/kin") and d_str.contains("家族成员"):
							has_kin_entry = true
						if k_str.contains("/fam") and d_str.contains("家族始祖"):
							has_fixed_fam = true
	_assert(has_kin_entry, "R2-13: KeybindsModal must document /kin")
	_assert(has_fixed_fam, "R2-13: KeybindsModal must fix /fam description")

	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 800, "contained_ids": [], "floor_id": 0, "metadata_id": 42})
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [], 0)
	sent_chats.clear()
	sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_chats.size() == 1 and sent_chats[0] == "/read 1 0", "R2-13: empty-handed left-click inscribed gravestone must auto-send /read")
	sent_chats.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_chats.size() == 1 and sent_chats[0] == "/read 1 0", "R2-13: empty-handed right-click inscribed gravestone must auto-send /read")

	m.queue_free()
	if _failures.is_empty():
		print("R2_UX_PROTOCOL_FIXES_PART2_OK (6/6)")
		quit(0)
	else:
		for f: String in _failures:
			printerr("FAIL: " + f)
		quit(1)
	return true
