extends SceneTree
## Regression tests for Task A (bow 3-tile cap) and Task B (no remote pickup/interaction).

var _failures: Array[String] = []


class MockWS:
	extends WSClient
	var sent_actions: Array[Dictionary] = []
	var sent_moves: Array[Vector2i] = []

	func is_connected_ready() -> bool:
		return true

	func send_tile_action(action: String, tx: int, ty: int, slot_index: int = -1) -> bool:
		sent_actions.append({"action": action, "x": tx, "y": ty, "slot_index": slot_index})
		return true

	func send_move(tx: int, ty: int) -> bool:
		sent_moves.append(Vector2i(tx, ty))
		return true

	func send_say_chat(_text: String) -> bool:
		return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("ASSERT FAILED: " + msg)


func _make_env() -> Dictionary:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		152: {
			"id": 152, "base_name": "Bow and Arrow", "raw_description": "Bow and Arrow",
			"deadly_distance": 3, "use_distance": 5, "tags": {"deadly_distance": 3, "use_distance": 5},
		},
		1624: {
			"id": 1624, "base_name": "Bow and Arrow with Note", "raw_description": "Bow and Arrow with Note",
			"deadly_distance": 3, "use_distance": 5, "tags": {"deadly_distance": 3, "use_distance": 5},
		},
		999: {
			"id": 999, "base_name": "Overranged Bow", "raw_description": "Overranged Bow",
			"deadly_distance": 5, "use_distance": 6, "tags": {"deadly_distance": 5, "use_distance": 6},
		},
		560: {
			"id": 560, "base_name": "Knife", "raw_description": "Knife",
			"deadly_distance": 1, "use_distance": 1, "tags": {"deadly_distance": 1},
		},
		31: {
			"id": 31, "base_name": "Berry", "raw_description": "Berry",
			"containable": true, "contain_size": 1.0, "food_value": 4, "tags": {"containable": true},
		},
		100: {
			"id": 100, "base_name": "Basket", "raw_description": "Basket",
			"num_slots": 3, "slot_size": 2.0, "containable": true, "tags": {},
		},
		418: {
			"id": 418, "base_name": "Wolf", "raw_description": "Wolf",
			"permanent": true, "deadly_distance": 1, "tags": {"permanent": true},
		},
		900: {
			"id": 900, "base_name": "Stone Wall", "raw_description": "Stone Wall",
			"permanent": true, "blocks_walking": true, "wall_layer": true,
			"tags": {"permanent": true, "blocks_walking": true, "wall_layer": true},
		},
		3991: {
			"id": 3991, "base_name": "Dog Stick", "raw_description": "Dog Stick",
			"deadly_distance": 0, "use_distance": 10, "tags": {"use_distance": 10},
		},
	}
	loader.transitions = [
		[152, 418, 151, 419],
	]

	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	wv.local_entity_id = 1
	for gy: int in range(-4, 5):
		for gx: int in range(-4, 7):
			wv.apply_tile_delta({"x": gx, "y": gy, "object_id": 0, "contained_ids": [], "floor_id": 0})

	var ws: MockWS = MockWS.new()
	var m: OneLifeMain = OneLifeMain.new()
	m.asset_loader = loader
	m.world_view = wv
	m.ws_client = ws
	m._force_input_ready = true
	m._was_in_game = true
	return {"main": m, "wv": wv, "ws": ws, "loader": loader}


func _set_entities(wv: WorldView, local_pos: Vector2i, held_id: int, others: Array = []) -> void:
	var ents: Array = [{
		"entity_id": 1, "x": float(local_pos.x), "y": float(local_pos.y), "facing": 1,
		"age": 20.0, "held_object_id": held_id, "held_contained_ids": [], "mounted_object_id": 0,
		"clothing_ids": [], "name": "Hero",
	}]
	for o: Variant in others:
		ents.append(o)
	wv.apply_entity_delta({"entities": ents, "removed_ids": []})


func _init() -> void:
	_test_task_a_bow_range_capped_at_3()
	_test_task_b_no_remote_pickup_or_interact()
	_test_task_b_blocked_or_cancelled_walk_clears_pending()
	if _failures.is_empty():
		print("BOW_RANGE_AND_NO_REMOTE_INTERACT_OK")
		quit(0)
	else:
		for f: String in _failures:
			print("FAIL: " + f)
		quit(1)


