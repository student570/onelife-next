class_name EquipmentBarRenderer
extends RefCounted
## Slot rendering helpers (held tooltip, clothing, mount badge, held container sub-slots) for EquipmentBar.


static func format_held_tooltip(bar: EquipmentBar, oid: int, item_name: String) -> String:
	var tip: String = "手持: %s (#%d)" % [item_name, oid]
	if bar != null and bar.asset_loader != null and oid > 0:
		var odef: Dictionary = bar.asset_loader.resolve_object(oid)
		var food_val: int = HudStatsBinder.safe_int(odef, "food_value", 0)
		var num_slots: int = HudStatsBinder.safe_int(odef, "num_slots", 0)
		if food_val > 0:
			tip += " | 饱食 +%d ([F]食用)" % food_val
		if num_slots > 0:
			tip += " | 容量 %d" % num_slots
	return tip + " [点击查配方]"


static func _extract_sub_ids(raw_sub_lists: Variant, idx: int) -> Array[int]:
	var result: Array[int] = []
	if not (raw_sub_lists is Array):
		return result
	var outer: Array = raw_sub_lists
	if idx < 0 or idx >= outer.size() or not (outer[idx] is Array):
		return result
	var inner: Array = outer[idx]
	for v: Variant in inner:
		var oid: int = HudStatsBinder.safe_int_val(v, 0)
		if oid > 0:
			result.append(oid)
	return result


static func _format_sub_names(bar: EquipmentBar, sub_ids: Array[int]) -> String:
	var sub_names: PackedStringArray = PackedStringArray()
	for sid: int in sub_ids:
		sub_names.append(bar._resolve_name(sid))
	return ", ".join(sub_names)


static func _format_item_with_subs(bar: EquipmentBar, oid: int, sub_ids: Array[int]) -> String:
	var base_name: String = bar._resolve_name(oid)
	if sub_ids.is_empty():
		return base_name
	return "%s[内含: %s]" % [base_name, _format_sub_names(bar, sub_ids)]


static func update_clothing_slots(bar: EquipmentBar, ed: Dictionary) -> void:
	var raw_cloth: Variant = ed.get("clothing_ids", [])
	var cloth_arr: Array = raw_cloth if raw_cloth is Array else []
	var raw_cc: Variant = ed.get("clothing_contained", [])
	var cc_arr: Array = raw_cc if raw_cc is Array else []
	bar._clothing_count = 0
	bar._clothing_ids = [0, 0, 0, 0, 0, 0]
	bar._clothing_contained = [[], [], [], [], [], []]
	for i: int in range(EquipmentBar.CLOTHING_SLOT_NAMES.size()):
		var cid: int = HudStatsBinder.safe_int_val(cloth_arr[i], 0) if i < cloth_arr.size() else 0
		bar._clothing_ids[i] = cid
		var slot_items: Array[int] = []
		if i < cc_arr.size() and cc_arr[i] is Array:
			var raw_slot_arr: Array = cc_arr[i]
			for item_v: Variant in raw_slot_arr:
				var item_id: int = HudStatsBinder.safe_int_val(item_v, 0)
				if item_id > 0:
					slot_items.append(item_id)
		bar._clothing_contained[i] = slot_items
		var active: bool = cid > 0
		if active:
			bar._clothing_count += 1
		bar._cloth_panels[i].add_theme_stylebox_override(
			"panel", bar._style_slot_active if active else bar._style_slot_inactive
		)
		bar._cloth_icons[i].texture = bar._resolve_tex(cid, 20) if active else null
		bar._cloth_labels[i].text = (
			"%s(%d)" % [EquipmentBar.CLOTHING_SLOT_NAMES[i], slot_items.size()]
			if (active and not slot_items.is_empty())
			else EquipmentBar.CLOTHING_SLOT_NAMES[i]
		)
		bar._cloth_labels[i].add_theme_color_override(
			"font_color", UiTheme.COLOR_GOLD if active else UiTheme.COLOR_MUTED
		)
		var pbox: HBoxContainer = bar._cloth_preview_boxes[i]
		for pch: Node in pbox.get_children():
			pbox.remove_child(pch)
			pch.queue_free()
		if active:
			var c_slots: int = 0
			if bar.asset_loader != null:
				var cdef: Dictionary = bar.asset_loader.resolve_object(cid)
				c_slots = HudStatsBinder.safe_int(cdef, "num_slots", 0)
			var tip_txt: String = "%s: %s (#%d)" % [EquipmentBar.CLOTHING_SLOT_NAMES[i], bar._resolve_name(cid), cid]
			if not slot_items.is_empty():
				var item_names: PackedStringArray = []
				for sub_id: int in slot_items:
					item_names.append(bar._resolve_name(sub_id))
				if c_slots > 0:
					tip_txt += " | 内含(%d): %s [容量 %d]" % [slot_items.size(), ", ".join(item_names), c_slots]
				else:
					tip_txt += " | 内含(%d): %s" % [slot_items.size(), ", ".join(item_names)]
				pbox.visible = not bar._narrow_mode
				var preview_cap: int = 2 if bar._compact_mode else 4
				var preview_n: int = 0 if bar._narrow_mode else mini(slot_items.size(), preview_cap)
				for pi: int in range(preview_n):
					var sub_oid: int = slot_items[pi]
					var sub_tex: Texture2D = bar._resolve_tex(sub_oid, 20)
					if sub_tex != null:
						var mic: TextureRect = EquipmentBarBuilder.make_icon_rect(12.0)
						mic.texture = sub_tex
						pbox.add_child(mic)
					else:
						var snm: String = bar._resolve_name(sub_oid)
						var stag: String = snm.substr(0, 1) if snm.length() > 1 else snm
						var mlbl: Label = UiTheme.make_label(stag, UiTheme.COLOR_CREAM, 9)
						pbox.add_child(mlbl)
			else:
				if c_slots > 0:
					tip_txt += " | 容器(0/%d)" % c_slots
				pbox.visible = false
			var has_worn_tx: bool = bar.asset_loader != null and (
				MainItemHelpers.has_worn_transition(bar.asset_loader, bar._held_object_id, cid)
				or (bar._held_object_id > 0 and MainItemHelpers.has_worn_transition(bar.asset_loader, 0, cid))
			)
			if c_slots > 0:
				tip_txt += " [左键脱下/右键存取]"
			elif has_worn_tx:
				tip_txt += " [左键交互/右键脱下]"
			else:
				tip_txt += " [点击脱下]"
			bar._cloth_panels[i].tooltip_text = tip_txt
		else:
			pbox.visible = false
			bar._cloth_panels[i].tooltip_text = EquipmentBar.CLOTHING_SLOT_NAMES[i] + ": 空 [手持衣物点击穿戴]"


