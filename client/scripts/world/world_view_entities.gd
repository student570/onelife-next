class_name WorldViewEntities
extends RefCounted
## Entity delta sync, leader badges, entity interpolation/camera stepping, and local action feedback.


static func apply_entity_delta(wv: WorldView, msg: Dictionary) -> void:
	wv._ensure_layers()
	var ents_arr: Array = wv._to_arr(msg.get("entities", []))
	for e_v: Variant in ents_arr:
		var ed: Dictionary = wv._to_dict(e_v)
		var eid: int = HudStatsBinder.safe_int(ed, "entity_id", 0)
		if eid <= 0:
			continue
		wv._entities[eid] = ed
		refresh_entity_visual(wv, eid, ed)
	var removed: Array = wv._to_arr(msg.get("removed_ids", []))
	for rid_v: Variant in removed:
		var rid: int = HudStatsBinder.safe_int_val(rid_v, 0)
		if wv._entities.has(rid) and is_instance_valid(wv.audio_manager) and wv.asset_loader != null:
			var old_ed: Dictionary = wv._to_dict(wv._entities[rid])
			var old_oid: int = HudStatsBinder.safe_int(old_ed, "object_id", 0)
			if old_oid > 0:
				var old_tile: Vector2i = Vector2i(roundi(HudStatsBinder.safe_float(old_ed, "x", 0.0)), roundi(HudStatsBinder.safe_float(old_ed, "y", 0.0)))
				var odef: Dictionary = wv.asset_loader.resolve_object(old_oid)
				var ds: String = str(odef.get("decay_sound", ""))
				if ds != "":
					var _pd: bool = wv.audio_manager.play_sound_spec_at(ds, old_tile, wv.get_local_tile_pos())
		var _ee: bool = wv._entities.erase(rid)
		var _el: bool = wv._entity_last_tile.erase(rid)
		if wv._entity_nodes.has(rid):
			var n_v: Variant = wv._entity_nodes[rid]
			if n_v is Node2D:
				var node: Node2D = n_v
				if is_instance_valid(node):
					node.queue_free()
			var _en: bool = wv._entity_nodes.erase(rid)
	if not ents_arr.is_empty() or not removed.is_empty():
		sync_leader_badges(wv)
	if not ents_arr.is_empty():
		wv._has_initial_entities = true
	WorldViewChunks.maybe_cull_far_chunks(wv)


static func sync_leader_badges(wv: WorldView) -> void:
	var leader_ids: Dictionary = {}
	for eid_v: Variant in wv._entities:
		var ed: Dictionary = wv._to_dict(wv._entities[eid_v])
		var lid: int = HudStatsBinder.safe_int(ed, "leader_entity_id", 0)
		if lid > 0:
			leader_ids[lid] = true
	for eid_v: Variant in wv._entity_nodes:
		var eid: int = HudStatsBinder.safe_int_val(eid_v, 0)
		var n_v: Variant = wv._entity_nodes[eid]
		if n_v is EntityView:
			var ev: EntityView = n_v
			if is_instance_valid(ev):
				ev.set_is_leader(leader_ids.has(eid))


