extends SceneTree
## Regression tests for OneLife-Next client item usability fixes (P0-1 through P1-5).

const Helper = preload("res://tests/_helper_item_usability.gd")

var _failures: Array[String] = []
var _done: bool = false


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true

	var env: Dictionary = Helper.create_test_env(root)
	var m: OneLifeMain = env["main"]
	var spy: Helper.SpyWSClient = env["spy"]
	var loader: AssetBundleLoader = env["loader"]
	var wv: WorldView = env["wv"]

	# =========================================================================
	# [P0-1] slots_locked preserved in AssetBundleLoader & blocks right-click take
	# =========================================================================
	var def_100: Dictionary = loader.resolve_object(100)
	var def_987: Dictionary = loader.resolve_object(987)
	var def_988: Dictionary = loader.resolve_object(988)
	var def_989: Dictionary = loader.resolve_object(989)
	_assert(def_100.has("slots_locked") and not bool(def_100["slots_locked"]), "P0-1: default slots_locked must be false")
	_assert(bool(def_987.get("slots_locked", false)), "P0-1: top-level slots_locked=true must be preserved")
	_assert(bool(def_988.get("slots_locked", false)), "P0-1: tags.slots_locked=true must be propagated to top-level")
	_assert(bool(def_989.get("slots_locked", false)), "P0-1: dummy_override must inherit slots_locked=true")

	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 987, "contained_ids": [10], "floor_id": 0, "metadata_id": 0})
	Helper.set_local_entity(wv, Vector2i(0, 0), 0, [], 0)
	spy.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(spy.sent_actions.is_empty(), "P0-1: right-click on locked ground container #987 must NOT send take")

	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 100, "contained_ids": [10], "floor_id": 0, "metadata_id": 0})
	spy.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(
		spy.sent_actions.size() == 1 and str(spy.sent_actions[0]["action"]) == "take",
		"P0-1: right-click on unlocked ground container #100 must send take"
	)

	# =========================================================================
	# [P0-2] EntityView renders mounted_contained_ids, EquipmentBar shows them,
	#        and right-click on non-empty rideable container prioritizes take
	# =========================================================================
	var ev: EntityView = EntityView.new()
	root.add_child(ev)
	ev.update_from_delta({
		"entity_id": 7,
		"object_id": 19,
		"x": 0.0,
		"y": 0.0,
		"facing": 1,
		"age": 20.0,
		"mounted_object_id": 944,
		"mounted_contained_ids": [10, 20],
		"clothing_ids": [0, 0, 0, 0, 0, 0],
	}, loader)
	var mount_cont_node: Node = ev.mount_view.get_node_or_null("MountContained")
	_assert(
		mount_cont_node != null and mount_cont_node.get_child_count() == 2,
		"P0-2: EntityView must render mounted_contained_ids via mount_view.set_contained_items"
	)
	ev.update_from_delta({
		"entity_id": 7,
		"object_id": 19,
		"x": 0.0,
		"y": 0.0,
		"facing": 1,
		"age": 20.0,
		"mounted_object_id": 0,
		"mounted_contained_ids": [],
		"clothing_ids": [0, 0, 0, 0, 0, 0],
	}, loader)
	var mount_cont_after: Node = ev.mount_view.get_node_or_null("MountContained")
	_assert(
		mount_cont_after == null or mount_cont_after.get_child_count() == 0,
		"P0-2: dismounting must clear MountContained children"
	)
	ev.queue_free()

	var ebar: EquipmentBar = m.hud.equipment_bar
	ebar.update_from_entity({
		"held_object_id": 0,
		"held_contained_ids": [],
		"mounted_object_id": 944,
		"mounted_contained_ids": [10, 20],
		"clothing_ids": [0, 0, 0, 0, 0, 0],
		"clothing_contained": [[], [], [], [], [], []],
	})
	_assert(ebar.get_mounted_contained_count() == 2, "P0-2: EquipmentBar must track mounted_contained_ids count")
	_assert(ebar._mount_contained_box.visible and ebar._mount_contained_box.get_child_count() == 2, "P0-2: EquipmentBar must render mounted_contained_ids icons/slots")
	_assert(ebar._mount_panel.tooltip_text.contains("Berry") and ebar._mount_panel.tooltip_text.contains("Stone"), "P0-2: EquipmentBar mount tooltip must list mounted_contained_ids")
	_assert(ebar._mount_lbl.text.contains("(2)"), "P0-2: EquipmentBar mount label must show contained count")

	# Right-click non-empty horse cart #944 while empty-handed -> take (not mount)
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 944, "contained_ids": [10], "floor_id": 0, "metadata_id": 0})
	Helper.set_local_entity(wv, Vector2i(0, 0), 0, [], 0)
	spy.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(
		spy.sent_actions.size() == 1 and str(spy.sent_actions[0]["action"]) == "take",
		"P0-2: right-click on non-empty rideable container #944 must prioritize take over mount"
	)
	# Right-click empty horse cart #944 while empty-handed -> mount
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 944, "contained_ids": [], "floor_id": 0, "metadata_id": 0})
	spy.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(
		spy.sent_actions.size() == 1 and str(spy.sent_actions[0]["action"]) == "mount",
		"P0-2: right-click on empty rideable container #944 must send mount"
	)

	# =========================================================================
	# [P0-3] _can_put_into full container compatibility validation & swap fallback
	# =========================================================================
	var def_10: Dictionary = loader.resolve_object(10)
	var def_30: Dictionary = loader.resolve_object(30)
	var def_31: Dictionary = loader.resolve_object(31)
	var def_32: Dictionary = loader.resolve_object(32)
	_assert(m._can_put_into(def_10, def_100), "P0-3: containable small item must fit in unlocked basket")
	_assert(not m._can_put_into(def_30, def_100), "P0-3: oversized item (contain_size 3.0 > slot_size 1.0) must fail")
	_assert(not m._can_put_into(def_31, def_100), "P0-3: non-containable item must fail")
	_assert(not m._can_put_into(def_32, def_100), "P0-3: permanent item must fail")
	_assert(not m._can_put_into(def_10, def_987), "P0-3: locked container must fail")
	_assert(not m._can_put_into(def_100, def_100), "P0-3: container self-nesting must fail")

	# Right-click with oversized held item #30 on basket #100 -> must fallback to swap (not put)
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 100, "contained_ids": [], "floor_id": 0, "metadata_id": 0})
	Helper.set_local_entity(wv, Vector2i(0, 0), 30, [], 0)
	spy.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(
		spy.sent_actions.size() == 1 and str(spy.sent_actions[0]["action"]) == "swap",
		"P0-3: incompatible held item right-click on container must fallback to swap"
	)
	# Right-click with compatible held item #10 on basket #100 -> put
	Helper.set_local_entity(wv, Vector2i(0, 0), 10, [], 0)
	spy.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(
		spy.sent_actions.size() == 1 and str(spy.sent_actions[0]["action"]) == "put",
		"P0-3: compatible held item right-click on container must send put"
	)

	# =========================================================================
	# [P1-4] _is_object_rideable synced with server can_mount_object
	# =========================================================================
	_assert(m._is_object_rideable(loader.resolve_object(944)), "P1-4: normal horse cart must be rideable")
	_assert(not m._is_object_rideable(loader.resolve_object(2400)), "P1-4: speed_mult <= 0.0 (#2400) must NOT be rideable")
	_assert(not m._is_object_rideable({"id": 5001, "rideable": true, "speed_mult": 1.2, "food_value": 5}), "P1-4: food_value > 0 must NOT be rideable")
	_assert(not m._is_object_rideable({"id": 5002, "rideable": true, "speed_mult": 1.2, "floor": true}), "P1-4: floor == true must NOT be rideable")
	_assert(not m._is_object_rideable({"id": 5003, "rideable": true, "speed_mult": 1.2, "base_name": "Pile of Stones"}), "P1-4: 'pile of' must NOT be rideable")
	_assert(not m._is_object_rideable({"id": 4735, "rideable": true, "speed_mult": 1.2}), "P1-4: test object #4735 must NOT be rideable")
	_assert(not m._is_object_rideable({"id": 4960, "rideable": true, "speed_mult": 1.2}), "P1-4: test object #4960 must NOT be rideable")
	_assert(not m._is_object_rideable({"id": 4963, "rideable": true, "speed_mult": 1.2}), "P1-4: test object #4963 must NOT be rideable")

	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 2400, "contained_ids": [], "floor_id": 0, "metadata_id": 0})
	Helper.set_local_entity(wv, Vector2i(0, 0), 0, [], 0)
	spy.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(spy.sent_actions.is_empty(), "P1-4: right-click on empty car #2400 must NOT send mount")

	# =========================================================================
	# [P1-5] MAX_CONTAINED_SLOTS >= 8 & worn container preview
	# =========================================================================
	_assert(EquipmentBar.MAX_CONTAINED_SLOTS >= 8, "P1-5: MAX_CONTAINED_SLOTS must be at least 8")
	ebar.update_from_entity({
		"held_object_id": 2172,
		"held_contained_ids": [10, 20, 10, 20, 10, 20, 10, 20],
		"mounted_object_id": 0,
		"clothing_ids": [0, 0, 0, 0, 0, 101],
		"clothing_contained": [[], [], [], [], [], [10, 20]],
	})
	_assert(ebar.get_contained_count() == 8 and ebar._contained_box.get_child_count() >= 5, "P1-5: 8-slot tire cart must preserve all 8 items with responsive visible slots")
	_assert(ebar._cloth_preview_boxes[5].visible and ebar._cloth_preview_boxes[5].get_child_count() == 2, "P1-5: worn backpack must render inline contained item preview")
	_assert(ebar._cloth_panels[5].tooltip_text.contains("内含(2)") and ebar._cloth_panels[5].tooltip_text.contains("容量 4"), "P1-5: worn backpack tooltip must show item count/capacity")

	m.queue_free()
	if _failures.is_empty():
		print("ITEM_USABILITY_CLIENT_FIXES_OK (5/5)")
		quit(0)
	else:
		for f: String in _failures:
			printerr("FAIL: " + f)
		quit(1)
	return true
