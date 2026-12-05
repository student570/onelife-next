extends SceneTree
## Wave 5 client gameplay, recipe display, and HUD status regression test suite (7 fixes).

var _failures: Array[String] = []
var _done: bool = false


class MockWS:
	extends WSClient

	var sent_actions: Array[Dictionary] = []
	var sent_moves: Array[Vector2i] = []

	func is_connected_ready() -> bool:
		return true

	func send_move(target_x: int, target_y: int) -> bool:
		sent_moves.append(Vector2i(target_x, target_y))
		return true

	func send_tile_action(action: String, x: int, y: int, slot_index: int = -1) -> bool:
		sent_actions.append({"action": action, "x": x, "y": y, "slot_index": slot_index})
		return true


func _process(_delta: float) -> bool:
	if _done:
		return false
	_done = true
	call_deferred("_run_all")
	return false


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("ASSERT FAILED: " + msg)


func _run_all() -> void:
	_test_fix1_deadly_weapon_left_click_and_f_key()
	_test_fix2_distant_right_click_container_and_mount()
	_test_fix3_stale_entity_pending_use_cleared_when_target_leaves()
	_test_fix4_recipe_actor_minus2_not_auto_evolve()
	_test_fix5_disappeared_ground_item_clears_click_path()
	_test_fix6_food_left_click_adult_with_object_vs_baby()
	_test_fix7_hud_multi_crisis_and_temp_threshold_sync()
	if _failures.is_empty():
		print("WAVE5_CLIENT_GAMEPLAY_FIXES_OK")
		quit(0)
	else:
		for msg: String in _failures:
			printerr("FAIL: " + msg)
		quit(1)


func _make_env() -> Dictionary:
	OS.set_environment("ONELIFE_ASSETS_DIR", "none")
	var m: OneLifeMain = OneLifeMain.new()
	root.add_child(m)
	var ws: MockWS = MockWS.new()
	m.add_child(ws)
	m.ws_client = ws
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		100: {"id": 100, "base_name": "Sharp Stone", "tags": {"permanent": false}},
		152: {"id": 152, "base_name": "Bow and Arrow", "deadly_distance": 3, "use_distance": 3, "tags": {}},
		200: {"id": 200, "base_name": "Wild Gooseberry", "food_value": 5, "tags": {}},
		210: {"id": 210, "base_name": "Clay Bowl", "num_slots": 0, "tags": {}},
		211: {"id": 211, "base_name": "Bowl of Gooseberries", "food_value": 8, "tags": {}},
		400: {"id": 400, "base_name": "Sterile Bandage", "tags": {}},
		500: {"id": 500, "base_name": "Horse", "tags": {"rideable": true}},
		560: {"id": 560, "base_name": "Knife", "deadly_distance": 1, "use_distance": 1, "tags": {}},
		600: {"id": 600, "base_name": "Basket", "num_slots": 4, "slot_size": 1.0, "tags": {"containable": true, "contain_size": 1.0}},
		2407: {"id": 2407, "base_name": "Snowball", "deadly_distance": 3, "use_distance": 3, "tags": {}},
	}
	loader.transitions = [
		[200, 210, 0, 211],
	]
	loader._build_search_and_recipe_indices()
	m.asset_loader = loader
	m.world_view.asset_loader = loader
	m.world_view.local_entity_id = 1
	m._move_cooldown_sec = 0.0
	m._in_flight_steps.clear()
	m._has_predicted_tile = false
	return {"main": m, "ws": ws, "wv": m.world_view, "loader": loader}


func _set_entities(
	wv: WorldView,
	local_pos: Vector2i,
	held_oid: int,
	held_cont: Array = [],
	mounted_oid: int = 0,
	others: Array = []
) -> void:
	var ents: Array = [{
		"entity_id": 1,
		"x": float(local_pos.x),
		"y": float(local_pos.y),
		"facing": 1,
		"held_object_id": held_oid,
		"held_contained_ids": held_cont,
		"mounted_object_id": mounted_oid,
		"held_player_id": 0,
		"age": 20.0,
		"name": "Local",
	}]
	for o: Variant in others:
		ents.append(o)
	wv.apply_entity_delta({"entities": ents})


func _has_label_text(node: Node, target: String) -> bool:
	if node is Label:
		var lbl: Label = node
		if lbl.text == target:
			return true
	for ch: Node in node.get_children():
		if _has_label_text(ch, target):
			return true
	return false


