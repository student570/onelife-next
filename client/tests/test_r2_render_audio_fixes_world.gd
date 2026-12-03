extends SceneTree
## Round 2 render & audio fixes verification suite (Items 7-12: world, ground, perf, clothing).
## Run: godot --headless --path client -s res://tests/test_r2_render_audio_fixes_world.gd

const Helper = preload("res://tests/_helper_r2_render_audio.gd")

var _failures: Array[String] = []


func _assert_true(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("FAIL: " + msg)


func _assert_near(a: float, b: float, eps: float, msg: String) -> void:
	if absf(a - b) > eps:
		var detail: String = "%s (got %.4f, expected %.4f)" % [msg, a, b]
		_failures.append(detail)
		push_error("FAIL: " + detail)


func _test_item_7_containers_and_nested(loader: AssetBundleLoader) -> void:
	# Tile container with empty slot 0 + nested 2nd-level container
	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	root.add_child(wv)
	wv.apply_chunk_delta({
		"chunk_x": 0,
		"chunk_y": 0,
		"tiles": [{
			"x": 2,
			"y": 3,
			"object_id": 320,
			"contained_ids": [0, 310],
			"contained_sub_ids": [[], [0, 301]],
		}],
	})
	var cart_view: LayeredObjectView = wv._tile_nodes.get(Vector2i(2, 3), null)
	_assert_true(cart_view != null, "Item 7: cart tile view must exist")
	if cart_view != null:
		_assert_true(cart_view.get_slot_count() == 1, "Item 7: cart with [0, 310] must render 1 non-empty slot")
		var basket_view: LayeredObjectView = cart_view.get_slot_view(0) as LayeredObjectView
		_assert_true(basket_view != null, "Item 7: basket slot view must exist")
		if basket_view != null:
			# Cart slot 1 is at x=+40 * LAYER_SCALE (slot 0 is at x=-40 * LAYER_SCALE)
			_assert_near(basket_view.position.x, 40.0 * LayeredObjectView.LAYER_SCALE, 0.5, "Item 7: empty slot 0 must preserve slot 1 alignment")
			_assert_true(basket_view.get_slot_count() == 1, "Item 7: basket inside cart must render 2nd-level contained item")
			var apple_view: LayeredObjectView = basket_view.get_slot_view(0) as LayeredObjectView
			_assert_true(apple_view != null, "Item 7: 2nd-level apple view must exist")
			if apple_view != null:
				# Basket slot 1 is at x=+20 * LAYER_SCALE
				_assert_near(apple_view.position.x, 20.0 * LayeredObjectView.LAYER_SCALE, 0.5, "Item 7: 2nd-level empty slot 0 must preserve slot 1 alignment")

	# Held container on EntityView with empty slot 0 + nested sub_ids
	var ev: EntityView = EntityView.new()
	root.add_child(ev)
	ev.update_from_delta({
		"entity_id": 5,
		"object_id": 100,
		"age": 20.0,
		"held_object_id": 320,
		"held_contained_ids": [0, 310],
		"held_contained_sub_ids": [[], [301]],
	}, loader)
	var held_basket: LayeredObjectView = ev.held_view.get_slot_view(0) as LayeredObjectView
	_assert_true(held_basket != null, "Item 7: held container slot view must exist")
	if held_basket != null:
		_assert_near(held_basket.position.x, 40.0 * LayeredObjectView.LAYER_SCALE, 0.5, "Item 7: held container must preserve empty slot 0 alignment")
		_assert_true(held_basket.get_slot_count() == 1, "Item 7: held container must render 2nd-level held_contained_sub_ids")
	ev.queue_free()
	wv.queue_free()


func _test_item_8_hover_overlay() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	wv._ensure_layers()
	var overlay: Node2D = wv.get_node_or_null("HoverOverlay") as Node2D
	_assert_true(overlay != null, "Item 8: WorldView must create HoverOverlay child Node2D")
	if overlay != null:
		_assert_true(overlay.z_index == -5, "Item 8: HoverOverlay z_index must be -5")
	_assert_true(not wv.has_method("_draw"), "Item 8: hover drawing must not live in Y-sorted WorldView._draw()")
	wv.queue_free()


func _test_item_9_ground_textures_and_clamp(assets_dir: String) -> void:
	var unloaded_loader: AssetBundleLoader = AssetBundleLoader.new()
	var gr: GroundRenderer = GroundRenderer.new()
	var holder: Node2D = Node2D.new()
	root.add_child(holder)
	gr.configure(holder)

	var oob_grid: PackedByteArray = PackedByteArray()
	var _r: int = oob_grid.resize(1024)
	oob_grid.fill(99)
	gr.update_chunk(Vector2i(0, 0), oob_grid, [], unloaded_loader)
	_assert_true(gr.get_chunk_biome_at(Vector2i(0, 0), 0, 0) == GroundRenderer.BIOME_COUNT - 1, "Item 9: PackedByteArray biome IDs must be clamped to BIOME_COUNT-1")
	var fb_tex: Texture2D = gr._ground_textures[0]

	# Now load real catalog on the SAME loader instance
	var cat_path: String = assets_dir.path_join("client_catalog.msgpack")
	var res: Dictionary = unloaded_loader.load_catalog(cat_path, assets_dir)
	_assert_true(bool(res.get("ok", false)), "Item 9: late catalog load must succeed")
	var arr_oob: Array = []
	var _r2: int = arr_oob.resize(1024)
	for i: int in range(1024):
		arr_oob[i] = 250
	gr.update_chunk(Vector2i(1, 0), arr_oob, [], unloaded_loader)
	_assert_true(gr.get_chunk_biome_at(Vector2i(1, 0), 0, 0) == GroundRenderer.BIOME_COUNT - 1, "Item 9: Array biome IDs must be clamped to BIOME_COUNT-1")
	var real_tex: Texture2D = gr._ground_textures[0]
	_assert_true(real_tex != fb_tex and real_tex.get_size().x == 256.0, "Item 9: GroundRenderer must reload real ground textures once loader.loaded & catalog_generation advance")

	gr.clear()
	holder.queue_free()


func _test_item_10_memory_and_leak_fixes(loader: AssetBundleLoader) -> void:
	# LayeredObjectView._trim_layer_pool(0) keeps at most 1
	var lv: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv)
	lv.set_object(330, loader)
	_assert_true(lv._layer_pool.size() == 6, "Item 10: setup 6 pooled layer sprites")
	lv.set_object(0, null)
	_assert_true(lv._layer_pool.size() <= 1, "Item 10: _trim_layer_pool(0) must cap idle pool at 1, got %d" % lv._layer_pool.size())
	lv.queue_free()

	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	root.add_child(wv)
	# Put a far tile & floor via apply_tile_delta (not in _hydrated_chunks or _loaded_chunk_biomes)
	wv.apply_tile_delta({"x": 320, "y": 0, "object_id": 301, "floor_id": 301}, true)
	var far_ck: Vector2i = ChunkHydrationQueue.tile_to_chunk(Vector2i(320, 0), WorldView.CHUNK_SIZE)
	_assert_true(wv._chunk_tile_coords.has(far_ck) and wv._chunk_floor_coords.has(far_ck), "Item 10: far tile/floor must register in chunk maps")
	wv._cull_far_chunks(Vector2i(0, 0))
	_assert_true(not wv._chunk_tile_coords.has(far_ck), "Item 10: _cull_far_chunks must cull chunks only in _chunk_tile_coords")
	_assert_true(not wv._chunk_floor_coords.has(far_ck), "Item 10: _cull_far_chunks must cull chunks only in _chunk_floor_coords")
	wv._process(0.016)
	_assert_true(wv._pending_recycle_views.size() == 2 or wv._pending_cull_queue.is_empty(), "Item 10: culled tile & floor views must be drained into recycle pool across frames")
	for rv: LayeredObjectView in wv._pending_recycle_views:
		_assert_true(rv.get_parent() == null, "Item 10: views pushed to _pending_recycle_views must be detached from parent")

	# _detach_moving_source cleans _tiles[from_coord]
	wv.apply_tile_delta({"x": 4, "y": 4, "object_id": 301}, true)
	_assert_true(not wv.get_tile_data(Vector2i(4, 4)).is_empty(), "Item 10: source tile exists before move")
	wv.apply_tile_delta({"x": 5, "y": 4, "from_x": 4, "from_y": 4, "object_id": 301, "move_duration_ms": 200}, true)
	_assert_true(wv.get_tile_data(Vector2i(4, 4)).is_empty(), "Item 10: _detach_moving_source must erase _tiles[from_coord]")

	wv.clear_world()
	wv.queue_free()


