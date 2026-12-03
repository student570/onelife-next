class_name SettingsPage
extends PanelContainer
## Grouped in-game system menu & login settings modal (display, audio, controls, debug & updates).

const VSYNC_VALUES: Array[int] = [-1, 0, 1, 2]
const VSYNC_LABELS: Array[String] = ["自动默认 (-1)", "关闭 (0)", "垂直同步开启 (1)", "自适应垂直同步 (2)"]
const FPS_VALUES: Array[int] = [-1, 30, 60, 120, 144, 240]
const FPS_LABELS: Array[String] = ["自动匹配 (-1)", "30 FPS", "60 FPS", "120 FPS", "144 FPS", "240 FPS"]

signal settings_applied
signal closed
signal disconnect_requested
signal quit_game_requested
signal mute_changed(muted: bool)
signal sfx_volume_changed(volume: float)
signal music_off_changed(music_off: bool)
signal music_volume_changed(volume: float)
signal hover_highlight_changed(enabled: bool)
signal check_update_requested(manifest_url: String)
signal debug_flags_changed(show_fps: bool, show_ping: bool, show_net: bool)

var _fs_check: CheckButton = null
var _bl_check: CheckButton = null
var _vsync_opt: OptionButton = null
var _fps_cap_opt: OptionButton = null
var _ekey_check: CheckButton = null
var _hover_hi_check: CheckButton = null
var _tut_check: CheckButton = null
var _nochat_check: CheckButton = null
var _hideui_check: CheckButton = null
var _mute_check: CheckButton = null
var _music_off_check: CheckButton = null
var _sfx_slider: HSlider = null
var _sfx_lbl: Label = null
var _music_slider: HSlider = null
var _music_lbl: Label = null
var _fps_check: CheckButton = null
var _ping_check: CheckButton = null
var _net_check: CheckButton = null
var _manifest_edit: LineEdit = null
var _check_update_btn: Button = null
var _hint_lbl: Label = null
var _close_btn: Button = null
var _disconnect_btn: Button = null
var _quit_btn: Button = null

