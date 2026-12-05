extends SceneTree

var _failed: int = 0


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed += 1
		push_error("FAIL: " + msg)


func _make_biome_grid(biome_val: int = 1) -> PackedByteArray:
	var b: PackedByteArray = PackedByteArray()
	var _r: int = b.resize(1024)
	b.fill(biome_val)
	return b


func _make_tile(x: int, y: int, oid: int, floor_id: int = 0) -> Dictionary:
	return {
		"x": x,
		"y": y,
		"object_id": oid,
		"floor_id": floor_id,
		"contained_ids": [],
		"contained_etas_ms": [],
		"contained_sub_ids": [],
		"decay_eta_ms": 0,
		"metadata_id": 0,
	}


func _make_chunk_batch(cx: int, cy: int, tiles: Array, include_biome: bool = true) -> Dictionary:
	var msg: Dictionary = {
		"chunk_x": cx,
		"chunk_y": cy,
		"tiles": tiles,
	}
	if include_biome:
		msg["biome_grid"] = _make_biome_grid(absi(cx + cy) % 7)
	else:
		msg["biome_grid"] = PackedByteArray()
	return msg


func _set_player_chunk(wv: WorldView, cx: int, cy: int) -> void:
	wv.local_entity_id = 1
	wv._entities[1] = {
		"entity_id": 1,
		"x": float(cx * 32 + 16),
		"y": float(cy * 32 + 16),
		"speed_mult": 1.0,
	}


func _pump_world(wv: WorldView, frames: int) -> void:
	for _i: int in range(frames):
		wv._process(0.016)


func _initialize() -> void:
	_test_reentry_full_snapshot_clears_ghost_tiles_and_nodes()
	_test_multi_batch_full_snapshot_preserves_continuation_slices()
	_test_non_vog_rejects_late_out_of_cull_chunks()
	_test_hydration_queue_tombstone_compaction()
	_test_small_delta_without_biome_does_not_mark_hydrated()
	_test_r3_p1_2_normal_teleport_order_renders_and_hydrates()
	_test_r3_p1_2_multihop_teleport_rejects_stale_far_snapshot()
	_test_r3_p1_2_vog_disable_rejects_late_far_snapshot()
	_test_r2_p2_6_reentry_full_snapshot_clears_hydrated_until_drain()
	if _failed > 0:
		print("R9 CLIENT CHUNK SYNC TESTS FAILED: %d" % _failed)
		quit(1)
	else:
		print("R9 CLIENT CHUNK SYNC TESTS PASSED")
		quit(0)


func _test_reentry_full_snapshot_clears_ghost_tiles_and_nodes() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	_set_player_chunk(wv, 0, 0)
	WorldViewChunks.maybe_cull_far_chunks(wv)

	var init_tiles: Array = []
	for i: int in range(20):
		init_tiles.append(_make_tile(5 + i, 5, 31, 100 if i < 5 else 0))
	wv.apply_chunk_delta(_make_chunk_batch(0, 0, init_tiles, true))
	_pump_world(wv, 25)
	_assert(wv._tiles.size() == 20, "initial chunk should load 20 tiles")
	_assert(wv._tile_nodes.size() == 20, "initial chunk should instantiate 20 tile nodes")
	_assert(wv._floor_nodes.size() == 5, "initial chunk should instantiate 5 floor nodes")

	# Move to (2,0): within CULL_RADIUS_CHUNKS=2 so client retains (0,0)
	_set_player_chunk(wv, 2, 0)
	WorldViewChunks.maybe_cull_far_chunks(wv)
	_assert(wv._hydrated_chunks.has(Vector2i(0, 0)), "chunk (0,0) retained at distance 2")

	# Return to (1,0): server re-sends full snapshot with only 5 remaining objects & 2 floors
	_set_player_chunk(wv, 1, 0)
	WorldViewChunks.maybe_cull_far_chunks(wv)
	var reentry_tiles: Array = []
	for i: int in range(5):
		reentry_tiles.append(_make_tile(5 + i, 5, 31, 100 if i < 2 else 0))
	wv.apply_chunk_delta(_make_chunk_batch(0, 0, reentry_tiles, true))
	_pump_world(wv, 25)
	_assert(wv._tiles.size() == 5, "re-entry full snapshot must clear 15 ghost tiles, got %d" % wv._tiles.size())
	_assert(wv._tile_nodes.size() == 5, "re-entry full snapshot must clear 15 ghost nodes, got %d" % wv._tile_nodes.size())
	_assert(wv._floor_nodes.size() == 2, "re-entry full snapshot must clear 3 ghost floor nodes, got %d" % wv._floor_nodes.size())

	# Empty full snapshot (tiles=[]) must clear all remaining tiles in chunk
	wv.apply_chunk_delta(_make_chunk_batch(0, 0, [], true))
	_pump_world(wv, 10)
	_assert(wv._tiles.is_empty(), "empty full snapshot must leave 0 tiles, got %d" % wv._tiles.size())
	_assert(wv._tile_nodes.is_empty(), "empty full snapshot must leave 0 tile nodes, got %d" % wv._tile_nodes.size())

	wv.clear_world()
	root.remove_child(wv)
	wv.free()


