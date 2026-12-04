class_name EquipmentBarBuilder
extends RefCounted
## UI construction and state-signature helper for EquipmentBar.


static func build_ui(bar: EquipmentBar) -> void:
	bar.anchor_left = 0.5
	bar.anchor_right = 0.5
	bar.anchor_top = 1.0
	bar.anchor_bottom = 1.0
	bar.grow_horizontal = Control.GROW_DIRECTION_BOTH
	bar.grow_vertical = Control.GROW_DIRECTION_BEGIN
	bar.offset_left = -220.0
	bar.offset_right = 220.0
	bar.offset_top = -104.0
	bar.offset_bottom = -44.0
	bar.theme = UiTheme.get_theme()
	bar.add_theme_stylebox_override(
		"panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT_SOFT, UiTheme.COLOR_AMBER, 1, 8, 6)
	)

	bar._style_slot_inactive = UiTheme.make_slot_style(false)
	bar._style_slot_active = UiTheme.make_slot_style(true)
	bar._style_sub_slot = UiTheme.make_slot_style(true, 4)
	bar._style_mount_sub_slot = UiTheme.make_slot_style(true, 3)

	bar._main_row = HBoxContainer.new()
	bar._main_row.alignment = BoxContainer.ALIGNMENT_CENTER
	bar._main_row.add_theme_constant_override("separation", 6)
	bar.add_child(bar._main_row)

	# 1. Held slot
	bar._held_panel = PanelContainer.new()
	bar._held_panel.custom_minimum_size = Vector2(118.0, 44.0)
	bar._held_panel.add_theme_stylebox_override("panel", bar._style_slot_inactive)
	var _ce_h: int = bar._held_panel.gui_input.connect(bar._on_held_gui_input)
	bar._main_row.add_child(bar._held_panel)

	var held_row: HBoxContainer = HBoxContainer.new()
	held_row.add_theme_constant_override("separation", 5)
	bar._held_panel.add_child(held_row)

	bar._held_icon = make_icon_rect(28.0)
	held_row.add_child(bar._held_icon)

	var held_txt_v: VBoxContainer = VBoxContainer.new()
	held_txt_v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	held_txt_v.add_theme_constant_override("separation", 0)
	held_row.add_child(held_txt_v)

	var held_tag: Label = UiTheme.make_label("手持", UiTheme.COLOR_MUTED, 10)
	held_txt_v.add_child(held_tag)

	bar._held_name_lbl = UiTheme.make_label("空", UiTheme.COLOR_CREAM, 12)
	bar._held_name_lbl.clip_text = true
	bar._held_name_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	held_txt_v.add_child(bar._held_name_lbl)

	# 2. Dynamic held container sub-slots
	bar._contained_box = HBoxContainer.new()
	bar._contained_box.add_theme_constant_override("separation", 3)
	bar._contained_box.visible = false
	bar._main_row.add_child(bar._contained_box)

	# 3. 6 Clothing slots
	bar._cloth_row = HBoxContainer.new()
	bar._cloth_row.add_theme_constant_override("separation", 4)
	bar._main_row.add_child(bar._cloth_row)

	for slot_idx: int in range(EquipmentBar.CLOTHING_SLOT_NAMES.size()):
		var slot_name: String = EquipmentBar.CLOTHING_SLOT_NAMES[slot_idx]
		var slot_p: PanelContainer = PanelContainer.new()
		slot_p.custom_minimum_size = Vector2(38.0, 42.0)
		slot_p.mouse_filter = Control.MOUSE_FILTER_STOP
		slot_p.add_theme_stylebox_override("panel", bar._style_slot_inactive)
		slot_p.tooltip_text = slot_name + ": 空 [手持衣物点击穿戴]"
		var _ce_c: int = slot_p.gui_input.connect(bar._on_cloth_slot_gui_input.bind(slot_idx))
		bar._cloth_row.add_child(slot_p)

		var sv: VBoxContainer = VBoxContainer.new()
		sv.alignment = BoxContainer.ALIGNMENT_CENTER
		sv.add_theme_constant_override("separation", 0)
		slot_p.add_child(sv)

		var ic: TextureRect = make_icon_rect(20.0)
		ic.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
		sv.add_child(ic)

		var sl: Label = UiTheme.make_label(slot_name, UiTheme.COLOR_MUTED, 10)
		sl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		sl.clip_text = true
		sl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		sv.add_child(sl)

		var preview_box: HBoxContainer = HBoxContainer.new()
		preview_box.alignment = BoxContainer.ALIGNMENT_CENTER
		preview_box.add_theme_constant_override("separation", 1)
		preview_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
		preview_box.visible = false
		sv.add_child(preview_box)

		bar._cloth_panels.append(slot_p)
		bar._cloth_icons.append(ic)
		bar._cloth_labels.append(sl)
		bar._cloth_preview_boxes.append(preview_box)

	# 4. Mount badge
	bar._mount_panel = PanelContainer.new()
	bar._mount_panel.custom_minimum_size = Vector2(74.0, 42.0)
	bar._mount_panel.mouse_filter = Control.MOUSE_FILTER_STOP
	bar._mount_panel.add_theme_stylebox_override("panel", bar._style_slot_active)
	bar._mount_panel.visible = false
	var _ce_m: int = bar._mount_panel.gui_input.connect(bar._on_mount_gui_input)
	bar._main_row.add_child(bar._mount_panel)

	var mount_row: HBoxContainer = HBoxContainer.new()
	mount_row.add_theme_constant_override("separation", 4)
	bar._mount_panel.add_child(mount_row)

	bar._mount_icon = make_icon_rect(22.0)
	mount_row.add_child(bar._mount_icon)

	bar._mount_lbl = UiTheme.make_label("骑乘", UiTheme.COLOR_GOLD, 11)
	bar._mount_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	bar._mount_lbl.custom_minimum_size.x = 48.0
	bar._mount_lbl.clip_text = true
	bar._mount_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	mount_row.add_child(bar._mount_lbl)

	bar._mount_contained_box = HBoxContainer.new()
	bar._mount_contained_box.add_theme_constant_override("separation", 2)
	bar._mount_contained_box.mouse_filter = Control.MOUSE_FILTER_PASS
	bar._mount_contained_box.visible = false
	mount_row.add_child(bar._mount_contained_box)


