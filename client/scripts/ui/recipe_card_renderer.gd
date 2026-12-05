class_name RecipeCardRenderer
extends RefCounted
## Recipe card row rendering, frame-budgeted card/icon hydration, and plain-text mirror log sync for RecipePanel.

static var _slot_btn_styles: Dictionary = {}


static func _get_compact_slot_styles(sample_btn: Button) -> Dictionary:
	if not _slot_btn_styles.is_empty():
		return _slot_btn_styles
	for st_name: String in ["normal", "hover", "pressed", "disabled"]:
		var sb_v: StyleBox = sample_btn.get_theme_stylebox(st_name)
		if sb_v is StyleBoxFlat:
			var sb_dup: StyleBoxFlat = (sb_v as StyleBoxFlat).duplicate() as StyleBoxFlat
			sb_dup.content_margin_left = 4.0
			sb_dup.content_margin_right = 4.0
			sb_dup.content_margin_top = 2.0
			sb_dup.content_margin_bottom = 2.0
			_slot_btn_styles[st_name] = sb_dup
	return _slot_btn_styles


static func _apply_icon_to_control(target: Control, tex: Texture2D) -> void:
	if target is TextureRect:
		var tr: TextureRect = target
		tr.texture = tex
	elif target is Button:
		var btn: Button = target
		btn.icon = tex


static func assign_icon_or_enqueue(
	panel: RecipePanel,
	target: Control,
	oid: int,
	icon_size: int,
	scope: String,
	high_priority: bool = false,
) -> void:
	if target == null or oid <= 0 or panel.asset_loader == null or not panel.asset_loader.loaded:
		return
	var cached: Texture2D = AssetIconRenderer.get_cached_object_icon(
		panel.asset_loader._icon_cache, oid, icon_size, AssetBundleLoader.ICON_BASE_SIZE
	)
	if cached != null:
		_apply_icon_to_control(target, cached)
		return
	_apply_icon_to_control(target, AssetIconRenderer.get_placeholder_icon())
	var gen: int = panel._list_render_gen if scope == "list" else (panel._detail_render_gen if scope == "detail" else panel._card_render_gen)
	var task: Dictionary = {
		"target": target,
		"oid": oid,
		"size": icon_size,
		"scope": scope,
		"gen": gen,
	}
	if high_priority:
		panel._pending_icon_tasks.push_front(task)
	else:
		panel._pending_icon_tasks.append(task)


static func prune_icon_tasks(panel: RecipePanel, scope: String) -> void:
	if panel._pending_icon_tasks.is_empty():
		return
	var kept: Array[Dictionary] = []
	for task: Dictionary in panel._pending_icon_tasks:
		if str(task.get("scope", "")) != scope:
			kept.append(task)
	panel._pending_icon_tasks = kept


static func _append_more_recipes_label(panel: RecipePanel, hidden_count: int) -> void:
	if hidden_count <= 0 or panel._recipe_rows_box == null:
		return
	var more_lbl: Label = UiTheme.make_label(
		"… 另有 %d 条配方未展开" % hidden_count,
		UiTheme.COLOR_MUTED,
		12,
	)
	panel._recipe_rows_box.add_child(more_lbl)


static func process_frame_budgets(panel: RecipePanel) -> void:
	if panel.asset_loader == null or not panel.asset_loader.loaded:
		return
	if panel._recipe_rows_box != null and panel._pending_card_index < panel._pending_card_rows.size():
		var built_cards: int = 0
		while panel._pending_card_index < panel._pending_card_rows.size() and built_cards < RecipePanel.CARDS_PER_FRAME:
			var rec_v: Variant = panel._pending_card_rows[panel._pending_card_index]
			panel._pending_card_index += 1
			if rec_v is Dictionary:
				var rec: Dictionary = rec_v
				panel._recipe_rows_box.add_child(build_recipe_row_card(panel, rec))
				built_cards += 1
		if panel._pending_card_index >= panel._pending_card_rows.size():
			var hidden_n: int = panel._pending_card_hidden
			panel._pending_card_rows.clear()
			panel._pending_card_index = 0
			panel._pending_card_hidden = 0
			_append_more_recipes_label(panel, hidden_n)

	var rendered_uncached: int = 0
	while not panel._pending_icon_tasks.is_empty() and rendered_uncached < RecipePanel.ICONS_PER_FRAME:
		var task: Dictionary = panel._pending_icon_tasks.pop_front()
		var target_v: Variant = task.get("target", null)
		if not (target_v is Control) or not is_instance_valid(target_v):
			continue
		var target: Control = target_v
		if target.is_queued_for_deletion():
			continue
		var scope: String = str(task.get("scope", ""))
		var expected_gen: int = panel._list_render_gen if scope == "list" else (panel._detail_render_gen if scope == "detail" else panel._card_render_gen)
		if int(task.get("gen", -1)) != expected_gen:
			continue
		var oid: int = int(task.get("oid", 0))
		var icon_size: int = int(task.get("size", 28))
		if oid <= 0:
			continue
		var cached: Texture2D = AssetIconRenderer.get_cached_object_icon(
			panel.asset_loader._icon_cache, oid, icon_size, AssetBundleLoader.ICON_BASE_SIZE
		)
		if cached != null:
			_apply_icon_to_control(target, cached)
			continue
		var rendered: Texture2D = panel.asset_loader.get_object_icon(oid, icon_size)
		rendered_uncached += 1
		if rendered != null:
			_apply_icon_to_control(target, rendered)


