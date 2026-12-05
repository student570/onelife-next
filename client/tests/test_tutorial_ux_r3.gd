extends SceneTree
## R3/R4 dedicated UX & regression test suite for HUD layout, Tab hint mutex, welcome message priority, hideGameUI, two-step restart, and rate-limit handling.

var _failed: int = 0
var _done: bool = false


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed += 1
		push_error("FAIL: " + msg)


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	ClientSettings.ensure_loaded()
	var saved_tut_done: int = ClientSettings.get_int("tutorialDone", 0)
	var saved_hide_ui: int = ClientSettings.get_int("hideGameUI", 0)
	var saved_tut_en: int = ClientSettings.get_int("tutorialEnabled", 1)

	_test_banner_layout_compact_and_widescreen()
	_test_mouse_passthrough_and_focus_none()
	_test_progress_parser_and_tutorial2_texts()
	_test_login_replay_credential_guard_preserves_key()
	_test_restart_and_completion_modal_and_esc()
	_test_login_badge_and_net_handler_sync()
	_test_r4_tab_hint_welcome_hide_ui_and_rate_limit()

	ClientSettings.set_value("tutorialEnabled", saved_tut_en, true)
	ClientSettings.set_value("hideGameUI", saved_hide_ui, true)
	ClientSettings.set_value("tutorialDone", saved_tut_done, true)
	if _failed > 0:
		print("TUTORIAL UX R3 TESTS FAILED: %d" % _failed)
		quit(1)
	else:
		print("TUTORIAL UX R3 TESTS PASSED")
		quit(0)
	return true


func _test_banner_layout_compact_and_widescreen() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	var banner: TutorialBanner = hud.tutorial_banner
	_assert(banner != null and banner._banner_card != null, "HudPanel must instantiate TutorialBanner with _banner_card")
	if banner == null or banner._banner_card == null:
		root.remove_child(hud)
		hud.free()
		return

	_assert(banner.z_index == 10, "TutorialBanner root z_index must be 10, got %d" % banner.z_index)
	_assert(banner._complete_modal != null and banner._complete_modal.z_index == 20, "Completion modal z_index must be 20")

	banner.adapt_to_viewport(Vector2(800.0, 600.0))
	_assert(is_equal_approx(banner._banner_card.offset_top, 108.0), "At 800x600, offset_top must be 108.0, got %s" % str(banner._banner_card.offset_top))

	banner.adapt_to_viewport(Vector2(1280.0, 720.0))
	_assert(is_equal_approx(banner._banner_card.offset_top, 108.0), "At 1280x720, offset_top must be 108.0, got %s" % str(banner._banner_card.offset_top))
	_assert(is_equal_approx(banner._banner_card.custom_minimum_size.x, 560.0), "At 1280x720, _banner_card width must be 560.0")

	banner.adapt_to_viewport(Vector2(1520.0, 900.0))
	_assert(is_equal_approx(banner._banner_card.offset_top, 108.0), "At 1520x900 (<1600), offset_top must remain 108.0, got %s" % str(banner._banner_card.offset_top))

	banner.adapt_to_viewport(Vector2(1600.0, 900.0))
	_assert(is_equal_approx(banner._banner_card.offset_top, 10.0), "At 1600x900 (>=1600), offset_top must be 10.0, got %s" % str(banner._banner_card.offset_top))

	banner.adapt_to_viewport(Vector2(1920.0, 1080.0))
	_assert(is_equal_approx(banner._banner_card.offset_top, 10.0), "At 1920x1080 (>=1600), offset_top must be 10.0, got %s" % str(banner._banner_card.offset_top))

	root.remove_child(hud)
	hud.free()


