class_name WorldViewTiles
extends RefCounted
## Tile & floor visual synchronization, moving tile detachment/attachment, contained items, and tile SFX.


static func is_moving_tile_delta(td: Dictionary) -> bool:
	if int(td.get("object_id", 0)) <= 0:
		return false
	if int(td.get("move_duration_ms", 0)) <= 0:
		return false
	return td.has("from_x") and td.get("from_x", null) != null and td.has("from_y") and td.get("from_y", null) != null


static func apply_tile_delta(wv: WorldView, td: Dictionary, is_hydrated: bool = true) -> void:
	wv._ensure_layers()
	var tx: int = int(td.get("x", 0))
	var ty: int = int(td.get("y", 0))
	var coord: Vector2i = Vector2i(tx, ty)
	var oid: int = int(td.get("object_id", 0))
	var floor_id: int = int(td.get("floor_id", 0))
	wv._tiles[coord] = td
	wv._register_chunk_coord(wv._chunk_tile_coords, coord)
	wv._hydration_queue.remove_coord(coord)
	refresh_floor_visual(wv, coord, floor_id)

	if is_moving_tile_delta(td):
		var from_coord: Vector2i = Vector2i(int(td["from_x"]), int(td["from_y"]))
		var dur_ms: int = int(td.get("move_duration_ms", 0))
		var facing: int = int(td.get("facing", 0))
		var detached: Dictionary = detach_moving_source(wv, from_coord, coord)
		attach_moving_tile_visual(wv, from_coord, coord, oid, dur_ms, facing, is_hydrated, detached)
		wv.tile_object_moved.emit(from_coord, coord, oid)
	else:
		var _em: bool = wv._moving_tiles.erase(coord)
		refresh_tile_visual(wv, coord, oid, is_hydrated)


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
	if from_coord == to_coord or not wv._tile_nodes.has(from_coord):
		return {}
	var src_v: Variant = wv._tile_nodes[from_coord]
	if not (src_v is LayeredObjectView) or not is_instance_valid(src_v):
		return {}
	var src_lv: LayeredObjectView = src_v
	var start_pos: Vector2 = src_lv.position
	var saved_anim: Dictionary = wv._to_dict(wv._animated_tile_keys.get(from_coord, {}))
	var _esrc: bool = wv._tile_nodes.erase(from_coord)
	var prev_td: Dictionary = wv._to_dict(wv._tiles.get(from_coord, {}))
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
	var _ecsrc: bool = wv._tile_contained_cache.erase(from_coord)
	var _easrc: bool = wv._animated_tile_keys.erase(from_coord)
	var _emsrc: bool = wv._moving_tiles.erase(from_coord)
	return {
		"view": src_lv,
		"start_pos": start_pos,
		"anim_entry": saved_anim,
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
	play_tile_transition_audio(wv, coord, prev_oid, oid, is_hydrated)


static func refresh_tile_visual(wv: WorldView, coord: Vector2i, oid: int, is_hydrated: bool = false) -> void:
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
	play_tile_transition_audio(wv, coord, prev_oid, oid, is_hydrated)


static func apply_tile_z_and_contained(
	wv: WorldView, coord: Vector2i, view: LayeredObjectView, oid: int, force_rebuild: bool
) -> void:
	if wv.asset_loader != null:
		var fdef: Dictionary = wv.asset_loader.resolve_object(oid)
		var ftags_v: Variant = fdef.get("tags", {})
		var is_floor_hugging: bool = false
		var is_draw_behind: bool = false
		if ftags_v is Dictionary:
			var ftags: Dictionary = ftags_v
			is_floor_hugging = bool(ftags.get("floor_hugging", false))
			is_draw_behind = bool(ftags.get("draw_behind_player", false))
		view.z_index = -1 if (is_floor_hugging or is_draw_behind) else 0

	var odef_slots: Array = []
	if wv.asset_loader != null:
		var c_odef: Dictionary = wv.asset_loader.resolve_object(oid)
		odef_slots = wv._to_arr(c_odef.get("slots", []))
	var td: Dictionary = wv._to_dict(wv._tiles.get(coord, {}))
	var cont_ids_raw: Array = wv._to_arr(td.get("contained_ids", []))
	var sub_ids_raw: Array = wv._to_arr(td.get("contained_sub_ids", []))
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
			var raw_sub_entry: Array = wv._to_arr(sub_ids_raw[sci])
			var sub_entry: Array[int] = []
			for sv: Variant in raw_sub_entry:
				var soid: int = int(sv)
				sub_entry.append(soid if soid > 0 else 0)
			norm_sub.append(sub_entry)
	var need_cont_rebuild: bool = force_rebuild or not wv._tile_contained_cache.has(coord)
	if not need_cont_rebuild:
		var prev_entry_v: Variant = wv._tile_contained_cache[coord]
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
		wv._tile_contained_cache[coord] = {"oid": oid, "ids": norm_cont, "sub_ids": norm_sub}
		view.set_contained_items(norm_cont, wv.asset_loader, "Contained", norm_sub)


static func play_tile_transition_audio(wv: WorldView, coord: Vector2i, prev_oid: int, oid: int, is_hydrated: bool) -> void:
	if is_hydrated and prev_oid != oid and is_instance_valid(wv.audio_manager) and wv.asset_loader != null:
		var listener_pos: Vector2i = wv.get_local_tile_pos()
		if prev_oid > 0:
			var pdef: Dictionary = wv.asset_loader.resolve_object(prev_oid)
			var ds: String = str(pdef.get("decay_sound", ""))
			if ds != "":
				var _p1: bool = wv.audio_manager.play_sound_spec_at(ds, coord, listener_pos)
		if oid > 0:
			var odef: Dictionary = wv.asset_loader.resolve_object(oid)
			var cs: String = str(odef.get("creation_sound", ""))
			if cs != "":
				var _p2: bool = wv.audio_manager.play_sound_spec_at(cs, coord, listener_pos)