static func update_mount_panel(bar: EquipmentBar, ed: Dictionary, max_mount_slots: int) -> void:
	bar._mounted_object_id = HudStatsBinder.safe_int(ed, "mounted_object_id", 0)
	bar._mounted_contained_ids.clear()
	bar._mounted_contained_raw_indices.clear()
	for mch: Node in bar._mount_contained_box.get_children():
		bar._mount_contained_box.remove_child(mch)
		mch.queue_free()
	if bar._mounted_object_id <= 0:
		bar._mount_contained_page_offset = 0
		bar._mount_icon.texture = null
		bar._mount_contained_box.visible = false
		bar._mount_panel.visible = false
		return
	var raw_mcont: Variant = ed.get("mounted_contained_ids", [])
	var raw_msub: Variant = ed.get("mounted_contained_sub_ids", [])
	var m_sub_lists: Array = []
	if raw_mcont is Array:
		var mcont_arr: Array = raw_mcont
		for raw_idx: int in range(mcont_arr.size()):
			var moid: int = HudStatsBinder.safe_int_val(mcont_arr[raw_idx], 0)
			if moid > 0:
				bar._mounted_contained_ids.append(moid)
				bar._mounted_contained_raw_indices.append(raw_idx)
				m_sub_lists.append(_extract_sub_ids(raw_msub, raw_idx))
	var m_name: String = bar._resolve_name(bar._mounted_object_id)
	bar._mount_lbl.text = (
		"%s(%d)" % [m_name, bar._mounted_contained_ids.size()]
		if not bar._mounted_contained_ids.is_empty()
		else m_name
	)
	bar._mount_icon.texture = bar._resolve_tex(bar._mounted_object_id, 22)
	var m_slots: int = 0
	if bar.asset_loader != null:
		var mdef: Dictionary = bar.asset_loader.resolve_object(bar._mounted_object_id)
		m_slots = HudStatsBinder.safe_int(mdef, "num_slots", 0)
	var m_tip: String = "骑乘: %s (#%d)" % [m_name, bar._mounted_object_id]
	if not bar._mounted_contained_ids.is_empty():
		var m_item_names: PackedStringArray = []
		for mi_all: int in range(bar._mounted_contained_ids.size()):
			var m_subs: Array[int] = m_sub_lists[mi_all]
			m_item_names.append(_format_item_with_subs(bar, bar._mounted_contained_ids[mi_all], m_subs))
		m_tip += " | 载具内含(%d): %s" % [bar._mounted_contained_ids.size(), ", ".join(m_item_names)]
		bar._mount_contained_box.visible = true
		var m_total: int = bar._mounted_contained_ids.size()
		var m_page_size: int = maxi(1, mini(EquipmentBar.MAX_CONTAINED_SLOTS, max_mount_slots))
		if m_total <= m_page_size or bar._mount_contained_page_offset < 0 or bar._mount_contained_page_offset >= m_total:
			bar._mount_contained_page_offset = 0
		var m_start: int = bar._mount_contained_page_offset
		var m_end: int = mini(m_total, m_start + m_page_size)
		var m_slot_w: float = 20.0 if bar._compact_mode else 22.0
		for mi: int in range(m_start, m_end):
			var m_item_id: int = bar._mounted_contained_ids[mi]
			var m_raw_idx: int = bar._mounted_contained_raw_indices[mi]
			var m_slot_subs: Array[int] = m_sub_lists[mi]
			var m_sub_p: PanelContainer = PanelContainer.new()
			m_sub_p.custom_minimum_size = Vector2(m_slot_w, 24.0)
			m_sub_p.mouse_filter = Control.MOUSE_FILTER_STOP
			m_sub_p.add_theme_stylebox_override("panel", bar._style_mount_sub_slot)
			var m_slot_tip: String = "载具内: %s (#%d)" % [bar._resolve_name(m_item_id), m_item_id]
			if not m_slot_subs.is_empty():
				m_slot_tip += " | 内含(%d): %s" % [m_slot_subs.size(), _format_sub_names(bar, m_slot_subs)]
			m_sub_p.tooltip_text = m_slot_tip + " [点击取出]"
			var _ce_msub: int = m_sub_p.gui_input.connect(bar._on_mount_contained_slot_gui_input.bind(m_raw_idx, m_item_id))
			var m_tex: Texture2D = bar._resolve_tex(m_item_id, 20)
			if m_tex != null:
				var mic2: TextureRect = EquipmentBarBuilder.make_icon_rect(16.0)
				mic2.texture = m_tex
				m_sub_p.add_child(mic2)
			else:
				var mnm: String = bar._resolve_name(m_item_id)
				var mshort: String = mnm.substr(0, 2) if mnm.length() > 2 else mnm
				var mlbl2: Label = UiTheme.make_label(mshort, UiTheme.COLOR_GOLD, 9)
				mlbl2.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
				m_sub_p.add_child(mlbl2)
			bar._mount_contained_box.add_child(m_sub_p)
		if m_total > m_page_size:
			var m_extra: int = m_total - (m_end - m_start)
			var m_more_p: PanelContainer = PanelContainer.new()
			m_more_p.custom_minimum_size = Vector2(22.0 if bar._compact_mode else 24.0, 24.0)
			m_more_p.mouse_filter = Control.MOUSE_FILTER_STOP
			m_more_p.add_theme_stylebox_override("panel", bar._style_mount_sub_slot)
			var m_rem_names: PackedStringArray = PackedStringArray()
			for rmi: int in range(m_total):
				if rmi >= m_start and rmi < m_end:
					continue
				var rem_subs: Array[int] = m_sub_lists[rmi]
				m_rem_names.append(_format_item_with_subs(bar, bar._mounted_contained_ids[rmi], rem_subs))
			m_more_p.tooltip_text = "其余 %d 件: %s [点击翻页]" % [m_extra, ", ".join(m_rem_names)]
			var _ce_mmore: int = m_more_p.gui_input.connect(bar._on_mount_contained_more_gui_input)
			var m_more_lbl: Label = UiTheme.make_label("+%d" % m_extra, UiTheme.COLOR_GOLD, 10)
			m_more_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
			m_more_p.add_child(m_more_lbl)
			bar._mount_contained_box.add_child(m_more_p)
	else:
		bar._mount_contained_page_offset = 0
		bar._mount_contained_box.visible = false
		if m_slots > 0:
			m_tip += " | 容器(0/%d)" % m_slots
	m_tip += " [手持物品点击装箱/空手点击下马]" if m_slots > 0 else " [空手点击下马]"
	bar._mount_panel.tooltip_text = m_tip
	bar._mount_panel.visible = true


