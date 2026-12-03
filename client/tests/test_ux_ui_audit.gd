extends SceneTree
## Headless audit test covering all 16 Module F UX/UI interaction & wiring fixes.

var _failures: Array[String] = []
var _done: bool = false


class MockWSClient:
	extends WSClient

	var sent_actions: Array[Dictionary] = []
	var sent_chats: Array[String] = []
	var sent_admin_cmds: Array[String] = []
	var sent_moves: Array[Vector2i] = []
	var connect_calls: Array[Dictionary] = []
	var disconnect_reasons: Array[String] = []
	var mock_state: int = WSClient.State.READY

	func get_state() -> WSClient.State:
		return mock_state as WSClient.State

	func is_connected_ready() -> bool:
		return mock_state == WSClient.State.READY

	func connect_to_server(url: String, identifier: String, key: String, data_version: int = 441) -> int:
		connect_calls.append({"url": url, "identifier": identifier, "key": key, "data_version": data_version})
		mock_state = WSClient.State.CONNECTING
		return OK

	func disconnect_from_server(reason: String = "client_exit") -> void:
		disconnect_reasons.append(reason)
		mock_state = WSClient.State.DISCONNECTED
		disconnected.emit(reason)

	func send_move(target_x: int, target_y: int) -> bool:
		sent_moves.append(Vector2i(target_x, target_y))
		return true

	func send_tile_action(action: String, x: int, y: int, slot_index: int = -1) -> bool:
		sent_actions.append({"action": action, "x": x, "y": y, "slot_index": slot_index})
		return true

	func send_say_chat(text: String) -> bool:
		sent_chats.append(text)
		return true

	func send_admin_cmd(raw_command: String) -> bool:
		sent_admin_cmds.append(raw_command)
		return true

	func send_ping() -> bool:
		return true


class SpyWorldView:
	extends WorldView

	var action_feedbacks: Array[Dictionary] = []

	func play_local_action_feedback(action: String, held_oid: int = 0) -> void:
		action_feedbacks.append({"action": action, "held_oid": held_oid})
		super.play_local_action_feedback(action, held_oid)


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("ASSERT FAILED: " + msg)


func _make_key_event(keycode: Key, pressed: bool = true) -> InputEventKey:
	var ev: InputEventKey = InputEventKey.new()
	ev.keycode = keycode
	ev.pressed = pressed
	ev.echo = false
	return ev


func _rect_from_control(ctrl: Control, vp_size: Vector2) -> Rect2:
	var x0: float = ctrl.anchor_left * vp_size.x + ctrl.offset_left
	var x1: float = ctrl.anchor_right * vp_size.x + ctrl.offset_right
	var y0: float = ctrl.anchor_top * vp_size.y + ctrl.offset_top
	var y1: float = ctrl.anchor_bottom * vp_size.y + ctrl.offset_bottom
	return Rect2(x0, y0, x1 - x0, y1 - y0)


func _setup_mock_catalog(loader: AssetBundleLoader) -> void:
	loader.loaded = true
	loader.data_version = 441
	loader.base_objects = {
		101: {"id": 101, "base_name": "Sharp Stone", "tags": {"permanent": false, "blocks_walking": false, "containable": true, "contain_size": 1.0}},
		102: {"id": 102, "base_name": "Flint", "tags": {"permanent": false, "blocks_walking": false, "containable": true, "contain_size": 1.0}},
		200: {"id": 200, "base_name": "Wild Gooseberry", "food_value": 5, "eating_sound": "1:1.0", "tags": {}},
		300: {"id": 300, "base_name": "Wool Tunic", "clothing": "t", "tags": {}},
		350: {"id": 350, "base_name": "Backpack", "clothing": "p", "num_slots": 4, "tags": {}},
		400: {"id": 400, "base_name": "Sterile Bandage", "raw_description": "Medical bandage", "tags": {}},
		500: {"id": 500, "base_name": "Horse Drawn Cart", "num_slots": 4, "slot_size": 2.0, "tags": {"rideable": true}},
		600: {"id": 600, "base_name": "Basket", "num_slots": 4, "slot_size": 1.0, "tags": {"containable": true, "contain_size": 1.0}},
		601: {"id": 601, "base_name": "Small Box", "num_slots": 1, "slot_size": 1.0, "tags": {"containable": true, "contain_size": 1.0}},
	}
	# Add 70 usage recipes for 101 before 2 creation source recipes to verify >64 truncation fix
	var trs: Array = []
	for i: int in range(70):
		trs.append([101, 102, 102, 102])
	trs.append([102, 102, 101, 0])
	trs.append([600, 102, 101, 600])
	loader.transitions = trs
	loader._build_search_and_recipe_indices()


