@tool
class_name LayeredObjectView
extends Node2D
## Static multi-layer object renderer consuming AssetBundleLoader.resolve_object() + get_sprite_texture().
## Preserves 1:1 source layer indices (including hidden bone rest poses) for Phase 3B-2 animation tracks.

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
var _inherit_parent_flip: bool = false
var _facing_flipped: bool = false
var _applied_effective_flip: bool = false
var _facing_dirty: bool = true
var facing_sync_count: int = 0
var _contact_shadow: Node2D = null
var _suppress_contact_shadow: bool = false
var _overlay_rules: Array[Dictionary] = []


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
	LayeredObjectShadow.clear_shared_resources()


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
	var has_mul_layer: bool = false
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
			var base_pos: Vector2 = Vector2(float(layer.get("x", 0.0)), -float(layer.get("y", 0.0))) * LAYER_SCALE
			var base_rot: float = float(layer.get("rot", 0.0)) * TAU
			var base_mod: Color = Color(
				float(layer.get("r", 1.0)), float(layer.get("g", 1.0)), float(layer.get("b", 1.0)), 1.0
			)
			var is_flipped: bool = bool(layer.get("h_flip", false))
			_rest_poses[raw_idx] = {
				"position": base_pos,
				"rotation": base_rot,
				"modulate": base_mod,
				"scale": Vector2(eff_scale, eff_scale),
				"parent": int(layer.get("parent", -1)),
				"h_flip": is_flipped,
				"no_flip": bool(smeta.get("no_flip", false)),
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
			if is_behind_slot:
				any_behind = true

			sp.texture = tex
			sp.position = base_pos
			sp.offset = Vector2(anchor_x if is_flipped else -anchor_x, -anchor_y) * sprite_scale
			sp.rotation = base_rot
			sp.flip_h = is_flipped
			sp.modulate = base_mod
			sp.scale = Vector2(eff_scale, eff_scale)
			sp.z_index = -1 if bool(layer.get("behind_player", false)) else 0
			if bool(layer.get("additive_blend", false)):
				sp.material = _get_add_material()
			elif bool(smeta.get("multiplicative_blend", false)):
				sp.material = _get_mul_material()
				has_mul_layer = true
			else:
				sp.material = null
			sp.visible = true

			_source_sprites[raw_idx] = sp
			_active_sprites.append(sp)
			_active_behind_flags.append(is_behind_slot)

	has_behind_slots = any_behind
	_trim_layer_pool(pool_idx)
	_facing_dirty = true
	set_facing_flipped(_facing_flipped)
	_contact_shadow = LayeredObjectShadow.sync_shadow(self, _contact_shadow, obj_def, obj_tags, _active_sprites, is_worn, is_held, is_contained, _suppress_contact_shadow, has_mul_layer, _applied_effective_flip, _get_mul_material())
	_reorder_children_for_slots()
	if _active_sprites.is_empty():
		_fallback_sprite = LayeredObjectSlots.apply_fallback_sprite(self, _fallback_sprite, oid, loader)


func set_contained_items(
	contained_ids: Array[int],
	loader: AssetBundleLoader,
	container_node_name: String = "Contained",
	contained_sub_ids: Array = [],
) -> void:
	clear_contained_items(container_node_name)
	_contained_root = LayeredObjectSlots.build_contained_items(
		self, object_id, contained_ids, loader, container_node_name, contained_sub_ids, _slot_views, _slot_rest_poses
	)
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


func set_interleaved_overlays(rules: Array[Dictionary]) -> void:
	_overlay_rules = rules
	_reorder_children_for_slots()


func set_inherit_parent_flip(enabled: bool) -> void:
	if _inherit_parent_flip == enabled:
		return
	_inherit_parent_flip = enabled
	_facing_dirty = true
	set_facing_flipped(_facing_flipped)


func _reorder_children_for_slots() -> void:
	LayeredObjectSlots.reorder_children_for_slots(
		self, _contained_root, has_behind_slots, _active_sprites, _active_behind_flags, _contact_shadow, _source_sprites, _overlay_rules
	)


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
	var effective_flip: bool = flipped and not _no_flip
	var want_neg_scale: bool = effective_flip and not _inherit_parent_flip
	if not _facing_dirty and flipped == _facing_flipped and effective_flip == _applied_effective_flip:
		if (want_neg_scale and scale.x < 0.0) or (not want_neg_scale and scale.x > 0.0):
			return
	_facing_flipped = flipped
	_applied_effective_flip = effective_flip
	_facing_dirty = false
	facing_sync_count += 1
	var mag: float = absf(scale.x)
	if mag <= 0.0001:
		mag = 1.0
	scale.x = -mag if want_neg_scale else mag
	_sync_no_flip_layers(effective_flip)
	LayeredObjectShadow.sync_facing_flip(_contact_shadow, effective_flip)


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
	var pose_v: Variant = _rest_poses.get(raw_index, null)
	if pose_v is Dictionary:
		return pose_v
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
	_live_poses[raw_index] = {"position": pos, "rotation": rot, "fade": fade}


func get_layer_live_pose(raw_index: int) -> Dictionary:
	var pose_v: Variant = _live_poses.get(raw_index, null)
	if pose_v is Dictionary:
		return pose_v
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
	LayeredObjectSlots.reset_slot_views_to_rest(_slot_views, _slot_rest_poses)


func _update_age_bracket(layer: Dictionary, render_age: float) -> void:
	var bracket: Vector2 = LayeredObjectSlots.update_age_bracket(layer, render_age, _age_bracket_min, _age_bracket_max)
	_age_bracket_min = bracket.x
	_age_bracket_max = bracket.y


func _is_age_filtered(layer: Dictionary, render_age: float) -> bool:
	return LayeredObjectSlots.is_age_filtered(layer, render_age)


func set_contact_shadow_suppressed(suppressed: bool) -> void:
	if suppressed == _suppress_contact_shadow:
		return
	_suppress_contact_shadow = suppressed
	if suppressed:
		LayeredObjectShadow.hide_and_reset(_contact_shadow)
	elif object_id > 0 and _last_loader != null:
		set_object(object_id, _last_loader, true, _last_age, _last_is_worn, _last_is_held, _last_is_contained)

func _reset_visuals() -> void:
	_active_sprites.clear()
	_active_behind_flags.clear()
	_source_sprites.clear()
	_rest_poses.clear()
	_live_poses.clear()
	has_behind_slots = false
	_no_flip = false
	_facing_dirty = true
	LayeredObjectSlots.reset_sprite_pool(_layer_pool, _fallback_sprite)
	LayeredObjectShadow.hide_and_reset(_contact_shadow)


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
		sp.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		add_child(sp)
		_layer_pool.append(sp)
	return _layer_pool[index]