var _initial_state: Dictionary = {}
var _close_confirm_pending: bool = false
var _disconnect_confirm_pending: bool = false
var _quit_confirm_pending: bool = false
var _suppress_live_signals: bool = false
var _last_emitted_sfx: float = -1.0
var _last_emitted_music_vol: float = -1.0
var _live_sfx_emitted: bool = false
var _live_music_off_emitted: bool = false
var _live_music_vol_emitted: bool = false
var _live_hover_emitted: bool = false
var _initial_sfx_vol: float = 1.0
var _initial_music_off: bool = false
var _initial_music_vol: float = 1.0
var _initial_hover_hi: bool = true


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	grow_horizontal = Control.GROW_DIRECTION_BOTH
	grow_vertical = Control.GROW_DIRECTION_BOTH
	custom_minimum_size = Vector2(520.0, 490.0)
	visible = false
	z_index = 40
	theme = UiTheme.get_theme()
	add_theme_stylebox_override("panel", UiTheme.make_card_style())

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 6)
	add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title: Label = UiTheme.make_label("系统菜单与设置 [ESC]", UiTheme.COLOR_GOLD, 17)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	_close_btn = UiTheme.make_button("返回")
	var _ce: int = _close_btn.pressed.connect(func() -> void: close_panel(false))
	hdr.add_child(_close_btn)

	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	scroll.custom_minimum_size = Vector2(0.0, 290.0)
	vbox.add_child(scroll)

	var opts_box: VBoxContainer = VBoxContainer.new()
	opts_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	opts_box.add_theme_constant_override("separation", 8)
	scroll.add_child(opts_box)

	# Group 1: Display
	var disp_v: VBoxContainer = _make_group_box(opts_box, "画面显示")
	_fs_check = _add_check(disp_v, "全屏模式 (fullscreen)")
	_ce = _fs_check.toggled.connect(_on_fullscreen_toggled)
	_bl_check = _add_check(disp_v, "无边框窗口 (borderless)")
	_vsync_opt = _add_option_row(disp_v, "垂直同步 (countingOnVsync)", VSYNC_LABELS)
	_fps_cap_opt = _add_option_row(disp_v, "目标帧率 (targetFrameRate)", FPS_LABELS)

	# Group 2: Audio
	var audio_v: VBoxContainer = _make_group_box(opts_box, "音频设置")
	_mute_check = _add_check(audio_v, "静音全部音效 (soundEffectsOff)")
	var sfx_row: HBoxContainer = HBoxContainer.new()
	audio_v.add_child(sfx_row)
	_sfx_lbl = UiTheme.make_label("音效音量: 100%", UiTheme.COLOR_CREAM, 13)
	_sfx_lbl.custom_minimum_size = Vector2(128.0, 0.0)
	sfx_row.add_child(_sfx_lbl)
	_sfx_slider = _make_volume_slider(_on_sfx_slider_changed)
	sfx_row.add_child(_sfx_slider)

	_music_off_check = _add_check(audio_v, "关闭背景音乐 (musicOff)")
	_ce = _music_off_check.toggled.connect(_on_music_off_toggled)
	var mus_row: HBoxContainer = HBoxContainer.new()
	audio_v.add_child(mus_row)
	_music_lbl = UiTheme.make_label("音乐音量: 100%", UiTheme.COLOR_CREAM, 13)
	_music_lbl.custom_minimum_size = Vector2(128.0, 0.0)
	mus_row.add_child(_music_lbl)
	_music_slider = _make_volume_slider(_on_music_slider_changed)
	mus_row.add_child(_music_slider)

	# Group 3: Controls & UI
	var ctrl_v: VBoxContainer = _make_group_box(opts_box, "操控与界面")
	_ekey_check = _add_check(ctrl_v, "E 键模拟右键 (eKeyForRightClick)")
	_hover_hi_check = _add_check(ctrl_v, "悬停物体高亮提示 (showMouseOverHighlights)")
	_ce = _hover_hi_check.toggled.connect(_on_hover_hi_toggled)
	_tut_check = _add_check(ctrl_v, "启用新手教程提示 (tutorialEnabled)")
	_nochat_check = _add_check(ctrl_v, "屏蔽玩家聊天 (noChat)")
	_hideui_check = _add_check(ctrl_v, "隐藏游戏 HUD (hideGameUI)")

	# Group 4: Debug & Update
	var dbg_v: VBoxContainer = _make_group_box(opts_box, "调试与更新")
	var dbg_row: HBoxContainer = HBoxContainer.new()
	dbg_v.add_child(dbg_row)
	_fps_check = _add_check(dbg_row, "显示 FPS")
	_ping_check = _add_check(dbg_row, "显示延迟")
	_net_check = _add_check(dbg_row, "显示网络")
	dbg_v.add_child(UiTheme.make_label("增量更新清单地址 (updateManifestUrl)", UiTheme.COLOR_MUTED, 12))
	var man_row: HBoxContainer = HBoxContainer.new()
	man_row.add_theme_constant_override("separation", 6)
	dbg_v.add_child(man_row)
	_manifest_edit = LineEdit.new()
	_manifest_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_manifest_edit.placeholder_text = "留空使用默认通道，或填写 https://.../manifest.json"
	man_row.add_child(_manifest_edit)
	_check_update_btn = UiTheme.make_button("检查更新")
	_ce = _check_update_btn.pressed.connect(_on_check_update_pressed)
	man_row.add_child(_check_update_btn)

	_hint_lbl = UiTheme.make_label("", UiTheme.COLOR_AMBER, 12)
	_hint_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_hint_lbl.custom_minimum_size = Vector2(0.0, 20.0)
	vbox.add_child(_hint_lbl)

	var save_btn: Button = UiTheme.make_button("保存并应用")
	_ce = save_btn.pressed.connect(_on_save_pressed)
	vbox.add_child(save_btn)

	var action_row: HBoxContainer = HBoxContainer.new()
	action_row.add_theme_constant_override("separation", 8)
	vbox.add_child(action_row)
	_disconnect_btn = UiTheme.make_button("返回登录界面 (断开连接)")
	_disconnect_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = _disconnect_btn.pressed.connect(_on_disconnect_pressed)
	action_row.add_child(_disconnect_btn)

	_quit_btn = UiTheme.make_button("退出游戏")
	_quit_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = _quit_btn.pressed.connect(_on_quit_pressed)
	action_row.add_child(_quit_btn)


func _make_group_box(parent: VBoxContainer, title: String) -> VBoxContainer:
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


func _add_check(parent: Container, text_val: String) -> CheckButton:
	var cb: CheckButton = CheckButton.new()
	cb.text = text_val
	parent.add_child(cb)
	return cb


func _add_option_row(parent: Container, label_txt: String, items: Array[String]) -> OptionButton:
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


func _make_volume_slider(on_change: Callable) -> HSlider:
	var sl: HSlider = HSlider.new()
	sl.min_value = 0.0
	sl.max_value = 1.0
	sl.step = 0.05
	sl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var _ce: int = sl.value_changed.connect(on_change)
	return sl


func _select_value(opt: OptionButton, values: Array[int], target: int) -> void:
	for i: int in range(values.size()):
		if values[i] == target:
			opt.selected = i
			return
	opt.selected = 0


