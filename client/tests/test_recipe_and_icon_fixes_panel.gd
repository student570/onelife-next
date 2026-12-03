extends SceneTree
## Headless regression tests for Problem 2 fixes (Part 3: RecipePanel UI, slots, tabs, history & large icons).

const Helper = preload("res://tests/_helper_recipe_and_icon.gd")

var _failures: Array[String] = []
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_recipe_panel_slots_tabs_and_history()
	_test_recipe_panel_dual_output_viewport_and_reopen()
	_test_wave2_recipe_panel_norm_guard_and_formatting()
	_test_wave2_empty_search_auto_evolve_and_large_icon()
	if _failures.is_empty():
		print("RECIPE_AND_ICON_FIXES_PANEL_OK")
		quit(0)
	else:
		for msg: String in _failures:
			printerr("FAIL: " + msg)
		quit(1)
	return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("ASSERT FAILED: " + msg)


func _test_recipe_panel_slots_tabs_and_history() -> void:
	# Slot formatting semantics
	_assert(RecipePanel.format_special_slot_id(0, "actor") == "空手", "actor 0 -> 空手")
	_assert(RecipePanel.format_special_slot_id(-1, "actor") == "等待衰减", "actor -1 -> 等待衰减")
	_assert(RecipePanel.format_special_slot_id(-2, "actor") == "任意手持/交互", "actor -2 -> 任意手持/交互")
	_assert(RecipePanel.format_special_slot_id(0, "target") == "无目标", "target 0 -> 无目标")
	_assert(RecipePanel.format_special_slot_id(-1, "target") == "空地/直接使用", "target -1 -> 空地/直接使用")
	_assert(RecipePanel.format_special_slot_id(0, "output") == "消耗", "output 0 -> 消耗")

	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		20: {"id": 20, "base_name": "Dough"},
		21: {"id": 21, "base_name": "Bread"},
		22: {"id": 22, "base_name": "Knife"},
		23: {"id": 23, "base_name": "BreadSlice"},
	}
	loader.transitions = [
		[-1, 20, 0, 21],     # Waiting decay: Dough -> Bread (actor=-1, na=0 omitted)
		[22, 21, 22, 23],    # Tool use for Knife, craft for BreadSlice, material use for Bread
		[21, -1, 0, 0],      # Eat Bread on empty/direct -> consumed (na=0, nt=0 -> 消耗)
	]
	loader._build_search_and_recipe_indices()

	var panel: RecipePanel = RecipePanel.new()
	panel.asset_loader = loader
	root.add_child(panel)

	# Panel default size must be 840x520
	var width: float = panel.offset_right - panel.offset_left
	var height: float = panel.offset_bottom - panel.offset_top
	_assert(absf(width - 840.0) < 0.5 and absf(height - 520.0) < 0.5, "RecipePanel default size must be 840x520")

	panel.set_panel_visible(true)
	panel._search_edit.text = "bread"
	panel._refresh_search(21)
	_assert(panel.get_selected_object_id() == 21, "Selected item should be Bread #21")
	_assert(panel._tab_craft_btn.text == "如何制作 (1)", "Craft tab count mismatch: " + panel._tab_craft_btn.text)
	_assert(panel._tab_material_btn.text == "原料用途 (2)", "Material tab count mismatch: " + panel._tab_material_btn.text)
	_assert(panel._tab_tool_btn.text == "工具用途 (0)", "Tool tab count mismatch: " + panel._tab_tool_btn.text)

	var mirror_txt: String = panel._recipe_log.get_parsed_text()
	_assert(mirror_txt.contains("等待衰减"), "Mirror log must format actor -1 as 等待衰减")
	_assert(mirror_txt.contains("空地/直接使用"), "Mirror log must format target -1 as 空地/直接使用")
	_assert(mirror_txt.contains("消耗"), "Mirror log must format 0+0 output as 消耗")
	_assert(mirror_txt.contains("等待衰减 + Dough → Bread\n") and not mirror_txt.contains("+ 空\n") and not mirror_txt.contains("→ 空"), "Single-sided 0 output must omit '+ 空'")

	# Navigate via item click / navigate_to_object must NOT overwrite _search_edit.text and must push history
	_assert(panel._back_btn.disabled, "Back button must start disabled")
	panel.navigate_to_object(22)
	_assert(panel.get_selected_object_id() == 22, "navigate_to_object must switch to #22")
	_assert(panel._search_edit.text == "bread", "Jumping to recipe item must NOT overwrite search box text")
	_assert(not panel._back_btn.disabled and panel.get_history_depth() == 1, "History stack must record #21")
	_assert(panel._tab_tool_btn.text == "工具用途 (1)" and panel._tab_craft_btn.text == "如何制作 (0)", "Knife #22 must classify self-loop under tool_uses only")

	# Back button pops history and returns to #21
	panel._back_btn.pressed.emit()
	_assert(panel.get_selected_object_id() == 21, "Clicking back must return to #21")
	_assert(panel._back_btn.disabled and panel.get_history_depth() == 0, "History stack must be empty after popping")

	panel.free()


