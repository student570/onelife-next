class_name HudCorners
extends RefCounted
## Builder and viewport-layout helpers for HudPanel corner cards and modular sub-panels.


static func make_corner(
	parent: Node,
	corners: Array[Control],
	th: Theme,
	preset: Control.LayoutPreset,
	l: float,
	t: float,
	r: float,
	b: float,
) -> PanelContainer:
	var box: PanelContainer = PanelContainer.new()
	box.theme = th
	box.set_anchors_preset(preset)
	box.offset_left = l
	box.offset_top = t
	box.offset_right = r
	box.offset_bottom = b
	box.add_theme_stylebox_override(
		"panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT_SOFT, UiTheme.COLOR_AMBER, 1, 8, 6)
	)
	parent.add_child(box)
	corners.append(box)
	return box


static func make_clip_label(txt: String, col: Color, sz: int) -> Label:
	var lbl: Label = UiTheme.make_label(txt, col, sz)
	lbl.clip_text = true
	lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	return lbl


static func make_right_label(col: Color, sz: int) -> Label:
	var lbl: Label = UiTheme.make_label("", col, sz)
	lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	lbl.visible = false
	return lbl


static func make_bar(width: float, mod_col: Color, max_val: float = 20.0) -> ProgressBar:
	var pb: ProgressBar = ProgressBar.new()
	pb.custom_minimum_size = Vector2(width, 12.0)
	pb.show_percentage = false
	pb.max_value = max_val
	pb.value = 0.0
	pb.modulate = mod_col
	return pb


static func add_tr_btn(parent: HBoxContainer, label_txt: String, cb: Callable) -> Button:
	var btn: Button = UiTheme.make_button(label_txt)
	btn.visible = false
	btn.focus_mode = Control.FOCUS_NONE
	var _ce: int = btn.pressed.connect(cb)
	parent.add_child(btn)
	return btn


static func _make_tooltip_card_style() -> StyleBoxFlat:
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = Color(0.095, 0.070, 0.052, 0.84)
	sb.border_color = Color(0.851, 0.608, 0.220, 0.55)
	sb.set_border_width_all(1)
	sb.set_corner_radius_all(5)
	sb.content_margin_left = 8.0
	sb.content_margin_right = 8.0
	sb.content_margin_top = 1.0
	sb.content_margin_bottom = 1.0
	return sb


