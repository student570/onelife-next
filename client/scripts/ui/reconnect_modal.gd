class_name ReconnectModal
extends PanelContainer
## Disconnect & reconnect transition modal showing disconnect reason with reconnect/return buttons.

signal reconnect_requested
signal return_to_login_requested

var _title_lbl: Label = null
var _reason_lbl: Label = null
var _hint_lbl: Label = null
var _reconnect_btn: Button = null
var _return_btn: Button = null
var _busy: bool = false


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	grow_horizontal = Control.GROW_DIRECTION_BOTH
	grow_vertical = Control.GROW_DIRECTION_BOTH
	offset_left = -230.0
	offset_right = 230.0
	offset_top = -115.0
	offset_bottom = 115.0
	custom_minimum_size = Vector2(460.0, 220.0)
	z_index = 50
	visible = false
	theme = UiTheme.get_theme()
	add_theme_stylebox_override(
		"panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT, UiTheme.COLOR_CRIMSON, 2, 10, 14)
	)

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 10)
	add_child(vbox)

	_title_lbl = UiTheme.make_label("与服务端连接已断开", UiTheme.COLOR_CRIMSON, 19)
	_title_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(_title_lbl)

	var reason_card: PanelContainer = PanelContainer.new()
	reason_card.size_flags_vertical = Control.SIZE_EXPAND_FILL
	reason_card.add_theme_stylebox_override(
		"panel", UiTheme.make_panel_style(UiTheme.COLOR_WALNUT_DEEP, Color(0.55, 0.35, 0.25, 0.7), 1, 6)
	)
	vbox.add_child(reason_card)

	_reason_lbl = UiTheme.make_label("网络连接中断", UiTheme.COLOR_CREAM, 13)
	_reason_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_reason_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_reason_lbl.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	reason_card.add_child(_reason_lbl)

	_hint_lbl = UiTheme.make_label("可尝试使用上次凭据立即重连，或返回登录页修改服务器地址。", UiTheme.COLOR_MUTED, 11)
	_hint_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_hint_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	vbox.add_child(_hint_lbl)

	var btn_row: HBoxContainer = HBoxContainer.new()
	btn_row.add_theme_constant_override("separation", 10)
	vbox.add_child(btn_row)

	_reconnect_btn = UiTheme.make_button("立即重连")
	_reconnect_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_reconnect_btn.custom_minimum_size = Vector2(0.0, 34.0)
	var _ce: int = _reconnect_btn.pressed.connect(_on_reconnect_pressed)
	btn_row.add_child(_reconnect_btn)

	_return_btn = UiTheme.make_button("返回登录")
	_return_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_return_btn.custom_minimum_size = Vector2(0.0, 34.0)
	_ce = _return_btn.pressed.connect(_on_return_pressed)
	btn_row.add_child(_return_btn)


static func format_disconnect_reason(reason: String) -> String:
	var trimmed: String = reason.strip_edges()
	var normalized: String = trimmed
	if normalized.begins_with("已断开:"):
		normalized = normalized.substr(4).strip_edges()
	elif normalized.begins_with("已断开："):
		normalized = normalized.substr(4).strip_edges()
	var lower: String = normalized.to_lower()
	if normalized == "" or normalized == "-1" or normalized == "-1:" or normalized == "1006" or normalized == "1006:":
		return "与服务器的连接已意外中断，请检查网络或服务端状态"
	if lower == "4001:session_replaced" or lower.contains("session_replaced") or lower.begins_with("4001:"):
		return "你的账号已在其他设备登录，当前连接已断开"
	if lower == "1000:session_ended" or lower == "session_ended" or lower == "1000:" or lower == "1000":
		return "当前游戏会话已结束，请重新连接"
	if lower.begins_with("1001:"):
		return "服务端正在重启或维护，请稍后重连"
	if lower.begins_with("1006:"):
		return "与服务器的连接已意外中断，请检查网络或服务端状态"
	if lower.begins_with("connect_failed:"):
		return "无法连接到服务器，请检查服务器地址或网络状态"
	if lower == "network_timeout" or lower == "timeout":
		return "网络连接超时，请检查网络后重试"
	return trimmed


func show_disconnected(reason: String = "", can_reconnect: bool = true) -> void:
	_busy = false
	if _reason_lbl != null:
		_reason_lbl.text = format_disconnect_reason(reason)
	if _reconnect_btn != null:
		_reconnect_btn.visible = can_reconnect
		_reconnect_btn.disabled = false
		_reconnect_btn.text = "立即重连"
	if _return_btn != null:
		_return_btn.disabled = false
	visible = true


func set_reconnecting(busy: bool) -> void:
	_busy = busy
	if _reconnect_btn != null:
		_reconnect_btn.disabled = busy
		_reconnect_btn.text = "重连中..." if busy else "立即重连"


func is_modal_open() -> bool:
	return visible


func get_reason_text() -> String:
	return _reason_lbl.text if _reason_lbl != null else ""


func reset() -> void:
	_busy = false
	visible = false
	if _reason_lbl != null:
		_reason_lbl.text = ""
	if _reconnect_btn != null:
		_reconnect_btn.disabled = false
		_reconnect_btn.text = "立即重连"


func _on_reconnect_pressed() -> void:
	if _busy or not visible:
		return
	set_reconnecting(true)
	reconnect_requested.emit()


func is_reconnecting() -> bool:
	return _busy


func cancel_to_login() -> void:
	if not visible:
		return
	reset()
	return_to_login_requested.emit()


func _on_return_pressed() -> void:
	cancel_to_login()
