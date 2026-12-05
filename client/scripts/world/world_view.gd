class_name WorldView
extends Node2D
## 3-layer 2D world renderer: GroundLayer (-10), TileLayer (0, y_sort), EntityLayer (0, y_sort).

signal tile_object_moved(from_coord: Vector2i, to_coord: Vector2i, oid: int)
signal chunk_biomes_updated(cx: int, cy: int, biomes: PackedInt32Array)
signal chunk_biome_bytes_updated(cx: int, cy: int, packed: PackedByteArray)

const TILE_SIZE: float = 48.0
const CHUNK_SIZE: int = 32
const HYDRATE_BUDGET_USEC: int = 2500
const RECYCLE_BUDGET_USEC: int = 1000
const MAX_CULL_NODES_PER_FRAME: int = 30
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
var _path_overlay: WorldPathOverlay = null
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
var _pending_cull_queue: Array[Node] = []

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
var _local_visual_queue: Array[Vector2i] = []
var _carried_eids_buf: Array[int] = []
var _finished_moving_tiles_buf: Array[Vector2i] = []
var _stale_animated_tiles_buf: Array[Vector2i] = []


func _ready() -> void:
	y_sort_enabled = true
	_ensure_layers()
	_camera = Camera2D.new()
	_camera.enabled = true
	_camera.position_smoothing_enabled = true
	_camera.position_smoothing_speed = 12.0
	add_child(_camera)
	_hover_highlight_enabled = ClientSettings.get_int("showMouseOverHighlights", 1) != 0


func _exit_tree() -> void:
	WorldViewChunks.free_pooled_views(self, true)


func _on_hover_overlay_draw() -> void:
	if _hover_overlay == null or not is_instance_valid(_hover_overlay):
		return
	if not _hover_highlight_enabled or not _has_hover_tile:
		return
	var center: Vector2 = Vector2(float(_hover_tile.x), -float(_hover_tile.y)) * TILE_SIZE
	var rect: Rect2 = Rect2(center - Vector2(TILE_SIZE * 0.5, TILE_SIZE * 0.5), Vector2(TILE_SIZE, TILE_SIZE))
	var border_col: Color = WorldHoverHintHelper.resolve_hover_border_color(self, _hover_tile)
	_hover_overlay.draw_rect(rect, Color(border_col.r, border_col.g, border_col.b, 0.14), true)
	_hover_overlay.draw_rect(rect, Color(border_col.r, border_col.g, border_col.b, 0.78), false, 2.0)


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

func get_chunk_biome_bytes(chunk_key: Vector2i) -> PackedByteArray:
	return _ground_renderer.get_chunk_biome_bytes(chunk_key)

func get_pending_cull_count() -> int:
	return _pending_cull_queue.size()


func _get_local_entity_view() -> EntityView:
	if local_entity_id <= 0 or not _entity_nodes.has(local_entity_id):
		return null
	var n_v: Variant = _entity_nodes[local_entity_id]
	if n_v is EntityView and is_instance_valid(n_v):
		var ev: EntityView = n_v
		return ev
	return null


func _compute_local_step_interval() -> float:
	var speed_mult: float = 1.0
	if local_entity_id > 0 and _entities.has(local_entity_id):
		var ed: Dictionary = _to_dict(_entities[local_entity_id])
		speed_mult = maxf(0.35, HudStatsBinder.safe_float(ed, "speed_mult", 1.0))
	return (1.0 / MOVE_INTERP_SPEED_TPS) / speed_mult


func set_local_visual_target(tile: Vector2i) -> void:
	var local_ev: EntityView = _get_local_entity_view()
	var prev_tile: Vector2i = get_local_tile_pos()
	if not _local_visual_queue.is_empty():
		prev_tile = _local_visual_queue[_local_visual_queue.size() - 1]
	elif local_ev != null:
		prev_tile = Vector2i(roundi(local_ev.position.x / TILE_SIZE), roundi(-local_ev.position.y / TILE_SIZE))
	if _local_visual_queue.is_empty() or _local_visual_queue[_local_visual_queue.size() - 1] != tile:
		_local_visual_queue.append(tile)
	if _local_visual_queue.size() == 1 and local_ev != null and local_ev.has_method("notify_predicted_move"):
		var dx: int = tile.x - prev_tile.x
		var step_interval: float = _compute_local_step_interval()
		local_ev.call("notify_predicted_move", dx, step_interval)


func clear_local_visual_target() -> void:
	_local_visual_queue.clear()
	clear_click_path_preview()

func set_click_path_preview(path: Array[Vector2i], has_pending_action: bool = false) -> void:
	_ensure_layers()
	if _path_overlay != null and is_instance_valid(_path_overlay):
		_path_overlay.set_path(path, has_pending_action)

func clear_click_path_preview() -> void:
	if _path_overlay != null and is_instance_valid(_path_overlay):
		_path_overlay.clear_path()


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
	if _path_overlay == null or not is_instance_valid(_path_overlay):
		_path_overlay = WorldPathOverlay.new()
		add_child(_path_overlay)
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


func clear_world() -> void:
	WorldViewChunks.clear_world(self)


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


