extends SceneTree
## Wave 2 client gameplay feel & interaction audit regression tests.

var _failed: bool = false
var _done: bool = false


class MockWS:
	extends WSClient

	var sent_actions: Array[Dictionary] = []
	var sent_admin_cmds: Array[String] = []
	var sent_chats: Array[String] = []

	func is_connected_ready() -> bool:
		return true

	func send_tile_action(action: String, x: int, y: int, slot_index: int = -1) -> bool:
		sent_actions.append({"action": action, "x": x, "y": y, "slot_index": slot_index})
		return true

	func send_admin_cmd(cmd: String) -> bool:
		sent_admin_cmds.append(cmd)
		return true

	func send_say_chat(text: String) -> bool:
		sent_chats.append(text)
		return true


func _init() -> void:
	OS.set_environment("ONELIFE_ASSETS_DIR", "none")


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	ClientSettings.set_value("hideGameUI", 0, false)
	ClientSettings.set_value("showNet", 0, false)
	_test_dynamic_prediction_snap()
	_test_mount_and_held_container_slots()
	_test_vog_interception()
	_test_admin_slash_commands()
	_test_social_and_focus_and_hud_sync()
	_test_input_esc_f1_recipe_and_keybinds()
	ClientSettings.set_value("hideGameUI", 0, false)
	if _failed:
		quit(1)
		return true
	print("WAVE2_CLIENT_AUDIT_FIXES_OK")
	quit(0)
	return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _make_mock_main() -> Dictionary:
	var m: OneLifeMain = OneLifeMain.new()
	root.add_child(m)
	var ws: MockWS = MockWS.new()
	m.add_child(ws)
	m.ws_client = ws
	m._force_input_ready = true
	m.hud.set_welcome({"player_entity_id": 100, "role": "admin", "lineage_eve_id": 1})
	m._is_admin = true
	m.world_view.local_entity_id = 100
	m.world_view._entities[100] = {
		"entity_id": 100,
		"x": 0.0,
		"y": 0.0,
		"age": 20.0,
		"held_object_id": 0,
		"held_player_id": 0,
		"mounted_object_id": 0,
	}
	return {"main": m, "ws": ws}


func _make_key(key: Key, ctrl: bool = false, alt: bool = false, meta: bool = false) -> InputEventKey:
	var ev: InputEventKey = InputEventKey.new()
	ev.pressed = true
	ev.echo = false
	ev.keycode = key
	ev.ctrl_pressed = ctrl
	ev.alt_pressed = alt
	ev.meta_pressed = meta
	return ev


func _test_dynamic_prediction_snap() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	m._predicted_tile = Vector2i(3, 0)
	m._has_predicted_tile = true
	m._in_flight_steps = [Vector2i(1, 0), Vector2i(2, 0), Vector2i(3, 0)]
	# Distance 3.0 > PREDICTION_SNAP_DIST(2.5), but <= dynamic maxf(2.5, 3*1.5+0.5)=5.0
	m._sync_prediction_from_authority(false)
	_assert(m._predicted_tile == Vector2i(3, 0), "1: 3-step in-flight must not snap back on non-move EntityDelta")
	_assert(m._in_flight_steps.size() == 3, "1: 3-step in-flight queue must remain intact")
	# Distance 10.0 > 5.0 must snap back
	m.world_view._entities[100]["x"] = -7.0
	m._sync_prediction_from_authority(false)
	_assert(m._predicted_tile == Vector2i(-7, 0), "1: large desync > dynamic threshold must snap back")
	_assert(m._in_flight_steps.is_empty(), "1: snap back must clear in-flight steps")
	m.free()


