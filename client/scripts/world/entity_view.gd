class_name EntityView
extends Node2D
## Encapsulates an entity's Mount, Body, Held item, 6 clothing slot overlays, and cached LayeredAnimator state.

const SLOT_DRAW_ORDER: Array[String] = ["s2", "p", "b", "t", "s", "h"]
const CLOTHING_SLOT_CODES: Array[String] = ["h", "t", "b", "s", "s2", "p"]
const LAYER_SCALE: float = 48.0 / 128.0
const BASE_STEP_INTERVAL_SEC: float = 0.25
const DEFAULT_HELD_OFFSET: Vector2 = Vector2(14.0, -6.0)
const DEFAULT_MOUNT_OFFSET_Y: float = -20.0

var entity_id: int = 0
var carried_by_id: int = 0
var mount_view: LayeredObjectView = null
var body_view: LayeredObjectView = null
var held_view: LayeredObjectView = null
var clothing_views: Dictionary = {}

var _target_tile: Vector2 = Vector2.ZERO
var _has_target: bool = false
var _is_moving: bool = false
var _move_hold_sec: float = 0.0
var _anim_time: float = 0.0
var _override_anim_type: int = -1
var _action_anim_type: int = -1
var _action_anim_timer: float = 0.0
var _last_anim_type: int = -1
var _last_flipped: bool = false
var _last_emote: String = ""
var _emote_cooldown_sec: float = 0.0
var _render_age: float = 20.0
var _age_scale: float = 1.0
var _mount_offset_y: float = 0.0
var _held_offset: Vector2 = Vector2.ZERO
var _has_held_offset: bool = false

var _has_cached_name: bool = false
var _cached_name: String = ""
var _cached_cursed: bool = false
var _has_cached_bleeding: bool = false
var _cached_bleeding: bool = false
var _has_cached_fever: bool = false
var _cached_fever: bool = false
var _cached_mounted_id: int = -1
var _cached_mounted_flipped: bool = false
var _cached_held_id: int = -1
var _cached_held_flipped: bool = false
var _cached_clothing_ids: Array[int] = []
var _cached_clothing_flipped: bool = false
var _has_cached_clothing: bool = false

var _anchor_oid: int = -1
var _anchor_gen: int = -1
var _anchor_indices: Dictionary = {}
var _slot_offsets: Dictionary = {}

var _cached_body_oid: int = -1
var _cached_body_type: int = -1
var _cached_body_anim: Dictionary = {}
var _cached_held_oid: int = -1
var _cached_held_anim: Dictionary = {}
var _held_contained_oid: int = 0
var _held_contained_cache: Array[int] = []
var _held_contained_sub_cache: Array = []
var _mount_contained_oid: int = 0
var _mount_contained_cache: Array[int] = []
var _mount_contained_sub_cache: Array = []
var _cached_mount_oid: int = -1
var _cached_mount_type: int = -1
var _cached_mount_anim: Dictionary = {}

var _name_label: Label = null
var _bubble_label: Label = null
var _bubble_timer: float = 0.0
var _emote_label: Label = null
var _emote_timer: float = 0.0


func _init() -> void:
	mount_view = LayeredObjectView.new()
	mount_view.name = "Mount"
	mount_view.visible = false
	add_child(mount_view)
	for code: String in ["s2", "p"]:
		clothing_views[code] = _make_slot_view("Cloth_" + code)
	body_view = LayeredObjectView.new()
	body_view.name = "Body"
	add_child(body_view)
	for code: String in ["b", "t", "s", "h"]:
		clothing_views[code] = _make_slot_view("Cloth_" + code)
	held_view = LayeredObjectView.new()
	held_view.name = "Held"
	held_view.position = DEFAULT_HELD_OFFSET
	add_child(held_view)

	var world_font: Font = UiTheme.get_font()

	_name_label = Label.new()
	_name_label.position = Vector2(-80.0, -112.0)
	_name_label.custom_minimum_size = Vector2(160.0, 20.0)
	_name_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_name_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_name_label.z_index = 20
	_name_label.add_theme_font_override("font", world_font)
	_name_label.add_theme_font_size_override("font_size", 13)
	_name_label.add_theme_constant_override("outline_size", 3)
	_name_label.add_theme_color_override("font_outline_color", Color(0.0, 0.0, 0.0, 0.92))
	_name_label.visible = false
	add_child(_name_label)

	_bubble_label = Label.new()
	_bubble_label.position = Vector2(-125.0, -148.0)
	_bubble_label.custom_minimum_size = Vector2(250.0, 22.0)
	_bubble_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_bubble_label.vertical_alignment = VERTICAL_ALIGNMENT_BOTTOM
	_bubble_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_bubble_label.grow_vertical = Control.GROW_DIRECTION_BEGIN
	_bubble_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_bubble_label.z_index = 21
	_bubble_label.add_theme_font_override("font", world_font)
	_bubble_label.add_theme_font_size_override("font_size", 14)
	_bubble_label.add_theme_constant_override("outline_size", 3)
	_bubble_label.add_theme_color_override("font_outline_color", Color(0.0, 0.0, 0.0, 0.92))
	_bubble_label.visible = false
	add_child(_bubble_label)

	_emote_label = Label.new()
	_emote_label.name = "EmoteLabel"
	_emote_label.position = Vector2(-80.0, -168.0)
	_emote_label.custom_minimum_size = Vector2(160.0, 20.0)
	_emote_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_emote_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_emote_label.z_index = 22
	_emote_label.add_theme_font_override("font", world_font)
	_emote_label.add_theme_font_size_override("font_size", 13)
	_emote_label.add_theme_constant_override("outline_size", 3)
	_emote_label.add_theme_color_override("font_outline_color", Color(0.0, 0.0, 0.0, 0.92))
	_emote_label.add_theme_color_override("font_color", Color(1.0, 0.88, 0.45, 1.0))
	_emote_label.visible = false
	add_child(_emote_label)