func _build_test_main() -> Dictionary:
	var main_node: OneLifeMain = OneLifeMain.new()
	root.add_child(main_node)
	# Replace ws_client and world_view with mock/spy while keeping signal wiring
	var old_ws: WSClient = main_node.ws_client
	var mock_ws: MockWSClient = MockWSClient.new()
	main_node.remove_child(old_ws)
	old_ws.queue_free()
	main_node.ws_client = mock_ws
	main_node.add_child(mock_ws)

	var old_wv: WorldView = main_node.world_view
	var spy_wv: SpyWorldView = SpyWorldView.new()
	spy_wv.asset_loader = main_node.asset_loader
	spy_wv.anim_loader = main_node.anim_loader
	spy_wv.audio_manager = main_node.audio_manager
	main_node.remove_child(old_wv)
	old_wv.queue_free()
	main_node.world_view = spy_wv
	main_node.add_child(spy_wv)

	_setup_mock_catalog(main_node.asset_loader)
	main_node.hud.asset_loader = main_node.asset_loader
	main_node.hud.recipe_panel.asset_loader = main_node.asset_loader
	main_node.hud.equipment_bar.asset_loader = main_node.asset_loader

	var _e: int = spy_wv.tile_object_moved.connect(main_node._on_tile_object_moved)
	if spy_wv.has_signal("chunk_biomes_updated"):
		_e = spy_wv.connect("chunk_biomes_updated", main_node._on_chunk_biomes_updated)
	_e = mock_ws.auth_received.connect(main_node._on_auth_received)
	_e = mock_ws.welcome_received.connect(main_node._on_welcome_received)
	_e = mock_ws.chunk_delta_received.connect(main_node._on_chunk_delta)
	_e = mock_ws.entity_delta_received.connect(main_node._on_entity_delta)
	_e = mock_ws.stats_received.connect(main_node._on_stats_received)
	_e = mock_ws.death_received.connect(main_node._on_death_received)
	_e = mock_ws.disconnected.connect(main_node._on_disconnected)

	return {"main": main_node, "ws": mock_ws, "wv": spy_wv}


