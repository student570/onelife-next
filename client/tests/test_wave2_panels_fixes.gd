extends SceneTree
## Wave 2 regression test suite for UI panels state machines, copy, and interactions.

var _failed: bool = false
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return false
	_done = true
	call_deferred("_run_all_tests")
	return false


func _run_all_tests() -> void:
	_test_update_modal_and_manager_empty_plan()
	_test_compass_minimap_bounds()
	_test_chat_panel_adapt_to_viewport()
	_test_settings_page_viewport_and_labels()
	_test_social_panel_invite_state_machine()
	_test_admin_panel_focus_and_style()
	_test_hud_stats_binder_temp_color_reset()
	_test_login_and_keybinds_copy()
	if _failed:
		quit(1)
		return
	print("WAVE2_PANELS_FIXES_OK")
	quit(0)


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _collect_texts(node: Node, out: Array[String]) -> void:
	if node is Label:
		var lbl: Label = node as Label
		out.append(lbl.text)
	elif node is BaseButton:
		var btn: BaseButton = node as BaseButton
		if btn is Button:
			var b: Button = btn as Button
			out.append(b.text)
	for ch: Node in node.get_children():
		_collect_texts(ch, out)


func _test_update_modal_and_manager_empty_plan() -> void:
	var um: UpdateManager = UpdateManager.new()
	root.add_child(um)

	var failed_msgs: Array[String] = []
	var completed_flags: Array[bool] = []
	var _ce: int = um.update_failed.connect(func(msg: String) -> void: failed_msgs.append(msg))
	_ce = um.update_completed.connect(func(needs_restart: bool) -> void: completed_flags.append(needs_restart))

	# Empty / invalid plans must emit update_failed("无效的更新计划") and NEVER update_completed
	um.start_incremental_update({})
	um.start_incremental_update({"forced": true})
	um.start_incremental_update({"latest_version": "0.5.0"})
	um.start_incremental_update({"delta_files": []})
	um.start_incremental_update({"latest_version": "   ", "delta_files": []})

	_assert(completed_flags.is_empty(), "Invalid/empty update plans must never emit update_completed")
	_assert(failed_msgs.size() == 5, "All 5 invalid plans must emit update_failed, got %d" % failed_msgs.size())
	for m: String in failed_msgs:
		_assert(m == "无效的更新计划", "Expected '无效的更新计划', got: " + m)
	um.free()

	# UpdateModal fallback state machine & card style
	var modal: UpdateModal = UpdateModal.new()
	root.add_child(modal)

	var panel_sb: StyleBox = modal._panel.get_theme_stylebox("panel")
	_assert(panel_sb is StyleBoxFlat and (panel_sb as StyleBoxFlat).shadow_size > 0, "UpdateModal must use UiTheme.make_card_style()")

	var counts: Dictionary = {"confirmed": 0, "retry": 0, "settings": 0}
	_ce = modal.update_confirmed.connect(func(_p: Dictionary) -> void: counts["confirmed"] = int(counts["confirmed"]) + 1)
	_ce = modal.retry_check_requested.connect(func() -> void: counts["retry"] = int(counts["retry"]) + 1)
	_ce = modal.open_settings_requested.connect(func() -> void: counts["settings"] = int(counts["settings"]) + 1)

	modal.show_outdated_fallback("客户端版本过低")
	_assert(modal._primary_btn.disabled, "Checking state should disable primary button")
	modal.set_error("HTTP 500")
	_assert(not modal._primary_btn.disabled, "Error state must re-enable primary button")
	_assert(modal._primary_btn.text == "重新检查更新", "Fallback error primary button must read 重新检查更新, got: " + modal._primary_btn.text)
	_assert(modal._settings_btn != null and modal._settings_btn.visible, "Forced check failure must show 打开设置 button")
	_assert(modal._settings_btn.text == "打开设置", "Settings button must read 打开设置")

	modal._primary_btn.pressed.emit()
	_assert(int(counts["retry"]) == 1, "Clicking primary button on empty plan must emit retry_check_requested")
	_assert(int(counts["confirmed"]) == 0, "Clicking primary button on empty plan must not emit update_confirmed")

	modal._settings_btn.pressed.emit()
	_assert(int(counts["settings"]) == 1, "Clicking 打开设置 must emit open_settings_requested")
	modal.free()


