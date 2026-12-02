extends SceneTree
## Complete UI panels regression test suite (TEST-12.3):
## Covers SettingsPage, RecipePanel, modal backdrop sync on "X" close, cross-session reset_session_panels,
## multi-line chat/admin paragraph capping, social invite queue & double-confirm, and HUD interfaces.

const HudPanelScript := preload("res://scripts/ui/hud_panel.gd")
const SettingsScript := preload("res://scripts/settings.gd")
const UiThemeScript := preload("res://scripts/ui/ui_theme.gd")

var _failed: bool = false
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_ui_theme_and_buttons()
	_test_settings_page()
	_test_recipe_panel()
	_test_modal_backdrop_x_close_sync()
	_test_cross_session_reset()
	_test_multiline_paragraph_limits()
	_test_social_admin_death_and_hud_helpers()
	_test_round2_audit_regressions()
	if _failed:
		quit(1)
		return true
	print("UI_PANELS_COMPLETE_OK")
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


func _test_ui_theme_and_buttons() -> void:
	UiThemeScript.clear_cached_resources()
	var theme: Theme = UiThemeScript.get_theme()
	_assert(theme != null and theme.default_font != null, "UiTheme.get_theme() must provide CJK fallback font")
	var btn_no_focus: Button = UiThemeScript.make_button("Test")
	_assert(btn_no_focus.focus_mode == Control.FOCUS_NONE, "make_button default focus_mode must be FOCUS_NONE")
	var btn_focus: Button = UiThemeScript.make_button("FocusBtn", true)
	_assert(btn_focus.focus_mode == Control.FOCUS_ALL, "make_button(allow_focus=true) must set FOCUS_ALL")
	_assert(btn_focus.has_theme_stylebox_override("disabled"), "make_button must set disabled stylebox")
	_assert(btn_focus.has_theme_color_override("font_disabled_color"), "make_button must set font_disabled_color")
	btn_no_focus.free()
	btn_focus.free()


func _test_settings_page() -> void:
	var hud: HudPanel = HudPanelScript.new()
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 42, "role": "player", "lineage_eve_id": 7})
	hud.open_settings_modal()
	var sp: SettingsPage = hud.settings_page
	_assert(sp.visible, "SettingsPage must open")
	_assert(not sp.has_unsaved_changes(), "freshly opened SettingsPage must have no unsaved changes")

	# Fullscreen disables borderless
	sp._fs_check.button_pressed = true
	_assert(sp._bl_check.disabled, "checking fullscreen must disable borderless")
	_assert(sp.has_unsaved_changes(), "toggling fullscreen must mark unsaved changes")

	# First close prompts instead of closing; second close discards and closes
	sp.close_panel()
	_assert(sp.visible, "first close with unsaved changes must prompt and stay visible")
	sp.close_panel()
	_assert(not sp.visible, "second close must discard and close SettingsPage")
	_assert(not hud._modal_backdrop.visible, "closing SettingsPage must hide modal backdrop")

	# Save persists debug flags & double-click confirmation for disconnect/quit
	hud.open_settings_modal()
	sp._fps_check.button_pressed = true
	sp._ping_check.button_pressed = true
	sp._net_check.button_pressed = true
	sp._on_save_pressed()
	_assert(not sp.visible, "saving must close SettingsPage")
	_assert(SettingsScript.get_int("showFps", 0) == 1, "showFps must be persisted to SettingsScript")
	_assert(SettingsScript.get_int("showPing", 0) == 1, "showPing must be persisted to SettingsScript")
	_assert(SettingsScript.get_int("showNet", 0) == 1, "showNet must be persisted to SettingsScript")

	var counts: Dictionary = {"disc": 0, "quit": 0}
	var _ce: int = sp.disconnect_requested.connect(func() -> void: counts["disc"] = int(counts["disc"]) + 1)
	_ce = sp.quit_game_requested.connect(func() -> void: counts["quit"] = int(counts["quit"]) + 1)
	hud.open_settings_modal()
	sp._disconnect_btn.pressed.emit()
	_assert(int(counts["disc"]) == 0, "first click on disconnect must require confirmation")
	sp._disconnect_btn.pressed.emit()
	_assert(int(counts["disc"]) == 1, "second click on disconnect must emit disconnect_requested")

	hud.open_settings_modal()
	# Mutual exclusion between quit and disconnect confirmations
	sp._quit_btn.pressed.emit()
	_assert(sp._quit_confirm_pending and not sp._disconnect_confirm_pending, "first quit click arms quit confirm")
	sp._disconnect_btn.pressed.emit()
	_assert(sp._disconnect_confirm_pending and not sp._quit_confirm_pending, "disconnect click must disarm quit confirm")
	sp._quit_btn.pressed.emit()
	_assert(int(counts["quit"]) == 0, "first click on quit after reset must require confirmation")
	sp._quit_btn.pressed.emit()
	_assert(int(counts["quit"]) == 1, "second click on quit must emit quit_game_requested")

	# Restore debug settings to avoid leaking global state to subsequent tests
	SettingsScript.set_value("showFps", 0, false)
	SettingsScript.set_value("showPing", 0, false)
	SettingsScript.set_value("showNet", 0, false)
	var _restore_err: Error = SettingsScript.save()
	hud.free()


