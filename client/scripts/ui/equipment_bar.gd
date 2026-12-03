class_name EquipmentBar
extends PanelContainer
## Bottom-center visual equipment bar: held slot, dynamic container sub-slots, 6 clothing slots, and mount badge.

const CLOTHING_SLOT_NAMES: Array[String] = ["头", "身", "腿", "左鞋", "右鞋", "背"]
const MAX_CONTAINED_SLOTS: int = 12

signal held_slot_clicked(object_id: int)
signal clothing_slot_clicked(slot_index: int, worn_object_id: int, button_index: int)
signal contained_slot_clicked(slot_index: int, item_object_id: int, button_index: int)
signal mount_badge_clicked(mounted_object_id: int, button_index: int)

var asset_loader: AssetBundleLoader = null

var _held_panel: PanelContainer = null
var _held_icon: TextureRect = null
var _held_name_lbl: Label = null
var _contained_box: HBoxContainer = null
var _cloth_panels: Array[PanelContainer] = []
var _cloth_icons: Array[TextureRect] = []
var _cloth_labels: Array[Label] = []
var _cloth_preview_boxes: Array[HBoxContainer] = []
var _mount_panel: PanelContainer = null
var _mount_icon: TextureRect = null
var _mount_lbl: Label = null
var _mount_contained_box: HBoxContainer = null

var _held_object_id: int = 0
var _held_player_id: int = 0
var _mounted_object_id: int = 0
var _contained_count: int = 0
var _clothing_count: int = 0
var _clothing_ids: Array[int] = [0, 0, 0, 0, 0, 0]
var _clothing_contained: Array = [[], [], [], [], [], []]
var _contained_ids: Array[int] = []
var _mounted_contained_ids: Array[int] = []


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 1.0
	anchor_bottom = 1.0
	grow_horizontal = Control.GROW_DIRECTION_BOTH
	offset_left = -220.0
	offset_right = 220.0
	offset_top = -104.0
	offset_bottom = -44.0
	theme = UiTheme.get_theme()
	add_theme_stylebox_override(
		"panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT_SOFT, UiTheme.COLOR_AMBER, 1, 8, 6)
	)

	var main_row: HBoxContainer = HBoxContainer.new()
	main_row.alignment = BoxContainer.ALIGNMENT_CENTER
	main_row.add_theme_constant_override("separation", 6)
	add_child(main_row)

	# 1. Held slot
	_held_panel = PanelContainer.new()
	_held_panel.custom_minimum_size = Vector2(118.0, 44.0)
	_held_panel.add_theme_stylebox_override("panel", UiTheme.make_slot_style(false))
	var _ce_h: int = _held_panel.gui_input.connect(_on_held_gui_input)
	main_row.add_child(_held_panel)

	var held_row: HBoxContainer = HBoxContainer.new()
	held_row.add_theme_constant_override("separation", 5)
	_held_panel.add_child(held_row)

	_held_icon = _make_icon_rect(28.0)
	held_row.add_child(_held_icon)

	var held_txt_v: VBoxContainer = VBoxContainer.new()
	held_txt_v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	held_txt_v.add_theme_constant_override("separation", 0)
	held_row.add_child(held_txt_v)

	var held_tag: Label = UiTheme.make_label("手持", UiTheme.COLOR_MUTED, 10)
	held_txt_v.add_child(held_tag)

	_held_name_lbl = UiTheme.make_label("空", UiTheme.COLOR_CREAM, 12)
	_held_name_lbl.clip_text = true
	_held_name_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	held_txt_v.add_child(_held_name_lbl)

	# 2. Dynamic held container sub-slots
	_contained_box = HBoxContainer.new()
	_contained_box.add_theme_constant_override("separation", 3)
	_contained_box.visible = false
	main_row.add_child(_contained_box)

	# 3. 6 Clothing slots
	var cloth_row: HBoxContainer = HBoxContainer.new()
	cloth_row.add_theme_constant_override("separation", 4)
	main_row.add_child(cloth_row)

	for slot_idx: int in range(CLOTHING_SLOT_NAMES.size()):
		var slot_name: String = CLOTHING_SLOT_NAMES[slot_idx]
		var slot_p: PanelContainer = PanelContainer.new()
		slot_p.custom_minimum_size = Vector2(38.0, 42.0)
		slot_p.mouse_filter = Control.MOUSE_FILTER_STOP
		slot_p.add_theme_stylebox_override("panel", UiTheme.make_slot_style(false))
		slot_p.tooltip_text = slot_name + ": 空 [手持衣物点击穿戴]"
		var _ce_c: int = slot_p.gui_input.connect(_on_cloth_slot_gui_input.bind(slot_idx))
		cloth_row.add_child(slot_p)

		var sv: VBoxContainer = VBoxContainer.new()
		sv.alignment = BoxContainer.ALIGNMENT_CENTER
		sv.add_theme_constant_override("separation", 0)
		slot_p.add_child(sv)

		var ic: TextureRect = _make_icon_rect(20.0)
		ic.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
		sv.add_child(ic)

		var sl: Label = UiTheme.make_label(slot_name, UiTheme.COLOR_MUTED, 10)
		sl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		sv.add_child(sl)

		var preview_box: HBoxContainer = HBoxContainer.new()
		preview_box.alignment = BoxContainer.ALIGNMENT_CENTER
		preview_box.add_theme_constant_override("separation", 1)
		preview_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
		preview_box.visible = false
		sv.add_child(preview_box)

		_cloth_panels.append(slot_p)
		_cloth_icons.append(ic)
		_cloth_labels.append(sl)
		_cloth_preview_boxes.append(preview_box)

	# 4. Mount badge
	_mount_panel = PanelContainer.new()
	_mount_panel.custom_minimum_size = Vector2(74.0, 42.0)
	_mount_panel.mouse_filter = Control.MOUSE_FILTER_STOP
	_mount_panel.add_theme_stylebox_override("panel", UiTheme.make_slot_style(true))
	_mount_panel.visible = false
	var _ce_m: int = _mount_panel.gui_input.connect(_on_mount_gui_input)
	main_row.add_child(_mount_panel)

	var mount_row: HBoxContainer = HBoxContainer.new()
	mount_row.add_theme_constant_override("separation", 4)
	_mount_panel.add_child(mount_row)

	_mount_icon = _make_icon_rect(22.0)
	mount_row.add_child(_mount_icon)

	_mount_lbl = UiTheme.make_label("骑乘", UiTheme.COLOR_GOLD, 11)
	_mount_lbl.clip_text = true
	_mount_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	mount_row.add_child(_mount_lbl)

	_mount_contained_box = HBoxContainer.new()
	_mount_contained_box.add_theme_constant_override("separation", 2)
	_mount_contained_box.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_mount_contained_box.visible = false
	mount_row.add_child(_mount_contained_box)


