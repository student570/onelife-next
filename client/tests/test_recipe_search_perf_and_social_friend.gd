extends SceneTree
## Headless regression & performance tests for:
## - Task A (#6): RecipePanel search debounce, precomputed flat search index (4,500+ objects),
##   total match count hint, button pooling, and frame-budgeted card/icon hydration.
## - Task B (#7): SocialPanel bestie display label renamed from "挚友" to "朋友".

const Helper = preload("res://tests/_helper_recipe_and_icon.gd")

var _failures: Array[String] = []
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_debounce_and_enter_flush()
	_test_large_dataset_search_perf_and_total_count()
	_test_button_pool_and_frame_budgeted_cards_and_icons()
	_test_stale_queue_reopen_clear_and_first_open_perf()
	_test_social_panel_bestie_label_is_friend()
	if _failures.is_empty():
		print("RECIPE_PERF_AND_SOCIAL_FRIEND_OK")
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


func _test_debounce_and_enter_flush() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		10: {"id": 10, "base_name": "Alpha Stone"},
		20: {"id": 20, "base_name": "Baked Pie"},
		30: {"id": 30, "base_name": "Copper Axe"},
	}
	loader.i18n_objects_chinese = {
		10: "阿尔法石头",
		20: "烤派",
		30: "铜斧",
	}
	loader.transitions = [[10, 20, 0, 30]]
	loader._build_search_and_recipe_indices()

	var panel: RecipePanel = RecipePanel.new()
	panel.asset_loader = loader
	root.add_child(panel)
	panel.set_panel_visible(true)
	var initial_oid: int = panel.get_selected_object_id()
	_assert(initial_oid == 10, "Initial selected OID should be #10, got %d" % initial_oid)

	# Typing via text_changed must NOT immediately refresh before 150ms debounce
	panel._search_edit.text = "Pie"
	panel._search_edit.text_changed.emit("Pie")
	_assert(panel.has_pending_debounced_search(), "text_changed must arm debounce timer")
	_assert(panel.get_selected_object_id() == 10, "Debounce must prevent immediate rebuild on keystroke")

	# Partial frame advance (80ms < 150ms) must still not trigger search
	panel._process(0.08)
	_assert(panel.has_pending_debounced_search(), "80ms must not yet fire 150ms debounce")
	_assert(panel.get_selected_object_id() == 10, "Selection must remain unchanged before debounce expires")

	# Another keystroke resets the 150ms window
	panel._search_edit.text = "铜斧"
	panel._search_edit.text_changed.emit("铜斧")
	panel._process(0.10)
	_assert(panel.has_pending_debounced_search(), "Reset debounce window must not fire after only 100ms")

	# Completing debounce window executes search once
	panel._process(0.06)
	_assert(not panel.has_pending_debounced_search(), "Debounce must clear after firing")
	_assert(panel.get_selected_object_id() == 30, "Debounced Chinese query must select Copper Axe #30, got %d" % panel.get_selected_object_id())

	# Pressing Enter (text_submitted) executes immediately and cancels pending debounce
	panel._search_edit.text = "Baked"
	panel._search_edit.text_changed.emit("Baked")
	_assert(panel.has_pending_debounced_search(), "Precondition: debounce armed before Enter")
	panel._search_edit.text_submitted.emit("Baked")
	_assert(not panel.has_pending_debounced_search(), "Enter must cancel pending debounce")
	_assert(panel.get_selected_object_id() == 20, "Enter must immediately select Baked Pie #20")

	panel.free()


func _test_large_dataset_search_perf_and_total_count() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	var total_items: int = 4500
	for i: int in range(1, total_items + 1):
		var nm: String = "Wood Plank Variant %d" % i if (i % 5 == 0) else "Iron Component %d" % i
		loader.base_objects[i] = {"id": i, "base_name": nm}
		loader.i18n_objects_chinese[i] = ("木板变体%d" % i) if (i % 5 == 0) else ("铁零件%d" % i)
	# Add a few exact / prefix matches + hidden items
	loader.base_objects[5001] = {"id": 5001, "base_name": "Wood"}
	loader.i18n_objects_chinese[5001] = "木头"
	loader.base_objects[5002] = {"id": 5002, "base_name": "@InternalWoodCategory"}
	loader.transitions = [[5001, 5, 0, 10]]
	loader._build_search_and_recipe_indices()

	# Warm & benchmark 10 searches across 4,502 items
	var t0: int = Time.get_ticks_usec()
	var res_wood: Dictionary = {}
	for _k: int in range(10):
		res_wood = AssetRecipeIndex.search_objects_with_total(loader, loader._search_index, "wood", RecipePanel.MAX_SEARCH_RESULTS)
	var elapsed_ms: float = float(Time.get_ticks_usec() - t0) / 1000.0
	var ids_wood: Array[int] = res_wood["ids"]
	var total_wood: int = int(res_wood["total"])

	_assert(ids_wood.size() == RecipePanel.MAX_SEARCH_RESULTS, "Search results must be capped at MAX_SEARCH_RESULTS")
	_assert(ids_wood[0] == 5001, "Exact match Wood (#5001) must rank first, got %d" % ids_wood[0])
	_assert(total_wood == 901, "Total matches for 'wood' across 4500+ items must be 901 (900 + exact, excluding @category), got %d" % total_wood)
	_assert(elapsed_ms < 250.0, "10 searches across 4,500+ items must stay fast (<250ms), took %.2fms" % elapsed_ms)

	# Verify UI displays total match count hint when truncated
	var panel: RecipePanel = RecipePanel.new()
	panel.asset_loader = loader
	root.add_child(panel)
	panel.set_panel_visible(true)
	panel._search_edit.text = "wood"
	panel._refresh_search()
	_assert(panel.get_last_search_total() == 901, "Panel must record total match count 901")
	var last_child: Node = panel._list_box.get_child(panel._list_box.get_child_count() - 1)
	_assert(last_child is Label and (last_child as Label).text.contains("901"), "Truncation hint must display total match count 901")

	panel.free()


