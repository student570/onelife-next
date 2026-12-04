extends SceneTree
## Complete UI panels regression test suite (TEST-12.3, Part 2):
## Covers social invite queue & double-confirm, HUD helpers, login validation, and round-2 audit regressions.

var _failed: bool = false
var _done: bool = false

func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_social_admin_death_and_hud_helpers()
	_test_round2_audit_regressions()
	if _failed:
		quit(1)
		return true
	print("UI_PANELS_COMPLETE_AUDIT_OK")
	quit(0)
	return true

func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)

func _find_button_by_text(node: Node, target_text: String) -> Button:
	if node is Button:
		var b: Button = node as Button
		if b.text == target_text:
			return b
	for ch: Node in node.get_children():
		var found: Button = _find_button_by_text(ch, target_text)
		if found != null:
			return found
	return null

func _has_descendant_of_type(node: Node, target_class: String) -> bool:
	if node.is_class(target_class):
		return true
	for ch: Node in node.get_children():
		if _has_descendant_of_type(ch, target_class):
			return true
	return false

func _test_social_admin_death_and_hud_helpers() -> void:
	ClientSettings.set_value("showNet", 0, false)
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 5, "role": "admin", "lineage_eve_id": 3})

	# Hint label ellipsis & top-bar clearance (UI-2.2)
	_assert(hud._hint_panel.offset_top >= 88.0, "_hint_panel must clear top bar")
	_assert(hud._hint_lbl.clip_text and hud._hint_lbl.text_overrun_behavior == TextServer.OVERRUN_TRIM_ELLIPSIS, "_hint_lbl must clip with ellipsis")

	# Debug overlay throttling & net status
	hud.toggle_net()
	hud.set_net_status("WS-RECONNECT")
	_assert(hud._debug_lbl.text.contains("Net: WS-RECONNECT"), "set_net_status must update debug label")
	hud.tick_debug_overlay(0.1)
	hud.tick_debug_overlay(0.2)

	# Condition priority: dying > bleeding > cursed > normal
	hud.set_local_entity_info({"cursed": true})
	_assert(hud._curse_lbl.text.contains("诅咒"), "cursed alone must show curse")
	hud.update_stats({"bleeding": true, "dying": false})
	_assert(hud._curse_lbl.text.contains("流血"), "bleeding must take priority over cursed")
	hud.update_stats({"bleeding": true, "dying": true})
	_assert(hud._curse_lbl.text.contains("濒死"), "dying must take priority over bleeding")
	hud.update_stats({"bleeding": false, "dying": false})
	_assert(hud._curse_lbl.text.contains("诅咒"), "clearing dying/bleeding must reveal persisted cursed state")

	# ChatPanel blacklist cap & is_message_blocked
	for bi: int in range(210):
		var _added_bl: bool = hud.chat_panel.toggle_blacklist("user_%d" % bi)
	_assert(hud.chat_panel._blacklist.size() == 200, "blacklist must cap at 200")

	# ChatPanel draft preservation on UP/DOWN history navigation
	hud.chat_panel._on_text_submitted("prev_msg")
	hud.chat_panel._input.text = "my_draft"
	var up_ev: InputEventKey = InputEventKey.new()
	up_ev.pressed = true
	up_ev.keycode = KEY_UP
	hud.chat_panel._on_input_gui_input(up_ev)
	_assert(hud.chat_panel._input.text == "prev_msg", "KEY_UP must recall history")
	var down_ev: InputEventKey = InputEventKey.new()
	down_ev.pressed = true
	down_ev.keycode = KEY_DOWN
	hud.chat_panel._on_input_gui_input(down_ev)
	_assert(hud.chat_panel._input.text == "my_draft", "KEY_DOWN must restore draft text")
	_assert(hud.chat_panel.is_message_blocked({"speaker_name": "user_209", "is_system": false}), "blacklisted user must be blocked")
	_assert(not hud.chat_panel.is_message_blocked({"speaker_name": "user_209", "is_system": true}), "system messages must never be blocked")

	# AdminPanel dangerous command double confirmation
	var adm_sent: Array[String] = []
	var _ce_adm: int = hud.admin_panel.admin_cmd_requested.connect(func(c: String) -> void: adm_sent.append(c))
	hud.admin_panel._on_submit("/ban griefer")
	_assert(adm_sent.is_empty(), "first submit of /ban must warn without sending")
	hud.admin_panel._on_submit("/ban griefer")
	_assert(adm_sent == ["/ban griefer"], "second submit of /ban must confirm and emit")

	# SocialPanel invite queue + dedup + Chinese label
	hud.social_panel.show_invite({"from_entity_id": 10, "from_label": "Alice", "bond_type": "lover", "expires_in_sec": 20.0})
	hud.social_panel.show_invite({"from_entity_id": 10, "from_label": "Alice", "bond_type": "lover", "expires_in_sec": 25.0})
	_assert(hud.social_panel.get_invite_queue_size() == 0, "duplicate (from_entity_id, bond_type) must deduplicate")
	_assert(hud.social_panel._invite_lbl.text.contains("恋人"), "invite banner must show Chinese bond label")
	hud.social_panel.show_invite({"from_entity_id": 11, "from_label": "Bob", "bond_type": "bro", "expires_in_sec": 20.0})
	_assert(hud.social_panel.get_invite_queue_size() == 0 and hud.social_panel._invite_lbl.text.contains("兄弟"), "new invite must overwrite active banner to match server single-slot model")
	hud.social_panel.update_social({"clear_invite": true, "bonds": []})
	_assert(not hud.social_panel.is_invite_banner_visible() and hud.social_panel.get_invite_queue_size() == 0, "clear_invite must close banner and keep queue empty")

	# SocialPanel unrel double-confirmation
	var unrel_cmds: Array[String] = []
	var _ce_unrel: int = hud.social_panel.social_cmd_requested.connect(func(op: String, _bt: String, _t: String) -> void: unrel_cmds.append(op))
	hud.social_panel.update_social({
		"status_message": "ok",
		"bonds": [{"partner_entity_id": 77, "partner_name": "Carol", "partner_soul_id": "S77", "bond_type": "lover", "is_golden_couple": false}],
	})
	var unrel_btn: Button = _find_button_by_text(hud.social_panel, "解除")
	_assert(unrel_btn != null, "SocialPanel must render unrel button")
	unrel_btn.pressed.emit()
	_assert(unrel_cmds.is_empty() and unrel_btn.text == "确认解除?", "first unrel click must prompt confirmation")
	unrel_btn.pressed.emit()
	_assert(unrel_cmds == ["unrel"], "second unrel click must emit unrel command")

	# DeathModal re-entry guard
	var dm_counts: Dictionary = {"ret": 0}
	var _ce_dm: int = hud.death_modal.return_to_login_requested.connect(func() -> void: dm_counts["ret"] = int(dm_counts["ret"]) + 1)
	hud.show_death_modal({"character_name": "Test", "age_years": 20, "death_reason": "starvation"})
	hud.death_modal._on_confirm_pressed()
	hud.death_modal._on_confirm_pressed()
	_assert(int(dm_counts["ret"]) == 1, "DeathModal confirm must guard against double re-entry")

	# Restore showNet toggled above
	ClientSettings.set_value("showNet", 0, true)

	# DeathModal z_index & no internal backdrop (UI-2.5 / UI-7.1)
	_assert(hud.death_modal.z_index == HudPanel.Z_DEATH and HudPanel.Z_DEATH == 50, "DeathModal z_index must be Z_DEATH (50)")
	_assert(hud.death_modal is PanelContainer, "DeathModal must be PanelContainer without duplicate internal backdrop")

	# Mute toggle persistence (UI-2.8)
	var prev_mute: int = ClientSettings.get_int("soundEffectsOff", 0)
	hud._on_mute_pressed()
	_assert(ClientSettings.get_int("soundEffectsOff", -1) == (1 if hud._muted else 0), "mute toggle must persist to ClientSettings")
	hud._on_mute_pressed()
	ClientSettings.set_value("soundEffectsOff", prev_mute, true)

	# Login validation & _login_box backdrop sync
	hud.show_login_panel()
	_assert(hud._login_box.visible and hud._modal_backdrop.visible, "show_login_panel must sync modal backdrop")
	hud._login_box.visible = false
	_assert(not hud._modal_backdrop.visible, "hiding _login_box directly must sync modal backdrop")
	hud._login_box.visible = true
	_assert(hud._modal_backdrop.visible, "showing _login_box directly must sync modal backdrop")
	var login_counts: Dictionary = {"n": 0}
	var _ce_log: int = hud.login_requested.connect(func(_u: String, _i: String, _k: String) -> void: login_counts["n"] = int(login_counts["n"]) + 1)
	hud._url_edit.text = "http://invalid"
	hud._id_edit.text = "alice"
	hud._on_login_pressed()
	_assert(int(login_counts["n"]) == 0 and hud._login_status_lbl.visible, "non-ws URL must be rejected with feedback")
	hud._url_edit.text = "ws://bad host:8005"
	hud._id_edit.text = "alice"
	hud._on_login_pressed()
	_assert(int(login_counts["n"]) == 0, "ws URL with internal whitespace must be rejected")
	hud._url_edit.text = "ws://127.0.0.1:8005"
	hud._id_edit.text = "   "
	hud._on_login_pressed()
	_assert(int(login_counts["n"]) == 0, "empty identifier must be rejected")
	hud.free()

