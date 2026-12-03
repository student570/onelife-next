class_name SocialPanel
extends Control
## 002.md/003.md social bonds panel (lover/bestie/bro/family) + top non-blocking invite banner.

const BOND_TYPES: Array[String] = ["lover", "bestie", "bro", "family"]
const BOND_LABELS: Dictionary = {
	"lover": "恋人",
	"bestie": "挚友",
	"bro": "兄弟",
	"family": "家人",
}
const INVITE_ACK_TIMEOUT_SEC: float = 5.0

signal social_cmd_requested(op: String, bond_type: String, target: String)
signal panel_toggled(is_open: bool)

var _panel: PanelContainer = null
var _status_lbl: Label = null
var _bonds_box: VBoxContainer = null
var _bond_select: OptionButton = null
var _target_edit: LineEdit = null

var _invite_banner: PanelContainer = null
var _invite_lbl: Label = null
var _accept_btn: Button = null
var _decline_btn: Button = null
var _invite_remaining: float = 0.0
var _invite_active: bool = false
var _awaiting_invite_ack: bool = false
var _invite_ack_elapsed: float = 0.0
var _invite_from_id: int = 0
var _invite_from: String = ""
var _invite_type: String = ""
var _invite_last_sec: int = -1
var _invite_queue: Array[Dictionary] = []
var _modal_suppressed: bool = false
var _bonds: Array = []
var _pending_unrel_key: String = ""
var _unrel_buttons: Dictionary = {}

func _init() -> void:
	SocialPanelBuilder.build_ui(self)
	if _invite_banner != null:
		_invite_banner.offset_top = 156.0
		_invite_banner.offset_bottom = 196.0

func _process(delta: float) -> void:
	if _awaiting_invite_ack:
		_invite_ack_elapsed += delta
		if _invite_ack_elapsed >= INVITE_ACK_TIMEOUT_SEC:
			_awaiting_invite_ack = false
			_invite_ack_elapsed = 0.0
			_set_invite_buttons_disabled(false)
	var queue_changed: bool = false
	if not _invite_queue.is_empty():
		var prev_len: int = _invite_queue.size()
		var kept: Array[Dictionary] = []
		for item: Dictionary in _invite_queue:
			var rem: float = float(item.get("expires_in_sec", 0.0)) - delta
			if rem > 0.0:
				item["expires_in_sec"] = rem
				kept.append(item)
		_invite_queue = kept
		queue_changed = kept.size() != prev_len
	if _invite_active:
		_invite_remaining -= delta
		if _invite_remaining <= 0.0:
			_advance_invite_queue()
		else:
			var sec: int = ceili(_invite_remaining)
			if sec != _invite_last_sec or queue_changed:
				_invite_last_sec = sec
				_update_invite_text()

func set_panel_visible(open: bool) -> void:
	if _panel == null:
		return
	var changed: bool = _panel.visible != open
	_panel.visible = open
	if open:
		social_cmd_requested.emit("rel", "", "")
	else:
		_clear_unrel_confirm()
		if _target_edit != null:
			_target_edit.release_focus()
	if changed:
		panel_toggled.emit(open)

func toggle_panel() -> void:
	set_panel_visible(not is_panel_visible())

func is_panel_visible() -> bool:
	return _panel != null and _panel.visible

func reset() -> void:
	set_panel_visible(false)
	if _invite_banner != null:
		_invite_banner.visible = false
	_invite_active = false
	_invite_remaining = 0.0
	_invite_from_id = 0
	_invite_from = ""
	_invite_type = ""
	_invite_last_sec = -1
	_awaiting_invite_ack = false
	_invite_ack_elapsed = 0.0
	_set_invite_buttons_disabled(false)
	_invite_queue.clear()
	_bonds = []
	_pending_unrel_key = ""
	_unrel_buttons.clear()
	if _status_lbl != null:
		_status_lbl.text = ""
	if _target_edit != null:
		_target_edit.text = ""
		_target_edit.release_focus()
	if _bonds_box != null:
		for ch: Node in _bonds_box.get_children():
			_bonds_box.remove_child(ch)
			ch.queue_free()