func _test_compass_minimap_bounds() -> void:
	var cw: CompassWidget = CompassWidget.new()
	root.add_child(cw)

	_assert(cw._minimap_popup.grow_vertical == Control.GROW_DIRECTION_BEGIN, "Minimap popup must set GROW_DIRECTION_BEGIN")
	_assert(cw._minimap_canvas.custom_minimum_size == Vector2(220.0, 88.0), "Minimap canvas min size must be (220, 88)")
	_assert(cw._minimap_canvas.size_flags_vertical == Control.SIZE_EXPAND_FILL, "Minimap canvas must set SIZE_EXPAND_FILL")

	cw.toggle_minimap()
	for vp: Vector2 in [Vector2(1024.0, 600.0), Vector2(1280.0, 720.0)]:
		cw.adapt_to_viewport(vp)
		var popup: PanelContainer = cw._minimap_popup
		var min_sz: Vector2 = popup.get_combined_minimum_size()
		var alloc_h: float = popup.offset_bottom - popup.offset_top
		_assert(popup.offset_bottom == -178.0, "Minimap offset_bottom must stay -178.0 at %s" % str(vp))
		_assert(popup.offset_bottom <= cw.offset_top, "Minimap must stay strictly above CompassWidget at %s" % str(vp))
		var effective_h: float = maxf(alloc_h, min_sz.y)
		var effective_top: float = vp.y + popup.offset_bottom - effective_h
		_assert(effective_top >= 0.0, "Minimap upward growth must remain inside viewport at %s (top=%.1f)" % [str(vp), effective_top])
	cw.free()


func _test_chat_panel_adapt_to_viewport() -> void:
	var cp: ChatPanel = ChatPanel.new()
	root.add_child(cp)

	cp.adapt_to_viewport(Vector2(1024.0, 600.0))
	_assert(absf(cp.offset_bottom - (-176.0)) < 0.01, "Narrow 1024x600 ChatPanel offset_bottom must be -176.0")
	_assert(absf(cp.offset_top - (-356.0)) < 0.01, "Narrow 1024x600 ChatPanel offset_top must be -356.0")
	_assert(absf(cp.offset_right - 360.0) < 0.01, "Narrow 1024x600 ChatPanel offset_right must be 360.0")

	cp.adapt_to_viewport(Vector2(900.0, 600.0))
	_assert(absf(cp.offset_right - 324.0) < 0.01, "Narrow 900x600 ChatPanel offset_right must be 324.0")

	cp.adapt_to_viewport(Vector2(1280.0, 720.0))
	_assert(absf(cp.offset_left - 12.0) < 0.01, "Wide ChatPanel offset_left must be 12.0")
	_assert(absf(cp.offset_right - 400.0) < 0.01, "Wide ChatPanel offset_right must be 400.0")
	_assert(absf(cp.offset_top - (-308.0)) < 0.01, "Wide ChatPanel offset_top must be -308.0")
	_assert(absf(cp.offset_bottom - (-108.0)) < 0.01, "Wide ChatPanel offset_bottom must be -108.0")
	cp.free()


func _test_settings_page_viewport_and_labels() -> void:
	var sp: SettingsPage = SettingsPage.new()
	root.add_child(sp)

	sp.adapt_to_viewport(Vector2(480.0, 400.0))
	_assert(sp.custom_minimum_size.x <= 448.0 + 0.01, "SettingsPage width must clamp to vp.x - 32")
	_assert(sp.custom_minimum_size.y <= 368.0 + 0.01, "SettingsPage height must clamp to vp.y - 32")

	sp.adapt_to_viewport(Vector2(1280.0, 720.0))
	_assert(absf(sp.custom_minimum_size.x - 520.0) < 0.01, "SettingsPage wide width must restore to 520")
	_assert(absf(sp.custom_minimum_size.y - 490.0) < 0.01, "SettingsPage wide height must restore to 490")

	var texts: Array[String] = []
	_collect_texts(sp, texts)
	var forbidden_keys: Array[String] = [
		"countingOnVsync",
		"eKeyForRightClick",
		"soundEffectsOff",
		"targetFrameRate",
		"musicOff",
		"showMouseOverHighlights",
		"tutorialEnabled",
		"noChat",
		"hideGameUI",
		"updateManifestUrl",
		"(fullscreen)",
		"(borderless)",
	]
	for t: String in texts:
		for fk: String in forbidden_keys:
			_assert(not t.contains(fk), "SettingsPage label leaked internal key '%s': %s" % [fk, t])
	sp.free()


