class_name EquipmentBar
extends PanelContainer
## Bottom-center visual equipment bar: held slot, dynamic container sub-slots, 6 clothing slots, and mount badge.

const CLOTHING_SLOT_NAMES: Array[String] = ["头", "身", "腿", "左鞋", "右鞋", "背"]
const MAX_CONTAINED_SLOTS: int = 12
const MAX_VISIBLE_CONTAINED_SLOTS: int = 6
const MAX_VISIBLE_MOUNT_SLOTS: int = 6

signal held_slot_clicked(object_id: int)
signal clothing_slot_clicked(slot_index: int, worn_object_id: int, button_index: int)
signal contained_slot_clicked(slot_index: int, item_object_id: int, button_index: int)
signal mount_badge_clicked(mounted_object_id: int, button_index: int)
signal mount_contained_slot_clicked(slot_index: int, item_object_id: int, button_index: int)

var asset_loader: AssetBundleLoader = null
var world_view: WorldView = null

var _main_row: HBoxContainer = null
var _cloth_row: HBoxContainer = null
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

var _style_slot_inactive: StyleBoxFlat = null
var _style_slot_active: StyleBoxFlat = null
var _style_sub_slot: StyleBoxFlat = null
var _style_mount_sub_slot: StyleBoxFlat = null
var _last_state_sig: String = ""
var _has_state_sig: bool = false
var rebuild_count: int = 0

var _held_object_id: int = 0
var _held_player_id: int = 0
var _mounted_object_id: int = 0
var _contained_count: int = 0
var _clothing_count: int = 0
var _clothing_ids: Array[int] = [0, 0, 0, 0, 0, 0]
var _clothing_contained: Array = [[], [], [], [], [], []]
var _contained_ids: Array[int] = []
var _contained_raw_indices: Array[int] = []
var _mounted_contained_ids: Array[int] = []
var _mounted_contained_raw_indices: Array[int] = []
var _viewport_width: float = 0.0
var _compact_mode: bool = false
var _narrow_mode: bool = false
var _last_entity_data: Dictionary = {}
var _has_entity_data: bool = false
var _contained_page_offset: int = 0
var _mount_contained_page_offset: int = 0
var _prev_held_oid_for_page: int = 0
var _prev_mounted_oid_for_page: int = 0


func _init() -> void:
	EquipmentBarBuilder.build_ui(self)


func _make_icon_rect(px: float) -> TextureRect:
	return EquipmentBarBuilder.make_icon_rect(px)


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


func _on_mount_contained_slot_gui_input(event: InputEvent, slot_idx: int, item_oid: int) -> void:
	if event is InputEventMouseButton:
		var mb: InputEventMouseButton = event as InputEventMouseButton
		if mb.pressed and (mb.button_index == MOUSE_BUTTON_LEFT or mb.button_index == MOUSE_BUTTON_RIGHT):
			mount_contained_slot_clicked.emit(slot_idx, item_oid, mb.button_index)
			accept_event()


func _on_contained_more_gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		var mb: InputEventMouseButton = event as InputEventMouseButton
		if mb.pressed and (mb.button_index == MOUSE_BUTTON_LEFT or mb.button_index == MOUSE_BUTTON_RIGHT):
			cycle_contained_page(1 if mb.button_index == MOUSE_BUTTON_LEFT else -1)
			accept_event()


func _on_mount_contained_more_gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		var mb: InputEventMouseButton = event as InputEventMouseButton
		if mb.pressed and (mb.button_index == MOUSE_BUTTON_LEFT or mb.button_index == MOUSE_BUTTON_RIGHT):
			cycle_mount_contained_page(1 if mb.button_index == MOUSE_BUTTON_LEFT else -1)
			accept_event()


func cycle_contained_page(step_dir: int = 1) -> void:
	var total: int = _contained_ids.size()
	var slot_caps: Vector2i = _get_visible_slot_caps(total > 0, _mounted_object_id > 0)
	var page_size: int = maxi(1, mini(MAX_CONTAINED_SLOTS, slot_caps.x))
	if total <= page_size:
		_contained_page_offset = 0
		return
	if step_dir >= 0:
		_contained_page_offset += page_size
		if _contained_page_offset >= total:
			_contained_page_offset = 0
	else:
		_contained_page_offset -= page_size
		if _contained_page_offset < 0:
			_contained_page_offset = ((total - 1) / page_size) * page_size
	if _has_entity_data:
		_rebuild_contained_slots(_last_entity_data.get("held_contained_ids", []), slot_caps.x, _last_entity_data.get("held_contained_sub_ids", []))


