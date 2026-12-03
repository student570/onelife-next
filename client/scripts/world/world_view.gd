class_name WorldView
extends Node2D
## 3-layer 2D world renderer: GroundLayer (-10), TileLayer (0, y_sort), EntityLayer (0, y_sort).

signal tile_object_moved(from_coord: Vector2i, to_coord: Vector2i, oid: int)
signal chunk_biomes_updated(cx: int, cy: int, biomes: PackedInt32Array)

const TILE_SIZE: float = 48.0
const CHUNK_SIZE: int = 32
const HYDRATE_BUDGET_USEC: int = 2500
const RECYCLE_BUDGET_USEC: int = 1000
const SYNC_TILE_THRESHOLD: int = 16
const CULL_RADIUS_CHUNKS: int = 2
const MOVE_INTERP_SPEED_TPS: float = 4.0
const SNAP_DISTANCE_TILES: float = 4.0
const NEAR_PRIORITY_RADIUS_SQ: int = 256
const MAX_VIEW_POOL_SIZE: int = 512
const ANIM_VISIBLE_RADIUS_TILES: int = 28
const ZOOM_MIN: float = 0.55
const ZOOM_MAX: float = 1.8

var asset_loader: AssetBundleLoader = null
var anim_loader: AnimationBundleLoader = null
var audio_manager: AudioManager = null
var local_entity_id: int = 0

var _ground_layer: Node2D = null
var _hover_overlay: Node2D = null
var _tile_layer: Node2D = null
var _entity_layer: Node2D = null
var _ground_renderer: GroundRenderer = GroundRenderer.new()
var _tiles: Dictionary = {}
var _tile_nodes: Dictionary = {}
var _tile_contained_cache: Dictionary = {}
var _floor_nodes: Dictionary = {}
var _chunk_tile_coords: Dictionary = {}
var _chunk_floor_coords: Dictionary = {}
var _hydrated_chunks: Dictionary = {}
var _chunk_syncing_chunks: Dictionary = {}
var _loaded_chunk_biomes: Dictionary = {}
var _animated_tile_keys: Dictionary = {}
var _moving_tiles: Dictionary = {}
var _view_pool: Array[LayeredObjectView] = []
var _pending_recycle_views: Array[LayeredObjectView] = []

var _entities: Dictionary = {}
var _entity_nodes: Dictionary = {}
var _entity_last_tile: Dictionary = {}
var _has_initial_entities: bool = false
var _camera: Camera2D = null
var _vog_enabled: bool = false
var _vog_pos: Vector2 = Vector2.ZERO
var _camera_paused: bool = false
var _target_zoom: float = 1.0
var _hydration_queue: ChunkHydrationQueue = ChunkHydrationQueue.new()
var _last_cull_chunk: Vector2i = Vector2i.ZERO
var _has_cull_chunk: bool = false
var _hover_highlight_enabled: bool = true
var _hover_tile: Vector2i = Vector2i.ZERO
var _has_hover_tile: bool = false


func _ready() -> void:
	y_sort_enabled = true
	_ensure_layers()
	_camera = Camera2D.new()
	_camera.enabled = true
	_camera.position_smoothing_enabled = false
	add_child(_camera)
	_hover_highlight_enabled = ClientSettings.get_int("showMouseOverHighlights", 1) != 0


func _exit_tree() -> void:
	_free_pooled_views(true)


func _on_hover_overlay_draw() -> void:
	if _hover_overlay == null or not is_instance_valid(_hover_overlay):
		return
	if not _hover_highlight_enabled or not _has_hover_tile:
		return
	var center: Vector2 = Vector2(float(_hover_tile.x), -float(_hover_tile.y)) * TILE_SIZE
	var rect: Rect2 = Rect2(center - Vector2(TILE_SIZE * 0.5, TILE_SIZE * 0.5), Vector2(TILE_SIZE, TILE_SIZE))
	_hover_overlay.draw_rect(rect, Color(1.0, 0.92, 0.55, 0.14), true)
	_hover_overlay.draw_rect(rect, Color(1.0, 0.92, 0.55, 0.65), false, 2.0)


func _queue_hover_redraw() -> void:
	if _hover_overlay != null and is_instance_valid(_hover_overlay):
		_hover_overlay.queue_redraw()


func set_hover_highlight_enabled(enabled: bool) -> void:
	_hover_highlight_enabled = enabled
	_queue_hover_redraw()


func is_hover_highlight_enabled() -> bool:
	return _hover_highlight_enabled


func set_hover_tile(tile: Vector2i, active: bool = true) -> void:
	if _has_hover_tile == active and (not active or _hover_tile == tile):
		return
	_has_hover_tile = active
	_hover_tile = tile
	_queue_hover_redraw()


func get_loaded_chunk_biomes() -> Dictionary:
	return _loaded_chunk_biomes.duplicate()


func _ensure_layers() -> void:
	y_sort_enabled = true
	if _ground_layer == null or not is_instance_valid(_ground_layer):
		_ground_layer = Node2D.new()
		_ground_layer.name = "GroundLayer"
		_ground_layer.z_index = -10
		add_child(_ground_layer)
	_ground_renderer.configure(_ground_layer)
	if _hover_overlay == null or not is_instance_valid(_hover_overlay):
		_hover_overlay = Node2D.new()
		_hover_overlay.name = "HoverOverlay"
		_hover_overlay.z_index = -5
		var _ce_hover: int = _hover_overlay.draw.connect(_on_hover_overlay_draw)
		add_child(_hover_overlay)
	if _tile_layer == null or not is_instance_valid(_tile_layer):
		_tile_layer = Node2D.new()
		_tile_layer.name = "TileLayer"
		_tile_layer.z_index = 0
		_tile_layer.y_sort_enabled = true
		add_child(_tile_layer)
	if _entity_layer == null or not is_instance_valid(_entity_layer):
		_entity_layer = Node2D.new()
		_entity_layer.name = "EntityLayer"
		_entity_layer.z_index = 0
		_entity_layer.y_sort_enabled = true
		add_child(_entity_layer)


func _free_pooled_views(in_exit_tree: bool = false) -> void:
	for pv: LayeredObjectView in _view_pool:
		if is_instance_valid(pv):
			if pv.get_parent() == null:
				pv.free()
			elif not in_exit_tree:
				pv.queue_free()
	_view_pool.clear()
	for rv: LayeredObjectView in _pending_recycle_views:
		if is_instance_valid(rv):
			if rv.get_parent() == null:
				rv.free()
			elif not in_exit_tree:
				rv.queue_free()
	_pending_recycle_views.clear()


func clear_world() -> void:
	_ground_renderer.clear()
	for fn_v: Variant in _floor_nodes.values():
		if fn_v is Node:
			var n: Node = fn_v
			if is_instance_valid(n):
				n.queue_free()
	for sp_v: Variant in _tile_nodes.values():
		if sp_v is Node:
			var n: Node = sp_v
			if is_instance_valid(n):
				n.queue_free()
	for en_v: Variant in _entity_nodes.values():
		if en_v is Node:
			var n: Node = en_v
			if is_instance_valid(n):
				n.queue_free()
	_free_pooled_views(false)
	_floor_nodes.clear()
	_tiles.clear()
	_tile_nodes.clear()
	_tile_contained_cache.clear()
	_chunk_tile_coords.clear()
	_chunk_floor_coords.clear()
	_hydrated_chunks.clear()
	_chunk_syncing_chunks.clear()
	_loaded_chunk_biomes.clear()
	_animated_tile_keys.clear()
	_moving_tiles.clear()
	_entities.clear()
	_entity_nodes.clear()
	_entity_last_tile.clear()
	_has_initial_entities = false
	_hydration_queue.clear()
	_has_cull_chunk = false
	_has_hover_tile = false
	local_entity_id = 0
	_vog_enabled = false
	_vog_pos = Vector2.ZERO
	_camera_paused = false
	_target_zoom = 1.0
	if _camera != null and is_instance_valid(_camera):
		_camera.position = Vector2.ZERO
		_camera.zoom = Vector2.ONE
	_queue_hover_redraw()