func _selected_value(opt: OptionButton, values: Array[int], fallback: int) -> int:
	if opt == null or opt.selected < 0 or opt.selected >= values.size():
		return fallback
	return values[opt.selected]


func _on_fullscreen_toggled(toggled_on: bool) -> void:
	if _bl_check != null:
		_bl_check.disabled = toggled_on


func _on_sfx_slider_changed(v: float) -> void:
	if _sfx_lbl != null:
		_sfx_lbl.text = "音效音量: %d%%" % roundi(v * 100.0)
	if _suppress_live_signals:
		return
	_last_emitted_sfx = v
	_live_sfx_emitted = true
	sfx_volume_changed.emit(v)


func _on_music_off_toggled(toggled_on: bool) -> void:
	if _suppress_live_signals:
		return
	_live_music_off_emitted = true
	music_off_changed.emit(toggled_on)


func _on_music_slider_changed(v: float) -> void:
	if _music_lbl != null:
		_music_lbl.text = "音乐音量: %d%%" % roundi(v * 100.0)
	if _suppress_live_signals:
		return
	_last_emitted_music_vol = v
	_live_music_vol_emitted = true
	music_volume_changed.emit(v)


func _on_hover_hi_toggled(toggled_on: bool) -> void:
	if _suppress_live_signals:
		return
	_live_hover_emitted = true
	hover_highlight_changed.emit(toggled_on)