func _make_slot_view(node_name: String) -> LayeredObjectView:
	var v: LayeredObjectView = LayeredObjectView.new()
	v.name = node_name
	v.visible = false
	add_child(v)
	return v


func update_from_delta(ed: Dictionary, asset_loader: AssetBundleLoader) -> void:
	var carried_by: int = int(ed.get("carried_by_entity_id", 0))
	carried_by_id = carried_by

	var new_tile: Vector2 = Vector2(float(ed.get("x", 0.0)), float(ed.get("y", 0.0)))
	var moved_this_delta: bool = _has_target and new_tile.distance_to(_target_tile) > 0.01
	if carried_by > 0:
		_is_moving = false
		_move_hold_sec = 0.0
	elif moved_this_delta:
		var speed_mult: float = maxf(0.35, float(ed.get("speed_mult", 1.0)))
		var step_interval: float = BASE_STEP_INTERVAL_SEC / speed_mult
		_is_moving = true
		_move_hold_sec = maxf(0.35, step_interval * 1.6)
	_target_tile = new_tile
	_has_target = true

	var facing: int = int(ed.get("facing", 1))
	_last_flipped = facing < 0
	z_index = 0

	var mount_oid: int = int(ed.get("mounted_object_id", 0))
	if mount_view != null and (mount_oid != _cached_mounted_id or _last_flipped != _cached_mounted_flipped):
		var prev_mounted_id: int = _cached_mounted_id
		_cached_mounted_id = mount_oid
		_cached_mounted_flipped = _last_flipped
		mount_view.visible = mount_oid > 0
		if mount_oid != prev_mounted_id:
			_mount_contained_oid = -1
			_mount_contained_cache.clear()
			_mount_contained_sub_cache.clear()
		if mount_oid > 0:
			mount_view.set_object(mount_oid, asset_loader)
			mount_view.set_facing_flipped(_last_flipped)
			_mount_offset_y = _compute_mount_offset_y(mount_oid, asset_loader)
		else:
			mount_view.set_object(0, asset_loader)
			_cached_mount_oid = -1
			_cached_mount_type = -1
			_cached_mount_anim = {}
			_mount_offset_y = 0.0
	elif mount_oid <= 0:
		_mount_offset_y = 0.0
	if mount_view != null:
		_update_mount_contained(
			mount_oid,
			ed.get("mounted_contained_ids", []) if mount_oid > 0 else [],
			asset_loader,
			ed.get("mounted_contained_sub_ids", []) if mount_oid > 0 else [],
		)

	var obj_id: int = int(ed.get("object_id", 19))
	var render_age: float = float(ed.get("age", 20.0))
	_render_age = render_age
	_age_scale = compute_age_scale(render_age)

	if carried_by > 0:
		body_view.position = Vector2(10.0 if not _last_flipped else -10.0, -14.0)
	elif mount_oid > 0:
		body_view.position = Vector2(0.0, _mount_offset_y)
	else:
		body_view.position = Vector2.ZERO
	body_view.scale = Vector2(_age_scale, _age_scale)
	body_view.set_facing_flipped(_last_flipped)
	body_view.set_object(obj_id, asset_loader, false, render_age, false, false)
	if (obj_id != _anchor_oid or body_view.rebuild_generation != _anchor_gen) and asset_loader != null:
		_rebuild_body_anchors(obj_id, asset_loader)

	_update_label_offsets(render_age, mount_oid > 0)

	var ename: String = str(ed.get("name", ""))
	var is_cursed: bool = bool(ed.get("cursed", false))
	if not _has_cached_name or ename != _cached_name or is_cursed != _cached_cursed:
		_has_cached_name = true
		_cached_name = ename
		_cached_cursed = is_cursed
		if is_cursed:
			_name_label.text = ("[诅咒] " + ename) if ename != "" else "[诅咒]"
			_name_label.add_theme_color_override("font_color", Color(0.92, 0.32, 0.28, 1.0))
			_name_label.visible = true
		elif ename != "":
			_name_label.text = ename
			_name_label.add_theme_color_override("font_color", Color(0.945, 0.902, 0.824, 1.0))
			_name_label.visible = true
		else:
			_name_label.text = ""
			_name_label.visible = false

	var held_id: int = int(ed.get("held_object_id", 0))
	if held_id != _cached_held_id or _last_flipped != _cached_held_flipped:
		_cached_held_id = held_id
		_cached_held_flipped = _last_flipped
		if held_id > 0:
			held_view.visible = true
			held_view.set_object(held_id, asset_loader, false, -1.0, false, true)
			_held_offset = Vector2.ZERO
			_has_held_offset = false
			if asset_loader != null:
				var hdef: Dictionary = asset_loader.resolve_object(held_id)
				var hox: float = float(hdef.get("held_offset_x", 0.0))
				var hoy: float = float(hdef.get("held_offset_y", 0.0))
				if hox != 0.0 or hoy != 0.0:
					_held_offset = Vector2(hox * LAYER_SCALE, -hoy * LAYER_SCALE)
					_has_held_offset = true
		else:
			held_view.visible = false
			held_view.set_object(0, asset_loader)
			_cached_held_oid = -1
			_cached_held_anim = {}
			_held_offset = Vector2.ZERO
			_has_held_offset = false
	held_view.set_facing_flipped(_last_flipped)
	_sync_held_position(_last_flipped)
	_update_held_contained(
		held_id,
		ed.get("held_contained_ids", []) if held_id > 0 else [],
		asset_loader,
		ed.get("held_contained_sub_ids", []) if held_id > 0 else [],
	)

	var is_bleeding: bool = bool(ed.get("bleeding", false))
	var is_fever: bool = bool(ed.get("fever", false))
	if (
		not _has_cached_bleeding
		or is_bleeding != _cached_bleeding
		or not _has_cached_fever
		or is_fever != _cached_fever
	):
		_has_cached_bleeding = true
		_cached_bleeding = is_bleeding
		_has_cached_fever = true
		_cached_fever = is_fever
		_apply_body_status_modulate()

	_apply_clothing_diff(ed.get("clothing_ids", []), asset_loader, _last_flipped)
	_sync_clothing_positions(_last_flipped)

	var emote_str: String = str(ed.get("emote", ""))
	if emote_str == "":
		_last_emote = ""
		_emote_cooldown_sec = 0.0
	elif emote_str != _last_emote:
		_last_emote = emote_str
		_emote_cooldown_sec = 1.6
		show_emote(emote_str, 1.5)
	elif not moved_this_delta and _emote_cooldown_sec <= 0.0:
		_emote_cooldown_sec = 1.6
		show_emote(emote_str, 1.5)