static func build_all_corners(hud: HudPanel, th: Theme) -> void:
	hud.status_vignette = StatusVignette.new()
	hud.add_child(hud.status_vignette)

	# 1. Top-Left: character, lineage, held & clothing summary
	var tl: PanelContainer = make_corner(hud, hud._hud_corners, th, Control.PRESET_TOP_LEFT, 12.0, 12.0, 420.0, 88.0)
	var tl_v: VBoxContainer = VBoxContainer.new()
	tl.add_child(tl_v)
	hud._status_label = make_clip_label("OneLife-Next | 未连接", UiTheme.COLOR_CREAM, 13)
	tl_v.add_child(hud._status_label)
	hud._lineage_label = make_clip_label("谱系: 未进入世界", UiTheme.COLOR_AMBER, 12)
	tl_v.add_child(hud._lineage_label)
	var tl_inv: HBoxContainer = HBoxContainer.new()
	tl_v.add_child(tl_inv)
	hud._held_lbl = make_clip_label("手持: 空", UiTheme.COLOR_CREAM, 12)
	hud._held_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	tl_inv.add_child(hud._held_lbl)
	hud._equip_lbl = UiTheme.make_label("衣物: 0/6", UiTheme.COLOR_CREAM, 12)
	tl_inv.add_child(hud._equip_lbl)

	# 2. Top-Right: compact menu buttons, persistent net dot, VoG & debug overlay
	hud._tr_v = VBoxContainer.new()
	hud._tr_v.theme = th
	hud._tr_v.set_anchors_preset(Control.PRESET_TOP_RIGHT)
	hud._tr_v.grow_horizontal = Control.GROW_DIRECTION_BEGIN
	hud._tr_v.offset_left = -620.0
	hud._tr_v.offset_right = -12.0
	hud._tr_v.offset_top = 12.0
	hud._tr_v.offset_bottom = 72.0
	hud._tr_v.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hud.add_child(hud._tr_v)
	var tr_row: HBoxContainer = HBoxContainer.new()
	tr_row.alignment = BoxContainer.ALIGNMENT_END
	tr_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hud._tr_v.add_child(tr_row)
	hud._net_dot = ColorRect.new()
	hud._net_dot.custom_minimum_size = Vector2(10.0, 10.0)
	hud._net_dot.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	hud._net_dot.color = UiTheme.COLOR_MINT
	hud._net_dot.tooltip_text = "网络状态: WS-OK"
	tr_row.add_child(hud._net_dot)
	hud._mute_btn = UiTheme.make_button("静音")
	hud._mute_btn.focus_mode = Control.FOCUS_NONE
	var _ce: int = hud._mute_btn.pressed.connect(hud._on_mute_pressed)
	tr_row.add_child(hud._mute_btn)
	hud._chat_btn = add_tr_btn(tr_row, "聊天 [Enter]", func() -> void: hud.toggle_chat_panel())
	hud._social_btn = add_tr_btn(tr_row, "社交 [R]", func() -> void: hud.toggle_exclusive_panel("social"))
	hud._recipe_btn = add_tr_btn(tr_row, "配方 [T]", func() -> void: hud.toggle_exclusive_panel("recipe"))
	hud._help_btn = add_tr_btn(tr_row, "帮助 [H]", func() -> void: hud.toggle_exclusive_panel("keybinds"))
	hud._admin_btn = add_tr_btn(tr_row, "管理 [F1]", func() -> void: hud.toggle_exclusive_panel("admin"))
	var set_btn: Button = UiTheme.make_button("菜单 [ESC]")
	set_btn.focus_mode = Control.FOCUS_NONE
	_ce = set_btn.pressed.connect(hud.open_settings_modal)
	tr_row.add_child(set_btn)
	hud._vog_banner = make_right_label(UiTheme.COLOR_GOLD, 13)
	hud._tr_v.add_child(hud._vog_banner)
	hud._debug_lbl = make_right_label(UiTheme.COLOR_MINT, 12)
	hud._tr_v.add_child(hud._debug_lbl)

	# 3. Bottom-Left: 20-pip Food + Yum + Craving
	var bl: PanelContainer = make_corner(hud, hud._hud_corners, th, Control.PRESET_BOTTOM_LEFT, 12.0, -104.0, 340.0, -12.0)
	var bl_v: VBoxContainer = VBoxContainer.new()
	bl.add_child(bl_v)
	var pip_row: HBoxContainer = HBoxContainer.new()
	pip_row.add_theme_constant_override("separation", 2)
	bl_v.add_child(pip_row)
	for _pi: int in range(20):
		var pip: ColorRect = ColorRect.new()
		pip.custom_minimum_size = Vector2(10.0, 12.0)
		pip.color = Color(0.25, 0.18, 0.12, 0.7)
		pip_row.add_child(pip)
		hud._food_pips.append(pip)
	var food_row: HBoxContainer = HBoxContainer.new()
	bl_v.add_child(food_row)
	hud._food_bar = make_bar(124.0, Color.WHITE)
	food_row.add_child(hud._food_bar)
	hud._yum_bar = make_bar(58.0, UiTheme.COLOR_GOLD, 100.0)
	food_row.add_child(hud._yum_bar)
	hud._food_lbl = UiTheme.make_label("饱食: 0/20 | +0", UiTheme.COLOR_CREAM, 12)
	bl_v.add_child(hud._food_lbl)
	hud._craving_lbl = make_clip_label("渴望: 无", UiTheme.COLOR_GOLD, 12)
	bl_v.add_child(hud._craving_lbl)

	# 4. Bottom-Center: EquipmentBar + hover & last-ate strip
	hud.equipment_bar = EquipmentBar.new()
	hud.equipment_bar.asset_loader = hud.asset_loader
	_ce = hud.equipment_bar.held_slot_clicked.connect(hud._on_held_slot_clicked)
	hud.add_child(hud.equipment_bar)

	hud._bc_v = VBoxContainer.new()
	hud._bc_v.theme = th
	hud._bc_v.anchor_left = 0.5
	hud._bc_v.anchor_right = 0.5
	hud._bc_v.anchor_top = 1.0
	hud._bc_v.anchor_bottom = 1.0
	hud._bc_v.grow_horizontal = Control.GROW_DIRECTION_BOTH
	hud._bc_v.grow_vertical = Control.GROW_DIRECTION_BEGIN
	hud._bc_v.add_theme_constant_override("separation", 0)
	hud._bc_v.offset_left = -270.0
	hud._bc_v.offset_right = 270.0
	hud._bc_v.offset_top = -40.0
	hud._bc_v.offset_bottom = -4.0
	hud._bc_v.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hud.add_child(hud._bc_v)
	hud._tooltip_panel = PanelContainer.new()
	hud._tooltip_panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	hud._tooltip_panel.visible = false
	hud._tooltip_panel.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hud._tooltip_panel.add_theme_stylebox_override("panel", _make_tooltip_card_style())
	hud._bc_v.add_child(hud._tooltip_panel)
	hud._tooltip_lbl = UiTheme.make_label("", UiTheme.COLOR_GOLD, 13)
	hud._tooltip_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	hud._tooltip_lbl.clip_text = true
	hud._tooltip_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	hud._tooltip_lbl.visible = false
	var _ce_tip: int = hud._tooltip_lbl.visibility_changed.connect(
		func() -> void: hud._tooltip_panel.visible = hud._tooltip_lbl.visible and hud._tooltip_lbl.text != ""
	)
	hud._tooltip_panel.add_child(hud._tooltip_lbl)
	hud._last_ate_lbl = UiTheme.make_label("", UiTheme.COLOR_CREAM, 11)
	hud._last_ate_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	hud._last_ate_lbl.clip_text = true
	hud._last_ate_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	hud._last_ate_lbl.visible = false
	hud._bc_v.add_child(hud._last_ate_lbl)

	# 5. Bottom-Right: CompassWidget + Temperature Gauge + Home Slip + Condition
	hud.compass_widget = CompassWidget.new()
	hud.add_child(hud.compass_widget)
	var br: PanelContainer = make_corner(hud, hud._hud_corners, th, Control.PRESET_BOTTOM_RIGHT, -312.0, -104.0, -12.0, -12.0)
	var br_v: VBoxContainer = VBoxContainer.new()
	br.add_child(br_v)
	hud._temp_lbl = UiTheme.make_label("体温: 适温 (0.50)", UiTheme.COLOR_CREAM, 13)
	hud._temp_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	br_v.add_child(hud._temp_lbl)
	hud._temp_gauge = StatusVignette.create_temp_gauge()
	br_v.add_child(hud._temp_gauge)
	hud._home_lbl = make_clip_label("归巢: 无", UiTheme.COLOR_AMBER, 12)
	hud._home_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	br_v.add_child(hud._home_lbl)
	hud._curse_lbl = make_clip_label("状态: 正常", UiTheme.COLOR_MINT, 12)
	hud._curse_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	br_v.add_child(hud._curse_lbl)

	# 6. Hint sheet
	hud._hint_panel = PanelContainer.new()
	hud._hint_panel.theme = th
	hud._hint_panel.anchor_left = 0.5
	hud._hint_panel.anchor_right = 0.5
	hud._hint_panel.offset_left = -260.0
	hud._hint_panel.offset_right = 260.0
	hud._hint_panel.offset_top = 116.0
	hud._hint_panel.offset_bottom = 150.0
	hud._hint_panel.visible = false
	hud._hint_panel.add_theme_stylebox_override(
		"panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT_SOFT, UiTheme.COLOR_AMBER, 1, 6, 4)
	)
	hud.add_child(hud._hint_panel)
	hud._hint_lbl = make_clip_label(HudPanel.HINTS[0], UiTheme.COLOR_CREAM, 12)
	hud._hint_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	hud._hint_panel.add_child(hud._hint_lbl)


