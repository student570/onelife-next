class_name WorldView
extends Node2D
## 3-layer 2D world renderer: GroundLayer (-10), TileLayer (0, y_sort), EntityLayer (10, y_sort).

const TILE_SIZE: float = 48.0
const CHUNK_SIZE: int = 32
const QUAD_SIZE: int = 16
const HYDRATE_TILES_PER_FRAME: int = 32
const SYNC_TILE_THRESHOLD: int = 16
const CULL_RADIUS_CHUNKS: int = 2
const MOVE_INTERP_SPEED_TPS: float = 4.2
const SNAP_DISTANCE_TILES: float = 4.0
const LayeredObjectViewScript = preload("res://scripts/world/layered_object_view.gd")
const EntityViewScript = preload("res://scripts/world/entity_view.gd")
const ChunkHydrationQueueScript = preload("res://scripts/world/chunk_hydration_queue.gd")
const AnimationBundleLoaderScript = preload("res://scripts/assets/animation_bundle_loader.gd")
const AudioManagerScript = preload("res://scripts/audio/audio_manager.gd")

var asset_loader: AssetBundleLoader = null
var anim_loader: AnimationBundleLoaderScript = null
var audio_manager: AudioManagerScript = null
var local_entity_id: int = 0

var _ground_layer: Node2D = null
var _tile_layer: Node2D = null
var _entity_layer: Node2D = null
var _quad_biomes: Dictionary = {}
var _quad_nodes: Dictionary = {}
var _ground_biomes: Dictionary = {}
var _ground_nodes: Dictionary = {}
var _tiles: Dictionary = {}
var _tile_nodes: Dictionary = {}
var _floor_nodes: Dictionary = {}
var _hydrated_chunks: Dictionary = {}
var _entities: Dictionary = {}
var _entity_nodes: Dictionary = {}
var _camera: Camera2D = null
var _vog_enabled: bool = false
var _vog_pos: Vector2 = Vector2.ZERO
var _camera_paused: bool = false
var _hydration_queue: ChunkHydrationQueueScript = ChunkHydrationQueueScript.new()
var _last_cull_chunk: Vector2i = Vector2i.ZERO
var _has_cull_chunk: bool = false


func _ready() -> void:
	_ensure_layers()
	_camera = Camera2D.new()
	_camera.enabled = true
	_camera.position_smoothing_enabled = true
	_camera.position_smoothing_speed = 10.0
	add_child(_camera)


func _ensure_layers() -> void:
	if _ground_layer == null:
		_ground_layer = Node2D.new()
		_ground_layer.name = "GroundLayer"
		_ground_layer.z_index = -10
		add_child(_ground_layer)
	if _tile_layer == null:
		_tile_layer = Node2D.new()
		_tile_layer.name = "TileLayer"
		_tile_layer.z_index = 0
		_tile_layer.y_sort_enabled = true
		add_child(_tile_layer)
	if _entity_layer == null:
		_entity_layer = Node2D.new()
		_entity_layer.name = "EntityLayer"
		_entity_layer.z_index = 10
		_entity_layer.y_sort_enabled = true
		add_child(_entity_layer)


func clear_world() -> void:
	for qn_v: Variant in _quad_nodes.values():
		if qn_v is Node:
			var n: Node = qn_v
			n.queue_free()
	for gn_v: Variant in _ground_nodes.values():
		if gn_v is Node:
			var n: Node = gn_v
			n.queue_free()
	for sp_v: Variant in _tile_nodes.values():
		if sp_v is Node:
			var n: Node = sp_v
			n.queue_free()
	for en_v: Variant in _entity_nodes.values():
		if en_v is Node:
			var n: Node = en_v
			n.queue_free()
	_quad_biomes.clear()
	_quad_nodes.clear()
	_ground_biomes.clear()
	_ground_nodes.clear()
	_tiles.clear()
	_tile_nodes.clear()
	_hydrated_chunks.clear()
	_entities.clear()
	_entity_nodes.clear()
	_hydration_queue.clear()
	_has_cull_chunk = false
	local_entity_id = 0
	_vog_enabled = false
	_vog_pos = Vector2.ZERO
	if _camera != null:
		_camera.position = Vector2.ZERO
		_camera.reset_smoothing()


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