func _to_dict(v: Variant) -> Dictionary:
	if v is Dictionary:
		var d: Dictionary = v
		return d
	return {}


func _to_arr(v: Variant) -> Array:
	if v is Array:
		var a: Array = v
		return a
	return []


func _register_chunk_coord(chunk_index: Dictionary, coord: Vector2i) -> void:
	var ck: Vector2i = ChunkHydrationQueue.tile_to_chunk(coord, CHUNK_SIZE)
	if not chunk_index.has(ck):
		chunk_index[ck] = {}
	var bucket: Dictionary = chunk_index[ck]
	bucket[coord] = true


func _unregister_chunk_coord(chunk_index: Dictionary, coord: Vector2i) -> void:
	var ck: Vector2i = ChunkHydrationQueue.tile_to_chunk(coord, CHUNK_SIZE)
	if not chunk_index.has(ck):
		return
	var bucket: Dictionary = chunk_index[ck]
	var _ec: bool = bucket.erase(coord)
	if bucket.is_empty():
		var _eb: bool = chunk_index.erase(ck)


func _acquire_object_view(parent: Node2D) -> LayeredObjectView:
	while not _view_pool.is_empty():
		var pv: LayeredObjectView = _view_pool.pop_back()
		if is_instance_valid(pv):
			pv.visible = true
			pv.rotation = 0.0
			pv.scale = Vector2.ONE
			pv.modulate = Color.WHITE
			pv.z_index = 0
			if pv.get_parent() != parent:
				if pv.get_parent() != null:
					pv.get_parent().remove_child(pv)
				parent.add_child(pv)
			return pv
	var fresh: LayeredObjectView = LayeredObjectView.new()
	parent.add_child(fresh)
	return fresh


func _release_object_view(view: LayeredObjectView) -> void:
	if view == null or not is_instance_valid(view):
		return
	view.clear_contained_items("Contained")
	view.set_object(0, null)
	view.visible = false
	view.rotation = 0.0
	view.scale = Vector2.ONE
	view.modulate = Color.WHITE
	view.z_index = 0
	if view.get_parent() != null:
		view.get_parent().remove_child(view)
	if _view_pool.size() < MAX_VIEW_POOL_SIZE:
		_view_pool.append(view)
	else:
		view.queue_free()


func _drain_recycle_queue() -> void:
	if _pending_recycle_views.is_empty():
		return
	var start_usec: int = Time.get_ticks_usec()
	var processed: int = 0
	while not _pending_recycle_views.is_empty():
		var rv: LayeredObjectView = _pending_recycle_views.pop_back()
		_release_object_view(rv)
		processed += 1
		if processed >= 8 and (Time.get_ticks_usec() - start_usec) >= RECYCLE_BUDGET_USEC:
			break


static func _is_moving_tile_delta(td: Dictionary) -> bool:
	if int(td.get("object_id", 0)) <= 0:
		return false
	if int(td.get("move_duration_ms", 0)) <= 0:
		return false
	return td.has("from_x") and td.get("from_x", null) != null and td.has("from_y") and td.get("from_y", null) != null


func apply_tile_delta(td: Dictionary, is_hydrated: bool = true) -> void:
	_ensure_layers()
	var tx: int = int(td.get("x", 0))
	var ty: int = int(td.get("y", 0))
	var coord: Vector2i = Vector2i(tx, ty)
	var oid: int = int(td.get("object_id", 0))
	var floor_id: int = int(td.get("floor_id", 0))
	_tiles[coord] = td
	_register_chunk_coord(_chunk_tile_coords, coord)
	_hydration_queue.remove_coord(coord)
	_refresh_floor_visual(coord, floor_id)

	if _is_moving_tile_delta(td):
		var from_coord: Vector2i = Vector2i(int(td["from_x"]), int(td["from_y"]))
		var dur_ms: int = int(td.get("move_duration_ms", 0))
		var facing: int = int(td.get("facing", 0))
		var detached: Dictionary = _detach_moving_source(from_coord, coord)
		_attach_moving_tile_visual(from_coord, coord, oid, dur_ms, facing, is_hydrated, detached)
		tile_object_moved.emit(from_coord, coord, oid)
	else:
		var _em: bool = _moving_tiles.erase(coord)
		_refresh_tile_visual(coord, oid, is_hydrated)


