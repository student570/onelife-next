@tool
class_name LayeredObjectView
extends Node2D
## Static multi-layer object renderer consuming AssetBundleLoader.resolve_object() + get_sprite_texture().
## Preserves 1:1 source layer indices (including hidden bone rest poses) for Phase 3B-2 animation tracks.
## Coordinate handedness note: OneLife uses Y-up (+Y up, positive rotation in turns), while Godot 2D uses
## Y-down (+Y down, positive rotation clockwise in radians). Layer Y offsets and sprite center anchors are
## negated accordingly, and per-layer `h_flip` is recorded in `_rest_poses` so LayeredAnimator mirrors
## rotCenterOffset.x consistently.

const ONELIFE_TILE_PX: float = 128.0
const BASE_TILE_SIZE: float = 48.0
const LAYER_SCALE: float = BASE_TILE_SIZE / ONELIFE_TILE_PX

static var _mul_material: CanvasItemMaterial = null
static var _add_material: CanvasItemMaterial = null

var object_id: int = 0
var rebuild_generation: int = 0
var has_behind_slots: bool = false
var _last_loader: AssetBundleLoader = null
var _last_age: float = -1.0
var _last_is_worn: bool = false
var _last_is_held: bool = false
var _last_is_contained: bool = false
var _age_bracket_min: float = -INF
var _age_bracket_max: float = INF
var _has_age_bracket: bool = false
var _layer_pool: Array[Sprite2D] = []
var _active_sprites: Array[Sprite2D] = []
var _active_behind_flags: Array[bool] = []
var _source_sprites: Array[Sprite2D] = []
var _rest_poses: Dictionary = {}
var _live_poses: Dictionary = {}
var _fallback_sprite: Sprite2D = null
var _contained_root: Node2D = null
var _slot_views: Array[Node2D] = []
var _slot_rest_poses: Array[Dictionary] = []
var _no_flip: bool = false
var _facing_flipped: bool = false


static func _get_mul_material() -> CanvasItemMaterial:
	if _mul_material == null:
		_mul_material = CanvasItemMaterial.new()
		_mul_material.blend_mode = CanvasItemMaterial.BLEND_MODE_MUL
	return _mul_material


static func _get_add_material() -> CanvasItemMaterial:
	if _add_material == null:
		_add_material = CanvasItemMaterial.new()
		_add_material.blend_mode = CanvasItemMaterial.BLEND_MODE_ADD
	return _add_material


static func clear_shared_materials() -> void:
	_mul_material = null
	_add_material = null