func apply_chunk_delta(msg: Dictionary) -> void:
	_ensure_layers()
	var has_chunk_key: bool = msg.has("chunk_x") and msg.has("chunk_y")
	var chunk_key: Vector2i = Vector2i(int(msg.get("chunk_x", 0)), int(msg.get("chunk_y", 0)))
	var is_hydrated: bool = has_chunk_key and _hydrated_chunks.has(chunk_key)

	var quads: Array = _to_arr(msg.get("biome_quads", []))
	if has_chunk_key and quads.size() >= 4:
		var cx: int = chunk_key.x
		var cy: int = chunk_key.y
		var base_x: int = cx * CHUNK_SIZE
		var base_y: int = cy * CHUNK_SIZE
		for qi: int in range(4):
			var lx: int = QUAD_SIZE if (qi == 1 or qi == 3) else 0
			var ly: int = QUAD_SIZE if qi >= 2 else 0
			var quad_key: Vector2i = Vector2i(cx * 2 + (qi % 2), cy * 2 + int(qi / 2))
			_refresh_ground_quad(quad_key, base_x + lx, base_y + ly, int(quads[qi]))

	var tiles_arr: Array = _to_arr(msg.get("tiles", []))
	var sync_apply: bool = (not has_chunk_key) or tiles_arr.size() <= SYNC_TILE_THRESHOLD
	for t_v: Variant in tiles_arr:
		var td: Dictionary = _to_dict(t_v)
		var tx: int = int(td.get("x", 0))
		var ty: int = int(td.get("y", 0))
		var oid: int = int(td.get("object_id", 0))
		var coord: Vector2i = Vector2i(tx, ty)
		var has_biome: bool = td.has("biome_id")
		var biome_id: int = int(td.get("biome_id", 0))
		_tiles[coord] = td
		var floor_id: int = int(td.get("floor_id", 0))
		if sync_apply:
			_hydration_queue.remove_coord(coord)
			if has_biome:
				_refresh_ground_visual(coord, biome_id)
			_refresh_floor_visual(coord, floor_id)
			_refresh_tile_visual(coord, oid, is_hydrated)
		else:
			_hydration_queue.enqueue(coord, oid, biome_id, has_biome, is_hydrated)

	if has_chunk_key:
		_hydrated_chunks[chunk_key] = true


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
		_entities.erase(rid)
		if _entity_nodes.has(rid):
			var n_v: Variant = _entity_nodes[rid]
			if n_v is Node2D:
				var node: Node2D = n_v
				node.queue_free()
			_entity_nodes.erase(rid)
	if local_entity_id > 0 and _entities.has(local_entity_id):
		var local_tile: Vector2i = get_local_tile_pos()
		var p_chunk: Vector2i = ChunkHydrationQueueScript.tile_to_chunk(local_tile, CHUNK_SIZE)
		if not _has_cull_chunk or p_chunk != _last_cull_chunk:
			_has_cull_chunk = true
			_last_cull_chunk = p_chunk
			_hydration_queue.cull_far_chunks(
				p_chunk, CULL_RADIUS_CHUNKS, CHUNK_SIZE, _hydrated_chunks,
				_quad_biomes, _quad_nodes, _tile_nodes, _tiles, _ground_nodes, _ground_biomes, _floor_nodes
			)


func get_local_tile_pos() -> Vector2i:
	if not _entities.has(local_entity_id):
		return Vector2i.ZERO
	var ed: Dictionary = _to_dict(_entities[local_entity_id])
	return Vector2i(roundi(float(ed.get("x", 0.0))), roundi(float(ed.get("y", 0.0))))


func get_tile_data(tile: Vector2i) -> Dictionary:
	return _to_dict(_tiles.get(tile, {}))


func get_local_entity_data() -> Dictionary:
	return _to_dict(_entities.get(local_entity_id, {}))


func get_other_entity_at_tile(tile: Vector2i) -> int:
	for eid_v: Variant in _entities.keys():
		var eid: int = int(eid_v)
		if eid == local_entity_id:
			continue
		var ed: Dictionary = _to_dict(_entities[eid])
		if roundi(float(ed.get("x", 0.0))) == tile.x and roundi(float(ed.get("y", 0.0))) == tile.y:
			return eid
	return 0


func get_hover_summary(screen_pos: Vector2) -> String:
	var tile: Vector2i = screen_to_tile(screen_pos)
	for eid_v: Variant in _entities.keys():
		var eid: int = int(eid_v)
		var ed: Dictionary = _to_dict(_entities[eid])
		if roundi(float(ed.get("x", 0.0))) == tile.x and roundi(float(ed.get("y", 0.0))) == tile.y:
			var ename: String = str(ed.get("name", ""))
			var eage: int = roundi(float(ed.get("age", 0.0)))
			var label: String = ename if ename != "" else ("实体 #%d" % eid)
			return "%s (%d岁) @(%d,%d)" % [label, eage, tile.x, tile.y]
	if _tiles.has(tile):
		var td: Dictionary = _to_dict(_tiles[tile])
		var oid: int = int(td.get("object_id", 0))
		if oid > 0 and asset_loader != null:
			var oname: String = asset_loader.get_object_display_name(oid)
			var extra: String = ""
			var cont: Array = _to_arr(td.get("contained_ids", []))
			if not cont.is_empty():
				extra = " [含 %d 件]" % cont.size()
			return "%s (#%d)%s @(%d,%d)" % [oname, oid, extra, tile.x, tile.y]
	return ""