static func process_entities_and_camera(wv: WorldView, delta: float) -> void:
	var snap_dist_px: float = WorldView.SNAP_DISTANCE_TILES * WorldView.TILE_SIZE
	var listener_tile: Vector2i = wv.get_local_tile_pos()
	var anim_center_tile: Vector2i = listener_tile
	if wv._camera != null and is_instance_valid(wv._camera):
		anim_center_tile = Vector2i(roundi(wv._camera.position.x / WorldView.TILE_SIZE), roundi(-wv._camera.position.y / WorldView.TILE_SIZE))
	wv._carried_eids_buf.clear()

	for eid_v: Variant in wv._entity_nodes:
		var eid: int = HudStatsBinder.safe_int_val(eid_v, 0)
		if not wv._entities.has(eid):
			continue
		var ed: Dictionary = wv._to_dict(wv._entities[eid])
		var carried_by: int = HudStatsBinder.safe_int(ed, "carried_by_entity_id", 0)
		if carried_by > 0:
			wv._carried_eids_buf.append(eid)
			continue
		var n_v: Variant = wv._entity_nodes[eid]
		if n_v is EntityView:
			var ev: EntityView = n_v
			if not is_instance_valid(ev):
				continue
			var auth_pos: Vector2 = Vector2(HudStatsBinder.safe_float(ed, "x", 0.0), -HudStatsBinder.safe_float(ed, "y", 0.0)) * WorldView.TILE_SIZE
			var target_pos: Vector2 = auth_pos
			var using_visual_queue: bool = false
			if eid == wv.local_entity_id and not wv._local_visual_queue.is_empty():
				if ev.position.distance_to(auth_pos) > snap_dist_px:
					wv._local_visual_queue.clear()
					wv.clear_click_path_preview()
				else:
					var front_tile: Vector2i = wv._local_visual_queue[0]
					target_pos = Vector2(float(front_tile.x), -float(front_tile.y)) * WorldView.TILE_SIZE
					using_visual_queue = true
			var dist_px: float = ev.position.distance_to(target_pos)
			if dist_px > snap_dist_px:
				ev.position = auth_pos
				if eid == wv.local_entity_id:
					wv._local_visual_queue.clear()
					wv.clear_click_path_preview()
					if wv._camera != null and is_instance_valid(wv._camera) and not wv._vog_enabled and not wv._camera_paused:
						wv._camera.position = ev.position
						wv._camera.reset_smoothing()
			else:
				var speed_mult: float = compute_entity_interp_mult(ed, dist_px)
				var step_px: float = WorldView.MOVE_INTERP_SPEED_TPS * speed_mult * WorldView.TILE_SIZE * delta
				var rem_px: float = step_px
				while true:
					var seg_dist_px: float = ev.position.distance_to(target_pos)
					ev.position = ev.position.move_toward(target_pos, rem_px)
					if using_visual_queue and wv._local_visual_queue.size() > 1 and ev.position.distance_squared_to(target_pos) <= 1.0:
						rem_px = maxf(0.0, rem_px - seg_dist_px)
						var reached_tile: Vector2i = wv._local_visual_queue[0]
						wv._local_visual_queue.remove_at(0)
						if wv._path_overlay != null and is_instance_valid(wv._path_overlay):
							wv._path_overlay.advance_to_tile(reached_tile)
						var next_tile: Vector2i = wv._local_visual_queue[0]
						target_pos = Vector2(float(next_tile.x), -float(next_tile.y)) * WorldView.TILE_SIZE
						if ev.has_method("notify_predicted_move"):
							ev.call("notify_predicted_move", next_tile.x - reached_tile.x, wv._compute_local_step_interval())
						if rem_px > 0.0:
							continue
					break
			var ent_tile: Vector2i = Vector2i(roundi(HudStatsBinder.safe_float(ed, "x", 0.0)), roundi(HudStatsBinder.safe_float(ed, "y", 0.0)))
			if eid != wv.local_entity_id and maxi(absi(ent_tile.x - anim_center_tile.x), absi(ent_tile.y - anim_center_tile.y)) > WorldView.ANIM_VISIBLE_RADIUS_TILES:
				continue
			var at_target: bool = ev.position.distance_squared_to(target_pos) <= 1.0
			ev.step_animation(delta, wv.asset_loader, wv.anim_loader, at_target, wv.audio_manager, listener_tile)

	for ceid: int in wv._carried_eids_buf:
		if not wv._entities.has(ceid) or not wv._entity_nodes.has(ceid):
			continue
		var ced: Dictionary = wv._to_dict(wv._entities[ceid])
		var cn_v: Variant = wv._entity_nodes[ceid]
		if not (cn_v is EntityView) or not is_instance_valid(cn_v):
			continue
		var cev: EntityView = cn_v
		var carrier_id: int = HudStatsBinder.safe_int(ced, "carried_by_entity_id", 0)
		var synced_carrier: bool = false
		if carrier_id > 0 and wv._entity_nodes.has(carrier_id):
			var carrier_v: Variant = wv._entity_nodes[carrier_id]
			if carrier_v is EntityView and is_instance_valid(carrier_v):
				var carrier_ev: EntityView = carrier_v
				cev.sync_carried_pose(carrier_ev)
				synced_carrier = true
		if not synced_carrier:
			var fallback_pos: Vector2 = Vector2(HudStatsBinder.safe_float(ced, "x", 0.0), -HudStatsBinder.safe_float(ced, "y", 0.0)) * WorldView.TILE_SIZE
			fallback_pos.y += 0.5
			cev.position = fallback_pos
		var c_tile: Vector2i = Vector2i(roundi(HudStatsBinder.safe_float(ced, "x", 0.0)), roundi(HudStatsBinder.safe_float(ced, "y", 0.0)))
		if ceid != wv.local_entity_id and maxi(absi(c_tile.x - anim_center_tile.x), absi(c_tile.y - anim_center_tile.y)) > WorldView.ANIM_VISIBLE_RADIUS_TILES:
			continue
		cev.step_animation(delta, wv.asset_loader, wv.anim_loader, true, wv.audio_manager, listener_tile)

	if wv._camera != null and is_instance_valid(wv._camera):
		var cur_z: float = wv._camera.zoom.x
		if absf(cur_z - wv._target_zoom) > 0.002:
			var nz: float = lerpf(cur_z, wv._target_zoom, minf(1.0, delta * 12.0))
			if absf(nz - wv._target_zoom) <= 0.002:
				nz = wv._target_zoom
			wv._camera.zoom = Vector2(nz, nz)
		elif cur_z != wv._target_zoom:
			wv._camera.zoom = Vector2(wv._target_zoom, wv._target_zoom)
		if wv._vog_enabled:
			wv._camera.position = wv._vog_pos
		elif not wv._camera_paused and wv._entity_nodes.has(wv.local_entity_id):
			var ln_v: Variant = wv._entity_nodes[wv.local_entity_id]
			if ln_v is Node2D:
				var local_node: Node2D = ln_v
				if is_instance_valid(local_node):
					wv._camera.position = local_node.position


