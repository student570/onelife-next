class_name SettingsPage
extends PanelContainer
## In-game system menu & login settings modal (adaptive height, real volume, disconnect & quit).

const UiThemeScript = preload("res://scripts/ui/ui_theme.gd")
const SettingsScript = preload("res://scripts/settings.gd")

signal settings_applied
signal closed
signal disconnect_requested
signal quit_game_requested
signal mute_changed(muted: bool)
signal debug_flags_changed(show_fps: bool, show_ping: bool, show_net: bool)

var _fs_check: CheckButton = null
var _bl_check: CheckButton = null
var _ekey_check: CheckButton = null
var _tut_check: CheckButton = null
var _nochat_check: CheckButton = null
var _hideui_check: CheckButton = null
var _mute_check: CheckButton = null
var _fps_check: CheckButton = null
var _ping_check: CheckButton = null
var _net_check: CheckButton = null
var _sfx_slider: HSlider = null
var _sfx_lbl: Label = null
var _disconnect_btn: Button = null


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	grow_horizontal = Control.GROW_DIRECTION_BOTH
	grow_vertical = Control.GROW_DIRECTION_BOTH
	custom_minimum_size = Vector2(460.0, 0.0)
	visible = false
	z_index = 40
	add_theme_stylebox_override("panel", UiThemeScript.make_panel_style())

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 6)
	add_child(vbox)
	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title: Label = UiThemeScript.make_label("系统菜单与设置 [ESC]", UiThemeScript.COLOR_AMBER, 17)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	var close_btn: Button = UiThemeScript.make_button("返回")
	close_btn.pressed.connect(close_panel)
	hdr.add_child(close_btn)

	_fs_check = CheckButton.new()
	_fs_check.text = "全屏模式 (fullscreen)"
	vbox.add_child(_fs_check)

	_bl_check = CheckButton.new()
	_bl_check.text = "无边框窗口 (borderless)"
	vbox.add_child(_bl_check)

	_ekey_check = CheckButton.new()
	_ekey_check.text = "E 键模拟右键 (eKeyForRightClick)"
	vbox.add_child(_ekey_check)

	_tut_check = CheckButton.new()
	_tut_check.text = "启用新手教程提示 (tutorialEnabled)"
	vbox.add_child(_tut_check)

	_nochat_check = CheckButton.new()
	_nochat_check.text = "屏蔽玩家聊天 (noChat)"
	vbox.add_child(_nochat_check)

	_hideui_check = CheckButton.new()
	_hideui_check.text = "隐藏游戏 HUD (hideGameUI)"
	vbox.add_child(_hideui_check)

	_mute_check = CheckButton.new()
	_mute_check.text = "静音全部音效 (soundEffectsOff)"
	vbox.add_child(_mute_check)

	var sfx_row: HBoxContainer = HBoxContainer.new()
	vbox.add_child(sfx_row)
	_sfx_lbl = UiThemeScript.make_label("音效音量: 100%", UiThemeScript.COLOR_CREAM, 13)
	sfx_row.add_child(_sfx_lbl)
	_sfx_slider = HSlider.new()
	_sfx_slider.min_value = 0.0
	_sfx_slider.max_value = 1.0
	_sfx_slider.step = 0.05
	_sfx_slider.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_sfx_slider.value_changed.connect(
		func(v: float) -> void: _sfx_lbl.text = "音效音量: %d%%" % roundi(v * 100.0)
	)
	sfx_row.add_child(_sfx_slider)

	var dbg_row: HBoxContainer = HBoxContainer.new()
	vbox.add_child(dbg_row)
	_fps_check = CheckButton.new()
	_fps_check.text = "显示 FPS"
	dbg_row.add_child(_fps_check)
	_ping_check = CheckButton.new()
	_ping_check.text = "显示延迟"
	dbg_row.add_child(_ping_check)
	_net_check = CheckButton.new()
	_net_check.text = "显示网络"
	dbg_row.add_child(_net_check)

	var save_btn: Button = UiThemeScript.make_button("保存并应用")
	save_btn.pressed.connect(_on_save_pressed)
	vbox.add_child(save_btn)

	var action_row: HBoxContainer = HBoxContainer.new()
	action_row.add_theme_constant_override("separation", 8)
	vbox.add_child(action_row)
	_disconnect_btn = UiThemeScript.make_button("返回登录界面 (断开连接)")
	_disconnect_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_disconnect_btn.pressed.connect(func() -> void:
		close_panel()
		disconnect_requested.emit()
	)
	action_row.add_child(_disconnect_btn)

	var quit_btn: Button = UiThemeScript.make_button("退出游戏")
	quit_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	quit_btn.pressed.connect(func() -> void: quit_game_requested.emit())
	action_row.add_child(quit_btn)


func open_panel(in_game: bool = false, show_fps: bool = false, show_ping: bool = false, show_net: bool = false) -> void:
	SettingsScript.ensure_loaded()
	_fs_check.button_pressed = SettingsScript.get_int("fullscreen", 0) == 1
	_bl_check.button_pressed = SettingsScript.get_int("borderless", 0) == 1
	_ekey_check.button_pressed = SettingsScript.get_int("eKeyForRightClick", 0) == 1
	_tut_check.button_pressed = SettingsScript.get_int("tutorialEnabled", 1) == 1
	_nochat_check.button_pressed = SettingsScript.get_int("noChat", 0) == 1
	_hideui_check.button_pressed = SettingsScript.get_int("hideGameUI", 0) == 1
	_mute_check.button_pressed = SettingsScript.get_int("soundEffectsOff", 0) == 1
	_fps_check.button_pressed = show_fps
	_ping_check.button_pressed = show_ping
	_net_check.button_pressed = show_net
	var sfx: float = SettingsScript.get_float("soundEffectsLoudness", 1.0)
	_sfx_slider.value = sfx
	_sfx_lbl.text = "音效音量: %d%%" % roundi(sfx * 100.0)
	_disconnect_btn.visible = in_game
	visible = true


func close_panel() -> void:
	if visible:
		visible = false
		closed.emit()


func _on_save_pressed() -> void:
	SettingsScript.set_value("fullscreen", 1 if _fs_check.button_pressed else 0, false)
	SettingsScript.set_value("borderless", 1 if _bl_check.button_pressed else 0, false)
	SettingsScript.set_value("eKeyForRightClick", 1 if _ekey_check.button_pressed else 0, false)
	SettingsScript.set_value("tutorialEnabled", 1 if _tut_check.button_pressed else 0, false)
	SettingsScript.set_value("noChat", 1 if _nochat_check.button_pressed else 0, false)
	SettingsScript.set_value("hideGameUI", 1 if _hideui_check.button_pressed else 0, false)
	SettingsScript.set_value("soundEffectsOff", 1 if _mute_check.button_pressed else 0, false)
	SettingsScript.set_value("soundEffectsLoudness", _sfx_slider.value, false)
	SettingsScript.save()
	SettingsScript.apply_runtime()
	mute_changed.emit(_mute_check.button_pressed)
	debug_flags_changed.emit(_fps_check.button_pressed, _ping_check.button_pressed, _net_check.button_pressed)
	settings_applied.emit()
	close_panel()
