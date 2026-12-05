class_name WorldViewQueries
extends RefCounted
## Spatial entity/tile lookup, hover summary formatting, and tile walkability checks for WorldView.


static func get_pickupable_baby_at_tile(wv: WorldView, tile: Vector2i) -> int:
	var best_eid: int = 0
	for eid_v: Variant in wv._entities.keys():
		var eid: int = int(eid_v)
		if eid == wv.local_entity_id:
			continue
		var ed: Dictionary = wv._to_dict(wv._entities[eid])
		if roundi(HudStatsBinder.safe_float(ed, "x", 0.0)) != tile.x or roundi(HudStatsBinder.safe_float(ed, "y", 0.0)) != tile.y:
			continue
		if HudStatsBinder.safe_float(ed, "age", 20.0) < 3.0 and HudStatsBinder.safe_int(ed, "carried_by_entity_id", 0) == 0:
			if best_eid == 0 or eid < best_eid:
				best_eid = eid
	return best_eid


static func get_other_entity_at_tile(wv: WorldView, tile: Vector2i) -> int:
	var best_eid: int = 0
	var best_prio: int = -1
	for eid_v: Variant in wv._entities.keys():
		var eid: int = int(eid_v)
		if eid == wv.local_entity_id:
			continue
		var ed: Dictionary = wv._to_dict(wv._entities[eid])
		if roundi(HudStatsBinder.safe_float(ed, "x", 0.0)) != tile.x or roundi(HudStatsBinder.safe_float(ed, "y", 0.0)) != tile.y:
			continue
		var is_baby: bool = HudStatsBinder.safe_float(ed, "age", 20.0) < 3.0
		var is_uncarried: bool = HudStatsBinder.safe_int(ed, "carried_by_entity_id", 0) == 0
		var prio: int = (2 if is_baby else 0) + (1 if is_uncarried else 0)
		if prio > best_prio or (prio == best_prio and (best_eid == 0 or eid < best_eid)):
			best_prio = prio
			best_eid = eid
	return best_eid


static func _format_uses_suffix(loader: AssetBundleLoader, oid: int) -> String:
	if loader == null or oid <= 0:
		return ""
	var odef: Dictionary = loader.resolve_object(oid)
	if odef.is_empty():
		return ""
	var tags: Dictionary = odef.get("tags", {}) if odef.get("tags", {}) is Dictionary else {}
	var is_ud: bool = bool(odef.get("is_use_dummy", false)) or bool(tags.get("is_use_dummy", false)) or str(odef.get("dummy_kind", "")) == "use"
	var parent_id: int = int(odef.get("use_dummy_parent", tags.get("use_dummy_parent", odef.get("parent_id", 0))))
	if is_ud or parent_id > 0:
		var pdef: Dictionary = loader.resolve_object(parent_id) if parent_id > 0 else {}
		var max_uses: int = maxi(int(pdef.get("num_uses", 0)), int(odef.get("num_uses", 0)))
		var rem_uses: int = int(odef.get("remaining_uses", odef.get("uses_remaining", 0)))
		if rem_uses <= 0:
			var ud_idx: int = int(odef.get("use_dummy_index", odef.get("dummy_index", -1)))
			if ud_idx >= 0:
				rem_uses = ud_idx + 1
		if max_uses > 1 and rem_uses > 0:
			return " [剩 %d/%d 次]" % [rem_uses, max_uses]
	else:
		var full_uses: int = int(odef.get("num_uses", 1))
		if full_uses > 1:
			return " [剩 %d/%d 次]" % [full_uses, full_uses]
	return ""


static func _format_contained_suffix(wv: WorldView, td: Dictionary) -> String:
	var cont: Array = wv._to_arr(td.get("contained_ids", []))
	var sub_raw: Variant = td.get("contained_sub_ids", [])
	var sub_outer: Array = sub_raw if sub_raw is Array else []
	var total_cnt: int = 0
	var preview_names: PackedStringArray = PackedStringArray()
	for idx: int in range(cont.size()):
		var cid: int = HudStatsBinder.safe_int_val(cont[idx], 0)
		if cid <= 0:
			continue
		total_cnt += 1
		if preview_names.size() < 3:
			var cname: String = wv.asset_loader.get_object_display_name(cid) if wv.asset_loader != null else ("#%d" % cid)
			var sub_names: PackedStringArray = PackedStringArray()
			if idx < sub_outer.size() and sub_outer[idx] is Array:
				var sub_arr: Array = sub_outer[idx]
				for sv: Variant in sub_arr:
					var sid: int = HudStatsBinder.safe_int_val(sv, 0)
					if sid > 0:
						sub_names.append(wv.asset_loader.get_object_display_name(sid) if wv.asset_loader != null else ("#%d" % sid))
			if not sub_names.is_empty():
				cname = "%s(%s)" % [cname, ", ".join(sub_names)]
			preview_names.append(cname)
	if total_cnt <= 0:
		return ""
	var tail: String = "..." if total_cnt > preview_names.size() else ""
	return " [含 %d 件: %s%s]" % [total_cnt, ", ".join(preview_names), tail]