func _make_icon_rect(px: float) -> TextureRect:
	var tr: TextureRect = TextureRect.new()
	tr.custom_minimum_size = Vector2(px, px)
	tr.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	tr.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	tr.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return tr


func _on_held_gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		var mb: InputEventMouseButton = event as InputEventMouseButton
		if mb.pressed and mb.button_index == MOUSE_BUTTON_LEFT and _held_object_id > 0:
			held_slot_clicked.emit(_held_object_id)
			accept_event()


func _on_cloth_slot_gui_input(event: InputEvent, slot_idx: int) -> void:
	if event is InputEventMouseButton:
		var mb: InputEventMouseButton = event as InputEventMouseButton
		if mb.pressed and (mb.button_index == MOUSE_BUTTON_LEFT or mb.button_index == MOUSE_BUTTON_RIGHT):
			var worn_oid: int = _clothing_ids[slot_idx] if (slot_idx >= 0 and slot_idx < _clothing_ids.size()) else 0
			clothing_slot_clicked.emit(slot_idx, worn_oid, mb.button_index)
			accept_event()


func _on_contained_slot_gui_input(event: InputEvent, slot_idx: int, item_oid: int) -> void:
	if event is InputEventMouseButton:
		var mb: InputEventMouseButton = event as InputEventMouseButton
		if mb.pressed and (mb.button_index == MOUSE_BUTTON_LEFT or mb.button_index == MOUSE_BUTTON_RIGHT):
			contained_slot_clicked.emit(slot_idx, item_oid, mb.button_index)
			accept_event()


