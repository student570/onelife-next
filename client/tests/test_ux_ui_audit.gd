extends SceneTree
## Headless audit test covering Module F UX/UI interaction & wiring fixes (Items 1 to 8).

const HelperScript = preload("res://tests/ux_ui_audit_test_helper.gd")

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
	var sent_actions: Array[Dictionary] = ws.get("sent_actions")
	var connect_calls: Array[Dictionary] = ws.get("connect_calls")
	m._force_input_ready = true

	# --- 1. ReconnectModal end-to-end ---
	m._on_login_requested("ws://127.0.0.1:8765", "alice", "secret_key_123")
	ws.set("mock_state", WSClient.State.READY)
	m._on_welcome_received({"player_entity_id": 10, "role": "player", "birth_x": 0, "birth_y": 0})
	ws.set("mock_state", WSClient.State.DISCONNECTED)
	m._on_disconnected("network_timeout")
	_assert(m.hud.reconnect_modal.is_modal_open(), "1: unexpected disconnect must open reconnect_modal")
	_assert(not m.hud.login_screen.visible, "1: unexpected disconnect must not jump to login screen")
	connect_calls.clear()
	m.hud.reconnect_modal._on_reconnect_pressed()
	_assert(connect_calls.size() == 1 and str(connect_calls[0]["key"]) == "secret_key_123", "1: manual retry must reconnect with saved credentials")
	m.hud.reconnect_modal.cancel_to_login()
	_assert(not m.hud.reconnect_modal.is_modal_open() and m.hud.login_screen.visible, "1: cancel must return to login screen")
	_assert(m._last_login_key == "", "1: cancel to login must clear saved key")

	# --- 2. DeathModal one-click rejoin ---
	connect_calls.clear()
	m._on_login_requested("ws://127.0.0.1:8765", "alice", "rejoin_secret_999")
	ws.set("mock_state", WSClient.State.READY)
	m._on_welcome_received({"player_entity_id": 10, "role": "player", "birth_x": 0, "birth_y": 0})
	m._on_death_received({"character_name": "Alice", "age_years": 60, "death_reason": "old_age"})
	_assert(m.hud.death_modal.is_modal_open(), "2: death_modal must be open")
	connect_calls.clear()
	m.hud.death_modal._on_rejoin_pressed()
	_assert(not m.hud.death_modal.is_modal_open(), "2: death_modal must close on rejoin")
	_assert(not m.hud.login_screen.visible, "2: rejoin must not dump user to login screen")
	_assert(connect_calls.size() == 1 and str(connect_calls[0]["key"]) == "rejoin_secret_999", "2: death rejoin must clean old conn and reconnect with saved key")

	# Re-enter ready state for gameplay tests
	ws.set("mock_state", WSClient.State.READY)
	m._on_welcome_received({"player_entity_id": 10, "role": "admin", "birth_x": 0, "birth_y": 0})

	# --- 3. KEY_H single trigger (no double-toggle) ---
	_assert(not m.hud.keybinds_modal.visible, "3: keybinds initially closed")
	m._unhandled_input(HelperScript.make_key_event(KEY_H, true))
	_assert(m.hud.keybinds_modal.visible, "3: single H press must open keybinds_modal")
	m._unhandled_input(HelperScript.make_key_event(KEY_H, true))
	_assert(not m.hud.keybinds_modal.visible, "3: second H press must close keybinds_modal")

	# --- 4. Horse cart / mount right-click & M key ---
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 500, "contained_ids": [101], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [], 0)
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "take", "4: right-click loaded cart empty-handed must prioritize take over mount")
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 500, "contained_ids": [], "floor_id": 0})
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "mount", "4: right-click empty cart empty-handed must mount")

	# Mounted right-click empty ground must NOT dismount
	wv.apply_tile_delta({"x": 2, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [], 500)
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(2, 0))
	_assert(sent_actions.is_empty(), "4: right-clicking empty ground while mounted must not dismount")

	# M key checks 4 neighbors for rideable
	m._clear_click_path()
	m._has_predicted_tile = false
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 0, "y": 1, "object_id": 500, "contained_ids": [101], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [], 0)
	sent_actions.clear()
	m._unhandled_input(HelperScript.make_key_event(KEY_M, true))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "mount" and int(sent_actions[0]["y"]) == 1, "4: M key must detect rideable in 4 neighbors")

	# M key while mounted dismounts
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [], 500)
	sent_actions.clear()
	m._unhandled_input(HelperScript.make_key_event(KEY_M, true))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "dismount", "4: M key while mounted must dismount")

	# --- 5. Left-click self tile prioritizes ground item ---
	wv.apply_tile_delta({"x": 0, "y": 0, "object_id": 101, "contained_ids": [], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [0, 300, 0, 0, 0, 0], 0)
	sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "pickup", "5: left-click self on ground item must pickup, not unwear")

	HelperScript.set_entity(wv, Vector2i(0, 0), 200, [0, 300, 0, 0, 0, 0], 0)
	sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "use", "5: left-click self holding food on ground item must use, not eat")

	wv.apply_tile_delta({"x": 0, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [0, 300, 0, 0, 0, 0], 0)
	sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "unwear", "5: left-click self on empty ground wearing clothes must unwear")

	# --- 6. Bandage healing self & teammate ---
	HelperScript.set_entity(wv, Vector2i(0, 0), 400, [], 0, [], [{"entity_id": 22, "x": 1.0, "y": 0.0, "facing": 1, "age": 20.0, "name": "Bob"}])
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "use", "6: left-click self with bandage must send use")
	sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "use" and int(sent_actions[0]["x"]) == 1, "6: left-click teammate with bandage must send use")

	# --- 7. EquipmentBar clickable slots ---
	HelperScript.set_entity(wv, Vector2i(0, 0), 300, [0, 0, 0, 0, 0, 0], 0)
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(1, MOUSE_BUTTON_LEFT)
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "wear" and int(sent_actions[0]["slot_index"]) == 1, "7: clicking clothing slot holding clothing must send wear")

	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [0, 300, 0, 0, 0, 350], 0)
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(1, MOUSE_BUTTON_LEFT)
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "unwear" and int(sent_actions[0]["slot_index"]) == 1, "7: clicking worn clothing slot empty-handed must send unwear")

	sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(5, MOUSE_BUTTON_RIGHT)
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "take_worn" and int(sent_actions[0]["slot_index"]) == 5, "7: right-clicking worn backpack empty-handed must send take")

	HelperScript.set_entity(wv, Vector2i(0, 0), 101, [0, 300, 0, 0, 0, 350], 0)
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(5, MOUSE_BUTTON_RIGHT)
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "put_worn" and int(sent_actions[0]["slot_index"]) == 5, "7: right-clicking worn backpack holding item must send put")

	HelperScript.set_entity(wv, Vector2i(0, 0), 600, [], 0, [101, 102])
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	sent_actions.clear()
	m.hud.equipment_bar.click_contained_slot(0, MOUSE_BUTTON_LEFT)
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "take" and int(sent_actions[0]["slot_index"]) == 0, "7: clicking held container sub-slot must send take")

	# --- 8. SettingsPage 4 wired settings ---
	var prev_manifest_url: String = ClientSettings.get_string("updateManifestUrl", "")
	ClientSettings.set_value("updateManifestUrl", "", false)
	var update_urls: Array[String] = []
	var _cu: int = m.hud.settings_page.check_update_requested.connect(func(u: String) -> void: update_urls.append(u))
	m.hud.open_settings_modal()
	m.hud.settings_page._hover_hi_check.button_pressed = false
	m.hud.settings_page._music_off_check.button_pressed = true
	m.hud.settings_page._music_slider.value = 0.35
	m.hud.settings_page._manifest_edit.text = "https://example.invalid/manifest.json"
	m.hud.settings_page._on_save_pressed()
	_assert(not wv.is_hover_highlight_enabled(), "8: showMouseOverHighlights=0 must disable world_view hover highlight")
	_assert(m.audio_manager._music_off == true, "8: musicOff=1 must sync to audio_manager")
	_assert(absf(m.audio_manager._music_volume - 0.35) < 0.01, "8: musicLoudness must sync to audio_manager")
	_assert(update_urls.size() == 1 and update_urls[0] == "https://example.invalid/manifest.json", "8: changing updateManifestUrl must trigger immediate update check")
	# Restore defaults
	ClientSettings.set_value("showMouseOverHighlights", 1, true)
	ClientSettings.set_value("musicOff", 0, true)
	ClientSettings.set_value("musicLoudness", 1.0, true)
	ClientSettings.set_value("updateManifestUrl", prev_manifest_url, true)
	m._apply_settings_to_world_and_audio()

	m.queue_free()
	if _failures.is_empty():
		print("UX_UI_AUDIT_PART1_OK (8/8)")
		quit(0)
	else:
		for f: String in _failures:
			printerr("FAIL: " + f)
		quit(1)
	return true