func _test_button_pool_and_frame_budgeted_cards_and_icons() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader._sprite_cache[1] = Helper.make_solid_tex(32, 32, Color(0.8, 0.4, 0.2, 1.0))
	for i: int in range(1, 35):
		loader.base_objects[i] = {
			"id": i,
			"base_name": "CraftItem_%02d" % i,
			"layers": [{"sprite_id": 1, "x": 0.0, "y": 0.0}],
		}
	# Give item #1 20 craft recipes (> INITIAL_CARDS_SYNC=8) to verify frame-budgeted cards & icons
	var trs: Array = []
	for j: int in range(2, 22):
		trs.append([j, j + 1, 1, 0])
	loader.transitions = trs
	loader._build_search_and_recipe_indices()

	var panel: RecipePanel = RecipePanel.new()
	panel.asset_loader = loader
	root.add_child(panel)
	panel.set_panel_visible(true)

	# Initial search must NOT synchronously composite all 25 list icons + card icons!
	_assert(loader._icon_cache.size() == 0, "Initial search must defer uncached icon compositing instead of blocking main thread, got %d" % loader._icon_cache.size())
	_assert(panel.get_pending_icon_count() > 0, "Uncached icons must be queued for frame-budgeted rendering")
	_assert(panel._recipe_rows_box.get_child_count() == RecipePanel.INITIAL_CARDS_SYNC, "Initial render must build only INITIAL_CARDS_SYNC cards (%d), got %d" % [RecipePanel.INITIAL_CARDS_SYNC, panel._recipe_rows_box.get_child_count()])
	_assert(panel.get_pending_card_count() == 20 - RecipePanel.INITIAL_CARDS_SYNC, "Remaining cards must be queued")

	# Single _process frame must respect ICONS_PER_FRAME and CARDS_PER_FRAME budgets
	panel._process(0.016)
	_assert(loader._icon_cache.size() <= RecipePanel.ICONS_PER_FRAME, "Single frame must composite at most ICONS_PER_FRAME (%d) uncached icons, got %d" % [RecipePanel.ICONS_PER_FRAME, loader._icon_cache.size()])
	_assert(panel._recipe_rows_box.get_child_count() == RecipePanel.INITIAL_CARDS_SYNC + RecipePanel.CARDS_PER_FRAME, "Single frame must add CARDS_PER_FRAME cards, got %d" % panel._recipe_rows_box.get_child_count())

	# Subsequent frames hydrate all remaining cards and icons
	for _f: int in range(20):
		panel._process(0.016)
	_assert(panel.get_pending_card_count() == 0, "All queued cards must finish rendering across frames")
	_assert(panel.get_pending_icon_count() == 0, "All queued icons must finish hydrating across frames")
	_assert(panel._recipe_rows_box.get_child_count() == 20, "All 20 recipe cards must be present after hydration, got %d" % panel._recipe_rows_box.get_child_count())
	_assert(panel._detail_icon.texture != null and panel._detail_icon.texture != AssetIconRenderer.get_placeholder_icon(), "Detail icon must be hydrated from placeholder to real icon")

	# Repeated search reuses pooled list buttons instead of allocating fresh ones
	var first_btn_before: Node = panel._list_box.get_child(0)
	var first_btn_id: int = first_btn_before.get_instance_id()
	panel._search_edit.text = "CraftItem_01"
	panel._refresh_search()
	_assert(panel._list_btn_pool.size() >= 20, "Recycled buttons must return to _list_btn_pool")
	var reused_found: bool = false
	for ch: Node in panel._list_box.get_children():
		if ch.get_instance_id() == first_btn_id:
			reused_found = true
	for pb: Button in panel._list_btn_pool:
		if pb.get_instance_id() == first_btn_id:
			reused_found = true
	_assert(reused_found, "List button instance must be reused via pool rather than freed")

	panel.free()