func _test_item_11_perf_halo_batch_and_entity_cull(loader: AssetBundleLoader, anim_loader: AnimationBundleLoader) -> void:
	# Batched Halo uploads + neighbor refresh on unload
	var gr: GroundRenderer = GroundRenderer.new()
	var holder: Node2D = Node2D.new()
	root.add_child(holder)
	gr.configure(holder)
	var b1: PackedByteArray = PackedByteArray()
	var _r1: int = b1.resize(1024)
	b1.fill(1)
	var b4: PackedByteArray = PackedByteArray()
	var _r4: int = b4.resize(1024)
	b4.fill(4)
	for cy: int in range(-1, 2):
		for cx: int in range(-1, 2):
			var g: PackedByteArray = b4 if (cx == 1 and cy == 0) else b1
			gr.update_chunk(Vector2i(cx, cy), g, [], loader)
	_assert_true(gr.halo_upload_count == 0, "Item 11: batching must defer halo GPU uploads until flush")
	var flushed: int = gr.flush_dirty_halos(loader)
	_assert_true(flushed == 9 and gr.halo_upload_count == 9, "Item 11: 9 chunks in 1 batch must upload exactly 9 times, got %d" % gr.halo_upload_count)
	_assert_true(gr.get_halo_biome_at(Vector2i(0, 0), 33, 5) == 4, "Item 11: right halo of (0,0) must reflect neighbor (1,0) biome 4")

	# Unload (1,0) -> (0,0)'s halo must revert to own biome 1
	gr.remove_chunk(Vector2i(1, 0))
	var flushed_unload: int = gr.flush_dirty_halos(loader)
	_assert_true(flushed_unload >= 1, "Item 11: unloading chunk must mark surviving neighbors dirty")
	_assert_true(gr.get_halo_biome_at(Vector2i(0, 0), 33, 5) == 1, "Item 11: surviving neighbor (0,0) halo must revert to own biome 1 after (1,0) unloads")
	gr.clear()
	holder.queue_free()

	# Remote entity skeletal animation distance culling in WorldView._process
	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	wv.anim_loader = anim_loader
	wv.local_entity_id = 1
	root.add_child(wv)
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 1, "object_id": 100, "x": 0.0, "y": 0.0, "age": 20.0},
			{"entity_id": 2, "object_id": 100, "x": 2.0, "y": 0.0, "age": 20.0},
			{"entity_id": 3, "object_id": 100, "x": 60.0, "y": 0.0, "age": 20.0},
		],
	})
	var near_ev: EntityView = wv._entity_nodes[2]
	var far_ev: EntityView = wv._entity_nodes[3]
	wv._process(0.1)
	_assert_true(near_ev._anim_time > 0.05, "Item 11: nearby remote entity must step skeletal animation")
	_assert_near(far_ev._anim_time, 0.0, 0.0001, "Item 11: far remote entity beyond ANIM_VISIBLE_RADIUS_TILES must skip skeletal animation")
	wv.queue_free()


