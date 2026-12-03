extends SceneTree
## Complete UI panels regression test suite (TEST-12.3, Part 1):
## Covers UiTheme, SettingsPage, RecipePanel, modal backdrop sync on "X" close,
## cross-session reset_session_panels, and multi-line chat/admin paragraph capping.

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
	UiTheme.clear_cached_resources()
	var theme: Theme = UiTheme.get_theme()
	_assert(theme != null and theme.default_font != null, "UiTheme.get_theme() must provide CJK fallback font")
	var btn_no_focus: Button = UiTheme.make_button("Test")
	_assert(btn_no_focus.focus_mode == Control.FOCUS_NONE, "make_button default focus_mode must be FOCUS_NONE")
	var btn_focus: Button = UiTheme.make_button("FocusBtn", true)
	_assert(btn_focus.focus_mode == Control.FOCUS_ALL, "make_button(allow_focus=true) must set FOCUS_ALL")
	_assert(btn_focus.has_theme_stylebox_override("disabled"), "make_button must set disabled stylebox")
	_assert(btn_focus.has_theme_color_override("font_disabled_color"), "make_button must set font_disabled_color")
	btn_no_focus.free()
	btn_focus.free()

func _test_settings_page() -> void:
	var hud: HudPanel = HudPanel.new()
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
	_assert(ClientSettings.get_int("showFps", 0) == 1, "showFps must be persisted to ClientSettings")
	_assert(ClientSettings.get_int("showPing", 0) == 1, "showPing must be persisted to ClientSettings")
	_assert(ClientSettings.get_int("showNet", 0) == 1, "showNet must be persisted to ClientSettings")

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
	ClientSettings.set_value("showFps", 0, false)
	ClientSettings.set_value("showPing", 0, false)
	ClientSettings.set_value("showNet", 0, false)
	var _restore_err: Error = ClientSettings.save()
	hud.free()

func _test_recipe_panel() -> void:
	var hud: HudPanel = HudPanel.new()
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
	var hud: HudPanel = HudPanel.new()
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
	var hud: HudPanel = HudPanel.new()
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
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	for i: int in range(120):
		hud.chat_panel.append_chat({"speaker_name": "P", "text": "a%d\nb%d\nc%d" % [i, i, i]})
		hud.admin_panel.append_response({"ok": true, "text": "r%d\ns%d\nt%d" % [i, i, i]})
	_assert(hud.chat_panel._log.get_paragraph_count() <= 200, "ChatPanel multiline paragraph count must stay <= 200")
	_assert(hud.admin_panel._log.get_paragraph_count() <= 200, "AdminPanel multiline paragraph count must stay <= 200")
	hud.free()
