extends SceneTree
## Headless tests for GroundRenderer, animal animations & smooth displacement, movement prediction,
## EntityView hold/emote fixes, WSClient packet prioritization, and chat slash command routing.

var _failed: bool = false
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	OS.set_environment("ONELIFE_ASSETS_DIR", "none")
	_test_ground_renderer()
	_test_animal_move_reuse_and_animation()
	_test_entity_view_move_hold_and_emote()
	_test_movement_prediction_hunt_and_fkey()
	_test_ws_client_chunk_detection()
	_test_chat_commands_and_slash_shortcut()
	if _failed:
		quit(1)
		return true
	print("WORLD_MOTION_AND_CHAT_OK")
	quit(0)
	return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _make_mock_loader() -> AssetBundleLoader:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		100: {
			"id": 100,
			"base_name": "Wolf",
			"layers": [{"sprite_id": 1, "x": 0.0, "y": 0.0, "rot": 0.0, "r": 1.0, "g": 1.0, "b": 1.0, "parent": -1}],
			"tags": {},
		},
		200: {
			"id": 200,
			"base_name": "Bow",
			"use_distance": 5,
			"deadly_distance": 5,
			"layers": [],
			"tags": {},
		},
		300: {
			"id": 300,
			"base_name": "Wall",
			"layers": [],
			"tags": {"blocks_walking": true, "permanent": true},
		},
	}
	return loader


func _make_mock_anim_loader() -> AnimationBundleLoader:
	var anim: AnimationBundleLoader = AnimationBundleLoader.new()
	anim.loaded = true
	var idle_track: Array = []
	var move_track: Array = []
	for _i: int in range(23):
		idle_track.append(0.0)
		move_track.append(0.0)
	idle_track[LayeredAnimator.IDX_Y_OSC] = 1.0
	idle_track[LayeredAnimator.IDX_Y_AMP] = 4.0
	idle_track[LayeredAnimator.IDX_FADE_MIN] = 1.0
	idle_track[LayeredAnimator.IDX_FADE_MAX] = 1.0
	move_track[LayeredAnimator.IDX_X_OSC] = 2.0
	move_track[LayeredAnimator.IDX_X_AMP] = 8.0
	move_track[LayeredAnimator.IDX_FADE_MIN] = 1.0
	move_track[LayeredAnimator.IDX_FADE_MAX] = 1.0
	anim._by_obj_type["100:0"] = [{"object_id": 100, "anim_type": 0, "sprite_tracks": [idle_track]}]
	anim._by_obj_type["100:2"] = [{"object_id": 100, "anim_type": 2, "sprite_tracks": [move_track]}]
	return anim


func _test_ground_renderer() -> void:
	var wv: WorldView = WorldView.new()
	var loader: AssetBundleLoader = _make_mock_loader()
	wv.asset_loader = loader
	root.add_child(wv)

	# 1. Legacy biome_quads expansion
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "biome_quads": [0, 1, 2, 3], "tiles": []})
	_assert(wv._ground_renderer.get_chunk_count() == 1, "1 chunk must create 1 ground sprite")
	_assert(wv._ground_renderer.is_shader_enabled(), "GroundRenderer shader must be enabled")
	_assert(wv._ground_renderer.get_chunk_biome_at(Vector2i(0, 0), 2, 2) == 0, "quad 0 must map to (2,2)")
	_assert(wv._ground_renderer.get_chunk_biome_at(Vector2i(0, 0), 20, 2) == 1, "quad 1 must map to (20,2)")
	_assert(wv._ground_renderer.get_chunk_biome_at(Vector2i(0, 0), 2, 20) == 2, "quad 2 must map to (2,20)")
	_assert(wv._ground_renderer.get_chunk_biome_at(Vector2i(0, 0), 20, 20) == 3, "quad 3 must map to (20,20)")

	# 2. Full 1024-byte biome_grid overrides quads cleanly
	var grid: PackedByteArray = PackedByteArray()
	var _r: int = grid.resize(1024)
	grid.fill(4)
	grid[5 * 32 + 7] = 6
	wv.apply_chunk_delta({"chunk_x": 1, "chunk_y": 0, "biome_grid": grid, "tiles": []})
	_assert(wv._ground_renderer.get_chunk_count() == 2, "second chunk must create 2nd ground sprite")
	_assert(wv._ground_renderer.get_chunk_biome_at(Vector2i(1, 0), 7, 5) == 6, "biome_grid (7,5) must be 6")
	_assert(wv._ground_renderer.get_chunk_biome_at(Vector2i(1, 0), 0, 0) == 4, "biome_grid (0,0) must be 4")

	wv.clear_world()
	_assert(wv._ground_renderer.get_chunk_count() == 0, "clear_world must release all ground chunks")
	wv.free()