static func make_icon_rect(px: float) -> TextureRect:
	var tr: TextureRect = TextureRect.new()
	tr.custom_minimum_size = Vector2(px, px)
	tr.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	tr.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	tr.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return tr


static func _encode_nested_id_lists(raw: Variant, fixed_len: int = -1) -> String:
	var outer: Array = raw if raw is Array else []
	var count: int = fixed_len if fixed_len >= 0 else outer.size()
	var group_strs: PackedStringArray = PackedStringArray()
	for i: int in range(count):
		var slot_strs: PackedStringArray = PackedStringArray()
		if i < outer.size() and outer[i] is Array:
			var raw_slot_arr: Array = outer[i]
			for item_v: Variant in raw_slot_arr:
				var item_id: int = HudStatsBinder.safe_int_val(item_v, 0)
				if item_id > 0:
					slot_strs.append(str(item_id))
		group_strs.append(",".join(slot_strs))
	return ";".join(group_strs)


static func build_state_signature(bar: EquipmentBar, ed: Dictionary) -> String:
	var loader_gen: int = bar.asset_loader.catalog_generation if bar.asset_loader != null else -1
	var loader_loaded: int = 1 if (bar.asset_loader != null and bar.asset_loader.loaded) else 0
	var held_pid: int = HudStatsBinder.safe_int(ed, "held_player_id", 0)
	var held_pname: String = bar.resolve_held_player_name(ed, held_pid)
	var held_oid: int = HudStatsBinder.safe_int(ed, "held_object_id", 0)
	var mount_oid: int = HudStatsBinder.safe_int(ed, "mounted_object_id", 0)

	var compact_flag: int = (2 if bar._narrow_mode else 1) if bar._compact_mode else 0
	var parts: PackedStringArray = PackedStringArray()
	parts.append("%d:%d:%d:%d:%s:%d:%d" % [compact_flag, loader_gen, loader_loaded, held_pid, held_pname, held_oid, mount_oid])

	var raw_hcont: Variant = ed.get("held_contained_ids", [])
	if raw_hcont is Array:
		var hcont_arr: Array = raw_hcont
		var hc_strs: PackedStringArray = PackedStringArray()
		for v: Variant in hcont_arr:
			var oid: int = HudStatsBinder.safe_int_val(v, 0)
			if oid > 0:
				hc_strs.append(str(oid))
		parts.append("hc=" + ",".join(hc_strs))
	else:
		parts.append("hc=")
	parts.append("hcs=" + _encode_nested_id_lists(ed.get("held_contained_sub_ids", [])))

	var raw_cloth: Variant = ed.get("clothing_ids", [])
	var cloth_arr: Array = raw_cloth if raw_cloth is Array else []
	var cl_strs: PackedStringArray = PackedStringArray()
	for i: int in range(EquipmentBar.CLOTHING_SLOT_NAMES.size()):
		var cid: int = HudStatsBinder.safe_int_val(cloth_arr[i], 0) if i < cloth_arr.size() else 0
		cl_strs.append(str(cid))
	parts.append("cl=" + ",".join(cl_strs))

	parts.append("cc=" + _encode_nested_id_lists(ed.get("clothing_contained", []), EquipmentBar.CLOTHING_SLOT_NAMES.size()))

	var raw_mcont: Variant = ed.get("mounted_contained_ids", [])
	if raw_mcont is Array:
		var mcont_arr: Array = raw_mcont
		var mc_strs: PackedStringArray = PackedStringArray()
		for mv: Variant in mcont_arr:
			var moid: int = HudStatsBinder.safe_int_val(mv, 0)
			if moid > 0:
				mc_strs.append(str(moid))
		parts.append("mc=" + ",".join(mc_strs))
	else:
		parts.append("mc=")
	parts.append("mcs=" + _encode_nested_id_lists(ed.get("mounted_contained_sub_ids", [])))

	return "|".join(parts)
