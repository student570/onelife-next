class_name RecipePanelBuilder
extends RefCounted
## UI construction, list button pooling, and debounced search-list rendering helper for RecipePanel.


static func build_ui(panel: RecipePanel) -> void:
	panel.anchor_left = 0.5
	panel.anchor_right = 0.5
	panel.anchor_top = 0.5
	panel.anchor_bottom = 0.5
	panel.offset_left = -420.0
	panel.offset_right = 420.0
	panel.offset_top = -260.0
	panel.offset_bottom = 260.0
	panel.visible = false
	panel.theme = UiTheme.get_theme()
	panel.add_theme_stylebox_override("panel", UiTheme.make_card_style())

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 6)
	panel.add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	hdr.add_theme_constant_override("separation", 6)
	vbox.add_child(hdr)
	var title: Label = UiTheme.make_label("合成配方查询 [T]", UiTheme.COLOR_GOLD, 16)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	panel._held_btn = UiTheme.make_button("查手持物")
	var _ce: int = panel._held_btn.pressed.connect(panel._on_lookup_held_pressed)
	hdr.add_child(panel._held_btn)
	var close_btn: Button = UiTheme.make_button("X")
	_ce = close_btn.pressed.connect(func() -> void: panel.set_panel_visible(false))
	hdr.add_child(close_btn)

	var srow: HBoxContainer = HBoxContainer.new()
	srow.add_theme_constant_override("separation", 6)
	vbox.add_child(srow)
	panel._search_edit = LineEdit.new()
	panel._search_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panel._search_edit.placeholder_text = "输入物品名称或 ID 搜索..."
	panel._search_edit.clear_button_enabled = true
	_ce = panel._search_edit.text_submitted.connect(func(_t: String) -> void: panel._refresh_search())
	_ce = panel._search_edit.text_changed.connect(func(_t: String) -> void: panel._schedule_debounced_search())
	srow.add_child(panel._search_edit)
	var sbtn: Button = UiTheme.make_button("搜索")
	_ce = sbtn.pressed.connect(func() -> void: panel._refresh_search())
	srow.add_child(sbtn)

	var split: HBoxContainer = HBoxContainer.new()
	split.size_flags_vertical = Control.SIZE_EXPAND_FILL
	split.add_theme_constant_override("separation", 10)
	vbox.add_child(split)

	var sc_left: ScrollContainer = ScrollContainer.new()
	sc_left.custom_minimum_size = Vector2(240.0, 0.0)
	sc_left.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	split.add_child(sc_left)
	panel._list_box = VBoxContainer.new()
	panel._list_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panel._list_box.add_theme_constant_override("separation", 3)
	sc_left.add_child(panel._list_box)

	var right_v: VBoxContainer = VBoxContainer.new()
	right_v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	right_v.size_flags_vertical = Control.SIZE_EXPAND_FILL
	right_v.add_theme_constant_override("separation", 6)
	split.add_child(right_v)

	var detail_hdr: HBoxContainer = HBoxContainer.new()
	detail_hdr.add_theme_constant_override("separation", 8)
	detail_hdr.alignment = BoxContainer.ALIGNMENT_CENTER
	right_v.add_child(detail_hdr)

	panel._back_btn = UiTheme.make_button("← 返回")
	panel._back_btn.disabled = true
	_ce = panel._back_btn.pressed.connect(panel.navigate_back)
	detail_hdr.add_child(panel._back_btn)

	panel._detail_icon = TextureRect.new()
	panel._detail_icon.custom_minimum_size = Vector2(36.0, 36.0)
	panel._detail_icon.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	panel._detail_icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	detail_hdr.add_child(panel._detail_icon)

	panel._detail_title = UiTheme.make_label("选择左侧物品查看合成与用途", UiTheme.COLOR_AMBER, 15)
	panel._detail_title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panel._detail_title.clip_text = true
	panel._detail_title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	detail_hdr.add_child(panel._detail_title)

	panel._tab_bar = HBoxContainer.new()
	panel._tab_bar.add_theme_constant_override("separation", 6)
	right_v.add_child(panel._tab_bar)

	panel._tab_craft_btn = UiTheme.make_button("如何制作 (0)")
	panel._tab_craft_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = panel._tab_craft_btn.pressed.connect(func() -> void: panel.set_active_tab(RecipePanel.TAB_CRAFT))
	panel._tab_bar.add_child(panel._tab_craft_btn)

	panel._tab_material_btn = UiTheme.make_button("原料用途 (0)")
	panel._tab_material_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = panel._tab_material_btn.pressed.connect(func() -> void: panel.set_active_tab(RecipePanel.TAB_MATERIAL))
	panel._tab_bar.add_child(panel._tab_material_btn)

	panel._tab_tool_btn = UiTheme.make_button("工具用途 (0)")
	panel._tab_tool_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = panel._tab_tool_btn.pressed.connect(func() -> void: panel.set_active_tab(RecipePanel.TAB_TOOL))
	panel._tab_bar.add_child(panel._tab_tool_btn)

	panel._recipe_scroll = ScrollContainer.new()
	panel._recipe_scroll.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panel._recipe_scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	panel._recipe_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	right_v.add_child(panel._recipe_scroll)

	panel._recipe_rows_box = VBoxContainer.new()
	panel._recipe_rows_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	panel._recipe_rows_box.add_theme_constant_override("separation", 4)
	panel._recipe_scroll.add_child(panel._recipe_rows_box)

	# Hidden plain-text mirror kept synced for legacy test & clipboard compatibility.
	panel._recipe_log = RichTextLabel.new()
	panel._recipe_log.bbcode_enabled = false
	panel._recipe_log.selection_enabled = true
	panel._recipe_log.meta_underlined = true
	panel._recipe_log.visible = false
	panel._recipe_log.custom_minimum_size = Vector2.ZERO
	_ce = panel._recipe_log.meta_clicked.connect(panel._on_meta_clicked)
	right_v.add_child(panel._recipe_log)

	panel._update_tab_styles()


