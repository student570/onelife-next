class_name SettingsPage
extends PanelContainer
## In-game system menu & login settings modal (adaptive height, real volume, disconnect & quit).

const UiThemeScript := preload("res://scripts/ui/ui_theme.gd")
const SettingsScript := preload("res://scripts/settings.gd")

signal settings_applied
signal closed
signal disconnect_requested
signal quit_game_requested
signal mute_changed(muted: bool)
signal sfx_volume_changed(volume: float)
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
var _hint_lbl: Label = null
var _close_btn: Button = null
var _disconnect_btn: Button = null
var _quit_btn: Button = null

var _initial_state: Dictionary = {}
var _close_confirm_pending: bool = false
var _disconnect_confirm_pending: bool = false
var _quit_confirm_pending: bool = false


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	grow_horizontal = Control.GROW_DIRECTION_BOTH
	grow_vertical = Control.GROW_DIRECTION_BOTH
	custom_minimum_size = Vector2(460.0, 440.0)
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
	_close_btn = UiThemeScript.make_button("返回")
	var _ce: int = _close_btn.pressed.connect(func() -> void: close_panel(false))
	hdr.add_child(_close_btn)

	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	scroll.custom_minimum_size = Vector2(0.0, 240.0)
	vbox.add_child(scroll)

	var opts_box: VBoxContainer = VBoxContainer.new()
	opts_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	opts_box.add_theme_constant_override("separation", 6)
	scroll.add_child(opts_box)

	_fs_check = CheckButton.new()
	_fs_check.text = "全屏模式 (fullscreen)"
	_ce = _fs_check.toggled.connect(_on_fullscreen_toggled)
	opts_box.add_child(_fs_check)

	_bl_check = CheckButton.new()
	_bl_check.text = "无边框窗口 (borderless)"
	opts_box.add_child(_bl_check)

	_ekey_check = CheckButton.new()
	_ekey_check.text = "E 键模拟右键 (eKeyForRightClick)"
	opts_box.add_child(_ekey_check)

	_tut_check = CheckButton.new()
	_tut_check.text = "启用新手教程提示 (tutorialEnabled)"
	opts_box.add_child(_tut_check)

	_nochat_check = CheckButton.new()
	_nochat_check.text = "屏蔽玩家聊天 (noChat)"
	opts_box.add_child(_nochat_check)

	_hideui_check = CheckButton.new()
	_hideui_check.text = "隐藏游戏 HUD (hideGameUI)"
	opts_box.add_child(_hideui_check)

	_mute_check = CheckButton.new()
	_mute_check.text = "静音全部音效 (soundEffectsOff)"
	opts_box.add_child(_mute_check)

	var sfx_row: HBoxContainer = HBoxContainer.new()
	opts_box.add_child(sfx_row)
	_sfx_lbl = UiThemeScript.make_label("音效音量: 100%", UiThemeScript.COLOR_CREAM, 13)
	sfx_row.add_child(_sfx_lbl)
	_sfx_slider = HSlider.new()
	_sfx_slider.min_value = 0.0
	_sfx_slider.max_value = 1.0
	_sfx_slider.step = 0.05
	_sfx_slider.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = _sfx_slider.value_changed.connect(
		func(v: float) -> void: _sfx_lbl.text = "音效音量: %d%%" % roundi(v * 100.0)
	)
	sfx_row.add_child(_sfx_slider)

	var dbg_row: HBoxContainer = HBoxContainer.new()
	opts_box.add_child(dbg_row)
	_fps_check = CheckButton.new()
	_fps_check.text = "显示 FPS"
	dbg_row.add_child(_fps_check)
	_ping_check = CheckButton.new()
	_ping_check.text = "显示延迟"
	dbg_row.add_child(_ping_check)
	_net_check = CheckButton.new()
	_net_check.text = "显示网络"
	dbg_row.add_child(_net_check)

	_hint_lbl = UiThemeScript.make_label("", UiThemeScript.COLOR_AMBER, 12)
	_hint_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_hint_lbl.visible = false
	vbox.add_child(_hint_lbl)

	var save_btn: Button = UiThemeScript.make_button("保存并应用")
	_ce = save_btn.pressed.connect(_on_save_pressed)
	vbox.add_child(save_btn)

	var action_row: HBoxContainer = HBoxContainer.new()
	action_row.add_theme_constant_override("separation", 8)
	vbox.add_child(action_row)
	_disconnect_btn = UiThemeScript.make_button("返回登录界面 (断开连接)")
	_disconnect_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = _disconnect_btn.pressed.connect(_on_disconnect_pressed)
	action_row.add_child(_disconnect_btn)

	_quit_btn = UiThemeScript.make_button("退出游戏")
	_quit_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = _quit_btn.pressed.connect(_on_quit_pressed)
	action_row.add_child(_quit_btn)


func _on_fullscreen_toggled(toggled_on: bool) -> void:
	if _bl_check != null:
		_bl_check.disabled = toggled_on


func _capture_ui_state() -> Dictionary:
	return {
		"fullscreen": _fs_check.button_pressed,
		"borderless": _bl_check.button_pressed,
		"eKeyForRightClick": _ekey_check.button_pressed,
		"tutorialEnabled": _tut_check.button_pressed,
		"noChat": _nochat_check.button_pressed,
		"hideGameUI": _hideui_check.button_pressed,
		"soundEffectsOff": _mute_check.button_pressed,
		"soundEffectsLoudness": roundi(_sfx_slider.value * 100.0),
		"showFps": _fps_check.button_pressed,
		"showPing": _ping_check.button_pressed,
		"showNet": _net_check.button_pressed,
	}