func _test_animal_move_reuse_and_animation() -> void:
	var wv: WorldView = WorldView.new()
	var loader: AssetBundleLoader = _make_mock_loader()
	var anim: AnimationBundleLoader = _make_mock_anim_loader()
	wv.asset_loader = loader
	wv.anim_loader = anim
	root.add_child(wv)
	wv.local_entity_id = 1
	wv.apply_entity_delta({"entities": [{"entity_id": 1, "x": 5.0, "y": 5.0}]})

	# Place animated wolf at (5, 5)
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 5, "y": 5, "object_id": 100}]})
	_assert(wv._tile_nodes.has(Vector2i(5, 5)), "wolf tile node must exist")
	_assert(wv._animated_tile_keys.has(Vector2i(5, 5)), "wolf must be registered in _animated_tile_keys")
	var orig_view: LayeredObjectView = wv._tile_nodes[Vector2i(5, 5)]
	var orig_id: int = orig_view.get_instance_id()

	# Advance idle animation
	var before_t: float = float(wv._animated_tile_keys[Vector2i(5, 5)]["time"])
	wv._process(0.1)
	var after_t: float = float(wv._animated_tile_keys[Vector2i(5, 5)]["time"])
	_assert(after_t > before_t, "idle animal animation time must advance in _process")

	# Move wolf from (5,5) to (4,5) with clear delta BEFORE move delta in same batch
	wv.apply_chunk_delta({
		"chunk_x": 0,
		"chunk_y": 0,
		"tiles": [
			{"x": 5, "y": 5, "object_id": 0},
			{"x": 4, "y": 5, "object_id": 100, "from_x": 5, "from_y": 5, "move_duration_ms": 400, "facing": -1},
		],
	})
	_assert(not wv._tile_nodes.has(Vector2i(5, 5)), "old wolf tile must be vacated")
	_assert(wv._tile_nodes.has(Vector2i(4, 5)), "new wolf tile must exist")
	var moved_view: LayeredObjectView = wv._tile_nodes[Vector2i(4, 5)]
	_assert(moved_view.get_instance_id() == orig_id, "moving animal must reuse existing LayeredObjectView node")
	_assert(moved_view.scale.x < 0.0, "facing=-1 must flip animal view horizontally")
	_assert(int(wv._animated_tile_keys[Vector2i(4, 5)]["anim_type"]) == LayeredAnimator.ANIM_MOVING, "moving animal must play ANIM_MOVING")

	# Halfway interpolation
	wv._process(0.2)
	var mid_x: float = moved_view.position.x
	var start_x: float = 5.0 * WorldView.TILE_SIZE
	var end_x: float = 4.0 * WorldView.TILE_SIZE
	_assert(mid_x < start_x - 1.0 and mid_x > end_x + 1.0, "animal position must linearly interpolate mid-move")

	# Finish movement -> snap & switch back to ANIM_GROUND
	wv._process(0.25)
	_assert(absf(moved_view.position.x - end_x) < 0.1, "animal must snap to end_pos upon arrival")
	_assert(not wv._moving_tiles.has(Vector2i(4, 5)), "finished animal must leave _moving_tiles")
	_assert(int(wv._animated_tile_keys[Vector2i(4, 5)]["anim_type"]) == LayeredAnimator.ANIM_GROUND, "arrived animal must revert to ANIM_GROUND")

	wv.clear_world()
	wv.free()


