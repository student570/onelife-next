class_name RecipePanel
extends PanelContainer
## In-game recipe/tech-tree lookup panel ([T] toggle) with composite icons, segmented tabs, history stack, and structured recipe cards.

const MAX_SEARCH_RESULTS: int = 25
const MAX_RECIPES_PER_SECTION: int = 48
const MAX_RECENT_OIDS: int = 6
const TAB_CRAFT: String = "craft"
const TAB_MATERIAL: String = "material_uses"
const TAB_TOOL: String = "tool_uses"

signal panel_toggled(is_open: bool)

var asset_loader: AssetBundleLoader = null
var _search_edit: LineEdit = null
var _list_box: VBoxContainer = null
var _recipe_log: RichTextLabel = null
var _back_btn: Button = null
var _detail_icon: TextureRect = null
var _detail_title: Label = null
var _tab_bar: HBoxContainer = null
var _tab_craft_btn: Button = null
var _tab_material_btn: Button = null
var _tab_tool_btn: Button = null
var _recipe_scroll: ScrollContainer = null
var _recipe_rows_box: VBoxContainer = null
var _held_btn: Button = null
var _held_object_id: int = 0
var _selected_oid: int = 0
var _active_tab: String = TAB_CRAFT
var _history_stack: Array[int] = []
var _recent_oids: Array[int] = []
var _current_structured: Dictionary = {"craft": [], "material_uses": [], "tool_uses": []}


func _init() -> void:
	RecipePanelBuilder.build_ui(self)


static func format_special_slot_id(oid: int, slot_role: String) -> String:
	if slot_role == "actor":
		if oid == 0:
			return "空手"
		if oid == -1:
			return "等待衰减"
		if oid == -2:
			return "任意手持/交互"
	elif slot_role == "target":
		if oid == 0:
			return "无目标"
		if oid == -1:
			return "空地/直接使用"
	elif slot_role == "output":
		if oid <= 0:
			return "消耗"
	if oid == -1:
		return "等待衰减"
	if oid == -2:
		return "任意手持/交互"
	if oid <= 0:
		return "空"
	return "#%d" % oid


func set_held_object_id(oid: int) -> void:
	_held_object_id = oid
	if _held_btn != null:
		if oid > 0:
			var nm: String = _fmt_id(oid)
			var short_nm: String = (nm.substr(0, 12) + "…") if nm.length() > 12 else nm
			_held_btn.text = "查手持: " + short_nm
			var fallback_tag: String = "#%d" % oid
			_held_btn.tooltip_text = "查询手持物品: " + (fallback_tag if nm == fallback_tag else "%s (%s)" % [nm, fallback_tag])
		else:
			_held_btn.text = "查手持物"
			_held_btn.tooltip_text = ""


func _on_lookup_held_pressed() -> void:
	if _held_object_id <= 0:
		_show_status_message("当前未手持可查询物品")
		return
	select_object(_held_object_id)


func _normalize_oid(oid: int) -> int:
	if oid <= 0:
		return oid
	if asset_loader != null:
		return asset_loader.normalize_recipe_object_id(oid)
	return oid


func _is_valid_recipe_object(oid: int) -> bool:
	if oid <= 0 or asset_loader == null:
		return false
	if asset_loader.base_objects.has(oid) or asset_loader.dummy_overrides.has(oid):
		return true
	return not asset_loader.get_recipes_for(oid, 1).is_empty()


func select_object(oid: int) -> void:
	var norm_oid: int = _normalize_oid(oid)
	if norm_oid <= 0:
		return
	if _selected_oid > 0 and _selected_oid != norm_oid:
		_history_stack.append(_selected_oid)
		_update_back_button()
	if _search_edit != null:
		_search_edit.text = str(norm_oid)
		if _search_edit.is_inside_tree():
			_search_edit.release_focus()
	_refresh_search(norm_oid)


func navigate_to_object(oid: int) -> void:
	var norm_oid: int = _normalize_oid(oid)
	if norm_oid <= 0:
		return
	if not _is_valid_recipe_object(norm_oid):
		return
	if _selected_oid > 0 and _selected_oid != norm_oid:
		_history_stack.append(_selected_oid)
	_update_back_button()
	_show_recipes(norm_oid)


func navigate_back() -> void:
	if _history_stack.is_empty():
		_update_back_button()
		return
	var prev_oid: int = _history_stack.pop_back()
	_update_back_button()
	_show_recipes(prev_oid)


