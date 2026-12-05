class_name ChatPanel
extends PanelContainer
## Bottom-left hideable chat log & input box using safe RichTextLabel.push_color/add_text (no BBCode).

const MAX_LOG_LINES: int = 200
const MAX_HISTORY: int = 50
const MAX_BLACKLIST: int = 200
const MAX_CMD_HINTS: int = 4

const SLASH_HINTS: Array = [
	["/help", "查看指令帮助"],
	["/home", "查看家园方位"],
	["/kin", "查看家族成员"],
	["/fam", "查看家族始祖"],
	["/name", "角色自命名"],
	["/bandage", "包扎止血"],
	["/heal", "治疗玩家"],
	["/write", "刻字或书写"],
	["/read", "阅读铭文纸条"],
	["/invite", "邀请社交结缘"],
	["/accept", "接受结缘邀请"],
	["/decline", "拒绝结缘邀请"],
	["/rel", "查看社交羁绊"],
	["/unrel", "解除社交关系"],
	["/find", "定位羁绊好友"],
	["/soul", "查看灵魂信息"],
	["/prop", "管理个人领地"],
	["/trust", "信任领地玩家"],
	["/lead", "认指定玩家为领袖"],
	["/unfol", "取消跟随"],
	["/order", "广播领袖号令"],
	["/curse", "诅咒附近玩家"],
	["/forgive", "宽恕已诅咒玩家"],
	["/fps", "开关帧率显示"],
	["/ping", "开关延迟显示"],
	["/net", "开关网络状态"],
	["/hideui", "隐藏或显示界面"],
	["/die", "主动结束此生"],
]

signal chat_submitted(text: String)
signal empty_submitted
signal panel_toggled(is_open: bool)
signal unread_count_changed(count: int)

var _log: RichTextLabel = null
var _cmd_hint_lbl: Label = null
var _input: LineEdit = null
var _hide_btn: Button = null
var _messages: Array[Dictionary] = []
var _history: Array[String] = []
var _history_idx: int = 0
var _draft_text: String = ""
var _no_chat: bool = false
var _blacklist: Array[String] = []
var _unread_count: int = 0
var _matched_cmds: Array[String] = []

func _init() -> void:
	set_anchors_preset(Control.PRESET_BOTTOM_LEFT)
	offset_left = 12.0
	offset_top = -308.0
	offset_right = 400.0
	offset_bottom = -108.0
	add_theme_stylebox_override("panel", UiTheme.make_panel_style(UiTheme.COLOR_WALNUT_SOFT))

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 4)
	add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title_lbl: Label = UiTheme.make_label("聊天与指令 [Enter]", UiTheme.COLOR_AMBER, 12)
	title_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title_lbl)
	_hide_btn = UiTheme.make_button("收起")
	_hide_btn.custom_minimum_size = Vector2(46.0, 22.0)
	_hide_btn.focus_mode = Control.FOCUS_NONE
	var _ce: int = _hide_btn.pressed.connect(func() -> void: set_panel_visible(false))
	hdr.add_child(_hide_btn)

	_log = RichTextLabel.new()
	_log.bbcode_enabled = false
	_log.selection_enabled = true
	_log.focus_mode = Control.FOCUS_NONE
	_log.scroll_following = true
	_log.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_log.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_log.add_theme_color_override("default_color", UiTheme.COLOR_CREAM)
	_log.add_theme_font_size_override("normal_font_size", 13)
	_log.add_theme_constant_override("line_separation", 2)
	vbox.add_child(_log)

	_cmd_hint_lbl = UiTheme.make_label("", UiTheme.COLOR_GOLD, 11)
	_cmd_hint_lbl.clip_text = true
	_cmd_hint_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_cmd_hint_lbl.visible = false
	vbox.add_child(_cmd_hint_lbl)

	var hbox: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hbox)

	_input = LineEdit.new()
	_input.max_length = 512
	_input.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_input.placeholder_text = "Enter 说话 | ↑↓ 历史 | /help 指令"
	_ce = _input.text_submitted.connect(_on_text_submitted)
	_ce = _input.text_changed.connect(_on_input_text_changed)
	_ce = _input.gui_input.connect(_on_input_gui_input)
	hbox.add_child(_input)

	var send_btn: Button = UiTheme.make_button("发送")
	send_btn.focus_mode = Control.FOCUS_NONE
	_ce = send_btn.pressed.connect(func() -> void: _on_text_submitted(_input.text))
	hbox.add_child(send_btn)