func _set_entity(wv: WorldView, pos: Vector2i, held_oid: int = 0, clothing: Array = [], mounted: int = 0, held_cont: Array = [], others: Array = []) -> void:
	var ents: Array = [{
		"entity_id": 10,
		"x": float(pos.x),
		"y": float(pos.y),
		"facing": 1,
		"age": 20.0,
		"held_object_id": held_oid,
		"held_player_id": 0,
		"held_contained_ids": held_cont,
		"clothing_ids": clothing,
		"mounted_object_id": mounted,
		"name": "Tester",
	}]
	for o: Variant in others:
		ents.append(o)
	wv.local_entity_id = 10
	wv.apply_entity_delta({"entities": ents, "removed_entity_ids": []})


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	var ctx: Dictionary = _build_test_main()
	var m: OneLifeMain = ctx["main"]
	var ws: MockWSClient = ctx["ws"]
	var wv: SpyWorldView = ctx["wv"]
	m._force_input_ready = true

	# --- 1. ReconnectModal end-to-end ---
	m._on_login_requested("ws://127.0.0.1:8765", "alice", "secret_key_123")
	ws.mock_state = WSClient.State.READY
	m._on_welcome_received({"player_entity_id": 10, "role": "player", "birth_x": 0, "birth_y": 0})
	ws.mock_state = WSClient.State.DISCONNECTED
	m._on_disconnected("network_timeout")
	_assert(m.hud.reconnect_modal.is_modal_open(), "1: unexpected disconnect must open reconnect_modal")
	_assert(not m.hud.login_screen.visible, "1: unexpected disconnect must not jump to login screen")
	ws.connect_calls.clear()
	m.hud.reconnect_modal._on_reconnect_pressed()
	_assert(ws.connect_calls.size() == 1 and str(ws.connect_calls[0]["key"]) == "secret_key_123", "1: manual retry must reconnect with saved credentials")
	m.hud.reconnect_modal.cancel_to_login()
	_assert(not m.hud.reconnect_modal.is_modal_open() and m.hud.login_screen.visible, "1: cancel must return to login screen")
	_assert(m._last_login_key == "", "1: cancel to login must clear saved key")

	# --- 2. DeathModal one-click rejoin ---
	ws.connect_calls.clear()
	m._on_login_requested("ws://127.0.0.1:8765", "alice", "rejoin_secret_999")
	ws.mock_state = WSClient.State.READY
	m._on_welcome_received({"player_entity_id": 10, "role": "player", "birth_x": 0, "birth_y": 0})
	m._on_death_received({"character_name": "Alice", "age_years": 60, "death_reason": "old_age"})
	_assert(m.hud.death_modal.is_modal_open(), "2: death_modal must be open")
	ws.connect_calls.clear()
	m.hud.death_modal._on_rejoin_pressed()
	_assert(not m.hud.death_modal.is_modal_open(), "2: death_modal must close on rejoin")
	_assert(not m.hud.login_screen.visible, "2: rejoin must not dump user to login screen")
	_assert(ws.connect_calls.size() == 1 and str(ws.connect_calls[0]["key"]) == "rejoin_secret_999", "2: death rejoin must clean old conn and reconnect with saved key")

	# Re-enter ready state for gameplay tests
	ws.mock_state = WSClient.State.READY
	m._on_welcome_received({"player_entity_id": 10, "role": "admin", "birth_x": 0, "birth_y": 0})

	# --- 3. KEY_H single trigger (no double-toggle) ---
	_assert(not m.hud.keybinds_modal.visible, "3: keybinds initially closed")
	m._unhandled_input(_make_key_event(KEY_H, true))
	_assert(m.hud.keybinds_modal.visible, "3: single H press must open keybinds_modal")
	m._unhandled_input(_make_key_event(KEY_H, true))
	_assert(not m.hud.keybinds_modal.visible, "3: second H press must close keybinds_modal")

	# --- 4. Horse cart / mount right-click & M key ---
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 500, "contained_ids": [101], "floor_id": 0})
	_set_entity(wv, Vector2i(0, 0), 0, [], 0)
	ws.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "take", "4: right-click loaded cart empty-handed must prioritize take over mount")
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 500, "contained_ids": [], "floor_id": 0})
	ws.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "mount", "4: right-click empty cart empty-handed must mount")

	# Mounted right-click empty ground must NOT dismount
	wv.apply_tile_delta({"x": 2, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	_set_entity(wv, Vector2i(0, 0), 0, [], 500)
	ws.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(2, 0))
	_assert(ws.sent_actions.is_empty(), "4: right-clicking empty ground while mounted must not dismount")

	# M key checks 4 neighbors for rideable
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 0, "y": 1, "object_id": 500, "contained_ids": [101], "floor_id": 0})
	_set_entity(wv, Vector2i(0, 0), 0, [], 0)
	ws.sent_actions.clear()
	m._unhandled_input(_make_key_event(KEY_M, true))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "mount" and int(ws.sent_actions[0]["y"]) == 1, "4: M key must detect rideable in 4 neighbors")

	# M key while mounted dismounts
	_set_entity(wv, Vector2i(0, 0), 0, [], 500)
	ws.sent_actions.clear()
	m._unhandled_input(_make_key_event(KEY_M, true))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "dismount", "4: M key while mounted must dismount")

	# --- 5. Left-click self tile prioritizes ground item ---
	wv.apply_tile_delta({"x": 0, "y": 0, "object_id": 101, "contained_ids": [], "floor_id": 0})
	_set_entity(wv, Vector2i(0, 0), 0, [0, 300, 0, 0, 0, 0], 0)
	ws.sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "pickup", "5: left-click self on ground item must pickup, not unwear")

	_set_entity(wv, Vector2i(0, 0), 200, [0, 300, 0, 0, 0, 0], 0)
	ws.sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "use", "5: left-click self holding food on ground item must use, not eat")

	wv.apply_tile_delta({"x": 0, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	_set_entity(wv, Vector2i(0, 0), 0, [0, 300, 0, 0, 0, 0], 0)
	ws.sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "unwear", "5: left-click self on empty ground wearing clothes must unwear")

	# --- 6. Bandage healing self & teammate ---
	_set_entity(wv, Vector2i(0, 0), 400, [], 0, [], [{"entity_id": 22, "x": 1.0, "y": 0.0, "facing": 1, "age": 20.0, "name": "Bob"}])
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	ws.sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "use", "6: left-click self with bandage must send use")
	ws.sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "use" and int(ws.sent_actions[0]["x"]) == 1, "6: left-click teammate with bandage must send use")

	# --- 7. EquipmentBar clickable slots ---
	_set_entity(wv, Vector2i(0, 0), 300, [0, 0, 0, 0, 0, 0], 0)
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	ws.sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(1, MOUSE_BUTTON_LEFT)
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "wear" and int(ws.sent_actions[0]["slot_index"]) == 1, "7: clicking clothing slot holding clothing must send wear")

	_set_entity(wv, Vector2i(0, 0), 0, [0, 300, 0, 0, 0, 350], 0)
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	ws.sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(1, MOUSE_BUTTON_LEFT)
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "unwear" and int(ws.sent_actions[0]["slot_index"]) == 1, "7: clicking worn clothing slot empty-handed must send unwear")

	ws.sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(5, MOUSE_BUTTON_RIGHT)
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "take_worn" and int(ws.sent_actions[0]["slot_index"]) == 5, "7: right-clicking worn backpack empty-handed must send take")

	_set_entity(wv, Vector2i(0, 0), 101, [0, 300, 0, 0, 0, 350], 0)
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	ws.sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(5, MOUSE_BUTTON_RIGHT)
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "put_worn" and int(ws.sent_actions[0]["slot_index"]) == 5, "7: right-clicking worn backpack holding item must send put")

	_set_entity(wv, Vector2i(0, 0), 600, [], 0, [101, 102])
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	ws.sent_actions.clear()
	m.hud.equipment_bar.click_contained_slot(0, MOUSE_BUTTON_LEFT)
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "take" and int(ws.sent_actions[0]["slot_index"]) == 0, "7: clicking held container sub-slot must send take")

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

	# --- 9. CompassWidget biome terrain minimap ---
	var chunk_biomes: PackedInt32Array = PackedInt32Array()
	chunk_biomes.resize(1024)
	for bi: int in range(1024):
		chunk_biomes[bi] = bi % 6
	wv.chunk_biomes_updated.emit(0, 0, chunk_biomes)
	_assert(m.hud.compass_widget.get_biome_tile_count() == 1024, "9: compass_widget must ingest 32x32 biome chunk")
	_assert(CompassWidget.get_biome_color(0) != CompassWidget.get_biome_color(4), "9: different biomes must have distinct colors")

	# --- 10. AssetBundleLoader base_name search & RecipePanel >64 truncation fix ---
	var found_en: Array[int] = m.asset_loader.search_objects("sharp stone", 10)
	_assert(found_en.has(101), "10: English search must match base_name field")
	m.hud.recipe_panel.set_panel_visible(true)
	m.hud.recipe_panel.select_object(101)
	var recipe_txt: String = m.hud.recipe_panel._recipe_log.get_parsed_text()
	_assert(recipe_txt.contains("如何制作") and recipe_txt.contains("Flint"), "10: creation sources after 70 usages must not be truncated")

	# --- 11. 1280x720 HUD layout zero overlap ---
	var vp1280: Vector2 = Vector2(1280.0, 720.0)
	m.hud.adapt_layout_to_viewport(vp1280)
	var r_bl: Rect2 = _rect_from_control(m.hud._hud_corners[1], vp1280)
	var r_br: Rect2 = _rect_from_control(m.hud._hud_corners[2], vp1280)
	var r_eq: Rect2 = _rect_from_control(m.hud.equipment_bar, vp1280)
	var r_chat: Rect2 = _rect_from_control(m.hud.chat_panel, vp1280)
	var r_soc: Rect2 = _rect_from_control(m.hud.social_panel._panel, vp1280)
	var r_mini: Rect2 = _rect_from_control(m.hud.compass_widget._minimap_popup, vp1280)
	_assert(not r_eq.intersects(r_bl), "11: equipment_bar must not overlap bottom-left food card at 1280x720")
	_assert(not r_eq.intersects(r_br), "11: equipment_bar must not overlap bottom-right temp card at 1280x720")
	_assert(not r_eq.intersects(r_chat), "11: equipment_bar must not overlap chat_panel at 1280x720")
	_assert(not r_soc.intersects(r_mini), "11: social_panel must not overlap minimap popup at 1280x720")

	var vp_narrow: Vector2 = Vector2(960.0, 600.0)
	m.hud.adapt_layout_to_viewport(vp_narrow)
	var r_soc_n: Rect2 = _rect_from_control(m.hud.social_panel._panel, vp_narrow)
	var r_mini_n: Rect2 = _rect_from_control(m.hud.compass_widget._minimap_popup, vp_narrow)
	_assert(not r_soc_n.intersects(r_mini_n), "11: social_panel must not overlap minimap popup at 960x600")
	m.hud.adapt_layout_to_viewport(vp1280)

	# --- 12. ESC blocking + modal backdrop z_index > minimap ---
	m.hud.recipe_panel.set_panel_visible(false)
	_assert(m.hud._modal_backdrop.z_index > m.hud.compass_widget._minimap_popup.z_index, "12: modal backdrop z_index must be above minimap popup")
	m.hud.update_modal.show_update_plan({"version": "1.2.0", "forced": false, "files": []})
	_assert(m.hud.update_modal.is_modal_open(), "12: update_modal opened")
	m._input(_make_key_event(KEY_ESCAPE, true))
	_assert(not m.hud.update_modal.is_modal_open() and not m.hud.settings_page.visible, "12: ESC must close update_modal without opening settings")

	m.hud.show_reconnect_modal("test_disc", true)
	m._input(_make_key_event(KEY_ESCAPE, true))
	_assert(not m.hud.reconnect_modal.is_modal_open() and not m.hud.settings_page.visible, "12: ESC must close reconnect_modal without opening settings")
	# Restore active game UI
	m._on_welcome_received({"player_entity_id": 10, "role": "admin", "birth_x": 0, "birth_y": 0})

	# --- 13. No optimistic eat sound; play only on server stats confirmation ---
	_set_entity(wv, Vector2i(0, 0), 200, [], 0)
	wv.action_feedbacks.clear()
	ws.sent_actions.clear()
	m._unhandled_input(_make_key_event(KEY_F, true))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "eat", "13: F key holding food must send eat")
	_assert(wv.action_feedbacks.is_empty(), "13: eat must NOT play optimistic local audio before server confirmation")
	m._on_stats_received({"food": 20, "max_food": 20, "last_ate_id": 0, "age": 20.0, "temperature": 0.5})
	m._on_stats_received({"food": 20, "max_food": 20, "last_ate_id": 0, "age": 20.0, "temperature": 0.5})
	_assert(wv.action_feedbacks.is_empty(), "13: full/rejected eat must NOT play audio")
	m._on_stats_received({"food": 15, "max_food": 20, "last_ate_id": 0, "age": 20.0, "temperature": 0.5})
	m._on_stats_received({"food": 20, "max_food": 20, "last_ate_id": 200, "age": 20.0, "temperature": 0.5})
	_assert(wv.action_feedbacks.size() == 1 and str(wv.action_feedbacks[0]["action"]) == "eat", "13: server-confirmed food increase must play eat feedback")

	# --- 14. RecipePanel no focus hijack & lookup held refreshes left list ---
	m.hud.recipe_panel.set_held_object_id(101)
	m.hud.recipe_panel.set_panel_visible(true)
	_assert(not m.hud.recipe_panel._search_edit.has_focus(), "14: opening recipe_panel must not hijack search_edit focus")
	m.hud.recipe_panel._list_box.get_children().map(func(c: Node) -> void: c.queue_free())
	m.hud.recipe_panel._on_lookup_held_pressed()
	_assert(m.hud.recipe_panel.get_selected_object_id() == 101 and m.hud.recipe_panel._list_box.get_child_count() > 0, "14: lookup held must refresh left list")
	m._unhandled_input(_make_key_event(KEY_T, true))
	_assert(not m.hud.recipe_panel.visible, "14: pressing T must immediately close recipe_panel")

	# --- 15. Full container fallback, held container put/take, distant right-click pathfinding ---
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 601, "contained_ids": [101], "floor_id": 0})
	_set_entity(wv, Vector2i(0, 0), 102, [], 0)
	ws.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "swap", "15: right-clicking full container must fallback to swap")

	# Held container right-click self -> take; right-click ground item -> put
	wv.apply_tile_delta({"x": 0, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 102, "contained_ids": [], "floor_id": 0})
	_set_entity(wv, Vector2i(0, 0), 600, [], 0, [101])
	ws.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "take", "15: right-click self holding non-empty container must take")
	ws.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "put", "15: right-click ground item holding non-full container must put")

	# Distant right-click auto-pathfinding
	ws.sent_moves.clear()
	m._move_cooldown_sec = 0.0
	m._in_flight_steps.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(5, 0))
	_assert(str(m._pending_use.get("kind", "")) == "right_click" and not ws.sent_moves.is_empty(), "15: distant right-click must start pathfinding with pending right_click")

	# --- 16. Admin /heal routing & tutorialEnabled=0 Tab ---
	_set_entity(wv, Vector2i(0, 0), 400, [], 0)
	ws.sent_admin_cmds.clear()
	ws.sent_chats.clear()
	m._on_chat_submitted("/heal Alice")
	_assert(ws.sent_chats.size() == 1 and ws.sent_chats[0] == "/heal Alice" and ws.sent_admin_cmds.is_empty(), "16: admin /heal <target> holding bandage must pass to say_chat")
	ws.sent_admin_cmds.clear()
	ws.sent_chats.clear()
	m._on_chat_submitted("/heal")
	_assert(ws.sent_admin_cmds.size() == 1 and ws.sent_admin_cmds[0] == "/heal", "16: bare admin /heal must route to admin_cmd")

	ClientSettings.set_value("tutorialEnabled", 0, false)
	m.hud._hint_panel.visible = false
	m.hud.cycle_hint(1)
	_assert(not m.hud._hint_panel.visible, "16: Tab/cycle_hint must not show hint when tutorialEnabled=0")
	ClientSettings.set_value("tutorialEnabled", 1, false)

	m.queue_free()
	if _failures.is_empty():
		print("UX_UI_AUDIT_OK (16/16)")
		quit(0)
	else:
		for f: String in _failures:
			printerr("FAIL: " + f)
		quit(1)
	return true
