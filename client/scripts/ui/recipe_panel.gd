class_name RecipePanel
extends PanelContainer
## In-game recipe/tech-tree lookup panel ([T] toggle) with debounced search, pooled list items, and frame-budgeted cards/icons.

const MAX_SEARCH_RESULTS: int = 25
const MAX_RECIPES_PER_SECTION: int = 24
const INITIAL_CARDS_SYNC: int = 8
const CARDS_PER_FRAME: int = 6
const ICONS_PER_FRAME: int = 5
const SEARCH_DEBOUNCE_SEC: float = 0.15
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
var _search_debounce_left: float = -1.0
var _last_executed_query: String = ""
var _last_search_total: int = 0
var _list_render_gen: int = 0
var _card_render_gen: int = 0
var _detail_render_gen: int = 0
var _list_btn_pool: Array[Button] = []
var _pending_icon_tasks: Array[Dictionary] = []
var _pending_card_rows: Array = []
var _pending_card_index: int = 0
var _pending_card_hidden: int = 0


func _init() -> void:
	RecipePanelBuilder.build_ui(self)


func _notification(what: int) -> void:
	if what == NOTIFICATION_PREDELETE:
		for btn: Button in _list_btn_pool:
			if is_instance_valid(btn) and btn.get_parent() == null:
				btn.free()
		_list_btn_pool.clear()


func _process(delta: float) -> void:
	if not visible:
		return
	if _search_debounce_left >= 0.0:
		_search_debounce_left -= delta
		if _search_debounce_left <= 0.0:
			_search_debounce_left = -1.0
			_refresh_search()
	RecipeCardRenderer.process_frame_budgets(self)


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
	elif slot_role == "output" and oid <= 0:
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
	if _held_btn == null:
		return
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


func _schedule_debounced_search() -> void:
	_search_debounce_left = SEARCH_DEBOUNCE_SEC


func has_pending_debounced_search() -> bool:
	return _search_debounce_left >= 0.0


func flush_debounced_search() -> void:
	if _search_debounce_left >= 0.0:
		_search_debounce_left = -1.0
		_refresh_search()


func get_last_search_total() -> int:
	return _last_search_total


func get_pending_icon_count() -> int:
	return _pending_icon_tasks.size()


func get_pending_card_count() -> int:
	return maxi(0, _pending_card_rows.size() - _pending_card_index)


func _normalize_oid(oid: int) -> int:
	if oid <= 0:
		return oid
	return asset_loader.normalize_recipe_object_id(oid) if asset_loader != null else oid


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
	if norm_oid <= 0 or not _is_valid_recipe_object(norm_oid):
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
		var cur_q: String = _search_edit.text.strip_edges() if _search_edit != null else ""
		if _selected_oid > 0 and asset_loader != null and asset_loader.loaded:
			if cur_q != _last_executed_query:
				_refresh_search()
			elif _list_box != null and _list_box.get_child_count() == 0:
				var saved_tab: String = _active_tab
				_refresh_search(_selected_oid)
				set_active_tab(saved_tab)
		else:
			_refresh_search()
		if _search_edit != null and _search_edit.is_inside_tree():
			_search_edit.release_focus()
	else:
		_search_debounce_left = -1.0
		if _search_edit != null and _search_edit.is_inside_tree():
			_search_edit.release_focus()
	if changed:
		panel_toggled.emit(visible)


func toggle_panel() -> void:
	set_panel_visible(not visible)


func reset() -> void:
	RecipePanelBuilder.reset_panel(self)


func _update_back_button() -> void:
	if _back_btn != null:
		_back_btn.disabled = _history_stack.is_empty()


func _clear_recipe_rows() -> void:
	_pending_card_rows.clear()
	_pending_card_index = 0
	_pending_card_hidden = 0
	_card_render_gen += 1
	RecipeCardRenderer.prune_icon_tasks(self, "card")
	if _recipe_rows_box == null:
		return
	for ch: Node in _recipe_rows_box.get_children():
		_recipe_rows_box.remove_child(ch)
		ch.queue_free()


func _show_status_message(msg: String) -> void:
	_clear_recipe_rows()
	if _recipe_rows_box != null:
		_recipe_rows_box.add_child(UiTheme.make_label(msg, UiTheme.COLOR_MUTED, 13))
	if _recipe_log != null:
		_recipe_log.clear()
		_recipe_log.add_text(msg)


func _refresh_search(preferred_oid: int = 0) -> void:
	_search_debounce_left = -1.0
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
	RecipePanelBuilder.show_recipes(self, oid)


func _update_tab_labels() -> void:
	RecipePanelBuilder.update_tab_labels(self)


func _update_tab_styles() -> void:
	RecipePanelBuilder.update_tab_styles(self)


func _render_active_tab_rows() -> void:
	RecipeCardRenderer.render_active_tab_rows(self)


func _sync_mirror_log(craft_rows: Array, mat_rows: Array, tool_rows: Array) -> void:
	RecipeCardRenderer.sync_mirror_log(self, craft_rows, mat_rows, tool_rows)


func _format_output_summary(na: int, nt: int) -> String:
	if na <= 0 and nt <= 0:
		return "消耗"
	if na > 0 and nt <= 0:
		return _fmt_id(na)
	if na <= 0 and nt > 0:
		return _fmt_id(nt)
	return "%s + %s" % [_fmt_id(na), _fmt_id(nt)]


func _fmt_slot(oid: int, slot_role: String) -> String:
	return format_special_slot_id(oid, slot_role) if oid <= 0 else _fmt_id(oid)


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