func set_object(
	oid: int,
	loader: AssetBundleLoader,
	force: bool = false,
	render_age: float = -1.0,
	is_worn: bool = false,
	is_held: bool = false,
	is_contained: bool = false,
) -> void:
	if oid <= 0 or loader == null:
		_reset_visuals()
		_trim_layer_pool(0)
		object_id = 0
		_last_loader = loader
		_last_age = render_age
		_last_is_worn = is_worn
		_last_is_held = is_held
		_last_is_contained = is_contained
		_has_age_bracket = false
		return
	if (
		not force
		and oid == object_id
		and loader == _last_loader
		and is_worn == _last_is_worn
		and is_held == _last_is_held
		and is_contained == _last_is_contained
	):
		if render_age < 0.0 and _last_age < 0.0:
			return
		if render_age >= 0.0 and _has_age_bracket and render_age >= _age_bracket_min and render_age < _age_bracket_max:
			_last_age = render_age
			return

	_reset_visuals()
	rebuild_generation += 1
	object_id = oid
	_last_loader = loader
	_last_age = render_age
	_last_is_worn = is_worn
	_last_is_held = is_held
	_last_is_contained = is_contained
	_age_bracket_min = -INF
	_age_bracket_max = INF
	_has_age_bracket = render_age >= 0.0

	var obj_def: Dictionary = loader.resolve_object(oid)
	var obj_tags_v: Variant = obj_def.get("tags", {})
	var obj_tags: Dictionary = obj_tags_v if obj_tags_v is Dictionary else {}
	_no_flip = bool(obj_tags.get("no_flip", obj_def.get("no_flip", false)))
	var layers_v: Variant = obj_def.get("layers", [])
	var pool_idx: int = 0
	var any_behind: bool = false
	if layers_v is Array:
		var layers: Array = layers_v
		var _rsz: int = _source_sprites.resize(layers.size())
		for raw_idx: int in range(layers.size()):
			_source_sprites[raw_idx] = null
			var layer_v: Variant = layers[raw_idx]
			if not (layer_v is Dictionary):
				continue
			var layer: Dictionary = layer_v
			var sid: int = int(layer.get("sprite_id", 0))
			var smeta: Dictionary = loader.get_sprite_meta(sid)
			var sprite_scale: float = loader.get_sprite_scale(sid)
			var eff_scale: float = LAYER_SCALE / sprite_scale
			var layer_no_flip: bool = bool(smeta.get("no_flip", false))
			# Convert OneLife Y-up coordinates into Godot Y-down local space.
			var base_pos: Vector2 = Vector2(float(layer.get("x", 0.0)), -float(layer.get("y", 0.0))) * LAYER_SCALE
			var base_rot: float = float(layer.get("rot", 0.0)) * TAU
			var base_mod: Color = Color(
				float(layer.get("r", 1.0)), float(layer.get("g", 1.0)), float(layer.get("b", 1.0)), 1.0
			)
			var is_flipped: bool = bool(layer.get("h_flip", false))
			# Preserve hidden bone rest pose, h_flip & parent link even if skipped
			_rest_poses[raw_idx] = {
				"position": base_pos,
				"rotation": base_rot,
				"modulate": base_mod,
				"scale": Vector2(eff_scale, eff_scale),
				"parent": int(layer.get("parent", -1)),
				"h_flip": is_flipped,
				"no_flip": layer_no_flip,
			}

			if bool(layer.get("skip_drawing", false)):
				continue
			var iw: int = int(layer.get("invis_worn", 0))
			if (is_worn and iw == 1) or (not is_worn and iw == 2):
				continue
			if is_held and bool(layer.get("invis_holding", false)):
				continue
			var ic: int = int(layer.get("invis_contained", 0))
			if (is_contained and ic == 1) or (not is_contained and ic == 2):
				continue
			if render_age >= 0.0:
				_update_age_bracket(layer, render_age)
			if _is_age_filtered(layer, render_age):
				continue
			var tex: Texture2D = loader.get_sprite_texture(sid)
			if tex == null:
				continue

			var sp: Sprite2D = _acquire_layer_sprite(pool_idx)
			pool_idx += 1
			var anchor_x: float = float(smeta.get("center_anchor_x", 0.0))
			var anchor_y: float = float(smeta.get("center_anchor_y", 0.0))
			var is_behind_slot: bool = bool(layer.get("behind_slots", false))
			var is_behind_player: bool = bool(layer.get("behind_player", false))
			if is_behind_slot:
				any_behind = true

			sp.texture = tex
			sp.position = base_pos
			sp.offset = Vector2(anchor_x if is_flipped else -anchor_x, -anchor_y) * sprite_scale
			sp.rotation = base_rot
			sp.flip_h = is_flipped
			sp.modulate = base_mod
			sp.scale = Vector2(eff_scale, eff_scale)
			sp.z_index = -1 if is_behind_player else 0
			if bool(layer.get("additive_blend", false)):
				sp.material = _get_add_material()
			elif bool(smeta.get("multiplicative_blend", false)):
				sp.material = _get_mul_material()
			else:
				sp.material = null
			sp.visible = true

			_source_sprites[raw_idx] = sp
			_active_sprites.append(sp)
			_active_behind_flags.append(is_behind_slot)

	has_behind_slots = any_behind
	_trim_layer_pool(pool_idx)
	_reorder_children_for_slots()
	set_facing_flipped(_facing_flipped)

	if _active_sprites.is_empty():
		var fb_tex: Texture2D = loader.get_object_texture(oid)
		if fb_tex != null:
			if _fallback_sprite == null:
				_fallback_sprite = Sprite2D.new()
				_fallback_sprite.name = "Fallback"
				add_child(_fallback_sprite)
			_fallback_sprite.texture = fb_tex
			_fallback_sprite.position = Vector2.ZERO
			_fallback_sprite.offset = Vector2.ZERO
			_fallback_sprite.rotation = 0.0
			_fallback_sprite.flip_h = false
			_fallback_sprite.modulate = Color.WHITE
			var fb_sz: Vector2 = fb_tex.get_size()
			if fb_sz.x > 0.0 and fb_sz.y > 0.0:
				var fit_scale: float = BASE_TILE_SIZE / maxf(fb_sz.x, fb_sz.y)
				_fallback_sprite.scale = Vector2(fit_scale, fit_scale)
			else:
				_fallback_sprite.scale = Vector2.ONE
			_fallback_sprite.material = null
			_fallback_sprite.z_index = 0
			_fallback_sprite.visible = true


