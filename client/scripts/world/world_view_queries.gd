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
		if roundi(float(ed.get("x", 0.0))) != tile.x or roundi(float(ed.get("y", 0.0))) != tile.y:
			continue
		if float(ed.get("age", 20.0)) < 3.0 and int(ed.get("carried_by_entity_id", 0)) == 0:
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
		if roundi(float(ed.get("x", 0.0))) != tile.x or roundi(float(ed.get("y", 0.0))) != tile.y:
			continue
		var is_baby: bool = float(ed.get("age", 20.0)) < 3.0
		var is_uncarried: bool = int(ed.get("carried_by_entity_id", 0)) == 0
		var prio: int = (2 if is_baby else 0) + (1 if is_uncarried else 0)
		if prio > best_prio or (prio == best_prio and (best_eid == 0 or eid < best_eid)):
			best_prio = prio
			best_eid = eid
	return best_eid


static func get_hover_summary_for_tile(wv: WorldView, tile: Vector2i) -> String:
	var best_eid: int = 0
	var best_ed: Dictionary = {}
	var best_prio: int = -1
	for eid_v: Variant in wv._entities.keys():
		var eid: int = int(eid_v)
		var ed: Dictionary = wv._to_dict(wv._entities[eid])
		if roundi(float(ed.get("x", 0.0))) != tile.x or roundi(float(ed.get("y", 0.0))) != tile.y:
			continue
		var is_other: bool = eid != wv.local_entity_id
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
	if wv._tiles.has(tile):
		var td: Dictionary = wv._to_dict(wv._tiles[tile])
		var oid: int = int(td.get("object_id", 0))
		if oid > 0 and wv.asset_loader != null:
			var oname: String = wv.asset_loader.get_object_display_name(oid)
			var extra: String = ""
			var cont: Array = wv._to_arr(td.get("contained_ids", []))
			var non_empty_cont: int = 0
			for cv_id: Variant in cont:
				if int(cv_id) > 0:
					non_empty_cont += 1
			if non_empty_cont > 0:
				extra = " [含 %d 件]" % non_empty_cont
			return "%s (#%d)%s @(%d,%d)" % [oname, oid, extra, tile.x, tile.y]
	return ""


static func is_tile_walkable(wv: WorldView, tile: Vector2i) -> bool:
	if wv.asset_loader == null:
		return true
	var td: Dictionary = wv._to_dict(wv._tiles.get(tile, {}))
	var oid: int = int(td.get("object_id", 0))
	if oid > 0:
		var odef: Dictionary = wv.asset_loader.resolve_object(oid)
		var tags_v: Variant = odef.get("tags", {})
		if tags_v is Dictionary:
			var tags: Dictionary = tags_v
			if bool(tags.get("blocks_walking", false)):
				return false
	for r: int in range(1, 4):
		var ltd: Dictionary = wv._to_dict(wv._tiles.get(tile + Vector2i(-r, 0), {}))
		var loid: int = int(ltd.get("object_id", 0))
		if loid > 0:
			var ldef: Dictionary = wv.asset_loader.resolve_object(loid)
			var ltags_v: Variant = ldef.get("tags", {})
			if ltags_v is Dictionary:
				var ltags: Dictionary = ltags_v
				if bool(ltags.get("blocks_walking", false)) and int(ltags.get("right_blocking_radius", 0)) >= r:
					return false
		var rtd: Dictionary = wv._to_dict(wv._tiles.get(tile + Vector2i(r, 0), {}))
		var roid: int = int(rtd.get("object_id", 0))
		if roid > 0:
			var rdef: Dictionary = wv.asset_loader.resolve_object(roid)
			var rtags_v: Variant = rdef.get("tags", {})
			if rtags_v is Dictionary:
				var rtags: Dictionary = rtags_v
				if bool(rtags.get("blocks_walking", false)) and int(rtags.get("left_blocking_radius", 0)) >= r:
					return false
	return true
