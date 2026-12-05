extends SceneTree
## R7 regression tests:
## 1. R2-P1-2: Melee weapon (deadly_distance=1) walks to dist=1 before attacking instead of whiffing at dist=2.
## 2. R2-P1-3: Left-click empty-handed on parked loaded rideable cart mounts it; right-click still takes cargo.

const HelperScript = preload("res://tests/ux_ui_audit_test_helper.gd")

var _failures: Array[String] = []
var _done: bool = false


func _init() -> void:
	OS.set_environment("ONELIFE_ASSETS_DIR", "none")


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("ASSERT FAILED: " + msg)


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	var ctx: Dictionary = HelperScript.build_test_main(root)
	var m: OneLifeMain = ctx["main"]
	var ws: WSClient = ctx["ws"]
	var wv: WorldView = ctx["wv"]
	var sent_actions: Array[Dictionary] = ws.get("sent_actions")
	var sent_moves: Array[Vector2i] = ws.get("sent_moves")
	m._force_input_ready = true

	# Add melee knife (#560, deadly_distance=1), ranged bow (#152, deadly_distance=5),
	# parked permanent loaded cart (#778, rideable, no bare-hand transition),
	# and a rideable with explicit bare-hand transition (#779) to mock catalog.
	m.asset_loader.base_objects[560] = {
		"id": 560,
		"base_name": "Knife",
		"deadly_distance": 1,
		"tags": {"deadly_distance": 1},
	}
	m.asset_loader.base_objects[152] = {
		"id": 152,
		"base_name": "Bow and Arrow",
		"deadly_distance": 5,
		"tags": {"deadly_distance": 5},
	}
	m.asset_loader.base_objects[778] = {
		"id": 778,
		"base_name": "Horse-Drawn Cart",
		"num_slots": 4,
		"slot_size": 2.0,
		"speed_mult": 1.6,
		"tags": {"rideable": true, "permanent": true},
	}
	m.asset_loader.base_objects[779] = {
		"id": 779,
		"base_name": "Tied Horse",
		"num_slots": 0,
		"speed_mult": 1.6,
		"tags": {"rideable": true, "permanent": true},
	}
	m.asset_loader.transitions.append([0, 779, 0, 778])
	m.asset_loader._build_search_and_recipe_indices()

	ws.set("mock_state", WSClient.State.READY)
	m._on_welcome_received({"player_entity_id": 10, "role": "player", "birth_x": 0, "birth_y": 0})

	# --- 1. Melee weapon trigger distance = 1, ranged = 5 ---
	var knife_def: Dictionary = m.asset_loader.resolve_object(560)
	var bow_def: Dictionary = m.asset_loader.resolve_object(152)
	_assert(MainItemHelpers.get_entity_trigger_distance(knife_def) == 1, "1a: knife deadly_distance=1 must yield trigger_distance=1")
	_assert(MainItemHelpers.get_entity_trigger_distance(bow_def) == 3, "1b: bow deadly_distance=5 must cap trigger_distance at 3")

	# Enemy at (2, 0) (dist=2), player at (0, 0) holding Knife (#560) -> must walk, NOT swing in place
	HelperScript.set_entity(wv, Vector2i(0, 0), 560, [], 0, [], [{"entity_id": 22, "x": 2.0, "y": 0.0, "facing": 1, "age": 20.0, "name": "Target"}])
	for gx: int in range(0, 5):
		wv.apply_tile_delta({"x": gx, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	sent_actions.clear()
	sent_moves.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(2, 0))
	_assert(sent_actions.is_empty(), "1c: knife left-click at dist=2 must NOT swing immediately")
	_assert(not sent_moves.is_empty(), "1d: knife left-click at dist=2 must start walking toward target")
	_assert(str(m._pending_use.get("kind", "")) == "entity_left_click" and int(m._pending_use.get("target_eid", 0)) == 22, "1e: knife at dist=2 must queue pending entity_left_click")

	# Once player reaches (1, 0) (dist=1), try_execute_pending_use must fire attack
	HelperScript.set_entity(wv, Vector2i(1, 0), 560, [], 0, [], [{"entity_id": 22, "x": 2.0, "y": 0.0, "facing": 1, "age": 20.0, "name": "Target"}])
	m._predicted_tile = Vector2i(1, 0)
	m._has_predicted_tile = true
	var fired: bool = m._try_execute_pending_use()
	_assert(fired and sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "use" and int(sent_actions[0]["x"]) == 2, "1f: knife must attack once within dist=1")

	# R3-P1-1: Enemy at (2, 0) standing ON a ground object (oid=292) must NOT hijack melee dist=2 into ground use
	wv.apply_tile_delta({"x": 2, "y": 0, "object_id": 292, "contained_ids": [], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 560, [], 0, [], [{"entity_id": 22, "x": 2.0, "y": 0.0, "facing": 1, "age": 20.0, "name": "Target"}])
	m._clear_click_path()
	m._has_predicted_tile = false
	m._move_cooldown_sec = 0.0
	sent_actions.clear()
	sent_moves.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(2, 0))
	_assert(sent_actions.is_empty(), "1h: melee left-click at dist=2 on enemy standing on ground object must NOT fire ground use")
	_assert(not sent_moves.is_empty(), "1i: melee left-click at dist=2 on enemy standing on ground object must walk closer")
	_assert(str(m._pending_use.get("kind", "")) == "entity_left_click" and int(m._pending_use.get("target_eid", 0)) == 22, "1j: melee dist=2 over ground object must queue entity_left_click")
	wv.apply_tile_delta({"x": 2, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})

	# Ranged Bow at dist=3 must attack immediately without walking
	HelperScript.set_entity(wv, Vector2i(0, 0), 152, [], 0, [], [{"entity_id": 22, "x": 3.0, "y": 0.0, "facing": 1, "age": 20.0, "name": "Target"}])
	m._clear_click_path()
	m._has_predicted_tile = false
	sent_actions.clear()
	sent_moves.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(3, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "use" and int(sent_actions[0]["x"]) == 3, "1g: bow at dist=3 must attack immediately")

	# --- 2. Loaded parked rideable cart left-click mounts; right-click takes ---
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 778, "contained_ids": [101], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [], 0)
	m._clear_click_path()
	m._has_predicted_tile = false

	# Left-click loaded cart at dist=1 -> mount
	sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "mount" and int(sent_actions[0]["x"]) == 1, "2a: empty-handed left-click on parked loaded cart must send mount")

	# Right-click loaded cart at dist=1 -> still take
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "take", "2b: empty-handed right-click on parked loaded cart must still prioritize take")

	# Left-click loaded cart from dist=4 -> walks up and queues mount
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 4, "y": 0, "object_id": 778, "contained_ids": [101], "floor_id": 0})
	sent_actions.clear()
	sent_moves.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(4, 0))
	_assert(str(m._pending_use.get("action", "")) == "mount" and int(m._pending_use.get("oid", 0)) == 778, "2c: distant left-click on loaded cart must queue pending mount")

	# Left-click rideable WITH explicit bare-hand transition (#779) -> keeps use
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 779, "contained_ids": [], "floor_id": 0})
	m._clear_click_path()
	m._has_predicted_tile = false
	sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "use", "2d: rideable with bare-hand transition must still send use on left-click")

	m.queue_free()
	if _failures.is_empty():
		print("R7_COMBAT_CART_FIXES_OK")
		quit(0)
	else:
		for f: String in _failures:
			printerr("FAIL: " + f)
		quit(1)
	return true
