class_name MainItemHelpers
extends RefCounted
## Object capability checks, target tile pickers, and clothing/container helpers for OneLifeMain.
const DEFAULT_INTERACT_DISTANCE: int = 1
const MAX_RANGED_WEAPON_DISTANCE: int = 3


static func resolve_left_click_action(main: OneLifeMain, held_id: int, target_oid: int) -> String:
	if held_id > 0:
		return "use"
	var tdef: Dictionary = main.asset_loader.resolve_object(target_oid) if main.asset_loader != null else {}
	var ttags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
	if bool(ttags.get("permanent", false)) or bool(ttags.get("blocks_walking", false)):
		return "use"
	return "pickup"


static func is_healing_item(obj_def: Dictionary) -> bool:
	if obj_def.is_empty():
		return false
	var oid: int = int(obj_def.get("id", 0))
	var tags: Dictionary = obj_def.get("tags", {}) if obj_def.get("tags", {}) is Dictionary else {}
	var dummy_parent: int = int(obj_def.get("use_dummy_parent", tags.get("use_dummy_parent", obj_def.get("parent_id", 0))))
	if OneLifeMain.HEAL_ITEM_IDS.has(oid) or (dummy_parent > 0 and OneLifeMain.HEAL_ITEM_IDS.has(dummy_parent)):
		return true
	var hay: String = (
		str(obj_def.get("base_name", "")) + " "
		+ str(obj_def.get("raw_description", "")) + " "
		+ str(tags.get("base_name", "")) + " "
		+ str(tags.get("raw_description", ""))
	).to_lower()
	for ex_kw: String in OneLifeMain.HEAL_ITEM_EXCLUDED_KEYWORDS:
		if hay.contains(ex_kw):
			return false
	for kw: String in OneLifeMain.HEAL_ITEM_KEYWORDS:
		if hay.contains(kw):
			return true
	return false


static func is_object_rideable(obj_def: Dictionary) -> bool:
	if obj_def.is_empty():
		return false
	var oid: int = int(obj_def.get("id", 0))
	if OneLifeMain.NON_RIDEABLE_TEST_IDS.has(oid):
		return false
	var tags: Dictionary = obj_def.get("tags", {}) if obj_def.get("tags", {}) is Dictionary else {}
	var rideable: bool = bool(obj_def.get("rideable", false)) or bool(tags.get("rideable", false))
	if not rideable:
		return false
	var is_floor: bool = bool(obj_def.get("floor", false)) or bool(tags.get("floor", false))
	if is_floor:
		return false
	var speed_mult: float = float(obj_def.get("speed_mult", 1.0))
	var num_slots: int = int(obj_def.get("num_slots", 0))
	var blocks_walk: bool = bool(obj_def.get("blocks_walking", false)) or bool(tags.get("blocks_walking", false))
	if is_nan(speed_mult) or is_inf(speed_mult) or speed_mult <= 0.0 or (blocks_walk and speed_mult <= 1.0 and num_slots <= 0) or int(obj_def.get("food_value", 0)) > 0:
		return false
	var hay: String = (
		str(obj_def.get("base_name", "")) + " "
		+ str(obj_def.get("raw_description", "")) + " "
		+ str(tags.get("base_name", "")) + " "
		+ str(tags.get("raw_description", ""))
	).to_lower()
	if hay.contains("pile of"):
		return false
	return true


static func is_object_side_access(obj_def: Dictionary) -> bool:
	if obj_def.is_empty():
		return false
	if bool(obj_def.get("side_access", false)):
		return true
	var tags: Dictionary = obj_def.get("tags", {}) if obj_def.get("tags", {}) is Dictionary else {}
	return bool(tags.get("side_access", false))


static func can_put_into(item_def: Dictionary, container_def: Dictionary) -> bool:
	if item_def.is_empty() or container_def.is_empty():
		return false
	var c_tags: Dictionary = container_def.get("tags", {}) if container_def.get("tags", {}) is Dictionary else {}
	var num_slots: int = int(container_def.get("num_slots", 0))
	if num_slots <= 0:
		return false
	var c_locked: bool = bool(container_def.get("slots_locked", false)) or bool(c_tags.get("slots_locked", false))
	if c_locked:
		return false
	var slot_size: float = float(container_def.get("slot_size", 0.0))
	if is_nan(slot_size) or is_inf(slot_size) or slot_size < 0.0:
		return false
	var i_tags: Dictionary = item_def.get("tags", {}) if item_def.get("tags", {}) is Dictionary else {}
	var is_containable: bool = bool(item_def.get("containable", false)) or bool(i_tags.get("containable", false))
	if not is_containable:
		return false
	var is_permanent: bool = bool(item_def.get("permanent", false)) or bool(i_tags.get("permanent", false))
	if is_permanent:
		return false
	var contain_size: float = float(item_def.get("contain_size", i_tags.get("contain_size", 1.0)))
	if is_nan(contain_size) or is_inf(contain_size) or contain_size < 0.0:
		return false
	if contain_size > slot_size:
		return false
	var c_id: int = int(container_def.get("id", 0))
	var i_id: int = int(item_def.get("id", 0))
	if c_id > 0 and i_id > 0 and c_id == i_id:
		return false
	var c_base: int = int(container_def.get("use_dummy_parent", 0)) if bool(container_def.get("is_use_dummy", false)) else c_id
	if c_base <= 0:
		c_base = c_id
	var i_base: int = int(item_def.get("use_dummy_parent", 0)) if bool(item_def.get("is_use_dummy", false)) else i_id
	if i_base <= 0:
		i_base = i_id
	if c_base > 0 and i_base > 0 and c_base == i_base:
		return false
	return true


