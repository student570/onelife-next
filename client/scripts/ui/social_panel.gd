class_name SocialPanel
extends Control
## 002.md/003.md social bonds panel (lover/bestie/bro/family) + top non-blocking invite banner.

const UiThemeScript = preload("res://scripts/ui/ui_theme.gd")
const BOND_TYPES: Array[String] = ["lover", "bestie", "bro", "family"]
const BOND_LABELS: Dictionary = {
	"lover": "恋人",
	"bestie": "挚友",
	"bro": "兄弟",
	"family": "家人",
}

signal social_cmd_requested(op: String, bond_type: String, target: String)

var _panel: PanelContainer = null
var _status_lbl: Label = null
var _bonds_box: VBoxContainer = null
var _bond_select: OptionButton = null
var _target_edit: LineEdit = null

var _invite_banner: PanelContainer = null
var _invite_lbl: Label = null
var _invite_remaining: float = 0.0
var _invite_active: bool = false
var _invite_from: String = ""
var _invite_type: String = ""
var _bonds: Array = []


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
	_panel.offset_bottom = 384.0
	_panel.visible = false
	_panel.add_theme_stylebox_override("panel", UiThemeScript.make_panel_style())
	add_child(_panel)

	var vbox: VBoxContainer = VBoxContainer.new()
	_panel.add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title: Label = UiThemeScript.make_label("社交羁绊 [R]", UiThemeScript.COLOR_AMBER, 16)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	var find_btn: Button = UiThemeScript.make_button("查找")
	find_btn.pressed.connect(func() -> void: social_cmd_requested.emit("find", "", ""))
	hdr.add_child(find_btn)
	var soul_btn: Button = UiThemeScript.make_button("灵魂")
	soul_btn.pressed.connect(func() -> void: social_cmd_requested.emit("soul", "", ""))
	hdr.add_child(soul_btn)
	var close_btn: Button = UiThemeScript.make_button("X")
	close_btn.pressed.connect(func() -> void: _panel.visible = false)
	hdr.add_child(close_btn)

	_status_lbl = UiThemeScript.make_label("", UiThemeScript.COLOR_CREAM, 12)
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
	_target_edit.text_submitted.connect(func(_t: String) -> void: _on_invite_pressed())
	inv_row.add_child(_target_edit)

	var inv_btn: Button = UiThemeScript.make_button("邀约")
	inv_btn.pressed.connect(_on_invite_pressed)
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
	_invite_banner.offset_top = 16.0
	_invite_banner.offset_bottom = 56.0
	_invite_banner.visible = false
	_invite_banner.add_theme_stylebox_override("panel", UiThemeScript.make_panel_style(UiThemeScript.COLOR_WALNUT, UiThemeScript.COLOR_GOLD))
	add_child(_invite_banner)

	var bh: HBoxContainer = HBoxContainer.new()
	_invite_banner.add_child(bh)
	_invite_lbl = UiThemeScript.make_label("", UiThemeScript.COLOR_GOLD, 14)
	_invite_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	bh.add_child(_invite_lbl)
	var acc_btn: Button = UiThemeScript.make_button("接受")
	acc_btn.pressed.connect(_on_accept_pressed)
	bh.add_child(acc_btn)
	var dec_btn: Button = UiThemeScript.make_button("拒绝")
	dec_btn.pressed.connect(_on_decline_pressed)
	bh.add_child(dec_btn)


func _process(delta: float) -> void:
	if _invite_active:
		_invite_remaining -= delta
		if _invite_remaining <= 0.0:
			_invite_active = false
			_invite_banner.visible = false
		else:
			_update_invite_text()


func toggle_panel() -> void:
	_panel.visible = not _panel.visible
	if _panel.visible:
		social_cmd_requested.emit("rel", "", "")


func is_panel_visible() -> bool:
	return _panel != null and _panel.visible


func reset() -> void:
	if _panel != null:
		_panel.visible = false
	if _invite_banner != null:
		_invite_banner.visible = false
	_invite_active = false
	_invite_remaining = 0.0
	_invite_from = ""
	_invite_type = ""
	_bonds = []
	if _status_lbl != null:
		_status_lbl.text = ""
	if _target_edit != null:
		_target_edit.text = ""
	if _bonds_box != null:
		for ch: Node in _bonds_box.get_children():
			ch.queue_free()


func _on_invite_pressed() -> void:
	var target: String = _target_edit.text.strip_edges()
	var idx: int = _bond_select.selected
	var bt: String = BOND_TYPES[idx] if (idx >= 0 and idx < BOND_TYPES.size()) else "lover"
	social_cmd_requested.emit("invite", bt, target)
	_target_edit.text = ""
	_target_edit.release_focus()


func _on_accept_pressed() -> void:
	_invite_active = false
	_invite_banner.visible = false
	social_cmd_requested.emit("accept", "", "")


func _on_decline_pressed() -> void:
	_invite_active = false
	_invite_banner.visible = false
	social_cmd_requested.emit("decline", "", "")


func show_invite(msg: Dictionary) -> void:
	_invite_from = str(msg.get("from_label", "player"))
	_invite_type = str(msg.get("bond_type", "lover"))
	_invite_remaining = float(msg.get("expires_in_sec", 30.0))
	_invite_active = _invite_remaining > 0.0
	_invite_banner.visible = _invite_active
	_update_invite_text()


func _update_invite_text() -> void:
	_invite_lbl.text = "%s 邀请你结为 [%s] (%.0fs)" % [_invite_from, _invite_type, maxf(0.0, _invite_remaining)]


func update_social(msg: Dictionary) -> void:
	var status_msg: String = str(msg.get("status_message", ""))
	if _status_lbl != null:
		_status_lbl.text = status_msg
	if status_msg == "结缘成功" or status_msg == "已拒绝邀约":
		_invite_active = false
		if _invite_banner != null:
			_invite_banner.visible = false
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
		var lbl: Label = UiThemeScript.make_label(lbl_txt, UiThemeScript.COLOR_GOLD if golden else UiThemeScript.COLOR_CREAM, 13)
		lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		row.add_child(lbl)
		var peid: int = int(bd.get("partner_entity_id", 0))
		var unrel_target: String = str(peid) if peid > 0 else (psoul if (raw_soul != null and str(raw_soul) != "") else pname)
		var unrel_btn: Button = UiThemeScript.make_button("解除")
		unrel_btn.pressed.connect(func() -> void: social_cmd_requested.emit("unrel", btype, unrel_target))
		row.add_child(unrel_btn)


func get_bond_count() -> int:
	return _bonds.size()


func get_bond_row_text(index: int) -> String:
	if _bonds_box == null or index < 0 or index >= _bonds_box.get_child_count():
		return ""
	var row: Node = _bonds_box.get_child(index)
	if row.get_child_count() > 0 and row.get_child(0) is Label:
		var lbl: Label = row.get_child(0)
		return lbl.text
	return ""


func is_invite_banner_visible() -> bool:
	return _invite_banner != null and _invite_banner.visible
