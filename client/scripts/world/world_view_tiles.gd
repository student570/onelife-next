class_name WorldViewTiles
extends RefCounted
## Tile & floor visual synchronization, moving tile detachment/attachment, contained items, and tile SFX.


static func is_moving_tile_delta(td: Dictionary) -> bool:
	if HudStatsBinder.safe_int(td, "object_id", 0) <= 0:
		return false
	if HudStatsBinder.safe_int(td, "move_duration_ms", 0) <= 0:
		return false
	return td.has("from_x") and td.get("from_x", null) != null and td.has("from_y") and td.get("from_y", null) != null


static func apply_tile_delta(wv: WorldView, td: Dictionary, is_hydrated: bool = true) -> void:
	wv._ensure_layers()
	var tx: int = HudStatsBinder.safe_int(td, "x", 0)
	var ty: int = HudStatsBinder.safe_int(td, "y", 0)
	var coord: Vector2i = Vector2i(tx, ty)
	var oid: int = HudStatsBinder.safe_int(td, "object_id", 0)
	var floor_id: int = HudStatsBinder.safe_int(td, "floor_id", 0)
	wv._tiles[coord] = td
	wv._register_chunk_coord(wv._chunk_tile_coords, coord)
	wv._hydration_queue.remove_coord(coord)
	refresh_floor_visual(wv, coord, floor_id)

	if is_moving_tile_delta(td):
		var from_coord: Vector2i = Vector2i(int(td["from_x"]), int(td["from_y"]))
		var dur_ms: int = int(td.get("move_duration_ms", 0))
		var facing: int = int(td.get("facing", 0))
		var detached: Dictionary = detach_moving_source(wv, from_coord, coord)
		attach_moving_tile_visual(wv, from_coord, coord, oid, dur_ms, facing, is_hydrated, detached, true)
		wv.tile_object_moved.emit(from_coord, coord, oid)
	else:
		var _em: bool = wv._moving_tiles.erase(coord)
		refresh_tile_visual(wv, coord, oid, is_hydrated, true)


static func refresh_floor_visual(wv: WorldView, coord: Vector2i, floor_id: int) -> void:
	if floor_id <= 0:
		if wv._floor_nodes.has(coord):
			var old_v: Variant = wv._floor_nodes[coord]
			if old_v is LayeredObjectView:
				var old_lv: LayeredObjectView = old_v
				wv._release_object_view(old_lv)
			elif old_v is Node:
				var old_node: Node = old_v
				if is_instance_valid(old_node):
					old_node.queue_free()
			var _ef: bool = wv._floor_nodes.erase(coord)
			wv._unregister_chunk_coord(wv._chunk_floor_coords, coord)
		return
	var fview: LayeredObjectView = null
	if wv._floor_nodes.has(coord) and wv._floor_nodes[coord] is LayeredObjectView:
		var existing: LayeredObjectView = wv._floor_nodes[coord]
		if is_instance_valid(existing):
			fview = existing
	if fview == null:
		fview = wv._acquire_object_view(wv._ground_layer)
		fview.position = Vector2(float(coord.x), -float(coord.y)) * WorldView.TILE_SIZE
		fview.z_index = 1
		wv._floor_nodes[coord] = fview
		wv._register_chunk_coord(wv._chunk_floor_coords, coord)
	fview.set_object(floor_id, wv.asset_loader)


