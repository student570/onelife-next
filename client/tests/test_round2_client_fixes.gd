extends SceneTree
## Round 2 client review fixes regression tests (all 7 P1/P2 items).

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
	_test_1_prediction_snap_when_in_flight_empty()
	_test_2_mount_contained_sends_take_mounted()
	_test_3_hide_game_ui_chat_open_flag_cleanup()
	_test_4_blur_click_swallow_and_f1_in_text()
	_test_5_equipment_clicks_clear_click_path()
	_test_6_death_and_keyboard_modals_clear_hover()
	_test_7_container_overflow_badge_pagination()
	ClientSettings.set_value("hideGameUI", 0, false)
	if _failed:
		quit(1)
		return true
	print("ROUND2_CLIENT_FIXES_OK")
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


func _make_key(key: Key) -> InputEventKey:
	var ev: InputEventKey = InputEventKey.new()
	ev.pressed = true
	ev.echo = false
	ev.keycode = key
	return ev


func _make_mouse_click(btn: MouseButton = MOUSE_BUTTON_LEFT, pos: Vector2 = Vector2(200, 200)) -> InputEventMouseButton:
	var ev: InputEventMouseButton = InputEventMouseButton.new()
	ev.pressed = true
	ev.button_index = btn
	ev.position = pos
	return ev


func _test_1_prediction_snap_when_in_flight_empty() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]

	# Small drift (dist 1.0 <= PREDICTION_SNAP_DIST 2.5): keep path and visual target
	m._predicted_tile = Vector2i(0, 0)
	m._has_predicted_tile = true
	m._in_flight_steps.clear()
	m._click_path_queue = [Vector2i(1, 0), Vector2i(2, 0)]
	m.world_view.set_local_visual_target(Vector2i(1, 0))
	m.world_view._entities[100]["x"] = 1.0
	m._sync_prediction_from_authority(false)
	_assert(m._predicted_tile == Vector2i(1, 0), "1: small drift updates _predicted_tile")
	_assert(m._click_path_queue.size() == 2, "1: small drift must not clear click path")
	_assert(not m.world_view._local_visual_queue.is_empty(), "1: small drift must not clear visual target")

	# Far jump (dist 10.0 > PREDICTION_SNAP_DIST 2.5) with empty _in_flight_steps: clear path & visual target
	m._pending_use = {"tile": Vector2i(2, 0), "oid": 50, "action": "use", "kind": "left_click"}
	m.world_view._entities[100]["x"] = 11.0
	m._sync_prediction_from_authority(false)
	_assert(m._predicted_tile == Vector2i(11, 0), "1: far jump updates _predicted_tile to auth_tile")
	_assert(m._click_path_queue.is_empty() and m._pending_use.is_empty(), "1: far jump must clear click path and pending use")
	_assert(m.world_view._local_visual_queue.is_empty(), "1: far jump must clear local visual target")
	m.free()


func _test_2_mount_contained_sends_take_mounted() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]
	m.world_view._entities[100]["mounted_object_id"] = 500
	m.world_view._entities[100]["mounted_contained_ids"] = [0, 301]
	# Ground tile at player feet also has a container object
	m.world_view._tiles[Vector2i(0, 0)] = {"object_id": 292, "contained_ids": [401]}
	m._on_equipment_mount_contained_slot_clicked(1, 301, MOUSE_BUTTON_LEFT)
	_assert(ws.sent_actions.size() == 1, "2: mount contained click must send one action")
	_assert(str(ws.sent_actions[0].get("action", "")) == "take_mounted", "2: must send take_mounted instead of take")
	_assert(int(ws.sent_actions[0].get("slot_index", -1)) == 1, "2: must preserve slot_index")
	m.free()