func _on_invite_pressed() -> void:
	var target: String = _target_edit.text.strip_edges()
	var idx: int = _bond_select.selected
	var bt: String = BOND_TYPES[idx] if (idx >= 0 and idx < BOND_TYPES.size()) else "lover"
	social_cmd_requested.emit("invite", bt, target)
	_target_edit.text = ""
	_target_edit.release_focus()

func _set_invite_buttons_disabled(disabled: bool) -> void:
	if _accept_btn != null:
		_accept_btn.disabled = disabled
	if _decline_btn != null:
		_decline_btn.disabled = disabled

func _on_accept_pressed() -> void:
	if _awaiting_invite_ack or not _invite_active:
		return
	_awaiting_invite_ack = true
	_invite_ack_elapsed = 0.0
	_set_invite_buttons_disabled(true)
	social_cmd_requested.emit("accept", "", "")

func _on_decline_pressed() -> void:
	if _awaiting_invite_ack or not _invite_active:
		return
	_awaiting_invite_ack = true
	_invite_ack_elapsed = 0.0
	_set_invite_buttons_disabled(true)
	social_cmd_requested.emit("decline", "", "")

func _activate_invite(entry: Dictionary) -> void:
	_awaiting_invite_ack = false
	_invite_ack_elapsed = 0.0
	_set_invite_buttons_disabled(false)
	_invite_from_id = int(entry.get("from_entity_id", 0))
	_invite_from = str(entry.get("from_label", "player"))
	_invite_type = str(entry.get("bond_type", "lover"))
	_invite_remaining = float(entry.get("expires_in_sec", 30.0))
	_invite_active = _invite_remaining > 0.0
	_invite_last_sec = ceili(maxf(0.0, _invite_remaining))
	if _invite_banner != null:
		_invite_banner.visible = _invite_active and not _modal_suppressed
	if _invite_active:
		_update_invite_text()

func _advance_invite_queue() -> void:
	while not _invite_queue.is_empty():
		var next_v: Variant = _invite_queue.pop_front()
		if next_v is Dictionary:
			var next_entry: Dictionary = next_v
			if float(next_entry.get("expires_in_sec", 0.0)) > 0.0:
				_activate_invite(next_entry)
				return
	_awaiting_invite_ack = false
	_invite_ack_elapsed = 0.0
	_set_invite_buttons_disabled(false)
	_invite_active = false
	_invite_remaining = 0.0
	_invite_from_id = 0
	_invite_from = ""
	_invite_type = ""
	_invite_last_sec = -1
	if _invite_banner != null:
		_invite_banner.visible = false

func show_invite(msg: Dictionary) -> void:
	var from_id: int = int(msg.get("from_entity_id", 0))
	var from_label: String = str(msg.get("from_label", "player"))
	var btype: String = str(msg.get("bond_type", "lover"))
	var expires: float = float(msg.get("expires_in_sec", 30.0))
	if expires <= 0.0:
		return
	var entry: Dictionary = {
		"from_entity_id": from_id,
		"from_label": from_label,
		"bond_type": btype,
		"expires_in_sec": expires,
	}
	var same_active: bool = (
		_invite_active
		and _invite_type == btype
		and ((from_id > 0 and _invite_from_id == from_id) or (from_id <= 0 and _invite_from_id <= 0 and _invite_from == from_label))
	)
	if same_active:
		_activate_invite(entry)
		return
	for i: int in range(_invite_queue.size()):
		var q_item: Dictionary = _invite_queue[i]
		var q_id: int = int(q_item.get("from_entity_id", 0))
		var q_same_sender: bool = (
			(from_id > 0 and q_id == from_id)
			or (from_id <= 0 and q_id <= 0 and str(q_item.get("from_label", "")) == from_label)
		)
		if q_same_sender and str(q_item.get("bond_type", "")) == btype:
			_invite_queue[i] = entry
			return
	if _invite_active:
		_invite_queue.append(entry)
		_update_invite_text()
		return
	_activate_invite(entry)

