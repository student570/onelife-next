extends SceneTree
## Regression tests for OneLife-Next client UI panels, hotkeys, update modal, and command routing fixes.

var _fail_count: int = 0
var _done: bool = false


class SpyWSClient:
	extends WSClient
	var sent_chats: Array[String] = []
	var sent_admin_cmds: Array[String] = []
	var sent_actions: Array[Dictionary] = []

	func is_connected_ready() -> bool:
		return true

	func send_say_chat(text: String) -> bool:
		sent_chats.append(text)
		return true

	func send_admin_cmd(raw_command: String) -> bool:
		sent_admin_cmds.append(raw_command)
		return true

	func send_tile_action(action: String, x: int, y: int, slot_index: int = -1) -> bool:
		sent_actions.append({"action": action, "x": x, "y": y, "slot_index": slot_index})
		return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_fail_count += 1
		printerr("ASSERTION FAILED: " + msg)


func _make_key_event(keycode: Key) -> InputEventKey:
	var kev: InputEventKey = InputEventKey.new()
	kev.keycode = keycode
	kev.pressed = true
	kev.echo = false
	return kev


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true

	var m: OneLifeMain = OneLifeMain.new()
	root.add_child(m)
	var old_ws: WSClient = m.ws_client
	var spy: SpyWSClient = SpyWSClient.new()
	m.add_child(spy)
	m.ws_client = spy
	if is_instance_valid(old_ws) and m.hud.admin_panel.admin_cmd_requested.is_connected(old_ws.send_admin_cmd):
		m.hud.admin_panel.admin_cmd_requested.disconnect(old_ws.send_admin_cmd)
	var _ce_adm: int = m.hud.admin_panel.admin_cmd_requested.connect(spy.send_admin_cmd)
	m._force_input_ready = true
	m._is_admin = true
	m.hud.admin_panel.set_admin_enabled(true)
	m.hud.set_logged_in(101)

	# --- Fix 1: Update check no-update must emit update_not_needed (never forced update_available), and failure writes back to SettingsPage ---
	var avail_count: Array[int] = [0]
	var not_needed_count: Array[int] = [0]
	var _ce: int = m.update_manager.update_available.connect(func(_p: Dictionary) -> void: avail_count[0] = avail_count[0] + 1)
	_ce = m.update_manager.update_not_needed.connect(func() -> void: not_needed_count[0] = not_needed_count[0] + 1)

	m.hud.open_settings_modal()
	m.hud.settings_page.set_update_check_status("正在检查更新...")
	_assert(m.hud.settings_page._hint_lbl.text == "正在检查更新...", "Fix 1: set_update_check_status must update SettingsPage hint label")

	var local_ver: String = UpdateManager.get_local_client_version()
	var same_manifest: Dictionary = {
		"client_version": local_ver,
		"min_compatible_version": "0.1.0",
		"engine_version": UpdateManager.DEFAULT_ENGINE_VERSION,
		"platforms": {},
		"assets": [],
		"changelog": [],
	}
	var body_bytes: PackedByteArray = JSON.stringify(same_manifest).to_utf8_buffer()
	m.update_manager._mode = "manifest"
	m.update_manager._busy = true
	m.update_manager._force_prompt = true
	m.update_manager._on_request_completed(HTTPRequest.RESULT_SUCCESS, 200, PackedStringArray(), body_bytes)
	_assert(avail_count[0] == 0, "Fix 1: has_update == false must NOT emit update_available even when force_prompt == true")
	_assert(not_needed_count[0] == 1, "Fix 1: has_update == false must emit update_not_needed")
	_assert(not m.hud.update_modal.is_modal_open(), "Fix 1: has_update == false must NOT open UpdateModal")
	_assert(m.hud.settings_page._hint_lbl.text == "当前已是最新版本", "Fix 1: update_not_needed must update SettingsPage status to latest version")

	m.hud.settings_page.set_update_check_status("正在检查更新...")
	m.update_manager.update_check_failed.emit("未配置更新清单地址")
	_assert(m.hud.settings_page._hint_lbl.text.contains("未配置更新清单地址"), "Fix 1: update_check_failed when modal closed must write error to SettingsPage")

	m.hud.settings_page.close_panel(true)

	# --- Fix 2: Hard-blocking modals block T/R/H/F1/Space/V/E/Q/F; KEY_R & KEY_F1 mark input handled ---
	var test_keys: Array[Key] = [KEY_T, KEY_R, KEY_H, KEY_F1, KEY_SPACE, KEY_V, KEY_E, KEY_Q, KEY_F]

	# 2a. ReconnectModal open
	m.hud.show_reconnect_modal("网络断开", true)
	spy.sent_actions.clear()
	spy.sent_admin_cmds.clear()
	for kc: Key in test_keys:
		m._unhandled_input(_make_key_event(kc))
	_assert(
		not m.hud.recipe_panel.visible and not m.hud.social_panel.is_panel_visible()
		and not m.hud.keybinds_modal.visible and not m.hud.admin_panel.visible,
		"Fix 2: ReconnectModal open must block T/R/H/F1 panel penetration"
	)
	_assert(spy.sent_actions.is_empty() and spy.sent_admin_cmds.is_empty(), "Fix 2: ReconnectModal open must block E/Q/F/V gameplay actions")
	m.hud.reconnect_modal.reset()

	# 2b. UpdateModal open
	m.hud.update_modal.show_update_plan({
		"current_version": "0.4.0",
		"latest_version": "0.4.1",
		"forced": true,
		"delta_file_count": 1,
		"skipped_file_count": 0,
		"total_download_bytes": 128,
		"changelog": ["test"],
	})
	spy.sent_actions.clear()
	spy.sent_admin_cmds.clear()
	for kc: Key in test_keys:
		m._unhandled_input(_make_key_event(kc))
	_assert(
		not m.hud.recipe_panel.visible and not m.hud.social_panel.is_panel_visible()
		and not m.hud.keybinds_modal.visible and not m.hud.admin_panel.visible,
		"Fix 2: UpdateModal open must block T/R/H/F1 panel penetration"
	)
	_assert(spy.sent_actions.is_empty() and spy.sent_admin_cmds.is_empty(), "Fix 2: UpdateModal open must block gameplay actions")
	m.hud.update_modal.visible = false

	# 2c. LoginScreen visible
	m.hud.login_screen.visible = true
	spy.sent_actions.clear()
	spy.sent_admin_cmds.clear()
	for kc: Key in test_keys:
		m._unhandled_input(_make_key_event(kc))
	_assert(
		not m.hud.recipe_panel.visible and not m.hud.social_panel.is_panel_visible()
		and not m.hud.keybinds_modal.visible and not m.hud.admin_panel.visible,
		"Fix 2: LoginScreen visible must block T/R/H/F1 panel penetration"
	)
	m.hud.login_screen.visible = false

	# 2d. KEY_R and KEY_F1 open panels when no modal is open
	m._unhandled_input(_make_key_event(KEY_R))
	_assert(m.hud.social_panel.is_panel_visible(), "Fix 2: KEY_R must open social panel when no modal is open")
	m.hud.social_panel.set_panel_visible(false)
	m._unhandled_input(_make_key_event(KEY_F1))
	_assert(m.hud.admin_panel.visible, "Fix 2: KEY_F1 must open admin panel for admin")
	m.hud.admin_panel.set_panel_visible(false)

	# --- Fix 3: UpdateModal.set_completed(false) does NOT restart, ESC blocked hint, UpdateManager emits real has_pck ---
	var restart_cnt: Array[int] = [0]
	var um: UpdateModal = UpdateModal.new()
	root.add_child(um)
	_ce = um.restart_requested.connect(func() -> void: restart_cnt[0] = restart_cnt[0] + 1)

	um.show_update_plan({"current_version": "0.4.0", "latest_version": "0.4.1", "forced": true})
	um._on_later_pressed()
	_assert(um.is_modal_open(), "Fix 3: Forced UpdateModal must stay open on ESC")
	_assert(um._status_lbl.text.contains("必须完成此更新"), "Fix 3: Forced UpdateModal must show clear ESC blocked hint")

	um.set_progress(50, 100, 1, 2, "a.png")
	um._on_later_pressed()
	_assert(um.is_modal_open(), "Fix 3: Downloading UpdateModal must stay open on ESC")
	_assert(um._status_lbl.text.contains("取消下载"), "Fix 3: Downloading UpdateModal must show clear ESC blocked hint")

	um.set_completed(false)
	um._on_primary_pressed()
	_assert(not um.is_modal_open(), "Fix 3: Clicking primary after set_completed(false) must close modal")
	_assert(restart_cnt[0] == 0, "Fix 3: set_completed(false) must NOT emit restart_requested")

	um.show_update_plan({"current_version": "0.4.0", "latest_version": "0.4.1", "forced": false})
	um.set_completed(true)
	um._on_primary_pressed()
	_assert(not um.is_modal_open() and restart_cnt[0] == 1, "Fix 3: set_completed(true) must emit restart_requested")
	um.queue_free()

	# Verify UpdateManager._apply_staged_files emits false when no pck file is staged
	var completed_flags: Array[bool] = []
	var tmp_um: UpdateManager = UpdateManager.new()
	root.add_child(tmp_um)
	_ce = tmp_um.update_completed.connect(func(nr: bool) -> void: completed_flags.append(nr))
	var tmp_stage_dir: String = "user://updates/staging/test_audit_asset_only"
	var _mk: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(tmp_stage_dir))
	var stage_file: String = tmp_stage_dir.path_join("audit_dummy.txt")
	var sf: FileAccess = FileAccess.open(stage_file, FileAccess.WRITE)
	sf.store_string("ok")
	sf.close()
	tmp_um._active_plan = {"latest_version": local_ver, "engine_version": UpdateManager.DEFAULT_ENGINE_VERSION}
	tmp_um._staged_files = [{"kind": "asset", "path": "audit_dummy.txt", "stage_path": stage_file}]
	tmp_um._apply_staged_files()
	_assert(completed_flags.size() == 1 and completed_flags[0] == false, "Fix 3: asset-only _apply_staged_files must emit update_completed(false)")
	var applied_dummy: String = ProjectSettings.globalize_path(UpdateManager.OVERLAY_ASSETS_DIR.path_join("audit_dummy.txt"))
	if FileAccess.file_exists(applied_dummy):
		var _rm_d: Error = DirAccess.remove_absolute(applied_dummy)
	tmp_um.queue_free()

	# --- Fix 4: Admin chat /help routes to send_say_chat; AdminPanel /help routes to send_admin_cmd; DANGEROUS_CMDS cleaned ---
	_assert(not OneLifeMain.ADMIN_SLASH_CMDS.has("/help"), "Fix 4: ADMIN_SLASH_CMDS must not contain /help")
	spy.sent_chats.clear()
	spy.sent_admin_cmds.clear()
	m._on_chat_submitted("/help")
	_assert(spy.sent_chats.size() == 1 and spy.sent_chats[0] == "/help", "Fix 4: Admin chat /help must route to send_say_chat")
	_assert(spy.sent_admin_cmds.is_empty(), "Fix 4: Admin chat /help must NOT route to send_admin_cmd")

	m.hud.admin_panel._on_submit("/help")
	_assert(spy.sent_admin_cmds.size() == 1 and spy.sent_admin_cmds[0] == "/help", "Fix 4: AdminPanel /help must still route to send_admin_cmd")

	_assert(AdminPanel.DANGEROUS_CMDS.size() == 2 and AdminPanel.DANGEROUS_CMDS.has("/ban") and AdminPanel.DANGEROUS_CMDS.has("/kick"), "Fix 4: DANGEROUS_CMDS must only contain /ban and /kick")
	_assert(not AdminPanel.DANGEROUS_CMDS.has("/kill") and not AdminPanel.DANGEROUS_CMDS.has("/wipe"), "Fix 4: DANGEROUS_CMDS must not contain /kill or /wipe")

	# --- Fix 5: Live preview signals wired in main.gd & dead disconnect_requested removed from HudPanel ---
	_assert(not m.hud.has_signal("disconnect_requested"), "Fix 5: dead disconnect_requested signal must be removed from HudPanel")
	_assert(m.hud.has_signal("reconnect_requested"), "Fix 5: reconnect_requested must remain on HudPanel for existing test compatibility")

	var orig_sfx: float = ClientSettings.get_float("soundEffectsLoudness", 1.0)
	var orig_moff: int = ClientSettings.get_int("musicOff", 0)
	var orig_mvol: float = ClientSettings.get_float("musicLoudness", 1.0)
	var orig_hi: int = ClientSettings.get_int("showMouseOverHighlights", 1)

	m.hud.open_settings_modal()
	m.hud.settings_page._sfx_slider.value = 0.25
	_assert(absf(ClientSettings.get_float("soundEffectsLoudness", 1.0) - 0.25) < 0.01, "Fix 5: dragging sfx slider must take effect immediately")
	m.hud.settings_page._music_off_check.button_pressed = true
	_assert(m.audio_manager._music_off == true, "Fix 5: toggling musicOff must take effect immediately")
	m.hud.settings_page._music_slider.value = 0.30
	_assert(absf(m.audio_manager._music_volume - 0.30) < 0.01, "Fix 5: dragging music slider must take effect immediately")
	m.hud.settings_page._hover_hi_check.button_pressed = false
	_assert(not m.world_view.is_hover_highlight_enabled(), "Fix 5: toggling hover highlight must take effect immediately")

	# Discard unsaved changes -> live preview must revert
	m.hud.settings_page.close_panel(true)
	_assert(absf(ClientSettings.get_float("soundEffectsLoudness", -1.0) - orig_sfx) < 0.01, "Fix 5: discarding unsaved settings must restore sfx loudness")
	_assert(m.audio_manager._music_off == (orig_moff == 1), "Fix 5: discarding unsaved settings must restore musicOff")
	_assert(absf(m.audio_manager._music_volume - orig_mvol) < 0.01, "Fix 5: discarding unsaved settings must restore musicLoudness")
	_assert(m.world_view.is_hover_highlight_enabled() == (orig_hi == 1), "Fix 5: discarding unsaved settings must restore hover highlight")

	# --- Fix 6: KeybindsModal completeness ---
	var all_text: String = ""
	for grp: Dictionary in KeybindsModal.SHORTCUT_GROUPS:
		all_text += str(grp.get("title", "")) + "\n"
		var items_v: Variant = grp.get("items", [])
		if items_v is Array:
			var items_arr: Array = items_v
			for pair_v: Variant in items_arr:
				if pair_v is Array:
					var pair: Array = pair_v
					if pair.size() >= 2:
						all_text += str(pair[0]) + " | " + str(pair[1]) + "\n"

	var required_tokens: PackedStringArray = [
		"Space", "/", "V（管理员）", "鼠标滚轮", "食用手持食物",
		"/help", "/kin", "/read", "/write", "/bandage", "/heal",
		"/follow", "/lead", "/unfol", "/exile", "/die",
		"/invite", "/accept", "/decline", "/rel", "/unrel", "/find", "/soul",
		"I AM", "18", "YOU ARE", "CURSE", "FORGIVE",
		"/happy", "/sad", "/mad", "/ill", "/joy", "/shock", "/love", "/wink", "/blush",
		"/hideui", "/blacklist", "/disconnect",
	]
	for tok: String in required_tokens:
		_assert(all_text.contains(tok), "Fix 6: KeybindsModal must include token: " + tok)

	m.queue_free()

	if _fail_count > 0:
		printerr("FAILED test_panel_commands_audit_fixes with %d failures" % _fail_count)
		quit(1)
		return true
	print("PASS: test_panel_commands_audit_fixes")
	quit(0)
	return true