func apply_chunk_delta(msg: Dictionary) -> void:
	_ensure_layers()
	var has_chunk_key: bool = msg.has("chunk_x") and msg.has("chunk_y")
	var chunk_key: Vector2i = Vector2i(int(msg.get("chunk_x", 0)), int(msg.get("chunk_y", 0)))

	if has_chunk_key:
		var quads: Array = _to_arr(msg.get("biome_quads", []))
		var biome_grid_raw: Variant = msg.get("biome_grid", null)
		var updated_biomes: bool = _ground_renderer.update_chunk(chunk_key, biome_grid_raw, quads, asset_loader)
		if updated_biomes:
			var biome_arr: PackedInt32Array = _ground_renderer.get_chunk_biomes_int_array(chunk_key)
			if not biome_arr.is_empty():
				_loaded_chunk_biomes[chunk_key] = biome_arr
				chunk_biomes_updated.emit(chunk_key.x, chunk_key.y, biome_arr)

	var tiles_arr: Array = _to_arr(msg.get("tiles", []))
	var sync_apply: bool = (not has_chunk_key) or tiles_arr.size() <= SYNC_TILE_THRESHOLD
	var is_chunk_syncing: bool = has_chunk_key and _chunk_syncing_chunks.has(chunk_key)
	var is_hydrated: bool = has_chunk_key and _hydrated_chunks.has(chunk_key) and not is_chunk_syncing and sync_apply
	if has_chunk_key and not sync_apply:
		_chunk_syncing_chunks[chunk_key] = true

	var has_local: bool = local_entity_id > 0 and _entities.has(local_entity_id)
	var local_tile: Vector2i = get_local_tile_pos() if has_local else Vector2i.ZERO
	var derived_chunks: Dictionary = {}
	var moving_deltas: Array[Dictionary] = []
	var regular_tiles: Array[Dictionary] = []

	for t_v: Variant in tiles_arr:
		var td: Dictionary = _to_dict(t_v)
		if _is_moving_tile_delta(td):
			moving_deltas.append(td)
		else:
			regular_tiles.append(td)

	# Pass 1 (Two-phase snapshot migration): detach all moving sources first so chained moves cannot overwrite each other.
	if not moving_deltas.is_empty():
		var detached_by_from: Dictionary = {}
		for mtd: Dictionary in moving_deltas:
			var from_c: Vector2i = Vector2i(int(mtd["from_x"]), int(mtd["from_y"]))
			var to_c: Vector2i = Vector2i(int(mtd.get("x", 0)), int(mtd.get("y", 0)))
			if from_c != to_c and not detached_by_from.has(from_c):
				var snap: Dictionary = _detach_moving_source(from_c, to_c)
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
			var m_hydrated: bool = is_hydrated
			if not has_chunk_key:
				var dck_m: Vector2i = ChunkHydrationQueue.tile_to_chunk(coord_m, CHUNK_SIZE)
				m_hydrated = _hydrated_chunks.has(dck_m) and not _chunk_syncing_chunks.has(dck_m)
				derived_chunks[dck_m] = true
			_tiles[coord_m] = mtd
			_register_chunk_coord(_chunk_tile_coords, coord_m)
			_hydration_queue.remove_coord(coord_m)
			_refresh_floor_visual(coord_m, floor_m)
			var snap_v: Variant = detached_by_from.get(from_c, {})
			var snap_d: Dictionary = snap_v if snap_v is Dictionary else {}
			if not snap_d.is_empty():
				var _ed: bool = detached_by_from.erase(from_c)
			_attach_moving_tile_visual(from_c, coord_m, oid_m, dur_ms, facing_m, m_hydrated, snap_d)
			tile_object_moved.emit(from_c, coord_m, oid_m)

	# Pass 2: apply regular tiles synchronously or enqueue for time-budgeted hydration.
	for td: Dictionary in regular_tiles:
		var tx: int = int(td.get("x", 0))
		var ty: int = int(td.get("y", 0))
		var oid: int = int(td.get("object_id", 0))
		var coord: Vector2i = Vector2i(tx, ty)
		_tiles[coord] = td
		_register_chunk_coord(_chunk_tile_coords, coord)
		var floor_id: int = int(td.get("floor_id", 0))
		var tile_hydrated: bool = is_hydrated
		if not has_chunk_key:
			var derived_ck: Vector2i = ChunkHydrationQueue.tile_to_chunk(coord, CHUNK_SIZE)
			tile_hydrated = _hydrated_chunks.has(derived_ck) and not _chunk_syncing_chunks.has(derived_ck)
			derived_chunks[derived_ck] = true
		if sync_apply:
			_hydration_queue.remove_coord(coord)
			var _em: bool = _moving_tiles.erase(coord)
			_refresh_floor_visual(coord, floor_id)
			_refresh_tile_visual(coord, oid, tile_hydrated)
		else:
			var priority_near: bool = has_local and coord.distance_squared_to(local_tile) <= NEAR_PRIORITY_RADIUS_SQ
			_hydration_queue.enqueue(coord, oid, 0, false, false, floor_id, priority_near)

	if has_chunk_key:
		if sync_apply and not _chunk_syncing_chunks.has(chunk_key):
			_hydrated_chunks[chunk_key] = true
	else:
		for dck_v: Variant in derived_chunks.keys():
			var dck: Vector2i = dck_v
			if not _chunk_syncing_chunks.has(dck):
				_hydrated_chunks[dck] = true


func apply_entity_delta(msg: Dictionary) -> void:
	_ensure_layers()
	var ents_arr: Array = _to_arr(msg.get("entities", []))
	for e_v: Variant in ents_arr:
		var ed: Dictionary = _to_dict(e_v)
		var eid: int = int(ed.get("entity_id", 0))
		if eid <= 0:
			continue
		_entities[eid] = ed
		_refresh_entity_visual(eid, ed)
	var removed: Array = _to_arr(msg.get("removed_ids", []))
	for rid_v: Variant in removed:
		var rid: int = int(rid_v)
		if _entities.has(rid) and is_instance_valid(audio_manager) and asset_loader != null:
			var old_ed: Dictionary = _to_dict(_entities[rid])
			var old_oid: int = int(old_ed.get("object_id", 0))
			if old_oid > 0:
				var old_tile: Vector2i = Vector2i(roundi(float(old_ed.get("x", 0.0))), roundi(float(old_ed.get("y", 0.0))))
				var odef: Dictionary = asset_loader.resolve_object(old_oid)
				var ds: String = str(odef.get("decay_sound", ""))
				if ds != "":
					var _pd: bool = audio_manager.play_sound_spec_at(ds, old_tile, get_local_tile_pos())
		var _ee: bool = _entities.erase(rid)
		var _el: bool = _entity_last_tile.erase(rid)
		if _entity_nodes.has(rid):
			var n_v: Variant = _entity_nodes[rid]
			if n_v is Node2D:
				var node: Node2D = n_v
				if is_instance_valid(node):
					node.queue_free()
			var _en: bool = _entity_nodes.erase(rid)
	if not ents_arr.is_empty():
		_has_initial_entities = true
	_maybe_cull_far_chunks()


func _maybe_cull_far_chunks() -> void:
	var has_center: bool = false
	var cull_tile: Vector2i = Vector2i.ZERO
	if _vog_enabled:
		has_center = true
		cull_tile = Vector2i(roundi(_vog_pos.x / TILE_SIZE), roundi(-_vog_pos.y / TILE_SIZE))
	elif local_entity_id > 0 and _entities.has(local_entity_id):
		has_center = true
		cull_tile = get_local_tile_pos()
	if not has_center:
		return
	var p_chunk: Vector2i = ChunkHydrationQueue.tile_to_chunk(cull_tile, CHUNK_SIZE)
	if not _has_cull_chunk or p_chunk != _last_cull_chunk:
		_has_cull_chunk = true
		_last_cull_chunk = p_chunk
		_cull_far_chunks(p_chunk)


func _cull_far_chunks(center_chunk: Vector2i) -> void:
	var candidate_chunks: Dictionary = _hydrated_chunks.duplicate()
	for sck_v: Variant in _chunk_syncing_chunks:
		candidate_chunks[sck_v] = true
	for bck_v: Variant in _loaded_chunk_biomes:
		candidate_chunks[bck_v] = true
	for tck_v: Variant in _chunk_tile_coords:
		candidate_chunks[tck_v] = true
	for fck_v: Variant in _chunk_floor_coords:
		candidate_chunks[fck_v] = true
	var unload_set: Dictionary = _hydration_queue.collect_far_chunks(center_chunk, CULL_RADIUS_CHUNKS, candidate_chunks)
	if unload_set.is_empty():
		return
	_hydration_queue.purge_chunks_set(unload_set, CHUNK_SIZE)
	_ground_renderer.cull_chunks(unload_set)
	for ck_v: Variant in unload_set.keys():
		var ck: Vector2i = ck_v
		var _eh: bool = _hydrated_chunks.erase(ck)
		var _es: bool = _chunk_syncing_chunks.erase(ck)
		var _eb: bool = _loaded_chunk_biomes.erase(ck)
		if _chunk_tile_coords.has(ck):
			var tcoords: Dictionary = _chunk_tile_coords[ck]
			for c_v: Variant in tcoords.keys():
				var c: Vector2i = c_v
				var _et: bool = _tiles.erase(c)
				var _ec: bool = _tile_contained_cache.erase(c)
				var _ea: bool = _animated_tile_keys.erase(c)
				var _em: bool = _moving_tiles.erase(c)
				if _tile_nodes.has(c):
					var tn_v: Variant = _tile_nodes[c]
					if tn_v is LayeredObjectView:
						var tlv: LayeredObjectView = tn_v
						if is_instance_valid(tlv):
							tlv.visible = false
							if tlv.get_parent() != null:
								tlv.get_parent().remove_child(tlv)
							_pending_recycle_views.append(tlv)
					elif tn_v is Node:
						var tnode: Node = tn_v
						if is_instance_valid(tnode):
							tnode.queue_free()
					var _etn: bool = _tile_nodes.erase(c)
			var _ect: bool = _chunk_tile_coords.erase(ck)
		if _chunk_floor_coords.has(ck):
			var fcoords: Dictionary = _chunk_floor_coords[ck]
			for fc_v: Variant in fcoords.keys():
				var fc: Vector2i = fc_v
				if _floor_nodes.has(fc):
					var fn_v: Variant = _floor_nodes[fc]
					if fn_v is LayeredObjectView:
						var flv: LayeredObjectView = fn_v
						if is_instance_valid(flv):
							flv.visible = false
							if flv.get_parent() != null:
								flv.get_parent().remove_child(flv)
							_pending_recycle_views.append(flv)
					elif fn_v is Node:
						var fnode: Node = fn_v
						if is_instance_valid(fnode):
							fnode.queue_free()
					var _efn: bool = _floor_nodes.erase(fc)
			var _ecf: bool = _chunk_floor_coords.erase(ck)