static func compute_entity_interp_mult(ed: Dictionary, dist_px: float) -> float:
	var mult: float = 1.0
	if ed.get("speed_mult", null) != null:
		mult = maxf(0.35, HudStatsBinder.safe_float(ed, "speed_mult", 1.0))
	else:
		var age: float = HudStatsBinder.safe_float(ed, "age", 20.0)
		if age < 3.0:
			mult = 0.6 + 0.1 * maxf(0.0, age)
		elif age < 14.0:
			mult = 0.9 + 0.1 * ((age - 3.0) / 11.0)
		elif age > 45.0:
			mult = maxf(0.75, 1.0 - 0.25 * ((age - 45.0) / 15.0))
		if HudStatsBinder.safe_int(ed, "mounted_object_id", 0) > 0:
			mult *= 1.5
	var dist_tiles: float = dist_px / WorldView.TILE_SIZE
	if dist_tiles > 1.2:
		mult *= clampf(1.0 + (dist_tiles - 1.2) * 0.65, 1.0, 2.5)
	return mult


static func refresh_entity_visual(wv: WorldView, eid: int, ed: Dictionary) -> void:
	var ev: EntityView = null
	var was_hydrated: bool = false
	var prev_held_id: int = 0
	if wv._entity_nodes.has(eid):
		var r_v: Variant = wv._entity_nodes[eid]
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
		ev.position = Vector2(HudStatsBinder.safe_float(ed, "x", 0.0), -HudStatsBinder.safe_float(ed, "y", 0.0)) * WorldView.TILE_SIZE
		wv._entity_layer.add_child(ev)
		wv._entity_nodes[eid] = ev
		if eid == wv.local_entity_id and wv._camera != null and is_instance_valid(wv._camera) and not wv._vog_enabled and not wv._camera_paused:
			wv._camera.position = ev.position
			wv._camera.reset_smoothing()
	ev.update_from_delta(ed, wv.asset_loader)
	var cur_step_tile: Vector2i = Vector2i(roundi(HudStatsBinder.safe_float(ed, "x", 0.0)), roundi(HudStatsBinder.safe_float(ed, "y", 0.0)))
	if eid == wv.local_entity_id and wv._path_overlay != null and is_instance_valid(wv._path_overlay):
		wv._path_overlay.advance_to_tile(cur_step_tile)
	if eid == wv.local_entity_id and not wv._local_visual_queue.is_empty():
		var hit_idx: int = wv._local_visual_queue.find(cur_step_tile)
		if hit_idx >= 0:
			if hit_idx == wv._local_visual_queue.size() - 1:
				wv._local_visual_queue.clear()
				wv.clear_click_path_preview()
			else:
				var cur_tile_px: Vector2 = Vector2(float(cur_step_tile.x), -float(cur_step_tile.y)) * WorldView.TILE_SIZE
				if ev.position.distance_to(cur_tile_px) <= WorldView.TILE_SIZE * 0.35:
					wv._local_visual_queue = wv._local_visual_queue.slice(hit_idx + 1)
				else:
					wv._local_visual_queue = wv._local_visual_queue.slice(hit_idx)
	var tile_changed: bool = false
	if wv._entity_last_tile.has(eid):
		var prev_tile_v: Variant = wv._entity_last_tile[eid]
		if prev_tile_v is Vector2i:
			var prev_tile: Vector2i = prev_tile_v
			tile_changed = prev_tile != cur_step_tile
	wv._entity_last_tile[eid] = cur_step_tile

	if not was_hydrated and wv._has_initial_entities and HudStatsBinder.safe_float(ed, "age", 20.0) < 1.0:
		if is_instance_valid(wv.audio_manager) and wv.asset_loader != null:
			var birth_oid: int = HudStatsBinder.safe_int(ed, "object_id", 19)
			var bdef: Dictionary = wv.asset_loader.resolve_object(birth_oid)
			var bs: String = str(bdef.get("creation_sound", ""))
			if bs == "":
				bs = str(bdef.get("using_sound", ""))
			if bs != "":
				var _pb: bool = wv.audio_manager.play_sound_spec_at(bs, cur_step_tile, wv.get_local_tile_pos())

	if was_hydrated and tile_changed and is_instance_valid(wv.audio_manager) and wv.asset_loader != null:
		var step_td: Dictionary = wv._to_dict(wv._tiles.get(cur_step_tile, {}))
		var step_fl: int = HudStatsBinder.safe_int(step_td, "floor_id", 0)
		if step_fl > 0:
			var sfdef: Dictionary = wv.asset_loader.resolve_object(step_fl)
			var sfs: String = str(sfdef.get("using_sound", ""))
			if sfs != "":
				var _ps: bool = wv.audio_manager.play_sound_spec_at(sfs, cur_step_tile, wv.get_local_tile_pos())

	var new_held_id: int = HudStatsBinder.safe_int(ed, "held_object_id", 0)
	if was_hydrated and eid != wv.local_entity_id and prev_held_id > 0 and new_held_id != prev_held_id:
		if is_instance_valid(wv.audio_manager) and wv.asset_loader != null:
			var prev_def: Dictionary = wv.asset_loader.resolve_object(prev_held_id)
			var food_val: int = HudStatsBinder.safe_int(prev_def, "food_value", 0)
			var eat_snd: String = str(prev_def.get("eating_sound", ""))
			if food_val > 0 and eat_snd != "":
				var tile_at: Dictionary = wv._to_dict(wv._tiles.get(cur_step_tile, {}))
				if HudStatsBinder.safe_int(tile_at, "object_id", 0) != prev_held_id:
					ev.trigger_action_anim(LayeredAnimator.ANIM_EATING, 0.5)
					var _pe_other: bool = wv.audio_manager.play_sound_spec_at(eat_snd, cur_step_tile, wv.get_local_tile_pos())

	if was_hydrated and new_held_id > 0 and new_held_id != prev_held_id and is_instance_valid(wv.audio_manager) and wv.asset_loader != null:
		var hdef: Dictionary = wv.asset_loader.resolve_object(new_held_id)
		var us: String = str(hdef.get("using_sound", ""))
		if us != "":
			var _pu: bool = wv.audio_manager.play_sound_spec_at(us, cur_step_tile, wv.get_local_tile_pos())


static func play_local_action_feedback(wv: WorldView, action: String, held_oid: int = 0) -> void:
	if wv._entity_nodes.has(wv.local_entity_id):
		var ev_v: Variant = wv._entity_nodes[wv.local_entity_id]
		if ev_v is EntityView:
			var ev: EntityView = ev_v
			if is_instance_valid(ev):
				if action == "eat" or action == "feed":
					ev.trigger_action_anim(4, 0.5)
				else:
					ev.trigger_action_anim(5, 0.35)
	if (action == "eat" or action == "feed") and held_oid > 0 and is_instance_valid(wv.audio_manager) and wv.asset_loader != null:
		var fdef: Dictionary = wv.asset_loader.resolve_object(held_oid)
		var es: String = str(fdef.get("eating_sound", ""))
		if es != "":
			var _pe: bool = wv.audio_manager.play_sound_spec(es)
