extends SceneTree
## Regression tests for OneLife-Next client item usability fixes (P1-6 through P2-10).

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

	OS.set_environment("ONELIFE_ASSETS_DIR", "none")
	var env: Dictionary = Helper.create_test_env(root)
	var m: OneLifeMain = env["main"]
	var spy: Helper.SpyWSClient = env["spy"]
	var loader: AssetBundleLoader = env["loader"]
	var wv: WorldView = env["wv"]

	# =========================================================================
	# [P1-6] /read orthogonal adjacency pathfinding (absi(dx)+absi(dy) <= 1)
	# =========================================================================
	wv.apply_tile_delta({"x": 2, "y": 0, "object_id": 800, "contained_ids": [], "floor_id": 0, "metadata_id": 42})
	Helper.set_local_entity(wv, Vector2i(0, 0), 0, [], 0)
	spy.sent_chats.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(2, 0))
	_assert(spy.sent_chats.is_empty(), "P1-6: left-click /read at manhattan dist 2 must NOT immediately send /read")
	_assert(str(m._pending_use.get("action", "")) == "read", "P1-6: left-click /read at manhattan dist 2 must set pending read")
	m._has_predicted_tile = false
	_assert(not m._try_execute_pending_use(), "P1-6: pending read must wait until manhattan <= 1")

	# Diagonal (1, 1) -> manhattan 2 -> must NOT immediately send /read on right-click either
	wv.apply_tile_delta({"x": 1, "y": 1, "object_id": 800, "contained_ids": [], "floor_id": 0, "metadata_id": 42})
	Helper.set_local_entity(wv, Vector2i(0, 0), 0, [], 0)
	spy.sent_chats.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 1))
	_assert(spy.sent_chats.is_empty(), "P1-6: right-click /read at diagonal (manhattan 2) must NOT immediately send /read")
	_assert(str(m._pending_use.get("action", "")) == "read", "P1-6: right-click /read at diagonal must queue pending read")

	# Move orthogonally adjacent to (1, 1): player at (1, 0) -> manhattan 1 -> executes /read
	Helper.set_local_entity(wv, Vector2i(1, 0), 0, [], 0)
	m._has_predicted_tile = false
	var read_ok: bool = m._try_execute_pending_use()
	_assert(read_ok and spy.sent_chats.size() == 1 and spy.sent_chats[0] == "/read 1 1", "P1-6: arriving at orthogonal adjacent tile must execute /read")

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
	Helper.set_local_entity(wv, Vector2i(0, 0), 100, [10], 0)
	spy.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(
		spy.sent_actions.size() == 1 and str(spy.sent_actions[0]["action"]) == "take",
		"P1-8: held container right-click take must work at dist == 1 on empty tile"
	)

	# Distant floor click (dist 3) with held item -> sets _pending_use floor_left_click
	wv.apply_tile_delta({"x": 3, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 55, "metadata_id": 0})
	Helper.set_local_entity(wv, Vector2i(0, 0), 10, [], 0)
	spy.sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(3, 0))
	_assert(spy.sent_actions.is_empty(), "P1-8: distant floor click must not immediately send use")
	_assert(
		str(m._pending_use.get("kind", "")) == "floor_left_click" and int(m._pending_use.get("floor_id", 0)) == 55,
		"P1-8: distant floor click with held item must set floor_left_click _pending_use"
	)
	Helper.set_local_entity(wv, Vector2i(2, 0), 10, [], 0)
	m._has_predicted_tile = false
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
	Helper.set_local_entity(wv, Vector2i(5, 6), 10, [], 0)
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
	m._has_predicted_tile = false
	_assert(not m._try_execute_pending_use(), "P2-10: pending side_access use must NOT execute while cur_tile.y != target.y")
	Helper.set_local_entity(wv, Vector2i(4, 5), 10, [], 0)
	m._has_predicted_tile = false
	var sa_ok: bool = m._try_execute_pending_use()
	_assert(
		sa_ok and spy.sent_actions.size() == 1 and str(spy.sent_actions[0]["action"]) == "use" and int(spy.sent_actions[0]["x"]) == 5 and int(spy.sent_actions[0]["y"]) == 5,
		"P2-10: arriving on horizontal adjacent tile (4,5) must execute pending use on #706"
	)

	m.queue_free()
	if _failures.is_empty():
		print("ITEM_USABILITY_CLIENT_ACTIONS_OK (5/5)")
		quit(0)
	else:
		for f: String in _failures:
			printerr("FAIL: " + f)
		quit(1)
	return true
