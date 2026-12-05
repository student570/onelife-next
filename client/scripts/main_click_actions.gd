class_name MainClickActions
extends RefCounted
## Left-click, right-click, pending-use execution, and equipment bar action handlers for OneLifeMain.


static func _sync_path_preview(main: OneLifeMain) -> void:
	if is_instance_valid(main.world_view):
		if main._click_path_queue.is_empty():
			main.world_view.clear_click_path_preview()
		else:
			main.world_view.set_click_path_preview(main._click_path_queue, not main._pending_use.is_empty())


static func _has_bare_hand_transition(loader: AssetBundleLoader, target_oid: int) -> bool:
	if loader == null or target_oid <= 0:
		return false
	var norm_t: int = loader.normalize_recipe_object_id(target_oid)
	var rows: Array[Dictionary] = loader.get_recipes_for(norm_t, -1)
	for r: Dictionary in rows:
		var ra: int = int(r.get("actor", -99))
		if int(r.get("target", 0)) == norm_t and (ra == 0 or ra == -2):
			return true
	if rows.is_empty() and not loader.transitions.is_empty():
		for tr_v: Variant in loader.transitions:
			if tr_v is Array:
				var tr: Array = tr_v
				if tr.size() >= 2:
					var tra: int = int(tr[0])
					if loader.normalize_recipe_object_id(int(tr[1])) == norm_t and (tra == 0 or tra == -2):
						return true
	return false


static func _resolve_left_click_action(
	main: OneLifeMain, ed: Dictionary, held_id: int, held_player_id: int, target_oid: int, tdef: Dictionary
) -> String:
	var act: String = MainItemHelpers.resolve_left_click_action(main, held_id, target_oid)
	if (
		act == "use"
		and held_id == 0
		and held_player_id == 0
		and int(ed.get("mounted_object_id", 0)) == 0
		and MainItemHelpers.is_object_rideable(tdef)
		and not _has_bare_hand_transition(main.asset_loader, target_oid)
	):
		return "mount"
	return act


static func _get_auth_tile(main: OneLifeMain, fallback_tile: Vector2i) -> Vector2i:
	if is_instance_valid(main.world_view) and not main.world_view.get_local_entity_data().is_empty():
		return main.world_view.get_local_tile_pos()
	return fallback_tile

static func resolve_entity_tile(main: OneLifeMain, target_eid: int, fallback_tile: Vector2i) -> Vector2i:
	if target_eid > 0 and is_instance_valid(main.world_view):
		var raw_ent: Variant = main.world_view._entities.get(target_eid, null)
		if raw_ent is Dictionary:
			var ent_d: Dictionary = raw_ent
			return Vector2i(
				roundi(HudStatsBinder.safe_float(ent_d, "x", float(fallback_tile.x))),
				roundi(HudStatsBinder.safe_float(ent_d, "y", float(fallback_tile.y)))
			)
	return fallback_tile