static func recycle_list_items(panel: RecipePanel) -> void:
	if panel._list_box == null:
		return
	for ch: Node in panel._list_box.get_children():
		panel._list_box.remove_child(ch)
		if ch is Button and bool(ch.get_meta("_pooled_recipe_btn", false)) and not ch.is_queued_for_deletion():
			var btn: Button = ch
			btn.icon = null
			panel._list_btn_pool.append(btn)
		else:
			ch.queue_free()


static func _acquire_list_item_button(panel: RecipePanel, oid: int) -> Button:
	var btn: Button = null
	while not panel._list_btn_pool.is_empty():
		var cand: Button = panel._list_btn_pool.pop_back()
		if is_instance_valid(cand) and not cand.is_queued_for_deletion():
			btn = cand
			break
	if btn == null:
		btn = UiTheme.make_button("")
		btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
		btn.clip_text = true
		btn.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		btn.expand_icon = true
		btn.add_theme_constant_override("icon_max_width", 24)
		btn.set_meta("_pooled_recipe_btn", true)
		var captured_btn: Button = btn
		var _ce: int = btn.pressed.connect(func() -> void:
			var target_oid: int = int(captured_btn.get_meta("oid", 0))
			if target_oid > 0:
				panel._on_list_item_clicked(target_oid)
		)
	var lbl: String = "%s (#%d)" % [panel.asset_loader.get_object_display_name(oid), oid]
	btn.text = lbl
	btn.tooltip_text = lbl
	btn.set_meta("oid", oid)
	RecipeCardRenderer.assign_icon_or_enqueue(panel, btn, oid, 24, "list", false)
	return btn