func set_contained_items(
	contained_ids: Array[int],
	loader: AssetBundleLoader,
	container_node_name: String = "Contained",
	contained_sub_ids: Array = [],
) -> void:
	clear_contained_items(container_node_name)
	if contained_ids.is_empty() or loader == null:
		return
	var has_any: bool = false
	for cid_check: int in contained_ids:
		if cid_check > 0:
			has_any = true
			break
	if not has_any:
		return
	var odef: Dictionary = loader.resolve_object(object_id) if object_id > 0 else {}
	var slots_v: Variant = odef.get("slots", [])
	var odef_slots: Array = slots_v if slots_v is Array else []

	var cont_root: Node2D = Node2D.new()
	cont_root.name = container_node_name
	cont_root.z_index = 0
	add_child(cont_root)
	_contained_root = cont_root

	for ci: int in range(contained_ids.size()):
		var coid: int = contained_ids[ci]
		if coid <= 0:
			continue
		var cv: LayeredObjectView = LayeredObjectView.new()
		var rest_pos: Vector2 = Vector2.ZERO
		var rest_rot: float = 0.0
		var rest_scale: Vector2 = Vector2(0.55, 0.55)
		var parent_layer: int = -1
		if ci < odef_slots.size() and odef_slots[ci] is Dictionary:
			var slot_d: Dictionary = odef_slots[ci]
			rest_pos = Vector2(
				float(slot_d.get("x", 0.0)),
				-float(slot_d.get("y", 0.0)),
			) * LAYER_SCALE
			rest_scale = Vector2(0.75, 0.75)
			parent_layer = int(slot_d.get("parent_layer", -1))
			if bool(slot_d.get("vertical", false)):
				var cdef: Dictionary = loader.resolve_object(coid)
				var ctags_v: Variant = cdef.get("tags", {})
				if ctags_v is Dictionary:
					var ctags: Dictionary = ctags_v
					var vrot: float = float(ctags.get("vert_slot_rot", 0.0))
					if vrot != 0.0:
						rest_rot = vrot * TAU
		else:
			rest_pos = Vector2(float(ci & 1) * 14.0 - 7.0, -float(ci >> 1) * 12.0 - 6.0)

		cv.position = rest_pos
		cv.rotation = rest_rot
		cv.scale = rest_scale
		cont_root.add_child(cv)
		cv.set_object(coid, loader, false, -1.0, false, false, true)
		if ci < contained_sub_ids.size() and contained_sub_ids[ci] is Array:
			var raw_sub: Array = contained_sub_ids[ci]
			var sub_ids: Array[int] = []
			var has_sub: bool = false
			for sv: Variant in raw_sub:
				var soid: int = int(sv)
				sub_ids.append(soid if soid > 0 else 0)
				if soid > 0:
					has_sub = true
			if has_sub:
				cv.set_contained_items(sub_ids, loader, "SubContained")
		_slot_views.append(cv)
		_slot_rest_poses.append({
			"position": rest_pos,
			"rotation": rest_rot,
			"scale": rest_scale,
			"parent_layer": parent_layer,
			"slot_index": ci,
		})

	_reorder_children_for_slots()


func clear_contained_items(container_node_name: String = "Contained") -> void:
	_slot_views.clear()
	_slot_rest_poses.clear()
	if _contained_root != null and is_instance_valid(_contained_root):
		if _contained_root.get_parent() == self:
			remove_child(_contained_root)
		_contained_root.queue_free()
	_contained_root = null
	var leftover: Node = get_node_or_null(container_node_name)
	if leftover != null and is_instance_valid(leftover):
		remove_child(leftover)
		leftover.queue_free()


