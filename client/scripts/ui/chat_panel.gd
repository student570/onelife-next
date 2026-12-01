class_name ChatPanel
extends PanelContainer
## Bottom-left chat log & input box using safe RichTextLabel.push_color/add_text (no BBCode).

const UiThemeScript = preload("res://scripts/ui/ui_theme.gd")
const MAX_LOG_LINES: int = 200

signal chat_submitted(text: String)

var _log: RichTextLabel = null
var _input: LineEdit = null
var _messages: Array[Dictionary] = []


func _init() -> void:
	set_anchors_preset(Control.PRESET_BOTTOM_LEFT)
	offset_left = 12.0
	offset_top = -212.0
	offset_right = 432.0
	offset_bottom = -12.0
	add_theme_stylebox_override("panel", UiThemeScript.make_panel_style(UiThemeScript.COLOR_WALNUT_SOFT))

	var vbox: VBoxContainer = VBoxContainer.new()
	add_child(vbox)

	_log = RichTextLabel.new()
	_log.bbcode_enabled = false
	_log.scroll_following = true
	_log.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_log.add_theme_color_override("default_color", UiThemeScript.COLOR_CREAM)
	vbox.add_child(_log)

	var hbox: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hbox)

	_input = LineEdit.new()
	_input.max_length = 512
	_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_input.placeholder_text = "Enter 说话 | /命令 (管理员)"
	_input.text_submitted.connect(_on_text_submitted)
	hbox.add_child(_input)

	var send_btn: Button = UiThemeScript.make_button("发送")
	send_btn.pressed.connect(func() -> void: _on_text_submitted(_input.text))
	hbox.add_child(send_btn)


func _on_text_submitted(raw: String) -> void:
	var txt: String = raw.strip_edges()
	if txt != "":
		chat_submitted.emit(txt)
	_input.text = ""
	_input.release_focus()


func append_chat(msg: Dictionary) -> void:
	if _messages.size() >= MAX_LOG_LINES:
		_messages.pop_front()
		if _log.get_paragraph_count() > 0:
			_log.remove_paragraph(0)
	_messages.append(msg)
	var speaker: String = str(msg.get("speaker_name", ""))
	var text: String = str(msg.get("text", ""))
	var is_sys: bool = bool(msg.get("is_system", false))
	var is_curse: bool = bool(msg.get("is_curse", false))
	var color: Color = UiThemeScript.COLOR_CREAM
	var line: String = "%s: %s" % [speaker, text]
	if is_curse:
		color = UiThemeScript.COLOR_CRIMSON
		line = "[诅咒] %s: %s" % [speaker, text]
	elif is_sys:
		color = UiThemeScript.COLOR_AMBER
		line = "[系统] %s" % text
	_log.push_color(color)
	_log.add_text(line + "\n")
	_log.pop()


func get_message_count() -> int:
	return _messages.size()


func get_log_text() -> String:
	return _log.get_parsed_text() if _log != null else ""


func is_input_focused() -> bool:
	return _input != null and _input.has_focus()


func focus_input() -> void:
	if _input != null:
		_input.grab_focus()


func unfocus_input() -> void:
	if _input != null:
		_input.release_focus()


func clear_log() -> void:
	_messages.clear()
	if _log != null:
		_log.clear()
