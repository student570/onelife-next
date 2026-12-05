extends SceneTree
## Phase B3 & Fix-3 regression suite for tutorial texts, banner, login/settings entries, WSClient, and session transitions.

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

	_test_catalog_all_55_tutorial_stones_covered()
	_test_login_screen_tutorial_button_and_signal()
	_test_settings_page_replay_tutorial_button_and_status()
	_test_tutorial_banner_steps_completion_and_signals()
	_test_ws_client_tutorial_state_and_auth_done_sync()
	_test_auth_login_single_encode_and_disconnect_reset()
	_test_hud_banner_visibility_reset_death_and_map_name()
	_test_main_session_switch_reconnect_and_tutorial2()

	ClientSettings.set_value("hideGameUI", saved_hide_ui, true)
	ClientSettings.set_value("tutorialDone", saved_tut_done, true)
	if _failed > 0:
		print("TUTORIAL CLIENT TESTS FAILED: %d" % _failed)
		quit(1)
	else:
		print("TUTORIAL CLIENT TESTS PASSED")
		quit(0)
	return true


func _test_catalog_all_55_tutorial_stones_covered() -> void:
	var catalog_path: String = ProjectSettings.globalize_path("res://../dist/assets/client_catalog.msgpack")
	_assert(FileAccess.file_exists(catalog_path), "client_catalog.msgpack must exist at %s" % catalog_path)
	if not FileAccess.file_exists(catalog_path):
		return
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(catalog_path)
	var dec: MsgPack.DecodeResult = MsgPack.decode(raw, MsgPack.DEFAULT_MAX_DEPTH, AssetCatalogParser.ASSET_BUNDLE_MAX_NODES)
	_assert(dec.ok and dec.value is Dictionary, "client_catalog.msgpack must decode cleanly")
	if not dec.ok or not (dec.value is Dictionary):
		return
	var root_d: Dictionary = dec.value
	var base_v: Variant = root_d.get("base_objects", {})
	_assert(base_v is Dictionary, "base_objects must be a Dictionary")
	if not (base_v is Dictionary):
		return
	var base_objs: Dictionary = base_v
	var stone_count: int = 0
	var torch_done_checked: bool = false
	for key_v: Variant in base_objs.keys():
		var ov: Variant = base_objs[key_v]
		if not (ov is Dictionary):
			continue
		var odef: Dictionary = ov
		var tags_v: Variant = odef.get("tags", null)
		if not (tags_v is Dictionary):
			continue
		var tags_d: Dictionary = tags_v
		var base_name: String = str(tags_d.get("base_name", ""))
		if base_name == "Tutorial Stone":
			stone_count += 1
			var tag: String = TutorialTexts.extract_tutorial_tag(odef)
			_assert(tag != "", "Tutorial Stone #%s must yield non-empty tutorial tag" % str(key_v))
			_assert(
				TutorialTexts.STEP_TEXTS.has(tag.to_lower()),
				"TutorialTexts.STEP_TEXTS must explicitly cover tag '%s' (#%s)" % [tag, str(key_v)]
			)
			var txt: String = TutorialTexts.get_step_text(tag)
			_assert(txt.length() >= 8, "Tutorial text for '%s' must be non-empty Chinese guidance" % tag)
		elif int(key_v) == 1416:
			torch_done_checked = true
			var t_tag: String = TutorialTexts.extract_tutorial_tag(odef)
			_assert(t_tag == "tutorial 21 done", "#1416 Burning Tutorial Torch tag must be 'tutorial 21 done', got '%s'" % t_tag)
			_assert(TutorialTexts.STEP_TEXTS.has("tutorial 21 done"), "STEP_TEXTS must cover 'tutorial 21 done'")

	_assert(stone_count == 55, "Expected 55 Tutorial Stones in client_catalog.msgpack, found %d" % stone_count)
	_assert(torch_done_checked, "#1416 Burning Tutorial Torch must exist in client_catalog.msgpack")
	_assert(
		TutorialTexts.get_step_text("tutorial 999999") == TutorialTexts.DEFAULT_FALLBACK_TEXT,
		"Unknown tutorial tag must return graceful fallback text"
	)


