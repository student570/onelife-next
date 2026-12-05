class_name WorldViewChunks
extends RefCounted
## Chunk delta ingestion, far-chunk culling, hydration budget, and view pool draining for WorldView.

static func _free_detached_nodes(nodes: Array, in_exit_tree: bool) -> void:
	for n_v: Variant in nodes:
		if n_v is Node and is_instance_valid(n_v):
			var n: Node = n_v
			if n.get_parent() == null:
				n.free()
			elif not in_exit_tree:
				n.queue_free()
	nodes.clear()

static func free_pooled_views(wv: WorldView, in_exit_tree: bool = false) -> void:
	_free_detached_nodes(wv._view_pool, in_exit_tree)
	_free_detached_nodes(wv._pending_recycle_views, in_exit_tree)
	_free_detached_nodes(wv._pending_cull_queue, in_exit_tree)

static func clear_world(wv: WorldView) -> void:
	wv._ground_renderer.clear()
	for bucket: Dictionary in [wv._floor_nodes, wv._tile_nodes, wv._entity_nodes]:
		for n_v: Variant in bucket.values():
			if n_v is Node:
				var n: Node = n_v
				if is_instance_valid(n):
					n.queue_free()
	free_pooled_views(wv, false)
	wv._floor_nodes.clear()
	wv._tiles.clear()
	wv._tile_nodes.clear()
	wv._tile_contained_cache.clear()
	wv._chunk_tile_coords.clear()
	wv._chunk_floor_coords.clear()
	wv._hydrated_chunks.clear()
	wv._chunk_syncing_chunks.clear()
	wv._loaded_chunk_biomes.clear()
	wv._animated_tile_keys.clear()
	wv._moving_tiles.clear()
	wv._entities.clear()
	wv._entity_nodes.clear()
	wv._entity_last_tile.clear()
	wv._has_initial_entities = false
	wv._hydration_queue.clear()
	wv._has_cull_chunk = false
	wv._has_hover_tile = false
	wv._local_visual_queue.clear()
	wv._carried_eids_buf.clear()
	wv._finished_moving_tiles_buf.clear()
	wv._stale_animated_tiles_buf.clear()
	wv.local_entity_id = 0
	wv._vog_enabled = false
	wv._vog_pos = Vector2.ZERO
	wv._camera_paused = false
	wv._target_zoom = 1.0
	if wv._camera != null and is_instance_valid(wv._camera):
		wv._camera.position = Vector2.ZERO
		wv._camera.zoom = Vector2.ONE
		wv._camera.reset_smoothing()
	wv._queue_hover_redraw()

static func drain_cull_queue(wv: WorldView) -> void:
	if wv._pending_cull_queue.is_empty():
		return
	var processed: int = 0
	while not wv._pending_cull_queue.is_empty() and processed < WorldView.MAX_CULL_NODES_PER_FRAME:
		var node: Node = wv._pending_cull_queue.pop_back()
		processed += 1
		if node == null or not is_instance_valid(node):
			continue
		if node is LayeredObjectView:
			var lv: LayeredObjectView = node
			wv._release_object_view(lv)
		else:
			if node.get_parent() != null:
				node.get_parent().remove_child(node)
			node.queue_free()

static func drain_recycle_queue(wv: WorldView) -> void:
	if wv._pending_recycle_views.is_empty():
		return
	var start_usec: int = Time.get_ticks_usec()
	var processed: int = 0
	while not wv._pending_recycle_views.is_empty():
		var rv: LayeredObjectView = wv._pending_recycle_views.pop_back()
		wv._release_object_view(rv)
		processed += 1
		if processed >= 8 and (Time.get_ticks_usec() - start_usec) >= WorldView.RECYCLE_BUDGET_USEC:
			break

static func _active_cull_chunk(wv: WorldView) -> Vector2i:
	if wv._vog_enabled:
		var vt: Vector2i = Vector2i(roundi(wv._vog_pos.x / WorldView.TILE_SIZE), roundi(-wv._vog_pos.y / WorldView.TILE_SIZE))
		return ChunkHydrationQueue.tile_to_chunk(vt, WorldView.CHUNK_SIZE)
	if wv.local_entity_id > 0 and wv._entities.has(wv.local_entity_id):
		return ChunkHydrationQueue.tile_to_chunk(wv.get_local_tile_pos(), WorldView.CHUNK_SIZE)
	return wv._last_cull_chunk