func _compute_mount_offset_y(mount_oid: int, asset_loader: AssetBundleLoader) -> float:
	if mount_oid <= 0:
		return 0.0
	if asset_loader != null:
		var mdef: Dictionary = asset_loader.resolve_object(mount_oid)
		var ch: int = int(mdef.get("cached_height", -1))
		if ch > 0:
			return -clampf(float(ch) * LAYER_SCALE * 0.4, 14.0, 32.0)
	return DEFAULT_MOUNT_OFFSET_Y


static func compute_age_scale(render_age: float) -> float:
	if render_age < 0.0 or render_age >= 14.0:
		return 1.0
	var t: float = clampf(render_age / 14.0, 0.0, 1.0)
	return lerpf(0.55, 1.0, t)


func _apply_body_status_modulate() -> void:
	if _cached_bleeding and _cached_fever:
		body_view.modulate = Color(1.0, 0.48, 0.42, 1.0)
	elif _cached_bleeding:
		body_view.modulate = Color(1.0, 0.55, 0.55, 1.0)
	elif _cached_fever:
		body_view.modulate = Color(1.0, 0.72, 0.62, 1.0)
	else:
		body_view.modulate = Color(1.0, 1.0, 1.0, 1.0)


func is_fever_active() -> bool:
	return _cached_fever