static func rebuild_contained_slots(
	bar: EquipmentBar,
	raw_contained: Variant,
	max_visible: int = EquipmentBar.MAX_VISIBLE_CONTAINED_SLOTS,
	raw_sub_ids: Variant = []
) -> void:
	for ch: Node in bar._contained_box.get_children():
		bar._contained_box.remove_child(ch)
		ch.queue_free()
	var arr: Array = raw_contained if raw_contained is Array else []
	var valid_ids: Array[int] = []
	var valid_raw_indices: Array[int] = []
	var valid_subs: Array = []
	for raw_idx: int in range(arr.size()):
		var oid: int = HudStatsBinder.safe_int_val(arr[raw_idx], 0)
		if oid > 0:
			valid_ids.append(oid)
			valid_raw_indices.append(raw_idx)
			valid_subs.append(_extract_sub_ids(raw_sub_ids, raw_idx))
	bar._contained_ids = valid_ids
	bar._contained_raw_indices = valid_raw_indices
	bar._contained_count = valid_ids.size()
	if valid_ids.is_empty():
		bar._contained_page_offset = 0
		bar._contained_box.visible = false
		return
	bar._contained_box.visible = true
	var total_n: int = valid_ids.size()
	var page_size: int = maxi(1, mini(EquipmentBar.MAX_CONTAINED_SLOTS, max_visible))
	if total_n <= page_size or bar._contained_page_offset < 0 or bar._contained_page_offset >= total_n:
		bar._contained_page_offset = 0
	var start_idx: int = bar._contained_page_offset
	var end_idx: int = mini(total_n, start_idx + page_size)
	var sub_w: float = 24.0 if bar._compact_mode else 30.0
	for i: int in range(start_idx, end_idx):
		var oid: int = valid_ids[i]
		var slot_subs: Array[int] = valid_subs[i]
		var sub_p: PanelContainer = PanelContainer.new()
		sub_p.custom_minimum_size = Vector2(sub_w, 36.0)
		sub_p.mouse_filter = Control.MOUSE_FILTER_STOP
		sub_p.add_theme_stylebox_override("panel", bar._style_sub_slot)
		var sub_tip: String = "容器内: %s (#%d)" % [bar._resolve_name(oid), oid]
		if not slot_subs.is_empty():
			sub_tip += " | 内含(%d): %s" % [slot_subs.size(), _format_sub_names(bar, slot_subs)]
		sub_p.tooltip_text = sub_tip + " [点击取出]"
		var raw_slot_idx: int = valid_raw_indices[i]
		var _ce_sub: int = sub_p.gui_input.connect(bar._on_contained_slot_gui_input.bind(raw_slot_idx, oid))
		var tex: Texture2D = bar._resolve_tex(oid, 22)
		if tex != null:
			var ic: TextureRect = EquipmentBarBuilder.make_icon_rect(22.0)
			ic.texture = tex
			sub_p.add_child(ic)
		else:
			var nm: String = bar._resolve_name(oid)
			var short_nm: String = nm.substr(0, 2) if nm.length() > 2 else nm
			var lbl: Label = UiTheme.make_label(short_nm, UiTheme.COLOR_GOLD, 10)
			lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
			sub_p.add_child(lbl)
		bar._contained_box.add_child(sub_p)
	if total_n > page_size:
		var extra_n: int = total_n - (end_idx - start_idx)
		var more_p: PanelContainer = PanelContainer.new()
		more_p.custom_minimum_size = Vector2(24.0 if bar._compact_mode else 28.0, 36.0)
		more_p.mouse_filter = Control.MOUSE_FILTER_STOP
		more_p.add_theme_stylebox_override("panel", bar._style_sub_slot)
		var rem_names: PackedStringArray = PackedStringArray()
		for ri: int in range(total_n):
			if ri >= start_idx and ri < end_idx:
				continue
			var rem_subs: Array[int] = valid_subs[ri]
			rem_names.append(_format_item_with_subs(bar, valid_ids[ri], rem_subs))
		more_p.tooltip_text = "其余 %d 件: %s [点击翻页]" % [extra_n, ", ".join(rem_names)]
		var _ce_more: int = more_p.gui_input.connect(bar._on_contained_more_gui_input)
		var more_lbl: Label = UiTheme.make_label("+%d" % extra_n, UiTheme.COLOR_GOLD, 11)
		more_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		more_p.add_child(more_lbl)
		bar._contained_box.add_child(more_p)
