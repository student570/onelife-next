class_name WorldHoverHintHelper
extends RefCounted
## Contextual hover action hint formatting and semantic highlight border colors for WorldView.

const COLOR_CRAFT: Color = Color(1.0, 0.78, 0.22, 1.0)
const COLOR_INTERACT: Color = Color(0.36, 0.88, 0.62, 1.0)
const COLOR_BLOCKED: Color = Color(0.84, 0.28, 0.26, 1.0)
const COLOR_DEFAULT: Color = Color(1.0, 0.92, 0.55, 1.0)


static func _find_transition(loader: AssetBundleLoader, actor_oid: int, target_oid: int) -> Dictionary:
	if loader == null or target_oid <= 0:
		return {}
	var norm_t: int = loader.normalize_recipe_object_id(target_oid)
	var norm_a: int = loader.normalize_recipe_object_id(actor_oid) if actor_oid > 0 else 0
	var rows: Array[Dictionary] = loader.get_recipes_for(norm_t, -1)
	for r: Dictionary in rows:
		var ra: int = HudStatsBinder.safe_int(r, "actor", -99)
		var rt: int = HudStatsBinder.safe_int(r, "target", -99)
		if rt != norm_t:
			continue
		if actor_oid > 0:
			if ra == norm_a or ra == -2:
				return r
		elif ra == 0 or ra == -2:
			return r
	if rows.is_empty() and not loader.transitions.is_empty():
		for tr_v: Variant in loader.transitions:
			if not (tr_v is Array):
				continue
			var tr: Array = tr_v
			if tr.size() < 4:
				continue
			var tra_raw: int = HudStatsBinder.safe_int_val(tr[0], -99)
			var tra: int = loader.normalize_recipe_object_id(tra_raw) if tra_raw > 0 else tra_raw
			var trt: int = loader.normalize_recipe_object_id(HudStatsBinder.safe_int_val(tr[1], -99))
			if trt != norm_t:
				continue
			var matched: bool = (tra == norm_a or tra == -2) if actor_oid > 0 else (tra == 0 or tra == -2)
			if matched:
				return {
					"actor": tra,
					"target": trt,
					"new_actor": HudStatsBinder.safe_int_val(tr[2], 0),
					"new_target": HudStatsBinder.safe_int_val(tr[3], 0),
				}
	return {}


static func _resolve_craft_output_oid(rec: Dictionary, norm_a: int, norm_t: int) -> int:
	var nt: int = HudStatsBinder.safe_int(rec, "new_target", 0)
	var na: int = HudStatsBinder.safe_int(rec, "new_actor", 0)
	if nt > 0 and nt != norm_t:
		return nt
	if na > 0 and na != norm_a:
		return na
	return nt if nt > 0 else na