func _reorder_children_for_slots() -> void:
	if _contained_root == null or not is_instance_valid(_contained_root):
		return
	var cursor: int = 0
	if has_behind_slots:
		for i: int in range(_active_sprites.size()):
			if i < _active_behind_flags.size() and _active_behind_flags[i]:
				var sp_b: Sprite2D = _active_sprites[i]
				if is_instance_valid(sp_b) and sp_b.get_parent() == self:
					move_child(sp_b, cursor)
					cursor += 1
		move_child(_contained_root, cursor)
		cursor += 1
		for i: int in range(_active_sprites.size()):
			if i >= _active_behind_flags.size() or not _active_behind_flags[i]:
				var sp_f: Sprite2D = _active_sprites[i]
				if is_instance_valid(sp_f) and sp_f.get_parent() == self:
					move_child(sp_f, cursor)
					cursor += 1
	else:
		for sp_all: Sprite2D in _active_sprites:
			if is_instance_valid(sp_all) and sp_all.get_parent() == self:
				move_child(sp_all, cursor)
				cursor += 1
		move_child(_contained_root, cursor)


func get_slot_count() -> int:
	return _slot_views.size()


func get_slot_view(slot_index: int) -> Node2D:
	if slot_index >= 0 and slot_index < _slot_views.size():
		return _slot_views[slot_index]
	return null


func get_slot_rest_pose(slot_index: int) -> Dictionary:
	if slot_index >= 0 and slot_index < _slot_rest_poses.size():
		return _slot_rest_poses[slot_index]
	return {}


func set_facing_flipped(flipped: bool) -> void:
	_facing_flipped = flipped
	var mag: float = absf(scale.x)
	if mag <= 0.0001:
		mag = 1.0
	var effective_flip: bool = flipped and not _no_flip
	scale.x = -mag if effective_flip else mag
	_sync_no_flip_layers(effective_flip)


func _sync_no_flip_layers(parent_flipped: bool) -> void:
	for raw_idx: int in range(_source_sprites.size()):
		var sp: Sprite2D = _source_sprites[raw_idx]
		if sp == null or not is_instance_valid(sp):
			continue
		var rest: Dictionary = get_layer_rest_pose(raw_idx)
		if rest.is_empty():
			continue
		var base_sc: Vector2 = rest.get("scale", Vector2(LAYER_SCALE, LAYER_SCALE))
		var layer_no_flip: bool = bool(rest.get("no_flip", false))
		var sx: float = absf(base_sc.x)
		sp.scale = Vector2(-sx if (parent_flipped and layer_no_flip) else sx, base_sc.y)


func get_active_layer_count() -> int:
	return _active_sprites.size()


func get_source_layer_count() -> int:
	return _source_sprites.size()


func get_layer_sprite(active_index: int) -> Sprite2D:
	if active_index >= 0 and active_index < _active_sprites.size():
		return _active_sprites[active_index]
	return null


func get_layer_sprite_by_source_index(raw_index: int) -> Sprite2D:
	if raw_index >= 0 and raw_index < _source_sprites.size():
		return _source_sprites[raw_index]
	return null


func get_layer_rest_pose(raw_index: int) -> Dictionary:
	if _rest_poses.has(raw_index):
		var pose_v: Variant = _rest_poses[raw_index]
		if pose_v is Dictionary:
			var pose: Dictionary = pose_v
			return pose
	return {}


func set_layer_live_pose(raw_index: int, pos: Vector2, rot: float, fade: float) -> void:
	if _live_poses.has(raw_index):
		var pose_v: Variant = _live_poses[raw_index]
		if pose_v is Dictionary:
			var pose: Dictionary = pose_v
			pose["position"] = pos
			pose["rotation"] = rot
			pose["fade"] = fade
			return
	_live_poses[raw_index] = {
		"position": pos,
		"rotation": rot,
		"fade": fade,
	}


func get_layer_live_pose(raw_index: int) -> Dictionary:
	if _live_poses.has(raw_index):
		var pose_v: Variant = _live_poses[raw_index]
		if pose_v is Dictionary:
			var pose: Dictionary = pose_v
			return pose
	return {}