func _test_item_12_fixed_6_slot_clothing(loader: AssetBundleLoader) -> void:
	var ev: EntityView = EntityView.new()
	root.add_child(ev)
	# Fixed 6-slot: index 4 == "s2" (back foot shoe only)
	ev.update_from_delta({
		"entity_id": 20,
		"object_id": 100,
		"age": 25.0,
		"clothing_ids": [0, 0, 0, 0, 201, 0],
	}, loader)
	var front_shoe: LayeredObjectView = ev.clothing_views["s"]
	var back_shoe: LayeredObjectView = ev.clothing_views["s2"]
	_assert_true(not front_shoe.visible, "Item 12: 6-slot [0,0,0,0,201,0] must NOT equip front shoe slot s")
	_assert_true(back_shoe.visible and back_shoe.object_id == 201, "Item 12: 6-slot [0,0,0,0,201,0] must equip back shoe slot s2")

	# Legacy non-6-length array fallback: [201] -> equips front shoe "s"
	ev.update_from_delta({
		"entity_id": 20,
		"object_id": 100,
		"age": 25.0,
		"clothing_ids": [201],
	}, loader)
	_assert_true(front_shoe.visible and front_shoe.object_id == 201, "Item 12: legacy non-6-length [201] must still map to front shoe slot s")
	_assert_true(not back_shoe.visible, "Item 12: legacy non-6-length [201] must clear back shoe slot s2")
	ev.queue_free()


func _initialize() -> void:
	var assets_dir: String = Helper.make_test_assets_dir("r2_p2")
	var loader: AssetBundleLoader = Helper.build_catalog_and_load(assets_dir, _failures)
	var anim_loader: AnimationBundleLoader = Helper.build_anim_loader(assets_dir, _failures)

	_test_item_7_containers_and_nested(loader)
	_test_item_8_hover_overlay()
	_test_item_9_ground_textures_and_clamp(assets_dir)
	_test_item_10_memory_and_leak_fixes(loader)
	_test_item_11_perf_halo_batch_and_entity_cull(loader, anim_loader)
	_test_item_12_fixed_6_slot_clothing(loader)

	LayeredObjectView.clear_shared_materials()
	if _failures.is_empty():
		print("R2_RENDER_AUDIO_FIXES_WORLD_OK")
		quit(0)
	else:
		print("R2_RENDER_AUDIO_FIXES_WORLD_FAILED: %d failure(s)" % _failures.size())
		quit(1)