func _test_social_panel_invite_state_machine() -> void:
	var sp: SocialPanel = SocialPanel.new()
	root.add_child(sp)

	var card_sb: StyleBox = sp._panel.get_theme_stylebox("panel")
	_assert(card_sb is StyleBoxFlat and (card_sb as StyleBoxFlat).shadow_size > 0, "SocialPanel must use UiTheme.make_card_style()")

	var cmds: Array[String] = []
	var _ce: int = sp.social_cmd_requested.connect(func(op: String, _bt: String, _t: String) -> void: cmds.append(op))

	sp.show_invite({"from_entity_id": 10, "from_label": "Alice", "bond_type": "lover", "expires_in_sec": 25.0})
	_assert(sp.is_invite_banner_visible(), "Invite banner must be visible")
	_assert(not sp._awaiting_invite_ack, "Fresh invite must have _awaiting_invite_ack = false")
	_assert(absf(sp._invite_ack_elapsed) < 0.001, "Fresh invite must have _invite_ack_elapsed == 0.0")
	_assert(not sp._accept_btn.disabled and not sp._decline_btn.disabled, "Fresh invite must enable accept/decline buttons")

	# Clicking accept disables buttons and waits for server response
	sp._accept_btn.pressed.emit()
	_assert(cmds == ["accept"], "Accept click must emit accept command")
	_assert(sp._awaiting_invite_ack, "Accept click must set _awaiting_invite_ack = true")
	_assert(sp._accept_btn.disabled and sp._decline_btn.disabled, "Accept click must disable buttons while awaiting ack")
	_assert(sp.is_invite_banner_visible(), "Invite banner must stay open while awaiting ack")

	# 5.0s ack timeout fallback: <5.0s keeps waiting, >=5.0s resets ack and re-enables buttons
	sp._process(2.5)
	_assert(sp._awaiting_invite_ack and absf(sp._invite_ack_elapsed - 2.5) < 0.01, "Elapsed ack timer must accumulate in _process")
	_assert(sp._accept_btn.disabled and sp._decline_btn.disabled, "Buttons must stay disabled before 5.0s timeout")
	sp._process(2.6)
	_assert(not sp._awaiting_invite_ack, "Exceeding 5.0s ack timeout must reset _awaiting_invite_ack")
	_assert(absf(sp._invite_ack_elapsed) < 0.001, "Timeout fallback must zero _invite_ack_elapsed")
	_assert(not sp._accept_btn.disabled and not sp._decline_btn.disabled, "Timeout fallback must re-enable accept/decline buttons")
	_assert(sp.is_invite_banner_visible(), "Invite banner must remain visible after ack timeout if invite has not expired")

	# Server rejection resets ack flag, zeroes elapsed timer, and re-enables buttons
	sp._decline_btn.pressed.emit()
	sp._process(1.5)
	_assert(sp._awaiting_invite_ack and absf(sp._invite_ack_elapsed - 1.5) < 0.01, "Decline ack wait must accumulate _invite_ack_elapsed")
	sp.update_social({"status_message": "目标已离线", "bonds": []})
	_assert(not sp._awaiting_invite_ack, "Server rejection status must clear _awaiting_invite_ack")
	_assert(absf(sp._invite_ack_elapsed) < 0.001, "SocialUpdate must zero _invite_ack_elapsed")
	_assert(not sp._accept_btn.disabled and not sp._decline_btn.disabled, "Server rejection must re-enable buttons")

	# Simulate stale ack flag & elapsed timer before new invite activation (e.g. after disconnect)
	sp._awaiting_invite_ack = true
	sp._invite_ack_elapsed = 3.2
	sp._accept_btn.disabled = true
	sp.show_invite({"from_entity_id": 10, "from_label": "Alice", "bond_type": "lover", "expires_in_sec": 20.0})
	_assert(not sp._awaiting_invite_ack, "_activate_invite must reset _awaiting_invite_ack")
	_assert(absf(sp._invite_ack_elapsed) < 0.001, "_activate_invite must zero _invite_ack_elapsed")
	_assert(not sp._accept_btn.disabled and not sp._decline_btn.disabled, "_activate_invite must re-enable buttons")

	# Accepting then receiving clear_invite must close banner (not swallow it)
	sp._accept_btn.pressed.emit()
	sp._process(1.0)
	sp.update_social({"clear_invite": true, "status_message": "结缘成功", "bonds": []})
	_assert(not sp._awaiting_invite_ack, "clear_invite must reset _awaiting_invite_ack")
	_assert(absf(sp._invite_ack_elapsed) < 0.001, "clear_invite must zero _invite_ack_elapsed")
	_assert(not sp.is_invite_banner_visible(), "clear_invite must close invite banner")

	# reset() must also zero _invite_ack_elapsed
	sp.show_invite({"from_entity_id": 12, "from_label": "Bob", "bond_type": "bro", "expires_in_sec": 20.0})
	sp._accept_btn.pressed.emit()
	sp._process(2.0)
	sp.reset()
	_assert(not sp._awaiting_invite_ack and absf(sp._invite_ack_elapsed) < 0.001, "reset() must clear _awaiting_invite_ack and _invite_ack_elapsed")
	sp.free()