static func detach_moving_source(wv: WorldView, from_coord: Vector2i, to_coord: Vector2i) -> Dictionary:
	if from_coord == to_coord:
		return {}
	wv._hydration_queue.remove_coord(from_coord)
	var prev_td: Dictionary = wv._to_dict(wv._tiles.get(from_coord, {}))
	var prev_oid: int = int(prev_td.get("object_id", 0))
	var prev_floor_id: int = int(prev_td.get("floor_id", 0))
	if prev_floor_id > 0:
		wv._tiles[from_coord] = {
			"x": from_coord.x,
			"y": from_coord.y,
			"object_id": 0,
			"floor_id": prev_floor_id,
		}
	else:
		var _etsrc: bool = wv._tiles.erase(from_coord)
		wv._unregister_chunk_coord(wv._chunk_tile_coords, from_coord)
	var saved_anim: Dictionary = wv._to_dict(wv._animated_tile_keys.get(from_coord, {}))
	var _ecsrc: bool = wv._tile_contained_cache.erase(from_coord)
	var _easrc: bool = wv._animated_tile_keys.erase(from_coord)
	var _emsrc: bool = wv._moving_tiles.erase(from_coord)
	if not wv._tile_nodes.has(from_coord):
		return {"prev_oid": prev_oid}
	var src_v: Variant = wv._tile_nodes[from_coord]
	var _esrc: bool = wv._tile_nodes.erase(from_coord)
	if not (src_v is LayeredObjectView) or not is_instance_valid(src_v):
		return {"prev_oid": prev_oid}
	var src_lv: LayeredObjectView = src_v
	return {
		"view": src_lv,
		"start_pos": src_lv.position,
		"anim_entry": saved_anim,
		"prev_oid": src_lv.object_id if src_lv.object_id > 0 else prev_oid,
	}


static func attach_moving_tile_visual(
	wv: WorldView,
	from_coord: Vector2i,
	coord: Vector2i,
	oid: int,
	move_duration_ms: int,
	facing: int,
	is_hydrated: bool,
	detached: Dictionary = {},
	allow_force_sound: bool = true,
) -> void:
	var view: LayeredObjectView = null
	var start_pos: Vector2 = Vector2(float(from_coord.x), -float(from_coord.y)) * WorldView.TILE_SIZE
	var end_pos: Vector2 = Vector2(float(coord.x), -float(coord.y)) * WorldView.TILE_SIZE
	var created_view: bool = false
	var inherited_anim: Dictionary = wv._to_dict(detached.get("anim_entry", {}))

	if detached.has("view") and detached["view"] is LayeredObjectView and is_instance_valid(detached["view"]):
		view = detached["view"]
		start_pos = detached.get("start_pos", view.position)
		if wv._tile_nodes.has(coord):
			var dst_v: Variant = wv._tile_nodes[coord]
			if dst_v is LayeredObjectView and dst_v != view:
				var dst_lv: LayeredObjectView = dst_v
				wv._release_object_view(dst_lv)
			elif dst_v is Node and dst_v != view:
				var dst_n: Node = dst_v
				if is_instance_valid(dst_n):
					dst_n.queue_free()
		wv._tile_nodes[coord] = view

	if view == null:
		if wv._tile_nodes.has(coord) and wv._tile_nodes[coord] is LayeredObjectView:
			var existing: LayeredObjectView = wv._tile_nodes[coord]
			if is_instance_valid(existing):
				view = existing
		if view == null:
			view = wv._acquire_object_view(wv._tile_layer)
			wv._tile_nodes[coord] = view
			created_view = true
		view.position = start_pos

	var prev_oid: int = view.object_id
	if prev_oid <= 0 and int(detached.get("prev_oid", 0)) > 0:
		prev_oid = int(detached.get("prev_oid", 0))
	view.set_object(oid, wv.asset_loader)
	apply_tile_z_and_contained(wv, coord, view, oid, created_view or prev_oid != oid)
	if facing != 0:
		view.set_facing_flipped(facing < 0)
	elif coord.x != from_coord.x:
		view.set_facing_flipped(coord.x < from_coord.x)
	else:
		view.set_facing_flipped(false)

	wv._moving_tiles[coord] = {
		"start_pos": start_pos,
		"end_pos": end_pos,
		"elapsed": 0.0,
		"duration": maxf(0.05, float(move_duration_ms) / 1000.0),
		"oid": oid,
	}
	WorldViewTileAnim.sync_tile_animation_registration(wv, coord, view, oid, true, inherited_anim)
	play_tile_transition_audio(wv, coord, prev_oid, oid, is_hydrated, allow_force_sound)


