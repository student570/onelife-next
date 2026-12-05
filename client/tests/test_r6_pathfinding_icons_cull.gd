extends SceneTree
## Regression tests for R6 Wave 2 fixes:
## P0-3: Pathfinding RTT grace period against periodic same-pos entity_delta.
## P1-1: Mipmap clearing in AssetIconRenderer and AssetIconImageOps.
## P1-3: Skipping out-of-cull-range chunk_delta instantiation in VoG / active cull mode.

var _failures: int = 0
var _passed: int = 0


func _initialize() -> void:
	call_deferred("_run_all")


func _assert(cond: bool, msg: String) -> void:
	if cond:
		_passed += 1
	else:
		_failures += 1
		push_error("ASSERT FAILED: " + msg)


func _run_all() -> void:
	await process_frame
	_test_p0_3_pathfinding_rtt_grace_and_real_reject()
	_test_p1_1_mipmap_tint_rotate_and_icon_renderer()
	_test_p1_3_vog_far_chunk_delta_no_dangling_nodes()

	if _failures > 0:
		print("R6_PATHFINDING_ICONS_CULL_FAILED: %d failure(s), %d passed" % [_failures, _passed])
		quit(1)
	else:
		print("R6_PATHFINDING_ICONS_CULL_OK (%d/%d)" % [_passed, _passed])
		quit(0)


func _test_p0_3_pathfinding_rtt_grace_and_real_reject() -> void:
	var m: OneLifeMain = OneLifeMain.new()
	root.add_child(m)
	m._force_input_ready = true
	MainNetHandlers.on_welcome_received(m, {"player_entity_id": 100, "birth_x": 0, "birth_y": 0})

	var base_ed: Dictionary = {
		"entity_id": 100,
		"x": 0.0,
		"y": 0.0,
		"age": 20.0,
		"held_object_id": 0,
		"held_player_id": 0,
		"mounted_object_id": 0,
		"speed_mult": 1.0,
	}
	MainNetHandlers.on_entity_delta(m, {"entities": [base_ed.duplicate(true)]})

	# Place target object 55 at (4, 0) so _try_execute_pending_use keeps _pending_use valid while walking
	m.world_view.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 6, "y": 0, "object_id": 55}]})

	# Setup click path + pending_use and dispatch step 1 -> (1, 0)
	m._click_path_queue = [Vector2i(2, 0), Vector2i(3, 0)]
	m._pending_use = {"tile": Vector2i(6, 0), "oid": 55}
	MainPathfinding.dispatch_predicted_step(m, Vector2i(1, 0), Vector2i(1, 0))
	_assert(m._in_flight_steps.size() == 1 and m._in_flight_steps[0] == Vector2i(1, 0), "P0-3: dispatched step recorded in _in_flight_steps")

	# 1. Immediate periodic broadcast with same pos and age +0.01 must NOT cancel path or pending_use
	var periodic_ed: Dictionary = base_ed.duplicate(true)
	periodic_ed["age"] = 20.01
	MainNetHandlers.on_entity_delta(m, {"entities": [periodic_ed]})
	_assert(m._in_flight_steps.size() == 1, "P0-3: periodic same-pos age tick within RTT grace must keep _in_flight_steps")
	_assert(m._click_path_queue.size() == 2, "P0-3: periodic same-pos age tick within RTT grace must keep _click_path_queue")
	_assert(not m._pending_use.is_empty(), "P0-3: periodic same-pos age tick within RTT grace must keep _pending_use")
	_assert(m._predicted_tile == Vector2i(1, 0), "P0-3: _predicted_tile must remain (1,0) during RTT grace")

	# 2. Server confirms move to (1, 0) -> in-flight clears cleanly, queue stays intact
	var confirm_ed: Dictionary = base_ed.duplicate(true)
	confirm_ed["x"] = 1.0
	confirm_ed["age"] = 20.02
	MainNetHandlers.on_entity_delta(m, {"entities": [confirm_ed]})
	_assert(m._in_flight_steps.is_empty(), "P0-3: confirmed move must clear matched in-flight step")
	_assert(m._click_path_queue.size() == 2, "P0-3: confirmed move must preserve remaining click path")
	_assert(not m._pending_use.is_empty(), "P0-3: confirmed move must preserve _pending_use")

	# 3. Dispatch step 2 -> (2, 0), simulate >0.12s wait, then receive same-pos delta -> genuine reject pushback
	MainPathfinding.dispatch_predicted_step(m, Vector2i(2, 0), Vector2i(1, 0))
	m._move_cooldown_sec = 0.5
	MainPathfinding.process_movement_pacing(m, 0.15)
	_assert(not MainPathfinding.is_in_flight_reject_grace(m), "P0-3: after 0.15s wait, RTT grace must expire")
	var reject_ed: Dictionary = confirm_ed.duplicate(true)
	reject_ed["age"] = 20.03
	MainNetHandlers.on_entity_delta(m, {"entities": [reject_ed]})
	_assert(m._in_flight_steps.is_empty(), "P0-3: post-grace same-pos delta must clear _in_flight_steps")
	_assert(m._click_path_queue.is_empty(), "P0-3: post-grace same-pos delta must clear _click_path_queue")
	_assert(m._pending_use.is_empty(), "P0-3: post-grace same-pos delta must clear _pending_use")
	_assert(m._predicted_tile == Vector2i(1, 0), "P0-3: post-grace reject must snap _predicted_tile back to (1,0)")

	# 4. Identical-age same-pos delta within grace: 1st ignored, 2nd triggers reject
	m._click_path_queue = [Vector2i(3, 0)]
	MainPathfinding.dispatch_predicted_step(m, Vector2i(2, 0), Vector2i(1, 0))
	MainNetHandlers.on_entity_delta(m, {"entities": [reject_ed.duplicate(true)]})
	_assert(m._in_flight_steps.size() == 1 and m._click_path_queue.size() == 1, "P0-3: single identical-age delta in grace must not reject")
	MainNetHandlers.on_entity_delta(m, {"entities": [reject_ed.duplicate(true)]})
	_assert(m._in_flight_steps.is_empty() and m._click_path_queue.is_empty(), "P0-3: second consecutive identical-age delta must reject")

	m.free()