func _test_login_screen_tutorial_button_and_signal() -> void:
	ClientSettings.set_value("tutorialDone", 0, false)
	var ls: LoginScreen = LoginScreen.new()
	root.add_child(ls)
	_assert(ls.tutorial_btn != null, "LoginScreen must expose tutorial_btn")
	if ls.tutorial_btn != null:
		ls.refresh_tutorial_button()
		_assert(ls.tutorial_btn.text == "新手教程（推荐）", "Undone tutorial button must show '新手教程（推荐）', got '%s'" % ls.tutorial_btn.text)
		ClientSettings.set_value("tutorialDone", 1, false)
		ls.refresh_tutorial_button()
		_assert(ls.tutorial_btn.text == "重玩新手教程（已完成）", "Done tutorial button must show '重玩新手教程（已完成）', got '%s'" % ls.tutorial_btn.text)

		var captured: Array = []
		var _ce: int = ls.tutorial_requested.connect(func(u: String, i: String, k: String) -> void:
			captured.append([u, i, k])
		)
		ls.url_edit.text = "ws://127.0.0.1:8005"
		ls.id_edit.text = "tut_tester@example.com"
		ls.key_edit.text = "secret_k"
		ls.tutorial_btn.pressed.emit()
		_assert(captured.size() == 1, "Pressing tutorial_btn must emit tutorial_requested once")
		if captured.size() == 1:
			var args: Array = captured[0]
			_assert(args[0] == "ws://127.0.0.1:8005" and args[1] == "tut_tester@example.com" and args[2] == "secret_k", "tutorial_requested must carry current endpoint/id/key")

	root.remove_child(ls)
	ls.free()


func _test_settings_page_replay_tutorial_button_and_status() -> void:
	var sp: SettingsPage = SettingsPage.new()
	root.add_child(sp)
	_assert(sp._tut_status_lbl != null, "SettingsPage must have _tut_status_lbl")
	_assert(sp._replay_tut_btn != null, "SettingsPage must have _replay_tut_btn")
	_assert(sp._replay_tut2_btn != null, "SettingsPage must have _replay_tut2_btn")

	ClientSettings.set_value("tutorialDone", 0, false)
	sp.open_panel(true)
	if sp._tut_status_lbl != null:
		_assert("未完成" in sp._tut_status_lbl.text, "SettingsPage status must show 未完成 when tutorialDone=0")

	ClientSettings.set_value("tutorialDone", 1, false)
	sp.open_panel(true)
	if sp._tut_status_lbl != null:
		_assert("已完成" in sp._tut_status_lbl.text, "SettingsPage status must show 已完成 when tutorialDone=1")

	var replay_modes: Array[int] = []
	var _ce: int = sp.replay_tutorial_requested.connect(func(m: int) -> void:
		replay_modes.append(m)
	)
	if sp._replay_tut_btn != null:
		sp._replay_tut_btn.pressed.emit()
	_assert(replay_modes.size() == 1 and replay_modes[0] == 1, "Pressing replay tutorial 1 must emit mode=1")
	_assert(not sp.visible, "SettingsPage must close after clicking replay tutorial 1")

	sp.open_panel(true)
	if sp._replay_tut2_btn != null:
		sp._replay_tut2_btn.pressed.emit()
	_assert(replay_modes.size() == 2 and replay_modes[1] == 2, "Pressing replay tutorial 2 must emit mode=2")
	_assert(not sp.visible, "SettingsPage must close after clicking replay tutorial 2")

	root.remove_child(sp)
	sp.free()


func _test_tutorial_banner_steps_completion_and_signals() -> void:
	ClientSettings.set_value("tutorialDone", 0, true)
	var banner: TutorialBanner = TutorialBanner.new()
	root.add_child(banner)

	banner.set_tutorial_active(true, "tutorial1")
	_assert(banner.visible and banner.is_tutorial_active(), "TutorialBanner must be visible when active")
	_assert(not banner._enter_main_btn.visible, "Enter main world button must stay hidden before completion")

	banner.apply_tutorial_state("tutorial 7", false, "")
	_assert("尖石" in banner.get_display_text(), "Step 'tutorial 7' must display Sharp Stone guidance")
	_assert(not banner.is_tutorial_completed(), "Step 'tutorial 7' must not mark tutorial completed")

	banner.apply_tutorial_state("tutorial 21 done", true, "")
	_assert(banner.is_tutorial_completed(), "Completed tutorial state must set completed=true")
	_assert(banner._enter_main_btn.visible, "Enter main world button must appear on completion")
	_assert(ClientSettings.get_int("tutorialDone", 0) == 1, "Completion must persist ClientSettings tutorialDone=1")

	var exit_hits: Array[int] = [0]
	var enter_hits: Array[int] = [0]
	var _ce1: int = banner.exit_tutorial_requested.connect(func() -> void: exit_hits[0] += 1)
	var _ce2: int = banner.enter_main_world_requested.connect(func() -> void: enter_hits[0] += 1)
	banner._exit_btn.pressed.emit()
	banner._enter_main_btn.pressed.emit()
	_assert(exit_hits[0] == 1, "Exit button must emit exit_tutorial_requested")
	_assert(enter_hits[0] == 1, "Enter main world button must emit enter_main_world_requested")

	banner.set_tutorial_active(false)
	_assert(not banner.visible and not banner.is_tutorial_active(), "Deactivating banner must hide it")

	root.remove_child(banner)
	banner.free()