func _test_admin_panel_focus_and_style() -> void:
	var ap: AdminPanel = AdminPanel.new()
	root.add_child(ap)

	var card_sb: StyleBox = ap.get_theme_stylebox("panel")
	_assert(card_sb is StyleBoxFlat and (card_sb as StyleBoxFlat).shadow_size > 0, "AdminPanel must use UiTheme.make_card_style()")

	var emitted: Array[String] = []
	var _ce: int = ap.admin_cmd_requested.connect(func(c: String) -> void: emitted.append(c))

	ap.set_admin_enabled(true)
	ap.set_panel_visible(true)
	ap._input.release_focus()
	ap._on_submit("/ban griefer")
	_assert(ap._input.text == "/ban griefer", "Dangerous command prompt must retain text in input")
	_assert(ap._input.has_focus(), "Dangerous command prompt must call _input.grab_focus()")
	_assert(emitted.is_empty(), "First /ban submit must not emit command")

	# Tab/newline/fullwidth-slash bypass prevention for dangerous commands
	_assert(ap._is_dangerous_cmd("/ban\tAlice"), "_is_dangerous_cmd must detect /ban with tab separator")
	_assert(ap._is_dangerous_cmd("/kick\tAlice"), "_is_dangerous_cmd must detect /kick with tab separator")
	_assert(ap._is_dangerous_cmd("/ban\nAlice"), "_is_dangerous_cmd must detect /ban with newline separator")
	_assert(ap._is_dangerous_cmd("／ban\tAlice"), "_is_dangerous_cmd must detect fullwidth slash /ban with tab")
	_assert(ap._is_dangerous_cmd("／kick\nBob"), "_is_dangerous_cmd must detect fullwidth slash /kick with newline")

	ap._on_submit("/ban\tAlice")
	_assert(emitted.is_empty(), "First /ban\\tAlice must require double confirmation and not emit")
	_assert(ap._input.text == "/ban Alice", "/ban\\tAlice must normalize to '/ban Alice' in input")
	ap._on_submit("/ban\tAlice")
	_assert(emitted == ["/ban Alice"], "Second /ban\\tAlice must confirm and emit normalized '/ban Alice'")

	emitted.clear()
	ap._on_submit("／kick\tBob")
	_assert(emitted.is_empty(), "First fullwidth ／kick\\tBob must require double confirmation")
	_assert(ap._input.text == "/kick Bob", "Fullwidth ／kick\\tBob must normalize to '/kick Bob'")
	ap._on_submit("/kick Bob")
	_assert(emitted == ["/kick Bob"], "Second submit must confirm and emit '/kick Bob'")
	ap.free()


func _test_hud_stats_binder_temp_color_reset() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 50, "role": "player"})
	hud.update_stats({"temperature": 0.10, "food": 10, "max_food": 20})
	_assert(hud._temp_lbl.get_theme_color("font_color").is_equal_approx(UiTheme.COLOR_FROST), "Cold temp must set frost color")
	hud.reset_session_panels()
	_assert(hud._temp_lbl.get_theme_color("font_color").is_equal_approx(UiTheme.COLOR_CREAM), "reset_session must restore _temp_lbl font_color to COLOR_CREAM")
	hud.free()


func _test_login_and_keybinds_copy() -> void:
	var ls: LoginScreen = LoginScreen.new()
	root.add_child(ls)
	var ls_texts: Array[String] = []
	_collect_texts(ls, ls_texts)
	_assert(ls_texts.has("游戏设置"), "LoginScreen must have '游戏设置' button")
	_assert(not ls_texts.has("游戏设置 (Settings)"), "LoginScreen must not have '游戏设置 (Settings)'")
	ls.free()

	var angry_count: int = 0
	var keys_list: Array[String] = []
	var i_am_desc: String = ""
	for group: Dictionary in KeybindsModal.SHORTCUT_GROUPS:
		var raw_items: Variant = group.get("items", [])
		if raw_items is Array:
			var items: Array = raw_items
			for pair_v: Variant in items:
				if pair_v is Array:
					var pair: Array = pair_v
					if pair.size() >= 2:
						var k: String = str(pair[0])
						var d: String = str(pair[1])
						keys_list.append(k)
						if k == "I AM <名>":
							i_am_desc = d
					for s_v: Variant in pair:
						angry_count += str(s_v).count("/angry")
	_assert(angry_count == 1, "KeybindsModal must mention /angry exactly once, got %d" % angry_count)
	_assert(
		keys_list.has("/invite <lover|bestie|bro|family> [名]  /accept  /decline"),
		"KeybindsModal must list updated /invite command signature"
	)
	_assert(keys_list.has("/find  /soul"), "KeybindsModal must list '/find  /soul' without misleading <名>")
	_assert(not keys_list.has("/find <名>  /soul"), "KeybindsModal must remove misleading '/find <名>  /soul'")
	_assert(
		keys_list.has("/prop <info|trust|untrust|release>  /trust <名>  /untrust <名>"),
		"KeybindsModal must include /prop territory commands"
	)
	_assert(
		i_am_desc.contains("夏娃") and i_am_desc.contains("14") and i_am_desc.contains("18"),
		"KeybindsModal I AM description must mention Eve age 14 and age 18 awakened soul: " + i_am_desc
	)