func screen_to_tile(screen_pos: Vector2) -> Vector2i:
	var world_pos: Vector2 = get_canvas_transform().affine_inverse() * screen_pos
	return Vector2i(roundi(world_pos.x / TILE_SIZE), roundi(-world_pos.y / TILE_SIZE))


func set_vog_state(msg: Dictionary) -> void:
	_vog_enabled = bool(msg.get("enabled", false))
	_vog_pos = Vector2(float(msg.get("center_x", 0)), -float(msg.get("center_y", 0))) * TILE_SIZE
	if _camera != null:
		if _vog_enabled:
			_camera.position = _vog_pos
			_camera.reset_smoothing()
		elif _entity_nodes.has(local_entity_id):
			var ln_v: Variant = _entity_nodes[local_entity_id]
			if ln_v is Node2D:
				var local_node: Node2D = ln_v
				_camera.position = local_node.position
				_camera.reset_smoothing()


func toggle_camera_pause() -> bool:
	_camera_paused = not _camera_paused
	return _camera_paused


func pan_vog(dir: Vector2i, delta: float) -> void:
	if not _vog_enabled or dir == Vector2i.ZERO:
		return
	var pan_speed_px: float = 12.0 * TILE_SIZE
	_vog_pos += Vector2(float(dir.x), -float(dir.y)) * pan_speed_px * delta
	if _camera != null:
		_camera.position = _vog_pos


func show_entity_chat_bubble(msg: Dictionary) -> void:
	var eid: int = int(msg.get("speaker_entity_id", 0))
	if eid <= 0 or not _entity_nodes.has(eid):
		return
	var n_v: Variant = _entity_nodes[eid]
	if n_v is EntityViewScript:
		var ev: EntityViewScript = n_v
		ev.show_chat_bubble(str(msg.get("text", "")), bool(msg.get("is_curse", false)))


func _process(delta: float) -> void:
	var batch: Array[Dictionary] = _hydration_queue.pop_batch(HYDRATE_TILES_PER_FRAME)
	for job: Dictionary in batch:
		var coord: Vector2i = job["coord"]
		if bool(job["has_biome"]):
			_refresh_ground_visual(coord, int(job["biome_id"]))
		_refresh_tile_visual(coord, int(job["oid"]), bool(job["is_hydrated"]))

	var max_step_px: float = MOVE_INTERP_SPEED_TPS * TILE_SIZE * delta
	var snap_dist_px: float = SNAP_DISTANCE_TILES * TILE_SIZE
	for eid_v: Variant in _entity_nodes.keys():
		var eid: int = int(eid_v)
		if not _entities.has(eid):
			continue
		var ed: Dictionary = _to_dict(_entities[eid])
		var n_v: Variant = _entity_nodes[eid]
		if n_v is EntityViewScript:
			var ev: EntityViewScript = n_v
			var target_pos: Vector2 = Vector2(float(ed.get("x", 0.0)), -float(ed.get("y", 0.0))) * TILE_SIZE
			if ev.position.distance_to(target_pos) > snap_dist_px:
				ev.position = target_pos
				if eid == local_entity_id and _camera != null and not _vog_enabled:
					_camera.position = ev.position
					_camera.reset_smoothing()
			else:
				ev.position = ev.position.move_toward(target_pos, max_step_px)
			ev.step_animation(delta, asset_loader, anim_loader)
	if _camera != null:
		if _vog_enabled:
			_camera.position = _vog_pos
		elif not _camera_paused and _entity_nodes.has(local_entity_id):
			var ln_v: Variant = _entity_nodes[local_entity_id]
			if ln_v is Node2D:
				var local_node: Node2D = ln_v
				_camera.position = local_node.position