func _test_task_a_bow_range_capped_at_3() -> void:
	var env: Dictionary = _make_env()
	var m: OneLifeMain = env["main"]
	var wv: WorldView = env["wv"]
	var ws: MockWS = env["ws"]
	var loader: AssetBundleLoader = env["loader"]

	_assert(MainItemHelpers.get_deadly_distance(loader.resolve_object(152)) == 3, "A1: bow deadly_distance must be 3")
	_assert(MainItemHelpers.get_deadly_distance(loader.resolve_object(999)) == 3, "A2: overranged bow deadly_distance must cap at 3")
	_assert(MainItemHelpers.get_entity_trigger_distance(loader.resolve_object(152)) == 3, "A3: bow entity trigger distance must be 3")
	_assert(MainItemHelpers.get_entity_trigger_distance(loader.resolve_object(999)) == 3, "A4: overranged bow trigger distance must cap at 3")
	_assert(MainItemHelpers.get_entity_trigger_distance(loader.resolve_object(31)) == 1, "A5: non-weapon entity trigger distance must be 1")
	_assert(MainItemHelpers.get_max_interact_distance(loader, 152, 418, true) == 3, "A6: bow use max_interact_distance must cap at 3 (not 5)")
	_assert(MainItemHelpers.get_max_interact_distance(loader, 3991, 418, true) == 1, "A7: non-weapon high use_distance must cap at 1")
	_assert(MainItemHelpers.get_max_interact_distance(loader, 0, 31, false) == 1, "A8: pickup max_interact_distance must be 1")

	# Shooting enemy at dist=3 succeeds immediately; dist=4 walks instead
	_set_entities(wv, Vector2i(0, 0), 152, [{"entity_id": 2, "x": 3.0, "y": 3.0, "age": 20.0, "name": "Enemy"}])
	ws.sent_actions.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(3, 3))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "use", "A9: bow at diagonal dist=3 must shoot immediately")

	_set_entities(wv, Vector2i(0, 0), 152, [{"entity_id": 2, "x": 4.0, "y": 0.0, "age": 20.0, "name": "Enemy"}])
	m._clear_click_path()
	m._has_predicted_tile = false
	m._in_flight_steps.clear()
	m._move_cooldown_sec = 0.0
	ws.sent_actions.clear()
	ws.sent_moves.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(4, 0))
	_assert(ws.sent_actions.is_empty() and not ws.sent_moves.is_empty(), "A10: bow at dist=4 must walk first, not shoot remotely")

	# Shooting wolf (ground object) at dist=4 must NOT fire immediately; fires at dist=3
	wv.apply_tile_delta({"x": 4, "y": 0, "object_id": 418, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 152, [])
	m._clear_click_path()
	m._has_predicted_tile = false
	m._in_flight_steps.clear()
	m._move_cooldown_sec = 0.0
	ws.sent_actions.clear()
	ws.sent_moves.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(4, 0))
	_assert(ws.sent_actions.is_empty() and not ws.sent_moves.is_empty(), "A11: bow clicking wolf at dist=4 must walk closer")

	# F-key with bow must NOT target entity at dist=4
	m._last_move_dir = Vector2i(1, 0)
	_set_entities(wv, Vector2i(0, 0), 152, [{"entity_id": 2, "x": 4.0, "y": 0.0, "age": 20.0, "name": "FarEnemy"}])
	wv.apply_tile_delta({"x": 4, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	var f_far: Vector2i = MainItemHelpers.find_f_key_target(m, Vector2i(0, 0), {"facing": 1}, loader.resolve_object(152))
	_assert(f_far == Vector2i(0, 0), "A12: F-key with bow must not target dist=4")

	m.free()
	wv.free()
	ws.free()


func _test_task_b_no_remote_pickup_or_interact() -> void:
	var env: Dictionary = _make_env()
	var m: OneLifeMain = env["main"]
	var wv: WorldView = env["wv"]
	var ws: MockWS = env["ws"]

	# 1. Left-clicking berry at dist=2 must walk, NOT send pickup immediately
	wv.apply_tile_delta({"x": 2, "y": 0, "object_id": 31, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 0, [])
	ws.sent_actions.clear()
	ws.sent_moves.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(2, 0))
	_assert(ws.sent_actions.is_empty() and not ws.sent_moves.is_empty(), "B1: dist=2 berry click must walk, not pickup remotely")
	_assert(str(m._pending_use.get("action", "")) == "pickup", "B2: dist=2 berry click must queue pending pickup")

	# 2. Predicted position reaches (1, 0), but authoritative tile is still (0, 0) -> MUST NOT fire!
	m._predicted_tile = Vector2i(1, 0)
	m._has_predicted_tile = true
	m._in_flight_steps = [Vector2i(1, 0)]
	var fired_pred: bool = MainClickActions.try_execute_pending_use(m)
	_assert(not fired_pred and ws.sent_actions.is_empty(), "B3: pending pickup must NOT fire on predicted tile before authoritative arrival")

	# 3. Clicking dist=2 while passing predicted cur_tile=(1, 0) when auth=(0, 0) must NOT fire!
	MainClickActions.handle_left_click(m, Vector2i(1, 0), Vector2i(2, 0))
	_assert(ws.sent_actions.is_empty(), "B4: click using predicted cur_tile must NOT fire when auth dist=2")

	# 4. Once authoritative position reaches (1, 0), pending pickup fires
	_set_entities(wv, Vector2i(1, 0), 0, [])
	m._in_flight_steps.clear()
	var fired_auth: bool = MainClickActions.try_execute_pending_use(m)
	_assert(fired_auth and ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "pickup", "B5: pending pickup must fire once auth tile reaches dist=1")

	# 5. Right-click container put at dist=2 must walk first and only fire when auth tile reaches dist=1
	wv.apply_tile_delta({"x": 2, "y": 0, "object_id": 100, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 31, [])
	m._clear_click_path()
	m._has_predicted_tile = false
	m._in_flight_steps.clear()
	m._move_cooldown_sec = 0.0
	ws.sent_actions.clear()
	ws.sent_moves.clear()
	MainClickActions.handle_right_click(m, Vector2i(0, 0), Vector2i(2, 0))
	_assert(ws.sent_actions.is_empty() and str(m._pending_use.get("kind", "")) == "right_click", "B6: dist=2 container right-click must walk first")
	m._predicted_tile = Vector2i(1, 0)
	m._has_predicted_tile = true
	m._in_flight_steps = [Vector2i(1, 0)]
	_assert(not MainClickActions.try_execute_pending_use(m) and ws.sent_actions.is_empty(), "B7: container put must NOT fire before auth arrival")
	_set_entities(wv, Vector2i(1, 0), 31, [])
	m._in_flight_steps.clear()
	_assert(MainClickActions.try_execute_pending_use(m) and ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "put", "B8: container put fires at auth dist=1")

	m.free()
	wv.free()
	ws.free()


func _test_task_b_blocked_or_cancelled_walk_clears_pending() -> void:
	var env: Dictionary = _make_env()
	var m: OneLifeMain = env["main"]
	var wv: WorldView = env["wv"]
	var ws: MockWS = env["ws"]

	# 1. Completely walled-in berry at (2, 0) -> after walk finishes out of range, _pending_use clears
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 900, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 2, "y": 0, "object_id": 31, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 0, [])
	m._pending_use = {"tile": Vector2i(2, 0), "oid": 31, "action": "pickup", "kind": "left_click"}
	m._click_path_queue.clear()
	m._in_flight_steps.clear()
	m._move_cooldown_sec = 0.0
	ws.sent_actions.clear()
	var ran_blocked: bool = MainClickActions.try_execute_pending_use(m)
	_assert(not ran_blocked and m._pending_use.is_empty() and ws.sent_actions.is_empty(), "B9: exhausted/blocked walk out of range must clear _pending_use")

	# 2. Cancelling walk mid-way via _clear_click_path cancels pending pickup
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(2, 0))
	_assert(not m._pending_use.is_empty(), "B10: distant click sets pending pickup")
	m._clear_click_path()
	_set_entities(wv, Vector2i(2, 0), 0, [])
	_assert(m._pending_use.is_empty() and not MainClickActions.try_execute_pending_use(m) and ws.sent_actions.is_empty(), "B11: cancelled walk must never trigger pending action")

	m.free()
	wv.free()
	ws.free()