static func refresh_tile_visual(
	wv: WorldView, coord: Vector2i, oid: int, is_hydrated: bool = false, allow_force_sound: bool = false
) -> void:
	if oid <= 0:
		var prev_removed_oid: int = 0
		var _ea: bool = wv._animated_tile_keys.erase(coord)
		var _em: bool = wv._moving_tiles.erase(coord)
		if wv._tile_nodes.has(coord):
			var old_v: Variant = wv._tile_nodes[coord]
			if old_v is LayeredObjectView:
				var old_lv: LayeredObjectView = old_v
				if is_instance_valid(old_lv):
					prev_removed_oid = old_lv.object_id
					wv._release_object_view(old_lv)
			elif old_v is Node:
				var old_node: Node = old_v
				if is_instance_valid(old_node):
					old_node.queue_free()
			var _et: bool = wv._tile_nodes.erase(coord)
		var _ec: bool = wv._tile_contained_cache.erase(coord)
		if is_hydrated and prev_removed_oid > 0 and is_instance_valid(wv.audio_manager) and wv.asset_loader != null:
			var pdef: Dictionary = wv.asset_loader.resolve_object(prev_removed_oid)
			var ds: String = str(pdef.get("decay_sound", ""))
			if ds != "":
				var _played: bool = wv.audio_manager.play_sound_spec_at(ds, coord, wv.get_local_tile_pos())
		return

	var view: LayeredObjectView = null
	var created_view: bool = false
	if wv._tile_nodes.has(coord):
		var v_v: Variant = wv._tile_nodes[coord]
		if v_v is LayeredObjectView:
			var existing: LayeredObjectView = v_v
			if is_instance_valid(existing):
				view = existing
	if view == null:
		view = wv._acquire_object_view(wv._tile_layer)
		view.position = Vector2(float(coord.x), -float(coord.y)) * WorldView.TILE_SIZE
		wv._tile_nodes[coord] = view
		created_view = true
	else:
		view.position = Vector2(float(coord.x), -float(coord.y)) * WorldView.TILE_SIZE
	var prev_oid: int = view.object_id
	var td_facing: int = int(wv._to_dict(wv._tiles.get(coord, {})).get("facing", 0))
	view.set_facing_flipped(td_facing < 0)
	view.set_object(oid, wv.asset_loader)
	apply_tile_z_and_contained(wv, coord, view, oid, created_view or prev_oid != oid)
	WorldViewTileAnim.sync_tile_animation_registration(wv, coord, view, oid, wv._moving_tiles.has(coord))
	play_tile_transition_audio(wv, coord, prev_oid, oid, is_hydrated, allow_force_sound)


static func apply_tile_z_and_contained(
	wv: WorldView, coord: Vector2i, view: LayeredObjectView, oid: int, force_rebuild: bool
) -> void:
	if wv.asset_loader != null:
		var fdef: Dictionary = wv.asset_loader.resolve_object(oid)
		var ftags_v: Variant = fdef.get("tags", {})
		var is_draw_behind: bool = false
		if ftags_v is Dictionary:
			var ftags: Dictionary = ftags_v
			is_draw_behind = bool(ftags.get("draw_behind_player", false))
		view.z_index = -1 if is_draw_behind else 0

	var td: Dictionary = wv._to_dict(wv._tiles.get(coord, {}))
	var norm: Dictionary = _normalize_tile_contained(wv, oid, td)
	var norm_cont: Array[int] = norm["ids"]
	var norm_sub: Array = norm["sub_ids"]
	var need_cont_rebuild: bool = force_rebuild or not wv._tile_contained_cache.has(coord) or _contained_cache_differs(wv, coord, oid, norm_cont, norm_sub)
	if need_cont_rebuild:
		wv._tile_contained_cache[coord] = {"oid": oid, "ids": norm_cont, "sub_ids": norm_sub}
		view.set_contained_items(norm_cont, wv.asset_loader, "Contained", norm_sub)