func _test_ws_client_tutorial_state_and_auth_done_sync() -> void:
	ClientSettings.set_value("tutorialDone", 0, true)
	var ws: WSClient = WSClient.new()
	root.add_child(ws)

	ws._state = WSClient.State.AUTHENTICATING
	var auth_pkt: MsgPack.EncodeResult = MsgPack.encode({
		"t": "auth_result",
		"ok": true,
		"role": "player",
		"soul_id": "soul_1",
		"error_code": "",
		"message": "",
		"tutorial_done": true,
	})
	_assert(auth_pkt.ok, "auth_result test packet must encode")
	ws._handle_inbound_packet(auth_pkt.bytes)
	_assert(ws.last_tutorial_done, "WSClient must record last_tutorial_done=true")
	_assert(ClientSettings.get_int("tutorialDone", 0) == 1, "WSClient auth_result tutorial_done=true must sync ClientSettings")

	ws._state = WSClient.State.READY
	var received: Array = []
	var _ce: int = ws.tutorial_state_received.connect(func(m: Dictionary) -> void:
		received.append(m)
	)
	var ts_pkt: MsgPack.EncodeResult = MsgPack.encode({
		"t": GeneratedProtocol.TAG_TUTORIAL_STATE,
		"active": true,
		"map_name": "tutorial1",
		"step_tag": "tutorial 15",
		"completed": false,
		"message": "",
	})
	_assert(ts_pkt.ok, "tutorial_state test packet must encode")
	ws._handle_inbound_packet(ts_pkt.bytes)
	_assert(received.size() == 1, "WSClient must emit tutorial_state_received once")
	if received.size() == 1:
		var msg_d: Dictionary = received[0]
		_assert(str(msg_d.get("step_tag", "")) == "tutorial 15", "tutorial_state_received must preserve step_tag")

	root.remove_child(ws)
	ws.free()


func _test_auth_login_single_encode_and_disconnect_reset() -> void:
	var enc0: MsgPack.EncodeResult = WSPacketCodec.encode_auth_login("p1", "k1", 437, 0)
	_assert(enc0.ok, "encode_auth_login(mode=0) must succeed")
	var dec0: MsgPack.DecodeResult = MsgPack.decode(enc0.bytes)
	_assert(dec0.ok and dec0.value is Dictionary, "decoded auth_login(0) must be Dictionary")
	if dec0.ok and dec0.value is Dictionary:
		var d0: Dictionary = dec0.value
		_assert(not d0.has("tutorial_mode"), "auth_login(mode=0) must omit tutorial_mode")

	var enc2: MsgPack.EncodeResult = WSPacketCodec.encode_auth_login("p1", "k1", 437, 2)
	_assert(enc2.ok, "encode_auth_login(mode=2) must succeed")
	var dec2: MsgPack.DecodeResult = MsgPack.decode(enc2.bytes)
	_assert(dec2.ok and dec2.value is Dictionary, "decoded auth_login(2) must be Dictionary")
	if dec2.ok and dec2.value is Dictionary:
		var d2: Dictionary = dec2.value
		_assert(int(d2.get("tutorial_mode", 0)) == 2, "auth_login(mode=2) must encode tutorial_mode=2")

	var ws: WSClient = WSClient.new()
	root.add_child(ws)
	ws.set_next_tutorial_mode(2)
	_assert(ws._next_tutorial_mode == 2, "set_next_tutorial_mode(2) must store 2")
	ws.disconnect_from_server("user_disconnect")
	_assert(ws._next_tutorial_mode == 0, "disconnect_from_server must clear sticky _next_tutorial_mode")
	root.remove_child(ws)
	ws.free()


func _test_hud_banner_visibility_reset_death_and_map_name() -> void:
	ClientSettings.set_value("hideGameUI", 0, false)
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_logged_in(10)
	hud.set_tutorial_mode(true, "tutorial1")
	_assert(hud.tutorial_banner.visible, "Banner must be visible in tutorial mode")

	hud.apply_tutorial_state({"active": true, "map_name": "tutorial2", "step_tag": "tutorial 7", "completed": false, "message": ""})
	_assert(hud.tutorial_banner._map_name == "tutorial2", "apply_tutorial_state must sync map_name to tutorial_banner")
	_assert("进阶生存教程" in hud.tutorial_banner._title_lbl.text, "Banner title must include Chinese map name for tutorial2")

	ClientSettings.set_value("hideGameUI", 1, false)
	hud.apply_settings_visibility()
	_assert(not hud.tutorial_banner.visible, "hideGameUI=1 must hide tutorial_banner")
	ClientSettings.set_value("hideGameUI", 0, false)
	hud.apply_settings_visibility()
	_assert(hud.tutorial_banner.visible, "hideGameUI=0 must restore active tutorial_banner")

	hud.show_death_modal({"age_years": 20, "death_reason": "hunger", "character_name": "Test"})
	_assert(not hud.tutorial_banner.visible and not hud.tutorial_banner.is_tutorial_active(), "show_death_modal must deactivate tutorial_banner")

	hud.death_modal.reset()
	hud.set_logged_in(11)
	hud.set_tutorial_mode(true, "tutorial1")
	hud.reset_session_panels()
	_assert(not hud.tutorial_banner.visible and not hud.tutorial_banner.is_tutorial_active(), "reset_session_panels must deactivate tutorial_banner")

	root.remove_child(hud)
	hud.free()