func get_local_tile_pos() -> Vector2i:
	if not _entities.has(local_entity_id):
		return Vector2i.ZERO
	var ed: Dictionary = _to_dict(_entities[local_entity_id])
	return Vector2i(roundi(float(ed.get("x", 0.0))), roundi(float(ed.get("y", 0.0))))


func get_tile_data(tile: Vector2i) -> Dictionary:
	return _to_dict(_tiles.get(tile, {}))


func get_local_entity_data() -> Dictionary:
	return _to_dict(_entities.get(local_entity_id, {}))


func get_pickupable_baby_at_tile(tile: Vector2i) -> int:
	var best_eid: int = 0
	for eid_v: Variant in _entities.keys():
		var eid: int = int(eid_v)
		if eid == local_entity_id:
			continue
		var ed: Dictionary = _to_dict(_entities[eid])
		if roundi(float(ed.get("x", 0.0))) != tile.x or roundi(float(ed.get("y", 0.0))) != tile.y:
			continue
		if float(ed.get("age", 20.0)) < 3.0 and int(ed.get("carried_by_entity_id", 0)) == 0:
			if best_eid == 0 or eid < best_eid:
				best_eid = eid
	return best_eid


func get_other_entity_at_tile(tile: Vector2i) -> int:
	var best_eid: int = 0
	var best_prio: int = -1
	for eid_v: Variant in _entities.keys():
		var eid: int = int(eid_v)
		if eid == local_entity_id:
			continue
		var ed: Dictionary = _to_dict(_entities[eid])
		if roundi(float(ed.get("x", 0.0))) != tile.x or roundi(float(ed.get("y", 0.0))) != tile.y:
			continue
		var is_baby: bool = float(ed.get("age", 20.0)) < 3.0
		var is_uncarried: bool = int(ed.get("carried_by_entity_id", 0)) == 0
		var prio: int = (2 if is_baby else 0) + (1 if is_uncarried else 0)
		if prio > best_prio or (prio == best_prio and (best_eid == 0 or eid < best_eid)):
			best_prio = prio
			best_eid = eid
	return best_eid


func get_hover_summary(screen_pos: Vector2) -> String:
	var tile: Vector2i = screen_to_tile(screen_pos)
	set_hover_tile(tile, _hover_highlight_enabled)
	return get_hover_summary_for_tile(tile)


func get_hover_summary_for_tile(tile: Vector2i) -> String:
	var best_eid: int = 0
	var best_ed: Dictionary = {}
	var best_prio: int = -1
	for eid_v: Variant in _entities.keys():
		var eid: int = int(eid_v)
		var ed: Dictionary = _to_dict(_entities[eid])
		if roundi(float(ed.get("x", 0.0))) != tile.x or roundi(float(ed.get("y", 0.0))) != tile.y:
			continue
		var is_other: bool = eid != local_entity_id
		var is_baby: bool = float(ed.get("age", 20.0)) < 3.0
		var prio: int = (4 if is_other else 0) + (2 if is_baby else 0)
		if prio > best_prio or (prio == best_prio and (best_eid == 0 or eid < best_eid)):
			best_prio = prio
			best_eid = eid
			best_ed = ed
	if best_eid > 0:
		var ename: String = str(best_ed.get("name", ""))
		var eage: int = roundi(float(best_ed.get("age", 0.0)))
		var label: String = ename if ename != "" else ("实体 #%d" % best_eid)
		return "%s (%d岁) @(%d,%d)" % [label, eage, tile.x, tile.y]
	if _tiles.has(tile):
		var td: Dictionary = _to_dict(_tiles[tile])
		var oid: int = int(td.get("object_id", 0))
		if oid > 0 and asset_loader != null:
			var oname: String = asset_loader.get_object_display_name(oid)
			var extra: String = ""
			var cont: Array = _to_arr(td.get("contained_ids", []))
			var non_empty_cont: int = 0
			for cv_id: Variant in cont:
				if int(cv_id) > 0:
					non_empty_cont += 1
			if non_empty_cont > 0:
				extra = " [含 %d 件]" % non_empty_cont
			return "%s (#%d)%s @(%d,%d)" % [oname, oid, extra, tile.x, tile.y]
	return ""


func screen_to_tile(screen_pos: Vector2) -> Vector2i:
	var world_pos: Vector2 = get_canvas_transform().affine_inverse() * screen_pos
	return Vector2i(roundi(world_pos.x / TILE_SIZE), roundi(-world_pos.y / TILE_SIZE))


func set_vog_state(msg: Dictionary) -> void:
	_vog_enabled = bool(msg.get("enabled", false))
	_vog_pos = Vector2(float(msg.get("center_x", 0)), -float(msg.get("center_y", 0))) * TILE_SIZE
	if _camera != null and is_instance_valid(_camera):
		if _vog_enabled:
			_camera.position = _vog_pos
		elif not _camera_paused and _entity_nodes.has(local_entity_id):
			var ln_v: Variant = _entity_nodes[local_entity_id]
			if ln_v is Node2D:
				var local_node: Node2D = ln_v
				if is_instance_valid(local_node):
					_camera.position = local_node.position
	_maybe_cull_far_chunks()


func toggle_camera_pause() -> bool:
	_camera_paused = not _camera_paused
	return _camera_paused


func adjust_zoom(delta_step: float) -> void:
	_target_zoom = clampf(_target_zoom + delta_step, ZOOM_MIN, ZOOM_MAX)


func pan_vog(dir: Vector2i, delta: float) -> void:
	if not _vog_enabled or dir == Vector2i.ZERO:
		return
	var pan_speed_px: float = 12.0 * TILE_SIZE
	_vog_pos += Vector2(float(dir.x), -float(dir.y)) * pan_speed_px * delta
	if _camera != null and is_instance_valid(_camera):
		_camera.position = _vog_pos
	_maybe_cull_far_chunks()


func show_entity_chat_bubble(msg: Dictionary) -> void:
	var eid: int = int(msg.get("speaker_entity_id", 0))
	if eid <= 0 or not _entity_nodes.has(eid):
		return
	var n_v: Variant = _entity_nodes[eid]
	if n_v is EntityView:
		var ev: EntityView = n_v
		if is_instance_valid(ev):
			ev.show_chat_bubble(str(msg.get("text", "")), bool(msg.get("is_curse", false)))


