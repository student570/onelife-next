extends SceneTree
## Headless regression tests for Problem 2 fixes (Part 2: Recipes, search ranking & EquipmentBar).

const Helper = preload("res://tests/_helper_recipe_and_icon.gd")

var _failures: Array[String] = []
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_use_dummy_dedup_and_structured_recipes()
	_test_variable_dummy_and_craft_sorting()
	_test_search_filtering_and_ranking()
	_test_equipment_bar_icons_tooltip_and_overflow()
	_test_wave2_search_and_recipe_cleaning()
	if _failures.is_empty():
		print("RECIPE_AND_ICON_FIXES_RECIPES_OK")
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


func _test_use_dummy_dedup_and_structured_recipes() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		10: {"id": 10, "base_name": "Axe"},
		11: {"id": 11, "base_name": "Tree"},
		12: {"id": 12, "base_name": "Log"},
		13: {"id": 13, "base_name": "Handle"},
		14: {"id": 14, "base_name": "AxeHead"},
		15: {"id": 15, "base_name": "ScrapIron"},
		19: {"id": 19, "base_name": "AxeDummyBase", "is_use_dummy": true, "use_dummy_parent": 10},
	}
	loader.dummy_overrides = {
		1001: {"parent_id": 10, "dummy_kind": "use", "is_use_dummy": true},
		1002: {"parent_id": 10, "dummy_kind": "use", "is_use_dummy": true},
		1003: {"parent_id": 10, "dummy_kind": "use", "is_use_dummy": true},
	}
	loader.transitions = [
		# Craft Axe: Handle + AxeHead -> Axe + 0
		[13, 14, 10, 0],
		# Tool use repeated across durability dummies -> all normalize to (10, 11, 10, 12)
		[10, 11, 1001, 12],
		[1001, 11, 1002, 12],
		[1002, 11, 1003, 12],
		[19, 11, 10, 12],
		# Material use (consumes Axe): Axe + 0 -> ScrapIron + 0
		[10, 0, 15, 0],
	]
	loader._build_search_and_recipe_indices()

	var structured: Dictionary = loader.get_structured_recipes(10)
	var craft: Array = structured["craft"]
	var mat: Array = structured["material_uses"]
	var tool: Array = structured["tool_uses"]

	_assert(craft.size() == 1, "Axe must have exactly 1 craft recipe (tool self-loops excluded), got %d" % craft.size())
	_assert(mat.size() == 1, "Axe must have exactly 1 material use recipe, got %d" % mat.size())
	_assert(tool.size() == 1, "Axe durability dummy tool uses must deduplicate to 1, got %d" % tool.size())
	if not craft.is_empty():
		var cr0: Dictionary = craft[0]
		_assert(int(cr0["actor"]) == 13 and int(cr0["target"]) == 14, "Craft recipe must be Handle + AxeHead")
	if not tool.is_empty():
		var tl0: Dictionary = tool[0]
		_assert(int(tl0["actor"]) == 10 and int(tl0["new_actor"]) == 10 and int(tl0["new_target"]) == 12, "Normalized tool use must map dummy IDs to parent #10")


func _test_variable_dummy_and_craft_sorting() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		30: {"id": 30, "base_name": "ClayBowl"},
		31: {"id": 31, "base_name": "Clay"},
		32: {"id": 32, "base_name": "WetBowl"},
	}
	loader.dummy_overrides = {
		3001: {"parent_id": 30, "dummy_kind": "variable"},
		3002: {"parent_id": 30, "dummy_kind": "variable"},
	}
	loader.transitions = [
		# Decay craft listed FIRST in raw transitions
		[-1, 32, 0, 3001],
		[-1, 32, 0, 3002],
		# Active craft listed SECOND in raw transitions
		[0, 31, 3001, 0],
		[0, 31, 3002, 0],
	]
	loader._build_search_and_recipe_indices()

	_assert(loader.normalize_recipe_object_id(3001) == 30, "variable dummy 3001 must fold to parent 30")
	_assert(loader.normalize_recipe_object_id(3002) == 30, "variable dummy 3002 must fold to parent 30")
	var structured: Dictionary = loader.get_structured_recipes(30)
	var craft: Array = structured["craft"]
	_assert(craft.size() == 2, "variable dummy variants must deduplicate to 2 craft recipes, got %d" % craft.size())
	if craft.size() == 2:
		var c0: Dictionary = craft[0]
		var c1: Dictionary = craft[1]
		_assert(int(c0["actor"]) >= 0 and int(c1["actor"]) < 0, "Active craft (actor>=0) must be sorted before decay craft (actor<0)")