func _test_recipe_panel() -> void:
	var hud: HudPanel = HudPanelScript.new()
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	for i: int in range(1, 35):
		loader.base_objects[i] = {"id": i, "base_name": "Item_%02d_LongDisplayNameForEllipsisTest" % i}
	loader.transitions = [[1, 2, 0, 3]]
	loader._build_search_and_recipe_indices()
	hud.asset_loader = loader
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 10, "role": "player", "lineage_eve_id": 1})

	var toggled_events: Array[bool] = []
	var _ce: int = hud.recipe_panel.panel_toggled.connect(func(is_open: bool) -> void: toggled_events.append(is_open))

	hud.toggle_exclusive_panel("recipe")
	_assert(hud.recipe_panel.visible, "RecipePanel must open")
	_assert(hud._modal_backdrop.visible, "opening RecipePanel must show modal backdrop")
	_assert(toggled_events == [true], "opening RecipePanel must emit panel_toggled(true)")

	# Truncation check (>25 items -> 25 buttons + 1 cap label = 26 children)
	_assert(hud.recipe_panel._list_box.get_child_count() == 26, "RecipePanel must cap at 25 buttons + truncation hint")
	var first_child: Node = hud.recipe_panel._list_box.get_child(0)
	_assert(first_child is Button, "RecipePanel first list item must be a Button")
	if first_child is Button:
		var first_btn: Button = first_child
		_assert(first_btn.clip_text and first_btn.text_overrun_behavior == TextServer.OVERRUN_TRIM_ELLIPSIS, "RecipePanel buttons must clip with ellipsis")

	# Populate recipe detail, then search non-existent -> clears old recipe & shows empty hint
	hud.recipe_panel._show_recipes(1)
	_assert(hud.recipe_panel._recipe_log.get_parsed_text().contains("Item_03"), "recipe detail should display transition")
	hud.recipe_panel._search_edit.text = "no_such_item_xyz"
	hud.recipe_panel._refresh_search()
	_assert(hud.recipe_panel._recipe_log.get_parsed_text().contains("未找到匹配物品"), "empty search must clear old recipe and show not-found message")

	# Close via "X" button must release focus, emit panel_toggled(false), and hide backdrop
	var x_btn: Button = _find_button_by_text(hud.recipe_panel, "X")
	_assert(x_btn != null, "RecipePanel must have X close button")
	x_btn.pressed.emit()
	_assert(not hud.recipe_panel.visible, "clicking X must close RecipePanel")
	_assert(not hud._modal_backdrop.visible, "clicking X on RecipePanel must hide modal backdrop")
	_assert(toggled_events == [true, false], "closing RecipePanel via X must emit panel_toggled(false)")
	hud.free()