func _process(delta: float) -> void:
	_drain_recycle_queue()
	_process_hydration_budget()
	var _flushed_halos: int = _ground_renderer.flush_dirty_halos(asset_loader)
	_process_moving_tiles(delta)
	_process_animated_tiles(delta)

	var snap_dist_px: float = SNAP_DISTANCE_TILES * TILE_SIZE
	var listener_tile: Vector2i = get_local_tile_pos()
	var anim_center_tile: Vector2i = listener_tile
	if _camera != null and is_instance_valid(_camera):
		anim_center_tile = Vector2i(roundi(_camera.position.x / TILE_SIZE), roundi(-_camera.position.y / TILE_SIZE))
	var carried_eids: Array[int] = []

	# Pass 1: update all non-carried entities first so carrier positions are up to date.
	for eid_v: Variant in _entity_nodes:
		var eid: int = int(eid_v)
		if not _entities.has(eid):
			continue
		var ed: Dictionary = _to_dict(_entities[eid])
		var carried_by: int = int(ed.get("carried_by_entity_id", 0))
		if carried_by > 0:
			carried_eids.append(eid)
			continue
		var n_v: Variant = _entity_nodes[eid]
		if n_v is EntityView:
			var ev: EntityView = n_v
			if not is_instance_valid(ev):
				continue
			var target_pos: Vector2 = Vector2(float(ed.get("x", 0.0)), -float(ed.get("y", 0.0))) * TILE_SIZE
			var dist_px: float = ev.position.distance_to(target_pos)
			if dist_px > snap_dist_px:
				ev.position = target_pos
				if eid == local_entity_id and _camera != null and is_instance_valid(_camera) and not _vog_enabled and not _camera_paused:
					_camera.position = ev.position
			else:
				var speed_mult: float = _compute_entity_interp_mult(ed, dist_px)
				var step_px: float = MOVE_INTERP_SPEED_TPS * speed_mult * TILE_SIZE * delta
				ev.position = ev.position.move_toward(target_pos, step_px)
			var ent_tile: Vector2i = Vector2i(roundi(float(ed.get("x", 0.0))), roundi(float(ed.get("y", 0.0))))
			if eid != local_entity_id and maxi(absi(ent_tile.x - anim_center_tile.x), absi(ent_tile.y - anim_center_tile.y)) > ANIM_VISIBLE_RADIUS_TILES:
				continue
			var at_target: bool = ev.position.distance_squared_to(target_pos) <= 1.0
			ev.step_animation(delta, asset_loader, anim_loader, at_target, audio_manager, listener_tile)

	# Pass 2: anchor carried babies directly to their carrier's exact visual pose (no lag/ghosting or walk anim).
	for ceid: int in carried_eids:
		if not _entities.has(ceid) or not _entity_nodes.has(ceid):
			continue
		var ced: Dictionary = _to_dict(_entities[ceid])
		var cn_v: Variant = _entity_nodes[ceid]
		if not (cn_v is EntityView) or not is_instance_valid(cn_v):
			continue
		var cev: EntityView = cn_v
		var carrier_id: int = int(ced.get("carried_by_entity_id", 0))
		var synced_carrier: bool = false
		if carrier_id > 0 and _entity_nodes.has(carrier_id):
			var carrier_v: Variant = _entity_nodes[carrier_id]
			if carrier_v is EntityView and is_instance_valid(carrier_v):
				var carrier_ev: EntityView = carrier_v
				cev.sync_carried_pose(carrier_ev)
				synced_carrier = true
		if not synced_carrier:
			var fallback_pos: Vector2 = Vector2(float(ced.get("x", 0.0)), -float(ced.get("y", 0.0))) * TILE_SIZE
			fallback_pos.y += 0.5
			cev.position = fallback_pos
		var c_tile: Vector2i = Vector2i(roundi(float(ced.get("x", 0.0))), roundi(float(ced.get("y", 0.0))))
		if ceid != local_entity_id and maxi(absi(c_tile.x - anim_center_tile.x), absi(c_tile.y - anim_center_tile.y)) > ANIM_VISIBLE_RADIUS_TILES:
			continue
		cev.step_animation(delta, asset_loader, anim_loader, true, audio_manager, listener_tile)

	if _camera != null and is_instance_valid(_camera):
		var cur_z: float = _camera.zoom.x
		if absf(cur_z - _target_zoom) > 0.002:
			var nz: float = lerpf(cur_z, _target_zoom, minf(1.0, delta * 12.0))
			_camera.zoom = Vector2(nz, nz)
		if _vog_enabled:
			_camera.position = _vog_pos
		elif not _camera_paused and _entity_nodes.has(local_entity_id):
			var ln_v: Variant = _entity_nodes[local_entity_id]
			if ln_v is Node2D:
				var local_node: Node2D = ln_v
				if is_instance_valid(local_node):
					_camera.position = local_node.position


func _process_hydration_budget() -> void:
	if _hydration_queue.pending_count() <= 0:
		if not _chunk_syncing_chunks.is_empty():
			for sck_v: Variant in _chunk_syncing_chunks.keys():
				_hydrated_chunks[sck_v] = true
			_chunk_syncing_chunks.clear()
		return
	var start_usec: int = Time.get_ticks_usec()
	var processed: int = 0
	while _hydration_queue.pending_count() > 0:
		var job: Dictionary = _hydration_queue.pop_one()
		if job.is_empty():
			break
		var coord: Vector2i = job["coord"]
		_refresh_floor_visual(coord, int(job.get("floor_id", 0)))
		_refresh_tile_visual(coord, int(job["oid"]), bool(job["is_hydrated"]))
		processed += 1
		if processed >= 1 and (Time.get_ticks_usec() - start_usec) >= HYDRATE_BUDGET_USEC:
			break
	if _hydration_queue.pending_count() <= 0 and not _chunk_syncing_chunks.is_empty():
		for sck_v: Variant in _chunk_syncing_chunks.keys():
			_hydrated_chunks[sck_v] = true
		_chunk_syncing_chunks.clear()


func _process_moving_tiles(delta: float) -> void:
	if _moving_tiles.is_empty():
		return
	var finished: Array[Vector2i] = []
	for coord_v: Variant in _moving_tiles:
		var coord: Vector2i = coord_v
		var m_info: Dictionary = _moving_tiles[coord]
		if not _tile_nodes.has(coord):
			finished.append(coord)
			continue
		var v_v: Variant = _tile_nodes[coord]
		if not (v_v is LayeredObjectView) or not is_instance_valid(v_v):
			finished.append(coord)
			continue
		var view: LayeredObjectView = v_v
		var elapsed: float = float(m_info.get("elapsed", 0.0)) + delta
		var dur: float = maxf(0.05, float(m_info.get("duration", 0.25)))
		var t: float = clampf(elapsed / dur, 0.0, 1.0)
		var start_pos: Vector2 = m_info.get("start_pos", view.position)
		var end_pos: Vector2 = m_info.get("end_pos", Vector2(float(coord.x), -float(coord.y)) * TILE_SIZE)
		view.position = start_pos.lerp(end_pos, t)
		m_info["elapsed"] = elapsed
		if t >= 1.0:
			view.position = end_pos
			finished.append(coord)
	for done_coord: Vector2i in finished:
		var _em: bool = _moving_tiles.erase(done_coord)
		if _tile_nodes.has(done_coord) and _tile_nodes[done_coord] is LayeredObjectView:
			var done_view: LayeredObjectView = _tile_nodes[done_coord]
			if is_instance_valid(done_view):
				_sync_tile_animation_registration(done_coord, done_view, done_view.object_id, false)