func cycle_mount_contained_page(step_dir: int = 1) -> void:
	var total: int = _mounted_contained_ids.size()
	var slot_caps: Vector2i = _get_visible_slot_caps(_contained_count > 0, _mounted_object_id > 0)
	var page_size: int = maxi(1, mini(MAX_CONTAINED_SLOTS, slot_caps.y))
	if total <= page_size:
		_mount_contained_page_offset = 0
		return
	if step_dir >= 0:
		_mount_contained_page_offset += page_size
		if _mount_contained_page_offset >= total:
			_mount_contained_page_offset = 0
	else:
		_mount_contained_page_offset -= page_size
		if _mount_contained_page_offset < 0:
			_mount_contained_page_offset = ((total - 1) / page_size) * page_size
	if _has_entity_data:
		EquipmentBarRenderer.update_mount_panel(self, _last_entity_data, slot_caps.y)


func get_contained_page_offset() -> int:
	return _contained_page_offset


func get_mount_contained_page_offset() -> int:
	return _mount_contained_page_offset


func click_clothing_slot(slot_idx: int, button_index: int = MOUSE_BUTTON_LEFT) -> void:
	var worn_oid: int = _clothing_ids[slot_idx] if (slot_idx >= 0 and slot_idx < _clothing_ids.size()) else 0
	clothing_slot_clicked.emit(slot_idx, worn_oid, button_index)


func click_contained_slot(slot_idx: int, button_index: int = MOUSE_BUTTON_LEFT) -> void:
	var raw_idx: int = _contained_raw_indices[slot_idx] if (slot_idx >= 0 and slot_idx < _contained_raw_indices.size()) else slot_idx
	var item_oid: int = _contained_ids[slot_idx] if (slot_idx >= 0 and slot_idx < _contained_ids.size()) else 0
	contained_slot_clicked.emit(raw_idx, item_oid, button_index)


func click_mount_contained_slot(slot_idx: int, button_index: int = MOUSE_BUTTON_LEFT) -> void:
	var raw_idx: int = _mounted_contained_raw_indices[slot_idx] if (slot_idx >= 0 and slot_idx < _mounted_contained_raw_indices.size()) else slot_idx
	var item_oid: int = _mounted_contained_ids[slot_idx] if (slot_idx >= 0 and slot_idx < _mounted_contained_ids.size()) else 0
	mount_contained_slot_clicked.emit(raw_idx, item_oid, button_index)


func resolve_held_player_name(ed: Dictionary, held_pid: int) -> String:
	if held_pid <= 0:
		return ""
	if world_view != null and is_instance_valid(world_view) and world_view._entities.has(held_pid):
		var raw_ent: Variant = world_view._entities[held_pid]
		if raw_ent is Dictionary:
			var ent_d: Dictionary = raw_ent
			var synced_name: String = str(ent_d.get("name", "")).strip_edges()
			if synced_name != "":
				return synced_name
	return str(ed.get("held_player_name", "")).strip_edges()


func _resolve_name(oid: int) -> String:
	if oid <= 0:
		return ""
	if asset_loader != null:
		return asset_loader.get_object_display_name(oid)
	return "#%d" % oid


func _resolve_tex(oid: int, px: int = 28) -> Texture2D:
	if oid <= 0 or asset_loader == null or not asset_loader.loaded:
		return null
	return asset_loader.get_object_icon(oid, px)


func _build_state_signature(ed: Dictionary) -> String:
	return EquipmentBarBuilder.build_state_signature(self, ed)


func _get_visible_slot_caps(has_contained: bool, has_mount: bool) -> Vector2i:
	if not _compact_mode:
		return Vector2i(MAX_VISIBLE_CONTAINED_SLOTS, MAX_VISIBLE_MOUNT_SLOTS)
	if has_contained and has_mount:
		return Vector2i(1, 1)
	if has_contained:
		return Vector2i(4, 0)
	if has_mount:
		return Vector2i(0, 4)
	return Vector2i(2, 2)


func _apply_compact_metrics() -> void:
	if _main_row != null:
		_main_row.add_theme_constant_override("separation", 4 if _compact_mode else 6)
	if _cloth_row != null:
		_cloth_row.add_theme_constant_override("separation", 2 if _compact_mode else 4)
	if _held_panel != null:
		_held_panel.custom_minimum_size = Vector2(96.0, 44.0) if _compact_mode else Vector2(118.0, 44.0)
	if _contained_box != null:
		_contained_box.add_theme_constant_override("separation", 2 if _compact_mode else 3)
	for slot_p: PanelContainer in _cloth_panels:
		slot_p.custom_minimum_size = Vector2(34.0, 42.0) if _compact_mode else Vector2(38.0, 42.0)


