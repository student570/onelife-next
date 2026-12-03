class_name ChatPanel
extends PanelContainer
## Bottom-left chat log & input box using safe RichTextLabel.push_color/add_text (no BBCode).

const MAX_LOG_LINES: int = 200
const MAX_HISTORY: int = 50
const MAX_BLACKLIST: int = 200

signal chat_submitted(text: String)

var _log: RichTextLabel = null
var _input: LineEdit = null
var _messages: Array[Dictionary] = []
var _history: Array[String] = []
var _history_idx: int = 0
var _draft_text: String = ""
var _no_chat: bool = false
var _blacklist: Array[String] = []

func _init() -> void:
	set_anchors_preset(Control.PRESET_BOTTOM_LEFT)
	offset_left = 12.0
	offset_top = -308.0
	offset_right = 400.0
	offset_bottom = -108.0
	add_theme_stylebox_override("panel", UiTheme.make_panel_style(UiTheme.COLOR_WALNUT_SOFT))

	var vbox: VBoxContainer = VBoxContainer.new()
	add_child(vbox)

	_log = RichTextLabel.new()
	_log.bbcode_enabled = false
	_log.selection_enabled = true
	_log.scroll_following = true
	_log.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_log.add_theme_color_override("default_color", UiTheme.COLOR_CREAM)
	vbox.add_child(_log)

	var hbox: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hbox)

	_input = LineEdit.new()
	_input.max_length = 512
	_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_input.placeholder_text = "Enter 说话 | ↑↓ 历史 | /命令"
	var _ce: int = _input.text_submitted.connect(_on_text_submitted)
	_ce = _input.gui_input.connect(_on_input_gui_input)
	hbox.add_child(_input)

	var send_btn: Button = UiTheme.make_button("发送")
	_ce = send_btn.pressed.connect(func() -> void: _on_text_submitted(_input.text))
	hbox.add_child(send_btn)

func _on_input_gui_input(event: InputEvent) -> void:
	if event is InputEventKey:
		var kev: InputEventKey = event as InputEventKey
		if not kev.pressed or kev.echo:
			return
		if kev.keycode == KEY_UP and not _history.is_empty():
			if _history_idx == _history.size():
				_draft_text = _input.text
			_history_idx = maxi(0, _history_idx - 1)
			_input.text = _history[_history_idx]
			_input.caret_column = _input.text.length()
			_input.accept_event()
		elif kev.keycode == KEY_DOWN and not _history.is_empty():
			if _history_idx < _history.size():
				_history_idx = mini(_history.size(), _history_idx + 1)
				_input.text = _history[_history_idx] if _history_idx < _history.size() else _draft_text
				_input.caret_column = _input.text.length()
			_input.accept_event()

func _on_text_submitted(raw: String) -> void:
	var txt: String = raw.strip_edges()
	if txt != "":
		if _history.is_empty() or _history[_history.size() - 1] != txt:
			_history.append(txt)
			if _history.size() > MAX_HISTORY:
				var _drop_h: Variant = _history.pop_front()
		_history_idx = _history.size()
		chat_submitted.emit(txt)
	_draft_text = ""
	_input.text = ""
	_input.release_focus()

func set_no_chat(enabled: bool) -> void:
	_no_chat = enabled

func toggle_blacklist(name_or_id: String) -> bool:
	var key: String = name_or_id.strip_edges().to_lower()
	if key == "":
		return false
	var idx: int = _blacklist.find(key)
	if idx >= 0:
		_blacklist.remove_at(idx)
		return false
	if _blacklist.size() >= MAX_BLACKLIST:
		var _drop_b: Variant = _blacklist.pop_front()
	_blacklist.append(key)
	return true

func is_message_blocked(msg: Dictionary) -> bool:
	var is_sys: bool = bool(msg.get("is_system", false))
	if is_sys:
		return false
	if _no_chat:
		return true
	var speaker: String = str(msg.get("speaker_name", "")).strip_edges().to_lower()
	if speaker != "" and _blacklist.has(speaker):
		return true
	var speaker_eid: int = int(msg.get("speaker_entity_id", 0))
	if speaker_eid > 0 and _blacklist.has(str(speaker_eid)):
		return true
	return false

func append_chat(msg: Dictionary) -> void:
	if is_message_blocked(msg):
		return
	var is_sys: bool = bool(msg.get("is_system", false))
	var speaker: String = str(msg.get("speaker_name", "")).strip_edges()
	_messages.append(msg)
	while _messages.size() > MAX_LOG_LINES:
		var _drop_m: Variant = _messages.pop_front()
	var text: String = str(msg.get("text", ""))
	var is_curse: bool = bool(msg.get("is_curse", false))
	var is_err: bool = bool(msg.get("is_error", false))
	var color: Color = UiTheme.COLOR_CREAM
	var line: String = ("%s: %s" % [speaker, text]) if speaker != "" else text
	if is_curse:
		color = UiTheme.COLOR_CRIMSON
		line = ("[诅咒] %s: %s" % [speaker, text]) if speaker != "" else ("[诅咒] %s" % text)
	elif is_sys:
		color = UiTheme.COLOR_CRIMSON if is_err else UiTheme.COLOR_AMBER
		line = "[系统] %s" % text
	for seg: String in line.split("\n"):
		_log.push_color(color)
		_log.add_text(seg)
		_log.pop()
		_log.newline()
	while _log.get_paragraph_count() > MAX_LOG_LINES:
		if not _log.remove_paragraph(0):
			break

func reset() -> void:
	clear_log()
	if _input != null:
		_input.text = ""
		_input.release_focus()
	visible = false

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

func adapt_to_viewport(vp_size: Vector2) -> void:
	if vp_size.x <= 0.0 or vp_size.y <= 0.0:
		return
	offset_left = 12.0
	if vp_size.x < 1100.0:
		offset_top = -356.0
		offset_bottom = -176.0
		offset_right = minf(360.0, vp_size.x * 0.36)
	else:
		offset_top = -308.0
		offset_bottom = -108.0
		offset_right = 400.0

func clear_log() -> void:
	_messages.clear()
	_history.clear()
	_history_idx = 0
	_draft_text = ""
	_blacklist.clear()
	if _log != null:
		_log.clear()