func _test_p1_1_mipmap_tint_rotate_and_icon_renderer() -> void:
	# 1. tint_image_inplace on RGBA8 image with mipmaps
	var img: Image = Image.create(16, 16, false, Image.FORMAT_RGBA8)
	img.fill(Color(1.0, 1.0, 1.0, 1.0))
	var _gm1: Error = img.generate_mipmaps()
	_assert(img.has_mipmaps(), "P1-1: test image must start with mipmaps")
	AssetIconImageOps.tint_image_inplace(img, Color(0.5, 0.25, 0.75, 1.0))
	_assert(not img.has_mipmaps(), "P1-1: tint_image_inplace must clear mipmaps")
	var px: Color = img.get_pixel(8, 8)
	_assert(
		absf(px.r - 0.5) < 0.02 and absf(px.g - 0.25) < 0.02 and absf(px.b - 0.75) < 0.02 and px.a > 0.99,
		"P1-1: tint_image_inplace must apply tint accurately on mipmapped image, got %s" % str(px)
	)

	# 2. rotate_image on mipmapped image (arbitrary angle and 90-degree fast path)
	var rot_src: Image = Image.create(16, 16, false, Image.FORMAT_RGBA8)
	rot_src.fill(Color(0.8, 0.4, 0.2, 1.0))
	var _gm2: Error = rot_src.generate_mipmaps()
	var rot_out: Image = AssetIconImageOps.rotate_image(rot_src, 0.4)
	_assert(rot_out != null and not rot_out.is_empty() and not rot_out.has_mipmaps(), "P1-1: rotate_image arbitrary angle must clear mipmaps")
	var rot_px: Color = rot_out.get_pixel(int(rot_out.get_width() / 2), int(rot_out.get_height() / 2))
	_assert(rot_px.a > 0.9 and absf(rot_px.r - 0.8) < 0.05, "P1-1: rotated center pixel must preserve color")

	var rot90_src: Image = Image.create(16, 16, false, Image.FORMAT_RGBA8)
	rot90_src.fill(Color(0.2, 0.9, 0.3, 1.0))
	var _gm3: Error = rot90_src.generate_mipmaps()
	var rot90_out: Image = AssetIconImageOps.rotate_image(rot90_src, PI * 0.5)
	_assert(not rot90_out.has_mipmaps(), "P1-1: rotate_image 90-deg path must clear mipmaps")

	# 3. AssetIconRenderer.get_object_icon with mipmapped sprite texture & layer tint
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	var spr_img: Image = Image.create(16, 16, false, Image.FORMAT_RGBA8)
	spr_img.fill(Color(1.0, 1.0, 1.0, 1.0))
	var _gm4: Error = spr_img.generate_mipmaps()
	var spr_tex: ImageTexture = ImageTexture.create_from_image(spr_img)
	loader._sprite_cache[777] = spr_tex
	loader.sprites[777] = {"id": 777, "center_anchor_x": 0.0, "center_anchor_y": 0.0}
	loader.base_objects[888] = {
		"id": 888,
		"base_name": "MipmapTintedItem",
		"layers": [{
			"sprite_id": 777,
			"x": 0.0,
			"y": 0.0,
			"rot": 0.125,
			"r": 0.2,
			"g": 0.6,
			"b": 0.9,
			"a": 1.0,
		}],
		"tags": {},
	}
	var icon_cache: Dictionary = {}
	var icon_tex: Texture2D = AssetIconRenderer.get_object_icon(loader, icon_cache, 888, 36, 36, 64)
	_assert(icon_tex != null, "P1-1: AssetIconRenderer must return valid icon for mipmapped tinted sprite")
	if icon_tex != null:
		var out_img: Image = icon_tex.get_image()
		var center_c: Color = out_img.get_pixel(18, 18)
		_assert(
			center_c.a > 0.9 and absf(center_c.r - 0.2) < 0.05 and absf(center_c.g - 0.6) < 0.05 and absf(center_c.b - 0.9) < 0.05,
			"P1-1: rendered icon center must match tint (0.2, 0.6, 0.9), got %s" % str(center_c)
		)