static func find_mount_target_tile(main: OneLifeMain, cur: Vector2i) -> Vector2i:
	if not is_instance_valid(main.world_view):
		return cur
	var candidates: Array[Vector2i] = [
		cur,
		cur + Vector2i(1, 0),
		cur + Vector2i(-1, 0),
		cur + Vector2i(0, 1),
		cur + Vector2i(0, -1),
	]
	for cand: Vector2i in candidates:
		var td: Dictionary = main.world_view.get_tile_data(cand)
		var oid: int = int(td.get("object_id", 0))
		if oid > 0 and main.asset_loader != null:
			var odef: Dictionary = main.asset_loader.resolve_object(oid)
			if is_object_rideable(odef):
				return cand
	return cur


static func find_dismount_target_tile(main: OneLifeMain, cur: Vector2i) -> Vector2i:
	if not is_instance_valid(main.world_view):
		return cur
	var candidates: Array[Vector2i] = [
		cur,
		cur + Vector2i(1, 0),
		cur + Vector2i(-1, 0),
		cur + Vector2i(0, 1),
		cur + Vector2i(0, -1),
	]
	for cand: Vector2i in candidates:
		var td: Dictionary = main.world_view.get_tile_data(cand)
		if int(td.get("object_id", 0)) == 0 and main.world_view.is_tile_walkable(cand):
			return cand
	return cur


static func has_any_worn_clothing(ed: Dictionary) -> bool:
	var raw_cloth: Variant = ed.get("clothing_ids", [])
	if raw_cloth is Array:
		var arr: Array = raw_cloth
		for v: Variant in arr:
			if HudStatsBinder.safe_int_val(v, 0) > 0:
				return true
	return false


static func get_deadly_distance(obj_def: Dictionary) -> int:
	if obj_def.is_empty():
		return 0
	var d: int = int(obj_def.get("deadly_distance", 0))
	if d <= 0:
		var tags: Dictionary = obj_def.get("tags", {}) if obj_def.get("tags", {}) is Dictionary else {}
		d = int(tags.get("deadly_distance", 0))
	return clampi(d, 0, MAX_RANGED_WEAPON_DISTANCE)


static func is_deadly_weapon(obj_def: Dictionary) -> bool:
	if get_deadly_distance(obj_def) <= 0:
		return false
	var tags: Dictionary = obj_def.get("tags", {}) if obj_def.get("tags", {}) is Dictionary else {}
	var hay: String = (
		str(obj_def.get("base_name", "")) + " "
		+ str(obj_def.get("raw_description", "")) + " "
		+ str(tags.get("base_name", "")) + " "
		+ str(tags.get("raw_description", ""))
	).to_lower()
	if hay.contains("snowball"):
		return false
	return true


static func get_entity_trigger_distance(hdef: Dictionary) -> int:
	if is_deadly_weapon(hdef):
		return clampi(get_deadly_distance(hdef), 1, MAX_RANGED_WEAPON_DISTANCE)
	return DEFAULT_INTERACT_DISTANCE

static func get_max_interact_distance(loader: AssetBundleLoader, held_id: int, target_oid: int, allow_use_range: bool = true) -> int:
	var max_d: int = DEFAULT_INTERACT_DISTANCE
	if loader == null:
		return max_d
	if allow_use_range and held_id > 0:
		var deadly_d: int = get_deadly_distance(loader.resolve_object(held_id))
		if deadly_d > DEFAULT_INTERACT_DISTANCE:
			max_d = maxi(max_d, deadly_d)
	if target_oid > 0:
		var tdef: Dictionary = loader.resolve_object(target_oid)
		if is_object_side_access(tdef):
			var ttags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
			var left_r: int = maxi(0, HudStatsBinder.safe_int(tdef, "left_blocking_radius", HudStatsBinder.safe_int(ttags, "left_blocking_radius", 0)))
			var right_r: int = maxi(0, HudStatsBinder.safe_int(tdef, "right_blocking_radius", HudStatsBinder.safe_int(ttags, "right_blocking_radius", 0)))
			max_d = maxi(max_d, 1 + maxi(left_r, right_r))
	return max_d