func _test_recipe_panel_dual_output_viewport_and_reopen() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		40: {"id": 40, "base_name": "Knife"},
		41: {"id": 41, "base_name": "Apple"},
		42: {"id": 42, "base_name": "AppleSlice"},
		43: {"id": 43, "base_name": "RottenApple"},
	}
	loader.transitions = [
		[40, 41, 40, 42],    # Dual output: Knife + AppleSlice
		[-1, 41, 0, 43],     # Decay recipe: actor == -1
	]
	loader._build_search_and_recipe_indices()

	# P2-4: off-tree select_object / set_panel_visible must not error on release_focus
	var panel: RecipePanel = RecipePanel.new()
	panel.asset_loader = loader
	panel.select_object(42)
	panel.set_panel_visible(false)

	root.add_child(panel)
	# P2-7: adapt_to_viewport clamps to vp_size - Vector2(32, 32)
	panel.adapt_to_viewport(Vector2(600.0, 400.0))
	var w_clamped: float = panel.offset_right - panel.offset_left
	var h_clamped: float = panel.offset_bottom - panel.offset_top
	_assert(w_clamped <= 568.5 and h_clamped <= 368.5, "adapt_to_viewport must clamp panel size to vp_size - 32")

	# P1-2: dual output card uses VBoxContainer stacking for right output slots
	panel.set_panel_visible(true)
	panel.select_object(42)
	_assert(panel._recipe_rows_box.get_child_count() == 1, "AppleSlice should have 1 craft card")
	if panel._recipe_rows_box.get_child_count() >= 1:
		var card0: Node = panel._recipe_rows_box.get_child(0)
		var out_v: VBoxContainer = Helper.find_first_vbox(card0)
		_assert(out_v != null and out_v.get_child_count() == 2, "Dual output card must stack 2 outputs in VBoxContainer")

	# P1-2: decay recipe card shows [衰减] badge
	panel.navigate_to_object(43)
	_assert(panel.get_selected_object_id() == 43 and panel.get_history_depth() == 1, "History depth should be 1 after navigating 42 -> 43")
	if panel._recipe_rows_box.get_child_count() >= 1:
		var decay_card: Node = panel._recipe_rows_box.get_child(0)
		_assert(Helper.has_label_with_text(decay_card, "[衰减]"), "Decay recipe card (actor==-1) must show [衰减] badge")

	# P2-7: closing and reopening preserves _selected_oid and history stack
	panel.set_panel_visible(false)
	panel.set_panel_visible(true)
	_assert(panel.get_selected_object_id() == 43, "Reopening RecipePanel must preserve _selected_oid")
	_assert(panel.get_history_depth() == 1, "Reopening RecipePanel must preserve history stack")

	panel.free()


func _test_wave2_recipe_panel_norm_guard_and_formatting() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		50: {"id": 50, "base_name": "ShortName"},
		51: {"id": 51, "base_name": "VeryLongEquipmentName12345"},
		52: {"id": 52, "base_name": "RottenItem"},
	}
	loader.dummy_overrides = {
		5001: {"parent_id": 50, "dummy_kind": "use", "is_use_dummy": true},
		5002: {"parent_id": 50, "dummy_kind": "variable"},
	}
	loader.transitions = [
		[-1, 50, 0, 52],
		[50, 51, 50, 52],
	]
	loader._build_search_and_recipe_indices()

	var panel: RecipePanel = RecipePanel.new()
	panel.asset_loader = loader
	root.add_child(panel)
	panel.set_panel_visible(true)

	# P1-1: select_object normalizes dummy OID to parent
	panel.select_object(5001)
	_assert(panel.get_selected_object_id() == 50, "select_object(5001) must normalize to parent 50")
	_assert(panel._search_edit.text == "50", "select_object(5001) must normalize search text to 50")

	# P1-1: navigate_to_object normalizes dummy OID and rejects invalid OID without pushing history
	panel.navigate_to_object(51)
	_assert(panel.get_selected_object_id() == 51 and panel.get_history_depth() == 1, "Valid navigate 50 -> 51 must push history")
	panel.navigate_to_object(999999)
	_assert(panel.get_selected_object_id() == 51 and panel.get_history_depth() == 1, "Invalid OID 999999 must not change selection or push history")
	panel.navigate_to_object(5002)
	_assert(panel.get_selected_object_id() == 50 and panel.get_history_depth() == 2, "navigate_to_object(5002) must normalize to 50 and push 51")
	panel.navigate_to_object(5001)
	_assert(panel.get_selected_object_id() == 50 and panel.get_history_depth() == 2, "Navigating to dummy of currently selected parent must not push duplicate history")

	# P2-6: decay recipe card omits redundant "等待衰减" and "+" labels
	panel.navigate_to_object(52)
	panel.set_active_tab(RecipePanel.TAB_CRAFT)
	var found_decay_card: bool = false
	for ch: Node in panel._recipe_rows_box.get_children():
		if Helper.has_label_with_text(ch, "[衰减]"):
			found_decay_card = true
			_assert(not Helper.has_label_with_text(ch, "等待衰减"), "Decay card must omit redundant 等待衰减 label")
			_assert(not Helper.has_label_with_text(ch, "+"), "Decay card must omit redundant + label")
	_assert(found_decay_card, "Expected to find [衰减] recipe card for #52")

	# P2-6: _show_recipes avoids "#999999 (#999999)" duplicate ID
	panel._show_recipes(999999)
	_assert(panel._detail_title.text == "#999999", "Unknown OID title must be #999999 without duplicate, got: " + panel._detail_title.text)

	# P2-6: set_held_object_id sets full tooltip_text and truncates >12 chars with ellipsis
	panel.set_held_object_id(51)
	_assert(panel._held_btn.text == "查手持: VeryLongEqui…", "Long held name must truncate at 12 chars + ellipsis, got: " + panel._held_btn.text)
	_assert(panel._held_btn.tooltip_text.contains("VeryLongEquipmentName12345"), "Held button tooltip must contain full item name")
	panel.set_held_object_id(50)
	_assert(panel._held_btn.text == "查手持: ShortName", "Short held name <= 12 chars must not truncate, got: " + panel._held_btn.text)
	panel.set_held_object_id(0)
	_assert(panel._held_btn.text == "查手持物" and panel._held_btn.tooltip_text == "", "Clearing held ID must reset button text and tooltip")

	panel.free()