static func refresh_search(panel: RecipePanel, preferred_oid: int = 0) -> void:
	if panel._list_box == null or panel._recipe_log == null or panel._search_edit == null:
		return
	panel._list_render_gen += 1
	RecipeCardRenderer.prune_icon_tasks(panel, "list")
	recycle_list_items(panel)
	if panel.asset_loader == null or not panel.asset_loader.loaded:
		panel._detail_render_gen += 1
		RecipeCardRenderer.prune_icon_tasks(panel, "detail")
		panel._last_search_total = 0
		panel._current_structured = {"craft": [], "material_uses": [], "tool_uses": []}
		panel._update_tab_labels()
		panel._show_status_message("资产包未加载")
		return
	var query_txt: String = panel._search_edit.text.strip_edges()
	panel._last_executed_query = query_txt
	if query_txt == "" and not panel._recent_oids.is_empty():
		var recent_hdr: Label = UiTheme.make_section_header("最近查看")
		panel._list_box.add_child(recent_hdr)
		for roid: int in panel._recent_oids:
			if roid > 0:
				panel._list_box.add_child(_acquire_list_item_button(panel, roid))
		var all_hdr: Label = UiTheme.make_section_header("全部物品")
		panel._list_box.add_child(all_hdr)
	var search_res: Dictionary = AssetRecipeIndex.search_objects_with_total(
		panel.asset_loader,
		panel.asset_loader._search_index,
		panel._search_edit.text,
		RecipePanel.MAX_SEARCH_RESULTS,
	)
	var ids: Array[int] = search_res["ids"]
	var total_matches: int = int(search_res.get("total", ids.size()))
	panel._last_search_total = total_matches
	if ids.is_empty():
		panel._selected_oid = 0
		panel._detail_render_gen += 1
		RecipeCardRenderer.prune_icon_tasks(panel, "detail")
		panel._current_structured = {"craft": [], "material_uses": [], "tool_uses": []}
		panel._update_tab_labels()
		panel._show_status_message("未找到匹配物品")
		if panel._detail_icon != null:
			panel._detail_icon.texture = null
		if panel._detail_title != null:
			panel._detail_title.text = "无匹配结果"
			panel._detail_title.tooltip_text = ""
		return
	var count: int = mini(ids.size(), RecipePanel.MAX_SEARCH_RESULTS)
	for i: int in range(count):
		panel._list_box.add_child(_acquire_list_item_button(panel, ids[i]))
	if total_matches > count:
		var cap_lbl: Label = UiTheme.make_label(
			"仅显示前 %d 条（共匹配 %d 条），请细化搜索词" % [RecipePanel.MAX_SEARCH_RESULTS, total_matches],
			UiTheme.COLOR_MUTED,
			11,
		)
		cap_lbl.clip_text = true
		cap_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		panel._list_box.add_child(cap_lbl)
	if preferred_oid > 0:
		panel._show_recipes(preferred_oid)
	elif count > 0:
		panel._show_recipes(ids[0])


static func reset_panel(panel: RecipePanel) -> void:
	panel.set_panel_visible(false)
	panel._search_debounce_left = -1.0
	panel._last_executed_query = ""
	panel._last_search_total = 0
	panel._held_object_id = 0
	panel._selected_oid = 0
	panel._active_tab = RecipePanel.TAB_CRAFT
	panel._history_stack.clear()
	panel._recent_oids.clear()
	panel._pending_icon_tasks.clear()
	panel._pending_card_rows.clear()
	panel._pending_card_index = 0
	panel._pending_card_hidden = 0
	panel._list_render_gen += 1
	panel._card_render_gen += 1
	panel._detail_render_gen += 1
	panel._current_structured = {"craft": [], "material_uses": [], "tool_uses": []}
	panel._update_back_button()
	update_tab_labels(panel)
	update_tab_styles(panel)
	panel.set_held_object_id(0)
	if panel._search_edit != null:
		panel._search_edit.text = ""
	recycle_list_items(panel)
	panel._clear_recipe_rows()
	if panel._detail_icon != null:
		panel._detail_icon.texture = null
	if panel._detail_title != null:
		panel._detail_title.text = "选择左侧物品查看合成与用途"
		panel._detail_title.tooltip_text = ""
	if panel._recipe_log != null:
		panel._recipe_log.clear()


