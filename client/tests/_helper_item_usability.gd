extends RefCounted
## Shared spy client and mock loader fixture for client item usability tests.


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


static func set_local_entity(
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


static func build_mock_loader() -> AssetBundleLoader:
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
	return loader


static func create_test_env(root_node: Node) -> Dictionary:
	var m: OneLifeMain = OneLifeMain.new()
	root_node.add_child(m)
	var spy: SpyWSClient = SpyWSClient.new()
	m.add_child(spy)
	m.ws_client = spy
	m._force_input_ready = true
	var loader: AssetBundleLoader = build_mock_loader()
	m.asset_loader = loader
	m.world_view.asset_loader = loader
	m.hud.equipment_bar.asset_loader = loader
	return {"main": m, "spy": spy, "loader": loader, "wv": m.world_view}