static func count_non_empty_slots(arr: Array) -> int:
	var cnt: int = 0
	for v: Variant in arr:
		if v != null and int(v) > 0:
			cnt += 1
	return cnt


static func right_click_empty_requires_adjacent(main: OneLifeMain, ed: Dictionary) -> bool:
	var held_id: int = int(ed.get("held_object_id", 0))
	var mounted_id: int = int(ed.get("mounted_object_id", 0))
	if mounted_id > 0 and held_id == 0:
		return true
	if held_id > 0:
		var hdef: Dictionary = main.asset_loader.resolve_object(held_id) if main.asset_loader != null else {}
		var htags: Dictionary = hdef.get("tags", {}) if hdef.get("tags", {}) is Dictionary else {}
		var held_slots: int = int(hdef.get("num_slots", 0))
		var held_locked: bool = bool(hdef.get("slots_locked", false)) or bool(htags.get("slots_locked", false))
		var held_cont_raw: Variant = ed.get("held_contained_ids", [])
		var held_cont_cnt: int = count_non_empty_slots(held_cont_raw) if held_cont_raw is Array else 0
		if held_slots > 0 and not held_locked and held_cont_cnt > 0:
			return true
	return false


static func is_entity_baby(main: OneLifeMain, eid: int) -> bool:
	if eid <= 0 or not is_instance_valid(main.world_view):
		return false
	var raw_ent: Variant = main.world_view._entities.get(eid, null)
	if raw_ent is Dictionary:
		var ent_d: Dictionary = raw_ent
		return float(ent_d.get("age", 20.0)) < 3.0
	return false


static func has_transition_between(loader: AssetBundleLoader, actor_oid: int, target_oid: int) -> bool:
	if loader == null or actor_oid <= 0 or target_oid <= 0:
		return false
	var norm_a: int = loader.normalize_recipe_object_id(actor_oid)
	var norm_t: int = loader.normalize_recipe_object_id(target_oid)
	var rows: Array[Dictionary] = loader.get_recipes_for(norm_t, -1)
	for r: Dictionary in rows:
		var ra: int = int(r.get("actor", 0))
		var rt: int = int(r.get("target", 0))
		if rt == norm_t and (ra == norm_a or ra == -2):
			return true
	if rows.is_empty() and not loader.transitions.is_empty():
		for tr_v: Variant in loader.transitions:
			if tr_v is Array:
				var tr: Array = tr_v
				if tr.size() >= 2:
					var tra: int = loader.normalize_recipe_object_id(int(tr[0]))
					var trt: int = loader.normalize_recipe_object_id(int(tr[1]))
					if trt == norm_t and (tra == norm_a or tra == -2):
						return true
	return false


static func has_worn_transition(loader: AssetBundleLoader, held_id: int, worn_oid: int) -> bool:
	if loader == null or worn_oid <= 0:
		return false
	var wdef: Dictionary = loader.resolve_object(worn_oid)
	var wslot: String = str(wdef.get("clothing", "n"))
	if wslot == "n" or wslot == "":
		return false
	var norm_t: int = loader.normalize_recipe_object_id(worn_oid)
	var actor_cands: Array[int] = [loader.normalize_recipe_object_id(held_id) if held_id > 0 else 0]
	if held_id == 493:
		actor_cands.append(151)
	var rows: Array[Dictionary] = loader.get_recipes_for(norm_t, -1)
	for r: Dictionary in rows:
		var ra: int = HudStatsBinder.safe_int(r, "actor", -99)
		var rt: int = HudStatsBinder.safe_int(r, "target", -99)
		var nt: int = HudStatsBinder.safe_int(r, "new_target", 0)
		if rt == norm_t and nt > 0 and actor_cands.has(ra) and str(loader.resolve_object(nt).get("clothing", "n")) == wslot:
			return true
	if rows.is_empty() and not loader.transitions.is_empty():
		for tr_v: Variant in loader.transitions:
			if tr_v is Array:
				var tr: Array = tr_v
				if tr.size() >= 4:
					var tra: int = loader.normalize_recipe_object_id(HudStatsBinder.safe_int_val(tr[0], -99))
					var trt: int = loader.normalize_recipe_object_id(HudStatsBinder.safe_int_val(tr[1], -99))
					var trnt: int = loader.normalize_recipe_object_id(HudStatsBinder.safe_int_val(tr[3], 0))
					if trt == norm_t and trnt > 0 and actor_cands.has(tra) and str(loader.resolve_object(trnt).get("clothing", "n")) == wslot:
						return true
	return false