func _test_wave2_empty_search_auto_evolve_and_large_icon() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		60: {"id": 60, "base_name": "WildSeed"},
		61: {"id": 61, "base_name": "SproutPlant"},
		62: {"id": 62, "base_name": "GiantShrine", "layers": [
			{"sprite_id": 80, "x": 0.0, "y": 0.0, "rot": 0.125, "r": 0.9, "g": 0.3, "b": 0.2},
			{"sprite_id": 81, "x": 20.0, "y": -10.0, "additive_blend": true},
		]},
	}
	# Oversized 256x256 sprites with opaque center block to exercise pre-downsample + crop + rotate + tint + additive
	var big_img: Image = Image.create(256, 256, false, Image.FORMAT_RGBA8)
	for py: int in range(64, 192):
		for px: int in range(64, 192):
			big_img.set_pixel(px, py, Color(1.0, 1.0, 1.0, 1.0))
	loader._sprite_cache[80] = ImageTexture.create_from_image(big_img)
	var glow_big: Image = Image.create(256, 256, false, Image.FORMAT_RGBA8)
	for py: int in range(96, 160):
		for px: int in range(96, 160):
			glow_big.set_pixel(px, py, Color(0.2, 0.8, 0.1, 0.5))
	loader._sprite_cache[81] = ImageTexture.create_from_image(glow_big)

	loader.transitions = [
		[-2, 60, 0, 61],  # Auto-evolve recipe: actor == -2
	]
	loader._build_search_and_recipe_indices()

	# Pre-downsampled large multi-layer icon must be valid 36x36 and non-transparent
	var shrine_icon: Texture2D = loader.get_object_icon(62, 36)
	_assert(shrine_icon != null, "Oversized multi-layer icon must not be null")
	if shrine_icon != null:
		var simg: Image = shrine_icon.get_image()
		_assert(simg.get_width() == 36 and simg.get_height() == 36, "Oversized icon must render to 36x36")
		var sused: Rect2i = simg.get_used_rect()
		_assert(sused.size.x > 0 and sused.size.y > 0, "Oversized icon must not be fully transparent")

	var panel: RecipePanel = RecipePanel.new()
	panel.asset_loader = loader
	root.add_child(panel)
	panel.set_panel_visible(true)

	# actor == -2 card must render 任意手持/交互 with '+' instead of [自动演化]
	panel.select_object(61)
	panel.set_active_tab(RecipePanel.TAB_CRAFT)
	var found_any_actor_card: bool = false
	for ch: Node in panel._recipe_rows_box.get_children():
		if Helper.has_label_with_text(ch, "任意手持/交互"):
			found_any_actor_card = true
			_assert(Helper.has_label_with_text(ch, "+"), "Any-actor (actor==-2) card must keep + label")
			_assert(not Helper.has_label_with_text(ch, "[自动演化]"), "Any-actor (actor==-2) card must not render [自动演化]")
	_assert(found_any_actor_card, "Expected to find 任意手持/交互 recipe card for #61")

	# Empty search result must reset _selected_oid to 0 and avoid stale history push
	_assert(panel.get_selected_object_id() == 61, "Precondition: #61 should be selected before empty search")
	panel._search_edit.text = "__NO_SUCH_OBJECT_XYZ_999__"
	panel._refresh_search()
	_assert(panel.get_selected_object_id() == 0, "Empty search must reset _selected_oid to 0, got %d" % panel.get_selected_object_id())
	_assert(panel._detail_title.text == "无匹配结果", "Empty search must set detail title to 无匹配结果")
	var hist_before: int = panel.get_history_depth()
	panel.navigate_to_object(60)
	_assert(panel.get_selected_object_id() == 60, "Navigating after empty search must select #60")
	_assert(panel.get_history_depth() == hist_before, "Navigating after empty search must not push stale OID onto history stack")

	panel.free()