static func render_active_tab_rows(panel: RecipePanel) -> void:
	panel._clear_recipe_rows()
	if panel._recipe_rows_box == null:
		return
	var rows: Array = RecipePanel._as_array(panel._current_structured.get(panel._active_tab, []))
	if rows.is_empty():
		var empty_lbl: Label = UiTheme.make_label("当前分类下暂无配方", UiTheme.COLOR_MUTED, 13)
		panel._recipe_rows_box.add_child(empty_lbl)
		return
	var show_n: int = mini(rows.size(), RecipePanel.MAX_RECIPES_PER_SECTION)
	var sync_n: int = mini(show_n, RecipePanel.INITIAL_CARDS_SYNC)
	for i: int in range(sync_n):
		var rec_v: Variant = rows[i]
		if rec_v is Dictionary:
			var rec: Dictionary = rec_v
			panel._recipe_rows_box.add_child(build_recipe_row_card(panel, rec))
	if show_n > sync_n:
		panel._pending_card_rows = rows.slice(sync_n, show_n)
		panel._pending_card_index = 0
		panel._pending_card_hidden = rows.size() - show_n
	elif rows.size() > show_n:
		_append_more_recipes_label(panel, rows.size() - show_n)


static func build_recipe_row_card(panel: RecipePanel, rec: Dictionary) -> PanelContainer:
	var card: PanelContainer = PanelContainer.new()
	card.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	card.add_theme_stylebox_override("panel", UiTheme.make_slot_style(false, 4))

	var row: HBoxContainer = HBoxContainer.new()
	row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.alignment = BoxContainer.ALIGNMENT_CENTER
	row.add_theme_constant_override("separation", 4)
	card.add_child(row)

	var a: int = int(rec.get("actor", 0))
	var t: int = int(rec.get("target", 0))
	var na: int = int(rec.get("new_actor", 0))
	var nt: int = int(rec.get("new_target", 0))

	if a == -1:
		var decay_tag: Label = UiTheme.make_label("[衰减]", UiTheme.COLOR_AMBER, 11)
		decay_tag.tooltip_text = "时间衰减配方"
		row.add_child(decay_tag)
	else:
		var w_actor: Control = make_slot_widget(panel, a, "actor")
		w_actor.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		w_actor.size_flags_stretch_ratio = 1.0
		row.add_child(w_actor)

		var plus_in: Label = UiTheme.make_label("+", UiTheme.COLOR_AMBER, 13)
		plus_in.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		plus_in.custom_minimum_size = Vector2(14.0, 0.0)
		row.add_child(plus_in)

	var w_target: Control = make_slot_widget(panel, t, "target")
	w_target.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	w_target.size_flags_stretch_ratio = 1.0
	row.add_child(w_target)

	var arrow_lbl: Label = UiTheme.make_label("→", UiTheme.COLOR_GOLD, 14)
	arrow_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	arrow_lbl.custom_minimum_size = Vector2(18.0, 0.0)
	row.add_child(arrow_lbl)

	if na > 0 and nt > 0:
		var out_v: VBoxContainer = VBoxContainer.new()
		out_v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		out_v.size_flags_stretch_ratio = 1.35
		out_v.alignment = BoxContainer.ALIGNMENT_CENTER
		out_v.add_theme_constant_override("separation", 3)
		row.add_child(out_v)
		var w_na2: Control = make_slot_widget(panel, na, "output")
		w_na2.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		out_v.add_child(w_na2)
		var w_nt2: Control = make_slot_widget(panel, nt, "output")
		w_nt2.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		out_v.add_child(w_nt2)
	else:
		var out_box: HBoxContainer = HBoxContainer.new()
		out_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		out_box.size_flags_stretch_ratio = 1.35
		out_box.alignment = BoxContainer.ALIGNMENT_CENTER
		out_box.add_theme_constant_override("separation", 4)
		row.add_child(out_box)
		if na <= 0 and nt <= 0:
			var cons_lbl: Label = UiTheme.make_label("消耗", UiTheme.COLOR_MUTED, 12)
			cons_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			cons_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
			out_box.add_child(cons_lbl)
		elif na > 0 and nt <= 0:
			var w_na: Control = make_slot_widget(panel, na, "output")
			w_na.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			out_box.add_child(w_na)
		else:
			var w_nt: Control = make_slot_widget(panel, nt, "output")
			w_nt.size_flags_horizontal = Control.SIZE_EXPAND_FILL
			out_box.add_child(w_nt)

	return card