func _test_fix1_deadly_weapon_left_click_and_f_key() -> void:
	var env: Dictionary = _make_env()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]
	var wv: WorldView = env["wv"]
	var loader: AssetBundleLoader = env["loader"]

	# 1a. Bow (deadly_distance=3) left-click on player 3 tiles away on empty ground triggers immediate "use"
	wv.apply_tile_delta({"x": 3, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 152, [], 0, [{"entity_id": 2, "x": 3.0, "y": 0.0, "age": 20.0, "name": "Enemy"}])
	ws.sent_actions.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(3, 0))
	_assert(
		ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "use" and int(ws.sent_actions[0]["x"]) == 3,
		"Fix1: bow (deadly_distance=3) must shoot player at dist=3 immediately"
	)

	# 1b. Distant bow click at dist=5 sets entity_left_click pending_use and fires at dist=3
	wv.apply_tile_delta({"x": 5, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 152, [], 0, [{"entity_id": 2, "x": 5.0, "y": 0.0, "age": 20.0, "name": "Enemy"}])
	ws.sent_actions.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(5, 0))
	_assert(
		str(m._pending_use.get("kind", "")) == "entity_left_click" and str(m._pending_use.get("action", "")) == "use",
		"Fix1: distant bow click must record pending entity_left_click use"
	)
	_set_entities(wv, Vector2i(2, 0), 152, [], 0, [{"entity_id": 2, "x": 5.0, "y": 0.0, "age": 20.0, "name": "Enemy"}])
	m._has_predicted_tile = false
	var fired: bool = MainClickActions.try_execute_pending_use(m)
	_assert(fired and ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "use", "Fix1: bow pending_use must fire at dist=3")

	# 1c. Knife (deadly_distance=1) left-click on adjacent player on empty ground triggers "use"
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 560, [], 0, [{"entity_id": 3, "x": 1.0, "y": 0.0, "age": 20.0, "name": "Target"}])
	ws.sent_actions.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "use", "Fix1: knife must attack adjacent player on empty ground")

	# 1d. Snowball excluded from deadly weapon auto-attack
	_assert(not MainItemHelpers.is_deadly_weapon(loader.resolve_object(2407)), "Fix1: snowball must be excluded from deadly weapons")
	_set_entities(wv, Vector2i(0, 0), 2407, [], 0, [{"entity_id": 3, "x": 3.0, "y": 0.0, "age": 20.0, "name": "Target"}])
	ws.sent_actions.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(3, 0))
	_assert(ws.sent_actions.is_empty(), "Fix1: snowball must not trigger deadly entity attack")

	# 1e. F-key targeting finds player on empty ground for knife, bow, and bandage
	m._last_move_dir = Vector2i(1, 0)
	_set_entities(wv, Vector2i(0, 0), 560, [], 0, [{"entity_id": 4, "x": 0.0, "y": 1.0, "age": 20.0, "name": "SideTarget"}])
	var f_knife: Vector2i = MainItemHelpers.find_f_key_target(m, Vector2i(0, 0), {"facing": 1}, loader.resolve_object(560))
	_assert(f_knife == Vector2i(0, 1), "Fix1: F-key with knife must target adjacent player over empty ground")
	_set_entities(wv, Vector2i(0, 0), 152, [], 0, [{"entity_id": 4, "x": 3.0, "y": 0.0, "age": 20.0, "name": "FarTarget"}])
	var f_bow: Vector2i = MainItemHelpers.find_f_key_target(m, Vector2i(0, 0), {"facing": 1}, loader.resolve_object(152))
	_assert(f_bow == Vector2i(3, 0), "Fix1: F-key with bow must target player at dist=3")
	_set_entities(wv, Vector2i(0, 0), 400, [], 0, [{"entity_id": 4, "x": -1.0, "y": 0.0, "age": 20.0, "name": "Wounded"}])
	var f_heal: Vector2i = MainItemHelpers.find_f_key_target(m, Vector2i(0, 0), {"facing": 1}, loader.resolve_object(400))
	_assert(f_heal == Vector2i(-1, 0), "Fix1: F-key with bandage must target nearby player")

	m.free()