func _test_round2_audit_regressions() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)

	# 1. Login key cleared on login success & session reset
	hud._key_edit.text = "SUPER_SECRET_KEY"
	hud.set_welcome({
		"player_entity_id": 88,
		"role": "player",
		"lineage_eve_id": 9,
		"has_home": true,
		"home_x": 15,
		"home_y": -7,
	})
	_assert(hud._key_edit.text == "", "set_logged_in must clear _key_edit.text")

	# 2. CLIENT-02: held_player_id > 0 takes priority over empty held_object_id
	hud.set_local_entity_info({"name": "Mom", "held_object_id": 0, "held_player_id": 305})
	_assert(hud._held_lbl.text.contains("婴儿") and hud._held_lbl.text.contains("#305"), "holding baby must display baby instead of empty: " + hud._held_lbl.text)
	hud.set_local_entity_info({"name": "Mom", "held_object_id": 0, "held_player_id": 305, "held_player_name": "Mia"})
	_assert(hud._held_lbl.text.contains("Mia") and hud._held_lbl.text.contains("#305"), "holding named baby must show name and id: " + hud._held_lbl.text)
	hud.set_local_entity_info({"name": "Mom", "held_object_id": 0, "held_player_id": 0})
	_assert(hud._held_lbl.text == "手持: 空", "releasing baby with no item must restore empty label")

	# 3. has_home=false clears stale home coordinates
	_assert(hud._has_home and hud._home_x == 15 and hud._home_y == -7, "welcome home coordinates should be active")
	hud.update_stats({"has_home": false, "age": 20.0, "food": 10, "max_food": 20})
	_assert(not hud._has_home and hud._home_x == 0 and hud._home_y == 0, "has_home=false must clear stale home coords")
	_assert(hud._home_lbl.text == "归巢: 无", "has_home=false must reset _home_lbl to 归巢: 无")

	# 4. food=0, max_food=0 must classify as hungry, not full
	hud.update_stats({"age": 1.0, "food": 0, "max_food": 0})
	_assert(hud._food_lbl.text.contains("饥饿!") and not hud._food_lbl.text.contains("饱足"), "food=0,max_food=0 must show hungry: " + hud._food_lbl.text)

	# 5. SocialPanel invite banner clears top bar (y >= 92)
	_assert(hud.social_panel._invite_banner.offset_top >= 92.0, "SocialPanel invite banner must clear top bar (y >= 92)")

	# 6. SettingsPage ScrollContainer protection & sfx_volume_changed signal
	_assert(_has_descendant_of_type(hud.settings_page, "ScrollContainer"), "SettingsPage must include ScrollContainer for low-res safety")
	var prev_vol: float = ClientSettings.get_float("soundEffectsLoudness", 1.0)
	var vol_events: Array[float] = []
	var _ce_vol: int = hud.settings_page.sfx_volume_changed.connect(func(v: float) -> void: vol_events.append(v))
	hud.open_settings_modal()
	hud.settings_page._sfx_slider.value = 0.45
	hud.settings_page._on_save_pressed()
	_assert(vol_events.size() == 1 and absf(vol_events[0] - 0.45) < 0.01, "SettingsPage save must emit sfx_volume_changed(0.45)")
	_assert(absf(ClientSettings.get_float("soundEffectsLoudness", -1.0) - 0.45) < 0.01, "soundEffectsLoudness must persist")
	ClientSettings.set_value("soundEffectsLoudness", prev_vol, true)

	# 7. ChatPanel selection_enabled, empty speaker formatting, and clear_log clearing history & blacklist
	_assert(hud.chat_panel._log.selection_enabled, "ChatPanel _log must enable text selection")
	hud.chat_panel.clear_log()
	hud.chat_panel.append_chat({"speaker_name": "", "text": "anon_msg", "is_system": false, "is_curse": false})
	hud.chat_panel.append_chat({"speaker_name": "   ", "text": "anon_curse", "is_system": false, "is_curse": true})
	var chat_txt: String = hud.chat_panel.get_log_text()
	_assert(chat_txt.contains("anon_msg") and not chat_txt.contains(": anon_msg"), "empty speaker must not prepend orphan colon")
	_assert(chat_txt.contains("[诅咒] anon_curse") and not chat_txt.contains("[诅咒] :"), "empty curse speaker must not prepend orphan colon")
	hud.chat_panel._on_text_submitted("hist_entry")
	var _bl_ok: bool = hud.chat_panel.toggle_blacklist("troll_user")
	_assert(not hud.chat_panel._history.is_empty() and not hud.chat_panel._blacklist.is_empty(), "history & blacklist should be populated before clear_log")
	hud.chat_panel.clear_log()
	_assert(hud.chat_panel._history.is_empty() and hud.chat_panel._blacklist.is_empty(), "clear_log must clear _history and _blacklist")

	# 8. reset_session_panels clears _key_edit and resyncs mute/debug flags from settings
	hud._key_edit.text = "STALE_KEY"
	hud._muted = true
	hud._show_fps = true
	hud.reset_session_panels()
	_assert(hud._key_edit.text == "", "reset_session_panels must clear _key_edit.text")
	_assert(hud._muted == (ClientSettings.get_int("soundEffectsOff", 0) == 1), "reset_session_panels must resync _muted")
	_assert(hud._show_fps == (ClientSettings.get_int("showFps", 0) == 1), "reset_session_panels must resync _show_fps")

	# 9. UiTheme lazy wood texture & PopupMenu CJK font
	UiTheme.clear_cached_resources()
	UiTheme.configure_assets_root("res://assets")
	_assert(UiTheme._wood_tex == null, "UiTheme must not eagerly preload unused _wood_tex")
	var th: Theme = UiTheme.get_theme()
	_assert(th.get_font("font", "PopupMenu") != null, "UiTheme must assign CJK font to PopupMenu")

	hud.free()