func _test_mouse_passthrough_and_focus_none() -> void:
	var banner: TutorialBanner = TutorialBanner.new()
	root.add_child(banner)

	_assert(banner.mouse_filter == Control.MOUSE_FILTER_IGNORE, "TutorialBanner root must ignore mouse")
	_assert(banner._banner_card.mouse_filter == Control.MOUSE_FILTER_IGNORE, "_banner_card must ignore mouse")
	_assert(banner._title_lbl.mouse_filter == Control.MOUSE_FILTER_IGNORE, "_title_lbl must ignore mouse")
	_assert(banner._body_lbl.mouse_filter == Control.MOUSE_FILTER_IGNORE, "_body_lbl must ignore mouse")
	_assert(banner._shortcut_lbl != null and banner._shortcut_lbl.mouse_filter == Control.MOUSE_FILTER_IGNORE, "_shortcut_lbl must ignore mouse")
	_assert(banner._complete_modal.mouse_filter == Control.MOUSE_FILTER_STOP, "_complete_modal must stop mouse")

	for child: Node in banner._banner_card.get_children():
		if child is Control:
			var ctrl: Control = child as Control
			_assert(ctrl.mouse_filter == Control.MOUSE_FILTER_IGNORE, "Banner card container child must ignore mouse")

	var btns: Array[Button] = [
		banner._enter_main_btn,
		banner._restart_btn,
		banner._exit_btn,
		banner._modal_enter_main_btn,
		banner._modal_next_tut_btn,
		banner._modal_stay_btn,
	]
	for btn: Button in btns:
		_assert(btn != null, "All banner & completion modal buttons must exist")
		if btn != null:
			_assert(btn.mouse_filter == Control.MOUSE_FILTER_STOP, "Button '%s' must have MOUSE_FILTER_STOP" % btn.text)
			_assert(btn.focus_mode == Control.FOCUS_NONE, "Button '%s' must have FOCUS_NONE" % btn.text)

	_assert("WASD" in banner._shortcut_lbl.text and "T 配方" in banner._shortcut_lbl.text, "Shortcut bar must display concise controls")

	root.remove_child(banner)
	banner.free()


func _test_progress_parser_and_tutorial2_texts() -> void:
	_assert(TutorialTexts.get_map_display_name("tutorial1") == "基础新手教程", "tutorial1 display name mismatch")
	_assert(TutorialTexts.get_map_display_name("tutorial2") == "进阶生存教程", "tutorial2 display name mismatch")

	_assert(TutorialTexts.get_step_progress_label("tutorial 1001", "tutorial1", false) == "第 1/21 步", "1001 must map to 第 1/21 步")
	_assert(TutorialTexts.get_step_progress_label("tutorial 1005", "tutorial1", false) == "第 1/21 步", "1005 must map to 第 1/21 步")
	_assert(TutorialTexts.get_step_progress_label("tutorial 601", "tutorial1", false) == "第 6/21 步", "601 must map to 第 6/21 步")
	_assert(TutorialTexts.get_step_progress_label("tutorial 1902", "tutorial1", false) == "第 19/21 步", "1902 must map to 第 19/21 步")
	_assert(TutorialTexts.get_step_progress_label("tutorial 22", "tutorial1", false) == "进阶练习", "22 must map to 进阶练习")
	_assert(TutorialTexts.get_step_progress_label("tutorial 2201", "tutorial1", false) == "进阶练习", "2201 must map to 进阶练习")
	_assert(TutorialTexts.get_step_progress_label("tutorial 2701", "tutorial1", false) == "进阶练习", "2701 must map to 进阶练习")
	_assert(TutorialTexts.get_step_progress_label("tutorial 1", "tutorial2", false) == "第 1/2 步", "tutorial2 step 1 must map to 第 1/2 步")
	_assert(TutorialTexts.get_step_progress_label("tutorial 2", "tutorial2", false) == "第 2/2 步", "tutorial2 step 2 must map to 第 2/2 步")
	_assert(TutorialTexts.get_step_progress_label("tutorial 21 done", "tutorial1", true) == "已通关", "Completed tutorial must map to 已通关")

	var t2_s1: String = TutorialTexts.get_step_text("tutorial 1", "tutorial2")
	var t2_s2: String = TutorialTexts.get_step_text("tutorial 2", "tutorial2")
	_assert("西" in t2_s1 and "东" not in t2_s1, "tutorial2 step 1 must guide west without tutorial1 east text")
	_assert("响尾蛇" in t2_s2 and "火炬" in t2_s2, "tutorial2 step 2 must mention rattlesnake and torch")


