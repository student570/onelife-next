class_name EntityView
extends Node2D
## Encapsulates an entity's Mount, Body, Held item, 6 clothing slot overlays, and cached LayeredAnimator state.

const LayeredObjectViewScript := preload("res://scripts/world/layered_object_view.gd")
const LayeredAnimatorScript := preload("res://scripts/world/layered_animator.gd")
const AnimationBundleLoaderScript := preload("res://scripts/assets/animation_bundle_loader.gd")
const SLOT_DRAW_ORDER: Array[String] = ["s2", "p", "b", "t", "s", "h"]
const LAYER_SCALE: float = 48.0 / 128.0

var entity_id: int = 0
var mount_view: LayeredObjectViewScript = null
var body_view: LayeredObjectViewScript = null
var held_view: LayeredObjectViewScript = null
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
var _cached_mount_oid: int = -1
var _cached_mount_type: int = -1
var _cached_mount_anim: Dictionary = {}

var _name_label: Label = null
var _bubble_label: Label = null
var _bubble_timer: float = 0.0


func _init() -> void:
	mount_view = LayeredObjectViewScript.new()
	mount_view.name = "Mount"
	mount_view.visible = false
	add_child(mount_view)
	for code: String in ["s2", "p"]:
		clothing_views[code] = _make_slot_view("Cloth_" + code)
	body_view = LayeredObjectViewScript.new()
	body_view.name = "Body"
	add_child(body_view)
	for code: String in ["b", "t", "s", "h"]:
		clothing_views[code] = _make_slot_view("Cloth_" + code)
	held_view = LayeredObjectViewScript.new()
	held_view.name = "Held"
	held_view.position = Vector2(14.0, -6.0)
	add_child(held_view)

	_name_label = Label.new()
	_name_label.position = Vector2(-80.0, -112.0)
	_name_label.custom_minimum_size = Vector2(160.0, 20.0)
	_name_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_name_label.z_index = 20
	_name_label.add_theme_constant_override("outline_size", 3)
	_name_label.add_theme_color_override("font_outline_color", Color(0.0, 0.0, 0.0, 0.92))
	_name_label.visible = false
	add_child(_name_label)

	_bubble_label = Label.new()
	_bubble_label.position = Vector2(-125.0, -142.0)
	_bubble_label.custom_minimum_size = Vector2(250.0, 22.0)
	_bubble_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_bubble_label.vertical_alignment = VERTICAL_ALIGNMENT_BOTTOM
	_bubble_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_bubble_label.grow_vertical = Control.GROW_DIRECTION_BEGIN
	_bubble_label.z_index = 21
	_bubble_label.add_theme_constant_override("outline_size", 3)
	_bubble_label.add_theme_color_override("font_outline_color", Color(0.0, 0.0, 0.0, 0.92))
	_bubble_label.visible = false
	add_child(_bubble_label)


func _make_slot_view(node_name: String) -> LayeredObjectViewScript:
	var v: LayeredObjectViewScript = LayeredObjectViewScript.new()
	v.name = node_name
	v.visible = false
	add_child(v)
	return v