func _test_modal_backdrop_x_close_sync() -> void:
	var hud: HudPanel = HudPanelScript.new()
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 11, "role": "admin", "lineage_eve_id": 2})
	_assert(not hud._modal_backdrop.visible, "in-game without modal must hide backdrop")

	# SocialPanel X button
	hud.toggle_exclusive_panel("social")
	_assert(hud.social_panel.is_panel_visible() and hud._modal_backdrop.visible, "SocialPanel open must show backdrop")
	var social_x: Button = _find_button_by_text(hud.social_panel, "X")
	_assert(social_x != null, "SocialPanel must have X close button")
	social_x.pressed.emit()
	_assert(not hud.social_panel.is_panel_visible(), "SocialPanel X must close panel")
	_assert(not hud._modal_backdrop.visible, "SocialPanel X must hide modal backdrop (no lock-up)")

	# AdminPanel X button
	hud.toggle_exclusive_panel("admin")
	_assert(hud.admin_panel.visible and hud._modal_backdrop.visible, "AdminPanel open must show backdrop")
	var admin_x: Button = _find_button_by_text(hud.admin_panel, "X")
	_assert(admin_x != null, "AdminPanel must have X close button")
	admin_x.pressed.emit()
	_assert(not hud.admin_panel.visible, "AdminPanel X must close panel")
	_assert(not hud._modal_backdrop.visible, "AdminPanel X must hide modal backdrop (no lock-up)")
	hud.free()


func _test_cross_session_reset() -> void:
	var hud: HudPanel = HudPanelScript.new()
	root.add_child(hud)
	hud.set_welcome({
		"player_entity_id": 99,
		"role": "admin",
		"lineage_eve_id": 55,
		"has_home": true,
		"home_x": 12,
		"home_y": 34,
	})
	_assert(hud.get_lineage_eve_id() == 55, "get_lineage_eve_id() must return 55")
	hud.update_stats({"age": 25.0, "food": 2, "max_food": 20, "dying": true, "bleeding": true})
	hud.set_local_entity_info({"name": "Hero", "cursed": true, "held_object_id": 10})
	hud.set_ping_ms(88)
	hud.set_net_status("WS-LAG")
	hud.cycle_hint(1)
	hud.cycle_hint(1)
	hud.chat_panel._on_text_submitted("hello session 1")
	hud.chat_panel.append_chat({"speaker_name": "A", "text": "msg1"})
	hud.admin_panel._on_submit("/who")
	hud.show_death_modal({"character_name": "Hero", "age_years": 25, "death_reason": "animal_attack"})
	_assert(hud.death_modal.is_modal_open(), "DeathModal must be open before reset")
	_assert(hud.death_modal.get_summary_text().contains("遭野兽袭击"), "animal_attack label must map to Chinese")
	hud.toggle_exclusive_panel("social")
	_assert(not hud.social_panel.is_panel_visible(), "toggle_exclusive_panel must not open behind DeathModal")
	hud.open_settings_modal()
	_assert(not hud.settings_page.visible, "open_settings_modal must not open behind DeathModal")

	hud.reset_session_panels()
	_assert(hud.admin_panel._history.is_empty(), "reset must clear admin command history")
	_assert(hud.get_lineage_eve_id() == 0, "reset must clear lineage_eve_id")
	_assert(not hud.death_modal.is_modal_open(), "reset must close DeathModal")
	_assert(not hud._modal_backdrop.visible, "reset must hide modal backdrop")
	_assert(hud._home_x == 0 and hud._home_y == 0 and not hud._has_home, "reset must clear home coordinates")
	_assert(hud._hint_idx == 0 and not hud._hint_panel.visible, "reset must clear hint index & panel")
	_assert(hud._last_ping_ms == 0 and hud._net_status == "WS-OK", "reset must clear ping & net status")
	_assert(not hud._is_cursed and not hud._is_dying and not hud._is_bleeding, "reset must clear condition flags")
	_assert(hud._curse_lbl.text == "状态: 正常", "reset must restore normal condition label")
	_assert(hud.chat_panel.get_message_count() == 0 and hud.chat_panel._history.is_empty(), "reset must clear chat log & history")
	_assert(hud._food_pips[0].color.is_equal_approx(Color(0.25, 0.18, 0.12, 0.7)), "reset must restore food pip colors")
	hud.free()


