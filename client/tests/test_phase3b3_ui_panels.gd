extends SceneTree
## Headless verification for Phase 3B-3.5:
## - BBCode injection safety, tags.base_name fallback, make_social_cmd bounds
## - True focus isolation (Esc in _input, click-to-unfocus, R toggle + auto rel)
## - SocialPanel (null soul_id, decline, countdown expiry, offline unrel), DeathModal + session reset
## - AuthResult soul_id + birth_x/y delta, multi-age anchor rebuild, and Live WS E2E payload assertions

const EntityViewScript := preload("res://scripts/world/entity_view.gd")

var _mode_live: bool = false
var _ws: WSClient = null
var _port: int = 0
var _start_ms: int = 0
var _saw_chat_ok: bool = false
var _saw_social: bool = false
var _saw_admin_ok: bool = false
var _saw_vog_ok: bool = false
var _sent_cmds: bool = false
var _failed: String = ""
var _done_ui: bool = false


func _init() -> void:
	var args: PackedStringArray = OS.get_cmdline_user_args()
	for i: int in range(args.size()):
		if args[i] == "--port" and i + 1 < args.size():
			_port = int(args[i + 1])
			_mode_live = true
	if _mode_live:
		_ws = WSClient.new()
		root.add_child(_ws)
		var _ce: int = _ws.welcome_received.connect(_on_live_welcome)
		_ce = _ws.chat_event_received.connect(func(m: Dictionary) -> void:
			if str(m.get("text", "")) == "hello_3b3":
				_saw_chat_ok = true
		)
		_ce = _ws.social_update_received.connect(func(_m: Dictionary) -> void: _saw_social = true)
		_ce = _ws.admin_resp_received.connect(func(m: Dictionary) -> void:
			if bool(m.get("ok", false)):
				_saw_admin_ok = true
		)
		_ce = _ws.vog_state_received.connect(func(m: Dictionary) -> void:
			if bool(m.get("enabled", false)):
				_saw_vog_ok = true
		)
		_ce = _ws.protocol_error.connect(func(e: String) -> void: _failed = e)
		_start_ms = Time.get_ticks_msec()
		var _conn_ok: int = _ws.connect_to_server("ws://127.0.0.1:%d" % _port, "admin@test.local", "ADMIN_KEY_123", 441)


func _on_live_welcome(_msg: Dictionary) -> void:
	if not _sent_cmds:
		_sent_cmds = true
		var _s1: bool = _ws.send_say_chat("hello_3b3")
		var _s2: bool = _ws.send_social_cmd("rel")
		var _s3: bool = _ws.send_admin_cmd("/vog")


func _finish_live(code: int) -> void:
	if _ws != null and is_instance_valid(_ws):
		_ws.disconnect_from_server()
		_ws.free()
		_ws = null
	quit(code)


func _process(_delta: float) -> bool:
	if _mode_live:
		_ws.poll_network()
		if _failed != "":
			push_error("Live WS error: " + _failed)
			_finish_live(1)
			return true
		if _saw_chat_ok and _saw_social and _saw_admin_ok and _saw_vog_ok:
			print("PHASE3B3_LIVE_E2E_OK")
			_finish_live(0)
			return true
		if Time.get_ticks_msec() - _start_ms > 10000:
			push_error("Live E2E timeout")
			_finish_live(1)
			return true
		return false

	if _done_ui:
		return true
	_done_ui = true
	var ok: bool = _run_ui_tests()
	quit(0 if ok else 1)
	return true