func _test_mount_and_held_container_slots() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]

	# Test mount contained slot stop-bubbling + take instead of dismount
	var ed_mount: Dictionary = {
		"entity_id": 100,
		"x": 0.0,
		"y": 0.0,
		"age": 20.0,
		"held_object_id": 0,
		"held_player_id": 0,
		"mounted_object_id": 500,
		"mounted_contained_ids": [0, 301, 302],
	}
	m.world_view._entities[100] = ed_mount
	m.hud.equipment_bar.update_from_entity(ed_mount)
	_assert(m.hud.equipment_bar._mount_contained_box.get_child_count() == 2, "2: mount should render 2 valid contained slots")
	var m_sub0: Control = m.hud.equipment_bar._mount_contained_box.get_child(0)
	_assert(m_sub0.mouse_filter == Control.MOUSE_FILTER_STOP, "2: mount sub-slot must use MOUSE_FILTER_STOP")
	var click_ev: InputEventMouseButton = InputEventMouseButton.new()
	click_ev.pressed = true
	click_ev.button_index = MOUSE_BUTTON_LEFT
	m_sub0.gui_input.emit(click_ev)
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0].get("action", "")) == "take_mounted", "2: clicking mount sub-slot must send take_mounted, not dismount")
	_assert(int(ws.sent_actions[0].get("slot_index", -1)) == 1, "2: mount sub-slot must pass raw_idx=1")

	# Holding an item while clicking mount sub-slot should warn and not send take
	ws.sent_actions.clear()
	m.world_view._entities[100]["held_object_id"] = 77
	m_sub0.gui_input.emit(click_ev)
	_assert(ws.sent_actions.is_empty(), "2: clicking mount sub-slot with occupied hands must not send take")
	_assert(m.hud.chat_panel.get_log_text().contains("空出双手"), "2: occupied hands mount take must show hint")

	# Held container raw_idx binding + empty tile fallback
	ws.sent_actions.clear()
	var ed_held: Dictionary = {
		"entity_id": 100,
		"x": 0.0,
		"y": 0.0,
		"age": 20.0,
		"held_object_id": 292,
		"held_player_id": 0,
		"mounted_object_id": 0,
		"held_contained_ids": [0, 401, 0, 402],
	}
	m.world_view._entities[100] = ed_held
	m.hud.equipment_bar.update_from_entity(ed_held)
	var h_sub0: Control = m.hud.equipment_bar._contained_box.get_child(0)
	var h_sub1: Control = m.hud.equipment_bar._contained_box.get_child(1)
	# Empty ground at (0,0) -> takes onto (0,0) with raw_idx=1
	h_sub0.gui_input.emit(click_ev)
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0].get("action", "")) == "take", "2: held sub-slot must send take")
	_assert(int(ws.sent_actions[0].get("slot_index", -1)) == 1 and int(ws.sent_actions[0].get("x", -99)) == 0 and int(ws.sent_actions[0].get("y", -99)) == 0, "2: held sub-slot 0 must use raw_idx=1 at cur tile")

	# Occupy (0,0) -> falls back to adjacent empty (1,0) with raw_idx=3
	ws.sent_actions.clear()
	m.world_view._tiles[Vector2i(0, 0)] = {"object_id": 99}
	h_sub1.gui_input.emit(click_ev)
	_assert(ws.sent_actions.size() == 1 and int(ws.sent_actions[0].get("slot_index", -1)) == 3 and int(ws.sent_actions[0].get("x", -99)) == 1 and int(ws.sent_actions[0].get("y", -99)) == 0, "2: occupied cur tile must fallback to adjacent empty tile with raw_idx=3")

	# Occupy all 8 adjacent tiles -> no action sent, hint shown
	ws.sent_actions.clear()
	for adj: Vector2i in [
		Vector2i(1, 0), Vector2i(-1, 0), Vector2i(0, 1), Vector2i(0, -1),
		Vector2i(1, 1), Vector2i(1, -1), Vector2i(-1, 1), Vector2i(-1, -1),
	]:
		m.world_view._tiles[adj] = {"object_id": 99}
	h_sub1.gui_input.emit(click_ev)
	_assert(ws.sent_actions.is_empty(), "2: no empty tile around must not send take")
	_assert(m.hud.chat_panel.get_log_text().contains("周围没有空地"), "2: no empty tile must show chat hint")
	m.free()