func _test_entity_view_move_hold_and_emote() -> void:
	var ev: EntityView = EntityView.new()
	ev.entity_id = 9
	ev.update_from_delta({"entity_id": 9, "x": 0.0, "y": 0.0, "speed_mult": 1.0, "emote": ""}, null)
	ev.update_from_delta({"entity_id": 9, "x": 1.0, "y": 0.0, "speed_mult": 1.0, "emote": ""}, null)
	_assert(ev._is_moving, "entity must enter _is_moving on tile change")
	_assert(ev._move_hold_sec >= 0.35, "_move_hold_sec must be at least 0.35s")

	# While not at target, _is_moving must stay true even across long delta
	ev.step_animation(0.5, null, null, false)
	_assert(ev._is_moving, "must not exit ANIM_MOVING before visual position reaches target")
	# Once at target and hold expires, exit moving
	ev.step_animation(0.5, null, null, true)
	_assert(not ev._is_moving, "must exit ANIM_MOVING once arrived and hold elapsed")

	# Repeat same emote within 8s after bubble/cooldown expires
	ev.update_from_delta({"entity_id": 9, "x": 1.0, "y": 0.0, "emote": "joy"}, null)
	_assert(ev.is_bubble_visible(), "initial emote must show bubble")
	ev.update_from_delta({"entity_id": 9, "x": 1.0, "y": 0.0, "emote": ""}, null)
	_assert(not ev.is_bubble_visible(), "empty emote delta must hide emote badge")
	ev.show_emote("joy", 1.5)
	_assert(ev.is_bubble_visible(), "timed emote must show badge")
	ev.step_animation(1.7, null, null, true)
	_assert(not ev.is_bubble_visible(), "timed emote badge must hide after duration")
	ev.update_from_delta({"entity_id": 9, "x": 1.0, "y": 0.0, "emote": "joy"}, null)
	_assert(ev.is_bubble_visible(), "repeating same emote within 8s must re-show bubble")
	ev.free()


func _test_movement_prediction_hunt_and_fkey() -> void:
	var main_node: Node2D = OneLifeMain.new()
	root.add_child(main_node)
	main_node.set("_force_input_ready", true)
	var loader: AssetBundleLoader = _make_mock_loader()
	var wv: WorldView = main_node.get("world_view")
	main_node.set("asset_loader", loader)
	wv.asset_loader = loader
	wv.local_entity_id = 1

	# Speed mult dynamic step interval
	wv.apply_entity_delta({"entities": [{"entity_id": 1, "x": 0.0, "y": 0.0, "facing": 1, "speed_mult": 2.0}]})
	var interval: float = float(main_node.call("_effective_move_step_interval"))
	_assert(absf(interval - 0.125) < 0.005, "speed_mult=2.0 must halve step interval to 0.125s")

	# Min-Heap A* avoids wall at (1,0)
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 1, "y": 0, "object_id": 300}]})
	var _r: Variant = main_node.call("_build_click_path", Vector2i(0, 0), Vector2i(2, 0))
	var path: Array = main_node.get("_click_path_queue")
	_assert(path.size() >= 2 and path.size() <= 4 and not path.has(Vector2i(1, 0)), "Min-Heap A* must detour around wall at (1,0)")

	# Hunt tracking: left-click far wolf at (5,0) sets _pending_use, and wolf move updates it
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 5, "y": 0, "object_id": 100}]})
	_r = main_node.call("_handle_left_click", Vector2i(0, 0), Vector2i(5, 0))
	var pu: Dictionary = main_node.get("_pending_use")
	_assert(not pu.is_empty() and pu.get("tile", Vector2i.ZERO) == Vector2i(5, 0) and int(pu.get("oid", 0)) == 100, "far left-click must record _pending_use")
	wv.apply_chunk_delta({
		"chunk_x": 0,
		"chunk_y": 0,
		"tiles": [{"x": 6, "y": 0, "object_id": 100, "from_x": 5, "from_y": 0, "move_duration_ms": 300}],
	})
	var pu2: Dictionary = main_node.get("_pending_use")
	_assert(pu2.get("tile", Vector2i.ZERO) == Vector2i(6, 0), "_pending_use must follow moving animal to (6,0)")

	# KEY_F targeting: empty underfoot -> front 1 tile; ranged bow -> nearest target in facing direction
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 1, "y": 0, "object_id": 0}, {"x": 1, "y": 0, "object_id": 100}]})
	main_node.set("_last_move_dir", Vector2i(1, 0))
	var f_melee: Vector2i = main_node.call("_find_f_key_target", Vector2i(0, 0), {"facing": 1}, {})
	_assert(f_melee == Vector2i(1, 0), "KEY_F with empty underfoot must target 1 tile ahead")
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 1, "y": 0, "object_id": 0}, {"x": 3, "y": 0, "object_id": 100}]})
	var f_ranged: Vector2i = main_node.call("_find_f_key_target", Vector2i(0, 0), {"facing": 1}, loader.resolve_object(200))
	_assert(f_ranged == Vector2i(3, 0), "KEY_F with ranged weapon (use_distance=5) must cap range and detect target at (3,0)")

	# Camera2D smoothing enabled for smooth local tracking
	_assert(wv._camera.position_smoothing_enabled, "Camera2D position_smoothing_enabled must be true")
	main_node.free()