func clear_live_poses() -> void:
	_live_poses.clear()


func reset_to_rest_poses() -> void:
	_live_poses.clear()
	for raw_idx: int in range(_source_sprites.size()):
		var sp: Sprite2D = _source_sprites[raw_idx]
		if sp == null or not is_instance_valid(sp):
			continue
		var rest: Dictionary = get_layer_rest_pose(raw_idx)
		if not rest.is_empty():
			sp.position = rest.get("position", Vector2.ZERO)
			sp.rotation = float(rest.get("rotation", 0.0))
			sp.modulate = rest.get("modulate", Color.WHITE)
			sp.scale = rest.get("scale", Vector2(LAYER_SCALE, LAYER_SCALE))
	_sync_no_flip_layers(_facing_flipped and not _no_flip)
	for si: int in range(_slot_views.size()):
		var sv: Node2D = _slot_views[si]
		if sv == null or not is_instance_valid(sv):
			continue
		var srest: Dictionary = get_slot_rest_pose(si)
		if not srest.is_empty():
			sv.position = srest.get("position", Vector2.ZERO)
			sv.rotation = float(srest.get("rotation", 0.0))
			sv.scale = srest.get("scale", Vector2(0.75, 0.75))
			sv.modulate = Color.WHITE


func _update_age_bracket(layer: Dictionary, render_age: float) -> void:
	var age_start: float = float(layer.get("age_start", -1.0))
	var age_end: float = float(layer.get("age_end", -1.0))
	if age_start >= 0.0:
		if age_start <= render_age:
			_age_bracket_min = maxf(_age_bracket_min, age_start)
		else:
			_age_bracket_max = minf(_age_bracket_max, age_start)
	if age_end >= 0.0 and age_end < 60.0:
		if age_end <= render_age:
			_age_bracket_min = maxf(_age_bracket_min, age_end)
		else:
			_age_bracket_max = minf(_age_bracket_max, age_end)


func _is_age_filtered(layer: Dictionary, render_age: float) -> bool:
	if render_age < 0.0:
		return false
	var age_start: float = float(layer.get("age_start", -1.0))
	var age_end: float = float(layer.get("age_end", -1.0))
	if age_start < 0.0 and age_end < 0.0:
		return false
	if age_start >= 0.0 and render_age < age_start:
		return true
	if age_end >= 0.0 and age_end < 60.0 and render_age >= age_end:
		return true
	return false


func _reset_visuals() -> void:
	_active_sprites.clear()
	_active_behind_flags.clear()
	_source_sprites.clear()
	_rest_poses.clear()
	_live_poses.clear()
	has_behind_slots = false
	_no_flip = false
	for sp: Sprite2D in _layer_pool:
		if not is_instance_valid(sp):
			continue
		sp.visible = false
		sp.texture = null
		sp.offset = Vector2.ZERO
		sp.position = Vector2.ZERO
		sp.rotation = 0.0
		sp.flip_h = false
		sp.modulate = Color.WHITE
		sp.scale = Vector2.ONE
		sp.material = null
		sp.z_index = 0
	if _fallback_sprite != null and is_instance_valid(_fallback_sprite):
		_fallback_sprite.visible = false
		_fallback_sprite.texture = null
		_fallback_sprite.offset = Vector2.ZERO
		_fallback_sprite.position = Vector2.ZERO
		_fallback_sprite.rotation = 0.0
		_fallback_sprite.flip_h = false
		_fallback_sprite.modulate = Color.WHITE
		_fallback_sprite.scale = Vector2.ONE
		_fallback_sprite.material = null


func _trim_layer_pool(active_count: int) -> void:
	var max_keep: int = 1 if active_count <= 0 else maxi(active_count * 2, 8)
	while _layer_pool.size() > max_keep:
		var sp: Sprite2D = _layer_pool.pop_back()
		if is_instance_valid(sp):
			sp.queue_free()


func _acquire_layer_sprite(index: int) -> Sprite2D:
	while _layer_pool.size() <= index:
		var sp: Sprite2D = Sprite2D.new()
		sp.name = "Layer_%d" % _layer_pool.size()
		add_child(sp)
		_layer_pool.append(sp)
	return _layer_pool[index]
