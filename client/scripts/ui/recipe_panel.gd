class_name RecipePanel
extends PanelContainer
## In-game recipe/tech-tree lookup panel ([T] toggle) with 24x24 icons, bidirectional jump, and held-item shortcut.

const MAX_SEARCH_RESULTS: int = 25
const MAX_RECIPES_PER_SECTION: int = 48

signal panel_toggled(is_open: bool)

var asset_loader: AssetBundleLoader = null
var _search_edit: LineEdit = null
var _list_box: VBoxContainer = null
var _recipe_log: RichTextLabel = null
var _detail_icon: TextureRect = null
var _detail_title: Label = null
var _held_btn: Button = null
var _held_object_id: int = 0
var _selected_oid: int = 0


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	offset_left = -320.0
	offset_right = 320.0
	offset_top = -215.0
	offset_bottom = 215.0
	visible = false
	theme = UiTheme.get_theme()
	add_theme_stylebox_override("panel", UiTheme.make_card_style())

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 6)
	add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	hdr.add_theme_constant_override("separation", 6)
	vbox.add_child(hdr)
	var title: Label = UiTheme.make_label("合成配方查询 [T]", UiTheme.COLOR_GOLD, 16)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	_held_btn = UiTheme.make_button("查手持物")
	var _ce: int = _held_btn.pressed.connect(_on_lookup_held_pressed)
	hdr.add_child(_held_btn)
	var close_btn: Button = UiTheme.make_button("X")
	_ce = close_btn.pressed.connect(func() -> void: set_panel_visible(false))
	hdr.add_child(close_btn)

	var srow: HBoxContainer = HBoxContainer.new()
	srow.add_theme_constant_override("separation", 6)
	vbox.add_child(srow)
	_search_edit = LineEdit.new()
	_search_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_search_edit.placeholder_text = "输入物品名称或 ID 搜索..."
	_ce = _search_edit.text_submitted.connect(func(_t: String) -> void: _refresh_search())
	srow.add_child(_search_edit)
	var sbtn: Button = UiTheme.make_button("搜索")
	_ce = sbtn.pressed.connect(func() -> void: _refresh_search())
	srow.add_child(sbtn)

	var split: HBoxContainer = HBoxContainer.new()
	split.size_flags_vertical = Control.SIZE_EXPAND_FILL
	split.add_theme_constant_override("separation", 8)
	vbox.add_child(split)

	var sc_left: ScrollContainer = ScrollContainer.new()
	sc_left.custom_minimum_size = Vector2(220.0, 0.0)
	split.add_child(sc_left)
	_list_box = VBoxContainer.new()
	_list_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_list_box.add_theme_constant_override("separation", 3)
	sc_left.add_child(_list_box)

	var right_v: VBoxContainer = VBoxContainer.new()
	right_v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right_v.size_flags_vertical = Control.SIZE_EXPAND_FILL
	right_v.add_theme_constant_override("separation", 4)
	split.add_child(right_v)

	var detail_hdr: HBoxContainer = HBoxContainer.new()
	detail_hdr.add_theme_constant_override("separation", 6)
	right_v.add_child(detail_hdr)

	_detail_icon = TextureRect.new()
	_detail_icon.custom_minimum_size = Vector2(24.0, 24.0)
	_detail_icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_detail_icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	detail_hdr.add_child(_detail_icon)

	_detail_title = UiTheme.make_label("选择左侧物品查看合成与用途", UiTheme.COLOR_AMBER, 13)
	_detail_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_detail_title.clip_text = true
	_detail_title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	detail_hdr.add_child(_detail_title)

	_recipe_log = RichTextLabel.new()
	_recipe_log.bbcode_enabled = false
	_recipe_log.selection_enabled = true
	_recipe_log.meta_underlined = true
	_recipe_log.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_recipe_log.size_flags_vertical = Control.SIZE_EXPAND_FILL
	_ce = _recipe_log.meta_clicked.connect(_on_meta_clicked)
	right_v.add_child(_recipe_log)


func set_held_object_id(oid: int) -> void:
	_held_object_id = oid
	if _held_btn != null:
		if oid > 0:
			var nm: String = _fmt_id(oid)
			_held_btn.text = "查手持: " + (nm.substr(0, 6) if nm.length() > 6 else nm)
		else:
			_held_btn.text = "查手持物"


func _on_lookup_held_pressed() -> void:
	if _held_object_id <= 0:
		if _recipe_log != null:
			_recipe_log.clear()
			_recipe_log.add_text("当前未手持可查询物品")
		return
	select_object(_held_object_id)


func select_object(oid: int) -> void:
	if oid <= 0:
		return
	if _search_edit != null:
		_search_edit.text = str(oid)
		_search_edit.release_focus()
	_refresh_search(oid)


func get_selected_object_id() -> int:
	return _selected_oid


func set_panel_visible(open: bool) -> void:
	var changed: bool = visible != open
	visible = open
	if visible:
		_refresh_search()
		if _search_edit != null:
			_search_edit.release_focus()
	elif _search_edit != null:
		_search_edit.release_focus()
	if changed:
		panel_toggled.emit(visible)


func toggle_panel() -> void:
	set_panel_visible(not visible)


func reset() -> void:
	set_panel_visible(false)
	_held_object_id = 0
	_selected_oid = 0
	set_held_object_id(0)
	if _search_edit != null:
		_search_edit.text = ""
	if _list_box != null:
		for ch: Node in _list_box.get_children():
			_list_box.remove_child(ch)
			ch.queue_free()
	if _detail_icon != null:
		_detail_icon.texture = null
	if _detail_title != null:
		_detail_title.text = "选择左侧物品查看合成与用途"
	if _recipe_log != null:
		_recipe_log.clear()