func _test_fix2_distant_right_click_container_and_mount() -> void:
	var env: Dictionary = _make_env()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]
	var wv: WorldView = env["wv"]

	# 2a. Holding non-empty basket, distant right-click on empty ground must wait until dist <= 1 and send "take" (not "drop")
	wv.apply_tile_delta({"x": 5, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 600, [100], 0, [])
	ws.sent_actions.clear()
	MainClickActions.handle_right_click(m, Vector2i(0, 0), Vector2i(5, 0))
	_assert(str(m._pending_use.get("kind", "")) == "right_click", "Fix2: distant right-click must record pending right_click")
	_set_entities(wv, Vector2i(3, 0), 600, [100], 0, [])
	m._has_predicted_tile = false
	var at_dist2: bool = MainClickActions.try_execute_pending_use(m)
	_assert(not at_dist2 and ws.sent_actions.is_empty(), "Fix2: non-empty container right-click on empty ground must NOT fire at dist=2")
	_set_entities(wv, Vector2i(4, 0), 600, [100], 0, [])
	var at_dist1: bool = MainClickActions.try_execute_pending_use(m)
	_assert(at_dist1 and ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "take", "Fix2: at dist=1 must execute take, not drop")

	# 2b. Mounted with empty hands, distant right-click on empty ground must wait until dist <= 1 and send "dismount"
	_set_entities(wv, Vector2i(0, 0), 0, [], 500, [])
	ws.sent_actions.clear()
	MainClickActions.handle_right_click(m, Vector2i(0, 0), Vector2i(5, 0))
	_set_entities(wv, Vector2i(3, 0), 0, [], 500, [])
	m._has_predicted_tile = false
	var m_dist2: bool = MainClickActions.try_execute_pending_use(m)
	_assert(not m_dist2 and ws.sent_actions.is_empty(), "Fix2: mounted right-click on empty ground must NOT stall at dist=2")
	_set_entities(wv, Vector2i(4, 0), 0, [], 500, [])
	var m_dist1: bool = MainClickActions.try_execute_pending_use(m)
	_assert(m_dist1 and ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "dismount", "Fix2: mounted at dist=1 must execute dismount")

	m.free()


func _test_fix3_stale_entity_pending_use_cleared_when_target_leaves() -> void:
	var env: Dictionary = _make_env()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]
	var wv: WorldView = env["wv"]

	wv.apply_tile_delta({"x": 5, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 200, [], 0, [{"entity_id": 9, "x": 5.0, "y": 0.0, "age": 20.0, "name": "Runner"}])
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(5, 0))
	_assert(str(m._pending_use.get("kind", "")) == "entity_left_click", "Fix3: precondition pending entity_left_click set")

	# Player finishes walking to (4,0), click path is empty, but target walked away to (10,0)
	m._click_path_queue.clear()
	m._in_flight_steps.clear()
	_set_entities(wv, Vector2i(4, 0), 200, [], 0, [{"entity_id": 9, "x": 10.0, "y": 0.0, "age": 20.0, "name": "Runner"}])
	m._has_predicted_tile = false
	ws.sent_actions.clear()
	var ran: bool = MainClickActions.try_execute_pending_use(m)
	_assert(not ran and m._pending_use.is_empty() and ws.sent_actions.is_empty(), "Fix3: exhausted path with distant target must clear _pending_use")

	m.free()


func _test_fix4_recipe_actor_minus2_not_auto_evolve() -> void:
	_assert(RecipePanel.format_special_slot_id(-1, "actor") == "等待衰减", "Fix4: actor -1 must remain 等待衰减")
	_assert(RecipePanel.format_special_slot_id(-2, "actor") == "任意手持/交互", "Fix4: actor -2 must be 任意手持/交互")
	_assert(RecipePanel.format_special_slot_id(-2, "") == "任意手持/交互", "Fix4: fallback -2 must be 任意手持/交互")

	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		60: {"id": 60, "base_name": "Rabbit Hole"},
		61: {"id": 61, "base_name": "Rabbit"},
		62: {"id": 62, "base_name": "Old Rabbit"},
	}
	loader.transitions = [
		[-1, 60, 0, 61],
		[-2, 60, 0, 61],
	]
	loader._build_search_and_recipe_indices()
	var structured: Dictionary = loader.get_structured_recipes(61)
	var craft_rows: Array = structured.get("craft", [])
	_assert(craft_rows.size() == 2, "Fix4: expected 2 craft rows for #61")
	if craft_rows.size() == 2:
		var c0: Dictionary = craft_rows[0]
		var c1: Dictionary = craft_rows[1]
		_assert(int(c0.get("actor", 0)) == -2 and int(c1.get("actor", 0)) == -1, "Fix4: actor=-2 must sort in active craft before actor=-1 decay")

	var panel: RecipePanel = RecipePanel.new()
	panel.asset_loader = loader
	root.add_child(panel)
	panel.set_panel_visible(true)
	panel.select_object(61)
	panel.set_active_tab(RecipePanel.TAB_CRAFT)
	var found_any_card: bool = false
	for ch: Node in panel._recipe_rows_box.get_children():
		_assert(not _has_label_text(ch, "[自动演化]"), "Fix4: card must NOT display [自动演化]")
		if _has_label_text(ch, "任意手持/交互"):
			found_any_card = true
			_assert(_has_label_text(ch, "+"), "Fix4: actor=-2 card must retain '+' separator with target")
	_assert(found_any_card, "Fix4: expected actor=-2 card with 任意手持/交互 label")
	panel.free()