func get_history_depth() -> int:
	return _history_stack.size()


func get_recent_object_ids() -> Array[int]:
	return _recent_oids.duplicate()


func get_selected_object_id() -> int:
	return _selected_oid


func get_active_tab() -> String:
	return _active_tab


func set_active_tab(tab_key: String) -> void:
	if tab_key != TAB_CRAFT and tab_key != TAB_MATERIAL and tab_key != TAB_TOOL:
		return
	_active_tab = tab_key
	_update_tab_styles()
	_render_active_tab_rows()


func adapt_to_viewport(vp_size: Vector2) -> void:
	if vp_size.x <= 0.0 or vp_size.y <= 0.0:
		return
	var target_w: float = minf(840.0, maxf(1.0, vp_size.x - 32.0))
	var target_h: float = minf(520.0, maxf(1.0, vp_size.y - 32.0))
	offset_left = -target_w * 0.5
	offset_right = target_w * 0.5
	offset_top = -target_h * 0.5
	offset_bottom = target_h * 0.5


func set_panel_visible(open: bool) -> void:
	var changed: bool = visible != open
	visible = open
	if visible:
		if _selected_oid > 0 and asset_loader != null and asset_loader.loaded:
			if _list_box != null and _list_box.get_child_count() == 0:
				var saved_tab: String = _active_tab
				_refresh_search(_selected_oid)
				set_active_tab(saved_tab)
		else:
			_refresh_search()
		if _search_edit != null and _search_edit.is_inside_tree():
			_search_edit.release_focus()
	elif _search_edit != null and _search_edit.is_inside_tree():
		_search_edit.release_focus()
	if changed:
		panel_toggled.emit(visible)


func toggle_panel() -> void:
	set_panel_visible(not visible)


func reset() -> void:
	set_panel_visible(false)
	_held_object_id = 0
	_selected_oid = 0
	_active_tab = TAB_CRAFT
	_history_stack.clear()
	_recent_oids.clear()
	_current_structured = {"craft": [], "material_uses": [], "tool_uses": []}
	_update_back_button()
	_update_tab_labels()
	_update_tab_styles()
	set_held_object_id(0)
	if _search_edit != null:
		_search_edit.text = ""
	if _list_box != null:
		for ch: Node in _list_box.get_children():
			_list_box.remove_child(ch)
			ch.queue_free()
	_clear_recipe_rows()
	if _detail_icon != null:
		_detail_icon.texture = null
	if _detail_title != null:
		_detail_title.text = "选择左侧物品查看合成与用途"
		_detail_title.tooltip_text = ""
	if _recipe_log != null:
		_recipe_log.clear()


func _update_back_button() -> void:
	if _back_btn != null:
		_back_btn.disabled = _history_stack.is_empty()


func _clear_recipe_rows() -> void:
	if _recipe_rows_box == null:
		return
	for ch: Node in _recipe_rows_box.get_children():
		_recipe_rows_box.remove_child(ch)
		ch.queue_free()


func _show_status_message(msg: String) -> void:
	_clear_recipe_rows()
	if _recipe_rows_box != null:
		var lbl: Label = UiTheme.make_label(msg, UiTheme.COLOR_MUTED, 13)
		_recipe_rows_box.add_child(lbl)
	if _recipe_log != null:
		_recipe_log.clear()
		_recipe_log.add_text(msg)


func _refresh_search(preferred_oid: int = 0) -> void:
	RecipePanelBuilder.refresh_search(self, preferred_oid)


func _on_list_item_clicked(oid: int) -> void:
	if _selected_oid > 0 and _selected_oid != oid:
		_history_stack.append(_selected_oid)
		_update_back_button()
	_show_recipes(oid)


func _record_recent(oid: int) -> void:
	if oid <= 0:
		return
	var idx: int = _recent_oids.find(oid)
	if idx >= 0:
		_recent_oids.remove_at(idx)
	_recent_oids.push_front(oid)
	while _recent_oids.size() > MAX_RECENT_OIDS:
		var _drop: Variant = _recent_oids.pop_back()


