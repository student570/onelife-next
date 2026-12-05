class_name RecipePanelBuilder
extends RefCounted
## UI construction and search-list rendering helper for RecipePanel.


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
	_ce = panel._search_edit.text_changed.connect(func(_t: String) -> void: panel._refresh_search())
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


static func _make_list_item_button(panel: RecipePanel, oid: int) -> Button:
	var lbl: String = "%s (#%d)" % [panel.asset_loader.get_object_display_name(oid), oid]
	var btn: Button = UiTheme.make_button(lbl)
	btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
	btn.clip_text = true
	btn.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	btn.tooltip_text = lbl
	btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	var tex: Texture2D = panel.asset_loader.get_object_icon(oid, 24)
	if tex != null:
		btn.icon = tex
		btn.expand_icon = true
		btn.add_theme_constant_override("icon_max_width", 24)
	var _ce: int = btn.pressed.connect(func() -> void: panel._on_list_item_clicked(oid))
	return btn


static func refresh_search(panel: RecipePanel, preferred_oid: int = 0) -> void:
	if panel._list_box == null or panel._recipe_log == null or panel._search_edit == null:
		return
	for ch: Node in panel._list_box.get_children():
		panel._list_box.remove_child(ch)
		ch.queue_free()
	if panel.asset_loader == null or not panel.asset_loader.loaded:
		panel._current_structured = {"craft": [], "material_uses": [], "tool_uses": []}
		panel._update_tab_labels()
		panel._show_status_message("资产包未加载")
		return
	var query_txt: String = panel._search_edit.text.strip_edges()
	if query_txt == "" and not panel._recent_oids.is_empty():
		var recent_hdr: Label = UiTheme.make_section_header("最近查看")
		panel._list_box.add_child(recent_hdr)
		for roid: int in panel._recent_oids:
			if roid > 0:
				panel._list_box.add_child(_make_list_item_button(panel, roid))
		var all_hdr: Label = UiTheme.make_section_header("全部物品")
		panel._list_box.add_child(all_hdr)
	var ids: Array[int] = panel.asset_loader.search_objects(panel._search_edit.text, RecipePanel.MAX_SEARCH_RESULTS + 1)
	if ids.is_empty():
		panel._selected_oid = 0
		panel._current_structured = {"craft": [], "material_uses": [], "tool_uses": []}
		panel._update_tab_labels()
		panel._show_status_message("未找到匹配物品")
		if panel._detail_icon != null:
			panel._detail_icon.texture = null
		if panel._detail_title != null:
			panel._detail_title.text = "无匹配结果"
			panel._detail_title.tooltip_text = ""
		return
	var truncated: bool = ids.size() > RecipePanel.MAX_SEARCH_RESULTS
	var count: int = mini(ids.size(), RecipePanel.MAX_SEARCH_RESULTS)
	for i: int in range(count):
		panel._list_box.add_child(_make_list_item_button(panel, ids[i]))
	if truncated:
		var cap_lbl: Label = UiTheme.make_label(
			"仅显示前 %d 条结果，请细化搜索词" % RecipePanel.MAX_SEARCH_RESULTS,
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