func update_from_delta(ed: Dictionary, asset_loader: AssetBundleLoader) -> void:
	var new_tile: Vector2 = Vector2(float(ed.get("x", 0.0)), float(ed.get("y", 0.0)))
	if _has_target and new_tile.distance_to(_target_tile) > 0.01:
		_is_moving = true
		_move_hold_sec = 0.25
	_target_tile = new_tile
	_has_target = true

	var facing: int = int(ed.get("facing", 1))
	_last_flipped = facing < 0

	# Compute carried offset up front so held_view, clothing, and labels all align with body_view.position.
	var carried_by: int = int(ed.get("carried_by_entity_id", 0))
	z_index = 0
	body_view.position = Vector2(10.0 if not _last_flipped else -10.0, -14.0) if carried_by > 0 else Vector2.ZERO

	var mount_oid: int = int(ed.get("mounted_object_id", 0))
	if mount_view != null:
		mount_view.visible = mount_oid > 0
		if mount_oid > 0:
			mount_view.set_object(mount_oid, asset_loader)
			mount_view.set_facing_flipped(_last_flipped)
		else:
			mount_view.set_object(0, asset_loader)
			_cached_mount_oid = -1
			_cached_mount_type = -1
			_cached_mount_anim = {}
	body_view.set_facing_flipped(_last_flipped)

	var obj_id: int = int(ed.get("object_id", 19))
	var render_age: float = float(ed.get("age", 20.0))
	body_view.set_object(obj_id, asset_loader, false, render_age, false, false)
	if (obj_id != _anchor_oid or body_view.rebuild_generation != _anchor_gen) and asset_loader != null:
		_rebuild_body_anchors(obj_id, asset_loader)

	_update_label_offsets(render_age, mount_oid > 0)

	var ename: String = str(ed.get("name", ""))
	var is_cursed: bool = bool(ed.get("cursed", false))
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

	var held_ox: float = 14.0
	var held_oy: float = -6.0
	if asset_loader != null:
		var bdef: Dictionary = asset_loader.resolve_object(obj_id)
		var hox: float = float(bdef.get("held_offset_x", 0.0))
		var hoy: float = float(bdef.get("held_offset_y", 0.0))
		if hox != 0.0 or hoy != 0.0:
			held_ox = hox * LAYER_SCALE
			held_oy = -hoy * LAYER_SCALE
	held_view.set_facing_flipped(_last_flipped)
	held_view.position = body_view.position + Vector2(-held_ox if _last_flipped else held_ox, held_oy)

	var held_id: int = int(ed.get("held_object_id", 0))
	if held_id > 0:
		held_view.visible = true
		held_view.set_object(held_id, asset_loader, false, -1.0, false, true)
		_update_held_contained(held_id, ed.get("held_contained_ids", []), asset_loader)
	else:
		held_view.visible = false
		held_view.set_object(0, asset_loader)
		_update_held_contained(0, [], asset_loader)
		_cached_held_oid = -1
		_cached_held_anim = {}

	var is_bleeding: bool = bool(ed.get("bleeding", false))
	body_view.modulate = Color(1.0, 0.55, 0.55, 1.0) if is_bleeding else Color(1.0, 1.0, 1.0, 1.0)

	_apply_clothing(ed.get("clothing_ids", []), asset_loader, _last_flipped)
	_sync_clothing_positions(_last_flipped)

	var emote_str: String = str(ed.get("emote", ""))
	if emote_str != _last_emote:
		_last_emote = emote_str
		if emote_str != "":
			show_chat_bubble("[" + emote_str + "]", false, 1.5)


func _update_held_contained(held_id: int, raw_cont: Variant, asset_loader: AssetBundleLoader) -> void:
	var norm: Array[int] = []
	var slots: Array = []
	if held_id > 0 and raw_cont is Array:
		if asset_loader != null:
			var hdef: Dictionary = asset_loader.resolve_object(held_id)
			var sv: Variant = hdef.get("slots", [])
			if sv is Array:
				slots = sv
		var raw_arr: Array = raw_cont
		var max_c: int = mini(maxi(slots.size(), 4), 16)
		for ci: int in range(mini(raw_arr.size(), max_c)):
			var coid: int = int(raw_arr[ci])
			if coid > 0:
				norm.append(coid)
	var same: bool = (held_id == _held_contained_oid and norm.size() == _held_contained_cache.size())
	if same:
		for i: int in range(norm.size()):
			if norm[i] != _held_contained_cache[i]:
				same = false
				break
	if same:
		return
	_held_contained_oid = held_id
	_held_contained_cache = norm
	var old_cont: Node = held_view.get_node_or_null("HeldContained")
	if old_cont != null and is_instance_valid(old_cont):
		held_view.remove_child(old_cont)
		old_cont.queue_free()
	if norm.is_empty() or asset_loader == null:
		return
	var cont_root: Node2D = Node2D.new()
	cont_root.name = "HeldContained"
	cont_root.z_index = 0
	held_view.add_child(cont_root)
	for ci: int in range(norm.size()):
		var coid: int = norm[ci]
		var cv: LayeredObjectViewScript = LayeredObjectViewScript.new()
		if ci < slots.size() and slots[ci] is Dictionary:
			var slot_d: Dictionary = slots[ci]
			cv.position = Vector2(float(slot_d.get("x", 0.0)), -float(slot_d.get("y", 0.0))) * LAYER_SCALE
			cv.scale = Vector2(0.75, 0.75)
		else:
			cv.scale = Vector2(0.55, 0.55)
			cv.position = Vector2(float(ci & 1) * 14.0 - 7.0, -float(ci >> 1) * 12.0 - 6.0)
		cont_root.add_child(cv)
		cv.set_object(coid, asset_loader)