func _test_login_replay_credential_guard_preserves_key() -> void:
	var main: OneLifeMain = OneLifeMain.new()
	main.asset_loader = AssetBundleLoader.new()
	main.asset_loader.loaded = true
	main.ws_client = WSClient.new()
	root.add_child(main.ws_client)
	main.world_view = WorldView.new()
	main.world_view.asset_loader = main.asset_loader
	root.add_child(main.world_view)
	main.hud = HudPanel.new()
	main.hud.asset_loader = main.asset_loader
	root.add_child(main.hud)

	main._was_in_game = false
	main._last_login_url = "ws://stale.example:9000"
	main._last_login_identifier = "stale_user"
	main._last_login_key = "stale_key"
	main.hud.login_screen.url_edit.text = "http://invalid-scheme"
	main.hud.login_screen.id_edit.text = "new_user"
	main.hud.login_screen.key_edit.text = "keep_my_secret_123"
	main._on_replay_tutorial_requested(1)
	_assert(not main.hud.login_screen.login_btn.disabled, "Invalid URL on login screen must keep login_busy=false")
	_assert(main.hud.login_screen.key_edit.text == "keep_my_secret_123", "Invalid URL replay must NOT clear key_edit")
	_assert(main.hud.login_screen.status_lbl.get_theme_color("font_color") == UiTheme.COLOR_CRIMSON, "Invalid URL replay must show red error feedback")

	main.hud.login_screen.url_edit.text = "ws://127.0.0.1:8005"
	main.hud.login_screen.id_edit.text = ""
	main.hud.login_screen.key_edit.text = "keep_my_secret_456"
	main._on_replay_tutorial_requested(2)
	_assert(not main.hud.login_screen.login_btn.disabled, "Empty ID on login screen must keep login_busy=false")
	_assert(main.hud.login_screen.key_edit.text == "keep_my_secret_456", "Empty ID replay must NOT clear key_edit")
	_assert(main.hud.login_screen.status_lbl.get_theme_color("font_color") == UiTheme.COLOR_CRIMSON, "Empty ID replay must show red error feedback")

	main.hud.login_screen.url_edit.text = "ws://127.0.0.1:8005"
	main.hud.login_screen.id_edit.text = "fresh_player"
	main.hud.login_screen.key_edit.text = "fresh_key"
	main._on_replay_tutorial_requested(2)
	_assert(main._last_login_identifier == "fresh_player" and main._last_login_key == "fresh_key", "Login screen replay must use current form credentials instead of stale ones")
	_assert(main._tutorial_mode == 2, "Valid login screen replay(2) must set _tutorial_mode=2")
	_assert(main.hud.login_screen.status_lbl.text == "正在进入进阶教程...", "Mode 2 transition must show '正在进入进阶教程...', got '%s'" % main.hud.login_screen.status_lbl.text)

	main._on_replay_tutorial_requested(1, "正在重新开始新手教程...")
	_assert(main.hud.login_screen.status_lbl.text == "正在重新开始新手教程...", "Restart transition must show '正在重新开始新手教程...', got '%s'" % main.hud.login_screen.status_lbl.text)

	root.remove_child(main.hud)
	main.hud.free()
	root.remove_child(main.world_view)
	main.world_view.free()
	root.remove_child(main.ws_client)
	main.ws_client.free()
	main.free()