func _update_invite_text() -> void:
	if _invite_lbl == null:
		return
	var blabel: String = str(BOND_LABELS.get(_invite_type, _invite_type))
	var sec: int = maxi(0, ceili(_invite_remaining))
	var q_suffix: String = " (+%d)" % _invite_queue.size() if not _invite_queue.is_empty() else ""
	_invite_lbl.text = "%s 邀请你结为 [%s] (%ds)%s" % [_invite_from, blabel, sec, q_suffix]

func _clear_unrel_confirm() -> void:
	if _pending_unrel_key != "" and _unrel_buttons.has(_pending_unrel_key):
		var old_btn_v: Variant = _unrel_buttons[_pending_unrel_key]
		if old_btn_v is Button and is_instance_valid(old_btn_v):
			var old_btn: Button = old_btn_v
			old_btn.text = "解除"
	_pending_unrel_key = ""

func _on_unrel_clicked(key: String, btype: String, unrel_target: String, btn: Button) -> void:
	if _pending_unrel_key != key:
		_clear_unrel_confirm()
		_pending_unrel_key = key
		btn.text = "确认解除?"
		return
	_clear_unrel_confirm()
	social_cmd_requested.emit("unrel", btype, unrel_target)

func update_social(msg: Dictionary) -> void:
	_invite_ack_elapsed = 0.0
	var status_msg: String = str(msg.get("status_message", ""))
	if _status_lbl != null:
		_status_lbl.text = status_msg
	var inv_status: String = str(msg.get("invite_status", "")).to_lower()
	var should_close_invite: bool = (
		bool(msg.get("clear_invite", false))
		or inv_status in ["accepted", "declined", "expired", "cancelled", "cleared"]
		or (msg.has("pending_invite") and msg.get("pending_invite") == null)
		or status_msg == "结缘成功"
		or status_msg == "已拒绝邀约"
		or status_msg.contains("没有有效邀约或已过期")
		or status_msg.contains("邀约方已离线")
		or status_msg.contains("当前没有待处理的邀约")
	)
	if should_close_invite:
		_awaiting_invite_ack = false
		if _invite_active:
			_advance_invite_queue()
		else:
			_set_invite_buttons_disabled(false)
	elif _awaiting_invite_ack and status_msg != "":
		_awaiting_invite_ack = false
		_set_invite_buttons_disabled(false)
	var raw_bonds: Variant = msg.get("bonds", [])
	var bonds_arr: Array = raw_bonds if raw_bonds is Array else []
	SocialPanelBuilder.rebuild_bonds_list(self, bonds_arr)

func get_bond_count() -> int:
	return _bonds.size()

func get_bond_row_text(index: int) -> String:
	if _bonds_box == null or index < 0 or index >= _bonds_box.get_child_count():
		return ""
	var row: Node = _bonds_box.get_child(index)
	if row.get_child_count() > 0 and row.get_child(0) is Label:
		var lbl: Label = row.get_child(0) as Label
		return lbl.text
	return ""

func is_invite_banner_visible() -> bool:
	return _invite_banner != null and _invite_banner.visible

func get_invite_queue_size() -> int:
	return _invite_queue.size()

func adapt_to_viewport(vp_size: Vector2) -> void:
	if _panel == null or vp_size.x <= 0.0 or vp_size.y <= 0.0:
		return
	var w: float = minf(390.0, maxf(280.0, vp_size.x - 24.0))
	_panel.offset_right = -12.0
	_panel.offset_left = -12.0 - w
	_panel.offset_top = 64.0
	# Keep clear of bottom-right minimap popup at all viewport heights
	var minimap_h: float = clampf(vp_size.y - 494.0, 188.0, 226.0)
	var minimap_top: float = vp_size.y - (178.0 + minimap_h)
	var safe_bottom: float = minf(308.0, maxf(160.0, minimap_top - 8.0))
	_panel.offset_bottom = safe_bottom

func set_modal_suppressed(suppressed: bool) -> void:
	_modal_suppressed = suppressed
	if _invite_banner != null:
		_invite_banner.visible = _invite_active and not _modal_suppressed
