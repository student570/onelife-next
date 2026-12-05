class_name SettingsPageBuilder
extends RefCounted
## UI construction helper for SettingsPage.


static func build_ui(page: SettingsPage) -> void:
	page.anchor_left = 0.5
	page.anchor_right = 0.5
	page.anchor_top = 0.5
	page.anchor_bottom = 0.5
	page.grow_horizontal = Control.GROW_DIRECTION_BOTH
	page.grow_vertical = Control.GROW_DIRECTION_BOTH
	page.custom_minimum_size = Vector2(520.0, 490.0)
	page.visible = false
	page.z_index = 40
	page.theme = UiTheme.get_theme()
	page.add_theme_stylebox_override("panel", UiTheme.make_card_style())

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 6)
	page.add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title: Label = UiTheme.make_label("系统菜单与设置 [ESC]", UiTheme.COLOR_GOLD, 17)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	page._close_btn = UiTheme.make_button("返回")
	var _ce: int = page._close_btn.pressed.connect(func() -> void: page.close_panel(false))
	hdr.add_child(page._close_btn)

	page._scroll = ScrollContainer.new()
	page._scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	page._scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	page._scroll.custom_minimum_size = Vector2(0.0, 290.0)
	vbox.add_child(page._scroll)

	var opts_box: VBoxContainer = VBoxContainer.new()
	opts_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	opts_box.add_theme_constant_override("separation", 8)
	page._scroll.add_child(opts_box)

	# Group 1: Display
	var disp_v: VBoxContainer = make_group_box(opts_box, "画面显示")
	page._fs_check = add_check(disp_v, "全屏模式")
	_ce = page._fs_check.toggled.connect(page._on_fullscreen_toggled)
	page._bl_check = add_check(disp_v, "无边框窗口")
	page._vsync_opt = add_option_row(disp_v, "垂直同步", SettingsPage.VSYNC_LABELS)
	page._fps_cap_opt = add_option_row(disp_v, "目标帧率", SettingsPage.FPS_LABELS)

	# Group 2: Audio
	var audio_v: VBoxContainer = make_group_box(opts_box, "音频设置")
	page._mute_check = add_check(audio_v, "静音全部音频")
	_ce = page._mute_check.toggled.connect(page._on_mute_toggled)
	var sfx_row: HBoxContainer = HBoxContainer.new()
	audio_v.add_child(sfx_row)
	page._sfx_lbl = UiTheme.make_label("音效音量: 100%", UiTheme.COLOR_CREAM, 13)
	page._sfx_lbl.custom_minimum_size = Vector2(128.0, 0.0)
	sfx_row.add_child(page._sfx_lbl)
	page._sfx_slider = make_volume_slider(page._on_sfx_slider_changed)
	sfx_row.add_child(page._sfx_slider)

	page._music_off_check = add_check(audio_v, "关闭背景音乐")
	_ce = page._music_off_check.toggled.connect(page._on_music_off_toggled)
	var mus_row: HBoxContainer = HBoxContainer.new()
	audio_v.add_child(mus_row)
	page._music_lbl = UiTheme.make_label("音乐音量: 100%", UiTheme.COLOR_CREAM, 13)
	page._music_lbl.custom_minimum_size = Vector2(128.0, 0.0)
	mus_row.add_child(page._music_lbl)
	page._music_slider = make_volume_slider(page._on_music_slider_changed)
	mus_row.add_child(page._music_slider)

	# Group 3: Controls & UI
	var ctrl_v: VBoxContainer = make_group_box(opts_box, "操控与界面")
	page._ekey_check = add_check(ctrl_v, "E 键模拟右键")
	page._hover_hi_check = add_check(ctrl_v, "悬停物体高亮提示")
	_ce = page._hover_hi_check.toggled.connect(page._on_hover_hi_toggled)
	page._tut_check = add_check(ctrl_v, "启用新手教程提示")
	var tut_row: HBoxContainer = HBoxContainer.new()
	tut_row.add_theme_constant_override("separation", 8)
	ctrl_v.add_child(tut_row)
	page._tut_status_lbl = UiTheme.make_label("新手教程状态: 未完成", UiTheme.COLOR_MUTED, 12)
	page._tut_status_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	tut_row.add_child(page._tut_status_lbl)
	page._replay_tut_btn = UiTheme.make_button("重玩教程 1")
	_ce = page._replay_tut_btn.pressed.connect(func() -> void: page._on_replay_tutorial_pressed(1))
	tut_row.add_child(page._replay_tut_btn)
	page._replay_tut2_btn = UiTheme.make_button("重玩教程 2")
	_ce = page._replay_tut2_btn.pressed.connect(func() -> void: page._on_replay_tutorial_pressed(2))
	tut_row.add_child(page._replay_tut2_btn)
	page._nochat_check = add_check(ctrl_v, "屏蔽玩家聊天")
	page._hideui_check = add_check(ctrl_v, "隐藏游戏 HUD")

	# Group 4: Debug & Update
	var dbg_v: VBoxContainer = make_group_box(opts_box, "调试与更新")
	var dbg_row: HBoxContainer = HBoxContainer.new()
	dbg_v.add_child(dbg_row)
	page._fps_check = add_check(dbg_row, "显示 FPS")
	page._ping_check = add_check(dbg_row, "显示延迟")
	page._net_check = add_check(dbg_row, "显示网络")
	dbg_v.add_child(UiTheme.make_label("增量更新清单地址", UiTheme.COLOR_MUTED, 12))
	var man_row: HBoxContainer = HBoxContainer.new()
	man_row.add_theme_constant_override("separation", 6)
	dbg_v.add_child(man_row)
	page._manifest_edit = LineEdit.new()
	page._manifest_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	page._manifest_edit.placeholder_text = "留空使用默认通道，或填写 https://.../manifest.json"
	man_row.add_child(page._manifest_edit)
	page._check_update_btn = UiTheme.make_button("检查更新")
	_ce = page._check_update_btn.pressed.connect(page._on_check_update_pressed)
	man_row.add_child(page._check_update_btn)

	page._hint_lbl = UiTheme.make_label("", UiTheme.COLOR_AMBER, 12)
	page._hint_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	page._hint_lbl.custom_minimum_size = Vector2(0.0, 20.0)
	vbox.add_child(page._hint_lbl)

	var save_btn: Button = UiTheme.make_button("保存并应用")
	_ce = save_btn.pressed.connect(page._on_save_pressed)
	vbox.add_child(save_btn)

	var action_row: HBoxContainer = HBoxContainer.new()
	action_row.add_theme_constant_override("separation", 8)
	vbox.add_child(action_row)
	page._disconnect_btn = UiTheme.make_button("返回登录界面 (断开连接)")
	page._disconnect_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = page._disconnect_btn.pressed.connect(page._on_disconnect_pressed)
	action_row.add_child(page._disconnect_btn)

	page._quit_btn = UiTheme.make_button("退出游戏")
	page._quit_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = page._quit_btn.pressed.connect(page._on_quit_pressed)
	action_row.add_child(page._quit_btn)