func _update_label_offsets(render_age: float, is_mounted: bool) -> void:
	var base_y: float = -112.0
	if render_age < 3.0:
		base_y = -68.0 - maxf(0.0, render_age) * 5.0
	elif render_age < 14.0:
		base_y = lerpf(-83.0, -112.0, (render_age - 3.0) / 11.0)
	if is_mounted:
		base_y -= 22.0
	var name_y: float = base_y + body_view.position.y
	if _name_label != null:
		_name_label.position = Vector2(-80.0, name_y)
	if _bubble_label != null:
		_bubble_label.position = Vector2(-125.0, name_y - 30.0)


func _rebuild_body_anchors(oid: int, asset_loader: AssetBundleLoader) -> void:
	_anchor_oid = oid
	_anchor_gen = body_view.rebuild_generation
	_anchor_indices.clear()
	var bdef: Dictionary = asset_loader.resolve_object(oid)
	var layers_v: Variant = bdef.get("layers", [])
	if not (layers_v is Array):
		return
	var layers: Array = layers_v
	# 4 passes: (0) active exact, (1) active contains, (2) any exact, (3) any contains; always exclude "shadow".
	for pass_idx: int in range(4):
		var require_active: bool = pass_idx < 2
		var exact_only: bool = (pass_idx % 2) == 0
		for raw_idx: int in range(layers.size()):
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
				elif (tag == "legright" or tag == "footright") and not _anchor_indices.has("s"):
					_anchor_indices["s"] = raw_idx
				elif (tag == "legleft" or tag == "footleft") and not _anchor_indices.has("s2"):
					_anchor_indices["s2"] = raw_idx
			else:
				if tag.contains("head") and not _anchor_indices.has("h"):
					_anchor_indices["h"] = raw_idx
				elif tag.contains("body") and not _anchor_indices.has("t"):
					_anchor_indices["t"] = raw_idx
					_anchor_indices["b"] = raw_idx
					_anchor_indices["p"] = raw_idx
				elif (tag.contains("legright") or tag.contains("footright")) and not _anchor_indices.has("s"):
					_anchor_indices["s"] = raw_idx
				elif (tag.contains("legleft") or tag.contains("footleft")) and not _anchor_indices.has("s2"):
					_anchor_indices["s2"] = raw_idx


func _apply_clothing(raw_ids: Variant, asset_loader: AssetBundleLoader, flipped: bool) -> void:
	var slot_map: Dictionary = {}
	if raw_ids is Array and asset_loader != null:
		var ids: Array = raw_ids
		for cid_v: Variant in ids:
			var cid: int = int(cid_v)
			if cid <= 0:
				continue
			var cdef: Dictionary = asset_loader.resolve_object(cid)
			var code: String = str(cdef.get("clothing", ""))
			if code == "s" and slot_map.has("s"):
				code = "s2"
			if clothing_views.has(code):
				slot_map[code] = {"id": cid, "def": cdef}

	for code: String in SLOT_DRAW_ORDER:
		var view: LayeredObjectViewScript = clothing_views[code]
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
		var view: LayeredObjectViewScript = clothing_views[code]
		if not view.visible:
			continue
		var base_off: Vector2 = _slot_offsets.get(code, Vector2.ZERO)
		var slot_off: Vector2 = Vector2(-base_off.x if flipped else base_off.x, base_off.y)
		var anchor_pos: Vector2 = Vector2.ZERO
		var anchor_rot: float = 0.0
		var anchor_alpha: float = 1.0
		if _anchor_indices.has(code):
			var a_idx: int = int(_anchor_indices[code])
			var live: Dictionary = body_view.get_layer_live_pose(a_idx)
			if not live.is_empty():
				anchor_pos = live.get("position", Vector2.ZERO)
				anchor_rot = float(live.get("rotation", 0.0))
				anchor_alpha = float(live.get("fade", 1.0))
			else:
				var asp: Sprite2D = body_view.get_layer_sprite_by_source_index(a_idx)
				if asp != null and is_instance_valid(asp):
					anchor_pos = asp.position
					anchor_rot = asp.rotation
					anchor_alpha = asp.modulate.a
				else:
					var rest: Dictionary = body_view.get_layer_rest_pose(a_idx)
					anchor_pos = rest.get("position", Vector2.ZERO)
					anchor_rot = float(rest.get("rotation", 0.0))
		var world_anchor: Vector2 = Vector2(-anchor_pos.x if flipped else anchor_pos.x, anchor_pos.y)
		var rot_rad: float = -anchor_rot if flipped else anchor_rot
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