func has_unsaved_changes() -> bool:
	if _initial_state.is_empty():
		return false
	return _capture_ui_state() != _initial_state


func _reset_confirmations() -> void:
	_close_confirm_pending = false
	_disconnect_confirm_pending = false
	_quit_confirm_pending = false
	if _close_btn != null:
		_close_btn.text = "返回"
	if _disconnect_btn != null:
		_disconnect_btn.text = "返回登录界面 (断开连接)"
	if _quit_btn != null:
		_quit_btn.text = "退出游戏"
	if _hint_lbl != null:
		_hint_lbl.text = ""
		_hint_lbl.visible = false


func _set_hint(msg: String) -> void:
	if _hint_lbl == null:
		return
	_hint_lbl.text = msg
	_hint_lbl.visible = msg != ""


func open_panel(in_game: bool = false, show_fps: bool = false, show_ping: bool = false, show_net: bool = false) -> void:
	SettingsScript.ensure_loaded()
	_fs_check.button_pressed = SettingsScript.get_int("fullscreen", 0) == 1
	_bl_check.button_pressed = SettingsScript.get_int("borderless", 0) == 1
	_bl_check.disabled = _fs_check.button_pressed
	_ekey_check.button_pressed = SettingsScript.get_int("eKeyForRightClick", 0) == 1
	_tut_check.button_pressed = SettingsScript.get_int("tutorialEnabled", 1) == 1
	_nochat_check.button_pressed = SettingsScript.get_int("noChat", 0) == 1
	_hideui_check.button_pressed = SettingsScript.get_int("hideGameUI", 0) == 1
	_mute_check.button_pressed = SettingsScript.get_int("soundEffectsOff", 0) == 1
	_fps_check.button_pressed = SettingsScript.get_int("showFps", 1 if show_fps else 0) == 1
	_ping_check.button_pressed = SettingsScript.get_int("showPing", 1 if show_ping else 0) == 1
	_net_check.button_pressed = SettingsScript.get_int("showNet", 1 if show_net else 0) == 1
	var sfx: float = SettingsScript.get_float("soundEffectsLoudness", 1.0)
	_sfx_slider.value = sfx
	_sfx_lbl.text = "音效音量: %d%%" % roundi(sfx * 100.0)
	_disconnect_btn.visible = in_game
	_initial_state = _capture_ui_state()
	_reset_confirmations()
	visible = true


func close_panel(force: bool = false) -> void:
	if not visible:
		return
	if not force and has_unsaved_changes() and not _close_confirm_pending:
		_reset_confirmations()
		_close_confirm_pending = true
		if _close_btn != null:
			_close_btn.text = "确认放弃?"
		_set_hint("检测到未保存的设置变更，再次点击“确认放弃?”将丢弃修改。")
		return
	_reset_confirmations()
	visible = false
	closed.emit()


func _on_disconnect_pressed() -> void:
	if not _disconnect_confirm_pending:
		_reset_confirmations()
		_disconnect_confirm_pending = true
		if _disconnect_btn != null:
			_disconnect_btn.text = "确认断开连接?"
		_set_hint("再次点击“确认断开连接?”以返回登录界面。")
		return
	close_panel(true)
	disconnect_requested.emit()


func _on_quit_pressed() -> void:
	if not _quit_confirm_pending:
		_reset_confirmations()
		_quit_confirm_pending = true
		if _quit_btn != null:
			_quit_btn.text = "确认退出游戏?"
		_set_hint("再次点击“确认退出游戏?”以关闭客户端。")
		return
	_reset_confirmations()
	quit_game_requested.emit()


func _on_save_pressed() -> void:
	SettingsScript.set_value("fullscreen", 1 if _fs_check.button_pressed else 0, false)
	SettingsScript.set_value("borderless", 1 if _bl_check.button_pressed else 0, false)
	SettingsScript.set_value("eKeyForRightClick", 1 if _ekey_check.button_pressed else 0, false)
	SettingsScript.set_value("tutorialEnabled", 1 if _tut_check.button_pressed else 0, false)
	SettingsScript.set_value("noChat", 1 if _nochat_check.button_pressed else 0, false)
	SettingsScript.set_value("hideGameUI", 1 if _hideui_check.button_pressed else 0, false)
	SettingsScript.set_value("soundEffectsOff", 1 if _mute_check.button_pressed else 0, false)
	SettingsScript.set_value("soundEffectsLoudness", _sfx_slider.value, false)
	SettingsScript.set_value("showFps", 1 if _fps_check.button_pressed else 0, false)
	SettingsScript.set_value("showPing", 1 if _ping_check.button_pressed else 0, false)
	SettingsScript.set_value("showNet", 1 if _net_check.button_pressed else 0, false)
	var _save_err: Error = SettingsScript.save()
	SettingsScript.apply_runtime()
	_initial_state = _capture_ui_state()
	mute_changed.emit(_mute_check.button_pressed)
	sfx_volume_changed.emit(_sfx_slider.value)
	debug_flags_changed.emit(_fps_check.button_pressed, _ping_check.button_pressed, _net_check.button_pressed)
	settings_applied.emit()
	close_panel(true)