func _refresh_ground_quad(quad_key: Vector2i, qx: int, qy: int, biome_id: int) -> void:
	if asset_loader == null:
		return
	if _quad_biomes.has(quad_key) and int(_quad_biomes[quad_key]) == biome_id and _quad_nodes.has(quad_key):
		return
	_quad_biomes[quad_key] = biome_id
	var sp: Sprite2D
	if _quad_nodes.has(quad_key):
		var q_v: Variant = _quad_nodes[quad_key]
		if q_v is Sprite2D:
			sp = q_v
		else:
			return
	else:
		sp = Sprite2D.new()
		sp.position = Vector2(float(qx) + 7.5, -(float(qy) + 7.5)) * TILE_SIZE
		sp.texture_repeat = CanvasItem.TEXTURE_REPEAT_ENABLED
		sp.region_enabled = true
		_ground_layer.add_child(sp)
		_quad_nodes[quad_key] = sp
	var tex: Texture2D = asset_loader.get_ground_texture(biome_id)
	sp.texture = tex
	if tex != null:
		var sz: Vector2 = tex.get_size()
		if sz.x > 0.0 and sz.y > 0.0:
			var px_per_tile: float = 128.0 if sz.x >= 256.0 else sz.x
			sp.region_rect = Rect2(0.0, 0.0, px_per_tile * float(QUAD_SIZE), px_per_tile * float(QUAD_SIZE))
			var s: float = TILE_SIZE / px_per_tile
			sp.scale = Vector2(s, s)


func _refresh_ground_visual(coord: Vector2i, biome_id: int) -> void:
	if asset_loader == null:
		return
	if _ground_biomes.has(coord) and int(_ground_biomes[coord]) == biome_id and _ground_nodes.has(coord):
		return
	_ground_biomes[coord] = biome_id
	var sp: Sprite2D
	if _ground_nodes.has(coord):
		var g_v: Variant = _ground_nodes[coord]
		if g_v is Sprite2D:
			sp = g_v
		else:
			return
	else:
		sp = Sprite2D.new()
		sp.position = Vector2(float(coord.x), -float(coord.y)) * TILE_SIZE
		_ground_layer.add_child(sp)
		_ground_nodes[coord] = sp
	var tex: Texture2D = asset_loader.get_ground_texture(biome_id)
	sp.texture = tex
	if tex != null:
		var sz: Vector2 = tex.get_size()
		if sz.x > 0.0 and sz.y > 0.0:
			if sz.x >= 256.0:
				var grid_n: int = maxi(1, int(sz.x / 128.0))
				var gx: int = posmod(coord.x, grid_n)
				var gy: int = posmod(-coord.y, grid_n)
				sp.region_enabled = true
				sp.region_rect = Rect2(float(gx) * 128.0, float(gy) * 128.0, 128.0, 128.0)
				sp.scale = Vector2(TILE_SIZE / 128.0, TILE_SIZE / 128.0)
			else:
				sp.region_enabled = false
				sp.scale = Vector2(TILE_SIZE / sz.x, TILE_SIZE / sz.y)


func _refresh_floor_visual(coord: Vector2i, floor_id: int) -> void:
	if floor_id <= 0:
		if _floor_nodes.has(coord):
			var old_v: Variant = _floor_nodes[coord]
			if old_v is Node:
				var old_node: Node = old_v
				old_node.queue_free()
			_floor_nodes.erase(coord)
		return
	var fview: LayeredObjectViewScript
	if _floor_nodes.has(coord) and _floor_nodes[coord] is LayeredObjectViewScript:
		fview = _floor_nodes[coord]
	else:
		fview = LayeredObjectViewScript.new()
		fview.position = Vector2(float(coord.x), -float(coord.y)) * TILE_SIZE
		fview.z_index = 1
		_ground_layer.add_child(fview)
		_floor_nodes[coord] = fview
	fview.set_object(floor_id, asset_loader)