func get_carry_anchor_local() -> Vector2:
	var hand_key: String = "hand_front" if _anchor_indices.has("hand_front") else ("hand_back" if _anchor_indices.has("hand_back") else "")
	if hand_key != "":
		var a_idx: int = int(_anchor_indices[hand_key])
		var pose: Dictionary = _get_anchor_pose(a_idx)
		var apos: Vector2 = pose.get("position", Vector2.ZERO)
		var world_anchor: Vector2 = Vector2(-apos.x if _last_flipped else apos.x, apos.y) * _age_scale
		return body_view.position + world_anchor
	return body_view.position + Vector2(-10.0 if _last_flipped else 10.0, -14.0) * _age_scale


func sync_carried_pose(carrier: EntityView) -> void:
	if carrier == null or not is_instance_valid(carrier):
		return
	position = carrier.position + Vector2(0.0, 0.5)
	_last_flipped = carrier._last_flipped
	body_view.set_facing_flipped(_last_flipped)
	body_view.position = carrier.get_carry_anchor_local()
	if held_view != null:
		held_view.set_facing_flipped(_last_flipped)
		_cached_held_flipped = _last_flipped
	for code: String in SLOT_DRAW_ORDER:
		var cview: LayeredObjectView = clothing_views[code]
		if cview != null and cview.visible:
			cview.set_facing_flipped(_last_flipped)
	_cached_clothing_flipped = _last_flipped
	_is_moving = false
	_move_hold_sec = 0.0
	_update_label_offsets(_render_age, false)
	_sync_clothing_positions(_last_flipped)
	_sync_held_position(_last_flipped)


func _get_anchor_pose(a_idx: int) -> Dictionary:
	var live: Dictionary = body_view.get_layer_live_pose(a_idx)
	if not live.is_empty():
		return live
	var asp: Sprite2D = body_view.get_layer_sprite_by_source_index(a_idx)
	if asp != null and is_instance_valid(asp):
		return {"position": asp.position, "rotation": asp.rotation, "fade": asp.modulate.a}
	var rest: Dictionary = body_view.get_layer_rest_pose(a_idx)
	if not rest.is_empty():
		return {"position": rest.get("position", Vector2.ZERO), "rotation": float(rest.get("rotation", 0.0)), "fade": 1.0}
	return {"position": Vector2.ZERO, "rotation": 0.0, "fade": 1.0}


func _sync_held_position(flipped: bool) -> void:
	if held_view == null:
		return
	var hand_key: String = "hand_front" if _anchor_indices.has("hand_front") else ("hand_back" if _anchor_indices.has("hand_back") else "")
	if hand_key != "":
		var h_idx: int = int(_anchor_indices[hand_key])
		var pose: Dictionary = _get_anchor_pose(h_idx)
		var anchor_pos: Vector2 = pose.get("position", Vector2.ZERO)
		var anchor_rot: float = float(pose.get("rotation", 0.0))
		var world_anchor: Vector2 = Vector2(-anchor_pos.x if flipped else anchor_pos.x, anchor_pos.y) * _age_scale
		var rot_rad: float = -anchor_rot if flipped else anchor_rot
		var off: Vector2 = Vector2(-_held_offset.x if flipped else _held_offset.x, _held_offset.y) * _age_scale
		held_view.position = body_view.position + world_anchor + off.rotated(rot_rad)
		held_view.rotation = rot_rad
	else:
		var base_off: Vector2 = _held_offset if _has_held_offset else DEFAULT_HELD_OFFSET
		held_view.position = body_view.position + Vector2(-base_off.x if flipped else base_off.x, base_off.y) * _age_scale
		held_view.rotation = 0.0


func _apply_clothing_diff(raw_ids: Variant, asset_loader: AssetBundleLoader, flipped: bool) -> void:
	var norm: Array[int] = []
	if raw_ids is Array:
		var ids: Array = raw_ids
		if ids.size() == 6:
			for slot_i: int in range(6):
				var cid6: int = int(ids[slot_i])
				norm.append(cid6 if cid6 > 0 else 0)
		else:
			for cid_v: Variant in ids:
				var cid: int = int(cid_v)
				if cid > 0:
					norm.append(cid)
	var same: bool = _has_cached_clothing and flipped == _cached_clothing_flipped and norm.size() == _cached_clothing_ids.size()
	if same:
		for i: int in range(norm.size()):
			if norm[i] != _cached_clothing_ids[i]:
				same = false
				break
	if same:
		return
	_has_cached_clothing = true
	_cached_clothing_ids = norm
	_cached_clothing_flipped = flipped
	_apply_clothing(norm, asset_loader, flipped)