static func _is_chunk_outside_cull(wv: WorldView, ck: Vector2i) -> bool:
	if not wv._vog_enabled and (wv.local_entity_id <= 0 or not wv._entities.has(wv.local_entity_id)):
		return false
	var center: Vector2i = _active_cull_chunk(wv)
	var limit: int = WorldView.CULL_RADIUS_CHUNKS if wv._vog_enabled else (WorldView.CULL_RADIUS_CHUNKS + 1)
	return maxi(absi(ck.x - center.x), absi(ck.y - center.y)) > limit

static func _has_biome_payload(biome_grid_raw: Variant, quads: Array) -> bool:
	if not quads.is_empty():
		return true
	if biome_grid_raw is PackedByteArray:
		var pb: PackedByteArray = biome_grid_raw
		return not pb.is_empty()
	if biome_grid_raw is Array:
		var ba: Array = biome_grid_raw
		return not ba.is_empty()
	return false

static func _enqueue_cull_node(wv: WorldView, raw_v: Variant) -> void:
	if raw_v is CanvasItem:
		var ci: CanvasItem = raw_v
		if is_instance_valid(ci):
			ci.visible = false
	if raw_v is Node:
		var nd: Node = raw_v
		if is_instance_valid(nd):
			wv._pending_cull_queue.append(nd)

static func _purge_chunk_tiles(wv: WorldView, ck: Vector2i, purge_queue: bool) -> void:
	if purge_queue:
		wv._hydration_queue.purge_chunk(ck, WorldView.CHUNK_SIZE)
	if wv._chunk_tile_coords.has(ck):
		var tcoords: Dictionary = wv._chunk_tile_coords[ck]
		for c_v: Variant in tcoords.keys():
			var c: Vector2i = c_v
			var _et: bool = wv._tiles.erase(c)
			var _ec: bool = wv._tile_contained_cache.erase(c)
			var _ea: bool = wv._animated_tile_keys.erase(c)
			var _em: bool = wv._moving_tiles.erase(c)
			if wv._tile_nodes.has(c):
				_enqueue_cull_node(wv, wv._tile_nodes[c])
				var _etn: bool = wv._tile_nodes.erase(c)
		var _ect: bool = wv._chunk_tile_coords.erase(ck)
	if wv._chunk_floor_coords.has(ck):
		var fcoords: Dictionary = wv._chunk_floor_coords[ck]
		for fc_v: Variant in fcoords.keys():
			var fc: Vector2i = fc_v
			if wv._floor_nodes.has(fc):
				_enqueue_cull_node(wv, wv._floor_nodes[fc])
				var _efn: bool = wv._floor_nodes.erase(fc)
		var _ecf: bool = wv._chunk_floor_coords.erase(ck)