static func _format_tile_object_summary(wv: WorldView, td: Dictionary) -> String:
	var oid: int = HudStatsBinder.safe_int(td, "object_id", 0)
	if oid <= 0 or wv.asset_loader == null:
		return ""
	var oname: String = wv.asset_loader.get_object_display_name(oid)
	var uses_sfx: String = _format_uses_suffix(wv.asset_loader, oid)
	var cont_sfx: String = _format_contained_suffix(wv, td)
	return "%s (#%d)%s%s" % [oname, oid, uses_sfx, cont_sfx]


static func get_hover_object_id_for_tile(wv: WorldView, tile: Vector2i) -> int:
	if wv == null or not wv._tiles.has(tile):
		return 0
	var td: Dictionary = wv._to_dict(wv._tiles[tile])
	var oid: int = HudStatsBinder.safe_int(td, "object_id", 0)
	if oid > 0:
		return oid
	return HudStatsBinder.safe_int(td, "floor_id", 0)


static func get_hover_summary_for_tile(wv: WorldView, tile: Vector2i) -> String:
	var best_eid: int = 0
	var best_ed: Dictionary = {}
	var best_prio: int = -1
	for eid_v: Variant in wv._entities.keys():
		var eid: int = int(eid_v)
		var ed: Dictionary = wv._to_dict(wv._entities[eid])
		if roundi(HudStatsBinder.safe_float(ed, "x", 0.0)) != tile.x or roundi(HudStatsBinder.safe_float(ed, "y", 0.0)) != tile.y:
			continue
		var is_other: bool = eid != wv.local_entity_id
		var is_baby: bool = HudStatsBinder.safe_float(ed, "age", 20.0) < 3.0
		var prio: int = (4 if is_other else 0) + (2 if is_baby else 0)
		if prio > best_prio or (prio == best_prio and (best_eid == 0 or eid < best_eid)):
			best_prio = prio
			best_eid = eid
			best_ed = ed
	var base: String = ""
	if best_eid > 0:
		var ename: String = HudStatsBinder.safe_str(best_ed, "name", "")
		var eage: int = roundi(HudStatsBinder.safe_float(best_ed, "age", 0.0))
		var label: String = ename if ename != "" else ("实体 #%d" % best_eid)
		var ent_txt: String = "%s (%d岁)" % [label, eage]
		if best_eid == wv.local_entity_id and wv._tiles.has(tile):
			var under_txt: String = _format_tile_object_summary(wv, wv._to_dict(wv._tiles[tile]))
			if under_txt != "":
				base = "%s | 脚下: %s @(%d,%d)" % [ent_txt, under_txt, tile.x, tile.y]
		if base == "":
			base = "%s @(%d,%d)" % [ent_txt, tile.x, tile.y]
	elif wv._tiles.has(tile):
		var td: Dictionary = wv._to_dict(wv._tiles[tile])
		var obj_txt: String = _format_tile_object_summary(wv, td)
		if obj_txt != "":
			base = "%s @(%d,%d)" % [obj_txt, tile.x, tile.y]
		else:
			var floor_id: int = HudStatsBinder.safe_int(td, "floor_id", 0)
			if floor_id > 0 and wv.asset_loader != null:
				var fname: String = wv.asset_loader.get_object_display_name(floor_id)
				base = "%s (地板 #%d) @(%d,%d)" % [fname, floor_id, tile.x, tile.y]
	if base != "":
		var hint: String = WorldHoverHintHelper.format_action_hint(wv, tile)
		if hint != "":
			return "%s · %s" % [base, hint]
	return base


static func _obj_blocks_walking(odef: Dictionary) -> bool:
	if odef.has("blocks_walking") and odef.get("blocks_walking") != null:
		return bool(odef.get("blocks_walking", false))
	var tags_v: Variant = odef.get("tags", {})
	if tags_v is Dictionary:
		var tags: Dictionary = tags_v
		return bool(tags.get("blocks_walking", false))
	return false


static func _obj_blocking_radius(odef: Dictionary, key: String) -> int:
	if odef.has(key) and odef.get(key) != null:
		return HudStatsBinder.safe_int(odef, key, 0)
	var tags_v: Variant = odef.get("tags", {})
	if tags_v is Dictionary:
		var tags: Dictionary = tags_v
		return HudStatsBinder.safe_int(tags, key, 0)
	return 0