func _update_held_contained(
	held_id: int,
	raw_cont: Variant,
	asset_loader: AssetBundleLoader,
	raw_sub: Variant = [],
) -> void:
	var norm: Array[int] = []
	var norm_sub: Array = []
	var slots: Array = []
	if held_id > 0 and raw_cont is Array:
		if asset_loader != null:
			var hdef: Dictionary = asset_loader.resolve_object(held_id)
			var sv: Variant = hdef.get("slots", [])
			if sv is Array:
				slots = sv
		var raw_arr: Array = raw_cont
		var max_c: int = mini(maxi(slots.size(), 4), 16)
		var has_any: bool = false
		for ci: int in range(mini(raw_arr.size(), max_c)):
			var coid: int = int(raw_arr[ci])
			norm.append(coid if coid > 0 else 0)
			if coid > 0:
				has_any = true
		if not has_any:
			norm.clear()
		elif raw_sub is Array:
			var raw_sub_arr: Array = raw_sub
			for sci: int in range(mini(raw_sub_arr.size(), max_c)):
				var sub_entry: Array[int] = []
				if raw_sub_arr[sci] is Array:
					var sub_src: Array = raw_sub_arr[sci]
					for sub_v: Variant in sub_src:
						var soid: int = int(sub_v)
						sub_entry.append(soid if soid > 0 else 0)
				norm_sub.append(sub_entry)
	var same: bool = (
		held_id == _held_contained_oid
		and norm.size() == _held_contained_cache.size()
		and norm_sub.size() == _held_contained_sub_cache.size()
	)
	if same:
		for i: int in range(norm.size()):
			if norm[i] != _held_contained_cache[i]:
				same = false
				break
	if same:
		for j: int in range(norm_sub.size()):
			if norm_sub[j] != _held_contained_sub_cache[j]:
				same = false
				break
	if same:
		return
	_held_contained_oid = held_id
	_held_contained_cache = norm
	_held_contained_sub_cache = norm_sub
	held_view.set_contained_items(norm, asset_loader, "HeldContained", norm_sub)


func _update_mount_contained(
	mount_id: int,
	raw_cont: Variant,
	asset_loader: AssetBundleLoader,
	raw_sub: Variant = [],
) -> void:
	var norm: Array[int] = []
	var norm_sub: Array = []
	var slots: Array = []
	if mount_id > 0 and raw_cont is Array:
		if asset_loader != null:
			var mdef: Dictionary = asset_loader.resolve_object(mount_id)
			var sv: Variant = mdef.get("slots", [])
			if sv is Array:
				slots = sv
		var raw_arr: Array = raw_cont
		var max_c: int = mini(maxi(slots.size(), 4), 16)
		var has_any: bool = false
		for ci: int in range(mini(raw_arr.size(), max_c)):
			var coid: int = int(raw_arr[ci])
			norm.append(coid if coid > 0 else 0)
			if coid > 0:
				has_any = true
		if not has_any:
			norm.clear()
		elif raw_sub is Array:
			var raw_sub_arr: Array = raw_sub
			for sci: int in range(mini(raw_sub_arr.size(), max_c)):
				var sub_entry: Array[int] = []
				if raw_sub_arr[sci] is Array:
					var sub_src: Array = raw_sub_arr[sci]
					for sub_v: Variant in sub_src:
						var soid: int = int(sub_v)
						sub_entry.append(soid if soid > 0 else 0)
				norm_sub.append(sub_entry)
	var same: bool = (
		mount_id == _mount_contained_oid
		and norm.size() == _mount_contained_cache.size()
		and norm_sub.size() == _mount_contained_sub_cache.size()
	)
	if same:
		for i: int in range(norm.size()):
			if norm[i] != _mount_contained_cache[i]:
				same = false
				break
	if same:
		for j: int in range(norm_sub.size()):
			if norm_sub[j] != _mount_contained_sub_cache[j]:
				same = false
				break
	if same:
		return
	_mount_contained_oid = mount_id
	_mount_contained_cache = norm
	_mount_contained_sub_cache = norm_sub
	mount_view.set_contained_items(norm, asset_loader, "MountContained", norm_sub)


func _update_label_offsets(render_age: float, is_mounted: bool) -> void:
	var age_sc: float = compute_age_scale(render_age)
	var base_y: float = -112.0 * age_sc
	if is_mounted and _mount_offset_y == 0.0:
		base_y -= 22.0
	var name_y: float = base_y + body_view.position.y
	if _name_label != null:
		_name_label.position = Vector2(-80.0, name_y)
	if _bubble_label != null:
		_bubble_label.position = Vector2(-125.0, name_y - 30.0)
	if _emote_label != null:
		_emote_label.position = Vector2(-80.0, name_y - 54.0)


func _pick_first_valid_part_index(indices: Array, layer_count: int) -> int:
	var fallback_idx: int = -1
	for idx_v: Variant in indices:
		var idx: int = int(idx_v)
		if idx < 0 or idx >= layer_count:
			continue
		if body_view.get_layer_sprite_by_source_index(idx) != null:
			return idx
		if fallback_idx < 0:
			fallback_idx = idx
	return fallback_idx


