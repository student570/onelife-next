extends SceneTree
## Headless verification test covering all 13 Round-2 UX, control feel, protocol, and UI fixes.

var _failures: Array[String] = []
var _done: bool = false


class MockWSClient:
	extends WSClient

	var sent_actions: Array[Dictionary] = []
	var sent_chats: Array[String] = []
	var sent_admin_cmds: Array[String] = []
	var sent_moves: Array[Vector2i] = []
	var connect_calls: Array[Dictionary] = []
	var disconnect_reasons: Array[String] = []
	var mock_state: int = WSClient.State.READY

	func get_state() -> WSClient.State:
		return mock_state as WSClient.State

	func is_connected_ready() -> bool:
		return mock_state == WSClient.State.READY

	func connect_to_server(url: String, identifier: String, key: String, data_version: int = 441) -> int:
		connect_calls.append({"url": url, "identifier": identifier, "key": key, "data_version": data_version})
		mock_state = WSClient.State.CONNECTING
		return OK

	func disconnect_from_server(reason: String = "client_exit") -> void:
		disconnect_reasons.append(reason)
		mock_state = WSClient.State.DISCONNECTED
		disconnected.emit(reason)

	func send_move(target_x: int, target_y: int) -> bool:
		sent_moves.append(Vector2i(target_x, target_y))
		return true

	func send_tile_action(action: String, x: int, y: int, slot_index: int = -1) -> bool:
		sent_actions.append({"action": action, "x": x, "y": y, "slot_index": slot_index})
		return true

	func send_say_chat(text: String) -> bool:
		sent_chats.append(text)
		return true

	func send_admin_cmd(raw_command: String) -> bool:
		sent_admin_cmds.append(raw_command)
		return true

	func send_ping() -> bool:
		return true


class SpyAudioManager:
	extends AudioManager

	var sync_call_count: int = 0

	func sync_from_settings() -> void:
		sync_call_count += 1
		super.sync_from_settings()


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("ASSERT FAILED: " + msg)


func _setup_mock_catalog(loader: AssetBundleLoader) -> void:
	loader.loaded = true
	loader.data_version = 441
	loader.base_objects = {
		101: {"id": 101, "base_name": "Sharp Stone", "tags": {"permanent": false, "blocks_walking": false}},
		102: {"id": 102, "base_name": "Flint", "tags": {"permanent": false, "blocks_walking": false}},
		150: {"id": 150, "base_name": "Stone Wall", "tags": {"permanent": true, "blocks_walking": true}},
		200: {"id": 200, "base_name": "Wild Gooseberry", "food_value": 5, "tags": {}},
		300: {"id": 300, "base_name": "Wool Tunic", "clothing": "t", "tags": {}},
		310: {"id": 310, "base_name": "Seal Skin Shoe", "clothing": "s", "tags": {}},
		350: {"id": 350, "base_name": "Backpack", "clothing": "p", "num_slots": 4, "tags": {}},
		400: {"id": 400, "base_name": "Sterile Bandage", "tags": {}},
		401: {"id": 401, "base_name": "Dirty Bandage", "tags": {}},
		402: {"id": 402, "base_name": "Bloody Gauze Pad", "tags": {}},
		403: {"id": 403, "base_name": "Needle and Thread", "raw_description": "针线", "tags": {}},
		404: {"id": 404, "base_name": "Sterile Wool Pad", "tags": {}},
		500: {"id": 500, "base_name": "Horse Drawn Cart", "num_slots": 4, "slot_size": 2.0, "tags": {"rideable": true}},
		600: {"id": 600, "base_name": "Basket", "num_slots": 4, "slot_size": 1.0, "tags": {"containable": true, "contain_size": 1.0}},
		700: {"id": 700, "base_name": "Pine Floor", "floor": true, "tags": {}},
		701: {"id": 701, "base_name": "Steel Shovel", "tags": {}},
		800: {"id": 800, "base_name": "Gravestone", "tags": {"permanent": true, "blocks_walking": true, "death_marker": true}},
		1378: {"id": 1378, "base_name": "Medical Item A", "tags": {}},
		1389: {"id": 1389, "base_name": "Medical Item B", "tags": {}},
	}
	loader.transitions = []
	loader._build_search_and_recipe_indices()


