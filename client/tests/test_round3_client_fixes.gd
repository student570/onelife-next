extends SceneTree
## Round 3 client review fixes regression tests (all 4 P1/P2 items).

var _failed: bool = false
var _done: bool = false


class MockWS:
	extends WSClient

	var sent_actions: Array[Dictionary] = []
	var sent_chats: Array[String] = []

	func is_connected_ready() -> bool:
		return true

	func send_tile_action(action: String, x: int, y: int, slot_index: int = -1) -> bool:
		sent_actions.append({"action": action, "x": x, "y": y, "slot_index": slot_index})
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
	_test_1_rejected_move_age_tick_floor_match()
	_test_2_social_invite_single_active_overwrite_and_clear()
	_test_3_hide_game_ui_chat_unread_and_empty_submit()
	_test_4_text_focus_wheel_vs_click_buttons()
	ClientSettings.set_value("hideGameUI", 0, false)
	if _failed:
		quit(1)
		return true
	print("ROUND3_CLIENT_FIXES_OK")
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
	m._was_in_game = true
	m.hud.set_welcome({"player_entity_id": 100, "role": "player", "lineage_eve_id": 1})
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


func _make_mouse_btn(btn: MouseButton, pressed: bool = true, pos: Vector2 = Vector2(200, 200)) -> InputEventMouseButton:
	var ev: InputEventMouseButton = InputEventMouseButton.new()
	ev.pressed = pressed
	ev.button_index = btn
	ev.position = pos
	return ev


func _test_1_rejected_move_age_tick_floor_match() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]

	# 1a. Direct floor-age comparison check
	var prev_d: Dictionary = {"age": 20.0, "held_object_id": 0}
	var tick_d: Dictionary = {"age": 20.04, "held_object_id": 0}
	var birthday_d: Dictionary = {"age": 21.01, "held_object_id": 0}
	_assert(MainNetHandlers._is_same_non_pos_state(tick_d, prev_d), "1a: fractional age tick within same integer year must match")
	_assert(not MainNetHandlers._is_same_non_pos_state(birthday_d, prev_d), "1a: crossing integer age year must not match")

	# 1b. End-to-end rejected_move pushback during real tick age advance
	m._predicted_tile = Vector2i(1, 0)
	m._has_predicted_tile = true
	m._in_flight_steps = [Vector2i(1, 0)]
	m._click_path_queue = [Vector2i(2, 0), Vector2i(3, 0)]
	m.world_view.set_local_visual_target(Vector2i(1, 0))
	var reject_delta: Dictionary = {
		"entities": [{
			"entity_id": 100,
			"x": 0.0,
			"y": 0.0,
			"age": 20.05,
			"held_object_id": 0,
			"held_player_id": 0,
			"mounted_object_id": 0,
		}]
	}
	MainNetHandlers.on_entity_delta(m, reject_delta)
	_assert(m._in_flight_steps.is_empty(), "1b: rejected_move with fractional age tick must clear _in_flight_steps")
	_assert(m._click_path_queue.is_empty(), "1b: rejected_move with fractional age tick must clear _click_path_queue")
	_assert(m._predicted_tile == Vector2i(0, 0), "1b: rejected_move must snap _predicted_tile back to authority tile")
	_assert(m.world_view._local_visual_queue.is_empty(), "1b: rejected_move must clear local visual target queue")

	# 1c. Genuine non-position change (e.g., picked up item) must not trigger false reject pushback
	m._predicted_tile = Vector2i(1, 0)
	m._has_predicted_tile = true
	m._in_flight_steps = [Vector2i(1, 0)]
	m._click_path_queue = [Vector2i(2, 0)]
	var pickup_delta: Dictionary = {
		"entities": [{
			"entity_id": 100,
			"x": 0.0,
			"y": 0.0,
			"age": 20.08,
			"held_object_id": 31,
			"held_player_id": 0,
			"mounted_object_id": 0,
		}]
	}
	MainNetHandlers.on_entity_delta(m, pickup_delta)
	_assert(not m._in_flight_steps.is_empty(), "1c: non-position state change must not falsely clear in-flight steps")
	_assert(m._click_path_queue.size() == 1, "1c: non-position state change must not falsely clear click path")
	m.free()