func _show_recipes(oid: int) -> void:
	_selected_oid = oid
	_record_recent(oid)
	if _recipe_log == null:
		return
	_recipe_log.clear()
	_clear_recipe_rows()
	if asset_loader == null:
		return
	if _detail_icon != null:
		_detail_icon.texture = asset_loader.get_object_icon(oid, 36) if asset_loader.loaded else null
	if _detail_title != null:
		var disp_title: String = _fmt_id(oid)
		var fallback_id: String = "#%d" % oid
		var full_title: String = fallback_id if disp_title == fallback_id else "%s (%s)" % [disp_title, fallback_id]
		_detail_title.text = full_title
		_detail_title.tooltip_text = full_title

	_current_structured = asset_loader.get_structured_recipes(oid)
	var craft_rows: Array = _as_array(_current_structured.get(TAB_CRAFT, []))
	var mat_rows: Array = _as_array(_current_structured.get(TAB_MATERIAL, []))
	var tool_rows: Array = _as_array(_current_structured.get(TAB_TOOL, []))

	_update_tab_labels()
	if craft_rows.is_empty() and mat_rows.is_empty() and tool_rows.is_empty():
		_active_tab = TAB_CRAFT
		_update_tab_styles()
		_show_status_message("暂无相关合成配方")
		return

	if not craft_rows.is_empty():
		_active_tab = TAB_CRAFT
	elif not mat_rows.is_empty():
		_active_tab = TAB_MATERIAL
	else:
		_active_tab = TAB_TOOL
	_update_tab_styles()
	_render_active_tab_rows()
	_sync_mirror_log(craft_rows, mat_rows, tool_rows)


func _update_tab_labels() -> void:
	var craft_n: int = _as_array(_current_structured.get(TAB_CRAFT, [])).size()
	var mat_n: int = _as_array(_current_structured.get(TAB_MATERIAL, [])).size()
	var tool_n: int = _as_array(_current_structured.get(TAB_TOOL, [])).size()
	if _tab_craft_btn != null:
		_tab_craft_btn.text = "如何制作 (%d)" % craft_n
	if _tab_material_btn != null:
		_tab_material_btn.text = "原料用途 (%d)" % mat_n
	if _tab_tool_btn != null:
		_tab_tool_btn.text = "工具用途 (%d)" % tool_n


func _update_tab_styles() -> void:
	var pairs: Array[Dictionary] = [
		{"btn": _tab_craft_btn, "key": TAB_CRAFT},
		{"btn": _tab_material_btn, "key": TAB_MATERIAL},
		{"btn": _tab_tool_btn, "key": TAB_TOOL},
	]
	for p: Dictionary in pairs:
		var btn_v: Variant = p["btn"]
		if not (btn_v is Button):
			continue
		var btn: Button = btn_v
		var is_active: bool = str(p["key"]) == _active_tab
		btn.add_theme_stylebox_override("normal", UiTheme.make_slot_style(is_active, 5))
		btn.add_theme_color_override("font_color", UiTheme.COLOR_GOLD if is_active else UiTheme.COLOR_CREAM)


func _render_active_tab_rows() -> void:
	RecipeCardRenderer.render_active_tab_rows(self)


func _build_recipe_row_card(rec: Dictionary) -> PanelContainer:
	return RecipeCardRenderer.build_recipe_row_card(self, rec)


func _make_slot_widget(oid: int, slot_role: String) -> Control:
	return RecipeCardRenderer.make_slot_widget(self, oid, slot_role)


func _sync_mirror_log(craft_rows: Array, mat_rows: Array, tool_rows: Array) -> void:
	RecipeCardRenderer.sync_mirror_log(self, craft_rows, mat_rows, tool_rows)


func _append_mirror_section(header: String, rows: Array) -> void:
	RecipeCardRenderer.append_mirror_section(self, header, rows)


func _format_output_summary(na: int, nt: int) -> String:
	if na <= 0 and nt <= 0:
		return "消耗"
	if na > 0 and nt <= 0:
		return _fmt_id(na)
	if na <= 0 and nt > 0:
		return _fmt_id(nt)
	return "%s + %s" % [_fmt_id(na), _fmt_id(nt)]


func _fmt_slot(oid: int, slot_role: String) -> String:
	if oid <= 0:
		return format_special_slot_id(oid, slot_role)
	return _fmt_id(oid)


func _on_meta_clicked(meta: Variant) -> void:
	var s: String = str(meta).strip_edges()
	if s.is_valid_int():
		var target_oid: int = int(s)
		if target_oid > 0:
			navigate_to_object(target_oid)


func _fmt_id(oid: int) -> String:
	if oid <= 0:
		return format_special_slot_id(oid, "")
	return asset_loader.get_object_display_name(oid) if asset_loader != null else "#%d" % oid


static func _as_array(v: Variant) -> Array:
	if v is Array:
		var a: Array = v
		return a
	return []