func _build_test_main() -> Dictionary:
	var main_node: OneLifeMain = OneLifeMain.new()
	root.add_child(main_node)

	var old_ws: WSClient = main_node.ws_client
	var mock_ws: MockWSClient = MockWSClient.new()
	main_node.remove_child(old_ws)
	old_ws.queue_free()
	main_node.ws_client = mock_ws
	main_node.add_child(mock_ws)

	_setup_mock_catalog(main_node.asset_loader)
	main_node.hud.asset_loader = main_node.asset_loader
	main_node.hud.recipe_panel.asset_loader = main_node.asset_loader
	main_node.hud.equipment_bar.asset_loader = main_node.asset_loader

	var _e: int = mock_ws.auth_received.connect(main_node._on_auth_received)
	_e = mock_ws.welcome_received.connect(main_node._on_welcome_received)
	_e = mock_ws.chunk_delta_received.connect(main_node._on_chunk_delta)
	_e = mock_ws.entity_delta_received.connect(main_node._on_entity_delta)
	_e = mock_ws.stats_received.connect(main_node._on_stats_received)
	_e = mock_ws.death_received.connect(main_node._on_death_received)
	_e = mock_ws.disconnected.connect(main_node._on_disconnected)

	return {"main": main_node, "ws": mock_ws, "wv": main_node.world_view}