func _test_multi_batch_full_snapshot_preserves_continuation_slices() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	_set_player_chunk(wv, 0, 0)
	WorldViewChunks.maybe_cull_far_chunks(wv)

	# Seed an old stale tile at (29, 29)
	wv.apply_chunk_delta(_make_chunk_batch(0, 0, [_make_tile(29, 29, 31)], true))
	_pump_world(wv, 5)
	_assert(wv._tiles.has(Vector2i(29, 29)), "stale tile seeded")

	# Multi-batch full snapshot: batch 1 carries biome_grid (clears stale), batch 2 has no biome_grid (appends)
	var slice1: Array = []
	var slice2: Array = []
	for i: int in range(10):
		slice1.append(_make_tile(i, 1, 31))
		slice2.append(_make_tile(i, 2, 33))
	wv.apply_chunk_delta(_make_chunk_batch(0, 0, slice1, true))
	wv.apply_chunk_delta(_make_chunk_batch(0, 0, slice2, false))
	_pump_world(wv, 25)
	_assert(not wv._tiles.has(Vector2i(29, 29)), "stale tile (29,29) must be cleared on batch 1")
	_assert(wv._tiles.size() == 20, "multi-batch continuation must preserve all 20 tiles, got %d" % wv._tiles.size())

	wv.clear_world()
	root.remove_child(wv)
	wv.free()


func _test_non_vog_rejects_late_out_of_cull_chunks() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	wv._vog_enabled = false

	# Before local entity is initialized, incoming chunks must NOT be rejected
	wv.apply_chunk_delta(_make_chunk_batch(5, 5, [_make_tile(5 * 32 + 1, 5 * 32 + 1, 31)], true))
	_assert(wv._tiles.size() == 1, "chunk before local entity init must be accepted")
	wv.clear_world()

	# Once local entity is at (10,10), far incremental deltas (without biome) must be rejected immediately
	_set_player_chunk(wv, 10, 10)
	WorldViewChunks.maybe_cull_far_chunks(wv)
	for cx: int in range(8):
		wv.apply_chunk_delta(_make_chunk_batch(cx, 0, [_make_tile(cx * 32 + 1, 1, 31)], false))
	_pump_world(wv, 5)
	_assert(wv._tiles.is_empty(), "non-VoG late far incremental deltas must be rejected, got %d tiles" % wv._tiles.size())
	_assert(wv._ground_renderer.get_chunk_count() == 0, "non-VoG late far incremental deltas must not create ground sprites")
	_assert(wv._hydrated_chunks.is_empty(), "non-VoG late far incremental deltas must not mark hydrated")

	# Nearby chunk (9, 10) within CULL_RADIUS_CHUNKS=2 must still be accepted
	wv.apply_chunk_delta(_make_chunk_batch(9, 10, [_make_tile(9 * 32 + 1, 10 * 32 + 1, 31)], true))
	_assert(wv._tiles.size() == 1, "nearby chunk (9,10) must be accepted")

	wv.clear_world()
	root.remove_child(wv)
	wv.free()


func _test_hydration_queue_tombstone_compaction() -> void:
	var q: ChunkHydrationQueue = ChunkHydrationQueue.new()
	var _a1: bool = q.enqueue(Vector2i(9999, 9999), 31, 1, true, false, 0, false)
	for i: int in range(5000):
		var c: Vector2i = Vector2i(i % 64, int(i / 64) % 64)
		var _ok: bool = q.enqueue(c, 31, 1, true, false, 0, true)
		q.remove_coord(c)
	_assert(q.pending_count() == 1, "anchor job must remain intact after remove_coord cycles")
	_assert(
		q._near_order.size() + q._far_order.size() <= ChunkHydrationQueue.COMPACT_THRESHOLD,
		"tombstones after remove_coord must stay bounded, got %d" % (q._near_order.size() + q._far_order.size())
	)

	var q2: ChunkHydrationQueue = ChunkHydrationQueue.new()
	var _a2: bool = q2.enqueue(Vector2i(9999, 9999), 31, 1, true, false, 0, false)
	for _r: int in range(50):
		for tx: int in range(32):
			for ty: int in range(4):
				var c2: Vector2i = Vector2i(tx, ty)
				var _ok1: bool = q2.enqueue(c2, 31, 1, true, false, 0, false)
				var _ok2: bool = q2.enqueue(c2, 31, 1, true, false, 0, true)
		q2.purge_chunk(Vector2i(0, 0), 32)
	_assert(q2.pending_count() == 1, "anchor job must remain intact after purge_chunk cycles")
	_assert(
		q2._near_order.size() + q2._far_order.size() <= ChunkHydrationQueue.COMPACT_THRESHOLD,
		"tombstones after purge_chunk must stay bounded, got %d" % (q2._near_order.size() + q2._far_order.size())
	)


