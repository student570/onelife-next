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

signal social_cmd_requested(op: String, bond_type: String, target: String)
signal panel_toggled(is_open: bool)

var _panel: PanelContainer = null
var _status_lbl: Label = null
var _bonds_box: VBoxContainer = null
var _bond_select: OptionButton = null
var _target_edit: LineEdit = null

var _invite_banner: PanelContainer = null
var _invite_lbl: Label = null
var _invite_remaining: float = 0.0
var _invite_active: bool = false
var _awaiting_invite_ack: bool = false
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
	set_anchors_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_IGNORE

	_panel = PanelContainer.new()
	_panel.anchor_left = 1.0
	_panel.anchor_right = 1.0
	_panel.anchor_top = 0.0
	_panel.anchor_bottom = 0.0
	_panel.offset_left = -402.0
	_panel.offset_right = -12.0
	_panel.offset_top = 64.0
	_panel.offset_bottom = 308.0
	_panel.visible = false
	_panel.add_theme_stylebox_override("panel", UiTheme.make_panel_style())
	add_child(_panel)

	var vbox: VBoxContainer = VBoxContainer.new()
	_panel.add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title: Label = UiTheme.make_label("社交羁绊 [R]", UiTheme.COLOR_AMBER, 16)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	var find_btn: Button = UiTheme.make_button("查找")
	var _ce: int = find_btn.pressed.connect(func() -> void: social_cmd_requested.emit("find", "", ""))
	hdr.add_child(find_btn)
	var soul_btn: Button = UiTheme.make_button("灵魂")
	_ce = soul_btn.pressed.connect(func() -> void: social_cmd_requested.emit("soul", "", ""))
	hdr.add_child(soul_btn)
	var close_btn: Button = UiTheme.make_button("X")
	_ce = close_btn.pressed.connect(func() -> void: set_panel_visible(false))
	hdr.add_child(close_btn)

	_status_lbl = UiTheme.make_label("", UiTheme.COLOR_CREAM, 12)
	vbox.add_child(_status_lbl)

	var inv_row: HBoxContainer = HBoxContainer.new()
	vbox.add_child(inv_row)
	_bond_select = OptionButton.new()
	_bond_select.focus_mode = Control.FOCUS_NONE
	for bt: String in BOND_TYPES:
		_bond_select.add_item(str(BOND_LABELS.get(bt, bt)))
	inv_row.add_child(_bond_select)

	_target_edit = LineEdit.new()
	_target_edit.max_length = 128
	_target_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_target_edit.placeholder_text = "目标名称/灵魂ID (留空自动匹配)"
	_ce = _target_edit.text_submitted.connect(func(_t: String) -> void: _on_invite_pressed())
	inv_row.add_child(_target_edit)

	var inv_btn: Button = UiTheme.make_button("邀约")
	_ce = inv_btn.pressed.connect(_on_invite_pressed)
	inv_row.add_child(inv_btn)

	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vbox.add_child(scroll)
	_bonds_box = VBoxContainer.new()
	_bonds_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.add_child(_bonds_box)

	# Top non-blocking invite banner (centered top)
	_invite_banner = PanelContainer.new()
	_invite_banner.anchor_left = 0.5
	_invite_banner.anchor_right = 0.5
	_invite_banner.anchor_top = 0.0
	_invite_banner.anchor_bottom = 0.0
	_invite_banner.offset_left = -220.0
	_invite_banner.offset_right = 220.0
	_invite_banner.offset_top = 132.0
	_invite_banner.offset_bottom = 172.0
	_invite_banner.visible = false
	_invite_banner.add_theme_stylebox_override("panel", UiTheme.make_panel_style(UiTheme.COLOR_WALNUT, UiTheme.COLOR_GOLD))
	add_child(_invite_banner)

	var bh: HBoxContainer = HBoxContainer.new()
	_invite_banner.add_child(bh)
	_invite_lbl = UiTheme.make_label("", UiTheme.COLOR_GOLD, 14)
	_invite_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	bh.add_child(_invite_lbl)
	var acc_btn: Button = UiTheme.make_button("接受")
	_ce = acc_btn.pressed.connect(_on_accept_pressed)
	bh.add_child(acc_btn)
	var dec_btn: Button = UiTheme.make_button("拒绝")
	_ce = dec_btn.pressed.connect(_on_decline_pressed)
	bh.add_child(dec_btn)

func _process(delta: float) -> void:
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

func _on_accept_pressed() -> void:
	_awaiting_invite_ack = true
	social_cmd_requested.emit("accept", "", "")
	_advance_invite_queue()

func _on_decline_pressed() -> void:
	_awaiting_invite_ack = true
	social_cmd_requested.emit("decline", "", "")
	_advance_invite_queue()

func _activate_invite(entry: Dictionary) -> void:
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
	)
	if should_close_invite:
		if _awaiting_invite_ack:
			_awaiting_invite_ack = false
		elif _invite_active:
			_advance_invite_queue()
	_pending_unrel_key = ""
	_unrel_buttons.clear()
	for ch: Node in _bonds_box.get_children():
		_bonds_box.remove_child(ch)
		ch.queue_free()
	var raw_bonds: Variant = msg.get("bonds", [])
	_bonds = raw_bonds if raw_bonds is Array else []
	for b_v: Variant in _bonds:
		if not (b_v is Dictionary):
			continue
		var bd: Dictionary = b_v
		var row: HBoxContainer = HBoxContainer.new()
		_bonds_box.add_child(row)
		var pname: String = str(bd.get("partner_name", ""))
		var raw_soul: Variant = bd.get("partner_soul_id", null)
		var psoul: String = str(raw_soul) if (raw_soul != null and str(raw_soul) != "") else "未觉醒"
		var btype: String = str(bd.get("bond_type", ""))
		var blabel: String = str(BOND_LABELS.get(btype, btype))
		var golden: bool = bool(bd.get("is_golden_couple", false))
		var badge: String = " [金色伴侣]" if golden else ""
		var lbl_txt: String = "[%s] %s (%s)%s" % [blabel, pname, psoul, badge]
		var lbl: Label = UiTheme.make_label(lbl_txt, UiTheme.COLOR_GOLD if golden else UiTheme.COLOR_CREAM, 13)
		lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		row.add_child(lbl)
		var peid: int = int(bd.get("partner_entity_id", 0))
		var unrel_target: String = str(peid) if peid > 0 else (psoul if (raw_soul != null and str(raw_soul) != "") else pname)
		var unrel_key: String = "%s:%s" % [btype, unrel_target]
		var unrel_btn: Button = UiTheme.make_button("解除")
		_unrel_buttons[unrel_key] = unrel_btn
		var _ce: int = unrel_btn.pressed.connect(_on_unrel_clicked.bind(unrel_key, btype, unrel_target, unrel_btn))
		row.add_child(unrel_btn)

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
	var minimap_h: float = clampf(vp_size.y - 494.0, 150.0, 226.0)
	var minimap_top: float = vp_size.y - (178.0 + minimap_h)
	var safe_bottom: float = minf(308.0, maxf(160.0, minimap_top - 8.0))
	_panel.offset_bottom = safe_bottom


func set_modal_suppressed(suppressed: bool) -> void:
	_modal_suppressed = suppressed
	if _invite_banner != null:
		_invite_banner.visible = _invite_active and not _modal_suppressed