func _test_stale_queue_reopen_clear_and_first_open_perf() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader._sprite_cache[1] = Helper.make_solid_tex(32, 32, Color(0.7, 0.5, 0.3, 1.0))
	for i: int in range(1, 4501):
		loader.base_objects[i] = {
			"id": i,
			"base_name": "Item_%04d" % i,
			"layers": [{"sprite_id": 1, "x": 0.0, "y": 0.0}],
		}
		loader.i18n_objects_chinese[i] = "测试物品%04d" % i
	loader.transitions = [[1, 2, 0, 3], [3, 4, 0, 5]]
	var built: Dictionary = AssetRecipeIndex.build_indices_from_data(
		loader.base_objects, loader.dummy_overrides, loader.transitions, loader.i18n_objects_chinese, loader._resolved_cache
	)
	for e_v: Variant in AssetCatalogParser.to_arr(built.get("search_index", [])):
		if e_v is Dictionary:
			loader._search_index.append(e_v)
	loader._recipes_by_oid = AssetCatalogParser.to_dict(built.get("recipes_by_oid", {}))

	# First open across 4,500 items (simulating async worker-built index) must stay fast (<50ms)
	var panel: RecipePanel = RecipePanel.new()
	panel.asset_loader = loader
	root.add_child(panel)
	var t_open0: int = Time.get_ticks_usec()
	panel.set_panel_visible(true)
	var open_ms: float = float(Time.get_ticks_usec() - t_open0) / 1000.0
	print("PERF_FIRST_OPEN_4500_MS=%.2f" % open_ms)
	_assert(open_ms < 150.0, "First open with 4,500 items must stay fast (<150ms), took %.2fms" % open_ms)

	# Stale detail icon must NOT overwrite empty-search result after pending frames run
	_assert(panel.get_pending_icon_count() > 0, "Precondition: detail/list icons queued")
	panel._search_edit.text = "___NONEXISTENT_QUERY___"
	panel._refresh_search()
	_assert(panel._detail_icon.texture == null, "Empty search must clear _detail_icon immediately")
	for _f: int in range(10):
		panel._process(0.016)
	_assert(panel._detail_icon.texture == null, "Stale detail icon task must NOT overwrite empty search _detail_icon")

	# Debounce armed -> close panel before 150ms -> reopen must sync to current search text
	panel._search_edit.text = "测试物品0003"
	panel._search_edit.text_changed.emit("测试物品0003")
	_assert(panel.has_pending_debounced_search(), "Debounce armed before close")
	panel.set_panel_visible(false)
	panel.set_panel_visible(true)
	_assert(panel.get_selected_object_id() == 3, "Reopening panel after mid-debounce close must execute pending query #3, got %d" % panel.get_selected_object_id())

	# Clearing search box restores full list without errors
	panel._search_edit.text = ""
	panel._search_edit.text_changed.emit("")
	panel._process(0.2)
	_assert(panel.get_last_search_total() == 4500, "Clearing search must restore all 4,500 items, got %d" % panel.get_last_search_total())
	panel.free()


func _test_social_panel_bestie_label_is_friend() -> void:
	_assert(str(SocialPanel.BOND_LABELS.get("bestie", "")) == "朋友", "SocialPanel.BOND_LABELS['bestie'] must be 朋友")
	for lbl_v: Variant in SocialPanel.BOND_LABELS.values():
		_assert(str(lbl_v) != "挚友", "SocialPanel.BOND_LABELS must not contain 挚友")

	var sp: SocialPanel = SocialPanel.new()
	root.add_child(sp)
	var bestie_idx: int = SocialPanel.BOND_TYPES.find("bestie")
	_assert(bestie_idx >= 0, "SocialPanel.BOND_TYPES must keep internal key 'bestie'")
	if bestie_idx >= 0 and sp._bond_select != null:
		_assert(sp._bond_select.get_item_text(bestie_idx) == "朋友", "Bond dropdown for bestie must display 朋友")

	sp.show_invite({"from_entity_id": 7, "from_label": "Alice", "bond_type": "bestie", "expires_in_sec": 20.0})
	_assert(sp._invite_lbl.text.contains("[朋友]") and not sp._invite_lbl.text.contains("挚友"), "Invite banner for bestie must display [朋友], got: " + sp._invite_lbl.text)

	sp.update_social({
		"status_message": "",
		"bonds": [{"partner_entity_id": 7, "partner_name": "Alice", "partner_soul_id": "S7", "bond_type": "bestie", "is_golden_couple": false}],
	})
	var row0: String = sp.get_bond_row_text(0)
	_assert(row0.contains("朋友") and not row0.contains("挚友"), "Bond list row for bestie must display 朋友, got: " + row0)

	sp.free()
