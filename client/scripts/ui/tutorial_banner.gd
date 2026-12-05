class_name TutorialBanner
extends Control
## Non-blocking tutorial guidance overlay with top banner card, shortcut bar, and centered completion modal.

signal exit_tutorial_requested
signal enter_main_world_requested
signal restart_tutorial_requested
signal next_tutorial_requested

const SHORTCUT_BAR_TEXT: String = "快捷操作：左键移动/拿取 · 右键放下/交互 · WASD 行走 · E 拾取 · Q 放下 · T 配方"
const RESTART_CONFIRM_TIMEOUT_MS: int = 3000

var _banner_card: PanelContainer = null
var _complete_modal: PanelContainer = null
var _title_lbl: Label = null
var _body_lbl: Label = null
var _shortcut_lbl: Label = null
var _restart_btn: Button = null
var _exit_btn: Button = null
var _enter_main_btn: Button = null
var _modal_title_lbl: Label = null
var _modal_body_lbl: Label = null
var _modal_enter_main_btn: Button = null
var _modal_next_tut_btn: Button = null
var _modal_stay_btn: Button = null

var _active: bool = false
var _map_name: String = ""
var _step_tag: String = ""
var _completed: bool = false
var _completion_modal_shown: bool = false
var _restart_confirm_until_ms: int = 0


func _init() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	z_index = 10
	visible = false
	theme = UiTheme.get_theme()
	_build_banner_card()
	_build_completion_modal()
	_apply_style(false)


func _process(_delta: float) -> void:
	if _restart_confirm_until_ms > 0 and Time.get_ticks_msec() >= _restart_confirm_until_ms:
		_reset_restart_confirm()


func _build_banner_card() -> void:
	_banner_card = PanelContainer.new()
	_banner_card.anchor_left = 0.5
	_banner_card.anchor_right = 0.5
	_banner_card.anchor_top = 0.0
	_banner_card.anchor_bottom = 0.0
	_banner_card.offset_left = -280.0
	_banner_card.offset_right = 280.0
	_banner_card.offset_top = 108.0
	_banner_card.offset_bottom = 208.0
	_banner_card.grow_horizontal = Control.GROW_DIRECTION_BOTH
	_banner_card.grow_vertical = Control.GROW_DIRECTION_END
	_banner_card.custom_minimum_size = Vector2(560.0, 0.0)
	_banner_card.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_banner_card)

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.mouse_filter = Control.MOUSE_FILTER_IGNORE
	vbox.add_theme_constant_override("separation", 5)
	_banner_card.add_child(vbox)

	var top_row: HBoxContainer = HBoxContainer.new()
	top_row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	top_row.add_theme_constant_override("separation", 8)
	vbox.add_child(top_row)

	_title_lbl = UiTheme.make_label("新手教程", UiTheme.COLOR_GOLD, 14)
	_title_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_title_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	top_row.add_child(_title_lbl)

	_enter_main_btn = UiTheme.make_button("进入正式世界")
	_enter_main_btn.visible = false
	_enter_main_btn.mouse_filter = Control.MOUSE_FILTER_STOP
	_enter_main_btn.focus_mode = Control.FOCUS_NONE
	_enter_main_btn.add_theme_color_override("font_color", UiTheme.COLOR_MINT)
	var _ce1: int = _enter_main_btn.pressed.connect(_on_enter_main_pressed)
	top_row.add_child(_enter_main_btn)

	_restart_btn = UiTheme.make_button("重新开始")
	_restart_btn.mouse_filter = Control.MOUSE_FILTER_STOP
	_restart_btn.focus_mode = Control.FOCUS_NONE
	var _ce2: int = _restart_btn.pressed.connect(_on_restart_pressed)
	top_row.add_child(_restart_btn)

	_exit_btn = UiTheme.make_button("退出教程")
	_exit_btn.mouse_filter = Control.MOUSE_FILTER_STOP
	_exit_btn.focus_mode = Control.FOCUS_NONE
	var _ce3: int = _exit_btn.pressed.connect(_on_exit_pressed)
	top_row.add_child(_exit_btn)

	_body_lbl = UiTheme.make_label(TutorialTexts.DEFAULT_WELCOME_TEXT, UiTheme.COLOR_CREAM, 13)
	_body_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_body_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_body_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	vbox.add_child(_body_lbl)

	_shortcut_lbl = UiTheme.make_label(SHORTCUT_BAR_TEXT, UiTheme.COLOR_MUTED, 11)
	_shortcut_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_shortcut_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_shortcut_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	vbox.add_child(_shortcut_lbl)