func _process_animated_tiles(delta: float) -> void:
	if _animated_tile_keys.is_empty() or anim_loader == null or not anim_loader.loaded:
		return
	var listener_tile: Vector2i = get_local_tile_pos()
	var center_tile: Vector2i = listener_tile
	if _camera != null and is_instance_valid(_camera):
		center_tile = Vector2i(roundi(_camera.position.x / TILE_SIZE), roundi(-_camera.position.y / TILE_SIZE))
	var stale: Array[Vector2i] = []
	for coord_v: Variant in _animated_tile_keys:
		var coord: Vector2i = coord_v
		if not _tile_nodes.has(coord):
			stale.append(coord)
			continue
		var v_v: Variant = _tile_nodes[coord]
		if not (v_v is LayeredObjectView) or not is_instance_valid(v_v):
			stale.append(coord)
			continue
		if maxi(absi(coord.x - center_tile.x), absi(coord.y - center_tile.y)) > ANIM_VISIBLE_RADIUS_TILES:
			continue
		var entry: Dictionary = _animated_tile_keys[coord]
		var anim_def: Dictionary = _to_dict(entry.get("anim_def", {}))
		if anim_def.is_empty():
			continue
		var prev_t: float = float(entry.get("time", 0.0))
		var next_t: float = prev_t + delta
		entry["time"] = next_t
		var lv: LayeredObjectView = v_v
		LayeredAnimator.apply(lv, anim_def, next_t)
		if is_instance_valid(audio_manager):
			var trig: Array[String] = LayeredAnimator.collect_triggered_sounds(anim_def, prev_t, next_t, -1.0)
			for spec: String in trig:
				var _pt: bool = audio_manager.play_sound_spec_at(spec, coord, listener_tile)
	for sc: Vector2i in stale:
		var _es: bool = _animated_tile_keys.erase(sc)


func _sync_tile_animation_registration(
	coord: Vector2i,
	view: LayeredObjectView,
	oid: int,
	is_moving: bool,
	inherited_anim: Dictionary = {},
) -> void:
	if oid <= 0 or anim_loader == null or not anim_loader.loaded:
		var _ea: bool = _animated_tile_keys.erase(coord)
		return
	var desired_type: int = LayeredAnimator.ANIM_MOVING if is_moving else LayeredAnimator.ANIM_GROUND
	var anim_def: Dictionary = anim_loader.get_animation(oid, desired_type, asset_loader)
	if anim_def.is_empty() and is_moving:
		desired_type = LayeredAnimator.ANIM_GROUND
		anim_def = anim_loader.get_animation(oid, desired_type, asset_loader)
	if anim_def.is_empty():
		if _animated_tile_keys.has(coord):
			var _ea2: bool = _animated_tile_keys.erase(coord)
			LayeredAnimator.stop_and_reset(view)
		return
	if _animated_tile_keys.has(coord):
		var cur: Dictionary = _animated_tile_keys[coord]
		if int(cur.get("oid", 0)) == oid and int(cur.get("anim_type", -1)) == desired_type:
			return
	# Preserve continuous animation phase when an already-moving animal steps into the next tile.
	if not inherited_anim.is_empty():
		if int(inherited_anim.get("oid", 0)) == oid and int(inherited_anim.get("anim_type", -1)) == desired_type:
			_animated_tile_keys[coord] = {
				"time": float(inherited_anim.get("time", 0.0)),
				"oid": oid,
				"anim_type": desired_type,
				"anim_def": anim_def,
			}
			return
	LayeredAnimator.stop_and_reset(view)
	var phase: float = 0.0 if bool(anim_def.get("force_zero_start", false)) else float(posmod(coord.x * 31 + coord.y * 17, 100)) * 0.05
	_animated_tile_keys[coord] = {
		"time": phase,
		"oid": oid,
		"anim_type": desired_type,
		"anim_def": anim_def,
	}


func _compute_entity_interp_mult(ed: Dictionary, dist_px: float) -> float:
	var mult: float = 1.0
	if ed.has("speed_mult"):
		mult = maxf(0.35, float(ed.get("speed_mult", 1.0)))
	else:
		var age: float = float(ed.get("age", 20.0))
		if age < 3.0:
			mult = 0.6 + 0.1 * maxf(0.0, age)
		elif age < 14.0:
			mult = 0.9 + 0.1 * ((age - 3.0) / 11.0)
		elif age > 45.0:
			mult = maxf(0.75, 1.0 - 0.25 * ((age - 45.0) / 15.0))
		if int(ed.get("mounted_object_id", 0)) > 0:
			mult *= 1.5
	var dist_tiles: float = dist_px / TILE_SIZE
	if dist_tiles > 1.2:
		mult *= clampf(1.0 + (dist_tiles - 1.2) * 0.65, 1.0, 2.5)
	return mult


func _refresh_floor_visual(coord: Vector2i, floor_id: int) -> void:
	if floor_id <= 0:
		if _floor_nodes.has(coord):
			var old_v: Variant = _floor_nodes[coord]
			if old_v is LayeredObjectView:
				_release_object_view(old_v)
			elif old_v is Node:
				var old_node: Node = old_v
				if is_instance_valid(old_node):
					old_node.queue_free()
			var _ef: bool = _floor_nodes.erase(coord)
			_unregister_chunk_coord(_chunk_floor_coords, coord)
		return
	var fview: LayeredObjectView = null
	if _floor_nodes.has(coord) and _floor_nodes[coord] is LayeredObjectView:
		var existing: LayeredObjectView = _floor_nodes[coord]
		if is_instance_valid(existing):
			fview = existing
	if fview == null:
		fview = _acquire_object_view(_ground_layer)
		fview.position = Vector2(float(coord.x), -float(coord.y)) * TILE_SIZE
		fview.z_index = 1
		_floor_nodes[coord] = fview
		_register_chunk_coord(_chunk_floor_coords, coord)
	fview.set_object(floor_id, asset_loader)


func _detach_moving_source(from_coord: Vector2i, to_coord: Vector2i) -> Dictionary:
	if from_coord == to_coord or not _tile_nodes.has(from_coord):
		return {}
	var src_v: Variant = _tile_nodes[from_coord]
	if not (src_v is LayeredObjectView) or not is_instance_valid(src_v):
		return {}
	var src_lv: LayeredObjectView = src_v
	var start_pos: Vector2 = src_lv.position
	var saved_anim: Dictionary = _to_dict(_animated_tile_keys.get(from_coord, {}))
	var _esrc: bool = _tile_nodes.erase(from_coord)
	var _etsrc: bool = _tiles.erase(from_coord)
	_unregister_chunk_coord(_chunk_tile_coords, from_coord)
	var _ecsrc: bool = _tile_contained_cache.erase(from_coord)
	var _easrc: bool = _animated_tile_keys.erase(from_coord)
	var _emsrc: bool = _moving_tiles.erase(from_coord)
	return {
		"view": src_lv,
		"start_pos": start_pos,
		"anim_entry": saved_anim,
	}