func _test_vog_interception() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]
	m._vog_active = true
	m.world_view._entities[100]["held_object_id"] = 292
	m.world_view._entities[100]["mounted_object_id"] = 500
	for k: Key in [KEY_E, KEY_Q, KEY_F, KEY_C, KEY_M]:
		m._unhandled_input(_make_key(k))
	m._on_equipment_clothing_slot_clicked(0, 123, MOUSE_BUTTON_LEFT)
	m._on_equipment_contained_slot_clicked(0, 401, MOUSE_BUTTON_LEFT)
	m._on_equipment_mount_badge_clicked(500, MOUSE_BUTTON_LEFT)
	m._on_equipment_mount_contained_slot_clicked(0, 301, MOUSE_BUTTON_LEFT)
	_assert(ws.sent_actions.is_empty(), "3: VOG active must block E/Q/F/C/M and all equipment bar clicks")
	m.free()


func _test_admin_slash_commands() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]

	# Admin /heal with bandage in hand must still route to admin_cmd
	m.world_view._entities[100]["held_object_id"] = 192
	m._on_chat_submitted("/heal Alice")
	_assert(ws.sent_admin_cmds == ["/heal Alice"] and ws.sent_chats.is_empty(), "4: admin /heal must always route to admin_cmd")

	# Dangerous command normalized double-confirmation
	ws.sent_admin_cmds.clear()
	m._on_chat_submitted("/BAN   Alice")
	_assert(ws.sent_admin_cmds.is_empty(), "4: first dangerous admin cmd must request confirmation")
	m._on_chat_submitted("/ban Alice")
	_assert(ws.sent_admin_cmds == ["/ban Alice"], "4: normalized dangerous cmd must confirm on second submit")

	# /leader and /follow empty arg hints
	m.hud.chat_panel.clear_log()
	m._on_chat_submitted("/leader")
	m._on_chat_submitted("/follow")
	var log_txt: String = m.hud.chat_panel.get_log_text()
	_assert(log_txt.contains("用法: /leader <玩家名称|ID>"), "4: /leader empty hint must show <玩家名称|ID>")
	_assert(log_txt.contains("用法: /follow <玩家名称|ID>"), "4: /follow empty hint must show <玩家名称|ID>")
	m.free()


func _find_button_by_text(node: Node, txt: String) -> Button:
	if node is Button:
		var b: Button = node as Button
		if b.text == txt:
			return b
	for ch: Node in node.get_children():
		var found: Button = _find_button_by_text(ch, txt)
		if found != null:
			return found
	return null


func _test_social_and_focus_and_hud_sync() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	# 5. Social invite banner closes on "无法结缘"
	m.hud.social_panel.show_invite({"from_entity_id": 12, "from_label": "Bob", "bond_type": "lover", "expires_in_sec": 30.0})
	_assert(m.hud.social_panel.is_invite_banner_visible(), "5: invite banner should be visible")
	m.hud.social_panel.update_social({"status_message": "年龄不足，无法结缘", "bonds": []})
	_assert(not m.hud.social_panel.is_invite_banner_visible(), "5: 无法结缘 status must close invite banner")

	# 6. Non-modal buttons FOCUS_NONE
	var mclose: Button = _find_button_by_text(m.hud.compass_widget._minimap_popup, "X")
	_assert(mclose != null and mclose.focus_mode == Control.FOCUS_NONE, "6: compass minimap close button must use FOCUS_NONE")
	_assert(m.hud.social_panel._accept_btn.focus_mode == Control.FOCUS_NONE, "6: social _accept_btn must use FOCUS_NONE")
	_assert(m.hud.social_panel._decline_btn.focus_mode == Control.FOCUS_NONE, "6: social _decline_btn must use FOCUS_NONE")

	# 7b. Opening exclusive panel or settings closes minimap
	m.hud.compass_widget.toggle_minimap()
	_assert(m.hud.compass_widget.is_minimap_open(), "7: minimap should be open")
	m.hud.toggle_exclusive_panel("recipe")
	_assert(not m.hud.compass_widget.is_minimap_open(), "7: opening exclusive panel must close minimap")
	m.hud.toggle_exclusive_panel("recipe")
	m.hud.compass_widget.toggle_minimap()
	_assert(m.hud.compass_widget.is_minimap_open(), "7: minimap should reopen")
	m.hud.open_settings_modal()
	_assert(not m.hud.compass_widget.is_minimap_open(), "7: opening settings modal must close minimap")
	m.hud.settings_page.close_panel(true)

	# 7c. hideGameUI == 1 suppresses social_panel._invite_banner
	m.hud.social_panel.show_invite({"from_entity_id": 13, "from_label": "Eve", "bond_type": "bro", "expires_in_sec": 30.0})
	_assert(m.hud.social_panel.is_invite_banner_visible(), "7: invite banner visible before hideGameUI")
	ClientSettings.set_value("hideGameUI", 1, false)
	m.hud.apply_settings_visibility()
	_assert(not m.hud.social_panel.is_invite_banner_visible(), "7: hideGameUI=1 must hide invite banner")
	ClientSettings.set_value("hideGameUI", 0, false)
	m.hud.apply_settings_visibility()
	_assert(m.hud.social_panel.is_invite_banner_visible(), "7: hideGameUI=0 must restore invite banner")
	m.free()