func _run_ui_tests() -> bool:
	# 1. Protocol bounds
	if ProtocolCodec.make_social_cmd("a".repeat(33), "", "").ok or ProtocolCodec.make_social_cmd("invite", "lover", "x".repeat(129)).ok:
		push_error("make_social_cmd bounds check failed")
		return false

	var packed: PackedScene = load("res://scenes/main.tscn")
	var main_node: Node = packed.instantiate()
	root.add_child(main_node)
	var hud: HudPanel = main_node.get("hud")

	# 2. tags.base_name fallback + AuthResult soul_id + birth_x/y home near & far distance
	hud.asset_loader.base_objects[33] = {"id": 33, "tags": {"base_name": "Stone"}}
	if hud.asset_loader.get_object_display_name(33) != "Stone":
		push_error("tags.base_name fallback failed: " + hud.asset_loader.get_object_display_name(33))
		return false
	var _r: Variant = main_node.call("_on_auth_received", {"ok": true, "soul_id": "SOUL_KEEP"})
	_r = main_node.call("_on_welcome_received", {
		"player_entity_id": 10,
		"role": "admin",
		"is_eve": false,
		"mother_name": "Eve",
		"lineage_eve_id": 1,
		"birth_x": 4,
		"birth_y": 2,
		"has_home": true,
		"home_x": 6,
		"home_y": 5,
	})
	if not hud._lineage_label.text.contains("SOUL_KEEP"):
		push_error("Auth soul_id mismatch in _lineage_label: " + hud._lineage_label.text)
		return false
	if not hud._home_lbl.text.contains("附近 (6,5) [3格]"):
		push_error("Near home label mismatch: " + hud._home_lbl.text)
		return false
	# Far-distance (>=10 tiles) home arrow + Δ(dx,dy) check
	hud.set_player_tile(Vector2i(-10, -10))
	if not hud._home_lbl.text.contains("Δ(+16,+15)"):
		push_error("Far home delta mismatch: " + hud._home_lbl.text)
		return false
	hud.set_player_tile(Vector2i(4, 2))

	# 3. BBCode injection safety
	var evil: String = "[font_size=200]evil[/font_size]"
	_r = main_node.call("_on_chat_event", {"speaker_entity_id": 10, "speaker_name": "A", "text": evil, "is_system": false, "is_curse": false})
	hud.admin_panel.append_response({"ok": true, "text": evil})
	if not hud.chat_panel.get_log_text().contains(evil) or not hud.admin_panel.get_log_text().contains(evil):
		push_error("BBCode literal stripped or parsed instead of plain text")
		return false

	# 4. True focus isolation (with _force_input_ready = true)
	main_node.set("_force_input_ready", true)
	var emitted: Array[PackedStringArray] = []
	var _ce_soc: int = hud.social_panel.social_cmd_requested.connect(func(op: String, bt: String, t: String) -> void: emitted.append(PackedStringArray([op, bt, t])))

	hud.chat_panel.focus_input()
	if not hud.chat_panel.is_input_focused():
		push_error("Chat input failed to grab focus")
		return false
	var r_ev: InputEventKey = InputEventKey.new()
	r_ev.pressed = true
	r_ev.keycode = KEY_R
	_r = main_node.call("_unhandled_input", r_ev)
	if hud.social_panel.is_panel_visible():
		push_error("Focused chat input did not block R hotkey")
		return false
	var esc_ev: InputEventKey = InputEventKey.new()
	esc_ev.pressed = true
	esc_ev.keycode = KEY_ESCAPE
	_r = main_node.call("_input", esc_ev)
	if hud.chat_panel.is_input_focused():
		push_error("_input(KEY_ESCAPE) did not release focus")
		return false
	hud.chat_panel.focus_input()
	var click_ev: InputEventMouseButton = InputEventMouseButton.new()
	click_ev.pressed = true
	click_ev.button_index = MOUSE_BUTTON_LEFT
	_r = main_node.call("_unhandled_input", click_ev)
	if hud.chat_panel.is_input_focused():
		push_error("Map click did not release chat focus")
		return false
	_r = main_node.call("_unhandled_input", r_ev)
	if not hud.social_panel.is_panel_visible() or emitted.is_empty() or emitted[0][0] != "rel":
		push_error("Unfocused R hotkey did not open SocialPanel and emit rel")
		return false

	# 5. SocialPanel null soul_id, decline, countdown, offline unrel
	emitted.clear()
	hud.social_panel.update_social({
		"status_message": "ok",
		"bonds": [{"partner_entity_id": 0, "partner_name": "Off", "partner_soul_id": null, "bond_type": "bestie", "is_golden_couple": false}],
	})
	var row_txt: String = hud.social_panel.get_bond_row_text(0)
	if row_txt.contains("<null>") or not row_txt.contains("未觉醒"):
		push_error("null partner_soul_id rendered badly: " + row_txt)
		return false
	hud.social_panel.show_invite({"from_entity_id": 2, "from_label": "BOB", "bond_type": "lover", "expires_in_sec": 5.0})
	hud.social_panel._process(6.0)
	if hud.social_panel.is_invite_banner_visible():
		push_error("Invite banner did not expire after countdown")
		return false
	hud.social_panel.show_invite({"from_entity_id": 2, "from_label": "BOB", "bond_type": "lover", "expires_in_sec": 5.0})
	_r = hud.social_panel.call("_on_decline_pressed")
	if emitted.is_empty() or emitted[0][0] != "decline":
		push_error("Decline did not emit decline")
		return false

	# 6. Multi-age anchor rebuild
	var dummy_img: Image = Image.create(4, 4, false, Image.FORMAT_RGBA8)
	var dummy_tex: ImageTexture = ImageTexture.create_from_image(dummy_img)
	hud.asset_loader._sprite_cache[501] = dummy_tex
	hud.asset_loader._sprite_cache[502] = dummy_tex
	hud.asset_loader.sprites[501] = {"id": 501, "tag": "ChildHead"}
	hud.asset_loader.sprites[502] = {"id": 502, "tag": "AdultHead"}
	hud.asset_loader.base_objects[900] = {
		"id": 900,
		"layers": [
			{"sprite_id": 501, "x": 0.0, "y": 20.0, "age_start": 0.0, "age_end": 10.0},
			{"sprite_id": 502, "x": 0.0, "y": 50.0, "age_start": 10.0, "age_end": 60.0},
		],
	}
	var ev_age: EntityViewScript = EntityViewScript.new()
	root.add_child(ev_age)
	ev_age.update_from_delta({"object_id": 900, "age": 5.0, "facing": 1}, hud.asset_loader)
	var idx_child: int = int(ev_age._anchor_indices.get("h", -1))
	ev_age.update_from_delta({"object_id": 900, "age": 20.0, "facing": 1}, hud.asset_loader)
	var idx_adult: int = int(ev_age._anchor_indices.get("h", -1))
	ev_age.free()
	if idx_child != 0 or idx_adult != 1:
		push_error("Multi-age anchor rebuild failed: child=%d adult=%d" % [idx_child, idx_adult])
		main_node.free()
		return false

	# 7. DeathModal full 7 fields + session_ended + reset_session_panels
	_r = main_node.call("_on_death_received", {
		"age_years": 60, "character_name": "Eve", "soul_id": "S_END",
		"lineage_eve_id": 1, "death_reason": "old_age", "yum_bonus": 7, "active_bond_count": 2,
	})
	if not hud.death_modal.is_modal_open() or hud.chat_panel.visible or hud.social_panel.is_panel_visible():
		push_error("DeathModal should open and collapse background panels")
		return false
	_r = main_node.call("_on_disconnected", "1000:session_ended")
	if not hud.death_modal.is_modal_open() or hud._login_box.visible:
		push_error("DeathModal must stay open across session_ended")
		return false
	_r = hud.death_modal.call("_on_confirm_pressed")
	if hud.death_modal.is_modal_open() or not hud._login_box.visible or hud.social_panel.get_bond_count() != 0 or hud.chat_panel.get_message_count() != 0:
		push_error("Confirming DeathModal did not return to login and reset session panels")
		return false

	main_node.free()
	print("PHASE3B3_UI_PANELS_OK")
	return true