func _normalize_slash_prefix(raw: String) -> String:
	var trimmed: String = raw.lstrip(" \t")
	if trimmed.begins_with("／"):
		return "/" + trimmed.substr(1)
	return trimmed

func _update_cmd_hint(raw: String) -> void:
	_matched_cmds.clear()
	if _cmd_hint_lbl == null:
		return
	var norm: String = _normalize_slash_prefix(raw)
	if not norm.begins_with("/"):
		_cmd_hint_lbl.text = ""
		_cmd_hint_lbl.visible = false
		return
	var sp_idx: int = norm.find(" ")
	var token: String = (norm.substr(0, sp_idx) if sp_idx >= 0 else norm).to_lower()
	var previews: PackedStringArray = PackedStringArray()
	for entry_v: Variant in SLASH_HINTS:
		if not (entry_v is Array):
			continue
		var entry: Array = entry_v
		if entry.size() < 2:
			continue
		var cmd: String = str(entry[0])
		if cmd.begins_with(token):
			_matched_cmds.append(cmd)
			if previews.size() < MAX_CMD_HINTS:
				previews.append("%s %s" % [cmd, str(entry[1])])
	if previews.is_empty():
		_cmd_hint_lbl.text = ""
		_cmd_hint_lbl.visible = false
		return
	_cmd_hint_lbl.text = "Tab补全: " + " | ".join(previews)
	_cmd_hint_lbl.visible = true

func _hide_cmd_hint() -> void:
	_matched_cmds.clear()
	if _cmd_hint_lbl != null:
		_cmd_hint_lbl.text = ""
		_cmd_hint_lbl.visible = false

func _on_input_text_changed(new_text: String) -> void:
	_update_cmd_hint(new_text)

func _try_tab_complete() -> bool:
	if _input == null:
		return false
	var norm: String = _normalize_slash_prefix(_input.text)
	if not norm.begins_with("/"):
		return false
	_update_cmd_hint(_input.text)
	if _matched_cmds.is_empty():
		return false
	var sp_idx: int = norm.find(" ")
	var cur_tok: String = (norm.substr(0, sp_idx) if sp_idx >= 0 else norm).to_lower()
	var rest: String = norm.substr(sp_idx) if sp_idx >= 0 else ""
	var pick_idx: int = 0
	var exact_idx: int = _matched_cmds.find(cur_tok)
	if exact_idx >= 0 and _matched_cmds.size() > 1:
		pick_idx = (exact_idx + 1) % _matched_cmds.size()
	var completed: String = _matched_cmds[pick_idx]
	_input.text = (completed + rest) if rest != "" else (completed + " ")
	_input.caret_column = _input.text.length()
	_update_cmd_hint(_input.text)
	return true

func _on_input_gui_input(event: InputEvent) -> void:
	if event is InputEventKey:
		var kev: InputEventKey = event as InputEventKey
		if not kev.pressed or kev.echo:
			return
		if kev.keycode == KEY_TAB:
			if _try_tab_complete():
				_input.accept_event()
		elif kev.keycode == KEY_UP and not _history.is_empty():
			if _history_idx == _history.size():
				_draft_text = _input.text
			_history_idx = maxi(0, _history_idx - 1)
			_input.text = _history[_history_idx]
			_input.caret_column = _input.text.length()
			_update_cmd_hint(_input.text)
			_input.accept_event()
		elif kev.keycode == KEY_DOWN and not _history.is_empty():
			if _history_idx < _history.size():
				_history_idx = mini(_history.size(), _history_idx + 1)
				_input.text = _history[_history_idx] if _history_idx < _history.size() else _draft_text
				_input.caret_column = _input.text.length()
				_update_cmd_hint(_input.text)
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
	_hide_cmd_hint()
	_input.release_focus()
	if txt == "" and ClientSettings.get_int("hideGameUI", 0) == 1:
		empty_submitted.emit()