static func try_execute_pending_use(main: OneLifeMain) -> bool:
	if main._pending_use.is_empty() or not is_instance_valid(main.world_view):
		return false
	var target_tile: Vector2i = main._pending_use.get("tile", Vector2i.ZERO)
	var target_oid: int = int(main._pending_use.get("oid", 0))
	var kind: String = str(main._pending_use.get("kind", "left_click"))
	var auth_tile: Vector2i = main.world_view.get_local_tile_pos()
	var walk_done: bool = main._click_path_queue.is_empty() and main._in_flight_steps.is_empty()
	if kind == "entity_left_click":
		var target_eid: int = int(main._pending_use.get("target_eid", 0))
		if target_eid <= 0 or not main.world_view._entities.has(target_eid):
			main._pending_use.clear()
			return false
		var ent_tile: Vector2i = resolve_entity_tile(main, target_eid, target_tile)
		var dist_e: int = maxi(absi(ent_tile.x - auth_tile.x), absi(ent_tile.y - auth_tile.y))
		var ed_e: Dictionary = main.world_view.get_local_entity_data()
		var held_id_e: int = int(ed_e.get("held_object_id", 0))
		var hdef_e: Dictionary = main.asset_loader.resolve_object(held_id_e) if (held_id_e > 0 and main.asset_loader != null) else {}
		var trigger_dist: int = MainItemHelpers.get_entity_trigger_distance(hdef_e)
		if dist_e > trigger_dist or (dist_e >= 1 and WorldViewQueries.has_wall_between(main.world_view, auth_tile, ent_tile)):
			if walk_done:
				main._pending_use.clear()
			return false
		var action_e: String = str(main._pending_use.get("action", "use"))
		main._clear_click_path()
		if is_instance_valid(main.ws_client):
			var _ok_e: bool = main.ws_client.send_tile_action(action_e, ent_tile.x, ent_tile.y)
		if action_e == "feed" or action_e == "use":
			main.world_view.play_local_action_feedback(action_e, held_id_e)
		return true
	var td: Dictionary = main.world_view.get_tile_data(target_tile)
	if kind == "floor_left_click":
		var expected_floor: int = int(main._pending_use.get("floor_id", 0))
		if int(td.get("object_id", 0)) != 0 or int(td.get("floor_id", 0)) != expected_floor:
			main._pending_use.clear()
			return false
		var dist_f: int = maxi(absi(target_tile.x - auth_tile.x), absi(target_tile.y - auth_tile.y))
		if dist_f > 1 or (dist_f >= 1 and WorldViewQueries.has_wall_between(main.world_view, auth_tile, target_tile)):
			if walk_done:
				main._pending_use.clear()
			return false
		var ed_f: Dictionary = main.world_view.get_local_entity_data()
		var held_id_f: int = int(ed_f.get("held_object_id", 0))
		main._clear_click_path()
		if held_id_f > 0 and is_instance_valid(main.ws_client):
			var _ok_fl: bool = main.ws_client.send_tile_action("use", target_tile.x, target_tile.y)
			main.world_view.play_local_action_feedback("use", held_id_f)
		return true
	if int(td.get("object_id", 0)) != target_oid:
		if kind == "left_click" and target_oid > 0 and int(td.get("object_id", 0)) == 0:
			main._clear_click_path()
		else:
			main._pending_use.clear()
		return false
	var dist: int = maxi(absi(target_tile.x - auth_tile.x), absi(target_tile.y - auth_tile.y))
	var manhattan: int = absi(target_tile.x - auth_tile.x) + absi(target_tile.y - auth_tile.y)
	var tdef: Dictionary = main.asset_loader.resolve_object(target_oid) if (target_oid > 0 and main.asset_loader != null) else {}
	var target_side_access: bool = MainItemHelpers.is_object_side_access(tdef)
	if kind == "right_click":
		var rc_ed: Dictionary = main.world_view.get_local_entity_data()
		var rc_held_id: int = int(rc_ed.get("held_object_id", 0))
		var rc_max_dist: int = 1 if (target_oid == 0 and MainItemHelpers.right_click_empty_requires_adjacent(main, rc_ed)) else MainItemHelpers.get_max_interact_distance(main.asset_loader, rc_held_id, target_oid, false)
		if dist > rc_max_dist or (dist >= 1 and WorldViewQueries.has_wall_between(main.world_view, auth_tile, target_tile)) or (target_side_access and auth_tile.y != target_tile.y):
			if walk_done:
				main._pending_use.clear()
			return false
		main._clear_click_path()
		main._handle_right_click(auth_tile, target_tile)
		return true
	var ed: Dictionary = main.world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	var held_player_id: int = int(ed.get("held_player_id", 0))
	var action: String = str(main._pending_use.get("action", "use"))
	var use_dist: int = MainItemHelpers.get_max_interact_distance(main.asset_loader, held_id, target_oid, action == "use")
	if action == "pickup" and held_player_id > 0:
		main._pending_use.clear()
		return false
	var blocked_now: bool = (manhattan > 1) if action == "read" else (dist > use_dist or (dist >= 1 and WorldViewQueries.has_wall_between(main.world_view, auth_tile, target_tile)) or (target_side_access and auth_tile.y != target_tile.y))
	if blocked_now:
		if walk_done:
			main._pending_use.clear()
		return false
	main._clear_click_path()
	if is_instance_valid(main.ws_client):
		if action == "read":
			var _ok_r: bool = main.ws_client.send_say_chat("/read %d %d" % [target_tile.x, target_tile.y])
		else:
			var _ok: bool = main.ws_client.send_tile_action(action, target_tile.x, target_tile.y)
	if action == "use":
		main.world_view.play_local_action_feedback("use", held_id)
	return true


