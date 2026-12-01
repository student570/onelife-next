class_name AdminPanel
extends PanelContainer
## Admin-only console panel (F1 toggle) using safe push_color/add_text (no BBCode).

const UiThemeScript = preload("res://scripts/ui/ui_theme.gd")
const MAX_LOG_LINES: int = 200

signal admin_cmd_requested(raw_command: String)

var _log: RichTextLabel = null
var _input: LineEdit = null
var _is_admin: bool = false
var _line_count: int = 0


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	offset_left = -240.0
	offset_right = 240.0
	offset_top = -130.0
	offset_bottom = 130.0
	visible = false
	add_theme_stylebox_override("panel", UiThemeScript.make_panel_style())

	var vbox: VBoxContainer = VBoxContainer.new()
	add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title: Label = UiThemeScript.make_label("管理员控制台 [F1]", UiThemeScript.COLOR_AMBER, 16)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	var close_btn: Button = UiThemeScript.make_button("X")
	close_btn.pressed.connect(func() -> void:
		visible = false
		if _input != null:
			_input.release_focus()
	)
	hdr.add_child(close_btn)

	_log = RichTextLabel.new()
	_log.bbcode_enabled = false
	_log.scroll_following = true
	_log.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vbox.add_child(_log)

	var hbox: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hbox)
	_input = LineEdit.new()
	_input.max_length = 512
	_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_input.placeholder_text = "/help /who /pos /tp /vog ..."
	_input.text_submitted.connect(_on_submit)
	hbox.add_child(_input)
	var run_btn: Button = UiThemeScript.make_button("执行")
	run_btn.pressed.connect(func() -> void: _on_submit(_input.text))
	hbox.add_child(run_btn)


func set_admin_enabled(enabled: bool) -> void:
	_is_admin = enabled
	if not enabled:
		visible = false


func toggle_panel() -> void:
	if _is_admin:
		visible = not visible
		if _input != null:
			if visible:
				_input.grab_focus()
			else:
				_input.release_focus()


func _on_submit(raw: String) -> void:
	var cmd: String = raw.strip_edges()
	if cmd != "":
		admin_cmd_requested.emit(cmd)
	_input.text = ""
	_input.release_focus()


func append_response(msg: Dictionary) -> void:
	if _line_count >= MAX_LOG_LINES:
		if _log.get_paragraph_count() > 0:
			_log.remove_paragraph(0)
	else:
		_line_count += 1
	var ok: bool = bool(msg.get("ok", false))
	var txt: String = str(msg.get("text", ""))
	var color: Color = UiThemeScript.COLOR_MINT if ok else UiThemeScript.COLOR_CRIMSON
	_log.push_color(color)
	_log.add_text(txt + "\n")
	_log.pop()


func clear_log() -> void:
	_line_count = 0
	if _log != null:
		_log.clear()


func get_log_text() -> String:
	return _log.get_parsed_text() if _log != null else ""