static func format_action_hint(wv: WorldView, tile: Vector2i) -> String:
	if wv == null or wv.asset_loader == null:
		return ""
	var ed: Dictionary = wv.get_local_entity_data()
	var held_oid: int = HudStatsBinder.safe_int(ed, "held_object_id", 0)
	var held_player_id: int = HudStatsBinder.safe_int(ed, "held_player_id", 0)
	var mounted_id: int = HudStatsBinder.safe_int(ed, "mounted_object_id", 0)
	var hdef: Dictionary = wv.asset_loader.resolve_object(held_oid) if held_oid > 0 else {}
	var td: Dictionary = wv.get_tile_data(tile)
	var target_oid: int = HudStatsBinder.safe_int(td, "object_id", 0)
	var tdef: Dictionary = wv.asset_loader.resolve_object(target_oid) if target_oid > 0 else {}

	var other_eid: int = wv.get_other_entity_at_tile(tile)
	if other_eid > 0:
		if held_oid > 0 and HudStatsBinder.safe_int(hdef, "food_value", 0) > 0:
			return "[左键] 喂食"
		if held_oid > 0 and MainItemHelpers.is_healing_item(hdef):
			return "[左键] 治疗"
		if held_oid == 0 and held_player_id == 0 and wv.get_pickupable_baby_at_tile(tile) > 0:
			return "[左键] 抱起"

	if tile == wv.get_local_tile_pos() and held_oid > 0 and HudStatsBinder.safe_int(hdef, "food_value", 0) > 0:
		if target_oid <= 0 or _find_transition(wv.asset_loader, held_oid, target_oid).is_empty():
			return "[左键/F] 食用"

	if target_oid <= 0:
		return ""

	var rec: Dictionary = _find_transition(wv.asset_loader, held_oid, target_oid)
	if not rec.is_empty():
		var norm_a: int = wv.asset_loader.normalize_recipe_object_id(held_oid) if held_oid > 0 else 0
		var norm_t: int = wv.asset_loader.normalize_recipe_object_id(target_oid)
		var out_oid: int = _resolve_craft_output_oid(rec, norm_a, norm_t)
		if out_oid > 0:
			return "[左键] 合成: %s" % wv.asset_loader.get_object_display_name(out_oid)
		return "[左键] 使用"

	var ttags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
	var target_slots: int = HudStatsBinder.safe_int(tdef, "num_slots", 0)
	var target_locked: bool = bool(tdef.get("slots_locked", false)) or bool(ttags.get("slots_locked", false))
	var cont_raw: Variant = td.get("contained_ids", [])
	var cont_cnt: int = MainItemHelpers.count_non_empty_slots(cont_raw) if cont_raw is Array else 0
	if held_oid > 0 and target_slots > 0 and cont_cnt < target_slots and MainItemHelpers.can_put_into(hdef, tdef):
		return "[右键] 放入容器"
	if held_oid == 0 and target_slots > 0 and cont_cnt > 0 and not target_locked:
		return "[右键] 取出容器"
	if held_oid > 0 and HudStatsBinder.safe_int(hdef, "num_slots", 0) > 0 and MainItemHelpers.can_put_into(tdef, hdef):
		return "[右键] 装入容器"
	if held_oid == 0 and held_player_id == 0 and mounted_id == 0 and MainItemHelpers.is_object_rideable(tdef):
		return "[左键/右键] 骑乘"
	if held_oid == 0 and held_player_id == 0 and HudStatsBinder.safe_int(td, "metadata_id", 0) > 0:
		return "[左键] 阅读"
	if held_oid == 0 and held_player_id == 0:
		var is_perm: bool = bool(tdef.get("permanent", false)) or bool(ttags.get("permanent", false))
		var blocks: bool = bool(tdef.get("blocks_walking", false)) or bool(ttags.get("blocks_walking", false))
		if not is_perm and not blocks:
			return "[左键] 拾取"
	return ""


static func resolve_hover_border_color(wv: WorldView, tile: Vector2i) -> Color:
	if wv == null or wv.asset_loader == null:
		return COLOR_DEFAULT
	var ed: Dictionary = wv.get_local_entity_data()
	var held_oid: int = HudStatsBinder.safe_int(ed, "held_object_id", 0)
	var td: Dictionary = wv.get_tile_data(tile)
	var target_oid: int = HudStatsBinder.safe_int(td, "object_id", 0)
	if target_oid > 0:
		if not _find_transition(wv.asset_loader, held_oid, target_oid).is_empty():
			return COLOR_CRAFT
		var tdef: Dictionary = wv.asset_loader.resolve_object(target_oid)
		var ttags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
		var has_slots: bool = HudStatsBinder.safe_int(tdef, "num_slots", 0) > 0 and not (bool(tdef.get("slots_locked", false)) or bool(ttags.get("slots_locked", false)))
		var is_interactable: bool = (
			has_slots
			or MainItemHelpers.is_object_rideable(tdef)
			or HudStatsBinder.safe_int(td, "metadata_id", 0) > 0
		)
		if is_interactable:
			return COLOR_INTERACT
		if not WorldViewQueries.is_tile_walkable(wv, tile):
			return COLOR_BLOCKED
		var is_perm: bool = bool(tdef.get("permanent", false)) or bool(ttags.get("permanent", false))
		if not is_perm:
			return COLOR_INTERACT
	elif not WorldViewQueries.is_tile_walkable(wv, tile):
		return COLOR_BLOCKED
	if wv.get_other_entity_at_tile(tile) > 0:
		return COLOR_INTERACT
	return COLOR_DEFAULT