func _test_3_hide_game_ui_chat_open_flag_cleanup() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	ClientSettings.set_value("hideGameUI", 1, false)
	m.hud.apply_settings_visibility()

	# 3a. Open chat via Enter under hideGameUI=1, submit normal message -> _chat_open must be false
	MainInputController.open_chat_input(m, "")
	_assert(m.hud._chat_open and m.hud.chat_panel.visible, "3a: chat should open temporarily under hideGameUI=1")
	m._on_chat_submitted("hello")
	_assert(not m.hud._chat_open and not m.hud.chat_panel.visible, "3a: submit under hideGameUI=1 must clear _chat_open")
	ClientSettings.set_value("hideGameUI", 0, false)
	m.hud.apply_settings_visibility()
	_assert(not m.hud.chat_panel.visible, "3a: restoring HUD must not pop up stale chat panel")

	# 3b. Open chat under hideGameUI=1, submit dangerous admin cmd first confirmation -> _chat_open must be false
	ClientSettings.set_value("hideGameUI", 1, false)
	m.hud.apply_settings_visibility()
	MainInputController.open_chat_input(m, "")
	m._on_chat_submitted("/ban Alice")
	_assert(not m.hud._chat_open and not m.hud.chat_panel.visible, "3b: dangerous cmd prompt under hideGameUI=1 must clear _chat_open")

	# 3c. Open chat under hideGameUI=1, click outside to blur -> _chat_open must be false
	MainInputController.open_chat_input(m, "")
	_assert(m.hud._chat_open and m.hud.chat_panel._input.has_focus(), "3c: chat input must be focused")
	m._unhandled_input(_make_mouse_click(MOUSE_BUTTON_LEFT))
	_assert(not m.hud._chat_open and not m.hud.chat_panel.visible, "3c: blur click under hideGameUI=1 must clear _chat_open")
	ClientSettings.set_value("hideGameUI", 0, false)
	m.hud.apply_settings_visibility()
	_assert(not m.hud.chat_panel.visible, "3c: restoring HUD after blur must not pop up stale chat panel")
	m.free()


func _test_4_blur_click_swallow_and_f1_in_text() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]

	# 4a. Clicking world while LineEdit focused releases focus and does NOT trigger world click action
	m.world_view._tiles[Vector2i(0, 0)] = {"object_id": 50}
	m.hud.set_chat_panel_visible(true)
	m.hud.chat_panel._input.grab_focus()
	_assert(m.hud.chat_panel._input.has_focus(), "4a: chat input should have focus")
	m._unhandled_input(_make_mouse_click(MOUSE_BUTTON_LEFT, Vector2(0, 0)))
	_assert(not m.hud.chat_panel._input.has_focus(), "4a: click must release focus")
	_assert(ws.sent_actions.is_empty() and m._click_path_queue.is_empty(), "4a: blur click must not penetrate to world interaction")

	# 4b. KEY_F1 while LineEdit focused must NOT open AdminPanel in _input or _unhandled_input
	m.hud.chat_panel._input.grab_focus()
	m._input(_make_key(KEY_F1))
	_assert(not m.hud.admin_panel.visible, "4b: KEY_F1 in _input while in text must not open admin panel")
	m._unhandled_input(_make_key(KEY_F1))
	_assert(not m.hud.admin_panel.visible, "4b: KEY_F1 in _unhandled_input while in text must not open admin panel")

	# 4c. KEY_F1 after releasing focus opens AdminPanel normally
	m.hud.chat_panel._input.release_focus()
	m.hud.set_chat_panel_visible(false)
	m._input(_make_key(KEY_F1))
	_assert(m.hud.admin_panel.visible, "4c: KEY_F1 outside text must open admin panel")
	m.free()