func _test_p1_3_vog_far_chunk_delta_no_dangling_nodes() -> void:
	var wv: WorldView = WorldView.new()
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		101: {"id": 101, "base_name": "Rock", "layers": [], "tags": {}},
		102: {"id": 102, "base_name": "Wolf", "layers": [], "tags": {}},
	}
	wv.asset_loader = loader
	root.add_child(wv)
	wv.local_entity_id = 1
	wv.apply_entity_delta({"entities": [{"entity_id": 1, "x": 2.0, "y": 2.0, "age": 20.0}]})

	# 1. Load near chunk (0, 0) with ground + tile
	wv.apply_chunk_delta({
		"chunk_x": 0,
		"chunk_y": 0,
		"biome_quads": [0, 0, 0, 0],
		"tiles": [{"x": 2, "y": 2, "object_id": 101}],
	})
	_assert(wv._ground_renderer.get_chunk_count() == 1, "P1-3: initial chunk (0,0) must have 1 ground chunk")
	_assert(wv._tile_nodes.has(Vector2i(2, 2)), "P1-3: initial tile (2,2) must have active tile node")

	# 2. Enter VoG far away at (640, 0) -> chunk (20, 0), culling chunk (0, 0)
	wv.set_vog_state({"enabled": true, "center_x": 640.0, "center_y": 0.0})
	_assert(wv._ground_renderer.get_chunk_count() == 0, "P1-3: VoG far jump must cull ground chunk (0,0)")
	_assert(wv._tile_nodes.is_empty(), "P1-3: VoG far jump must cull tile nodes in (0,0)")

	# 3. Server sends incremental chunk_delta near player (0, 0) WITH chunk_x/chunk_y -> must be skipped
	wv.apply_chunk_delta({
		"chunk_x": 0,
		"chunk_y": 0,
		"biome_quads": [1, 1, 1, 1],
		"tiles": [
			{"x": 3, "y": 3, "object_id": 101, "floor_id": 101},
			{"x": 4, "y": 3, "object_id": 102, "from_x": 3, "from_y": 3, "move_duration_ms": 300},
		],
	})
	_assert(wv._ground_renderer.get_chunk_count() == 0, "P1-3: out-of-range chunk_delta must not recreate ground chunk")
	_assert(wv._tile_nodes.is_empty(), "P1-3: out-of-range chunk_delta must not spawn dangling tile nodes")
	_assert(wv._floor_nodes.is_empty(), "P1-3: out-of-range chunk_delta must not spawn dangling floor nodes")

	# 4. Server sends tile-only chunk_delta near player (0, 0) WITHOUT chunk_x/chunk_y -> must be skipped
	wv.apply_chunk_delta({
		"tiles": [
			{"x": 5, "y": 5, "object_id": 101},
			{"x": 6, "y": 5, "object_id": 102, "from_x": 5, "from_y": 5, "move_duration_ms": 300},
		],
	})
	_assert(wv._tile_nodes.is_empty(), "P1-3: out-of-range tile-only chunk_delta must not spawn dangling tile nodes")
	_assert(wv._tiles.is_empty(), "P1-3: out-of-range tile-only chunk_delta must not pollute _tiles")

	# 5. Chunk delta inside VoG view at chunk (20, 0) -> must hydrate normally
	wv.apply_chunk_delta({
		"chunk_x": 20,
		"chunk_y": 0,
		"biome_quads": [2, 2, 2, 2],
		"tiles": [{"x": 642, "y": 3, "object_id": 101}],
	})
	_assert(wv._ground_renderer.get_chunk_count() == 1, "P1-3: in-range VoG chunk_delta must create ground chunk")
	_assert(wv._tile_nodes.has(Vector2i(642, 3)), "P1-3: in-range VoG chunk_delta must instantiate tile node")

	# 6. Exit VoG -> returns cull center to player at (0, 0); near chunk (0, 0) hydrates normally again
	wv.set_vog_state({"enabled": false, "center_x": 0.0, "center_y": 0.0})
	wv.apply_chunk_delta({
		"chunk_x": 0,
		"chunk_y": 0,
		"biome_quads": [0, 0, 0, 0],
		"tiles": [{"x": 1, "y": 1, "object_id": 101}],
	})
	_assert(wv._tile_nodes.has(Vector2i(1, 1)), "P1-3: exiting VoG must restore normal near-chunk hydration")

	wv.clear_world()
	wv.free()
