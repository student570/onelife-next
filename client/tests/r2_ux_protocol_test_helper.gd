extends RefCounted
## Shared mock harness for test_r2_ux_protocol_fixes*.gd (non-standalone helper; must NOT start with test_).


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


static func setup_mock_catalog(loader: AssetBundleLoader) -> void:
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


static func build_test_main(root_node: Node) -> Dictionary:
	var main_node: OneLifeMain = OneLifeMain.new()
	root_node.add_child(main_node)

	var old_ws: WSClient = main_node.ws_client
	var mock_ws: MockWSClient = MockWSClient.new()
	main_node.remove_child(old_ws)
	old_ws.queue_free()
	main_node.ws_client = mock_ws
	main_node.add_child(mock_ws)

	setup_mock_catalog(main_node.asset_loader)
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


static func set_entity(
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