func _test_restart_and_completion_modal_and_esc() -> void:
	ClientSettings.set_value("hideGameUI", 0, false)
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_logged_in(55)
	hud.set_tutorial_mode(true, "tutorial1")
	var banner: TutorialBanner = hud.tutorial_banner

	var restart_hits: Array[int] = [0]
	var next_hits: Array[int] = [0]
	var enter_hits: Array[int] = [0]
	var _c1: int = banner.restart_tutorial_requested.connect(func() -> void: restart_hits[0] += 1)
	var _c2: int = banner.next_tutorial_requested.connect(func() -> void: next_hits[0] += 1)
	var _c3: int = banner.enter_main_world_requested.connect(func() -> void: enter_hits[0] += 1)

	# Two-step restart confirmation: 1st click arms, timeout resets, 2nd click emits
	banner._restart_btn.pressed.emit()
	_assert(restart_hits[0] == 0, "First click on restart button must NOT emit restart_tutorial_requested")
	_assert(banner._restart_btn.text == "确认重开？", "First click must change restart button text to '确认重开？'")
	banner._restart_confirm_until_ms = Time.get_ticks_msec() - 1
	banner._process(0.016)
	_assert(banner._restart_btn.text == "重新开始", "Expired restart confirmation must reset text to '重新开始'")
	banner._restart_btn.pressed.emit()
	_assert(restart_hits[0] == 0 and banner._restart_btn.text == "确认重开？", "Re-arming restart confirmation must show '确认重开？'")
	banner._restart_btn.pressed.emit()
	_assert(restart_hits[0] == 1, "Second click on restart button must emit restart_tutorial_requested")
	_assert(banner._restart_btn.text == "重新开始", "Second click must reset restart button text to '重新开始'")

	hud.apply_tutorial_state({"active": true, "map_name": "tutorial1", "step_tag": "tutorial 21 done", "completed": true, "message": ""})
	_assert(banner.is_completion_modal_open(), "First completed=true must open completion modal")
	_assert(banner._modal_enter_main_btn.visible and banner._modal_next_tut_btn.visible and banner._modal_stay_btn.visible, "tutorial1 completion modal must show all 3 action buttons")
	_assert(HudModalCoordinator.is_blocking_modal_open(hud), "Completion modal must register as blocking modal")
	_assert(hud._modal_backdrop.visible, "Modal backdrop must be visible when completion modal is open")

	var closed: bool = HudModalCoordinator.close_active_secondary_modal(hud)
	_assert(closed, "ESC coordinator must handle closing completion modal")
	_assert(not banner.is_completion_modal_open(), "Completion modal must be closed after ESC")
	_assert(not HudModalCoordinator.is_blocking_modal_open(hud), "HUD must no longer be blocked after closing completion modal")

	hud.apply_tutorial_state({"active": true, "map_name": "tutorial1", "step_tag": "tutorial 22", "completed": true, "message": ""})
	_assert(not banner.is_completion_modal_open(), "Subsequent completed=true updates must not re-pop completion modal")

	hud.set_tutorial_mode(true, "tutorial2")
	hud.apply_tutorial_state({"active": true, "map_name": "tutorial2", "step_tag": "tutorial 21 done", "completed": true, "message": ""})
	_assert(banner.is_completion_modal_open(), "tutorial2 first completion must open completion modal")
	_assert(not banner._modal_next_tut_btn.visible, "tutorial2 completion modal must hide next tutorial button")

	banner._modal_next_tut_btn.pressed.emit()
	_assert(next_hits[0] == 1 and not banner.is_completion_modal_open(), "Modal next button must emit next_tutorial_requested and close modal")
	banner._complete_modal.visible = true
	banner._modal_enter_main_btn.pressed.emit()
	_assert(enter_hits[0] == 1 and not banner.is_completion_modal_open(), "Modal enter main button must emit enter_main_world_requested and close modal")

	root.remove_child(hud)
	hud.free()


func _test_login_badge_and_net_handler_sync() -> void:
	var main: OneLifeMain = OneLifeMain.new()
	main.ws_client = WSClient.new()
	root.add_child(main.ws_client)
	main.world_view = WorldView.new()
	root.add_child(main.world_view)
	main.hud = HudPanel.new()
	root.add_child(main.hud)

	ClientSettings.set_value("tutorialDone", 0, false)
	main.hud.login_screen.refresh_tutorial_button()
	_assert(main.hud.login_screen.tutorial_btn.text == "新手教程（推荐）", "Undone login badge text mismatch")
	_assert(main.hud.login_screen.tutorial_btn.get_theme_color("font_color") == UiTheme.COLOR_GOLD, "Undone login badge must use gold highlight")

	ClientSettings.set_value("tutorialDone", 1, false)
	MainNetHandlers.on_auth_received(main, {"ok": true, "soul_id": "soul_r3"})
	_assert(main.hud.login_screen.tutorial_btn.text == "重玩新手教程（已完成）", "on_auth_received must refresh tutorial button to completed state")
	_assert(main.hud.login_screen.tutorial_btn.get_theme_color("font_color") == UiTheme.COLOR_MINT, "Completed login badge must use mint color")

	main._tutorial_mode = 2
	MainNetHandlers.on_death_return_to_login(main)
	_assert(main._tutorial_mode == 0, "on_death_return_to_login must reset _tutorial_mode=0")

	root.remove_child(main.hud)
	main.hud.free()
	root.remove_child(main.world_view)
	main.world_view.free()
	root.remove_child(main.ws_client)
	main.ws_client.free()
	main.free()