func _build_completion_modal() -> void:
	_complete_modal = PanelContainer.new()
	_complete_modal.anchor_left = 0.5
	_complete_modal.anchor_right = 0.5
	_complete_modal.anchor_top = 0.5
	_complete_modal.anchor_bottom = 0.5
	_complete_modal.offset_left = -230.0
	_complete_modal.offset_right = 230.0
	_complete_modal.offset_top = -125.0
	_complete_modal.offset_bottom = 125.0
	_complete_modal.grow_horizontal = Control.GROW_DIRECTION_BOTH
	_complete_modal.grow_vertical = Control.GROW_DIRECTION_BOTH
	_complete_modal.custom_minimum_size = Vector2(460.0, 0.0)
	_complete_modal.visible = false
	_complete_modal.mouse_filter = Control.MOUSE_FILTER_STOP
	_complete_modal.z_index = 20
	_complete_modal.add_theme_stylebox_override(
		"panel", UiTheme.make_card_style(Color(0.11, 0.22, 0.14, 0.96), UiTheme.COLOR_MINT, 2, 10, 14)
	)
	add_child(_complete_modal)

	var mv: VBoxContainer = VBoxContainer.new()
	mv.add_theme_constant_override("separation", 10)
	_complete_modal.add_child(mv)

	_modal_title_lbl = UiTheme.make_label("基础新手教程 · 已通关！", UiTheme.COLOR_MINT, 18)
	_modal_title_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	mv.add_child(_modal_title_lbl)

	_modal_body_lbl = UiTheme.make_label(TutorialTexts.DEFAULT_COMPLETED_TEXT, UiTheme.COLOR_CREAM, 13)
	_modal_body_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_modal_body_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	mv.add_child(_modal_body_lbl)

	var btn_box: VBoxContainer = VBoxContainer.new()
	btn_box.add_theme_constant_override("separation", 8)
	mv.add_child(btn_box)

	_modal_enter_main_btn = UiTheme.make_button("进入正式世界")
	_modal_enter_main_btn.mouse_filter = Control.MOUSE_FILTER_STOP
	_modal_enter_main_btn.focus_mode = Control.FOCUS_NONE
	_modal_enter_main_btn.custom_minimum_size = Vector2(0.0, 34.0)
	_modal_enter_main_btn.add_theme_color_override("font_color", UiTheme.COLOR_MINT)
	var _ce4: int = _modal_enter_main_btn.pressed.connect(_on_modal_enter_main_pressed)
	btn_box.add_child(_modal_enter_main_btn)

	_modal_next_tut_btn = UiTheme.make_button("体验进阶教程")
	_modal_next_tut_btn.mouse_filter = Control.MOUSE_FILTER_STOP
	_modal_next_tut_btn.focus_mode = Control.FOCUS_NONE
	_modal_next_tut_btn.custom_minimum_size = Vector2(0.0, 32.0)
	_modal_next_tut_btn.add_theme_color_override("font_color", UiTheme.COLOR_GOLD)
	var _ce5: int = _modal_next_tut_btn.pressed.connect(_on_modal_next_tut_pressed)
	btn_box.add_child(_modal_next_tut_btn)

	_modal_stay_btn = UiTheme.make_button("留在本关继续练习")
	_modal_stay_btn.mouse_filter = Control.MOUSE_FILTER_STOP
	_modal_stay_btn.focus_mode = Control.FOCUS_NONE
	_modal_stay_btn.custom_minimum_size = Vector2(0.0, 30.0)
	var _ce6: int = _modal_stay_btn.pressed.connect(close_completion_modal)
	btn_box.add_child(_modal_stay_btn)


func _apply_style(is_completed: bool) -> void:
	if _banner_card == null:
		return
	var border_col: Color = UiTheme.COLOR_MINT if is_completed else UiTheme.COLOR_GOLD
	var bg_col: Color = Color(0.11, 0.22, 0.14, 0.94) if is_completed else Color(0.16, 0.11, 0.07, 0.92)
	_banner_card.add_theme_stylebox_override("panel", UiTheme.make_card_style(bg_col, border_col, 2, 8, 10))


func _refresh_title_label() -> void:
	if _title_lbl == null:
		return
	var map_disp: String = TutorialTexts.get_map_display_name(_map_name)
	var prog: String = TutorialTexts.get_step_progress_label(_step_tag, _map_name, _completed)
	_title_lbl.text = "%s · %s" % [map_disp, prog]
	_title_lbl.add_theme_color_override("font_color", UiTheme.COLOR_MINT if _completed else UiTheme.COLOR_GOLD)


func _sync_parent_modal_backdrop() -> void:
	var p: Node = get_parent()
	if p is HudPanel:
		HudModalCoordinator.update_modal_backdrop(p as HudPanel)


func _reset_restart_confirm() -> void:
	_restart_confirm_until_ms = 0
	if _restart_btn != null:
		_restart_btn.text = "重新开始"
		if _restart_btn.has_theme_color_override("font_color"):
			_restart_btn.remove_theme_color_override("font_color")