func _refresh_search(preferred_oid: int = 0) -> void:
	if _list_box == null or _recipe_log == null or _search_edit == null:
		return
	for ch: Node in _list_box.get_children():
		_list_box.remove_child(ch)
		ch.queue_free()
	if asset_loader == null or not asset_loader.loaded:
		_recipe_log.clear()
		_recipe_log.add_text("资产包未加载")
		return
	var ids: Array[int] = asset_loader.search_objects(_search_edit.text, MAX_SEARCH_RESULTS + 1)
	if ids.is_empty():
		_recipe_log.clear()
		_recipe_log.add_text("未找到匹配物品")
		if _detail_icon != null:
			_detail_icon.texture = null
		if _detail_title != null:
			_detail_title.text = "无匹配结果"
		return
	var truncated: bool = ids.size() > MAX_SEARCH_RESULTS
	var count: int = mini(ids.size(), MAX_SEARCH_RESULTS)
	for i: int in range(count):
		var oid: int = ids[i]
		var lbl: String = "%s (#%d)" % [asset_loader.get_object_display_name(oid), oid]
		var btn: Button = UiTheme.make_button(lbl)
		btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
		btn.clip_text = true
		btn.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		var tex: Texture2D = asset_loader.get_object_texture(oid)
		if tex != null:
			btn.icon = tex
			btn.expand_icon = true
			btn.add_theme_constant_override("icon_max_width", 24)
		var _ce: int = btn.pressed.connect(func() -> void: _show_recipes(oid))
		_list_box.add_child(btn)
	if truncated:
		var cap_lbl: Label = UiTheme.make_label(
			"仅显示前 %d 条结果，请细化搜索词" % MAX_SEARCH_RESULTS,
			UiTheme.COLOR_MUTED,
			11,
		)
		cap_lbl.clip_text = true
		cap_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		_list_box.add_child(cap_lbl)
	if preferred_oid > 0:
		_show_recipes(preferred_oid)
	elif count > 0:
		_show_recipes(ids[0])


func _show_recipes(oid: int) -> void:
	_selected_oid = oid
	if _recipe_log == null:
		return
	_recipe_log.clear()
	if asset_loader == null:
		return
	if _detail_icon != null:
		_detail_icon.texture = asset_loader.get_object_texture(oid) if asset_loader.loaded else null
	if _detail_title != null:
		_detail_title.text = "%s (#%d)" % [_fmt_id(oid), oid]

	var all_recipes: Array[Dictionary] = asset_loader.get_recipes_for(oid, -1)
	if all_recipes.is_empty():
		_recipe_log.add_text("暂无相关合成配方")
		return

	var all_sources: Array[Dictionary] = []
	var all_usages: Array[Dictionary] = []
	for r: Dictionary in all_recipes:
		var a: int = int(r.get("actor", 0))
		var t: int = int(r.get("target", 0))
		var na: int = int(r.get("new_actor", 0))
		var nt: int = int(r.get("new_target", 0))
		if na == oid or nt == oid:
			all_sources.append(r)
		if a == oid or t == oid:
			all_usages.append(r)

	_append_section("【如何制作（合成来源）】", all_sources, MAX_RECIPES_PER_SECTION)
	_recipe_log.add_text("\n")
	_append_section("【用途（可参与合成）】", all_usages, MAX_RECIPES_PER_SECTION)


func _append_section(header: String, rows: Array[Dictionary], max_rows: int = MAX_RECIPES_PER_SECTION) -> void:
	_recipe_log.push_color(UiTheme.COLOR_GOLD)
	_recipe_log.add_text("%s (%d)\n" % [header, rows.size()])
	_recipe_log.pop()
	if rows.is_empty():
		_recipe_log.push_color(UiTheme.COLOR_MUTED)
		_recipe_log.add_text("  （无）\n")
		_recipe_log.pop()
		return
	var show_n: int = rows.size() if max_rows <= 0 else mini(rows.size(), max_rows)
	for i: int in range(show_n):
		var r: Dictionary = rows[i]
		_append_item_token(int(r.get("actor", 0)))
		_recipe_log.add_text(" + ")
		_append_item_token(int(r.get("target", 0)))
		_recipe_log.add_text(" -> ")
		_append_item_token(int(r.get("new_actor", 0)))
		_recipe_log.add_text(" + ")
		_append_item_token(int(r.get("new_target", 0)))
		_recipe_log.add_text("\n")
	if rows.size() > show_n:
		_recipe_log.push_color(UiTheme.COLOR_MUTED)
		_recipe_log.add_text("  … 另有 %d 条配方未展开\n" % (rows.size() - show_n))
		_recipe_log.pop()


func _append_item_token(oid: int) -> void:
	if oid > 0 and asset_loader != null and asset_loader.loaded:
		var tex: Texture2D = asset_loader.get_object_texture(oid)
		if tex != null:
			_recipe_log.add_image(tex, 18, 18)
			_recipe_log.add_text(" ")
	if oid > 0:
		_recipe_log.push_meta(str(oid))
		_recipe_log.push_color(UiTheme.COLOR_AMBER if oid != _selected_oid else UiTheme.COLOR_MINT)
		_recipe_log.add_text(_fmt_id(oid))
		_recipe_log.pop()
		_recipe_log.pop()
	else:
		_recipe_log.add_text(_fmt_id(oid))


func _on_meta_clicked(meta: Variant) -> void:
	var s: String = str(meta).strip_edges()
	if s.is_valid_int():
		var target_oid: int = int(s)
		if target_oid > 0:
			select_object(target_oid)


func _fmt_id(oid: int) -> String:
	if oid == -1:
		return "时间/自动"
	if oid <= 0:
		return "空"
	return asset_loader.get_object_display_name(oid) if asset_loader != null else "#%d" % oid
