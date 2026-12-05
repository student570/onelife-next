extends RefCounted
## Shared mock harness for test_ux_ui_audit*.gd (non-standalone helper; must NOT start with test_).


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


class SpyWorldView:
	extends WorldView

	var action_feedbacks: Array[Dictionary] = []

	func play_local_action_feedback(action: String, held_oid: int = 0) -> void:
		action_feedbacks.append({"action": action, "held_oid": held_oid})
		super.play_local_action_feedback(action, held_oid)


static func make_key_event(keycode: Key, pressed: bool = true) -> InputEventKey:
	var ev: InputEventKey = InputEventKey.new()
	ev.keycode = keycode
	ev.pressed = pressed
	ev.echo = false
	return ev


static func rect_from_control(ctrl: Control, vp_size: Vector2) -> Rect2:
	var x0: float = ctrl.anchor_left * vp_size.x + ctrl.offset_left
	var x1: float = ctrl.anchor_right * vp_size.x + ctrl.offset_right
	var y0: float = ctrl.anchor_top * vp_size.y + ctrl.offset_top
	var y1: float = ctrl.anchor_bottom * vp_size.y + ctrl.offset_bottom
	return Rect2(x0, y0, x1 - x0, y1 - y0)


static func setup_mock_catalog(loader: AssetBundleLoader) -> void:
	loader.loaded = true
	loader.data_version = 441
	loader.base_objects = {
		101: {"id": 101, "base_name": "Sharp Stone", "tags": {"permanent": false, "blocks_walking": false, "containable": true, "contain_size": 1.0}},
		102: {"id": 102, "base_name": "Flint", "tags": {"permanent": false, "blocks_walking": false, "containable": true, "contain_size": 1.0}},
		200: {"id": 200, "base_name": "Wild Gooseberry", "food_value": 5, "eating_sound": "1:1.0", "tags": {}},
		300: {"id": 300, "base_name": "Wool Tunic", "clothing": "t", "tags": {}},
		350: {"id": 350, "base_name": "Backpack", "clothing": "p", "num_slots": 4, "tags": {}},
		400: {"id": 400, "base_name": "Sterile Bandage", "raw_description": "Medical bandage", "tags": {}},
		500: {"id": 500, "base_name": "Horse Drawn Cart", "num_slots": 4, "slot_size": 2.0, "tags": {"rideable": true}},
		600: {"id": 600, "base_name": "Basket", "num_slots": 4, "slot_size": 1.0, "tags": {"containable": true, "contain_size": 1.0}},
		601: {"id": 601, "base_name": "Small Box", "num_slots": 1, "slot_size": 1.0, "tags": {"containable": true, "contain_size": 1.0}},
	}
	# Add 70 usage recipes for 101 before 2 creation source recipes to verify >64 truncation fix
	var trs: Array = []
	for i: int in range(70):
		trs.append([101, 102, 102, 102])
	trs.append([102, 102, 101, 0])
	trs.append([600, 102, 101, 600])
	trs.append([200, 101, 200, 102])
	loader.transitions = trs
	loader._build_search_and_recipe_indices()


static func build_test_main(root_node: Node) -> Dictionary:
	OS.set_environment("ONELIFE_ASSETS_DIR", "none")
	var main_node: OneLifeMain = OneLifeMain.new()
	root_node.add_child(main_node)
	# Replace ws_client and world_view with mock/spy while keeping signal wiring
	var old_ws: WSClient = main_node.ws_client
	var mock_ws: MockWSClient = MockWSClient.new()
	main_node.remove_child(old_ws)
	old_ws.queue_free()
	main_node.ws_client = mock_ws
	main_node.add_child(mock_ws)

	var old_wv: WorldView = main_node.world_view
	var spy_wv: SpyWorldView = SpyWorldView.new()
	spy_wv.asset_loader = main_node.asset_loader
	spy_wv.anim_loader = main_node.anim_loader
	spy_wv.audio_manager = main_node.audio_manager
	main_node.remove_child(old_wv)
	old_wv.queue_free()
	main_node.world_view = spy_wv
	main_node.add_child(spy_wv)

	setup_mock_catalog(main_node.asset_loader)
	main_node.hud.asset_loader = main_node.asset_loader
	main_node.hud.recipe_panel.asset_loader = main_node.asset_loader
	main_node.hud.equipment_bar.asset_loader = main_node.asset_loader

	var _e: int = spy_wv.tile_object_moved.connect(main_node._on_tile_object_moved)
	if spy_wv.has_signal("chunk_biomes_updated"):
		_e = spy_wv.connect("chunk_biomes_updated", main_node._on_chunk_biomes_updated)
	_e = mock_ws.auth_received.connect(main_node._on_auth_received)
	_e = mock_ws.welcome_received.connect(main_node._on_welcome_received)
	_e = mock_ws.chunk_delta_received.connect(main_node._on_chunk_delta)
	_e = mock_ws.entity_delta_received.connect(main_node._on_entity_delta)
	_e = mock_ws.stats_received.connect(main_node._on_stats_received)
	_e = mock_ws.death_received.connect(main_node._on_death_received)
	_e = mock_ws.disconnected.connect(main_node._on_disconnected)

	return {"main": main_node, "ws": mock_ws, "wv": spy_wv}


static func set_entity(wv: WorldView, pos: Vector2i, held_oid: int = 0, clothing: Array = [], mounted: int = 0, held_cont: Array = [], others: Array = []) -> void:
	var ents: Array = [{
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
	}]
	for o: Variant in others:
		ents.append(o)
	wv.local_entity_id = 10
	wv.apply_entity_delta({"entities": ents, "removed_entity_ids": []})