func set_tutorial_active(active: bool, map_name: String = "") -> void:
	_active = active
	_map_name = map_name.strip_edges()
	_completed = false
	_step_tag = ""
	_completion_modal_shown = false
	_reset_restart_confirm()
	if _complete_modal != null:
		_complete_modal.visible = false
	if not active:
		visible = false
		if _enter_main_btn != null:
			_enter_main_btn.visible = false
		_apply_style(false)
		_sync_parent_modal_backdrop()
		return
	_apply_style(false)
	_refresh_title_label()
	if _body_lbl != null:
		_body_lbl.text = TutorialTexts.get_step_text("", _map_name)
	if _enter_main_btn != null:
		_enter_main_btn.visible = false
	visible = ClientSettings.get_int("hideGameUI", 0) == 0
	_sync_parent_modal_backdrop()


func apply_tutorial_state(step_tag: String, completed: bool, message: String = "") -> void:
	_step_tag = step_tag.strip_edges()
	var became_completed: bool = completed or _step_tag.to_lower().ends_with("done")
	if became_completed:
		_completed = true
		ClientSettings.ensure_loaded()
		ClientSettings.set_value("tutorialDone", 1, true)
	if not _active:
		_active = true
	visible = ClientSettings.get_int("hideGameUI", 0) == 0
	_apply_style(_completed)
	_refresh_title_label()
	var body_text: String = ""
	var clean_msg: String = message.strip_edges()
	if _completed:
		body_text = clean_msg if clean_msg != "" else TutorialTexts.get_step_text(_step_tag if _step_tag != "" else "tutorial 21 done", _map_name)
	elif clean_msg != "":
		body_text = clean_msg
	elif _step_tag != "":
		body_text = TutorialTexts.get_step_text(_step_tag, _map_name)
	else:
		body_text = TutorialTexts.get_step_text("", _map_name)
	if _body_lbl != null:
		_body_lbl.text = body_text
	if _enter_main_btn != null:
		_enter_main_btn.visible = _completed
	if _completed and not _completion_modal_shown and _complete_modal != null:
		_completion_modal_shown = true
		if _modal_title_lbl != null:
			_modal_title_lbl.text = "%s · 已通关！" % TutorialTexts.get_map_display_name(_map_name)
		if _modal_body_lbl != null:
			_modal_body_lbl.text = body_text
		if _modal_next_tut_btn != null:
			_modal_next_tut_btn.visible = _map_name.strip_edges().to_lower() != "tutorial2"
		_complete_modal.visible = true
		_sync_parent_modal_backdrop()


func adapt_to_viewport(vp_size: Vector2) -> void:
	if vp_size.x <= 0.0:
		return
	if _banner_card != null:
		var is_compact: bool = vp_size.x < 1600.0
		var target_w: float = clampf(560.0, 320.0, maxf(320.0, vp_size.x - 40.0)) if is_compact else clampf(620.0, 320.0, maxf(320.0, vp_size.x - 240.0))
		var top_y: float = 108.0 if is_compact else 10.0
		_banner_card.custom_minimum_size = Vector2(target_w, 0.0)
		_banner_card.offset_left = -target_w * 0.5
		_banner_card.offset_right = target_w * 0.5
		_banner_card.offset_top = top_y
		_banner_card.offset_bottom = top_y + 100.0
	if _complete_modal != null:
		var modal_w: float = clampf(460.0, 320.0, maxf(320.0, vp_size.x - 40.0))
		_complete_modal.custom_minimum_size = Vector2(modal_w, 0.0)
		_complete_modal.offset_left = -modal_w * 0.5
		_complete_modal.offset_right = modal_w * 0.5


func is_tutorial_active() -> bool:
	return _active


func is_tutorial_completed() -> bool:
	return _completed


func is_completion_modal_open() -> bool:
	return visible and _complete_modal != null and _complete_modal.visible


func close_completion_modal() -> void:
	if _complete_modal != null:
		_complete_modal.visible = false
	_sync_parent_modal_backdrop()


func get_current_step_tag() -> String:
	return _step_tag


func get_display_text() -> String:
	return _body_lbl.text if _body_lbl != null else ""


func _on_exit_pressed() -> void:
	_reset_restart_confirm()
	close_completion_modal()
	exit_tutorial_requested.emit()


func _on_restart_pressed() -> void:
	var now_ms: int = Time.get_ticks_msec()
	if _restart_confirm_until_ms <= 0 or now_ms >= _restart_confirm_until_ms:
		_restart_confirm_until_ms = now_ms + RESTART_CONFIRM_TIMEOUT_MS
		if _restart_btn != null:
			_restart_btn.text = "确认重开？"
			_restart_btn.add_theme_color_override("font_color", UiTheme.COLOR_GOLD)
		return
	_reset_restart_confirm()
	close_completion_modal()
	restart_tutorial_requested.emit()


func _on_enter_main_pressed() -> void:
	_reset_restart_confirm()
	close_completion_modal()
	enter_main_world_requested.emit()


func _on_modal_enter_main_pressed() -> void:
	_reset_restart_confirm()
	close_completion_modal()
	enter_main_world_requested.emit()


func _on_modal_next_tut_pressed() -> void:
	_reset_restart_confirm()
	close_completion_modal()
	next_tutorial_requested.emit()