func _attach_moving_tile_visual(
	from_coord: Vector2i,
	coord: Vector2i,
	oid: int,
	move_duration_ms: int,
	facing: int,
	is_hydrated: bool,
	detached: Dictionary = {},
) -> void:
	var view: LayeredObjectView = null
	var start_pos: Vector2 = Vector2(float(from_coord.x), -float(from_coord.y)) * TILE_SIZE
	var end_pos: Vector2 = Vector2(float(coord.x), -float(coord.y)) * TILE_SIZE
	var created_view: bool = false
	var inherited_anim: Dictionary = _to_dict(detached.get("anim_entry", {}))

	if detached.has("view") and detached["view"] is LayeredObjectView and is_instance_valid(detached["view"]):
		view = detached["view"]
		start_pos = detached.get("start_pos", view.position)
		if _tile_nodes.has(coord):
			var dst_v: Variant = _tile_nodes[coord]
			if dst_v is LayeredObjectView and dst_v != view:
				_release_object_view(dst_v)
			elif dst_v is Node and dst_v != view:
				var dst_n: Node = dst_v
				if is_instance_valid(dst_n):
					dst_n.queue_free()
		_tile_nodes[coord] = view

	if view == null:
		if _tile_nodes.has(coord) and _tile_nodes[coord] is LayeredObjectView:
			var existing: LayeredObjectView = _tile_nodes[coord]
			if is_instance_valid(existing):
				view = existing
		if view == null:
			view = _acquire_object_view(_tile_layer)
			_tile_nodes[coord] = view
			created_view = true
		view.position = start_pos

	var prev_oid: int = view.object_id
	view.set_object(oid, asset_loader)
	_apply_tile_z_and_contained(coord, view, oid, created_view or prev_oid != oid)
	if facing != 0:
		view.set_facing_flipped(facing < 0)
	elif coord.x != from_coord.x:
		view.set_facing_flipped(coord.x < from_coord.x)
	else:
		view.set_facing_flipped(false)

	_moving_tiles[coord] = {
		"start_pos": start_pos,
		"end_pos": end_pos,
		"elapsed": 0.0,
		"duration": maxf(0.05, float(move_duration_ms) / 1000.0),
		"oid": oid,
	}
	_sync_tile_animation_registration(coord, view, oid, true, inherited_anim)
	_play_tile_transition_audio(coord, prev_oid, oid, is_hydrated)


func _refresh_tile_visual(coord: Vector2i, oid: int, is_hydrated: bool = false) -> void:
	if oid <= 0:
		var prev_removed_oid: int = 0
		var _ea: bool = _animated_tile_keys.erase(coord)
		var _em: bool = _moving_tiles.erase(coord)
		if _tile_nodes.has(coord):
			var old_v: Variant = _tile_nodes[coord]
			if old_v is LayeredObjectView:
				var old_lv: LayeredObjectView = old_v
				if is_instance_valid(old_lv):
					prev_removed_oid = old_lv.object_id
					_release_object_view(old_lv)
			elif old_v is Node:
				var old_node: Node = old_v
				if is_instance_valid(old_node):
					old_node.queue_free()
			var _et: bool = _tile_nodes.erase(coord)
		var _ec: bool = _tile_contained_cache.erase(coord)
		if is_hydrated and prev_removed_oid > 0 and is_instance_valid(audio_manager) and asset_loader != null:
			var pdef: Dictionary = asset_loader.resolve_object(prev_removed_oid)
			var ds: String = str(pdef.get("decay_sound", ""))
			if ds != "":
				var _played: bool = audio_manager.play_sound_spec_at(ds, coord, get_local_tile_pos())
		return

	var view: LayeredObjectView = null
	var created_view: bool = false
	if _tile_nodes.has(coord):
		var v_v: Variant = _tile_nodes[coord]
		if v_v is LayeredObjectView:
			var existing: LayeredObjectView = v_v
			if is_instance_valid(existing):
				view = existing
	if view == null:
		view = _acquire_object_view(_tile_layer)
		view.position = Vector2(float(coord.x), -float(coord.y)) * TILE_SIZE
		_tile_nodes[coord] = view
		created_view = true
	else:
		view.position = Vector2(float(coord.x), -float(coord.y)) * TILE_SIZE
	var prev_oid: int = view.object_id
	var td_facing: int = int(_to_dict(_tiles.get(coord, {})).get("facing", 0))
	view.set_facing_flipped(td_facing < 0)
	view.set_object(oid, asset_loader)
	_apply_tile_z_and_contained(coord, view, oid, created_view or prev_oid != oid)
	_sync_tile_animation_registration(coord, view, oid, _moving_tiles.has(coord))
	_play_tile_transition_audio(coord, prev_oid, oid, is_hydrated)


func _apply_tile_z_and_contained(
	coord: Vector2i, view: LayeredObjectView, oid: int, force_rebuild: bool
) -> void:
	if asset_loader != null:
		var fdef: Dictionary = asset_loader.resolve_object(oid)
		var ftags_v: Variant = fdef.get("tags", {})
		var is_floor_hugging: bool = false
		var is_draw_behind: bool = false
		if ftags_v is Dictionary:
			var ftags: Dictionary = ftags_v
			is_floor_hugging = bool(ftags.get("floor_hugging", false))
			is_draw_behind = bool(ftags.get("draw_behind_player", false))
		view.z_index = -1 if (is_floor_hugging or is_draw_behind) else 0

	var odef_slots: Array = []
	if asset_loader != null:
		var c_odef: Dictionary = asset_loader.resolve_object(oid)
		odef_slots = _to_arr(c_odef.get("slots", []))
	var td: Dictionary = _to_dict(_tiles.get(coord, {}))
	var cont_ids_raw: Array = _to_arr(td.get("contained_ids", []))
	var sub_ids_raw: Array = _to_arr(td.get("contained_sub_ids", []))
	var max_cont: int = mini(maxi(odef_slots.size(), 4), 16)
	var norm_cont: Array[int] = []
	var has_any_cont: bool = false
	for ci: int in range(mini(cont_ids_raw.size(), max_cont)):
		var coid: int = int(cont_ids_raw[ci])
		norm_cont.append(coid if coid > 0 else 0)
		if coid > 0:
			has_any_cont = true
	if not has_any_cont:
		norm_cont.clear()
	var norm_sub: Array = []
	if has_any_cont and not sub_ids_raw.is_empty():
		for sci: int in range(mini(sub_ids_raw.size(), max_cont)):
			var raw_sub_entry: Array = _to_arr(sub_ids_raw[sci])
			var sub_entry: Array[int] = []
			for sv: Variant in raw_sub_entry:
				var soid: int = int(sv)
				sub_entry.append(soid if soid > 0 else 0)
			norm_sub.append(sub_entry)
	var need_cont_rebuild: bool = force_rebuild or not _tile_contained_cache.has(coord)
	if not need_cont_rebuild:
		var prev_entry_v: Variant = _tile_contained_cache[coord]
		if prev_entry_v is Dictionary:
			var prev_entry: Dictionary = prev_entry_v
			if int(prev_entry.get("oid", -1)) != oid:
				need_cont_rebuild = true
			else:
				var prev_cont_v: Variant = prev_entry.get("ids", [])
				var prev_sub_v: Variant = prev_entry.get("sub_ids", [])
				if prev_cont_v is Array and prev_sub_v is Array:
					var prev_cont: Array = prev_cont_v
					var prev_sub: Array = prev_sub_v
					if prev_cont.size() != norm_cont.size() or prev_sub.size() != norm_sub.size():
						need_cont_rebuild = true
					else:
						for pi: int in range(norm_cont.size()):
							if int(prev_cont[pi]) != norm_cont[pi]:
								need_cont_rebuild = true
								break
						if not need_cont_rebuild:
							for pj: int in range(norm_sub.size()):
								if prev_sub[pj] != norm_sub[pj]:
									need_cont_rebuild = true
									break
				else:
					need_cont_rebuild = true
		else:
			need_cont_rebuild = true

	if need_cont_rebuild:
		_tile_contained_cache[coord] = {"oid": oid, "ids": norm_cont, "sub_ids": norm_sub}
		view.set_contained_items(norm_cont, asset_loader, "Contained", norm_sub)


