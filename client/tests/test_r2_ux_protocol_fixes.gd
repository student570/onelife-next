extends SceneTree
## Headless verification test covering Round-2 UX, control feel, protocol, and UI fixes (R2-1 to R2-7).

const HelperScript = preload("res://tests/r2_ux_protocol_test_helper.gd")

var _failures: Array[String] = []
var _done: bool = false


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
	m._force_input_ready = true
	m._on_login_requested("ws://127.0.0.1:8765", "alice", "r2_secret")
	ws.set("mock_state", WSClient.State.READY)
	m._on_welcome_received({"player_entity_id": 10, "role": "player", "birth_x": 0, "birth_y": 0})
	var sent_actions: Array[Dictionary] = ws.get("sent_actions")

	# --- R2-1: Clothing 6-slot order & clothing_contained ---
	_assert(
		EquipmentBar.CLOTHING_SLOT_NAMES == ["头", "身", "腿", "左鞋", "右鞋", "背"],
		"R2-1: CLOTHING_SLOT_NAMES must align with server (h, t, b, s, s2, p)"
	)
	HelperScript.set_entity(
		wv,
		Vector2i(0, 0),
		0,
		[0, 300, 0, 0, 310, 350],
		0,
		[],
		[],
		{"clothing_contained": [[], [], [], [], [], [101, 102]]}
	)
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	_assert(m.hud.equipment_bar.get_clothing_id(3) == 0, "R2-1: left shoe slot 3 must be empty (0)")
	_assert(m.hud.equipment_bar.get_clothing_id(4) == 310, "R2-1: right shoe slot 4 must be 310")
	_assert(m.hud.equipment_bar.get_clothing_id(5) == 350, "R2-1: backpack slot 5 must be 350")
	_assert(m.hud.equipment_bar.get_clothing_contained_count(5) == 2, "R2-1: backpack slot 5 must track 2 contained items")
	_assert(m.hud.equipment_bar._cloth_labels[5].text == "背(2)", "R2-1: backpack slot label must display item count")
	_assert(m.hud.equipment_bar._cloth_panels[5].tooltip_text.contains("内含(2)"), "R2-1: backpack tooltip must show contained items")
	sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(4, MOUSE_BUTTON_LEFT)
	_assert(
		sent_actions.size() == 1
		and str(sent_actions[0]["action"]) == "unwear"
		and int(sent_actions[0]["slot_index"]) == 4,
		"R2-1: clicking slot 4 must unwear exact slot_index 4"
	)

	# --- R2-2: put_worn / take_worn on worn container + held container take ---
	wv.apply_tile_delta({"x": 0, "y": 0, "object_id": 600, "contained_ids": [101], "floor_id": 0})
	sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(5, MOUSE_BUTTON_RIGHT)
	_assert(
		sent_actions.size() == 1
		and str(sent_actions[0]["action"]) == "take_worn"
		and int(sent_actions[0]["slot_index"]) == 5,
		"R2-2: right-click worn backpack empty-handed must send take_worn"
	)
	HelperScript.set_entity(wv, Vector2i(0, 0), 101, [0, 300, 0, 0, 0, 350], 0)
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(5, MOUSE_BUTTON_RIGHT)
	_assert(
		sent_actions.size() == 1
		and str(sent_actions[0]["action"]) == "put_worn"
		and int(sent_actions[0]["slot_index"]) == 5,
		"R2-2: right-click worn backpack holding item must send put_worn"
	)
	sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(5, MOUSE_BUTTON_LEFT)
	_assert(
		sent_actions.size() == 1
		and str(sent_actions[0]["action"]) == "put_worn"
		and int(sent_actions[0]["slot_index"]) == 5,
		"R2-2: left-click worn backpack holding non-clothing must send put_worn"
	)
	HelperScript.set_entity(wv, Vector2i(0, 0), 600, [], 0, [101, 102])
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	sent_actions.clear()
	m.hud.equipment_bar.click_contained_slot(1, MOUSE_BUTTON_LEFT)
	_assert(
		sent_actions.size() == 1
		and str(sent_actions[0]["action"]) == "take"
		and int(sent_actions[0]["slot_index"]) == 1,
		"R2-2: clicking held container sub-slot must send take with slot_index"
	)

	# --- R2-3: Fever in PlayerStatsUpdate & EntityDelta + StatusVignette ---
	m._on_stats_received({"food": 15, "max_food": 20, "temperature": 0.5, "age": 20.0, "fever": true})
	_assert(m.hud._is_fever == true, "R2-3: stats fever=true must set hud._is_fever")
	_assert(m.hud._curse_lbl.text.contains("发烧"), "R2-3: HUD condition label must show fever warning")
	_assert(m.hud.status_vignette.is_crisis_active() and m.hud.status_vignette.get_crisis_kind() == "fever", "R2-3: vignette must activate fever glow")
	m._on_stats_received({"food": 15, "max_food": 20, "temperature": 0.5, "age": 20.0, "fever": false})
	_assert(not m.hud._is_fever and m.hud.status_vignette.get_crisis_kind() == "normal", "R2-3: stats fever=false must clear fever")
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [], 0, [], [], {"fever": true})
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	_assert(m.hud._is_fever and m.hud.status_vignette.get_crisis_kind() == "fever", "R2-3: EntityDelta fever=true must trigger HUD & vignette")
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [], 0, [], [], {"fever": false})
	m.hud.set_local_entity_info(wv.get_local_entity_data())

	# --- R2-4: _is_healing_item alignment & HUD bleeding text ---
	_assert(m._is_healing_item(m.asset_loader.resolve_object(1378)), "R2-4: whitelist ID 1378 must be healing item")
	_assert(m._is_healing_item(m.asset_loader.resolve_object(1389)), "R2-4: whitelist ID 1389 must be healing item")
	_assert(m._is_healing_item(m.asset_loader.resolve_object(400)), "R2-4: Sterile Bandage must be healing item")
	_assert(m._is_healing_item(m.asset_loader.resolve_object(404)), "R2-4: Sterile Wool Pad must be healing item")
	_assert(not m._is_healing_item(m.asset_loader.resolve_object(401)), "R2-4: Dirty Bandage must be excluded")
	_assert(not m._is_healing_item(m.asset_loader.resolve_object(402)), "R2-4: Bloody Gauze Pad must be excluded")
	_assert(not m._is_healing_item(m.asset_loader.resolve_object(403)), "R2-4: Needle/Thread/针线 must be excluded")
	m._on_stats_received({"food": 15, "max_food": 20, "temperature": 0.5, "age": 20.0, "bleeding": true})
	_assert(not m.hud._curse_lbl.text.contains("针线") and m.hud._curse_lbl.text.contains("羊毛垫"), "R2-4: bleeding label must not say 针线")
	m._on_stats_received({"food": 15, "max_food": 20, "temperature": 0.5, "age": 20.0, "bleeding": false})

	# --- R2-5: _on_tile_object_moved preserves kind & distant entity left-click ---
	wv.apply_tile_delta({"x": 0, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 5, "y": 0, "object_id": 500, "contained_ids": [], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [], 0)
	m._move_cooldown_sec = 0.0
	m._in_flight_steps.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(5, 0))
	_assert(str(m._pending_use.get("kind", "")) == "right_click", "R2-5: distant right-click must store kind=right_click")
	wv.apply_tile_delta({"x": 5, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 4, "y": 0, "object_id": 500, "contained_ids": [], "floor_id": 0})
	m._on_tile_object_moved(Vector2i(5, 0), Vector2i(4, 0), 500)
	_assert(str(m._pending_use.get("kind", "")) == "right_click", "R2-5: _on_tile_object_moved must preserve kind=right_click")
	sent_actions.clear()
	HelperScript.set_entity(wv, Vector2i(3, 0), 0, [], 0)
	m._has_predicted_tile = false
	var exec_rc: bool = m._try_execute_pending_use()
	_assert(exec_rc and sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "mount", "R2-5: arriving at moved mount must execute mount, not action=right_click")

	# Distant left-click on other player (feed) & baby (pickup) with empty ground
	wv.apply_tile_delta({"x": 6, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 200, [], 0, [], [{"entity_id": 33, "x": 6.0, "y": 0.0, "facing": 1, "age": 20.0, "name": "Bob"}])
	m._move_cooldown_sec = 0.0
	m._in_flight_steps.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(6, 0))
	_assert(
		str(m._pending_use.get("kind", "")) == "entity_left_click"
		and int(m._pending_use.get("target_eid", 0)) == 33
		and str(m._pending_use.get("action", "")) == "feed",
		"R2-5: distant left-click on player holding food must record pending entity feed"
	)
	sent_actions.clear()
	HelperScript.set_entity(wv, Vector2i(5, 0), 200, [], 0, [], [{"entity_id": 33, "x": 6.0, "y": 0.0, "facing": 1, "age": 20.0, "name": "Bob"}])
	m._has_predicted_tile = false
	var exec_feed: bool = m._try_execute_pending_use()
	_assert(exec_feed and sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "feed", "R2-5: approaching player must auto-execute feed")

	HelperScript.set_entity(wv, Vector2i(0, 0), 0, [], 0, [], [{"entity_id": 44, "x": 6.0, "y": 0.0, "facing": 1, "age": 1.0, "carried_by_entity_id": 0, "name": "Baby"}])
	m._handle_left_click(Vector2i(0, 0), Vector2i(6, 0))
	_assert(str(m._pending_use.get("action", "")) == "pickup" and int(m._pending_use.get("target_eid", 0)) == 44, "R2-5: distant left-click on baby empty-handed must record pending pickup")
	sent_actions.clear()
	HelperScript.set_entity(wv, Vector2i(5, 0), 0, [], 0, [], [{"entity_id": 44, "x": 6.0, "y": 0.0, "facing": 1, "age": 1.0, "carried_by_entity_id": 0, "name": "Baby"}])
	m._has_predicted_tile = false
	var exec_baby: bool = m._try_execute_pending_use()
	_assert(exec_baby and sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "pickup", "R2-5: approaching baby must auto-execute pickup")

	# --- R2-6: Diagonal corner-cut block & CLICK_STEP_TIMEOUT_SEC = 0.45 ---
	_assert(absf(OneLifeMain.CLICK_STEP_TIMEOUT_SEC - 0.45) < 0.001, "R2-6: CLICK_STEP_TIMEOUT_SEC must be 0.45")
	wv.apply_tile_delta({"x": 11, "y": 10, "object_id": 150, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 10, "y": 11, "object_id": 150, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 11, "y": 11, "object_id": 0, "contained_ids": [], "floor_id": 0})
	var step_blocked: Vector2i = m._resolve_wasd_step(Vector2i(10, 10), Vector2i(1, 1))
	_assert(step_blocked == Vector2i.ZERO, "R2-6: diagonal corner-cut between two walls must be blocked")
	wv.apply_tile_delta({"x": 11, "y": 10, "object_id": 0, "contained_ids": [], "floor_id": 0})
	var step_ok: Vector2i = m._resolve_wasd_step(Vector2i(10, 10), Vector2i(1, 1))
	_assert(step_ok == Vector2i(1, 1), "R2-6: diagonal step with one open cardinal neighbor must be allowed")

	# --- R2-7: Non-empty basket into cart, floor right-click drop, adjacent floor left-click use ---
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 500, "contained_ids": [], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 600, [], 0, [101, 102])
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "put", "R2-7: right-click cart with non-empty basket must send put")

	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 101, "contained_ids": [], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 700, [], 0)
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "drop", "R2-7: right-click scattered item holding floor must send drop")

	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 700})
	HelperScript.set_entity(wv, Vector2i(0, 0), 701, [], 0)
	sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "use", "R2-7: left-click adjacent floor tile holding tool must send use")

	m.queue_free()
	if _failures.is_empty():
		print("R2_UX_PROTOCOL_FIXES_PART1_OK (7/7)")
		quit(0)
	else:
		for f: String in _failures:
			printerr("FAIL: " + f)
		quit(1)
	return true