static func adapt_layout_to_viewport(hud: HudPanel, vp_size: Vector2) -> void:
	if vp_size.x <= 0.0 or vp_size.y <= 0.0:
		return
	if hud.equipment_bar != null:
		hud.equipment_bar.adapt_to_viewport(vp_size)
	if hud.compass_widget != null:
		hud.compass_widget.adapt_to_viewport(vp_size)
	if hud.social_panel != null:
		hud.social_panel.adapt_to_viewport(vp_size)
	if hud.chat_panel != null:
		hud.chat_panel.adapt_to_viewport(vp_size)
	if hud.recipe_panel != null:
		hud.recipe_panel.adapt_to_viewport(vp_size)
	if hud.settings_page != null:
		hud.settings_page.adapt_to_viewport(vp_size)
	if hud.tutorial_banner != null:
		hud.tutorial_banner.adapt_to_viewport(vp_size)
	if hud.keybinds_modal != null:
		hud.keybinds_modal.adapt_to_viewport(vp_size)
	if hud.death_modal != null:
		hud.death_modal.adapt_to_viewport(vp_size)
	if hud._hint_panel != null:
		var hint_w: float = minf(520.0, maxf(240.0, vp_size.x - 40.0))
		hud._hint_panel.offset_left = -hint_w * 0.5
		hud._hint_panel.offset_right = hint_w * 0.5
	if hud._bc_v != null:
		if vp_size.x < 1100.0:
			var chat_right: float = minf(360.0, vp_size.x * 0.36)
			var half_narrow: float = minf(270.0, maxf(120.0, vp_size.x * 0.5 - maxf(chat_right, 312.0) - 8.0))
			hud._bc_v.offset_left = -half_narrow
			hud._bc_v.offset_right = half_narrow
			hud._bc_v.offset_top = -208.0
			hud._bc_v.offset_bottom = -172.0
		else:
			var half_wide: float = minf(270.0, maxf(150.0, vp_size.x * 0.5 - 350.0))
			hud._bc_v.offset_left = -half_wide
			hud._bc_v.offset_right = half_wide
			hud._bc_v.offset_top = -40.0
			hud._bc_v.offset_bottom = -4.0