func _test_r4_tab_hint_welcome_hide_ui_and_rate_limit() -> void:
	ClientSettings.set_value("hideGameUI", 0, false)
	ClientSettings.set_value("tutorialEnabled", 1, false)
	var main: OneLifeMain = OneLifeMain.new()
	main.ws_client = WSClient.new()
	root.add_child(main.ws_client)
	main.world_view = WorldView.new()
	root.add_child(main.world_view)
	main.hud = HudPanel.new()
	root.add_child(main.hud)
	var sig_order: Array[String] = []
	var _ca: int = main.ws_client.auth_received.connect(func(m: Dictionary) -> void:
		sig_order.append("auth")
		MainNetHandlers.on_auth_received(main, m)
	)
	var _cd: int = main.ws_client.disconnected.connect(func(r: String) -> void:
		sig_order.append("disconnected")
		MainNetHandlers.on_disconnected(main, r)
	)

	# 1. Tab hint panel suppressed in tutorial mode
	main.hud.set_logged_in(80)
	main.hud.cycle_hint(1)
	_assert(main.hud._hint_panel.visible, "cycle_hint must show _hint_panel in main world")
	main.hud.set_tutorial_mode(true, "tutorial1")
	_assert(not main.hud._hint_panel.visible, "set_tutorial_mode(true) must hide _hint_panel")
	main.hud.cycle_hint(1)
	_assert(not main.hud._hint_panel.visible, "cycle_hint must keep _hint_panel hidden during tutorial")

	# 2. Non-empty server welcome message takes precedence over step_tag; empty message falls back to step text
	main.hud.apply_tutorial_state({"active": true, "map_name": "tutorial1", "step_tag": "tutorial 1001", "completed": false, "message": "欢迎来到专属新手教程！"})
	_assert(main.hud.tutorial_banner.get_display_text() == "欢迎来到专属新手教程！", "Non-empty server welcome message must take priority over step_tag")
	main.hud.apply_tutorial_state({"active": true, "map_name": "tutorial1", "step_tag": "tutorial 7", "completed": false, "message": ""})
	_assert("尖石" in main.hud.tutorial_banner.get_display_text(), "Empty server message must fall back to local step text")

	# 3. hideGameUI=1 keeps tutorial_banner hidden on set_tutorial_mode(true)
	ClientSettings.set_value("hideGameUI", 1, false)
	main.hud.set_tutorial_mode(true, "tutorial1")
	_assert(not main.hud.tutorial_banner.visible, "hideGameUI=1 must keep tutorial_banner hidden on set_tutorial_mode(true)")
	ClientSettings.set_value("hideGameUI", 0, false)

	# 4. auth_result(ok=false, server_busy): auth_received fires before disconnected, friendly text without prefix, red color, _tutorial_mode=0
	main._tutorial_mode = 1
	main._was_in_game = false
	main.ws_client._state = WSClient.State.AUTHENTICATING
	var busy_pkt: MsgPack.EncodeResult = MsgPack.encode({
		"t": "auth_result",
		"ok": false,
		"error_code": "server_busy",
		"message": "当前新手教程人数较多，请稍后再试",
	})
	_assert(busy_pkt.ok, "server_busy auth_result packet must encode")
	main.ws_client._handle_inbound_packet(busy_pkt.bytes)
	_assert(sig_order.size() >= 2 and sig_order[0] == "disconnected" and sig_order[1] == "auth", "disconnect must precede auth_received on auth rejection (P1-6), got %s" % str(sig_order))
	_assert(main._tutorial_mode == 0, "Disconnect to login after server_busy must reset _tutorial_mode=0")
	_assert(main.hud.login_screen.status_lbl.text == "当前新手教程人数较多，请稍后再试", "server_busy must omit '鉴权失败: ' prefix, got '%s'" % main.hud.login_screen.status_lbl.text)
	_assert(main.hud.login_screen.status_lbl.get_theme_color("font_color") == UiTheme.COLOR_CRIMSON, "server_busy message must still render in crimson error color")

	root.remove_child(main.hud)
	main.hud.free()
	root.remove_child(main.world_view)
	main.world_view.free()
	root.remove_child(main.ws_client)
	main.ws_client.free()
	main.free()