func _test_2_social_invite_single_active_overwrite_and_clear() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	var sp: SocialPanel = m.hud.social_panel

	# 2a. First invite activates banner with empty queue
	sp.show_invite({"from_entity_id": 10, "from_label": "Alice", "bond_type": "lover", "expires_in_sec": 30.0})
	_assert(sp.is_invite_banner_visible(), "2a: first invite must show banner")
	_assert(sp.get_invite_queue_size() == 0, "2a: queue must remain empty")
	_assert(sp._invite_from_id == 10 and sp._invite_from == "Alice", "2a: active invite must be Alice")

	# 2b. Second invite overwrites active invite directly (never enqueues)
	sp.show_invite({"from_entity_id": 11, "from_label": "Bob", "bond_type": "bro", "expires_in_sec": 25.0})
	_assert(sp.is_invite_banner_visible(), "2b: second invite must keep banner visible")
	_assert(sp.get_invite_queue_size() == 0, "2b: second invite must not enqueue into _invite_queue")
	_assert(sp._invite_from_id == 11 and sp._invite_from == "Bob" and sp._invite_type == "bro", "2b: second invite must overwrite active invite")
	_assert(sp._invite_lbl.text.contains("Bob") and not sp._invite_lbl.text.contains("Alice") and not sp._invite_lbl.text.contains("(+"), "2b: banner label must show only Bob without queue suffix")

	# 2c. update_social with clear_invite=true closes banner and wipes any stale queue entry
	sp._invite_queue.append({"from_entity_id": 99, "from_label": "Ghost", "bond_type": "family", "expires_in_sec": 30.0})
	sp.update_social({"clear_invite": true, "bonds": []})
	_assert(not sp.is_invite_banner_visible(), "2c: clear_invite must hide invite banner")
	_assert(not sp._invite_active, "2c: clear_invite must clear _invite_active")
	_assert(sp.get_invite_queue_size() == 0, "2c: clear_invite must clear _invite_queue without popping ghost invite")
	_assert(sp._invite_from_id == 0, "2c: clear_invite must reset _invite_from_id")

	# 2d. update_social with should_close_invite (e.g. awaiting ack + status_message) also closes cleanly
	sp.show_invite({"from_entity_id": 12, "from_label": "Charlie", "bond_type": "bestie", "expires_in_sec": 20.0})
	sp._invite_queue.append({"from_entity_id": 98, "from_label": "Ghost2", "bond_type": "lover", "expires_in_sec": 20.0})
	sp._awaiting_invite_ack = true
	sp.update_social({"status_message": "结缘成功", "bonds": []})
	_assert(not sp.is_invite_banner_visible() and not sp._invite_active, "2d: should_close_invite must close banner")
	_assert(sp.get_invite_queue_size() == 0, "2d: should_close_invite must wipe _invite_queue")
	m.free()