func is_bubble_visible() -> bool:
	return _bubble_label != null and _bubble_label.visible


func step_animation(delta: float, asset_loader: AssetBundleLoader, anim_loader: AnimationBundleLoaderScript) -> void:
	_anim_time += delta
	if _bubble_timer > 0.0:
		_bubble_timer -= delta
		if _bubble_timer <= 0.0 and _bubble_label != null:
			_bubble_label.visible = false
	if _action_anim_timer > 0.0:
		_action_anim_timer -= delta
		if _action_anim_timer <= 0.0:
			_action_anim_type = -1
	if _is_moving:
		_move_hold_sec -= delta
		if _move_hold_sec <= 0.0:
			_is_moving = false

	if anim_loader == null or not anim_loader.loaded:
		return

	var target_type: int = _override_anim_type if _override_anim_type >= 0 else (
		_action_anim_type if _action_anim_type >= 0 else (
			LayeredAnimatorScript.ANIM_MOVING if _is_moving else LayeredAnimatorScript.ANIM_GROUND
		)
	)
	if body_view.object_id != _cached_body_oid or target_type != _cached_body_type or target_type != _last_anim_type:
		_cached_body_oid = body_view.object_id
		_cached_body_type = target_type
		_last_anim_type = target_type
		_cached_body_anim = anim_loader.get_animation(body_view.object_id, target_type, asset_loader)
		LayeredAnimatorScript.stop_and_reset(body_view)
		_sync_clothing_positions(_last_flipped)
		if bool(_cached_body_anim.get("force_zero_start", false)):
			_anim_time = 0.0

	if not _cached_body_anim.is_empty():
		LayeredAnimatorScript.apply(body_view, _cached_body_anim, _anim_time)
		_sync_clothing_positions(_last_flipped)

	if mount_view != null and mount_view.visible and mount_view.object_id > 0:
		var mount_type: int = LayeredAnimatorScript.ANIM_MOVING if _is_moving else LayeredAnimatorScript.ANIM_GROUND
		if mount_view.object_id != _cached_mount_oid or mount_type != _cached_mount_type:
			_cached_mount_oid = mount_view.object_id
			_cached_mount_type = mount_type
			_cached_mount_anim = anim_loader.get_animation(mount_view.object_id, mount_type, asset_loader)
			LayeredAnimatorScript.stop_and_reset(mount_view)
		if not _cached_mount_anim.is_empty():
			LayeredAnimatorScript.apply(mount_view, _cached_mount_anim, _anim_time)

	if held_view.visible and held_view.object_id > 0:
		if held_view.object_id != _cached_held_oid:
			_cached_held_oid = held_view.object_id
			_cached_held_anim = anim_loader.get_animation(held_view.object_id, LayeredAnimatorScript.ANIM_HELD, asset_loader)
			LayeredAnimatorScript.stop_and_reset(held_view)
		if not _cached_held_anim.is_empty():
			LayeredAnimatorScript.apply(held_view, _cached_held_anim, _anim_time)