static func make_slot_widget(panel: RecipePanel, oid: int, slot_role: String) -> Control:
	if oid <= 0:
		var special_txt: String = RecipePanel.format_special_slot_id(oid, slot_role)
		var lbl: Label = UiTheme.make_label(special_txt, UiTheme.COLOR_MUTED, 12)
		lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		lbl.clip_text = true
		lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		lbl.tooltip_text = special_txt
		return lbl

	var box: HBoxContainer = HBoxContainer.new()
	box.alignment = BoxContainer.ALIGNMENT_CENTER
	box.add_theme_constant_override("separation", 4)

	var icon_rect: TextureRect = TextureRect.new()
	icon_rect.custom_minimum_size = Vector2(28.0, 28.0)
	icon_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	icon_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	assign_icon_or_enqueue(panel, icon_rect, oid, 28, "card", false)
	box.add_child(icon_rect)

	var disp: String = panel._fmt_id(oid)
	var btn: Button = UiTheme.make_button(disp)
	btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
	btn.clip_text = true
	btn.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	btn.tooltip_text = "%s (#%d)" % [disp, oid]
	btn.add_theme_font_size_override("font_size", 12)
	var styles: Dictionary = _get_compact_slot_styles(btn)
	for st_name_v: Variant in styles.keys():
		var st_name: String = str(st_name_v)
		var sb_v: Variant = styles[st_name_v]
		if sb_v is StyleBox:
			btn.add_theme_stylebox_override(st_name, sb_v)
	if oid == panel._selected_oid:
		btn.add_theme_color_override("font_color", UiTheme.COLOR_MINT)
	var target_id: int = oid
	var _ce: int = btn.pressed.connect(func() -> void: panel.navigate_to_object(target_id))
	box.add_child(btn)
	return box


static func sync_mirror_log(
	panel: RecipePanel, craft_rows: Array, mat_rows: Array, tool_rows: Array
) -> void:
	if panel._recipe_log == null:
		return
	panel._recipe_log.clear()
	append_mirror_section(panel, "【如何制作】", craft_rows)
	panel._recipe_log.add_text("\n")
	append_mirror_section(panel, "【原料用途】", mat_rows)
	panel._recipe_log.add_text("\n")
	append_mirror_section(panel, "【工具用途】", tool_rows)


static func append_mirror_section(panel: RecipePanel, header: String, rows: Array) -> void:
	panel._recipe_log.add_text("%s (%d)\n" % [header, rows.size()])
	if rows.is_empty():
		panel._recipe_log.add_text("  （无）\n")
		return
	var show_n: int = mini(rows.size(), RecipePanel.MAX_RECIPES_PER_SECTION)
	for i: int in range(show_n):
		var rec_v: Variant = rows[i]
		if not (rec_v is Dictionary):
			continue
		var r: Dictionary = rec_v
		var a: int = int(r.get("actor", 0))
		var t: int = int(r.get("target", 0))
		var na: int = int(r.get("new_actor", 0))
		var nt: int = int(r.get("new_target", 0))
		var out_str: String = panel._format_output_summary(na, nt)
		panel._recipe_log.add_text("%s + %s → %s\n" % [
			panel._fmt_slot(a, "actor"),
			panel._fmt_slot(t, "target"),
			out_str,
		])