func _on_mount_gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		var mb: InputEventMouseButton = event as InputEventMouseButton
		if mb.pressed and (mb.button_index == MOUSE_BUTTON_LEFT or mb.button_index == MOUSE_BUTTON_RIGHT) and _mounted_object_id > 0:
			mount_badge_clicked.emit(_mounted_object_id, mb.button_index)
			accept_event()


func click_clothing_slot(slot_idx: int, button_index: int = MOUSE_BUTTON_LEFT) -> void:
	var worn_oid: int = _clothing_ids[slot_idx] if (slot_idx >= 0 and slot_idx < _clothing_ids.size()) else 0
	clothing_slot_clicked.emit(slot_idx, worn_oid, button_index)


func click_contained_slot(slot_idx: int, button_index: int = MOUSE_BUTTON_LEFT) -> void:
	var item_oid: int = _contained_ids[slot_idx] if (slot_idx >= 0 and slot_idx < _contained_ids.size()) else 0
	contained_slot_clicked.emit(slot_idx, item_oid, button_index)


func _resolve_name(oid: int) -> String:
	if oid <= 0:
		return ""
	if asset_loader != null:
		return asset_loader.get_object_display_name(oid)
	return "#%d" % oid


func _resolve_tex(oid: int) -> Texture2D:
	if oid <= 0 or asset_loader == null or not asset_loader.loaded:
		return null
	return asset_loader.get_object_texture(oid)


