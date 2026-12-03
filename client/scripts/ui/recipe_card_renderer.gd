class_name RecipeCardRenderer
extends RefCounted
## Recipe card row rendering and plain-text mirror log sync for RecipePanel.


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
	for i: int in range(show_n):
		var rec_v: Variant = rows[i]
		if rec_v is Dictionary:
			var rec: Dictionary = rec_v
			panel._recipe_rows_box.add_child(build_recipe_row_card(panel, rec))
	if rows.size() > show_n:
		var more_lbl: Label = UiTheme.make_label(
			"… 另有 %d 条配方未展开" % (rows.size() - show_n),
			UiTheme.COLOR_MUTED,
			12,
		)
		panel._recipe_rows_box.add_child(more_lbl)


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
	if panel.asset_loader != null and panel.asset_loader.loaded:
		icon_rect.texture = panel.asset_loader.get_object_icon(oid, 28)
	box.add_child(icon_rect)

	var disp: String = panel._fmt_id(oid)
	var btn: Button = UiTheme.make_button(disp)
	btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
	btn.clip_text = true
	btn.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	btn.tooltip_text = "%s (#%d)" % [disp, oid]
	btn.add_theme_font_size_override("font_size", 12)
	for st_name: String in ["normal", "hover", "pressed", "disabled"]:
		var sb_v: StyleBox = btn.get_theme_stylebox(st_name)
		if sb_v is StyleBoxFlat:
			var sb_dup: StyleBoxFlat = (sb_v as StyleBoxFlat).duplicate() as StyleBoxFlat
			sb_dup.content_margin_left = 4.0
			sb_dup.content_margin_right = 4.0
			sb_dup.content_margin_top = 2.0
			sb_dup.content_margin_bottom = 2.0
			btn.add_theme_stylebox_override(st_name, sb_dup)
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
