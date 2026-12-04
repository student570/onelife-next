class_name AdminPanel
extends PanelContainer
## Admin-only console panel (F1 toggle) using safe push_color/add_text (no BBCode).

const MAX_LOG_LINES: int = 200
const MAX_HISTORY: int = 50
const DANGEROUS_CMDS: Array[String] = ["/ban", "/kick"]

signal admin_cmd_requested(raw_command: String)

var _log: RichTextLabel = null
var _input: LineEdit = null
var _is_admin: bool = false
var _pending_confirm_cmd: String = ""
var _history: Array[String] = []
var _history_idx: int = 0
var _draft_text: String = ""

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
	add_theme_stylebox_override("panel", UiTheme.make_card_style())

	var vbox: VBoxContainer = VBoxContainer.new()
	add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title: Label = UiTheme.make_label("管理员控制台 [F1]", UiTheme.COLOR_AMBER, 16)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	var close_btn: Button = UiTheme.make_button("X")
	close_btn.focus_mode = Control.FOCUS_NONE
	var _ce: int = close_btn.pressed.connect(func() -> void: set_panel_visible(false))
	hdr.add_child(close_btn)

	_log = RichTextLabel.new()
	_log.bbcode_enabled = false
	_log.selection_enabled = true
	_log.focus_mode = Control.FOCUS_NONE
	_log.scroll_following = true
	_log.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_log.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_log.add_theme_font_size_override("normal_font_size", 13)
	_log.add_theme_constant_override("line_separation", 2)
	vbox.add_child(_log)

	var hbox: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hbox)
	_input = LineEdit.new()
	_input.max_length = 512
	_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_input.placeholder_text = "/help /who /pos /tp /vog ..."
	_ce = _input.text_submitted.connect(_on_submit)
	_ce = _input.gui_input.connect(_on_input_gui_input)
	hbox.add_child(_input)
	var run_btn: Button = UiTheme.make_button("执行")
	run_btn.focus_mode = Control.FOCUS_NONE
	_ce = run_btn.pressed.connect(func() -> void: _on_submit(_input.text))
	hbox.add_child(run_btn)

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

func set_admin_enabled(enabled: bool) -> void:
	_is_admin = enabled
	if not enabled:
		_pending_confirm_cmd = ""
		visible = false
		if _input != null:
			_input.release_focus()

func set_panel_visible(open: bool) -> void:
	if open and not _is_admin:
		return
	visible = open
	if not visible:
		_pending_confirm_cmd = ""
	if _input != null:
		if visible:
			_input.grab_focus()
		else:
			_input.release_focus()

func toggle_panel() -> void:
	if _is_admin:
		set_panel_visible(not visible)
	elif visible:
		set_panel_visible(false)

func _normalize_cmd(raw: String) -> String:
	var cmd: String = raw.replace("\u3000", " ").replace("\t", " ").replace("\n", " ").replace("\r", " ").strip_edges()
	if cmd == "":
		return ""
	if cmd.begins_with("／"):
		cmd = "/" + cmd.substr(1)
	elif not cmd.begins_with("/"):
		cmd = "/" + cmd
	return cmd

func _is_dangerous_cmd(cmd: String) -> bool:
	var norm: String = _normalize_cmd(cmd)
	var parts: PackedStringArray = norm.split(" ", false)
	if parts.is_empty():
		return false
	return DANGEROUS_CMDS.has(parts[0].to_lower())

func _append_log_line(txt: String, color: Color) -> void:
	if _log == null:
		return
	for seg: String in txt.split("\n"):
		_log.push_color(color)
		_log.add_text(seg)
		_log.pop()
		_log.newline()
	while _log.get_paragraph_count() > MAX_LOG_LINES:
		if not _log.remove_paragraph(0):
			break

func _on_submit(raw: String) -> void:
	if not _is_admin:
		_pending_confirm_cmd = ""
		if _input != null:
			_input.text = ""
			_input.release_focus()
		return
	var cmd: String = _normalize_cmd(raw)
	if cmd == "":
		_pending_confirm_cmd = ""
		_draft_text = ""
		_input.text = ""
		_input.release_focus()
		return
	if _is_dangerous_cmd(cmd):
		if _pending_confirm_cmd != cmd:
			_pending_confirm_cmd = cmd
			_append_log_line("[警告] 高危命令，请再次回车确认执行: %s" % cmd, UiTheme.COLOR_AMBER)
			_input.text = cmd
			_input.caret_column = cmd.length()
			_input.grab_focus()
			return
		_pending_confirm_cmd = ""
	else:
		_pending_confirm_cmd = ""
	if _history.is_empty() or _history[_history.size() - 1] != cmd:
		_history.append(cmd)
		if _history.size() > MAX_HISTORY:
			var _drop_h: Variant = _history.pop_front()
	_history_idx = _history.size()
	_draft_text = ""
	admin_cmd_requested.emit(cmd)
	_input.text = ""
	_input.release_focus()

func append_response(msg: Dictionary) -> void:
	var ok: bool = bool(msg.get("ok", false))
	var txt: String = str(msg.get("text", ""))
	var color: Color = UiTheme.COLOR_MINT if ok else UiTheme.COLOR_CRIMSON
	_append_log_line(txt, color)

func clear_log() -> void:
	_pending_confirm_cmd = ""
	if _log != null:
		_log.clear()

func reset() -> void:
	clear_log()
	_history.clear()
	_history_idx = 0
	_draft_text = ""
	if _input != null:
		_input.text = ""
		_input.release_focus()
	set_admin_enabled(false)

func get_log_text() -> String:
	return _log.get_parsed_text() if _log != null else ""