func _rebuild_body_anchors(oid: int, asset_loader: AssetBundleLoader) -> void:
	_anchor_oid = oid
	_anchor_gen = body_view.rebuild_generation
	_anchor_indices.clear()
	var bdef: Dictionary = asset_loader.resolve_object(oid)
	var layers_v: Variant = bdef.get("layers", [])
	if not (layers_v is Array):
		return
	var layers: Array = layers_v
	var layer_count: int = layers.size()

	# Prefer authoritative parsed body-part indices from catalog.
	var parts: Dictionary = asset_loader.get_body_part_indices(oid)
	var head_idx: int = _pick_first_valid_part_index(parts.get("head_indices", []), layer_count)
	if head_idx >= 0:
		_anchor_indices["h"] = head_idx
	var body_idx: int = _pick_first_valid_part_index(parts.get("body_indices", []), layer_count)
	if body_idx >= 0:
		_anchor_indices["t"] = body_idx
		_anchor_indices["b"] = body_idx
		_anchor_indices["p"] = body_idx
	var front_foot_idx: int = _pick_first_valid_part_index(parts.get("front_foot_indices", []), layer_count)
	if front_foot_idx >= 0:
		_anchor_indices["s"] = front_foot_idx
	var back_foot_idx: int = _pick_first_valid_part_index(parts.get("back_foot_indices", []), layer_count)
	if back_foot_idx >= 0:
		_anchor_indices["s2"] = back_foot_idx

	# Fallback tag scan for missing body parts and for front/back hand bones.
	for pass_idx: int in range(4):
		var require_active: bool = pass_idx < 2
		var exact_only: bool = (pass_idx % 2) == 0
		for raw_idx: int in range(layer_count):
			if require_active and body_view.get_layer_sprite_by_source_index(raw_idx) == null:
				continue
			var l_v: Variant = layers[raw_idx]
			if not (l_v is Dictionary):
				continue
			var layer: Dictionary = l_v
			var sid: int = int(layer.get("sprite_id", 0))
			var tag: String = str(asset_loader.get_sprite_meta(sid).get("tag", "")).strip_edges().to_lower()
			if tag == "" or tag.contains("shadow"):
				continue
			if exact_only:
				if tag == "head" and not _anchor_indices.has("h"):
					_anchor_indices["h"] = raw_idx
				elif tag == "body" and not _anchor_indices.has("t"):
					_anchor_indices["t"] = raw_idx
					_anchor_indices["b"] = raw_idx
					_anchor_indices["p"] = raw_idx
				elif (tag == "frontfoot" or tag == "footfront" or tag == "footright") and not _anchor_indices.has("s"):
					_anchor_indices["s"] = raw_idx
				elif (tag == "backfoot" or tag == "footback" or tag == "footleft") and not _anchor_indices.has("s2"):
					_anchor_indices["s2"] = raw_idx
				elif (tag == "fronthand" or tag == "front_hand" or tag == "handfront" or tag == "handright" or tag == "hand") and not _anchor_indices.has("hand_front"):
					_anchor_indices["hand_front"] = raw_idx
				elif (tag == "backhand" or tag == "back_hand" or tag == "handback" or tag == "handleft") and not _anchor_indices.has("hand_back"):
					_anchor_indices["hand_back"] = raw_idx
			else:
				if tag.contains("head") and not _anchor_indices.has("h"):
					_anchor_indices["h"] = raw_idx
				elif tag.contains("body") and not _anchor_indices.has("t"):
					_anchor_indices["t"] = raw_idx
					_anchor_indices["b"] = raw_idx
					_anchor_indices["p"] = raw_idx
				elif (tag.contains("frontfoot") or tag.contains("footright") or tag.contains("legright")) and not _anchor_indices.has("s"):
					_anchor_indices["s"] = raw_idx
				elif (tag.contains("backfoot") or tag.contains("footleft") or tag.contains("legleft")) and not _anchor_indices.has("s2"):
					_anchor_indices["s2"] = raw_idx
				elif (tag.contains("fronthand") or tag.contains("handright") or tag.contains("hand")) and not tag.contains("back") and not _anchor_indices.has("hand_front"):
					_anchor_indices["hand_front"] = raw_idx
				elif (tag.contains("backhand") or tag.contains("handleft")) and not _anchor_indices.has("hand_back"):
					_anchor_indices["hand_back"] = raw_idx