static func find_worn_transition_slot_index(
	loader: AssetBundleLoader, ed: Dictionary, held_id: int
) -> int:
	if loader == null:
		return -1
	var raw: Variant = ed.get("clothing_ids", [])
	if not (raw is Array):
		return -1
	var arr: Array = raw
	var limit: int = mini(arr.size(), 6)
	for idx: int in range(limit):
		var v: Variant = arr[idx]
		var oid: int = int(v) if v != null else 0
		if oid > 0 and has_worn_transition(loader, held_id, oid):
			return idx
	return -1


static func should_prefer_object_over_feed(
	main: OneLifeMain, other_eid: int, held_id: int, target_oid: int, tdef: Dictionary
) -> bool:
	if target_oid <= 0 or held_id <= 0:
		return false
	if is_entity_baby(main, other_eid):
		return false
	if int(tdef.get("num_slots", 0)) > 0:
		return true
	return has_transition_between(main.asset_loader, held_id, target_oid)


static func _find_nearest_other_entity_tile(
	main: OneLifeMain, cur: Vector2i, dir: Vector2i, radius: int
) -> Vector2i:
	var best_tile: Vector2i = cur
	var best_score: int = 999999
	for dy: int in range(-radius, radius + 1):
		for dx: int in range(-radius, radius + 1):
			if dx == 0 and dy == 0:
				continue
			var cand: Vector2i = cur + Vector2i(dx, dy)
			if main.world_view.get_other_entity_at_tile(cand) <= 0 or WorldViewQueries.has_wall_between(main.world_view, cur, cand):
				continue
			var cheb: int = maxi(absi(dx), absi(dy))
			var back_pen: int = 0 if (dx * dir.x + dy * dir.y > 0) else 8
			var cross_pen: int = absi(dx * dir.y - dy * dir.x)
			var score: int = cheb * 32 + back_pen + cross_pen
			if score < best_score:
				best_score = score
				best_tile = cand
	return best_tile


static func find_f_key_target(main: OneLifeMain, cur: Vector2i, ed: Dictionary, hdef: Dictionary) -> Vector2i:
	var cur_td: Dictionary = main.world_view.get_tile_data(cur)
	if int(cur_td.get("object_id", 0)) > 0:
		return cur
	var facing_sign: int = -1 if int(ed.get("facing", 1)) < 0 else 1
	var dir: Vector2i = main._last_move_dir if main._last_move_dir != Vector2i.ZERO else Vector2i(facing_sign, 0)
	var deadly_dist: int = get_deadly_distance(hdef) if is_deadly_weapon(hdef) else 0
	var wants_entity: bool = deadly_dist > 0 or int(hdef.get("food_value", 0)) > 0 or is_healing_item(hdef)
	var scan_dist: int = maxi(DEFAULT_INTERACT_DISTANCE, deadly_dist)
	if scan_dist > DEFAULT_INTERACT_DISTANCE:
		var best_tile: Vector2i = cur
		var best_score: int = 999999
		for dy: int in range(-scan_dist, scan_dist + 1):
			for dx: int in range(-scan_dist, scan_dist + 1):
				if dx == 0 and dy == 0:
					continue
				if dx * dir.x + dy * dir.y <= 0:
					continue
				var cand: Vector2i = cur + Vector2i(dx, dy)
				var has_obj: bool = int(main.world_view.get_tile_data(cand).get("object_id", 0)) > 0
				var has_ent: bool = wants_entity and main.world_view.get_other_entity_at_tile(cand) > 0
				if (not has_obj and not has_ent) or WorldViewQueries.has_wall_between(main.world_view, cur, cand):
					continue
				var cheb: int = maxi(absi(dx), absi(dy))
				var cross_pen: int = absi(dx * dir.y - dy * dir.x)
				var score: int = cheb * 16 + cross_pen
				if score < best_score:
					best_score = score
					best_tile = cand
		if best_tile != cur:
			return best_tile
		if wants_entity:
			return _find_nearest_other_entity_tile(main, cur, dir, scan_dist)
		return cur
	var front: Vector2i = cur + Vector2i(clampi(dir.x, -1, 1), clampi(dir.y, -1, 1))
	if not WorldViewQueries.has_wall_between(main.world_view, cur, front) and int(main.world_view.get_tile_data(front).get("object_id", 0)) > 0:
		return front
	if wants_entity:
		if not WorldViewQueries.has_wall_between(main.world_view, cur, front) and main.world_view.get_other_entity_at_tile(front) > 0:
			return front
		return _find_nearest_other_entity_tile(main, cur, dir, maxi(1, scan_dist))
	return cur