func update_from_entity(ed: Dictionary) -> void:
	_last_entity_data = ed.duplicate(true)
	_has_entity_data = true
	var sig: String = _build_state_signature(ed)
	if _has_state_sig and sig == _last_state_sig:
		return
	_last_state_sig = sig
	_has_state_sig = true
	rebuild_count += 1

	_held_player_id = HudStatsBinder.safe_int(ed, "held_player_id", 0)
	_held_object_id = HudStatsBinder.safe_int(ed, "held_object_id", 0)
	if _held_object_id != _prev_held_oid_for_page or _held_object_id <= 0:
		_contained_page_offset = 0
		_prev_held_oid_for_page = _held_object_id
	var next_mount_oid: int = HudStatsBinder.safe_int(ed, "mounted_object_id", 0)
	if next_mount_oid != _prev_mounted_oid_for_page or next_mount_oid <= 0:
		_mount_contained_page_offset = 0
		_prev_mounted_oid_for_page = next_mount_oid
	var has_held: bool = _held_player_id > 0 or _held_object_id > 0
	if _held_panel != null:
		_held_panel.add_theme_stylebox_override(
			"panel", _style_slot_active if has_held else _style_slot_inactive
		)
	if _held_player_id > 0:
		var baby_name: String = resolve_held_player_name(ed, _held_player_id)
		var txt: String = ("婴儿 %s" % baby_name) if baby_name != "" else ("婴儿 #%d" % _held_player_id)
		_held_name_lbl.text = txt
		_held_panel.tooltip_text = "怀抱: " + txt
		_held_icon.texture = null
	elif _held_object_id > 0:
		var item_name: String = _resolve_name(_held_object_id)
		_held_name_lbl.text = item_name
		_held_panel.tooltip_text = EquipmentBarRenderer.format_held_tooltip(self, _held_object_id, item_name)
		_held_icon.texture = _resolve_tex(_held_object_id, 28)
	else:
		_held_name_lbl.text = "空"
		_held_panel.tooltip_text = "手持: 空"
		_held_icon.texture = null

	var raw_hcont_check: Variant = ed.get("held_contained_ids", [])
	var has_held_cont: bool = false
	if raw_hcont_check is Array:
		var hc_chk: Array = raw_hcont_check
		for hcv: Variant in hc_chk:
			if HudStatsBinder.safe_int_val(hcv, 0) > 0:
				has_held_cont = true
				break
	var has_mount_now: bool = next_mount_oid > 0
	var slot_caps: Vector2i = _get_visible_slot_caps(has_held_cont, has_mount_now)

	_rebuild_contained_slots(ed.get("held_contained_ids", []), slot_caps.x, ed.get("held_contained_sub_ids", []))
	EquipmentBarRenderer.update_clothing_slots(self, ed)
	EquipmentBarRenderer.update_mount_panel(self, ed, slot_caps.y)


func _rebuild_contained_slots(
	raw_contained: Variant,
	max_visible: int = MAX_VISIBLE_CONTAINED_SLOTS,
	raw_sub_ids: Variant = []
) -> void:
	EquipmentBarRenderer.rebuild_contained_slots(self, raw_contained, max_visible, raw_sub_ids)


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
	_viewport_width = vp_size.x
	var want_compact: bool = vp_size.x < 1600.0
	var want_narrow: bool = vp_size.x < 1100.0
	if want_compact != _compact_mode or want_narrow != _narrow_mode:
		_compact_mode = want_compact
		_narrow_mode = want_narrow
		_apply_compact_metrics()
		if _has_entity_data:
			update_from_entity(_last_entity_data)
	if vp_size.x < 1100.0:
		offset_left = -310.0
		offset_right = 110.0
		offset_top = -166.0
		offset_bottom = -108.0
	elif vp_size.x < 1600.0:
		offset_left = -180.0
		offset_right = 260.0
		offset_top = -104.0
		offset_bottom = -44.0
	else:
		offset_left = -220.0
		offset_right = 220.0
		offset_top = -104.0
		offset_bottom = -44.0


func reset() -> void:
	_has_state_sig = false
	_last_state_sig = ""
	_contained_page_offset = 0
	_mount_contained_page_offset = 0
	_prev_held_oid_for_page = 0
	_prev_mounted_oid_for_page = 0
	update_from_entity({})