func _test_input_esc_f1_recipe_and_keybinds() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	# 7a. Ctrl+F1 while LineEdit focused must not toggle admin panel
	m.hud.set_chat_panel_visible(true)
	m.hud.chat_panel._input.grab_focus()
	m._unhandled_input(_make_key(KEY_F1, true))
	_assert(not m.hud.admin_panel.visible, "7: Ctrl+F1 in LineEdit must not open admin panel")
	m.hud.set_chat_panel_visible(false)

	# 7a. ESC while admin_panel._input focused releases focus & closes admin_panel
	m.hud.toggle_exclusive_panel("admin")
	m.hud.admin_panel._input.grab_focus()
	m._input(_make_key(KEY_ESCAPE))
	_assert(not m.hud.admin_panel.visible, "7: ESC with admin_panel LineEdit focus must close admin_panel")
	_assert(not m.hud.admin_panel._input.has_focus(), "7: ESC must release admin_panel LineEdit focus")

	# 7a. ESC while social_panel._target_edit focused releases focus & closes social_panel
	m.hud.toggle_exclusive_panel("social")
	m.hud.social_panel._target_edit.grab_focus()
	m._input(_make_key(KEY_ESCAPE))
	_assert(not m.hud.social_panel.is_panel_visible(), "7: ESC with social_panel LineEdit focus must close social_panel")
	_assert(not m.hud.social_panel._target_edit.has_focus(), "7: ESC must release social_panel LineEdit focus")

	# 7d. RecipePanel.select_object() pushes old _selected_oid to _history_stack
	var rp: RecipePanel = m.hud.recipe_panel
	rp.asset_loader.loaded = true
	rp.asset_loader.base_objects[10] = {"id": 10, "base_name": "Stone"}
	rp.asset_loader.base_objects[20] = {"id": 20, "base_name": "Sharp Stone"}
	rp.asset_loader._build_search_and_recipe_indices()
	rp.select_object(10)
	_assert(rp.get_selected_object_id() == 10 and rp.get_history_depth() == 0, "7: first select_object sets selected_oid=10")
	rp.select_object(20)
	_assert(rp.get_selected_object_id() == 20 and rp.get_history_depth() == 1, "7: second select_object must push 10 onto _history_stack")
	rp.navigate_back()
	_assert(rp.get_selected_object_id() == 10 and rp.get_history_depth() == 0, "7: navigate_back must restore 10")

	# 7e. KeybindsModal Enter description updated
	var enter_desc: String = ""
	for grp: Dictionary in KeybindsModal.SHORTCUT_GROUPS:
		var items: Array = grp.get("items", []) if grp.get("items", []) is Array else []
		for pair_v: Variant in items:
			if pair_v is Array:
				var pair: Array = pair_v
				if pair.size() >= 2 and str(pair[0]).contains("Enter"):
					enter_desc = str(pair[1])
	_assert(enter_desc != "" and not enter_desc.contains("弹出或收起"), "7: KeybindsModal Enter copy must clarify Enter opens chat without claiming Enter collapses it: " + enter_desc)
	m.free()
