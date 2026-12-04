class_name SocialPanelBuilder
extends RefCounted
## UI construction and bond-row rendering helper for SocialPanel.


static func build_ui(panel: SocialPanel) -> void:
	panel.set_anchors_preset(Control.PRESET_FULL_RECT)
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE

	panel._panel = PanelContainer.new()
	panel._panel.anchor_left = 1.0
	panel._panel.anchor_right = 1.0
	panel._panel.anchor_top = 0.0
	panel._panel.anchor_bottom = 0.0
	panel._panel.offset_left = -402.0
	panel._panel.offset_right = -12.0
	panel._panel.offset_top = 64.0
	panel._panel.offset_bottom = 308.0
	panel._panel.visible = false
	panel._panel.add_theme_stylebox_override("panel", UiTheme.make_card_style())
	panel.add_child(panel._panel)

	var vbox: VBoxContainer = VBoxContainer.new()
	panel._panel.add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title: Label = UiTheme.make_label("社交羁绊 [R]", UiTheme.COLOR_AMBER, 16)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	var find_btn: Button = UiTheme.make_button("查找")
	var _ce: int = find_btn.pressed.connect(func() -> void: panel.social_cmd_requested.emit("find", "", ""))
	hdr.add_child(find_btn)
	var soul_btn: Button = UiTheme.make_button("灵魂")
	_ce = soul_btn.pressed.connect(func() -> void: panel.social_cmd_requested.emit("soul", "", ""))
	hdr.add_child(soul_btn)
	var close_btn: Button = UiTheme.make_button("X")
	_ce = close_btn.pressed.connect(func() -> void: panel.set_panel_visible(false))
	hdr.add_child(close_btn)

	panel._status_lbl = UiTheme.make_label("", UiTheme.COLOR_CREAM, 12)
	vbox.add_child(panel._status_lbl)

	var inv_row: HBoxContainer = HBoxContainer.new()
	vbox.add_child(inv_row)
	panel._bond_select = OptionButton.new()
	panel._bond_select.focus_mode = Control.FOCUS_NONE
	for bt: String in SocialPanel.BOND_TYPES:
		panel._bond_select.add_item(str(SocialPanel.BOND_LABELS.get(bt, bt)))
	inv_row.add_child(panel._bond_select)

	panel._target_edit = LineEdit.new()
	panel._target_edit.max_length = 128
	panel._target_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panel._target_edit.placeholder_text = "目标名称/灵魂ID (留空自动匹配)"
	_ce = panel._target_edit.text_submitted.connect(func(_t: String) -> void: panel._on_invite_pressed())
	inv_row.add_child(panel._target_edit)

	var inv_btn: Button = UiTheme.make_button("邀约")
	_ce = inv_btn.pressed.connect(panel._on_invite_pressed)
	inv_row.add_child(inv_btn)

	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vbox.add_child(scroll)
	panel._bonds_box = VBoxContainer.new()
	panel._bonds_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.add_child(panel._bonds_box)

	# Top non-blocking invite banner (centered top)
	panel._invite_banner = PanelContainer.new()
	panel._invite_banner.anchor_left = 0.5
	panel._invite_banner.anchor_right = 0.5
	panel._invite_banner.anchor_top = 0.0
	panel._invite_banner.anchor_bottom = 0.0
	panel._invite_banner.offset_left = -220.0
	panel._invite_banner.offset_right = 220.0
	panel._invite_banner.offset_top = 142.0
	panel._invite_banner.offset_bottom = 182.0
	panel._invite_banner.visible = false
	panel._invite_banner.add_theme_stylebox_override("panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT, UiTheme.COLOR_GOLD))
	panel.add_child(panel._invite_banner)

	var bh: HBoxContainer = HBoxContainer.new()
	panel._invite_banner.add_child(bh)
	panel._invite_lbl = UiTheme.make_label("", UiTheme.COLOR_GOLD, 14)
	panel._invite_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	bh.add_child(panel._invite_lbl)
	panel._accept_btn = UiTheme.make_button("接受")
	panel._accept_btn.focus_mode = Control.FOCUS_NONE
	_ce = panel._accept_btn.pressed.connect(panel._on_accept_pressed)
	bh.add_child(panel._accept_btn)
	panel._decline_btn = UiTheme.make_button("拒绝")
	panel._decline_btn.focus_mode = Control.FOCUS_NONE
	_ce = panel._decline_btn.pressed.connect(panel._on_decline_pressed)
	bh.add_child(panel._decline_btn)


static func rebuild_bonds_list(panel: SocialPanel, bonds: Array) -> void:
	panel._pending_unrel_key = ""
	panel._unrel_buttons.clear()
	for ch: Node in panel._bonds_box.get_children():
		panel._bonds_box.remove_child(ch)
		ch.queue_free()
	panel._bonds = bonds
	for b_v: Variant in panel._bonds:
		if not (b_v is Dictionary):
			continue
		var bd: Dictionary = b_v
		var row: HBoxContainer = HBoxContainer.new()
		panel._bonds_box.add_child(row)
		var pname: String = HudStatsBinder.safe_str(bd, "partner_name", "")
		var raw_soul: Variant = bd.get("partner_soul_id", null)
		var psoul: String = str(raw_soul) if (raw_soul != null and str(raw_soul) != "") else "未觉醒"
		var btype: String = HudStatsBinder.safe_str(bd, "bond_type", "")
		var blabel: String = str(SocialPanel.BOND_LABELS.get(btype, btype))
		var golden: bool = HudStatsBinder.safe_bool(bd, "is_golden_couple", false)
		var badge: String = " [金色伴侣]" if golden else ""
		var lbl_txt: String = "[%s] %s (%s)%s" % [blabel, pname, psoul, badge]
		var lbl: Label = UiTheme.make_label(lbl_txt, UiTheme.COLOR_GOLD if golden else UiTheme.COLOR_CREAM, 13)
		lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		row.add_child(lbl)
		var peid: int = HudStatsBinder.safe_int(bd, "partner_entity_id", 0)
		var unrel_target: String = str(peid) if peid > 0 else (psoul if (raw_soul != null and str(raw_soul) != "") else pname)
		var unrel_key: String = "%s:%s" % [btype, unrel_target]
		var unrel_btn: Button = UiTheme.make_button("解除")
		panel._unrel_buttons[unrel_key] = unrel_btn
		var _ce: int = unrel_btn.pressed.connect(panel._on_unrel_clicked.bind(unrel_key, btype, unrel_target, unrel_btn))
		row.add_child(unrel_btn)
