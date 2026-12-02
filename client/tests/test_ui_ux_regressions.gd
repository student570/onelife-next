extends SceneTree
## Headless regression tests for Phase 2 UI/UX fixes (CJK world labels, dead zone, modal suppression, settings hint).


func _fail(msg: String) -> void:
	printerr("FAIL: " + msg)
	quit(1)


func _initialize() -> void:
	call_deferred("_run_tests")


func _run_tests() -> void:
	# 1. EntityView world labels must carry CJK font override & ignore mouse clicks
	var ev: EntityView = EntityView.new()
	root.add_child(ev)
	await process_frame
	if not ev._name_label.has_theme_font_override("font"):
		_fail("EntityView._name_label missing CJK font override")
	if not ev._bubble_label.has_theme_font_override("font"):
		_fail("EntityView._bubble_label missing CJK font override")
	if ev._name_label.mouse_filter != Control.MOUSE_FILTER_IGNORE:
		_fail("EntityView._name_label must use MOUSE_FILTER_IGNORE")
	if ev._bubble_label.mouse_filter != Control.MOUSE_FILTER_IGNORE:
		_fail("EntityView._bubble_label must use MOUSE_FILTER_IGNORE")
	ev.queue_free()

	# 2. HudPanel top-right container must NOT block map clicks & must suppress social invite banner under modals
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	await process_frame
	if hud._tr_v == null or hud._tr_v.mouse_filter != Control.MOUSE_FILTER_IGNORE:
		_fail("HudPanel._tr_v must use MOUSE_FILTER_IGNORE")
	if hud._tr_v.get_child_count() > 0:
		var first_row: Control = hud._tr_v.get_child(0) as Control
		if first_row != null and first_row.mouse_filter != Control.MOUSE_FILTER_IGNORE:
			_fail("HudPanel top-right HBoxContainer must use MOUSE_FILTER_IGNORE")

	# Show a social invite while login modal is closed, then open settings modal and verify banner suppression
	hud._login_box.visible = false
	hud._update_modal_backdrop()
	hud.social_panel.show_invite({
		"from_entity_id": 42,
		"from_label": "测试玩家",
		"bond_type": "lover",
		"expires_in_sec": 30.0,
	})
	if not hud.social_panel.is_invite_banner_visible():
		_fail("Social invite banner should be visible when no blocking modal is open")
	hud.open_settings_modal()
	if hud.social_panel.is_invite_banner_visible():
		_fail("Social invite banner must be suppressed while settings modal is open")
	hud.settings_page.close_panel(true)
	if not hud.social_panel.is_invite_banner_visible():
		_fail("Social invite banner should restore after modal closes")

	# 3. SettingsPage hint label stays visible with fixed min height (no vertical button jump)
	if not hud.settings_page._hint_lbl.visible:
		_fail("SettingsPage._hint_lbl should remain visible with fixed height to avoid button jump")
	if hud.settings_page._hint_lbl.custom_minimum_size.y < 18.0:
		_fail("SettingsPage._hint_lbl should reserve vertical height")

	hud.queue_free()
	print("PASS: test_ui_ux_regressions")
	quit(0)