static func make_group_box(parent: VBoxContainer, title: String) -> VBoxContainer:
	var card: PanelContainer = PanelContainer.new()
	card.add_theme_stylebox_override(
		"panel", UiTheme.make_panel_style(UiTheme.COLOR_WALNUT_DEEP, Color(0.55, 0.40, 0.22, 0.60), 1, 6)
	)
	parent.add_child(card)
	var gv: VBoxContainer = VBoxContainer.new()
	gv.add_theme_constant_override("separation", 4)
	card.add_child(gv)
	gv.add_child(UiTheme.make_section_header(title))
	return gv


static func add_check(parent: Container, text_val: String) -> CheckButton:
	var cb: CheckButton = CheckButton.new()
	cb.text = text_val
	parent.add_child(cb)
	return cb


static func add_option_row(parent: Container, label_txt: String, items: Array[String]) -> OptionButton:
	var row: HBoxContainer = HBoxContainer.new()
	parent.add_child(row)
	var lbl: Label = UiTheme.make_label(label_txt, UiTheme.COLOR_CREAM, 13)
	lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(lbl)
	var opt: OptionButton = OptionButton.new()
	opt.custom_minimum_size = Vector2(175.0, 0.0)
	for s: String in items:
		opt.add_item(s)
	row.add_child(opt)
	return opt


static func make_volume_slider(on_change: Callable) -> HSlider:
	var sl: HSlider = HSlider.new()
	sl.min_value = 0.0
	sl.max_value = 1.0
	sl.step = 0.05
	sl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var _ce: int = sl.value_changed.connect(on_change)
	return sl
