class_name SettingsPage
extends PanelContainer
## In-game & login settings modal matching OneLife SettingsPage options.

const UiThemeScript = preload("res://scripts/ui/ui_theme.gd")
const SettingsScript = preload("res://scripts/settings.gd")

signal settings_applied

var _fs_check: CheckButton = null
var _bl_check: CheckButton = null
var _ekey_check: CheckButton = null
var _tut_check: CheckButton = null
var _nochat_check: CheckButton = null
var _hideui_check: CheckButton = null
var _sfx_slider: HSlider = null
var _sfx_lbl: Label = null
var _cursor_opt: OptionButton = null


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	offset_left = -240.0
	offset_right = 240.0
	offset_top = -210.0
	offset_bottom = 210.0
	visible = false
	add_theme_stylebox_override("panel", UiThemeScript.make_panel_style())

	var vbox: VBoxContainer = VBoxContainer.new()
	add_child(vbox)
	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title: Label = UiThemeScript.make_label("游戏设置 (Settings)", UiThemeScript.COLOR_AMBER, 17)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	var close_btn: Button = UiThemeScript.make_button("返回")
	close_btn.pressed.connect(func() -> void: visible = false)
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

	var cur_row: HBoxContainer = HBoxContainer.new()
	vbox.add_child(cur_row)
	cur_row.add_child(UiThemeScript.make_label("光标模式:", UiThemeScript.COLOR_CREAM, 13))
	_cursor_opt = OptionButton.new()
	_cursor_opt.add_item("0: 系统光标")
	_cursor_opt.add_item("1: 自绘光标")
	_cursor_opt.add_item("2: 双光标")
	cur_row.add_child(_cursor_opt)

	var save_btn: Button = UiThemeScript.make_button("保存并应用")
	save_btn.pressed.connect(_on_save_pressed)
	vbox.add_child(save_btn)


func open_panel() -> void:
	SettingsScript.ensure_loaded()
	_fs_check.button_pressed = SettingsScript.get_int("fullscreen", 0) == 1
	_bl_check.button_pressed = SettingsScript.get_int("borderless", 0) == 1
	_ekey_check.button_pressed = SettingsScript.get_int("eKeyForRightClick", 0) == 1
	_tut_check.button_pressed = SettingsScript.get_int("tutorialEnabled", 1) == 1
	_nochat_check.button_pressed = SettingsScript.get_int("noChat", 0) == 1
	_hideui_check.button_pressed = SettingsScript.get_int("hideGameUI", 0) == 1
	var sfx: float = SettingsScript.get_float("soundEffectsLoudness", 1.0)
	_sfx_slider.value = sfx
	_sfx_lbl.text = "音效音量: %d%%" % roundi(sfx * 100.0)
	_cursor_opt.selected = clampi(SettingsScript.get_int("cursorMode", 0), 0, 2)
	visible = true


func _on_save_pressed() -> void:
	SettingsScript.set_value("fullscreen", 1 if _fs_check.button_pressed else 0, false)
	SettingsScript.set_value("borderless", 1 if _bl_check.button_pressed else 0, false)
	SettingsScript.set_value("eKeyForRightClick", 1 if _ekey_check.button_pressed else 0, false)
	SettingsScript.set_value("tutorialEnabled", 1 if _tut_check.button_pressed else 0, false)
	SettingsScript.set_value("noChat", 1 if _nochat_check.button_pressed else 0, false)
	SettingsScript.set_value("hideGameUI", 1 if _hideui_check.button_pressed else 0, false)
	SettingsScript.set_value("soundEffectsLoudness", _sfx_slider.value, false)
	SettingsScript.set_value("cursorMode", _cursor_opt.selected, false)
	SettingsScript.save()
	SettingsScript.apply_runtime()
	settings_applied.emit()
	visible = false
