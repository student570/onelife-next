class_name WorldViewTileAnim
extends RefCounted
## Per-frame moving tile interpolation and tile animation registration/stepping for WorldView.


static func process_moving_tiles(wv: WorldView, delta: float) -> void:
	if wv._moving_tiles.is_empty():
		return
	wv._finished_moving_tiles_buf.clear()
	for coord_v: Variant in wv._moving_tiles:
		var coord: Vector2i = coord_v
		var m_info: Dictionary = wv._moving_tiles[coord]
		if not wv._tile_nodes.has(coord):
			wv._finished_moving_tiles_buf.append(coord)
			continue
		var v_v: Variant = wv._tile_nodes[coord]
		if not (v_v is LayeredObjectView) or not is_instance_valid(v_v):
			wv._finished_moving_tiles_buf.append(coord)
			continue
		var view: LayeredObjectView = v_v
		var elapsed: float = float(m_info.get("elapsed", 0.0)) + delta
		var dur: float = maxf(0.05, float(m_info.get("duration", 0.25)))
		var t: float = clampf(elapsed / dur, 0.0, 1.0)
		var start_pos: Vector2 = m_info.get("start_pos", view.position)
		var end_pos: Vector2 = m_info.get("end_pos", Vector2(float(coord.x), -float(coord.y)) * WorldView.TILE_SIZE)
		view.position = start_pos.lerp(end_pos, t)
		m_info["elapsed"] = elapsed
		if t >= 1.0:
			view.position = end_pos
			wv._finished_moving_tiles_buf.append(coord)
	for done_coord: Vector2i in wv._finished_moving_tiles_buf:
		var _em: bool = wv._moving_tiles.erase(done_coord)
		if wv._tile_nodes.has(done_coord) and wv._tile_nodes[done_coord] is LayeredObjectView:
			var done_view: LayeredObjectView = wv._tile_nodes[done_coord]
			if is_instance_valid(done_view):
				sync_tile_animation_registration(wv, done_coord, done_view, done_view.object_id, false)


static func process_animated_tiles(wv: WorldView, delta: float) -> void:
	if wv._animated_tile_keys.is_empty() or wv.anim_loader == null or not wv.anim_loader.loaded:
		return
	var listener_tile: Vector2i = wv.get_local_tile_pos()
	var center_tile: Vector2i = listener_tile
	if wv._camera != null and is_instance_valid(wv._camera):
		center_tile = Vector2i(roundi(wv._camera.position.x / WorldView.TILE_SIZE), roundi(-wv._camera.position.y / WorldView.TILE_SIZE))
	wv._stale_animated_tiles_buf.clear()
	for coord_v: Variant in wv._animated_tile_keys:
		var coord: Vector2i = coord_v
		if not wv._tile_nodes.has(coord):
			wv._stale_animated_tiles_buf.append(coord)
			continue
		var v_v: Variant = wv._tile_nodes[coord]
		if not (v_v is LayeredObjectView) or not is_instance_valid(v_v):
			wv._stale_animated_tiles_buf.append(coord)
			continue
		if maxi(absi(coord.x - center_tile.x), absi(coord.y - center_tile.y)) > WorldView.ANIM_VISIBLE_RADIUS_TILES:
			continue
		var entry: Dictionary = wv._animated_tile_keys[coord]
		var anim_def: Dictionary = wv._to_dict(entry.get("anim_def", {}))
		if anim_def.is_empty():
			continue
		var prev_t: float = float(entry.get("time", 0.0))
		var next_t: float = prev_t + delta
		entry["time"] = next_t
		var lv: LayeredObjectView = v_v
		LayeredAnimator.apply(lv, anim_def, next_t)
		if bool(entry.get("has_sounds", false)) and is_instance_valid(wv.audio_manager):
			var trig: Array[String] = LayeredAnimator.collect_triggered_sounds(anim_def, prev_t, next_t, -1.0)
			for spec: String in trig:
				var _pt: bool = wv.audio_manager.play_sound_spec_at(spec, coord, listener_tile)
	for sc: Vector2i in wv._stale_animated_tiles_buf:
		var _es: bool = wv._animated_tile_keys.erase(sc)


static func sync_tile_animation_registration(
	wv: WorldView,
	coord: Vector2i,
	view: LayeredObjectView,
	oid: int,
	is_moving: bool,
	inherited_anim: Dictionary = {},
) -> void:
	if oid <= 0 or wv.anim_loader == null or not wv.anim_loader.loaded:
		var _ea: bool = wv._animated_tile_keys.erase(coord)
		return
	var desired_type: int = LayeredAnimator.ANIM_MOVING if is_moving else LayeredAnimator.ANIM_GROUND
	var anim_def: Dictionary = wv.anim_loader.get_animation(oid, desired_type, wv.asset_loader)
	if anim_def.is_empty() and is_moving:
		desired_type = LayeredAnimator.ANIM_GROUND
		anim_def = wv.anim_loader.get_animation(oid, desired_type, wv.asset_loader)
	if anim_def.is_empty():
		if wv._animated_tile_keys.has(coord):
			var _ea2: bool = wv._animated_tile_keys.erase(coord)
			LayeredAnimator.stop_and_reset(view)
		return
	if wv._animated_tile_keys.has(coord):
		var cur: Dictionary = wv._animated_tile_keys[coord]
		if int(cur.get("oid", 0)) == oid and int(cur.get("anim_type", -1)) == desired_type:
			return
	var has_sounds: bool = not wv._to_arr(anim_def.get("sounds", [])).is_empty()
	if not inherited_anim.is_empty():
		if int(inherited_anim.get("oid", 0)) == oid and int(inherited_anim.get("anim_type", -1)) == desired_type:
			wv._animated_tile_keys[coord] = {
				"time": float(inherited_anim.get("time", 0.0)),
				"oid": oid,
				"anim_type": desired_type,
				"anim_def": anim_def,
				"has_sounds": has_sounds,
			}
			return
	LayeredAnimator.stop_and_reset(view)
	var phase: float = 0.0 if bool(anim_def.get("force_zero_start", false)) else float(posmod(coord.x * 31 + coord.y * 17, 100)) * 0.05
	wv._animated_tile_keys[coord] = {
		"time": phase,
		"oid": oid,
		"anim_type": desired_type,
		"anim_def": anim_def,
		"has_sounds": has_sounds,
	}