func update_from_entity(ed: Dictionary) -> void:
	_held_player_id = int(ed.get("held_player_id", 0))
	_held_object_id = int(ed.get("held_object_id", 0))
	var has_held: bool = _held_player_id > 0 or _held_object_id > 0
	if _held_panel != null:
		_held_panel.add_theme_stylebox_override("panel", UiTheme.make_slot_style(has_held))
	if _held_player_id > 0:
		var baby_name: String = str(ed.get("held_player_name", "")).strip_edges()
		var txt: String = ("婴儿 %s" % baby_name) if baby_name != "" else ("婴儿 #%d" % _held_player_id)
		_held_name_lbl.text = txt
		_held_panel.tooltip_text = "怀抱: " + txt
		_held_icon.texture = null
	elif _held_object_id > 0:
		var item_name: String = _resolve_name(_held_object_id)
		_held_name_lbl.text = item_name
		_held_panel.tooltip_text = "手持: %s (#%d)" % [item_name, _held_object_id]
		_held_icon.texture = _resolve_tex(_held_object_id)
	else:
		_held_name_lbl.text = "空"
		_held_panel.tooltip_text = "手持: 空"
		_held_icon.texture = null

	# Dynamic held container sub-slots
	_rebuild_contained_slots(ed.get("held_contained_ids", []))

	# 6 clothing slots (strictly aligned with server ("h", "t", "b", "s", "s2", "p"))
	var raw_cloth: Variant = ed.get("clothing_ids", [])
	var cloth_arr: Array = raw_cloth if raw_cloth is Array else []
	var raw_cc: Variant = ed.get("clothing_contained", [])
	var cc_arr: Array = raw_cc if raw_cc is Array else []
	_clothing_count = 0
	_clothing_ids = [0, 0, 0, 0, 0, 0]
	_clothing_contained = [[], [], [], [], [], []]
	for i: int in range(CLOTHING_SLOT_NAMES.size()):
		var cid: int = int(cloth_arr[i]) if i < cloth_arr.size() else 0
		_clothing_ids[i] = cid
		var slot_items: Array[int] = []
		if i < cc_arr.size() and cc_arr[i] is Array:
			var raw_slot_arr: Array = cc_arr[i]
			for item_v: Variant in raw_slot_arr:
				var item_id: int = int(item_v)
				if item_id > 0:
					slot_items.append(item_id)
		_clothing_contained[i] = slot_items
		var active: bool = cid > 0
		if active:
			_clothing_count += 1
		_cloth_panels[i].add_theme_stylebox_override("panel", UiTheme.make_slot_style(active))
		_cloth_icons[i].texture = _resolve_tex(cid) if active else null
		_cloth_labels[i].text = (
			"%s(%d)" % [CLOTHING_SLOT_NAMES[i], slot_items.size()]
			if (active and not slot_items.is_empty())
			else CLOTHING_SLOT_NAMES[i]
		)
		_cloth_labels[i].add_theme_color_override(
			"font_color", UiTheme.COLOR_GOLD if active else UiTheme.COLOR_MUTED
		)
		var pbox: HBoxContainer = _cloth_preview_boxes[i]
		for pch: Node in pbox.get_children():
			pbox.remove_child(pch)
			pch.queue_free()
		if active:
			var c_slots: int = 0
			if asset_loader != null:
				var cdef: Dictionary = asset_loader.resolve_object(cid)
				c_slots = int(cdef.get("num_slots", 0))
			var tip_txt: String = "%s: %s (#%d)" % [CLOTHING_SLOT_NAMES[i], _resolve_name(cid), cid]
			if not slot_items.is_empty():
				var item_names: PackedStringArray = []
				for sub_id: int in slot_items:
					item_names.append(_resolve_name(sub_id))
				if c_slots > 0:
					tip_txt += " | 内含(%d): %s [容量 %d]" % [slot_items.size(), ", ".join(item_names), c_slots]
				else:
					tip_txt += " | 内含(%d): %s" % [slot_items.size(), ", ".join(item_names)]
				pbox.visible = true
				var preview_n: int = mini(slot_items.size(), 4)
				for pi: int in range(preview_n):
					var sub_oid: int = slot_items[pi]
					var sub_tex: Texture2D = _resolve_tex(sub_oid)
					if sub_tex != null:
						var mic: TextureRect = _make_icon_rect(12.0)
						mic.texture = sub_tex
						pbox.add_child(mic)
					else:
						var snm: String = _resolve_name(sub_oid)
						var stag: String = snm.substr(0, 1) if snm.length() > 1 else snm
						var mlbl: Label = UiTheme.make_label(stag, UiTheme.COLOR_CREAM, 9)
						pbox.add_child(mlbl)
			else:
				if c_slots > 0:
					tip_txt += " | 容器(0/%d)" % c_slots
				pbox.visible = false
			tip_txt += " [点击脱下/右键存取]"
			_cloth_panels[i].tooltip_text = tip_txt
		else:
			pbox.visible = false
			_cloth_panels[i].tooltip_text = CLOTHING_SLOT_NAMES[i] + ": 空 [手持衣物点击穿戴]"

	# Mount badge + mounted container contents
	_mounted_object_id = int(ed.get("mounted_object_id", 0))
	_mounted_contained_ids.clear()
	for mch: Node in _mount_contained_box.get_children():
		_mount_contained_box.remove_child(mch)
		mch.queue_free()
	if _mounted_object_id > 0:
		var raw_mcont: Variant = ed.get("mounted_contained_ids", [])
		if raw_mcont is Array:
			var mcont_arr: Array = raw_mcont
			for mv: Variant in mcont_arr:
				var moid: int = int(mv)
				if moid > 0:
					_mounted_contained_ids.append(moid)
		var m_name: String = _resolve_name(_mounted_object_id)
		_mount_lbl.text = (
			"%s(%d)" % [m_name, _mounted_contained_ids.size()]
			if not _mounted_contained_ids.is_empty()
			else m_name
		)
		_mount_icon.texture = _resolve_tex(_mounted_object_id)
		var m_tip: String = "骑乘: %s (#%d)" % [m_name, _mounted_object_id]
		if not _mounted_contained_ids.is_empty():
			var m_item_names: PackedStringArray = []
			for moid: int in _mounted_contained_ids:
				m_item_names.append(_resolve_name(moid))
			m_tip += " | 载具内含(%d): %s" % [_mounted_contained_ids.size(), ", ".join(m_item_names)]
			_mount_contained_box.visible = true
			var m_show_n: int = mini(_mounted_contained_ids.size(), MAX_CONTAINED_SLOTS)
			for mi: int in range(m_show_n):
				var m_item_id: int = _mounted_contained_ids[mi]
				var m_sub_p: PanelContainer = PanelContainer.new()
				m_sub_p.custom_minimum_size = Vector2(22.0, 24.0)
				m_sub_p.mouse_filter = Control.MOUSE_FILTER_IGNORE
				m_sub_p.add_theme_stylebox_override("panel", UiTheme.make_slot_style(true, 3))
				m_sub_p.tooltip_text = "载具内: %s (#%d)" % [_resolve_name(m_item_id), m_item_id]
				var m_tex: Texture2D = _resolve_tex(m_item_id)
				if m_tex != null:
					var mic2: TextureRect = _make_icon_rect(16.0)
					mic2.texture = m_tex
					m_sub_p.add_child(mic2)
				else:
					var mnm: String = _resolve_name(m_item_id)
					var mshort: String = mnm.substr(0, 2) if mnm.length() > 2 else mnm
					var mlbl2: Label = UiTheme.make_label(mshort, UiTheme.COLOR_GOLD, 9)
					mlbl2.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
					m_sub_p.add_child(mlbl2)
				_mount_contained_box.add_child(m_sub_p)
		else:
			_mount_contained_box.visible = false
		_mount_panel.tooltip_text = m_tip
		_mount_panel.visible = true
	else:
		_mount_icon.texture = null
		_mount_contained_box.visible = false
		_mount_panel.visible = false