func _test_3_hide_game_ui_chat_unread_and_empty_submit() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	ClientSettings.set_value("hideGameUI", 1, false)
	m.hud.apply_settings_visibility()

	# 3a. Accumulate unread messages while hidden under hideGameUI=1
	m.hud.chat_panel.append_chat({"speaker_name": "Alice", "text": "hi 1", "is_system": false})
	m.hud.chat_panel.append_chat({"speaker_name": "Bob", "text": "hi 2", "is_system": false})
	_assert(m.hud.chat_panel.get_unread_count() == 2, "3a: unread count must accumulate while chat hidden")

	# 3b. open_chat_input under hideGameUI=1 must call set_panel_visible(true) and clear unread count
	MainInputController.open_chat_input(m, "")
	_assert(m.hud.chat_panel.visible and m.hud._chat_open, "3b: open_chat_input must open chat panel under hideGameUI=1")
	_assert(m.hud.chat_panel.get_unread_count() == 0, "3b: open_chat_input under hideGameUI=1 must clear _unread_count")
	_assert(m.hud.chat_panel._input.has_focus(), "3b: chat input must be focused")

	# 3c. Empty submit under hideGameUI=1 must close chat panel and clear _chat_open
	m.hud.chat_panel._on_text_submitted("")
	_assert(not m.hud.chat_panel.visible and not m.hud._chat_open, "3c: empty submit under hideGameUI=1 must close chat and clear _chat_open")
	_assert(not m.hud.chat_panel._input.has_focus(), "3c: empty submit must release focus")

	# Whitespace-only submit also closes cleanly
	MainInputController.open_chat_input(m, "")
	m.hud.chat_panel._on_text_submitted("   ")
	_assert(not m.hud.chat_panel.visible and not m.hud._chat_open, "3c: whitespace submit under hideGameUI=1 must close chat and clear _chat_open")

	# Restoring hideGameUI=0 must not pop up stale chat panel
	ClientSettings.set_value("hideGameUI", 0, false)
	m.hud.apply_settings_visibility()
	_assert(not m.hud.chat_panel.visible, "3c: restoring HUD must not reopen chat after empty submit")

	# 3d. Under hideGameUI=0, empty submit releases focus without hiding chat panel
	MainInputController.open_chat_input(m, "")
	_assert(m.hud.chat_panel.visible and m.hud._chat_open, "3d: chat should be open under hideGameUI=0")
	m.hud.chat_panel._on_text_submitted("")
	_assert(m.hud.chat_panel.visible and m.hud._chat_open, "3d: empty submit under hideGameUI=0 must keep chat panel visible")
	_assert(not m.hud.chat_panel._input.has_focus(), "3d: empty submit under hideGameUI=0 must still release focus")
	m.free()


func _test_4_text_focus_wheel_vs_click_buttons() -> void:
	var env: Dictionary = _make_mock_main()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]
	ClientSettings.set_value("hideGameUI", 1, false)
	m.hud.apply_settings_visibility()

	# 4a. Mouse wheel events while LineEdit focused must NOT blur, close chat, or zoom world
	MainInputController.open_chat_input(m, "")
	_assert(m.hud.chat_panel._input.has_focus() and m.hud.chat_panel.visible, "4a: chat input must start focused and visible")
	var init_zoom: float = m.world_view._target_zoom
	var wheel_btns: Array[MouseButton] = [
		MOUSE_BUTTON_WHEEL_UP,
		MOUSE_BUTTON_WHEEL_DOWN,
		MOUSE_BUTTON_WHEEL_LEFT,
		MOUSE_BUTTON_WHEEL_RIGHT,
	]
	for wbtn: MouseButton in wheel_btns:
		m._unhandled_input(_make_mouse_btn(wbtn, true))
		_assert(m.hud.chat_panel._input.has_focus(), "4a: wheel button %d must not blur text input" % int(wbtn))
		_assert(m.hud.chat_panel.visible and m.hud._chat_open, "4a: wheel button %d must not close chat under hideGameUI=1" % int(wbtn))
		_assert(is_equal_approx(m.world_view._target_zoom, init_zoom), "4a: wheel button %d must not penetrate to world zoom" % int(wbtn))

	# 4b. Real mouse click buttons (LEFT / RIGHT / MIDDLE) must blur, hide chat under hideGameUI=1, and not penetrate to world
	m.world_view._tiles[Vector2i(0, 0)] = {"object_id": 50}
	var click_btns: Array[MouseButton] = [
		MOUSE_BUTTON_LEFT,
		MOUSE_BUTTON_RIGHT,
		MOUSE_BUTTON_MIDDLE,
	]
	for cbtn: MouseButton in click_btns:
		MainInputController.open_chat_input(m, "")
		_assert(m.hud.chat_panel._input.has_focus() and m.hud.chat_panel.visible, "4b: chat input must be focused before click %d" % int(cbtn))
		m._unhandled_input(_make_mouse_btn(cbtn, true, Vector2(0, 0)))
		_assert(not m.hud.chat_panel._input.has_focus(), "4b: click button %d must release focus" % int(cbtn))
		_assert(not m.hud.chat_panel.visible and not m.hud._chat_open, "4b: click button %d must hide chat and clear _chat_open under hideGameUI=1" % int(cbtn))
		_assert(ws.sent_actions.is_empty() and m._click_path_queue.is_empty(), "4b: blur click %d must not penetrate to world action" % int(cbtn))
	m.free()