func _test_small_delta_without_biome_does_not_mark_hydrated() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	_set_player_chunk(wv, 5, 5)
	wv.apply_chunk_delta(_make_chunk_batch(5, 5, [_make_tile(5 * 32 + 1, 5 * 32 + 1, 31)], false))
	_assert(not wv._hydrated_chunks.has(Vector2i(5, 5)), "biome-less small delta must not mark chunk hydrated")

	wv.apply_chunk_delta(_make_chunk_batch(5, 5, [_make_tile(5 * 32 + 1, 5 * 32 + 1, 31)], true))
	_assert(wv._hydrated_chunks.has(Vector2i(5, 5)), "full snapshot with biome must mark chunk hydrated")

	wv.clear_world()
	root.remove_child(wv)
	wv.free()


func _test_r3_p1_2_normal_teleport_order_renders_and_hydrates() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	_set_player_chunk(wv, 0, 0)
	WorldViewChunks.maybe_cull_far_chunks(wv)
	wv.apply_chunk_delta(_make_chunk_batch(0, 0, [_make_tile(5, 5, 31)], true))
	_pump_world(wv, 5)

	# Normal teleport order: EntityDeltaBatch moves player to (10,10) before ChunkDeltaBatch(10,10)
	wv.apply_entity_delta({
		"entities": [{"entity_id": 1, "x": 325.0, "y": 325.0, "speed_mult": 1.0}],
		"removed_ids": [],
	})
	WorldViewChunks.maybe_cull_far_chunks(wv)
	var tp_tiles: Array = [_make_tile(320, 320, 31), _make_tile(321, 320, 31), _make_tile(322, 320, 31)]
	wv.apply_chunk_delta(_make_chunk_batch(10, 10, tp_tiles, true))
	_pump_world(wv, 10)
	_assert(wv._ground_renderer.get_chunk_count() == 1, "R3-P1-2: teleport target chunk (10,10) must render ground sprite")
	_assert(wv._loaded_chunk_biomes.has(Vector2i(10, 10)), "R3-P1-2: teleport target chunk (10,10) biome must be loaded")
	_assert(wv._tiles.size() == 3 and wv._tile_nodes.size() == 3, "R3-P1-2: teleport target chunk tiles must render")
	_assert(wv._hydrated_chunks.has(Vector2i(10, 10)), "R3-P1-2: teleport target chunk must be marked hydrated")

	wv.clear_world()
	root.remove_child(wv)
	wv.free()


func _test_r3_p1_2_multihop_teleport_rejects_stale_far_snapshot() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	_set_player_chunk(wv, 0, 0)
	WorldViewChunks.maybe_cull_far_chunks(wv)
	wv.apply_chunk_delta(_make_chunk_batch(0, 0, [_make_tile(5, 5, 31)], true))
	_pump_world(wv, 5)

	# Multi-hop teleport: A(0,0) -> B(10,10) -> C(30,30)
	wv.apply_entity_delta({
		"entities": [{"entity_id": 1, "x": 325.0, "y": 325.0, "speed_mult": 1.0}],
		"removed_ids": [],
	})
	WorldViewChunks.maybe_cull_far_chunks(wv)
	wv.apply_entity_delta({
		"entities": [{"entity_id": 1, "x": 965.0, "y": 965.0, "speed_mult": 1.0}],
		"removed_ids": [],
	})
	WorldViewChunks.maybe_cull_far_chunks(wv)
	var c_tiles: Array = [_make_tile(961, 961, 31), _make_tile(962, 961, 31)]
	wv.apply_chunk_delta(_make_chunk_batch(30, 30, c_tiles, true))
	_pump_world(wv, 10)

	# Stale full snapshot from intermediate hop B(10,10) arrives while stationary at C(30,30)
	var stale_b_tiles: Array = []
	for i: int in range(6):
		stale_b_tiles.append(_make_tile(320 + i, 320, 31))
	wv.apply_chunk_delta(_make_chunk_batch(10, 10, stale_b_tiles, true))
	_pump_world(wv, 60)

	var b_ck: Vector2i = Vector2i(10, 10)
	_assert(wv._ground_renderer.get_chunk_count() == 1, "R3-P1-2: stale B(10,10) must not leak ground mesh, got %d" % wv._ground_renderer.get_chunk_count())
	_assert(wv._ground_renderer.get_chunk_biome_bytes(b_ck).is_empty(), "R3-P1-2: stale B(10,10) ground bytes must be empty")
	_assert(not wv._loaded_chunk_biomes.has(b_ck), "R3-P1-2: stale B(10,10) must not leak loaded biomes")
	_assert(not wv._hydrated_chunks.has(b_ck), "R3-P1-2: stale B(10,10) must not leak _hydrated_chunks")
	_assert(not wv._chunk_tile_coords.has(b_ck), "R3-P1-2: stale B(10,10) must not leak _chunk_tile_coords")
	_assert(wv._tiles.size() == 2 and wv._tile_nodes.size() == 2, "R3-P1-2: stale B(10,10) must leak 0 tiles/nodes")

	wv.clear_world()
	root.remove_child(wv)
	wv.free()