func _rebuild_contained_slots(raw_contained: Variant) -> void:
	for ch: Node in _contained_box.get_children():
		_contained_box.remove_child(ch)
		ch.queue_free()
	var arr: Array = raw_contained if raw_contained is Array else []
	var valid_ids: Array[int] = []
	for v: Variant in arr:
		var oid: int = int(v)
		if oid > 0:
			valid_ids.append(oid)
	_contained_ids = valid_ids
	_contained_count = valid_ids.size()
	if valid_ids.is_empty():
		_contained_box.visible = false
		return
	_contained_box.visible = true
	var show_n: int = mini(valid_ids.size(), MAX_CONTAINED_SLOTS)
	for i: int in range(show_n):
		var oid: int = valid_ids[i]
		var sub_p: PanelContainer = PanelContainer.new()
		sub_p.custom_minimum_size = Vector2(30.0, 36.0)
		sub_p.mouse_filter = Control.MOUSE_FILTER_STOP
		sub_p.add_theme_stylebox_override("panel", UiTheme.make_slot_style(true, 4))
		sub_p.tooltip_text = "容器内: %s (#%d) [点击取出]" % [_resolve_name(oid), oid]
		var _ce_sub: int = sub_p.gui_input.connect(_on_contained_slot_gui_input.bind(i, oid))
		var tex: Texture2D = _resolve_tex(oid)
		if tex != null:
			var ic: TextureRect = _make_icon_rect(22.0)
			ic.texture = tex
			sub_p.add_child(ic)
		else:
			var nm: String = _resolve_name(oid)
			var short_nm: String = nm.substr(0, 2) if nm.length() > 2 else nm
			var lbl: Label = UiTheme.make_label(short_nm, UiTheme.COLOR_GOLD, 10)
			lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
			sub_p.add_child(lbl)
		_contained_box.add_child(sub_p)


func get_held_object_id() -> int:
	return _held_object_id


func get_clothing_count() -> int:
	return _clothing_count


func get_clothing_id(slot_idx: int) -> int:
	if slot_idx < 0 or slot_idx >= _clothing_ids.size():
		return 0
	return _clothing_ids[slot_idx]


func get_clothing_contained_count(slot_idx: int) -> int:
	if slot_idx < 0 or slot_idx >= _clothing_contained.size():
		return 0
	var raw_slot: Variant = _clothing_contained[slot_idx]
	if raw_slot is Array:
		var arr: Array = raw_slot
		return arr.size()
	return 0


func get_contained_count() -> int:
	return _contained_count


func is_mounted() -> bool:
	return _mounted_object_id > 0


func get_mounted_contained_count() -> int:
	return _mounted_contained_ids.size()


func get_mounted_contained_ids() -> Array[int]:
	return _mounted_contained_ids.duplicate()


func adapt_to_viewport(vp_size: Vector2) -> void:
	if vp_size.x <= 0.0 or vp_size.y <= 0.0:
		return
	if vp_size.x < 1100.0:
		# Narrow viewport: stack cleanly above bottom corners
		offset_left = -210.0
		offset_right = 210.0
		offset_top = -170.0
		offset_bottom = -112.0
	else:
		offset_left = -220.0
		offset_right = 220.0
		offset_top = -104.0
		offset_bottom = -44.0


func reset() -> void:
	update_from_entity({})