static func is_local_player_flying(wv: WorldView) -> bool:
	if wv == null or wv.asset_loader == null:
		return false
	var ed: Dictionary = wv.get_local_entity_data()
	if ed.is_empty():
		return false
	var mounted_id: int = HudStatsBinder.safe_int(ed, "mounted_object_id", 0)
	if mounted_id <= 0:
		return false
	var mdef: Dictionary = wv.asset_loader.resolve_object(mounted_id)
	if mdef.is_empty():
		return false
	var tags_v: Variant = mdef.get("tags", {})
	if tags_v is Dictionary:
		var tags: Dictionary = tags_v
		if bool(tags.get("can_fly", false)):
			return true
	return str(mdef.get("raw_description", "")).to_lower().contains("+fly")


static func is_tile_walkable(wv: WorldView, tile: Vector2i) -> bool:
	if is_local_player_flying(wv):
		return true
	if wv.asset_loader == null:
		return true
	var td: Dictionary = wv._to_dict(wv._tiles.get(tile, {}))
	var oid: int = HudStatsBinder.safe_int(td, "object_id", 0)
	if oid > 0:
		var odef: Dictionary = wv.asset_loader.resolve_object(oid)
		if _obj_blocks_walking(odef):
			return false
	for r: int in range(1, 4):
		var ltd: Dictionary = wv._to_dict(wv._tiles.get(tile + Vector2i(-r, 0), {}))
		var loid: int = HudStatsBinder.safe_int(ltd, "object_id", 0)
		if loid > 0:
			var ldef: Dictionary = wv.asset_loader.resolve_object(loid)
			if _obj_blocks_walking(ldef) and _obj_blocking_radius(ldef, "right_blocking_radius") >= r:
				return false
		var rtd: Dictionary = wv._to_dict(wv._tiles.get(tile + Vector2i(r, 0), {}))
		var roid: int = HudStatsBinder.safe_int(rtd, "object_id", 0)
		if roid > 0:
			var rdef: Dictionary = wv.asset_loader.resolve_object(roid)
			if _obj_blocks_walking(rdef) and _obj_blocking_radius(rdef, "left_blocking_radius") >= r:
				return false
	return true


static func is_wall_tile(wv: WorldView, tile: Vector2i) -> bool:
	if wv == null or wv.asset_loader == null:
		return false
	var td: Dictionary = wv._to_dict(wv._tiles.get(tile, {}))
	var oid: int = HudStatsBinder.safe_int(td, "object_id", 0)
	if oid <= 0:
		return false
	var odef: Dictionary = wv.asset_loader.resolve_object(oid)
	if odef.is_empty():
		return false
	var tags: Dictionary = odef.get("tags", {}) if odef.get("tags", {}) is Dictionary else {}
	var is_wall: bool = bool(odef.get("wall_layer", false)) or bool(tags.get("wall_layer", false))
	return is_wall and _obj_blocks_walking(odef)


static func has_wall_between(wv: WorldView, from_tile: Vector2i, to_tile: Vector2i) -> bool:
	if wv == null or from_tile == to_tile:
		return false
	var dx: int = absi(to_tile.x - from_tile.x)
	var dy: int = absi(to_tile.y - from_tile.y)
	if dx == 1 and dy == 1:
		return is_wall_tile(wv, Vector2i(to_tile.x, from_tile.y)) and is_wall_tile(wv, Vector2i(from_tile.x, to_tile.y))
	if maxi(dx, dy) <= 1:
		return false
	var sx: int = 1 if to_tile.x > from_tile.x else (-1 if to_tile.x < from_tile.x else 0)
	var sy: int = 1 if to_tile.y > from_tile.y else (-1 if to_tile.y < from_tile.y else 0)
	var err: int = dx - dy
	var cur_x: int = from_tile.x
	var cur_y: int = from_tile.y
	while cur_x != to_tile.x or cur_y != to_tile.y:
		var prev_x: int = cur_x
		var prev_y: int = cur_y
		var e2: int = 2 * err
		if e2 > -dy:
			err -= dy
			cur_x += sx
		if e2 < dx:
			err += dx
			cur_y += sy
		if cur_x != prev_x and cur_y != prev_y:
			if is_wall_tile(wv, Vector2i(cur_x, prev_y)) and is_wall_tile(wv, Vector2i(prev_x, cur_y)):
				return true
		if (cur_x != to_tile.x or cur_y != to_tile.y) and is_wall_tile(wv, Vector2i(cur_x, cur_y)):
			return true
	return false