func _test_5_equipment_clicks_clear_click_path() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]

	# 1) Clothing slot click
	m._click_path_queue = [Vector2i(1, 0), Vector2i(2, 0)]
	m._pending_use = {"tile": Vector2i(2, 0), "oid": 10, "action": "use", "kind": "left_click"}
	m._on_equipment_clothing_slot_clicked(0, 123, MOUSE_BUTTON_LEFT)
	_assert(ws.sent_actions.size() == 1 and m._click_path_queue.is_empty() and m._pending_use.is_empty(), "5: clothing click must clear click path")

	# 2) Held container slot click
	ws.sent_actions.clear()
	m.world_view._entities[100]["held_object_id"] = 292
	m._click_path_queue = [Vector2i(1, 0)]
	m._pending_use = {"tile": Vector2i(1, 0), "oid": 10, "action": "use", "kind": "left_click"}
	m._on_equipment_contained_slot_clicked(0, 401, MOUSE_BUTTON_LEFT)
	_assert(ws.sent_actions.size() == 1 and m._click_path_queue.is_empty() and m._pending_use.is_empty(), "5: held contained click must clear click path")

	# 3) Mount badge click
	ws.sent_actions.clear()
	m.world_view._entities[100]["held_object_id"] = 0
	m.world_view._entities[100]["mounted_object_id"] = 500
	m._click_path_queue = [Vector2i(1, 0)]
	m._pending_use = {"tile": Vector2i(1, 0), "oid": 10, "action": "use", "kind": "left_click"}
	m._on_equipment_mount_badge_clicked(500, MOUSE_BUTTON_LEFT)
	_assert(ws.sent_actions.size() == 1 and m._click_path_queue.is_empty() and m._pending_use.is_empty(), "5: mount badge click must clear click path")

	# 4) Mount contained slot click
	ws.sent_actions.clear()
	m._click_path_queue = [Vector2i(1, 0)]
	m._pending_use = {"tile": Vector2i(1, 0), "oid": 10, "action": "use", "kind": "left_click"}
	m._on_equipment_mount_contained_slot_clicked(0, 301, MOUSE_BUTTON_LEFT)
	_assert(ws.sent_actions.size() == 1 and m._click_path_queue.is_empty() and m._pending_use.is_empty(), "5: mount contained click must clear click path")
	m.free()


func _seed_hover(m: OneLifeMain) -> void:
	m._has_last_hover_tile = true
	m._last_hover_tile = Vector2i(3, 4)
	m.hud.set_hover_info("Stone (#31)")
	m.world_view.set_hover_tile(Vector2i(3, 4), true)


func _assert_hover_cleared(m: OneLifeMain, label: String) -> void:
	_assert(not m._has_last_hover_tile, "6: %s must clear _has_last_hover_tile" % label)
	_assert(m.hud._tooltip_lbl.text == "", "6: %s must clear hud hover info" % label)
	_assert(not m.world_view._has_hover_tile, "6: %s must clear world_view hover tile" % label)


func _test_6_death_and_keyboard_modals_clear_hover() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]

	# ESC -> Settings
	_seed_hover(m)
	m._input(_make_key(KEY_ESCAPE))
	_assert_hover_cleared(m, "ESC settings")
	m.hud.settings_page.close_panel(true)

	# T -> Recipe
	_seed_hover(m)
	m._unhandled_input(_make_key(KEY_T))
	_assert_hover_cleared(m, "KEY_T recipe")
	m.hud.recipe_panel.set_panel_visible(false)

	# R -> Social
	_seed_hover(m)
	m._unhandled_input(_make_key(KEY_R))
	_assert_hover_cleared(m, "KEY_R social")
	m.hud.social_panel.set_panel_visible(false)

	# H -> Keybinds
	_seed_hover(m)
	m._unhandled_input(_make_key(KEY_H))
	_assert_hover_cleared(m, "KEY_H keybinds")
	m.hud.keybinds_modal.set_panel_visible(false)

	# F1 -> Admin
	_seed_hover(m)
	m._input(_make_key(KEY_F1))
	_assert_hover_cleared(m, "KEY_F1 admin")
	m.hud.admin_panel.set_panel_visible(false)

	# on_death_received
	_seed_hover(m)
	MainNetHandlers.on_death_received(m, {"age_years": 60, "death_reason": "old_age"})
	_assert_hover_cleared(m, "on_death_received")
	m.free()