func _test_search_filtering_and_ranking() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		1: {"id": 1, "base_name": "@InternalCategory"},
		2: {"id": 2, "base_name": "Eve Template", "is_person": true},
		3: {"id": 3, "base_name": "Big Stone Wall"},
		4: {"id": 4, "base_name": "Stone Hatchet"},
		5: {"id": 5, "base_name": "Stone"},
		6: {"id": 6, "base_name": "Stone Decorative"},
	}
	# Give #4 (prefix) and #5 (exact) recipes, leave #6 without recipes
	loader.transitions = [[5, 5, 4, 0]]
	loader._build_search_and_recipe_indices()

	var empty_res: Array[int] = loader.search_objects("", 20)
	_assert(not empty_res.has(1), "@ internal category must be filtered in empty search")
	_assert(not empty_res.has(2), "is_person template must be filtered in empty search")
	_assert(empty_res.size() == 4, "Only 4 normal items should appear in default search")

	# Exact ID lookup MUST still find filtered items
	var id1: Array[int] = loader.search_objects("1", 10)
	var id2: Array[int] = loader.search_objects("2", 10)
	_assert(id1 == [1], "Exact ID query must still find @ category object")
	_assert(id2 == [2], "Exact ID query must still find is_person object")

	# Ranking: exact name (#5) > prefix with recipe (#4) > prefix without recipe (#6) > substring (#3)
	var stone_res: Array[int] = loader.search_objects("stone", 10)
	_assert(stone_res == [5, 4, 6, 3], "Search ranking must be exact > prefix(recipe) > prefix > substring, got %s" % str(stone_res))


func _test_equipment_bar_icons_tooltip_and_overflow() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader._sprite_cache[50] = Helper.make_solid_tex(64, 32, Color(0.9, 0.2, 0.2, 1.0))
	for oid: int in range(500, 515):
		loader.base_objects[oid] = {
			"id": oid,
			"base_name": "Item%d" % oid,
			"layers": [{"sprite_id": 50, "x": 0.0, "y": 0.0}],
		}

	var bar: EquipmentBar = EquipmentBar.new()
	bar.asset_loader = loader
	root.add_child(bar)

	var ten_items: Array[int] = [501, 502, 503, 504, 505, 506, 507, 508, 509, 510]
	bar.update_from_entity({
		"held_object_id": 500,
		"held_contained_ids": ten_items,
		"clothing_ids": [501, 0, 0, 0, 0, 0],
		"mounted_object_id": 511,
		"mounted_contained_ids": ten_items,
	})

	# P0-3 + P2-5: EquipmentBar uses unified 36x36 composite icon cache across 20/22/28 slots
	_assert(bar._held_icon.texture != null and bar._held_icon.texture.get_width() == AssetBundleLoader.ICON_BASE_SIZE, "Held slot icon must be 36x36 unified composite icon")
	_assert(bar._cloth_icons[0].texture != null and bar._cloth_icons[0].texture.get_width() == AssetBundleLoader.ICON_BASE_SIZE, "Clothing slot icon must be 36x36 unified composite icon")
	_assert(bar._mount_icon.texture != null and bar._mount_icon.texture.get_width() == AssetBundleLoader.ICON_BASE_SIZE, "Mount slot icon must be 36x36 unified composite icon")
	# P1-3: Mount label anti-collapse layout flags
	_assert(bar._mount_lbl.size_flags_horizontal == Control.SIZE_EXPAND_FILL, "Mount label must use SIZE_EXPAND_FILL")
	_assert(bar._mount_lbl.custom_minimum_size.x >= 48.0, "Mount label custom_minimum_size.x must be >= 48.0")

	# P1-3: Contained & mount sub-slots cap at 6 + 1 (+N badge) = 7 visible children while counts stay 10
	_assert(bar.get_contained_count() == 10, "get_contained_count must still return 10")
	_assert(bar._contained_box.get_child_count() == 7, "Held container box must cap at 6 slots + 1 overflow badge, got %d" % bar._contained_box.get_child_count())
	_assert(Helper.has_label_with_text(bar._contained_box.get_child(6), "+4"), "Held container overflow badge must show +4")

	_assert(bar.get_mounted_contained_count() == 10, "get_mounted_contained_count must still return 10")
	_assert(bar._mount_contained_box.get_child_count() == 7, "Mount container box must cap at 6 slots + 1 overflow badge, got %d" % bar._mount_contained_box.get_child_count())
	_assert(Helper.has_label_with_text(bar._mount_contained_box.get_child(6), "+4"), "Mount container overflow badge must show +4")

	# P2-8: Mount sub-slots must use MOUSE_FILTER_PASS so tooltips work
	var first_msub: Control = bar._mount_contained_box.get_child(0) as Control
	_assert(first_msub.mouse_filter == Control.MOUSE_FILTER_STOP, "Mount sub-slot must use MOUSE_FILTER_STOP to block dismount bubbling while showing tooltip")
	_assert(first_msub.tooltip_text.contains("Item501"), "Mount sub-slot must have item tooltip")

	bar.free()