func set_panel_visible(open: bool) -> void:
	var changed: bool = visible != open
	visible = open
	if visible:
		if _unread_count > 0:
			_unread_count = 0
			unread_count_changed.emit(0)
	else:
		_hide_cmd_hint()
		unfocus_input()
	if changed:
		panel_toggled.emit(visible)

func toggle_panel() -> void:
	set_panel_visible(not visible)

func get_unread_count() -> int:
	return _unread_count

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
	var is_sys: bool = HudStatsBinder.safe_bool(msg, "is_system", false)
	if is_sys:
		return false
	if _no_chat:
		return true
	var speaker: String = HudStatsBinder.safe_str(msg, "speaker_name", "").strip_edges().to_lower()
	if speaker != "" and _blacklist.has(speaker):
		return true
	var speaker_eid: int = HudStatsBinder.safe_int(msg, "speaker_entity_id", 0)
	if speaker_eid > 0 and _blacklist.has(str(speaker_eid)):
		return true
	return false

func append_chat(msg: Dictionary) -> void:
	if is_message_blocked(msg):
		return
	var is_sys: bool = HudStatsBinder.safe_bool(msg, "is_system", false)
	var speaker: String = HudStatsBinder.safe_str(msg, "speaker_name", "").strip_edges()
	_messages.append(msg)
	while _messages.size() > MAX_LOG_LINES:
		var _drop_m: Variant = _messages.pop_front()
	var text: String = HudStatsBinder.safe_str(msg, "text", "")
	var is_curse: bool = HudStatsBinder.safe_bool(msg, "is_curse", false)
	var is_err: bool = HudStatsBinder.safe_bool(msg, "is_error", false)
	if is_sys:
		var hdr_color: Color = UiTheme.COLOR_CRIMSON if is_err else UiTheme.COLOR_AMBER
		var body_color: Color = UiTheme.COLOR_CRIMSON if is_err else UiTheme.COLOR_CREAM
		var segs: PackedStringArray = text.split("\n")
		for idx: int in range(segs.size()):
			var seg_txt: String = ("[系统] %s" % segs[idx]) if idx == 0 else segs[idx]
			var seg_col: Color = hdr_color if (idx == 0 or segs[idx].ends_with(":")) else body_color
			_log.push_color(seg_col)
			_log.add_text(seg_txt)
			_log.pop()
			_log.newline()
	else:
		var color: Color = UiTheme.COLOR_CREAM
		var line: String = ("%s: %s" % [speaker, text]) if speaker != "" else text
		if is_curse:
			color = UiTheme.COLOR_CRIMSON
			line = ("[诅咒] %s: %s" % [speaker, text]) if speaker != "" else ("[诅咒] %s" % text)
		for seg: String in line.split("\n"):
			_log.push_color(color)
			_log.add_text(seg)
			_log.pop()
			_log.newline()
	while _log.get_paragraph_count() > MAX_LOG_LINES:
		if not _log.remove_paragraph(0):
			break
	if not visible:
		_unread_count = mini(_unread_count + 1, 99)
		unread_count_changed.emit(_unread_count)

func reset() -> void:
	clear_log()
	_hide_cmd_hint()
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
	if not visible:
		set_panel_visible(true)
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
	if _unread_count > 0:
		_unread_count = 0
		unread_count_changed.emit(0)
	if _log != null:
		_log.clear()