func _test_7_container_overflow_badge_pagination() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]
	var bar: EquipmentBar = m.hud.equipment_bar
	bar.adapt_to_viewport(Vector2(1920, 1080))
	var click_ev: InputEventMouseButton = _make_mouse_click(MOUSE_BUTTON_LEFT)

	# 7a. Held container with 8 valid items (with sparse 0 at raw_idx=0 -> valid raw_indices 1..8)
	var ed_held: Dictionary = {
		"entity_id": 100,
		"x": 0.0,
		"y": 0.0,
		"age": 20.0,
		"held_object_id": 292,
		"held_player_id": 0,
		"mounted_object_id": 0,
		"held_contained_ids": [0, 401, 402, 403, 404, 405, 406, 407, 408],
	}
	m.world_view._entities[100] = ed_held
	bar.update_from_entity(ed_held)
	_assert(bar._contained_box.get_child_count() == 7, "7a: held container must show 6 slots + 1 overflow badge")
	_assert(bar.get_contained_page_offset() == 0, "7a: initial held page offset must be 0")
	# Click +N badge (last child) to page to items 7..8 (raw_idx 7 and 8)
	var held_more: Control = bar._contained_box.get_child(bar._contained_box.get_child_count() - 1)
	held_more.gui_input.emit(click_ev)
	_assert(bar.get_contained_page_offset() == 6, "7a: clicking +N must advance held page offset to 6")
	_assert(bar._contained_box.get_child_count() == 3, "7a: page 2 must show 2 folded slots + 1 overflow badge")
	# Click second slot on page 2 -> raw_idx=8 (item 408)
	var folded_slot: Control = bar._contained_box.get_child(1)
	folded_slot.gui_input.emit(click_ev)
	_assert(ws.sent_actions.size() == 1 and int(ws.sent_actions[0].get("slot_index", -1)) == 8, "7a: clicking folded held slot must send raw_idx=8")

	# Switching held container resets page offset to 0
	var ed_held_other: Dictionary = ed_held.duplicate(true)
	ed_held_other["held_object_id"] = 293
	bar.update_from_entity(ed_held_other)
	_assert(bar.get_contained_page_offset() == 0, "7a: switching held container must reset page offset to 0")

	# 7b. Mounted container with 8 valid items (sparse 0 at raw_idx=0 -> raw_indices 1..8)
	ws.sent_actions.clear()
	var ed_mount: Dictionary = {
		"entity_id": 100,
		"x": 0.0,
		"y": 0.0,
		"age": 20.0,
		"held_object_id": 0,
		"held_player_id": 0,
		"mounted_object_id": 500,
		"mounted_contained_ids": [0, 501, 502, 503, 504, 505, 506, 507, 508],
	}
	m.world_view._entities[100] = ed_mount
	bar.update_from_entity(ed_mount)
	_assert(bar._mount_contained_box.get_child_count() == 7, "7b: mount container must show 6 slots + 1 overflow badge")
	var mount_more: Control = bar._mount_contained_box.get_child(bar._mount_contained_box.get_child_count() - 1)
	mount_more.gui_input.emit(click_ev)
	_assert(bar.get_mount_contained_page_offset() == 6, "7b: clicking mount +N must advance page offset to 6")
	_assert(ws.sent_actions.is_empty(), "7b: clicking mount +N must not trigger dismount")
	# Click first slot on page 2 -> raw_idx=7 (item 507), sends take_mounted
	var mount_folded: Control = bar._mount_contained_box.get_child(0)
	mount_folded.gui_input.emit(click_ev)
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0].get("action", "")) == "take_mounted", "7b: folded mount slot must send take_mounted")
	_assert(int(ws.sent_actions[0].get("slot_index", -1)) == 7, "7b: folded mount slot must send raw_idx=7")

	# Clearing mount resets mount page offset to 0
	var ed_unmount: Dictionary = ed_mount.duplicate(true)
	ed_unmount["mounted_object_id"] = 0
	ed_unmount["mounted_contained_ids"] = []
	bar.update_from_entity(ed_unmount)
	_assert(bar.get_mount_contained_page_offset() == 0, "7b: unmounting must reset mount page offset to 0")
	m.free()