static func build_modular_panels(hud: HudPanel, th: Theme) -> void:
	hud.chat_panel = ChatPanel.new()
	hud.chat_panel.theme = th
	hud.chat_panel.visible = false
	var _ce_chat: int = hud.chat_panel.panel_toggled.connect(hud._on_chat_panel_toggled)
	_ce_chat = hud.chat_panel.unread_count_changed.connect(hud._on_chat_unread_changed)
	hud.add_child(hud.chat_panel)

	hud.login_backdrop = LoginBackdrop.new()
	hud.login_backdrop.z_index = HudPanel.Z_LOGIN_BG
	hud.login_backdrop.set_asset_loader(hud.asset_loader)
	hud.add_child(hud.login_backdrop)

	hud._modal_backdrop = ColorRect.new()
	hud._modal_backdrop.set_anchors_preset(Control.PRESET_FULL_RECT)
	hud._modal_backdrop.color = Color(0.04, 0.03, 0.02, 0.52)
	hud._modal_backdrop.mouse_filter = Control.MOUSE_FILTER_STOP
	hud._modal_backdrop.visible = false
	hud._modal_backdrop.z_index = HudPanel.Z_BACKDROP
	hud.add_child(hud._modal_backdrop)

	hud.social_panel = SocialPanel.new()
	hud.social_panel.theme = th
	hud.social_panel.z_index = HudPanel.Z_PANEL
	var _ce: int = hud.social_panel.panel_toggled.connect(func(_o: bool) -> void: hud._update_modal_backdrop())
	hud.add_child(hud.social_panel)

	hud.admin_panel = AdminPanel.new()
	hud.admin_panel.theme = th
	hud.admin_panel.z_index = HudPanel.Z_PANEL
	_ce = hud.admin_panel.visibility_changed.connect(hud._update_modal_backdrop)
	hud.add_child(hud.admin_panel)

	hud.recipe_panel = RecipePanel.new()
	hud.recipe_panel.theme = th
	hud.recipe_panel.asset_loader = hud.asset_loader
	hud.recipe_panel.z_index = HudPanel.Z_PANEL
	_ce = hud.recipe_panel.panel_toggled.connect(func(_o: bool) -> void: hud._update_modal_backdrop())
	hud.add_child(hud.recipe_panel)

	hud.keybinds_modal = KeybindsModal.new()
	hud.keybinds_modal.theme = th
	hud.keybinds_modal.z_index = HudPanel.Z_PANEL
	_ce = hud.keybinds_modal.panel_toggled.connect(func(_o: bool) -> void: hud._update_modal_backdrop())
	hud.add_child(hud.keybinds_modal)

	hud.login_screen = LoginScreen.new()
	hud.login_screen.z_index = HudPanel.Z_LOGIN
	hud.login_screen.refresh_asset_status(hud.asset_loader)
	_ce = hud.login_screen.login_requested.connect(func(u: String, id_s: String, k: String) -> void: hud.login_requested.emit(u, id_s, k))
	_ce = hud.login_screen.cancel_login_requested.connect(func() -> void: hud.cancel_login_requested.emit())
	_ce = hud.login_screen.settings_requested.connect(hud.open_settings_modal)
	_ce = hud.login_screen.quit_game_requested.connect(func() -> void: hud.quit_game_requested.emit())
	_ce = hud.login_screen.visibility_changed.connect(hud._update_modal_backdrop)
	hud.add_child(hud.login_screen)

	hud.settings_page = SettingsPage.new()
	hud.settings_page.theme = th
	hud.settings_page.z_index = HudPanel.Z_SETTINGS
	_ce = hud.settings_page.visibility_changed.connect(hud._update_modal_backdrop)
	_ce = hud.settings_page.settings_applied.connect(hud.apply_settings_visibility)
	_ce = hud.settings_page.closed.connect(hud._on_settings_closed)
	_ce = hud.settings_page.mute_changed.connect(hud._sync_mute_from_settings)
	_ce = hud.settings_page.debug_flags_changed.connect(hud._on_debug_flags_changed)
	hud.add_child(hud.settings_page)

	hud.death_modal = DeathModal.new()
	hud.death_modal.theme = th
	hud.death_modal.z_index = HudPanel.Z_DEATH
	_ce = hud.death_modal.visibility_changed.connect(hud._update_modal_backdrop)
	_ce = hud.death_modal.return_to_login_requested.connect(func() -> void: hud.show_login_panel("已返回登录"))
	_ce = hud.death_modal.rejoin_world_requested.connect(hud._on_death_rejoin_requested)
	hud.add_child(hud.death_modal)

	hud.reconnect_modal = ReconnectModal.new()
	hud.reconnect_modal.theme = th
	hud.reconnect_modal.z_index = HudPanel.Z_DEATH
	_ce = hud.reconnect_modal.visibility_changed.connect(hud._update_modal_backdrop)
	_ce = hud.reconnect_modal.reconnect_requested.connect(func() -> void: hud.reconnect_requested.emit())
	_ce = hud.reconnect_modal.return_to_login_requested.connect(func() -> void: hud.show_login_panel("已返回登录"))
	hud.add_child(hud.reconnect_modal)

	hud.update_modal = UpdateModal.new()
	hud.update_modal.theme = th
	hud.update_modal.z_index = HudPanel.Z_DEATH + 10
	_ce = hud.update_modal.visibility_changed.connect(hud._update_modal_backdrop)
	hud.add_child(hud.update_modal)

	hud._login_box = hud.login_screen
	hud._url_edit = hud.login_screen.url_edit
	hud._id_edit = hud.login_screen.id_edit
	hud._key_edit = hud.login_screen.key_edit
	hud._login_status_lbl = hud.login_screen.status_lbl
	hud._login_btn = hud.login_screen.login_btn
	hud._cancel_btn = hud.login_screen.cancel_btn