func _test_main_session_switch_reconnect_and_tutorial2() -> void:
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
	var _ce_dc: int = main.ws_client.disconnected.connect(main._on_disconnected)

	# 1. Replay tutorial 2 from main world clears world/HUD silently and passes mode=2
	main._last_login_url = "ws://127.0.0.1:8005"
	main._last_login_identifier = "tester"
	main._last_login_key = "k"
	main._was_in_game = true
	main.world_view.local_entity_id = 42
	main.hud.set_logged_in(42)
	main.ws_client._state = WSClient.State.READY
	main._on_replay_tutorial_requested(2)
	_assert(not main._was_in_game, "Replay tutorial must clear _was_in_game")
	_assert(main._session_needs_hud_reset, "Replay tutorial must set _session_needs_hud_reset")
	_assert(main.world_view.local_entity_id == 0, "Replay tutorial must clear world_view")
	_assert(main._tutorial_mode == 2, "Replay tutorial 2 must set _tutorial_mode=2")
	_assert(main.ws_client._tutorial_mode == 2, "Replay tutorial 2 must pass mode=2 to WSClient")
	_assert(main.hud.login_screen.login_btn.disabled, "Replay tutorial must lock login busy state")
	_assert("已手动断开连接" not in main.hud.login_screen.status_lbl.text, "Replay tutorial must not flash manual disconnect error")

	# 2. Unexpected disconnect in tutorial hides banner; reconnect preserves tutorial_mode=2
	main._was_in_game = true
	main.hud.set_logged_in(77)
	main.hud.set_tutorial_mode(true, "tutorial2")
	MainNetHandlers.on_disconnected(main, "1006:network_drop")
	_assert(not main.hud.tutorial_banner.visible, "Unexpected disconnect must hide tutorial_banner")
	MainNetHandlers.on_reconnect_requested(main)
	_assert(main._tutorial_mode == 2 and main.ws_client._tutorial_mode == 2, "Reconnect during tutorial must preserve tutorial_mode=2")
	MainNetHandlers.on_reconnect_return_to_login(main)
	_assert(main._tutorial_mode == 0, "on_reconnect_return_to_login must reset _tutorial_mode=0")

	# 3. Enter main world after tutorial completion switches silently with busy state and no red error
	main._last_login_url = "ws://127.0.0.1:8005"
	main._last_login_identifier = "tester"
	main._last_login_key = "k"
	main._tutorial_mode = 1
	main._was_in_game = true
	main.hud.set_logged_in(88)
	main.hud.set_tutorial_mode(true, "tutorial1")
	main.ws_client._state = WSClient.State.READY
	main._on_enter_main_world_requested()
	_assert(main._tutorial_mode == 0 and main.ws_client._tutorial_mode == 0, "Enter main world must reset tutorial_mode=0")
	_assert(not main.hud.tutorial_banner.is_tutorial_active(), "Enter main world must deactivate tutorial_banner")
	_assert(main.hud.login_screen.login_btn.disabled, "Enter main world must set login busy")
	_assert(main.hud.login_screen.status_lbl.text == "正在进入正式世界...", "Enter main world must show non-error progress text, got '%s'" % main.hud.login_screen.status_lbl.text)
	_assert(main.hud.login_screen.status_lbl.get_theme_color("font_color") != UiTheme.COLOR_CRIMSON, "Enter main world feedback must not be red")

	# 4. Manual disconnect resets _tutorial_mode and sticky _next_tutorial_mode
	main._tutorial_mode = 2
	main.ws_client.set_next_tutorial_mode(2)
	MainNetHandlers.on_disconnect_requested(main)
	_assert(main._tutorial_mode == 0 and main.ws_client._next_tutorial_mode == 0, "on_disconnect_requested must clear tutorial mode flags")

	root.remove_child(main.hud)
	main.hud.free()
	root.remove_child(main.world_view)
	main.world_view.free()
	root.remove_child(main.ws_client)
	main.ws_client.free()
	main.free()