func _set_entity(
	wv: WorldView,
	pos: Vector2i,
	held_oid: int = 0,
	clothing: Array = [],
	mounted: int = 0,
	held_cont: Array = [],
	others: Array = [],
	extra: Dictionary = {}
) -> void:
	var me: Dictionary = {
		"entity_id": 10,
		"x": float(pos.x),
		"y": float(pos.y),
		"facing": 1,
		"age": 20.0,
		"held_object_id": held_oid,
		"held_player_id": 0,
		"held_contained_ids": held_cont,
		"clothing_ids": clothing,
		"mounted_object_id": mounted,
		"name": "Tester",
	}
	for k: Variant in extra.keys():
		me[k] = extra[k]
	var ents: Array = [me]
	for o: Variant in others:
		ents.append(o)
	wv.local_entity_id = 10
	wv.apply_entity_delta({"entities": ents, "removed_entity_ids": []})


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true

	var ctx: Dictionary = _build_test_main()
	var m: OneLifeMain = ctx["main"]
	var ws: MockWSClient = ctx["ws"]
	var wv: WorldView = ctx["wv"]
	m._force_input_ready = true
	m._on_login_requested("ws://127.0.0.1:8765", "alice", "r2_secret")
	ws.mock_state = WSClient.State.READY
	m._on_welcome_received({"player_entity_id": 10, "role": "player", "birth_x": 0, "birth_y": 0})

	# --- R2-1: Clothing 6-slot order & clothing_contained ---
	_assert(
		EquipmentBar.CLOTHING_SLOT_NAMES == ["头", "身", "腿", "左鞋", "右鞋", "背"],
		"R2-1: CLOTHING_SLOT_NAMES must align with server (h, t, b, s, s2, p)"
	)
	_set_entity(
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
	ws.sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(4, MOUSE_BUTTON_LEFT)
	_assert(
		ws.sent_actions.size() == 1
		and str(ws.sent_actions[0]["action"]) == "unwear"
		and int(ws.sent_actions[0]["slot_index"]) == 4,
		"R2-1: clicking slot 4 must unwear exact slot_index 4"
	)

	# --- R2-2: put_worn / take_worn on worn container + held container take ---
	wv.apply_tile_delta({"x": 0, "y": 0, "object_id": 600, "contained_ids": [101], "floor_id": 0})
	ws.sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(5, MOUSE_BUTTON_RIGHT)
	_assert(
		ws.sent_actions.size() == 1
		and str(ws.sent_actions[0]["action"]) == "take_worn"
		and int(ws.sent_actions[0]["slot_index"]) == 5,
		"R2-2: right-click worn backpack empty-handed must send take_worn"
	)
	_set_entity(wv, Vector2i(0, 0), 101, [0, 300, 0, 0, 0, 350], 0)
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	ws.sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(5, MOUSE_BUTTON_RIGHT)
	_assert(
		ws.sent_actions.size() == 1
		and str(ws.sent_actions[0]["action"]) == "put_worn"
		and int(ws.sent_actions[0]["slot_index"]) == 5,
		"R2-2: right-click worn backpack holding item must send put_worn"
	)
	ws.sent_actions.clear()
	m.hud.equipment_bar.click_clothing_slot(5, MOUSE_BUTTON_LEFT)
	_assert(
		ws.sent_actions.size() == 1
		and str(ws.sent_actions[0]["action"]) == "put_worn"
		and int(ws.sent_actions[0]["slot_index"]) == 5,
		"R2-2: left-click worn backpack holding non-clothing must send put_worn"
	)
	_set_entity(wv, Vector2i(0, 0), 600, [], 0, [101, 102])
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	ws.sent_actions.clear()
	m.hud.equipment_bar.click_contained_slot(1, MOUSE_BUTTON_LEFT)
	_assert(
		ws.sent_actions.size() == 1
		and str(ws.sent_actions[0]["action"]) == "take"
		and int(ws.sent_actions[0]["slot_index"]) == 1,
		"R2-2: clicking held container sub-slot must send take with slot_index"
	)

	# --- R2-3: Fever in PlayerStatsUpdate & EntityDelta + StatusVignette ---
	m._on_stats_received({"food": 15, "max_food": 20, "temperature": 0.5, "age": 20.0, "fever": true})
	_assert(m.hud._is_fever == true, "R2-3: stats fever=true must set hud._is_fever")
	_assert(m.hud._curse_lbl.text.contains("发烧"), "R2-3: HUD condition label must show fever warning")
	_assert(m.hud.status_vignette.is_crisis_active() and m.hud.status_vignette.get_crisis_kind() == "fever", "R2-3: vignette must activate fever glow")
	m._on_stats_received({"food": 15, "max_food": 20, "temperature": 0.5, "age": 20.0, "fever": false})
	_assert(not m.hud._is_fever and m.hud.status_vignette.get_crisis_kind() == "normal", "R2-3: stats fever=false must clear fever")
	_set_entity(wv, Vector2i(0, 0), 0, [], 0, [], [], {"fever": true})
	m.hud.set_local_entity_info(wv.get_local_entity_data())
	_assert(m.hud._is_fever and m.hud.status_vignette.get_crisis_kind() == "fever", "R2-3: EntityDelta fever=true must trigger HUD & vignette")
	_set_entity(wv, Vector2i(0, 0), 0, [], 0, [], [], {"fever": false})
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
	_set_entity(wv, Vector2i(0, 0), 0, [], 0)
	m._move_cooldown_sec = 0.0
	m._in_flight_steps.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(5, 0))
	_assert(str(m._pending_use.get("kind", "")) == "right_click", "R2-5: distant right-click must store kind=right_click")
	wv.apply_tile_delta({"x": 5, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 4, "y": 0, "object_id": 500, "contained_ids": [], "floor_id": 0})
	m._on_tile_object_moved(Vector2i(5, 0), Vector2i(4, 0), 500)
	_assert(str(m._pending_use.get("kind", "")) == "right_click", "R2-5: _on_tile_object_moved must preserve kind=right_click")
	ws.sent_actions.clear()
	_set_entity(wv, Vector2i(3, 0), 0, [], 0)
	var exec_rc: bool = m._try_execute_pending_use()
	_assert(exec_rc and ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "mount", "R2-5: arriving at moved mount must execute mount, not action=right_click")

	# Distant left-click on other player (feed) & baby (pickup) with empty ground
	wv.apply_tile_delta({"x": 6, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	_set_entity(wv, Vector2i(0, 0), 200, [], 0, [], [{"entity_id": 33, "x": 6.0, "y": 0.0, "facing": 1, "age": 20.0, "name": "Bob"}])
	m._move_cooldown_sec = 0.0
	m._in_flight_steps.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(6, 0))
	_assert(
		str(m._pending_use.get("kind", "")) == "entity_left_click"
		and int(m._pending_use.get("target_eid", 0)) == 33
		and str(m._pending_use.get("action", "")) == "feed",
		"R2-5: distant left-click on player holding food must record pending entity feed"
	)
	ws.sent_actions.clear()
	_set_entity(wv, Vector2i(5, 0), 200, [], 0, [], [{"entity_id": 33, "x": 6.0, "y": 0.0, "facing": 1, "age": 20.0, "name": "Bob"}])
	var exec_feed: bool = m._try_execute_pending_use()
	_assert(exec_feed and ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "feed", "R2-5: approaching player must auto-execute feed")

	_set_entity(wv, Vector2i(0, 0), 0, [], 0, [], [{"entity_id": 44, "x": 6.0, "y": 0.0, "facing": 1, "age": 1.0, "carried_by_entity_id": 0, "name": "Baby"}])
	m._handle_left_click(Vector2i(0, 0), Vector2i(6, 0))
	_assert(str(m._pending_use.get("action", "")) == "pickup" and int(m._pending_use.get("target_eid", 0)) == 44, "R2-5: distant left-click on baby empty-handed must record pending pickup")
	ws.sent_actions.clear()
	_set_entity(wv, Vector2i(5, 0), 0, [], 0, [], [{"entity_id": 44, "x": 6.0, "y": 0.0, "facing": 1, "age": 1.0, "carried_by_entity_id": 0, "name": "Baby"}])
	var exec_baby: bool = m._try_execute_pending_use()
	_assert(exec_baby and ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "pickup", "R2-5: approaching baby must auto-execute pickup")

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
	_set_entity(wv, Vector2i(0, 0), 600, [], 0, [101, 102])
	ws.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "put", "R2-7: right-click cart with non-empty basket must send put")

	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 101, "contained_ids": [], "floor_id": 0})
	_set_entity(wv, Vector2i(0, 0), 700, [], 0)
	ws.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "drop", "R2-7: right-click scattered item holding floor must send drop")

	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 700})
	_set_entity(wv, Vector2i(0, 0), 701, [], 0)
	ws.sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "use", "R2-7: left-click adjacent floor tile holding tool must send use")

	# --- R2-8: Reconnect & new welcome resets session panels ---
	m.hud.chat_panel.append_chat({"speaker_name": "Bob", "text": "Stale msg", "is_system": false})
	m._on_stats_received({"food": 10, "max_food": 20, "temperature": 0.5, "age": 20.0, "fever": true, "bleeding": true})
	m._on_vog_state({"enabled": true, "center_x": 5, "center_y": 5})
	ws.mock_state = WSClient.State.DISCONNECTED
	m._on_disconnected("network_drop")
	_assert(m.hud.reconnect_modal.is_modal_open(), "R2-8: unexpected disconnect must open reconnect_modal")
	_assert(not m.hud._is_fever and not m.hud._is_bleeding and not m.hud._vog_banner.visible, "R2-8: disconnect must reset HUD fever/bleeding/VoG")
	ws.mock_state = WSClient.State.READY
	m._on_welcome_received({"player_entity_id": 11, "role": "player", "birth_x": 2, "birth_y": 2})
	_assert(not m.hud._is_fever and not m.hud._is_bleeding, "R2-8: new welcome must keep clean session state")

	# --- R2-9: Music paths & single sync_from_settings ---
	var spy_audio: SpyAudioManager = SpyAudioManager.new()
	m.add_child(spy_audio)
	var prev_audio: AudioManager = m.audio_manager
	m.audio_manager = spy_audio
	spy_audio.configure("res://assets", m.asset_loader.sounds, ["audio/music/theme.ogg"])
	_assert(spy_audio.get_music_tracks().size() == 1 and spy_audio.get_music_tracks()[0] == "audio/music/theme.ogg", "R2-9: audio_manager.configure must accept music_paths")
	spy_audio.sync_call_count = 0
	m._apply_settings_to_world_and_audio()
	_assert(spy_audio.sync_call_count == 1, "R2-9: _apply_settings_to_world_and_audio must call sync_from_settings exactly once")
	spy_audio.sync_call_count = 0
	m._apply_settings_to_world_and_audio(false)
	_assert(spy_audio.sync_call_count == 0, "R2-9: startup _apply_settings_to_world_and_audio(false) must skip duplicate sync")
	m.audio_manager = prev_audio
	m.remove_child(spy_audio)
	spy_audio.queue_free()

	# --- R2-10: DeathModal apocalypse label ---
	_assert(str(DeathModal.REASON_LABELS.get("apocalypse", "")) == "末日降临", "R2-10: REASON_LABELS must map apocalypse to 末日降临")
	m.hud.death_modal.show_death({"character_name": "Eve", "age_years": 30, "death_reason": "apocalypse"})
	_assert(m.hud.death_modal.get_summary_text().contains("末日降临"), "R2-10: death summary must render 末日降临")
	m.hud.death_modal.reset()

	# --- R2-11: /disconnect keeps manual disconnect text ---
	ws.mock_state = WSClient.State.READY
	m._on_welcome_received({"player_entity_id": 12, "role": "player", "birth_x": 0, "birth_y": 0})
	m._on_chat_submitted("/disconnect")
	_assert(m.hud._status_label.text == "已手动断开连接", "R2-11: /disconnect must preserve 已手动断开连接 status")
	_assert(m.hud._login_status_lbl.text == "已手动断开连接", "R2-11: /disconnect must preserve 已手动断开连接 login feedback")

	# Re-enter ready state for R2-12 & R2-13
	ws.mock_state = WSClient.State.READY
	m._on_welcome_received({"player_entity_id": 13, "role": "player", "birth_x": 0, "birth_y": 0})

	# --- R2-12: Relaxed mounted right-click dismount ---
	wv.apply_tile_delta({"x": 0, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 2, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	_set_entity(wv, Vector2i(0, 0), 0, [], 500)
	ws.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "dismount" and int(ws.sent_actions[0]["x"]) == 1, "R2-12: mounted right-click adjacent empty tile (dist=1) must dismount")
	ws.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(ws.sent_actions.size() == 1 and str(ws.sent_actions[0]["action"]) == "dismount", "R2-12: mounted right-click self tile must dismount")
	ws.sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(2, 0))
	_assert(ws.sent_actions.is_empty(), "R2-12: mounted right-click empty tile at dist=2 must not dismount")

	# --- R2-13: KeybindsModal /kin & /fam + auto /read on inscribed gravestone ---
	var has_kin_entry: bool = false
	var has_fixed_fam: bool = false
	for grp: Dictionary in KeybindsModal.SHORTCUT_GROUPS:
		var items_v: Variant = grp.get("items", [])
		if items_v is Array:
			var items_arr: Array = items_v
			for pair_v: Variant in items_arr:
				if pair_v is Array:
					var pair: Array = pair_v
					if pair.size() >= 2:
						var k_str: String = str(pair[0])
						var d_str: String = str(pair[1])
						if k_str.contains("/kin") and d_str.contains("家族成员"):
							has_kin_entry = true
						if k_str.contains("/fam") and d_str.contains("家族始祖"):
							has_fixed_fam = true
	_assert(has_kin_entry, "R2-13: KeybindsModal must document /kin")
	_assert(has_fixed_fam, "R2-13: KeybindsModal must fix /fam description")

	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 800, "contained_ids": [], "floor_id": 0, "metadata_id": 42})
	_set_entity(wv, Vector2i(0, 0), 0, [], 0)
	ws.sent_chats.clear()
	ws.sent_actions.clear()
	m._handle_left_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_chats.size() == 1 and ws.sent_chats[0] == "/read", "R2-13: empty-handed left-click inscribed gravestone must auto-send /read")
	ws.sent_chats.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(ws.sent_chats.size() == 1 and ws.sent_chats[0] == "/read", "R2-13: empty-handed right-click inscribed gravestone must auto-send /read")

	m.queue_free()
	if _failures.is_empty():
		print("R2_UX_PROTOCOL_FIXES_OK (13/13)")
		quit(0)
	else:
		for f: String in _failures:
			printerr("FAIL: " + f)
		quit(1)
	return true