func _test_r3_p1_2_vog_disable_rejects_late_far_snapshot() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	_set_player_chunk(wv, 0, 0)
	WorldViewChunks.maybe_cull_far_chunks(wv)
	wv.apply_chunk_delta(_make_chunk_batch(0, 0, [_make_tile(5, 5, 31)], true))
	_pump_world(wv, 5)

	# Enable VoG and pan to (10,10), then disable VoG back to player at (0,0)
	wv.set_vog_state({"enabled": true, "center_x": 325.0, "center_y": 325.0})
	wv.set_vog_state({"enabled": false, "center_x": 16.0, "center_y": 16.0})
	WorldViewChunks.maybe_cull_far_chunks(wv)

	# Late full snapshot for far chunk (11,11) arrives after VoG is disabled
	var late_vog_tiles: Array = []
	for i: int in range(5):
		late_vog_tiles.append(_make_tile(11 * 32 + i, 11 * 32 + 1, 31))
	wv.apply_chunk_delta(_make_chunk_batch(11, 11, late_vog_tiles, true))
	_pump_world(wv, 20)

	var far_ck: Vector2i = Vector2i(11, 11)
	_assert(wv._ground_renderer.get_chunk_count() == 0, "R3-P1-2: post-VoG late (11,11) must not leak ground mesh, got %d" % wv._ground_renderer.get_chunk_count())
	_assert(wv._ground_renderer.get_chunk_biome_bytes(far_ck).is_empty(), "R3-P1-2: post-VoG late (11,11) ground bytes must be empty")
	_assert(not wv._loaded_chunk_biomes.has(far_ck), "R3-P1-2: post-VoG late (11,11) must not leak loaded biomes")
	_assert(not wv._hydrated_chunks.has(far_ck), "R3-P1-2: post-VoG late (11,11) must not leak _hydrated_chunks")
	_assert(not wv._chunk_tile_coords.has(far_ck), "R3-P1-2: post-VoG late (11,11) must not leak _chunk_tile_coords")
	_assert(wv._tiles.is_empty() and wv._tile_nodes.is_empty(), "R3-P1-2: post-VoG late (11,11) must leak 0 tiles/nodes")

	wv.clear_world()
	root.remove_child(wv)
	wv.free()


func _test_r2_p2_6_reentry_full_snapshot_clears_hydrated_until_drain() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	_set_player_chunk(wv, 0, 0)
	WorldViewChunks.maybe_cull_far_chunks(wv)
	wv.apply_chunk_delta(_make_chunk_batch(0, 0, [_make_tile(1, 1, 31)], true))
	_assert(wv._hydrated_chunks.has(Vector2i(0, 0)), "R2-P2-6: initial chunk hydrated")

	# Re-entry with >SYNC_TILE_THRESHOLD (20) tiles must erase _hydrated_chunks until queue drains
	var big_tiles: Array = []
	for i: int in range(24):
		big_tiles.append(_make_tile(i, 2, 31))
	wv.apply_chunk_delta(_make_chunk_batch(0, 0, big_tiles, true))
	_assert(not wv._hydrated_chunks.has(Vector2i(0, 0)), "R2-P2-6: re-entry full snapshot must clear stale _hydrated_chunks while syncing")
	_assert(wv._chunk_syncing_chunks.has(Vector2i(0, 0)), "R2-P2-6: re-entry chunk must enter _chunk_syncing_chunks")
	_pump_world(wv, 30)
	_assert(wv._hydrated_chunks.has(Vector2i(0, 0)), "R2-P2-6: chunk must re-enter _hydrated_chunks after drain completes")
	_assert(wv._tiles.size() == 24 and wv._tile_nodes.size() == 24, "R2-P2-6: all 24 re-entry tiles must hydrate cleanly")

	wv.clear_world()
	root.remove_child(wv)
	wv.free()