func _refresh_tile_visual(coord: Vector2i, oid: int, is_hydrated: bool = false) -> void:
	if oid <= 0:
		if _tile_nodes.has(coord):
			var old_v: Variant = _tile_nodes[coord]
			if old_v is Node:
				var old_node: Node = old_v
				old_node.queue_free()
			_tile_nodes.erase(coord)
		return
	var view: LayeredObjectViewScript
	if _tile_nodes.has(coord):
		var v_v: Variant = _tile_nodes[coord]
		if v_v is LayeredObjectViewScript:
			view = v_v
		else:
			return
	else:
		view = LayeredObjectViewScript.new()
		view.position = Vector2(float(coord.x), -float(coord.y)) * TILE_SIZE
		_tile_layer.add_child(view)
		_tile_nodes[coord] = view
	var prev_oid: int = view.object_id
	view.set_object(oid, asset_loader)
	if asset_loader != null:
		var fdef: Dictionary = asset_loader.resolve_object(oid)
		var ftags_v: Variant = fdef.get("tags", {})
		var is_floor_hugging: bool = false
		if ftags_v is Dictionary:
			var ftags: Dictionary = ftags_v
			is_floor_hugging = bool(ftags.get("floor_hugging", false))
		if is_floor_hugging:
			view.z_index = -1
		else:
			view.z_index = 0
	var old_cont: Node = view.get_node_or_null("Contained")
	if old_cont != null:
		view.remove_child(old_cont)
		old_cont.queue_free()
	var td: Dictionary = _to_dict(_tiles.get(coord, {}))
	var cont_ids: Array = _to_arr(td.get("contained_ids", []))
	if not cont_ids.is_empty():
		var cont_root: Node2D = Node2D.new()
		cont_root.name = "Contained"
		cont_root.z_index = 2
		view.add_child(cont_root)
		for ci: int in range(mini(cont_ids.size(), 4)):
			var coid: int = int(cont_ids[ci])
			if coid <= 0:
				continue
			var cv: LayeredObjectViewScript = LayeredObjectViewScript.new()
			cv.scale = Vector2(0.55, 0.55)
			cv.position = Vector2(float(ci % 2) * 14.0 - 7.0, -float(int(ci / 2)) * 12.0 - 6.0)
			cont_root.add_child(cv)
			cv.set_object(coid, asset_loader)
	if is_hydrated and prev_oid != oid and audio_manager != null and asset_loader != null:
		var listener_pos: Vector2i = get_local_tile_pos()
		if prev_oid > 0:
			var pdef: Dictionary = asset_loader.resolve_object(prev_oid)
			var ds: String = str(pdef.get("decay_sound", ""))
			if ds != "":
				audio_manager.play_sound_spec_at(ds, coord, listener_pos)
		if oid > 0:
			var odef: Dictionary = asset_loader.resolve_object(oid)
			var cs: String = str(odef.get("creation_sound", ""))
			if cs != "":
				audio_manager.play_sound_spec_at(cs, coord, listener_pos)


func _refresh_entity_visual(eid: int, ed: Dictionary) -> void:
	var ev: EntityViewScript
	var was_hydrated: bool = false
	var prev_held_id: int = 0
	if _entity_nodes.has(eid):
		var r_v: Variant = _entity_nodes[eid]
		if r_v is EntityViewScript:
			ev = r_v
			was_hydrated = true
			prev_held_id = ev.held_view.object_id
		else:
			return
	else:
		ev = EntityViewScript.new()
		ev.entity_id = eid
		ev.position = Vector2(float(ed.get("x", 0.0)), -float(ed.get("y", 0.0))) * TILE_SIZE
		_entity_layer.add_child(ev)
		_entity_nodes[eid] = ev
		if eid == local_entity_id and _camera != null and not _vog_enabled:
			_camera.position = ev.position
			_camera.reset_smoothing()
	ev.update_from_delta(ed, asset_loader)
	var cur_step_tile: Vector2i = Vector2i(roundi(float(ed.get("x", 0.0))), roundi(float(ed.get("y", 0.0))))
	if was_hydrated and ev.position.distance_to(Vector2(cur_step_tile.x, -cur_step_tile.y) * TILE_SIZE) > 8.0 and audio_manager != null and asset_loader != null:
		var step_td: Dictionary = _to_dict(_tiles.get(cur_step_tile, {}))
		var step_fl: int = int(step_td.get("floor_id", 0))
		if step_fl > 0:
			var sfdef: Dictionary = asset_loader.resolve_object(step_fl)
			var sfs: String = str(sfdef.get("using_sound", ""))
			if sfs != "":
				audio_manager.play_sound_spec_at(sfs, cur_step_tile, get_local_tile_pos())
	var new_held_id: int = int(ed.get("held_object_id", 0))
	if was_hydrated and new_held_id > 0 and new_held_id != prev_held_id and audio_manager != null and asset_loader != null:
		var hdef: Dictionary = asset_loader.resolve_object(new_held_id)
		var us: String = str(hdef.get("using_sound", ""))
		if us != "":
			var src_tile: Vector2i = Vector2i(roundi(float(ed.get("x", 0.0))), roundi(float(ed.get("y", 0.0))))
			audio_manager.play_sound_spec_at(us, src_tile, get_local_tile_pos())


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
		if ev_v is EntityViewScript:
			var ev: EntityViewScript = ev_v
			if action == "eat" or action == "feed":
				ev.trigger_action_anim(4, 0.5)
			else:
				ev.trigger_action_anim(5, 0.35)
	if (action == "eat" or action == "feed") and held_oid > 0 and audio_manager != null and asset_loader != null:
		var fdef: Dictionary = asset_loader.resolve_object(held_oid)
		var es: String = str(fdef.get("eating_sound", ""))
		if es != "":
			audio_manager.play_sound_spec(es)