static func apply_chunk_delta(wv: WorldView, msg: Dictionary) -> void:
	wv._ensure_layers()
	var has_chunk_key: bool = msg.has("chunk_x") and msg.has("chunk_y")
	var chunk_key: Vector2i = Vector2i(HudStatsBinder.safe_int(msg, "chunk_x", 0), HudStatsBinder.safe_int(msg, "chunk_y", 0))
	var quads: Array = wv._to_arr(msg.get("biome_quads", [])) if has_chunk_key else []
	var biome_grid_raw: Variant = msg.get("biome_grid", null) if has_chunk_key else null
	var has_biome_payload: bool = has_chunk_key and _has_biome_payload(biome_grid_raw, quads)
	if has_chunk_key and _is_chunk_outside_cull(wv, chunk_key):
		return
	if has_chunk_key:
		if has_biome_payload:
			_purge_chunk_tiles(wv, chunk_key, true)
			var _eh_rst: bool = wv._hydrated_chunks.erase(chunk_key)
			var _esync_rst: bool = wv._chunk_syncing_chunks.erase(chunk_key)
		var updated_biomes: bool = wv._ground_renderer.update_chunk(chunk_key, biome_grid_raw, quads, wv.asset_loader)
		if updated_biomes:
			var biome_bytes: PackedByteArray = wv._ground_renderer.get_chunk_biome_bytes(chunk_key)
			if not biome_bytes.is_empty():
				wv.chunk_biome_bytes_updated.emit(chunk_key.x, chunk_key.y, biome_bytes)
			var biome_arr: PackedInt32Array = wv._ground_renderer.get_chunk_biomes_int_array(chunk_key)
			if not biome_arr.is_empty():
				wv._loaded_chunk_biomes[chunk_key] = biome_arr
				wv.chunk_biomes_updated.emit(chunk_key.x, chunk_key.y, biome_arr)

	var tiles_arr: Array = wv._to_arr(msg.get("tiles", []))
	var sync_apply: bool = (not has_chunk_key) or tiles_arr.size() <= WorldView.SYNC_TILE_THRESHOLD
	var is_chunk_syncing: bool = has_chunk_key and wv._chunk_syncing_chunks.has(chunk_key)
	var is_hydrated: bool = has_chunk_key and wv._hydrated_chunks.has(chunk_key) and not is_chunk_syncing and sync_apply
	if has_chunk_key and not sync_apply:
		wv._chunk_syncing_chunks[chunk_key] = true

	var has_local: bool = wv.local_entity_id > 0 and wv._entities.has(wv.local_entity_id)
	var local_tile: Vector2i = wv.get_local_tile_pos() if has_local else Vector2i.ZERO
	var derived_chunks: Dictionary = {}
	var moving_deltas: Array[Dictionary] = []
	var regular_tiles: Array[Dictionary] = []

	for t_v: Variant in tiles_arr:
		var td: Dictionary = wv._to_dict(t_v)
		if WorldViewTiles.is_moving_tile_delta(td):
			moving_deltas.append(td)
		else:
			regular_tiles.append(td)

	if not moving_deltas.is_empty():
		var detached_by_from: Dictionary = {}
		for mtd: Dictionary in moving_deltas:
			var from_c: Vector2i = Vector2i(int(mtd["from_x"]), int(mtd["from_y"]))
			var to_c: Vector2i = Vector2i(int(mtd.get("x", 0)), int(mtd.get("y", 0)))
			if from_c != to_c and not detached_by_from.has(from_c):
				var snap: Dictionary = WorldViewTiles.detach_moving_source(wv, from_c, to_c)
				if not snap.is_empty():
					detached_by_from[from_c] = snap
		for mtd: Dictionary in moving_deltas:
			var tx_m: int = int(mtd.get("x", 0))
			var ty_m: int = int(mtd.get("y", 0))
			var coord_m: Vector2i = Vector2i(tx_m, ty_m)
			var from_c: Vector2i = Vector2i(int(mtd["from_x"]), int(mtd["from_y"]))
			var oid_m: int = int(mtd.get("object_id", 0))
			var floor_m: int = int(mtd.get("floor_id", 0))
			var dur_ms: int = int(mtd.get("move_duration_ms", 0))
			var facing_m: int = int(mtd.get("facing", 0))
			var dck_m: Vector2i = chunk_key if has_chunk_key else ChunkHydrationQueue.tile_to_chunk(coord_m, WorldView.CHUNK_SIZE)
			if _is_chunk_outside_cull(wv, dck_m):
				continue
			var m_hydrated: bool = is_hydrated
			if not has_chunk_key:
				m_hydrated = wv._hydrated_chunks.has(dck_m) and not wv._chunk_syncing_chunks.has(dck_m)
				derived_chunks[dck_m] = true
			wv._tiles[coord_m] = mtd
			wv._register_chunk_coord(wv._chunk_tile_coords, coord_m)
			wv._hydration_queue.remove_coord(coord_m)
			WorldViewTiles.refresh_floor_visual(wv, coord_m, floor_m)
			var snap_v: Variant = detached_by_from.get(from_c, {})
			var snap_d: Dictionary = snap_v if snap_v is Dictionary else {}
			if not snap_d.is_empty():
				var _ed: bool = detached_by_from.erase(from_c)
			WorldViewTiles.attach_moving_tile_visual(wv, from_c, coord_m, oid_m, dur_ms, facing_m, m_hydrated, snap_d, sync_apply)
			wv.tile_object_moved.emit(from_c, coord_m, oid_m)

	var culled_on_overflow: bool = false
	for td: Dictionary in regular_tiles:
		var tx: int = int(td.get("x", 0))
		var ty: int = int(td.get("y", 0))
		var oid: int = int(td.get("object_id", 0))
		var coord: Vector2i = Vector2i(tx, ty)
		var derived_ck: Vector2i = chunk_key if has_chunk_key else ChunkHydrationQueue.tile_to_chunk(coord, WorldView.CHUNK_SIZE)
		if _is_chunk_outside_cull(wv, derived_ck):
			continue
		wv._tiles[coord] = td
		wv._register_chunk_coord(wv._chunk_tile_coords, coord)
		var floor_id: int = int(td.get("floor_id", 0))
		var tile_hydrated: bool = is_hydrated
		if not has_chunk_key:
			tile_hydrated = wv._hydrated_chunks.has(derived_ck) and not wv._chunk_syncing_chunks.has(derived_ck)
			derived_chunks[derived_ck] = true
		if sync_apply:
			var had_node: bool = wv._tile_nodes.has(coord)
			wv._hydration_queue.remove_coord(coord)
			var _em: bool = wv._moving_tiles.erase(coord)
			WorldViewTiles.refresh_floor_visual(wv, coord, floor_id)
			WorldViewTiles.refresh_tile_visual(wv, coord, oid, tile_hydrated or had_node, true)
		else:
			var priority_near: bool = has_local and coord.distance_squared_to(local_tile) <= WorldView.NEAR_PRIORITY_RADIUS_SQ
			if not wv._hydration_queue.enqueue(coord, oid, 0, false, false, floor_id, priority_near):
				var ck_ov: Vector2i = chunk_key if has_chunk_key else ChunkHydrationQueue.tile_to_chunk(coord, WorldView.CHUNK_SIZE)
				if not culled_on_overflow:
					culled_on_overflow = true
					_force_cull_far_chunks_for_overflow(wv)
				if wv._tiles.has(coord) and not wv._hydration_queue.enqueue(coord, oid, 0, false, false, floor_id, priority_near):
					wv._hydration_queue.mark_overflow_chunk(ck_ov)
					wv._chunk_syncing_chunks[ck_ov] = true
	_requeue_evicted_chunks(wv)

	if has_chunk_key:
		var has_biome_key: bool = msg.has("biome_grid") or msg.has("biome_quads")
		if sync_apply and not wv._chunk_syncing_chunks.has(chunk_key) and (not has_biome_key or has_biome_payload or wv._loaded_chunk_biomes.has(chunk_key)):
			wv._hydrated_chunks[chunk_key] = true
	else:
		for dck_v: Variant in derived_chunks.keys():
			var dck: Vector2i = dck_v
			if not wv._chunk_syncing_chunks.has(dck) and wv._loaded_chunk_biomes.has(dck):
				wv._hydrated_chunks[dck] = true