func _test_ws_client_chunk_detection() -> void:
	var c_enc: MsgPack.EncodeResult = MsgPack.encode({"t": "chunk_delta", "chunk_x": 0, "chunk_y": 0, "tiles": []})
	var e_enc: MsgPack.EncodeResult = MsgPack.encode({"t": "entity_delta", "server_tick": 1, "entities": []})
	_assert(c_enc.ok and WSClient._is_raw_chunk_delta(c_enc.bytes), "must detect raw chunk_delta packet")
	_assert(e_enc.ok and not WSClient._is_raw_chunk_delta(e_enc.bytes), "must not misclassify entity_delta as chunk_delta")


func _test_chat_commands_and_slash_shortcut() -> void:
	var main_node: Node2D = OneLifeMain.new()
	root.add_child(main_node)
	main_node.set("_force_input_ready", true)
	var hud: HudPanel = main_node.get("hud")
	hud.set_logged_in(1)
	_assert(OneLifeMain.ADMIN_SLASH_CMDS.has("/heal") and OneLifeMain.ADMIN_SLASH_CMDS.has("/give"), "ADMIN_SLASH_CMDS must include /heal and /give")

	# Full-width slash normalization + /fps echo
	var _r: Variant = main_node.call("_on_chat_submitted", "／fps")
	var log_txt: String = hud.chat_panel.get_log_text()
	_assert(log_txt.contains("FPS 显示"), "full-width ／fps must trigger /fps and echo status")

	# /ping and /net echo
	_r = main_node.call("_on_chat_submitted", "/ping")
	_r = main_node.call("_on_chat_submitted", "/net")
	log_txt = hud.chat_panel.get_log_text()
	_assert(log_txt.contains("Ping 显示") and log_txt.contains("网络状态显示"), "/ping and /net must echo status")

	# /leader without arg returns true with usage hint; /follow alias returns true
	var leader_handled: bool = bool(main_node.call("_handle_client_slash_cmd", "/leader", ""))
	_assert(leader_handled and hud.chat_panel.get_log_text().contains("用法: /leader"), "/leader with no arg must return true and show usage")
	var follow_handled: bool = bool(main_node.call("_handle_client_slash_cmd", "/follow", "Alice"))
	_assert(follow_handled, "/follow alias must be handled locally")

	# KEY_SLASH focuses chat with "/" prefilled even when hideGameUI == 1
	ClientSettings.set_value("hideGameUI", 1)
	hud.apply_settings_visibility()
	_assert(not hud.chat_panel.visible, "chat_panel must be hidden when hideGameUI == 1")
	var kev: InputEventKey = InputEventKey.new()
	kev.pressed = true
	kev.keycode = KEY_SLASH
	_r = main_node.call("_unhandled_input", kev)
	_assert(hud.chat_panel.visible, "KEY_SLASH must temporarily reveal chat_panel when hideGameUI == 1")
	_assert(hud.chat_panel._input.text == "/", "KEY_SLASH must prefill '/' in chat input")
	ClientSettings.set_value("hideGameUI", 0)
	hud.apply_settings_visibility()
	main_node.free()