func _test_fix5_disappeared_ground_item_clears_click_path() -> void:
	var env: Dictionary = _make_env()
	var m: OneLifeMain = env["main"]
	var wv: WorldView = env["wv"]

	wv.apply_tile_delta({"x": 5, "y": 0, "object_id": 100, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 0, [], 0, [])
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(5, 0))
	_assert(not m._click_path_queue.is_empty() and not m._pending_use.is_empty(), "Fix5: precondition click path and pending_use populated")

	# Another player picks up the ground item at (5,0)
	wv.apply_tile_delta({"x": 5, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	var ran: bool = MainClickActions.try_execute_pending_use(m)
	_assert(not ran and m._pending_use.is_empty() and m._click_path_queue.is_empty(), "Fix5: disappeared ground item must clear remaining click path queue")

	m.free()


func _test_fix6_food_left_click_adult_with_object_vs_baby() -> void:
	var env: Dictionary = _make_env()
	var m: OneLifeMain = env["main"]
	var ws: MockWS = env["ws"]
	var wv: WorldView = env["wv"]

	# 6a. Adult + Clay Bowl (has transition with Gooseberry #200) -> prefer object "use" over "feed"
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 210, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 200, [], 0, [{"entity_id": 20, "x": 1.0, "y": 0.0, "age": 25.0, "name": "Adult"}])
	ws.sent_actions.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "use", "Fix6: food on adult+transition object must prefer use over feed")

	# 6b. Adult + Basket container (num_slots > 0) -> prefer object "use" over "feed"
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 600, "contained_ids": [], "floor_id": 0})
	ws.sent_actions.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "use", "Fix6: food on adult+container must prefer use over feed")

	# 6c. Baby (age < 3.0) + Basket container -> still prioritize "feed"
	_set_entities(wv, Vector2i(0, 0), 200, [], 0, [{"entity_id": 21, "x": 1.0, "y": 0.0, "age": 1.5, "name": "Baby"}])
	ws.sent_actions.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "feed", "Fix6: food on baby+container must still prefer feed")

	# 6d. Adult on empty ground -> still "feed"
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	_set_entities(wv, Vector2i(0, 0), 200, [], 0, [{"entity_id": 20, "x": 1.0, "y": 0.0, "age": 25.0, "name": "Adult"}])
	ws.sent_actions.clear()
	MainClickActions.handle_left_click(m, Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "feed", "Fix6: food on adult on empty ground must still feed")

	m.free()


func _test_fix7_hud_multi_crisis_and_temp_threshold_sync() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 1, "role": "player", "lineage_eve_id": 1})

	# 7a. Simultaneous dying + bleeding + fever joined with " | " without masking
	hud.update_stats({"food": 0, "max_food": 20, "temperature": 0.5, "age": 20.0, "dying": true, "bleeding": true, "fever": true})
	var txt: String = hud._curse_lbl.text
	_assert(txt.contains("濒死") and txt.contains("流血") and txt.contains("发烧") and txt.contains(" | "), "Fix7: multi-crisis must join dying, bleeding, and fever with ' | ', got: " + txt)
	var crises: PackedStringArray = hud.status_vignette.get_active_crises()
	_assert(crises.has("dying") and crises.has("bleeding") and crises.has("fever"), "Fix7: StatusVignette active crises must track all simultaneous states")

	# 7b. Temperature stage thresholds aligned with StatusVignette (< 0.25 cold / > 0.75 hot)
	_assert(HudStatsBinder.temp_stage_label(0.24) == "极冷", "Fix7: 0.24 must be 极冷 (< 0.25)")
	_assert(HudStatsBinder.temp_stage_label(0.25) == "偏冷", "Fix7: 0.25 must be 偏冷")
	_assert(HudStatsBinder.temp_stage_label(0.75) == "偏热", "Fix7: 0.75 must be 偏热")
	_assert(HudStatsBinder.temp_stage_label(0.76) == "过热", "Fix7: 0.76 must be 过热 (> 0.75)")
	hud.update_stats({"food": 15, "max_food": 20, "temperature": 0.24, "age": 20.0, "dying": false, "bleeding": false, "fever": false})
	_assert(hud._temp_lbl.text.contains("极冷") and hud.status_vignette.get_crisis_kind() == "cold", "Fix7: 0.24 must align HUD 极冷 with vignette cold")
	hud.update_stats({"food": 15, "max_food": 20, "temperature": 0.76, "age": 20.0, "dying": false, "bleeding": false, "fever": false})
	_assert(hud._temp_lbl.text.contains("过热") and hud.status_vignette.get_crisis_kind() == "hot", "Fix7: 0.76 must align HUD 过热 with vignette hot")

	hud.free()