static func _normalize_tile_contained(wv: WorldView, oid: int, td: Dictionary) -> Dictionary:
	var odef_slots: Array = []
	if wv.asset_loader != null and oid > 0:
		var c_odef: Dictionary = wv.asset_loader.resolve_object(oid)
		odef_slots = wv._to_arr(c_odef.get("slots", []))
	var cont_ids_raw: Array = wv._to_arr(td.get("contained_ids", []))
	var sub_ids_raw: Array = wv._to_arr(td.get("contained_sub_ids", []))
	var max_cont: int = mini(maxi(odef_slots.size(), 4), 16)
	var norm_cont: Array[int] = []
	var has_any_cont: bool = false
	for ci: int in range(mini(cont_ids_raw.size(), max_cont)):
		var coid: int = HudStatsBinder.safe_int_val(cont_ids_raw[ci], 0)
		norm_cont.append(coid if coid > 0 else 0)
		if coid > 0:
			has_any_cont = true
	if not has_any_cont:
		norm_cont.clear()
	var norm_sub: Array = []
	if has_any_cont and not sub_ids_raw.is_empty():
		for sci: int in range(mini(sub_ids_raw.size(), max_cont)):
			var raw_sub_entry: Array = wv._to_arr(sub_ids_raw[sci])
			var sub_entry: Array[int] = []
			for sv: Variant in raw_sub_entry:
				var soid: int = HudStatsBinder.safe_int_val(sv, 0)
				sub_entry.append(soid if soid > 0 else 0)
			norm_sub.append(sub_entry)
	return {"ids": norm_cont, "sub_ids": norm_sub}


static func _contained_cache_differs(
	wv: WorldView, coord: Vector2i, oid: int, norm_cont: Array[int], norm_sub: Array
) -> bool:
	if not wv._tile_contained_cache.has(coord):
		return not norm_cont.is_empty()
	var prev_entry_v: Variant = wv._tile_contained_cache[coord]
	if not (prev_entry_v is Dictionary):
		return true
	var prev_entry: Dictionary = prev_entry_v
	if HudStatsBinder.safe_int(prev_entry, "oid", -1) != oid:
		return true
	var prev_cont_v: Variant = prev_entry.get("ids", [])
	var prev_sub_v: Variant = prev_entry.get("sub_ids", [])
	if not (prev_cont_v is Array) or not (prev_sub_v is Array):
		return true
	var prev_cont: Array = prev_cont_v
	var prev_sub: Array = prev_sub_v
	if prev_cont.size() != norm_cont.size() or prev_sub.size() != norm_sub.size():
		return true
	for pi: int in range(norm_cont.size()):
		if HudStatsBinder.safe_int_val(prev_cont[pi], 0) != norm_cont[pi]:
			return true
	for pj: int in range(norm_sub.size()):
		if prev_sub[pj] != norm_sub[pj]:
			return true
	return false


static func has_contained_mismatch(wv: WorldView, coord: Vector2i, oid: int, td: Dictionary) -> bool:
	if oid <= 0:
		return false
	var norm: Dictionary = _normalize_tile_contained(wv, oid, td)
	var norm_cont: Array[int] = norm["ids"]
	var norm_sub: Array = norm["sub_ids"]
	return _contained_cache_differs(wv, coord, oid, norm_cont, norm_sub)


static func play_tile_transition_audio(
	wv: WorldView, coord: Vector2i, prev_oid: int, oid: int, is_hydrated: bool, allow_force_sound: bool = false
) -> void:
	if prev_oid == oid or not is_instance_valid(wv.audio_manager) or wv.asset_loader == null:
		return
	var listener_pos: Vector2i = wv.get_local_tile_pos()
	if is_hydrated and prev_oid > 0:
		var pdef: Dictionary = wv.asset_loader.resolve_object(prev_oid)
		var ds: String = str(pdef.get("decay_sound", ""))
		if ds != "":
			var _p1: bool = wv.audio_manager.play_sound_spec_at(ds, coord, listener_pos)
	if oid > 0:
		var odef: Dictionary = wv.asset_loader.resolve_object(oid)
		if is_hydrated or (allow_force_sound and bool(odef.get("creation_sound_force", false))):
			var cs: String = str(odef.get("creation_sound", ""))
			if cs != "":
				var _p2: bool = wv.audio_manager.play_sound_spec_at(cs, coord, listener_pos)