func _test_wave2_search_and_recipe_cleaning() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		10: {"id": 10, "base_name": "Axe"},
		11: {"id": 11, "base_name": "Tree"},
		12: {"id": 12, "base_name": "WoodChip"},
		90: {"id": 90, "base_name": "@AnySharpTool"},
	}
	loader.dummy_overrides = {
		1001: {"parent_id": 10, "dummy_kind": "use", "is_use_dummy": true},
		1002: {"parent_id": 10, "dummy_kind": "variable"},
	}
	loader.transitions = [
		# Identity no-op after dummy folding: (1001, 11) -> (10, 11) folds to (10, 11, 10, 11)
		[1001, 11, 10, 11],
		# Direct identity no-op
		[10, 11, 10, 11],
		# Decay self-loop after dummy folding: (-1, 1001, 0, 10) folds to (-1, 10, 0, 10)
		[-1, 1001, 0, 10],
		# Transitions involving @ internal category on any of the 4 slots
		[90, 11, 90, 12],
		[10, 90, 10, 12],
		[10, 11, 90, 12],
		[10, 11, 10, 90],
		# Decay transition where t == nt == 10 but na == 12 (not a decay self-loop, must NOT classify as tool_uses!)
		[-1, 10, 12, 10],
		# Valid active tool use: Axe + Tree -> Axe + WoodChip
		[10, 11, 10, 12],
	]
	loader._build_search_and_recipe_indices()

	# P1-1: pure numeric dummy ID search falls back via normalize_recipe_object_id to parent #10
	_assert(loader.search_objects("1001", 10) == [10], "Numeric search for use dummy 1001 must fallback to parent 10")
	_assert(loader.search_objects("1002", 10) == [10], "Numeric search for variable dummy 1002 must fallback to parent 10")

	# P1-2: identity no-ops, decay self-loops, and @ category transitions must be discarded
	_assert(loader.get_recipes_for(90, -1).is_empty(), "@ internal category transitions must be discarded")
	var raw_10: Array[Dictionary] = loader.get_recipes_for(10, -1)
	_assert(raw_10.size() == 2, "Object 10 should keep only valid tool use and non-self-loop decay spawn, got %d" % raw_10.size())
	var st_10: Dictionary = loader.get_structured_recipes(10)
	var tools_10: Array = st_10["tool_uses"]
	_assert(tools_10.size() == 1, "tool_uses must exclude a < 0 decay transitions and keep only a >= 0 tool self-loops, got %d" % tools_10.size())
	if tools_10.size() == 1:
		var tr0: Dictionary = tools_10[0]
		_assert(int(tr0["actor"]) == 10 and int(tr0["target"]) == 11, "Only valid active tool use should be in tool_uses")