static func on_tile_object_moved(main: OneLifeMain, from_coord: Vector2i, to_coord: Vector2i, oid: int) -> void:
	if main._pending_use.is_empty() or not is_instance_valid(main.world_view):
		return
	var tracked_tile: Vector2i = main._pending_use.get("tile", Vector2i.ZERO)
	var tracked_oid: int = int(main._pending_use.get("oid", 0))
	if tracked_tile != from_coord or tracked_oid != oid:
		return
	var action: String = str(main._pending_use.get("action", "use"))
	var kind: String = str(main._pending_use.get("kind", "left_click"))
	main._pending_use["tile"] = to_coord
	if main._try_execute_pending_use():
		return
	var saved_pending: Dictionary = {"tile": to_coord, "oid": oid, "action": action, "kind": kind}
	var start_tile: Vector2i = main._predicted_tile if main._has_predicted_tile else main.world_view.get_local_tile_pos()
	main._build_click_path(start_tile, to_coord)
	if not main._click_path_queue.is_empty() or (main._has_predicted_tile and not main._in_flight_steps.is_empty()):
		main._pending_use = saved_pending
	_sync_path_preview(main)


static func handle_left_click(main: OneLifeMain, cur_tile: Vector2i, tile: Vector2i) -> void:
	if not is_instance_valid(main.world_view):
		return
	cur_tile = _get_auth_tile(main, cur_tile)
	var ed: Dictionary = main.world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	var held_player_id: int = int(ed.get("held_player_id", 0))
	var hdef: Dictionary = main.asset_loader.resolve_object(held_id) if (held_id > 0 and main.asset_loader != null) else {}
	if tile == cur_tile:
		main._clear_click_path()
		var cur_td: Dictionary = main.world_view.get_tile_data(cur_tile)
		var ground_oid: int = int(cur_td.get("object_id", 0))
		var is_bleeding: bool = is_instance_valid(main.hud) and main.hud._is_bleeding
		var same_other: int = main.world_view.get_other_entity_at_tile(cur_tile)
		if held_id > 0:
			if MainItemHelpers.is_healing_item(hdef) and (is_bleeding or ground_oid == 0):
				if is_instance_valid(main.ws_client):
					var _ok: bool = main.ws_client.send_tile_action("use", tile.x, tile.y)
				main.world_view.play_local_action_feedback("use", held_id)
			elif int(hdef.get("food_value", 0)) > 0 and same_other > 0 and MainItemHelpers.is_entity_baby(main, same_other):
				if is_instance_valid(main.ws_client):
					var _ok: bool = main.ws_client.send_tile_action("feed", tile.x, tile.y)
				main.world_view.play_local_action_feedback("feed", held_id)
			elif ground_oid > 0 and MainItemHelpers.has_transition_between(main.asset_loader, held_id, ground_oid):
				if is_instance_valid(main.ws_client):
					var _ok: bool = main.ws_client.send_tile_action("use", tile.x, tile.y)
				main.world_view.play_local_action_feedback("use", held_id)
			elif int(hdef.get("food_value", 0)) > 0:
				main._pending_eat_oid = held_id
				if is_instance_valid(main.ws_client):
					var _ok: bool = main.ws_client.send_tile_action("eat", tile.x, tile.y)
			elif str(hdef.get("clothing", "n")) != "n":
				if is_instance_valid(main.ws_client):
					var _ok: bool = main.ws_client.send_tile_action("wear", tile.x, tile.y)
			else:
				if is_instance_valid(main.ws_client):
					var _ok: bool = main.ws_client.send_tile_action("use", tile.x, tile.y)
				if ground_oid > 0:
					main.world_view.play_local_action_feedback("use", held_id)
		elif held_player_id == 0 and is_instance_valid(main.ws_client):
			if main.world_view.get_pickupable_baby_at_tile(cur_tile) > 0:
				var _ok_baby: bool = main.ws_client.send_tile_action("pickup", tile.x, tile.y)
			elif ground_oid > 0:
				var cur_tdef: Dictionary = main.asset_loader.resolve_object(ground_oid) if main.asset_loader != null else {}
				var ground_act: String = _resolve_left_click_action(main, ed, 0, held_player_id, ground_oid, cur_tdef)
				if ground_act == "use" and int(cur_td.get("metadata_id", 0)) > 0:
					var _ok_read: bool = main.ws_client.send_say_chat("/read %d %d" % [tile.x, tile.y])
				else:
					var _ok: bool = main.ws_client.send_tile_action(ground_act, tile.x, tile.y)
					if ground_act == "use":
						main.world_view.play_local_action_feedback("use", 0)
			elif MainItemHelpers.has_any_worn_clothing(ed):
				var tx_slot: int = MainItemHelpers.find_worn_transition_slot_index(main.asset_loader, ed, 0)
				var _ok: bool = main.ws_client.send_tile_action("take_worn" if tx_slot >= 0 else "unwear", tile.x, tile.y, tx_slot)
		return
	var dist: int = maxi(absi(tile.x - cur_tile.x), absi(tile.y - cur_tile.y))
	var td: Dictionary = main.world_view.get_tile_data(tile)
	var target_oid: int = int(td.get("object_id", 0))
	var target_floor_id: int = int(td.get("floor_id", 0))
	var target_meta_id: int = int(td.get("metadata_id", 0))
	var tdef: Dictionary = main.asset_loader.resolve_object(target_oid) if (target_oid > 0 and main.asset_loader != null) else {}
	var other_eid: int = main.world_view.get_other_entity_at_tile(tile)
	var pending_entity_act: String = ""
	if other_eid > 0:
		if int(hdef.get("food_value", 0)) > 0:
			if not MainItemHelpers.should_prefer_object_over_feed(main, other_eid, held_id, target_oid, tdef):
				pending_entity_act = "feed"
		elif held_id > 0 and MainItemHelpers.is_healing_item(hdef):
			pending_entity_act = "use"
		elif held_id > 0 and MainItemHelpers.is_deadly_weapon(hdef):
			pending_entity_act = "use"
		elif held_id == 0 and held_player_id == 0 and main.world_view.get_pickupable_baby_at_tile(tile) > 0:
			pending_entity_act = "pickup"
	var entity_trigger_dist: int = MainItemHelpers.get_entity_trigger_distance(hdef)
	if other_eid > 0 and dist <= entity_trigger_dist and pending_entity_act != "" and not WorldViewQueries.has_wall_between(main.world_view, cur_tile, tile):
		main._clear_click_path()
		if is_instance_valid(main.ws_client):
			var _ok: bool = main.ws_client.send_tile_action(pending_entity_act, tile.x, tile.y)
		if pending_entity_act == "feed" or pending_entity_act == "use":
			main.world_view.play_local_action_feedback(pending_entity_act, held_id)
		return
	var target_side_access: bool = MainItemHelpers.is_object_side_access(tdef)
	var manhattan: int = absi(tile.x - cur_tile.x) + absi(tile.y - cur_tile.y)
	var action_now: String = _resolve_left_click_action(main, ed, held_id, held_player_id, target_oid, tdef) if target_oid > 0 else ""
	var use_dist: int = MainItemHelpers.get_max_interact_distance(main.asset_loader, held_id, target_oid, action_now == "use")
	if pending_entity_act == "" and target_oid > 0 and dist <= use_dist and not WorldViewQueries.has_wall_between(main.world_view, cur_tile, tile):
		var wants_read: bool = held_id == 0 and held_player_id == 0 and target_meta_id > 0 and action_now == "use"
		if wants_read:
			if manhattan <= 1:
				main._clear_click_path()
				if is_instance_valid(main.ws_client):
					var _ok_r: bool = main.ws_client.send_say_chat("/read %d %d" % [tile.x, tile.y])
				return
		elif action_now == "pickup" and held_player_id > 0:
			return
		elif not target_side_access or cur_tile.y == tile.y:
			main._clear_click_path()
			if is_instance_valid(main.ws_client):
				var _ok: bool = main.ws_client.send_tile_action(action_now, tile.x, tile.y)
			if action_now == "use":
				main.world_view.play_local_action_feedback("use", held_id)
			return
	if target_oid == 0 and target_floor_id > 0 and held_id > 0 and dist <= 1 and not WorldViewQueries.has_wall_between(main.world_view, cur_tile, tile):
		main._clear_click_path()
		if is_instance_valid(main.ws_client):
			var _ok_fl: bool = main.ws_client.send_tile_action("use", tile.x, tile.y)
		main.world_view.play_local_action_feedback("use", held_id)
		return
	var start_tile: Vector2i = main._predicted_tile if main._has_predicted_tile else cur_tile
	var path_goal: Vector2i = MainPathfinding.find_side_access_goal(main, start_tile, tile, tdef) if (pending_entity_act == "" and target_oid > 0 and target_side_access) else tile
	main._build_click_path(start_tile, path_goal)
	var has_motion: bool = not main._click_path_queue.is_empty() or not main._in_flight_steps.is_empty()
	if has_motion and other_eid > 0 and pending_entity_act != "":
		main._pending_use = {"tile": tile, "oid": 0, "target_eid": other_eid, "action": pending_entity_act, "kind": "entity_left_click"}
	elif has_motion and target_oid > 0:
		var pending_act: String = _resolve_left_click_action(main, ed, held_id, held_player_id, target_oid, tdef)
		if held_id == 0 and held_player_id == 0 and target_meta_id > 0 and pending_act == "use":
			pending_act = "read"
		if pending_act != "pickup" or held_player_id == 0:
			main._pending_use = {"tile": tile, "oid": target_oid, "action": pending_act, "kind": "left_click"}
	elif has_motion and target_floor_id > 0 and held_id > 0:
		main._pending_use = {"tile": tile, "oid": 0, "floor_id": target_floor_id, "action": "use", "kind": "floor_left_click"}
	_sync_path_preview(main)
	if not main._click_path_queue.is_empty() and main._move_cooldown_sec <= 0.0 and main._in_flight_steps.size() < OneLifeMain.MAX_IN_FLIGHT_STEPS:
		var first_tile: Vector2i = main._click_path_queue.pop_front()
		main._dispatch_predicted_step(first_tile, first_tile - start_tile)


