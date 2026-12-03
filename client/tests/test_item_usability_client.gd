extends SceneTree
## Regression tests for all 10 OneLife-Next client item usability & rendering audit fixes.

var _failures: Array[String] = []
var _done: bool = false


class SpyWSClient:
	extends WSClient
	var sent_actions: Array[Dictionary] = []
	var sent_chats: Array[String] = []
	var sent_moves: Array[Vector2i] = []

	func is_connected_ready() -> bool:
		return true

	func send_tile_action(action: String, x: int, y: int, slot_index: int = -1) -> bool:
		sent_actions.append({"action": action, "x": x, "y": y, "slot_index": slot_index})
		return true

	func send_say_chat(text: String) -> bool:
		sent_chats.append(text)
		return true

	func send_move(tx: int, ty: int) -> bool:
		sent_moves.append(Vector2i(tx, ty))
		return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)


func _set_local_entity(
	wv: WorldView,
	pos: Vector2i,
	held_id: int = 0,
	held_cont: Array = [],
	mounted_id: int = 0,
	mounted_cont: Array = [],
) -> void:
	var me: Dictionary = {
		"entity_id": 1,
		"object_id": 19,
		"x": float(pos.x),
		"y": float(pos.y),
		"facing": 1,
		"age": 20.0,
		"held_object_id": held_id,
		"held_player_id": 0,
		"held_contained_ids": held_cont,
		"mounted_object_id": mounted_id,
		"mounted_contained_ids": mounted_cont,
		"clothing_ids": [0, 0, 0, 0, 0, 0],
		"clothing_contained": [[], [], [], [], [], []],
	}
	wv.local_entity_id = 1
	wv.apply_entity_delta({"entities": [me], "removed_entity_ids": []})


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true

	var m: OneLifeMain = OneLifeMain.new()
	root.add_child(m)
	var spy: SpyWSClient = SpyWSClient.new()
	m.add_child(spy)
	m.ws_client = spy
	m._force_input_ready = true

	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		10: {
			"id": 10,
			"base_name": "Berry",
			"containable": true,
			"contain_size": 1.0,
			"food_value": 1,
			"num_slots": 0,
			"slot_size": 0.0,
			"tags": {"base_name": "Berry", "containable": true, "contain_size": 1.0, "permanent": false},
		},
		20: {
			"id": 20,
			"base_name": "Stone",
			"containable": true,
			"contain_size": 1.0,
			"num_slots": 0,
			"slot_size": 0.0,
			"tags": {"base_name": "Stone", "containable": true, "contain_size": 1.0, "permanent": false},
		},
		30: {
			"id": 30,
			"base_name": "Large Log",
			"containable": true,
			"contain_size": 3.0,
			"num_slots": 0,
			"slot_size": 0.0,
			"tags": {"base_name": "Large Log", "containable": true, "contain_size": 3.0, "permanent": false},
		},
		31: {
			"id": 31,
			"base_name": "Non-Containable Rock",
			"containable": false,
			"contain_size": 1.0,
			"num_slots": 0,
			"slot_size": 0.0,
			"tags": {"base_name": "Non-Containable Rock", "containable": false, "permanent": false},
		},
		32: {
			"id": 32,
			"base_name": "Permanent Pillar",
			"containable": true,
			"contain_size": 1.0,
			"permanent": true,
			"num_slots": 0,
			"slot_size": 0.0,
			"tags": {"base_name": "Permanent Pillar", "containable": true, "permanent": true},
		},
		100: {
			"id": 100,
			"base_name": "Basket",
			"containable": true,
			"contain_size": 1.0,
			"num_slots": 3,
			"slot_size": 1.0,
			"slots": [{"x": 0.0, "y": 0.0, "vertical": false, "parent_layer": -1}],
			"tags": {"base_name": "Basket", "containable": true, "contain_size": 1.0, "permanent": false},
		},
		101: {
			"id": 101,
			"base_name": "Backpack",
			"clothing": "p",
			"num_slots": 4,
			"slot_size": 1.0,
			"tags": {"base_name": "Backpack"},
		},
		706: {
			"id": 706,
			"base_name": "Ice Hole",
			"side_access": true,
			"num_slots": 0,
			"tags": {"base_name": "Ice Hole", "side_access": true, "permanent": true, "blocks_walking": true},
		},
		800: {
			"id": 800,
			"base_name": "Gravestone",
			"num_slots": 0,
			"tags": {"base_name": "Gravestone", "permanent": true, "blocks_walking": true},
		},
		944: {
			"id": 944,
			"base_name": "Horse-Drawn Cart",
			"rideable": true,
			"speed_mult": 1.5,
			"food_value": 0,
			"floor": false,
			"num_slots": 4,
			"slot_size": 2.0,
			"slots": [
				{"x": -4.0, "y": 0.0, "vertical": false, "parent_layer": -1},
				{"x": 4.0, "y": 0.0, "vertical": false, "parent_layer": -1},
			],
			"tags": {"base_name": "Horse-Drawn Cart", "rideable": true, "floor": false},
		},
		987: {
			"id": 987,
			"base_name": "Locked Wooden Box",
			"num_slots": 4,
			"slot_size": 1.0,
			"slots_locked": true,
			"tags": {"base_name": "Locked Wooden Box", "permanent": true},
		},
		988: {
			"id": 988,
			"base_name": "Tag-Locked Box",
			"num_slots": 4,
			"slot_size": 1.0,
			"tags": {"base_name": "Tag-Locked Box", "slots_locked": true, "permanent": true},
		},
		2172: {
			"id": 2172,
			"base_name": "Rubber Tire Cart",
			"num_slots": 8,
			"slot_size": 2.0,
			"tags": {"base_name": "Rubber Tire Cart"},
		},
		2400: {
			"id": 2400,
			"base_name": "Empty Diesel Engine",
			"rideable": true,
			"speed_mult": 0.0,
			"food_value": 0,
			"floor": false,
			"tags": {"base_name": "Empty Diesel Engine", "rideable": true},
		},
	}
	loader.dummy_overrides = {
		989: {
			"parent_id": 987,
			"base_name": "Locked Box Dummy",
		},
	}
	m.asset_loader = loader
	m.world_view.asset_loader = loader
	m.hud.equipment_bar.asset_loader = loader
	var wv: WorldView = m.world_view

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
	_set_local_entity(wv, Vector2i(0, 0), 0, [], 0)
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
	_set_local_entity(wv, Vector2i(0, 0), 0, [], 0)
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
	_set_local_entity(wv, Vector2i(0, 0), 30, [], 0)
	spy.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(
		spy.sent_actions.size() == 1 and str(spy.sent_actions[0]["action"]) == "swap",
		"P0-3: incompatible held item right-click on container must fallback to swap"
	)
	# Right-click with compatible held item #10 on basket #100 -> put
	_set_local_entity(wv, Vector2i(0, 0), 10, [], 0)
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
	_set_local_entity(wv, Vector2i(0, 0), 0, [], 0)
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
	_assert(ebar.get_contained_count() == 8 and ebar._contained_box.get_child_count() == 8, "P1-5: 8-slot tire cart must render all 8 slots without truncation")
	_assert(ebar._cloth_preview_boxes[5].visible and ebar._cloth_preview_boxes[5].get_child_count() == 2, "P1-5: worn backpack must render inline contained item preview")
	_assert(ebar._cloth_panels[5].tooltip_text.contains("内含(2)") and ebar._cloth_panels[5].tooltip_text.contains("容量 4"), "P1-5: worn backpack tooltip must show item count/capacity")

	# =========================================================================
	# [P1-6] /read orthogonal adjacency pathfinding (absi(dx)+absi(dy) <= 1)
	# =========================================================================
	wv.apply_tile_delta({"x": 2, "y": 0, "object_id": 800, "contained_ids": [], "floor_id": 0, "metadata_id": 42})
	_set_local_entity(wv, Vector2i(0, 0), 0, [], 0)
	spy.sent_chats.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(2, 0))
	_assert(spy.sent_chats.is_empty(), "P1-6: left-click /read at manhattan dist 2 must NOT immediately send /read")
	_assert(str(m._pending_use.get("action", "")) == "read", "P1-6: left-click /read at manhattan dist 2 must set pending read")
	_assert(not m._try_execute_pending_use(), "P1-6: pending read must wait until manhattan <= 1")

	# Diagonal (1, 1) -> manhattan 2 -> must NOT immediately send /read on right-click either
	wv.apply_tile_delta({"x": 1, "y": 1, "object_id": 800, "contained_ids": [], "floor_id": 0, "metadata_id": 42})
	_set_local_entity(wv, Vector2i(0, 0), 0, [], 0)
	spy.sent_chats.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 1))
	_assert(spy.sent_chats.is_empty(), "P1-6: right-click /read at diagonal (manhattan 2) must NOT immediately send /read")
	_assert(str(m._pending_use.get("action", "")) == "read", "P1-6: right-click /read at diagonal must queue pending read")

	# Move orthogonally adjacent to (1, 1): player at (1, 0) -> manhattan 1 -> executes /read
	_set_local_entity(wv, Vector2i(1, 0), 0, [], 0)
	var read_ok: bool = m._try_execute_pending_use()
	_assert(read_ok and spy.sent_chats.size() == 1 and spy.sent_chats[0] == "/read", "P1-6: arriving at orthogonal adjacent tile must execute /read")

	# =========================================================================
	# [P1-7] HEAL_ITEM_IDS & sterile/poultice keyword sync
	# =========================================================================
	_assert(m._is_healing_item({"id": 192, "base_name": "Milkweed Bandage"}), "P1-7: ID 192 must be recognized as healing item")
	_assert(m._is_healing_item({"id": 1126, "base_name": "Herb Remedy"}), "P1-7: ID 1126 must be recognized as healing item")
	_assert(m._is_healing_item({"id": 1378, "base_name": "Sterile Pad"}), "P1-7: ID 1378 must be recognized as healing item")
	_assert(m._is_healing_item({"id": 1389, "base_name": "Salve"}), "P1-7: ID 1389 must be recognized as healing item")
	_assert(m._is_healing_item({"id": 9001, "base_name": "Sterile Cloth"}), "P1-7: 'sterile' keyword must match healing item")
	_assert(m._is_healing_item({"id": 9002, "base_name": "Herbal Poultice"}), "P1-7: 'poultice' keyword must match healing item")
	_assert(not m._is_healing_item({"id": 9003, "base_name": "Bloody Sterile Cloth"}), "P1-7: excluded 'bloody' must NOT match healing item")

	# =========================================================================
	# [P1-8] Held container right-click take dist <= 1 & distant floor use _pending_use
	# =========================================================================
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0, "metadata_id": 0})
	_set_local_entity(wv, Vector2i(0, 0), 100, [10], 0)
	spy.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(
		spy.sent_actions.size() == 1 and str(spy.sent_actions[0]["action"]) == "take",
		"P1-8: held container right-click take must work at dist == 1 on empty tile"
	)

	# Distant floor click (dist 3) with held item -> sets _pending_use floor_left_click
	wv.apply_tile_delta({"x": 3, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 55, "metadata_id": 0})
	_set_local_entity(wv, Vector2i(0, 0), 10, [], 0)
	spy.sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(3, 0))
	_assert(spy.sent_actions.is_empty(), "P1-8: distant floor click must not immediately send use")
	_assert(
		str(m._pending_use.get("kind", "")) == "floor_left_click" and int(m._pending_use.get("floor_id", 0)) == 55,
		"P1-8: distant floor click with held item must set floor_left_click _pending_use"
	)
	_set_local_entity(wv, Vector2i(2, 0), 10, [], 0)
	var fl_ok: bool = m._try_execute_pending_use()
	_assert(
		fl_ok and spy.sent_actions.size() == 1 and str(spy.sent_actions[0]["action"]) == "use" and int(spy.sent_actions[0]["x"]) == 3,
		"P1-8: arriving within dist <= 1 of floor must execute pending floor use"
	)

	# =========================================================================
	# [P2-9] KeybindsModal F key description clarifies held food only
	# =========================================================================
	var f_desc: String = ""
	for grp: Dictionary in KeybindsModal.SHORTCUT_GROUPS:
		var items_v: Variant = grp.get("items", [])
		if items_v is Array:
			var items_arr: Array = items_v
			for pair_v: Variant in items_arr:
				if pair_v is Array:
					var pair: Array = pair_v
					if pair.size() >= 2 and str(pair[0]) == "F":
						f_desc = str(pair[1])
	_assert(f_desc.contains("手持食物"), "P2-9: F key description must state eating held food")
	_assert(not f_desc.contains("地面") and not f_desc.contains("喂食"), "P2-9: F key description must NOT mention ground food or feeding")

	# =========================================================================
	# [P2-10] side_access (#706 Ice Hole) horizontal pathfinding alignment
	# =========================================================================
	wv.apply_tile_delta({"x": 5, "y": 5, "object_id": 706, "contained_ids": [], "floor_id": 0, "metadata_id": 0})
	wv.apply_tile_delta({"x": 4, "y": 5, "object_id": 0, "contained_ids": [], "floor_id": 0, "metadata_id": 0})
	wv.apply_tile_delta({"x": 6, "y": 5, "object_id": 0, "contained_ids": [], "floor_id": 0, "metadata_id": 0})
	wv.apply_tile_delta({"x": 5, "y": 6, "object_id": 0, "contained_ids": [], "floor_id": 0, "metadata_id": 0})
	wv.apply_tile_delta({"x": 4, "y": 6, "object_id": 0, "contained_ids": [], "floor_id": 0, "metadata_id": 0})
	_set_local_entity(wv, Vector2i(5, 6), 10, [], 0)
	m._predicted_tile = Vector2i(5, 6)
	m._has_predicted_tile = true
	m._in_flight_steps.clear()
	m._move_cooldown_sec = 0.0
	spy.sent_actions.clear()
	m._handle_left_click(Vector2i(5, 6), Vector2i(5, 5))
	_assert(spy.sent_actions.is_empty(), "P2-10: clicking side_access #706 from above (y != target.y) must NOT send immediate use")
	_assert(not m._pending_use.is_empty(), "P2-10: clicking side_access #706 from above must set _pending_use")
	var goal_side: Vector2i = m._find_side_access_goal(Vector2i(5, 6), Vector2i(5, 5), loader.resolve_object(706))
	_assert(goal_side == Vector2i(4, 5) or goal_side == Vector2i(6, 5), "P2-10: _find_side_access_goal must pick left/right horizontal adjacent tile")
	_assert(not m._try_execute_pending_use(), "P2-10: pending side_access use must NOT execute while cur_tile.y != target.y")
	_set_local_entity(wv, Vector2i(4, 5), 10, [], 0)
	var sa_ok: bool = m._try_execute_pending_use()
	_assert(
		sa_ok and spy.sent_actions.size() == 1 and str(spy.sent_actions[0]["action"]) == "use" and int(spy.sent_actions[0]["x"]) == 5 and int(spy.sent_actions[0]["y"]) == 5,
		"P2-10: arriving on horizontal adjacent tile (4,5) must execute pending use on #706"
	)

	m.queue_free()
	if _failures.is_empty():
		print("ITEM_USABILITY_CLIENT_FIXES_OK (10/10)")
		quit(0)
	else:
		for f: String in _failures:
			printerr("FAIL: " + f)
		quit(1)
	return true