func _play_tile_transition_audio(coord: Vector2i, prev_oid: int, oid: int, is_hydrated: bool) -> void:
	if is_hydrated and prev_oid != oid and is_instance_valid(audio_manager) and asset_loader != null:
		var listener_pos: Vector2i = get_local_tile_pos()
		if prev_oid > 0:
			var pdef: Dictionary = asset_loader.resolve_object(prev_oid)
			var ds: String = str(pdef.get("decay_sound", ""))
			if ds != "":
				var _p1: bool = audio_manager.play_sound_spec_at(ds, coord, listener_pos)
		if oid > 0:
			var odef: Dictionary = asset_loader.resolve_object(oid)
			var cs: String = str(odef.get("creation_sound", ""))
			if cs != "":
				var _p2: bool = audio_manager.play_sound_spec_at(cs, coord, listener_pos)


func _refresh_entity_visual(eid: int, ed: Dictionary) -> void:
	var ev: EntityView = null
	var was_hydrated: bool = false
	var prev_held_id: int = 0
	if _entity_nodes.has(eid):
		var r_v: Variant = _entity_nodes[eid]
		if r_v is EntityView:
			var existing: EntityView = r_v
			if is_instance_valid(existing):
				ev = existing
				was_hydrated = true
				if is_instance_valid(ev.held_view):
					prev_held_id = ev.held_view.object_id
	if ev == null:
		ev = EntityView.new()
		ev.entity_id = eid
		ev.position = Vector2(float(ed.get("x", 0.0)), -float(ed.get("y", 0.0))) * TILE_SIZE
		_entity_layer.add_child(ev)
		_entity_nodes[eid] = ev
		if eid == local_entity_id and _camera != null and is_instance_valid(_camera) and not _vog_enabled and not _camera_paused:
			_camera.position = ev.position
	ev.update_from_delta(ed, asset_loader)
	var cur_step_tile: Vector2i = Vector2i(roundi(float(ed.get("x", 0.0))), roundi(float(ed.get("y", 0.0))))
	var tile_changed: bool = false
	if _entity_last_tile.has(eid):
		var prev_tile_v: Variant = _entity_last_tile[eid]
		if prev_tile_v is Vector2i:
			var prev_tile: Vector2i = prev_tile_v
			tile_changed = prev_tile != cur_step_tile
	_entity_last_tile[eid] = cur_step_tile

	# Birth SFX for newly spawned babies after initial entity sync.
	if not was_hydrated and _has_initial_entities and float(ed.get("age", 20.0)) < 1.0:
		if is_instance_valid(audio_manager) and asset_loader != null:
			var birth_oid: int = int(ed.get("object_id", 19))
			var bdef: Dictionary = asset_loader.resolve_object(birth_oid)
			var bs: String = str(bdef.get("creation_sound", ""))
			if bs == "":
				bs = str(bdef.get("using_sound", ""))
			if bs != "":
				var _pb: bool = audio_manager.play_sound_spec_at(bs, cur_step_tile, get_local_tile_pos())

	if was_hydrated and tile_changed and is_instance_valid(audio_manager) and asset_loader != null:
		var step_td: Dictionary = _to_dict(_tiles.get(cur_step_tile, {}))
		var step_fl: int = int(step_td.get("floor_id", 0))
		if step_fl > 0:
			var sfdef: Dictionary = asset_loader.resolve_object(step_fl)
			var sfs: String = str(sfdef.get("using_sound", ""))
			if sfs != "":
				var _ps: bool = audio_manager.play_sound_spec_at(sfs, cur_step_tile, get_local_tile_pos())

	var new_held_id: int = int(ed.get("held_object_id", 0))
	if was_hydrated and eid != local_entity_id and prev_held_id > 0 and new_held_id != prev_held_id:
		if is_instance_valid(audio_manager) and asset_loader != null:
			var prev_def: Dictionary = asset_loader.resolve_object(prev_held_id)
			var food_val: int = int(prev_def.get("food_value", 0))
			var eat_snd: String = str(prev_def.get("eating_sound", ""))
			if food_val > 0 and eat_snd != "":
				var tile_at: Dictionary = _to_dict(_tiles.get(cur_step_tile, {}))
				if int(tile_at.get("object_id", 0)) != prev_held_id:
					ev.trigger_action_anim(LayeredAnimator.ANIM_EATING, 0.5)
					var _pe_other: bool = audio_manager.play_sound_spec_at(eat_snd, cur_step_tile, get_local_tile_pos())

	if was_hydrated and new_held_id > 0 and new_held_id != prev_held_id and is_instance_valid(audio_manager) and asset_loader != null:
		var hdef: Dictionary = asset_loader.resolve_object(new_held_id)
		var us: String = str(hdef.get("using_sound", ""))
		if us != "":
			var _pu: bool = audio_manager.play_sound_spec_at(us, cur_step_tile, get_local_tile_pos())


func is_tile_walkable(tile: Vector2i) -> bool:
	if asset_loader == null:
		return true
	var td: Dictionary = _to_dict(_tiles.get(tile, {}))
	var oid: int = int(td.get("object_id", 0))
	if oid > 0:
		var odef: Dictionary = asset_loader.resolve_object(oid)
		var tags_v: Variant = odef.get("tags", {})
		if tags_v is Dictionary:
			var tags: Dictionary = tags_v
			if bool(tags.get("blocks_walking", false)):
				return false
	for r: int in range(1, 4):
		var ltd: Dictionary = _to_dict(_tiles.get(tile + Vector2i(-r, 0), {}))
		var loid: int = int(ltd.get("object_id", 0))
		if loid > 0:
			var ldef: Dictionary = asset_loader.resolve_object(loid)
			var ltags_v: Variant = ldef.get("tags", {})
			if ltags_v is Dictionary:
				var ltags: Dictionary = ltags_v
				if bool(ltags.get("blocks_walking", false)) and int(ltags.get("right_blocking_radius", 0)) >= r:
					return false
		var rtd: Dictionary = _to_dict(_tiles.get(tile + Vector2i(r, 0), {}))
		var roid: int = int(rtd.get("object_id", 0))
		if roid > 0:
			var rdef: Dictionary = asset_loader.resolve_object(roid)
			var rtags_v: Variant = rdef.get("tags", {})
			if rtags_v is Dictionary:
				var rtags: Dictionary = rtags_v
				if bool(rtags.get("blocks_walking", false)) and int(rtags.get("left_blocking_radius", 0)) >= r:
					return false
	return true


func play_local_action_feedback(action: String, held_oid: int = 0) -> void:
	if _entity_nodes.has(local_entity_id):
		var ev_v: Variant = _entity_nodes[local_entity_id]
		if ev_v is EntityView:
			var ev: EntityView = ev_v
			if is_instance_valid(ev):
				if action == "eat" or action == "feed":
					ev.trigger_action_anim(4, 0.5)
				else:
					ev.trigger_action_anim(5, 0.35)
	if (action == "eat" or action == "feed") and held_oid > 0 and is_instance_valid(audio_manager) and asset_loader != null:
		var fdef: Dictionary = asset_loader.resolve_object(held_oid)
		var es: String = str(fdef.get("eating_sound", ""))
		if es != "":
			var _pe: bool = audio_manager.play_sound_spec(es)