func _apply_clothing(ids: Array[int], asset_loader: AssetBundleLoader, flipped: bool) -> void:
	var slot_map: Dictionary = {}
	if asset_loader != null:
		if ids.size() == 6:
			for slot_idx: int in range(6):
				var cid: int = ids[slot_idx]
				if cid <= 0:
					continue
				var cdef: Dictionary = asset_loader.resolve_object(cid)
				var code: String = CLOTHING_SLOT_CODES[slot_idx]
				if clothing_views.has(code):
					slot_map[code] = {"id": cid, "def": cdef}
		else:
			for cid: int in ids:
				if cid <= 0:
					continue
				var cdef: Dictionary = asset_loader.resolve_object(cid)
				var code: String = str(cdef.get("clothing", ""))
				if code == "s" and slot_map.has("s"):
					code = "s2"
				if clothing_views.has(code):
					slot_map[code] = {"id": cid, "def": cdef}

	for code: String in SLOT_DRAW_ORDER:
		var view: LayeredObjectView = clothing_views[code]
		if slot_map.has(code):
			var info: Dictionary = slot_map[code]
			var cid: int = int(info.get("id", 0))
			var cdef: Dictionary = info.get("def", {})
			view.visible = true
			view.set_object(cid, asset_loader, false, -1.0, true, false)
			view.set_facing_flipped(flipped)
			var ox: float = float(cdef.get("clothing_offset_x", 0.0)) * LAYER_SCALE
			var oy: float = -float(cdef.get("clothing_offset_y", 0.0)) * LAYER_SCALE
			_slot_offsets[code] = Vector2(ox, oy)
		else:
			view.visible = false
			view.set_object(0, asset_loader)
			var _es: bool = _slot_offsets.erase(code)


func _sync_clothing_positions(flipped: bool) -> void:
	var bm: Color = body_view.modulate
	for code: String in SLOT_DRAW_ORDER:
		var view: LayeredObjectView = clothing_views[code]
		if not view.visible:
			continue
		var base_off: Vector2 = _slot_offsets.get(code, Vector2.ZERO)
		var slot_off: Vector2 = Vector2(-base_off.x if flipped else base_off.x, base_off.y) * _age_scale
		var anchor_pos: Vector2 = Vector2.ZERO
		var anchor_rot: float = 0.0
		var anchor_alpha: float = 1.0
		if _anchor_indices.has(code):
			var a_idx: int = int(_anchor_indices[code])
			var pose: Dictionary = _get_anchor_pose(a_idx)
			anchor_pos = pose.get("position", Vector2.ZERO)
			anchor_rot = float(pose.get("rotation", 0.0))
			anchor_alpha = float(pose.get("fade", 1.0))
		var world_anchor: Vector2 = Vector2(-anchor_pos.x if flipped else anchor_pos.x, anchor_pos.y) * _age_scale
		var rot_rad: float = -anchor_rot if flipped else anchor_rot
		view.scale = Vector2(_age_scale, _age_scale)
		view.set_facing_flipped(flipped)
		view.position = body_view.position + world_anchor + slot_off.rotated(rot_rad)
		view.rotation = rot_rad
		view.modulate = Color(bm.r, bm.g, bm.b, bm.a * anchor_alpha)


func set_anim_override(anim_type: int) -> void:
	_override_anim_type = anim_type


func trigger_action_anim(anim_type: int, duration_sec: float = 0.45) -> void:
	_action_anim_type = anim_type
	_action_anim_timer = maxf(0.1, duration_sec)


func show_chat_bubble(text: String, is_curse: bool = false, duration_sec: float = 4.0) -> void:
	if _bubble_label == null:
		return
	var display_txt: String = text.substr(0, 48) + "..." if text.length() > 48 else text
	_bubble_label.text = display_txt
	_bubble_label.add_theme_color_override(
		"font_color",
		Color(0.92, 0.32, 0.28, 1.0) if is_curse else Color(1.0, 0.94, 0.72, 1.0),
	)
	_bubble_label.visible = true
	_bubble_timer = duration_sec


func show_emote(emote_text: String, duration_sec: float = 1.5) -> void:
	if _emote_label == null:
		return
	_emote_label.text = "[" + emote_text + "]"
	_emote_label.visible = true
	_emote_timer = duration_sec


func is_chat_bubble_visible() -> bool:
	return _bubble_label != null and _bubble_label.visible


func is_emote_visible() -> bool:
	return _emote_label != null and _emote_label.visible


func is_bubble_visible() -> bool:
	return is_chat_bubble_visible() or is_emote_visible()