static func maybe_cull_far_chunks(wv: WorldView) -> void:
	var p_chunk: Vector2i = Vector2i.ZERO
	if wv._vog_enabled:
		p_chunk = _active_cull_chunk(wv)
	elif wv.local_entity_id > 0 and wv._entities.has(wv.local_entity_id):
		p_chunk = ChunkHydrationQueue.tile_to_chunk(wv.get_local_tile_pos(), WorldView.CHUNK_SIZE)
	else:
		return
	if not wv._has_cull_chunk or p_chunk != wv._last_cull_chunk:
		wv._has_cull_chunk = true
		wv._last_cull_chunk = p_chunk
		cull_far_chunks(wv, p_chunk)

static func cull_far_chunks(wv: WorldView, center_chunk: Vector2i) -> void:
	wv._has_cull_chunk = true
	wv._last_cull_chunk = center_chunk
	var candidate_chunks: Dictionary = wv._hydrated_chunks.duplicate()
	for sck_v: Variant in wv._chunk_syncing_chunks:
		candidate_chunks[sck_v] = true
	for bck_v: Variant in wv._loaded_chunk_biomes:
		candidate_chunks[bck_v] = true
	for tck_v: Variant in wv._chunk_tile_coords:
		candidate_chunks[tck_v] = true
	for fck_v: Variant in wv._chunk_floor_coords:
		candidate_chunks[fck_v] = true
	var unload_set: Dictionary = wv._hydration_queue.collect_far_chunks(center_chunk, WorldView.CULL_RADIUS_CHUNKS, candidate_chunks)
	if unload_set.is_empty():
		return
	wv._hydration_queue.purge_chunks_set(unload_set, WorldView.CHUNK_SIZE)
	wv._ground_renderer.cull_chunks(unload_set)
	for ck_v: Variant in unload_set.keys():
		var ck: Vector2i = ck_v
		var _eh: bool = wv._hydrated_chunks.erase(ck)
		var _es: bool = wv._chunk_syncing_chunks.erase(ck)
		var _eb: bool = wv._loaded_chunk_biomes.erase(ck)
		_purge_chunk_tiles(wv, ck, false)

static func _force_cull_far_chunks_for_overflow(wv: WorldView) -> void:
	if wv._vog_enabled:
		cull_far_chunks(wv, _active_cull_chunk(wv))
	elif wv.local_entity_id > 0 and wv._entities.has(wv.local_entity_id):
		cull_far_chunks(wv, ChunkHydrationQueue.tile_to_chunk(wv.get_local_tile_pos(), WorldView.CHUNK_SIZE))

static func _get_view_oid(raw_node: Variant) -> int:
	if raw_node is LayeredObjectView and is_instance_valid(raw_node):
		var lv: LayeredObjectView = raw_node
		return lv.object_id
	return 0