func apply_tile_delta(td: Dictionary, is_hydrated: bool = true) -> void:
	WorldViewTiles.apply_tile_delta(self, td, is_hydrated)


func apply_chunk_delta(msg: Dictionary) -> void:
	WorldViewChunks.apply_chunk_delta(self, msg)


func apply_entity_delta(msg: Dictionary) -> void:
	WorldViewEntities.apply_entity_delta(self, msg)


func get_local_tile_pos() -> Vector2i:
	if not _entities.has(local_entity_id):
		return Vector2i.ZERO
	var ed: Dictionary = _to_dict(_entities[local_entity_id])
	return Vector2i(roundi(HudStatsBinder.safe_float(ed, "x", 0.0)), roundi(HudStatsBinder.safe_float(ed, "y", 0.0)))


func get_tile_data(tile: Vector2i) -> Dictionary:
	return _to_dict(_tiles.get(tile, {}))


func get_local_entity_data() -> Dictionary:
	return _to_dict(_entities.get(local_entity_id, {}))


func get_pickupable_baby_at_tile(tile: Vector2i) -> int:
	return WorldViewQueries.get_pickupable_baby_at_tile(self, tile)


func get_other_entity_at_tile(tile: Vector2i) -> int:
	return WorldViewQueries.get_other_entity_at_tile(self, tile)


func get_hover_summary(screen_pos: Vector2) -> String:
	var tile: Vector2i = screen_to_tile(screen_pos)
	set_hover_tile(tile, _hover_highlight_enabled)
	return get_hover_summary_for_tile(tile)


func get_hover_summary_for_tile(tile: Vector2i) -> String:
	return WorldViewQueries.get_hover_summary_for_tile(self, tile)


func screen_to_tile(screen_pos: Vector2) -> Vector2i:
	var world_pos: Vector2 = get_canvas_transform().affine_inverse() * screen_pos
	return Vector2i(roundi(world_pos.x / TILE_SIZE), roundi(-world_pos.y / TILE_SIZE))


func set_vog_state(msg: Dictionary) -> void:
	_vog_enabled = HudStatsBinder.safe_bool(msg, "enabled", false)
	_vog_pos = Vector2(HudStatsBinder.safe_float(msg, "center_x", 0.0), -HudStatsBinder.safe_float(msg, "center_y", 0.0)) * TILE_SIZE
	if _camera != null and is_instance_valid(_camera):
		if _vog_enabled:
			_camera.position = _vog_pos
			_camera.reset_smoothing()
		elif not _camera_paused and _entity_nodes.has(local_entity_id):
			var ln_v: Variant = _entity_nodes[local_entity_id]
			if ln_v is Node2D:
				var local_node: Node2D = ln_v
				if is_instance_valid(local_node):
					_camera.position = local_node.position
					_camera.reset_smoothing()
	WorldViewChunks.maybe_cull_far_chunks(self)


func toggle_camera_pause() -> bool:
	_camera_paused = not _camera_paused
	return _camera_paused


func adjust_zoom(steps: float) -> void:
	_target_zoom = clampf(_target_zoom * pow(1.12, steps), ZOOM_MIN, ZOOM_MAX)

func reset_zoom() -> void:
	_target_zoom = 1.0


func pan_vog(dir: Vector2i, delta: float) -> void:
	if not _vog_enabled or dir == Vector2i.ZERO:
		return
	var pan_speed_px: float = 12.0 * TILE_SIZE
	_vog_pos += Vector2(float(dir.x), -float(dir.y)) * pan_speed_px * delta
	if _camera != null and is_instance_valid(_camera):
		_camera.position = _vog_pos
	WorldViewChunks.maybe_cull_far_chunks(self)


func show_entity_chat_bubble(msg: Dictionary) -> void:
	var eid: int = HudStatsBinder.safe_int(msg, "speaker_entity_id", 0)
	if eid <= 0 or not _entity_nodes.has(eid):
		return
	var n_v: Variant = _entity_nodes[eid]
	if n_v is EntityView:
		var ev: EntityView = n_v
		if is_instance_valid(ev):
			ev.show_chat_bubble(HudStatsBinder.safe_str(msg, "text", ""), HudStatsBinder.safe_bool(msg, "is_curse", false))


func _process(delta: float) -> void:
	WorldViewChunks.drain_cull_queue(self)
	WorldViewChunks.drain_recycle_queue(self)
	WorldViewChunks.process_hydration_budget(self)
	var _flushed_halos: int = _ground_renderer._rebuild_dirty_chunks(asset_loader)
	WorldViewTileAnim.process_moving_tiles(self, delta)
	WorldViewTileAnim.process_animated_tiles(self, delta)
	WorldViewEntities.process_entities_and_camera(self, delta)


func is_tile_walkable(tile: Vector2i) -> bool:
	return WorldViewQueries.is_tile_walkable(self, tile)


func play_local_action_feedback(action: String, held_oid: int = 0) -> void:
	WorldViewEntities.play_local_action_feedback(self, action, held_oid)


func _cull_far_chunks(center_chunk: Vector2i) -> void:
	WorldViewChunks.cull_far_chunks(self, center_chunk)