static func handle_right_click(main: OneLifeMain, cur_tile: Vector2i, tile: Vector2i) -> void:
	main._clear_click_path()
	if not is_instance_valid(main.world_view) or not is_instance_valid(main.ws_client):
		return
	cur_tile = _get_auth_tile(main, cur_tile)
	var td: Dictionary = main.world_view.get_tile_data(tile)
	var target_oid: int = int(td.get("object_id", 0))
	var tdef: Dictionary = main.asset_loader.resolve_object(target_oid) if (target_oid > 0 and main.asset_loader != null) else {}
	var target_side_access: bool = MainItemHelpers.is_object_side_access(tdef)
	var ed: Dictionary = main.world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	var dist: int = maxi(absi(tile.x - cur_tile.x), absi(tile.y - cur_tile.y))
	var manhattan: int = absi(tile.x - cur_tile.x) + absi(tile.y - cur_tile.y)
	var rc_dist_limit: int = 1 if (target_oid == 0 and MainItemHelpers.right_click_empty_requires_adjacent(main, ed)) else MainItemHelpers.get_max_interact_distance(main.asset_loader, held_id, target_oid, false)
	if dist > rc_dist_limit or (dist >= 1 and WorldViewQueries.has_wall_between(main.world_view, cur_tile, tile)) or (target_oid > 0 and target_side_access and cur_tile.y != tile.y):
		var start_tile: Vector2i = main._predicted_tile if main._has_predicted_tile else cur_tile
		var path_goal: Vector2i = MainPathfinding.find_side_access_goal(main, start_tile, tile, tdef) if (target_oid > 0 and target_side_access) else tile
		main._build_click_path(start_tile, path_goal)
		if not main._click_path_queue.is_empty() or not main._in_flight_steps.is_empty():
			main._pending_use = {"tile": tile, "oid": target_oid, "action": "right_click", "kind": "right_click"}
		_sync_path_preview(main)
		if not main._click_path_queue.is_empty() and main._move_cooldown_sec <= 0.0 and main._in_flight_steps.size() < OneLifeMain.MAX_IN_FLIGHT_STEPS:
			var first_tile: Vector2i = main._click_path_queue.pop_front()
			main._dispatch_predicted_step(first_tile, first_tile - start_tile)
		return
	var held_player_id: int = int(ed.get("held_player_id", 0))
	var mounted_id: int = int(ed.get("mounted_object_id", 0))
	var hdef: Dictionary = main.asset_loader.resolve_object(held_id) if (held_id > 0 and main.asset_loader != null) else {}
	var htags: Dictionary = hdef.get("tags", {}) if hdef.get("tags", {}) is Dictionary else {}
	var held_slots: int = int(hdef.get("num_slots", 0))
	var held_locked: bool = bool(hdef.get("slots_locked", false)) or bool(htags.get("slots_locked", false))
	var held_cont_raw: Variant = ed.get("held_contained_ids", [])
	var held_cont_cnt: int = MainItemHelpers.count_non_empty_slots(held_cont_raw) if held_cont_raw is Array else 0
	var ttags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
	var target_slots: int = int(tdef.get("num_slots", 0))
	var target_locked: bool = bool(tdef.get("slots_locked", false)) or bool(ttags.get("slots_locked", false))
	var is_rideable: bool = MainItemHelpers.is_object_rideable(tdef)
	var cont_raw: Variant = td.get("contained_ids", [])
	var cont_cnt: int = MainItemHelpers.count_non_empty_slots(cont_raw) if cont_raw is Array else 0
	var held_is_floor: bool = bool(hdef.get("floor", false)) or bool(htags.get("floor", false))
	var target_meta_id: int = int(td.get("metadata_id", 0))
	var _ok: bool = false
	if held_player_id > 0:
		_ok = main.ws_client.send_tile_action("drop", tile.x, tile.y)
	elif held_id > 0 and held_is_floor:
		_ok = main.ws_client.send_tile_action("drop", tile.x, tile.y)
	elif tile == cur_tile and MainEquipmentActions.can_put_held_into_mount(main, ed, held_id, hdef):
		_ok = main.ws_client.send_tile_action("put", tile.x, tile.y)
	elif held_id > 0 and target_oid > 0 and cont_cnt < target_slots and MainItemHelpers.can_put_into(hdef, tdef):
		_ok = main.ws_client.send_tile_action("put", tile.x, tile.y)
	elif held_id > 0 and target_oid > 0 and held_cont_cnt < held_slots and MainItemHelpers.can_put_into(tdef, hdef):
		_ok = main.ws_client.send_tile_action("put", tile.x, tile.y)
	elif held_id > 0 and held_slots > 0 and not held_locked and dist <= 1 and target_oid == 0 and held_cont_cnt > 0:
		_ok = main.ws_client.send_tile_action("take", tile.x, tile.y)
	elif held_id == 0 and target_oid > 0 and cont_cnt > 0 and not target_locked:
		_ok = main.ws_client.send_tile_action("take", tile.x, tile.y)
	elif held_id == 0 and target_oid > 0 and is_rideable and mounted_id == 0:
		_ok = main.ws_client.send_tile_action("mount", tile.x, tile.y)
	elif held_id == 0 and target_oid > 0 and target_meta_id > 0:
		if manhattan <= 1:
			_ok = main.ws_client.send_say_chat("/read %d %d" % [tile.x, tile.y])
		else:
			var start_r: Vector2i = main._predicted_tile if main._has_predicted_tile else cur_tile
			main._build_click_path(start_r, tile)
			if not main._click_path_queue.is_empty() or not main._in_flight_steps.is_empty():
				main._pending_use = {"tile": tile, "oid": target_oid, "action": "read", "kind": "left_click"}
			_sync_path_preview(main)
			if not main._click_path_queue.is_empty() and main._move_cooldown_sec <= 0.0 and main._in_flight_steps.size() < OneLifeMain.MAX_IN_FLIGHT_STEPS:
				var first_r: Vector2i = main._click_path_queue.pop_front()
				main._dispatch_predicted_step(first_r, first_r - start_r)
	elif held_id > 0 and target_oid > 0:
		_ok = main.ws_client.send_tile_action("swap", tile.x, tile.y)
	elif mounted_id > 0 and held_id == 0 and target_oid == 0 and dist <= 1:
		var dismount_tile: Vector2i = MainItemHelpers.find_dismount_target_tile(main, cur_tile) if tile == cur_tile else tile
		_ok = main.ws_client.send_tile_action("dismount", dismount_tile.x, dismount_tile.y)
	elif held_id > 0:
		_ok = main.ws_client.send_tile_action("drop", tile.x, tile.y)


static func on_equipment_clothing_slot_clicked(main: OneLifeMain, slot_index: int, worn_oid: int, button_index: int) -> void:
	MainEquipmentActions.on_equipment_clothing_slot_clicked(main, slot_index, worn_oid, button_index)
static func on_equipment_contained_slot_clicked(main: OneLifeMain, slot_index: int, item_oid: int, button_index: int) -> void:
	MainEquipmentActions.on_equipment_contained_slot_clicked(main, slot_index, item_oid, button_index)
static func on_equipment_mount_badge_clicked(main: OneLifeMain, mounted_oid: int, button_index: int) -> void:
	MainEquipmentActions.on_equipment_mount_badge_clicked(main, mounted_oid, button_index)
static func on_equipment_mount_contained_slot_clicked(main: OneLifeMain, slot_index: int, item_oid: int, button_index: int) -> void:
	MainEquipmentActions.on_equipment_mount_contained_slot_clicked(main, slot_index, item_oid, button_index)