static func _requeue_evicted_chunks(wv: WorldView) -> void:
	for ev_c: Vector2i in wv._hydration_queue.drain_evicted_coords():
		if wv._tiles.has(ev_c):
			var ev_ck: Vector2i = ChunkHydrationQueue.tile_to_chunk(ev_c, WorldView.CHUNK_SIZE)
			wv._hydration_queue.mark_overflow_chunk(ev_ck)
			wv._chunk_syncing_chunks[ev_ck] = true

static func _refill_overflow_chunks(wv: WorldView) -> void:
	if not wv._hydration_queue.has_overflow_chunks() or wv._hydration_queue.remaining_capacity() <= 0:
		return
	var has_local: bool = wv.local_entity_id > 0 and wv._entities.has(wv.local_entity_id)
	var local_tile: Vector2i = wv.get_local_tile_pos() if has_local else Vector2i.ZERO
	for ck: Vector2i in wv._hydration_queue.get_overflow_chunk_keys():
		if not wv._chunk_tile_coords.has(ck):
			wv._hydration_queue.erase_overflow_chunk(ck)
			continue
		var tcoords: Dictionary = wv._chunk_tile_coords[ck]
		var all_done: bool = true
		for c_v: Variant in tcoords.keys():
			var coord: Vector2i = c_v
			if wv._hydration_queue.has_coord(coord) or not wv._tiles.has(coord):
				continue
			var td: Dictionary = wv._to_dict(wv._tiles[coord])
			var oid: int = HudStatsBinder.safe_int(td, "object_id", 0)
			var floor_id: int = HudStatsBinder.safe_int(td, "floor_id", 0)
			var raw_tn: Variant = wv._tile_nodes.get(coord, null)
			var has_tile_node: bool = raw_tn != null and is_instance_valid(raw_tn)
			var node_oid: int = _get_view_oid(raw_tn)
			var needs_tile: bool = (oid > 0 and (not has_tile_node or node_oid != oid or WorldViewTiles.has_contained_mismatch(wv, coord, oid, td))) or (oid <= 0 and has_tile_node)
			var raw_fn: Variant = wv._floor_nodes.get(coord, null)
			var has_floor_node: bool = raw_fn != null and is_instance_valid(raw_fn)
			var floor_node_oid: int = _get_view_oid(raw_fn)
			var needs_floor: bool = (floor_id > 0 and (not has_floor_node or floor_node_oid != floor_id)) or (floor_id <= 0 and has_floor_node)
			if not needs_tile and not needs_floor:
				continue
			var priority_near: bool = has_local and coord.distance_squared_to(local_tile) <= WorldView.NEAR_PRIORITY_RADIUS_SQ
			if not wv._hydration_queue.enqueue(coord, oid, 0, false, false, floor_id, priority_near):
				all_done = false
				break
		if all_done:
			wv._hydration_queue.erase_overflow_chunk(ck)
		else:
			break
	_requeue_evicted_chunks(wv)

static func process_hydration_budget(wv: WorldView) -> void:
	_refill_overflow_chunks(wv)
	if wv._hydration_queue.pending_count() <= 0:
		if not wv._chunk_syncing_chunks.is_empty():
			for sck_v: Variant in wv._chunk_syncing_chunks.keys():
				var sck: Vector2i = sck_v
				if not wv._hydration_queue.is_overflow_chunk(sck):
					wv._hydrated_chunks[sck] = true
					var _esck0: bool = wv._chunk_syncing_chunks.erase(sck)
		return
	var start_usec: int = Time.get_ticks_usec()
	var processed: int = 0
	while wv._hydration_queue.pending_count() > 0:
		var job: Dictionary = wv._hydration_queue.pop_one()
		if job.is_empty():
			break
		var coord: Vector2i = job["coord"]
		WorldViewTiles.refresh_floor_visual(wv, coord, int(job.get("floor_id", 0)))
		WorldViewTiles.refresh_tile_visual(wv, coord, int(job["oid"]), bool(job["is_hydrated"]), true)
		processed += 1
		if processed >= 1 and (Time.get_ticks_usec() - start_usec) >= WorldView.HYDRATE_BUDGET_USEC:
			break
	_refill_overflow_chunks(wv)
	if not wv._chunk_syncing_chunks.is_empty():
		var pending_chunks: Dictionary = wv._hydration_queue.collect_pending_chunks(WorldView.CHUNK_SIZE)
		for sck_v: Variant in wv._chunk_syncing_chunks.keys():
			var sck: Vector2i = sck_v
			if not pending_chunks.has(sck) and not wv._hydration_queue.is_overflow_chunk(sck):
				wv._hydrated_chunks[sck] = true
				var _esck: bool = wv._chunk_syncing_chunks.erase(sck)
