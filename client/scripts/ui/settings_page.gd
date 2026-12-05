class_name SettingsPage
extends PanelContainer
## Grouped in-game system menu & login settings modal (display, audio, controls, debug & updates).

const VSYNC_VALUES: Array[int] = [-1, 0, 1, 2]
const VSYNC_LABELS: Array[String] = ["自动默认", "关闭", "开启垂直同步", "自适应垂直同步"]
const FPS_VALUES: Array[int] = [-1, 30, 60, 120, 144, 240]
const FPS_LABELS: Array[String] = ["自动匹配", "30 FPS", "60 FPS", "120 FPS", "144 FPS", "240 FPS"]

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
signal replay_tutorial_requested(mode: int)

var _fs_check: CheckButton = null
var _bl_check: CheckButton = null
var _vsync_opt: OptionButton = null
var _fps_cap_opt: OptionButton = null
var _ekey_check: CheckButton = null
var _hover_hi_check: CheckButton = null
var _tut_check: CheckButton = null
var _tut_status_lbl: Label = null
var _replay_tut_btn: Button = null
var _replay_tut2_btn: Button = null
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
var _scroll: ScrollContainer = null
var _disconnect_btn: Button = null
var _quit_btn: Button = null

var _initial_state: Dictionary = {}
var _close_confirm_pending: bool = false
var _disconnect_confirm_pending: bool = false
var _quit_confirm_pending: bool = false
var _suppress_live_signals: bool = false
var _last_emitted_sfx: float = -1.0
var _last_emitted_music_vol: float = -1.0
var _live_mute_emitted: bool = false
var _live_sfx_emitted: bool = false
var _live_music_off_emitted: bool = false
var _live_music_vol_emitted: bool = false
var _live_hover_emitted: bool = false
var _initial_muted: bool = false
var _initial_sfx_vol: float = 1.0
var _initial_music_off: bool = false
var _initial_music_vol: float = 1.0
var _initial_hover_hi: bool = true


func _init() -> void:
	SettingsPageBuilder.build_ui(self)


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


func _on_mute_toggled(toggled_on: bool) -> void:
	if _suppress_live_signals:
		return
	_live_mute_emitted = true
	mute_changed.emit(toggled_on)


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


func adapt_to_viewport(vp_size: Vector2) -> void:
	if vp_size.x <= 0.0 or vp_size.y <= 0.0:
		return
	var avail: Vector2 = vp_size - Vector2(32.0, 32.0)
	var target_w: float = clampf(520.0, 240.0, maxf(240.0, avail.x))
	var target_h: float = clampf(490.0, 240.0, maxf(240.0, avail.y))
	custom_minimum_size = Vector2(target_w, target_h)
	offset_left = -target_w * 0.5
	offset_right = target_w * 0.5
	offset_top = -target_h * 0.5
	offset_bottom = target_h * 0.5
	if _scroll != null:
		_scroll.custom_minimum_size = Vector2(0.0, clampf(target_h - 200.0, 120.0, 290.0))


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
	if _tut_status_lbl != null:
		var tut_done: bool = ClientSettings.get_int("tutorialDone", 0) == 1
		_tut_status_lbl.text = "新手教程状态: 已完成" if tut_done else "新手教程状态: 未完成"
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
	_initial_muted = _mute_check.button_pressed
	_initial_sfx_vol = sfx
	_initial_music_off = _music_off_check.button_pressed
	_initial_music_vol = mus
	_initial_hover_hi = _hover_hi_check.button_pressed
	_last_emitted_sfx = -1.0
	_last_emitted_music_vol = -1.0
	_live_mute_emitted = false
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
		if _live_mute_emitted:
			mute_changed.emit(_initial_muted)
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


func _on_replay_tutorial_pressed(mode: int = 1) -> void:
	close_panel(true)
	replay_tutorial_requested.emit(clampi(mode, 1, 2))