func step_animation(
	delta: float,
	asset_loader: AssetBundleLoader,
	anim_loader: AnimationBundleLoader,
	at_target: bool = true,
	audio_manager: AudioManager = null,
	listener_tile: Vector2i = Vector2i.ZERO,
) -> void:
	var prev_time: float = _anim_time
	_anim_time += delta
	if _emote_cooldown_sec > 0.0:
		_emote_cooldown_sec = maxf(0.0, _emote_cooldown_sec - delta)
	if _bubble_timer > 0.0:
		_bubble_timer -= delta
		if _bubble_timer <= 0.0 and _bubble_label != null:
			_bubble_label.visible = false
	if _emote_timer > 0.0:
		_emote_timer -= delta
		if _emote_timer <= 0.0 and _emote_label != null:
			_emote_label.visible = false
	if _action_anim_timer > 0.0:
		_action_anim_timer -= delta
		if _action_anim_timer <= 0.0:
			_action_anim_type = -1
	if carried_by_id > 0:
		_is_moving = false
		_move_hold_sec = 0.0
	elif _is_moving:
		if at_target:
			_move_hold_sec -= delta
			if _move_hold_sec <= 0.0:
				_is_moving = false
		else:
			_move_hold_sec = maxf(_move_hold_sec, 0.1)

	if anim_loader == null or not anim_loader.loaded:
		return

	var target_type: int = LayeredAnimator.ANIM_GROUND
	if _override_anim_type >= 0:
		target_type = _override_anim_type
	elif _action_anim_type >= 0:
		target_type = _action_anim_type
	elif carried_by_id > 0:
		if anim_loader.has_animation(body_view.object_id, LayeredAnimator.ANIM_HELD, asset_loader):
			target_type = LayeredAnimator.ANIM_HELD
		else:
			target_type = LayeredAnimator.ANIM_GROUND
	elif _is_moving:
		target_type = LayeredAnimator.ANIM_MOVING

	if body_view.object_id != _cached_body_oid or target_type != _cached_body_type or target_type != _last_anim_type:
		_cached_body_oid = body_view.object_id
		_cached_body_type = target_type
		_last_anim_type = target_type
		_cached_body_anim = anim_loader.get_animation(body_view.object_id, target_type, asset_loader)
		LayeredAnimator.stop_and_reset(body_view)
		_sync_clothing_positions(_last_flipped)
		_sync_held_position(_last_flipped)
		if bool(_cached_body_anim.get("force_zero_start", false)):
			prev_time = 0.0
			_anim_time = delta

	var entity_tile: Vector2i = Vector2i(roundi(_target_tile.x), roundi(_target_tile.y))
	if not _cached_body_anim.is_empty():
		LayeredAnimator.apply(body_view, _cached_body_anim, _anim_time)
		_sync_clothing_positions(_last_flipped)
		_sync_held_position(_last_flipped)
		if audio_manager != null and is_instance_valid(audio_manager):
			var body_snds: Array[String] = LayeredAnimator.collect_triggered_sounds(
				_cached_body_anim, prev_time, _anim_time, _render_age
			)
			for spec: String in body_snds:
				var _pb: bool = audio_manager.play_sound_spec_at(spec, entity_tile, listener_tile)

	if mount_view != null and mount_view.visible and mount_view.object_id > 0:
		var mount_type: int = LayeredAnimator.ANIM_MOVING if _is_moving else LayeredAnimator.ANIM_GROUND
		if mount_view.object_id != _cached_mount_oid or mount_type != _cached_mount_type:
			_cached_mount_oid = mount_view.object_id
			_cached_mount_type = mount_type
			_cached_mount_anim = anim_loader.get_animation(mount_view.object_id, mount_type, asset_loader)
			LayeredAnimator.stop_and_reset(mount_view)
		if not _cached_mount_anim.is_empty():
			LayeredAnimator.apply(mount_view, _cached_mount_anim, _anim_time)
			if audio_manager != null and is_instance_valid(audio_manager):
				var mount_snds: Array[String] = LayeredAnimator.collect_triggered_sounds(
					_cached_mount_anim, prev_time, _anim_time, -1.0
				)
				for mspec: String in mount_snds:
					var _pm: bool = audio_manager.play_sound_spec_at(mspec, entity_tile, listener_tile)

	if held_view.visible and held_view.object_id > 0:
		if held_view.object_id != _cached_held_oid:
			_cached_held_oid = held_view.object_id
			_cached_held_anim = anim_loader.get_animation(held_view.object_id, LayeredAnimator.ANIM_HELD, asset_loader)
			LayeredAnimator.stop_and_reset(held_view)
		if not _cached_held_anim.is_empty():
			LayeredAnimator.apply(held_view, _cached_held_anim, _anim_time)
			if audio_manager != null and is_instance_valid(audio_manager):
				var held_snds: Array[String] = LayeredAnimator.collect_triggered_sounds(
					_cached_held_anim, prev_time, _anim_time, -1.0
				)
				for hspec: String in held_snds:
					var _ph: bool = audio_manager.play_sound_spec_at(hspec, entity_tile, listener_tile)