static func show_recipes(panel: RecipePanel, oid: int) -> void:
	panel._selected_oid = oid
	panel._record_recent(oid)
	if panel._recipe_log == null:
		return
	panel._recipe_log.clear()
	panel._clear_recipe_rows()
	if panel.asset_loader == null:
		return
	panel._detail_render_gen += 1
	RecipeCardRenderer.prune_icon_tasks(panel, "detail")
	if panel._detail_icon != null:
		if panel.asset_loader.loaded:
			RecipeCardRenderer.assign_icon_or_enqueue(panel, panel._detail_icon, oid, 36, "detail", true)
		else:
			panel._detail_icon.texture = null
	if panel._detail_title != null:
		var disp_title: String = panel._fmt_id(oid)
		var fallback_id: String = "#%d" % oid
		var full_title: String = fallback_id if disp_title == fallback_id else "%s (%s)" % [disp_title, fallback_id]
		panel._detail_title.text = full_title
		panel._detail_title.tooltip_text = full_title

	panel._current_structured = panel.asset_loader.get_structured_recipes(oid)
	var craft_rows: Array = RecipePanel._as_array(panel._current_structured.get(RecipePanel.TAB_CRAFT, []))
	var mat_rows: Array = RecipePanel._as_array(panel._current_structured.get(RecipePanel.TAB_MATERIAL, []))
	var tool_rows: Array = RecipePanel._as_array(panel._current_structured.get(RecipePanel.TAB_TOOL, []))

	update_tab_labels(panel)
	if craft_rows.is_empty() and mat_rows.is_empty() and tool_rows.is_empty():
		panel._active_tab = RecipePanel.TAB_CRAFT
		update_tab_styles(panel)
		panel._show_status_message("暂无相关合成配方")
		return

	if not craft_rows.is_empty():
		panel._active_tab = RecipePanel.TAB_CRAFT
	elif not mat_rows.is_empty():
		panel._active_tab = RecipePanel.TAB_MATERIAL
	else:
		panel._active_tab = RecipePanel.TAB_TOOL
	update_tab_styles(panel)
	panel._render_active_tab_rows()
	panel._sync_mirror_log(craft_rows, mat_rows, tool_rows)


static func update_tab_labels(panel: RecipePanel) -> void:
	var craft_n: int = RecipePanel._as_array(panel._current_structured.get(RecipePanel.TAB_CRAFT, [])).size()
	var mat_n: int = RecipePanel._as_array(panel._current_structured.get(RecipePanel.TAB_MATERIAL, [])).size()
	var tool_n: int = RecipePanel._as_array(panel._current_structured.get(RecipePanel.TAB_TOOL, [])).size()
	if panel._tab_craft_btn != null:
		panel._tab_craft_btn.text = "如何制作 (%d)" % craft_n
	if panel._tab_material_btn != null:
		panel._tab_material_btn.text = "原料用途 (%d)" % mat_n
	if panel._tab_tool_btn != null:
		panel._tab_tool_btn.text = "工具用途 (%d)" % tool_n


static func update_tab_styles(panel: RecipePanel) -> void:
	var pairs: Array[Dictionary] = [
		{"btn": panel._tab_craft_btn, "key": RecipePanel.TAB_CRAFT},
		{"btn": panel._tab_material_btn, "key": RecipePanel.TAB_MATERIAL},
		{"btn": panel._tab_tool_btn, "key": RecipePanel.TAB_TOOL},
	]
	for p: Dictionary in pairs:
		var btn_v: Variant = p["btn"]
		if not (btn_v is Button):
			continue
		var btn: Button = btn_v
		var is_active: bool = str(p["key"]) == panel._active_tab
		btn.add_theme_stylebox_override("normal", UiTheme.make_slot_style(is_active, 5))
		btn.add_theme_color_override("font_color", UiTheme.COLOR_GOLD if is_active else UiTheme.COLOR_CREAM)