func _test_multiline_paragraph_limits() -> void:
	var hud: HudPanel = HudPanelScript.new()
	root.add_child(hud)
	for i: int in range(120):
		hud.chat_panel.append_chat({"speaker_name": "P", "text": "a%d\nb%d\nc%d" % [i, i, i]})
		hud.admin_panel.append_response({"ok": true, "text": "r%d\ns%d\nt%d" % [i, i, i]})
	_assert(hud.chat_panel._log.get_paragraph_count() <= 200, "ChatPanel multiline paragraph count must stay <= 200")
	_assert(hud.admin_panel._log.get_paragraph_count() <= 200, "AdminPanel multiline paragraph count must stay <= 200")
	hud.free()


func _test_social_admin_death_and_hud_helpers() -> void:
	var hud: HudPanel = HudPanelScript.new()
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
	_assert(hud.social_panel.get_invite_queue_size() == 1, "second distinct invite must enqueue")
	hud.social_panel.update_social({"clear_invite": true, "bonds": []})
	_assert(hud.social_panel.is_invite_banner_visible() and hud.social_panel._invite_lbl.text.contains("兄弟"), "clearing active invite must advance queue to Bob [兄弟]")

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
	SettingsScript.set_value("showNet", 0, true)

	# DeathModal z_index & no internal backdrop (UI-2.5 / UI-7.1)
	_assert(hud.death_modal.z_index == HudPanelScript.Z_DEATH and HudPanelScript.Z_DEATH == 50, "DeathModal z_index must be Z_DEATH (50)")
	_assert(hud.death_modal is PanelContainer, "DeathModal must be PanelContainer without duplicate internal backdrop")

	# Mute toggle persistence (UI-2.8)
	var prev_mute: int = SettingsScript.get_int("soundEffectsOff", 0)
	hud._on_mute_pressed()
	_assert(SettingsScript.get_int("soundEffectsOff", -1) == (1 if hud._muted else 0), "mute toggle must persist to SettingsScript")
	hud._on_mute_pressed()
	SettingsScript.set_value("soundEffectsOff", prev_mute, true)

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


func _has_descendant_of_type(node: Node, target_class: String) -> bool:
	if node.is_class(target_class):
		return true
	for ch: Node in node.get_children():
		if _has_descendant_of_type(ch, target_class):
			return true
	return false


func _test_round2_audit_regressions() -> void:
	var hud: HudPanel = HudPanelScript.new()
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
	var prev_vol: float = SettingsScript.get_float("soundEffectsLoudness", 1.0)
	var vol_events: Array[float] = []
	var _ce_vol: int = hud.settings_page.sfx_volume_changed.connect(func(v: float) -> void: vol_events.append(v))
	hud.open_settings_modal()
	hud.settings_page._sfx_slider.value = 0.45
	hud.settings_page._on_save_pressed()
	_assert(vol_events.size() == 1 and absf(vol_events[0] - 0.45) < 0.01, "SettingsPage save must emit sfx_volume_changed(0.45)")
	_assert(absf(SettingsScript.get_float("soundEffectsLoudness", -1.0) - 0.45) < 0.01, "soundEffectsLoudness must persist")
	SettingsScript.set_value("soundEffectsLoudness", prev_vol, true)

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
	_assert(hud._muted == (SettingsScript.get_int("soundEffectsOff", 0) == 1), "reset_session_panels must resync _muted")
	_assert(hud._show_fps == (SettingsScript.get_int("showFps", 0) == 1), "reset_session_panels must resync _show_fps")

	# 9. UiTheme lazy wood texture & PopupMenu CJK font
	UiThemeScript.clear_cached_resources()
	UiThemeScript.configure_assets_root("res://assets")
	_assert(UiThemeScript._wood_tex == null, "UiTheme must not eagerly preload unused _wood_tex")
	var th: Theme = UiThemeScript.get_theme()
	_assert(th.get_font("font", "PopupMenu") != null, "UiTheme must assign CJK font to PopupMenu")

	hud.free()