func _capture_ui_state() -> Dictionary:
	return {
		"fullscreen": _fs_check.button_pressed,
		"borderless": _bl_check.button_pressed,
		"countingOnVsync": _selected_value(_vsync_opt, VSYNC_VALUES, -1),
		"targetFrameRate": _selected_value(_fps_cap_opt, FPS_VALUES, -1),
		"eKeyForRightClick": _ekey_check.button_pressed,
		"showMouseOverHighlights": _hover_hi_check.button_pressed,
		"tutorialEnabled": _tut_check.button_pressed,
		"noChat": _nochat_check.button_pressed,
		"hideGameUI": _hideui_check.button_pressed,
		"soundEffectsOff": _mute_check.button_pressed,
		"soundEffectsLoudness": roundi(_sfx_slider.value * 100.0),
		"musicOff": _music_off_check.button_pressed,
		"musicLoudness": roundi(_music_slider.value * 100.0),
		"showFps": _fps_check.button_pressed,
		"showPing": _ping_check.button_pressed,
		"showNet": _net_check.button_pressed,
		"updateManifestUrl": _manifest_edit.text.strip_edges(),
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


func _set_hint(msg: String) -> void:
	if _hint_lbl != null:
		_hint_lbl.text = msg


func set_update_check_status(text: String) -> void:
	_set_hint(text)


func open_panel(in_game: bool = false, show_fps: bool = false, show_ping: bool = false, show_net: bool = false) -> void:
	ClientSettings.ensure_loaded()
	_suppress_live_signals = true
	_fs_check.button_pressed = ClientSettings.get_int("fullscreen", 0) == 1
	_bl_check.button_pressed = ClientSettings.get_int("borderless", 0) == 1
	_bl_check.disabled = _fs_check.button_pressed
	_select_value(_vsync_opt, VSYNC_VALUES, ClientSettings.get_int("countingOnVsync", -1))
	_select_value(_fps_cap_opt, FPS_VALUES, ClientSettings.get_int("targetFrameRate", -1))
	_ekey_check.button_pressed = ClientSettings.get_int("eKeyForRightClick", 0) == 1
	_hover_hi_check.button_pressed = ClientSettings.get_int("showMouseOverHighlights", 1) == 1
	_tut_check.button_pressed = ClientSettings.get_int("tutorialEnabled", 1) == 1
	_nochat_check.button_pressed = ClientSettings.get_int("noChat", 0) == 1
	_hideui_check.button_pressed = ClientSettings.get_int("hideGameUI", 0) == 1
	_mute_check.button_pressed = ClientSettings.get_int("soundEffectsOff", 0) == 1
	_music_off_check.button_pressed = ClientSettings.get_int("musicOff", 0) == 1
	_fps_check.button_pressed = ClientSettings.get_int("showFps", 1 if show_fps else 0) == 1
	_ping_check.button_pressed = ClientSettings.get_int("showPing", 1 if show_ping else 0) == 1
	_net_check.button_pressed = ClientSettings.get_int("showNet", 1 if show_net else 0) == 1
	var sfx: float = ClientSettings.get_float("soundEffectsLoudness", 1.0)
	_sfx_slider.value = sfx
	_sfx_lbl.text = "音效音量: %d%%" % roundi(sfx * 100.0)
	var mus: float = ClientSettings.get_float("musicLoudness", 1.0)
	_music_slider.value = mus
	_music_lbl.text = "音乐音量: %d%%" % roundi(mus * 100.0)
	_manifest_edit.text = ClientSettings.get_string("updateManifestUrl", "")
	_disconnect_btn.visible = in_game
	_initial_sfx_vol = sfx
	_initial_music_off = _music_off_check.button_pressed
	_initial_music_vol = mus
	_initial_hover_hi = _hover_hi_check.button_pressed
	_last_emitted_sfx = -1.0
	_last_emitted_music_vol = -1.0
	_live_sfx_emitted = false
	_live_music_off_emitted = false
	_live_music_vol_emitted = false
	_live_hover_emitted = false
	_suppress_live_signals = false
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
	if has_unsaved_changes():
		if _live_sfx_emitted:
			sfx_volume_changed.emit(_initial_sfx_vol)
		if _live_music_off_emitted:
			music_off_changed.emit(_initial_music_off)
		if _live_music_vol_emitted:
			music_volume_changed.emit(_initial_music_vol)
		if _live_hover_emitted:
			hover_highlight_changed.emit(_initial_hover_hi)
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
	ClientSettings.set_value("fullscreen", 1 if _fs_check.button_pressed else 0, false)
	ClientSettings.set_value("borderless", 1 if _bl_check.button_pressed else 0, false)
	ClientSettings.set_value("countingOnVsync", _selected_value(_vsync_opt, VSYNC_VALUES, -1), false)
	ClientSettings.set_value("targetFrameRate", _selected_value(_fps_cap_opt, FPS_VALUES, -1), false)
	ClientSettings.set_value("eKeyForRightClick", 1 if _ekey_check.button_pressed else 0, false)
	ClientSettings.set_value("showMouseOverHighlights", 1 if _hover_hi_check.button_pressed else 0, false)
	ClientSettings.set_value("tutorialEnabled", 1 if _tut_check.button_pressed else 0, false)
	ClientSettings.set_value("noChat", 1 if _nochat_check.button_pressed else 0, false)
	ClientSettings.set_value("hideGameUI", 1 if _hideui_check.button_pressed else 0, false)
	ClientSettings.set_value("soundEffectsOff", 1 if _mute_check.button_pressed else 0, false)
	ClientSettings.set_value("soundEffectsLoudness", _sfx_slider.value, false)
	ClientSettings.set_value("musicOff", 1 if _music_off_check.button_pressed else 0, false)
	ClientSettings.set_value("musicLoudness", _music_slider.value, false)
	ClientSettings.set_value("showFps", 1 if _fps_check.button_pressed else 0, false)
	ClientSettings.set_value("showPing", 1 if _ping_check.button_pressed else 0, false)
	ClientSettings.set_value("showNet", 1 if _net_check.button_pressed else 0, false)
	ClientSettings.set_value("updateManifestUrl", _manifest_edit.text.strip_edges(), false)
	var save_err: Error = ClientSettings.save()
	if save_err != OK:
		_set_hint("保存设置失败 (错误码 %d)，请检查写入权限" % save_err)
		return
	var prev_manifest_url: String = str(_initial_state.get("updateManifestUrl", ""))
	var new_manifest_url: String = _manifest_edit.text.strip_edges()
	ClientSettings.apply_runtime()
	_initial_state = _capture_ui_state()
	mute_changed.emit(_mute_check.button_pressed)
	if not _live_sfx_emitted or absf(_sfx_slider.value - _last_emitted_sfx) > 0.0001:
		sfx_volume_changed.emit(_sfx_slider.value)
	if not _live_music_off_emitted:
		music_off_changed.emit(_music_off_check.button_pressed)
	if not _live_music_vol_emitted or absf(_music_slider.value - _last_emitted_music_vol) > 0.0001:
		music_volume_changed.emit(_music_slider.value)
	if not _live_hover_emitted:
		hover_highlight_changed.emit(_hover_hi_check.button_pressed)
	debug_flags_changed.emit(_fps_check.button_pressed, _ping_check.button_pressed, _net_check.button_pressed)
	settings_applied.emit()
	if new_manifest_url != prev_manifest_url:
		check_update_requested.emit(new_manifest_url)
	close_panel(true)


func _on_check_update_pressed() -> void:
	var url: String = _manifest_edit.text.strip_edges() if _manifest_edit != null else ""
	ClientSettings.set_value("updateManifestUrl", url, true)
	if not _initial_state.is_empty():
		_initial_state["updateManifestUrl"] = url
	_set_hint("正在检查更新...")
	check_update_requested.emit(url)
