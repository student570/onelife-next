@tool
class_name LayeredObjectSlots
extends RefCounted
## Contained-slot layout, child z-ordering, fallback sprite, pose reset, and age-bracket helpers for LayeredObjectView.

const BASE_TILE_SIZE: float = 48.0
const LAYER_SCALE: float = 48.0 / 128.0


static func build_contained_items(
	owner: Node2D,
	owner_object_id: int,
	contained_ids: Array[int],
	loader: AssetBundleLoader,
	container_node_name: String,
	contained_sub_ids: Array,
	slot_views: Array[Node2D],
	slot_rest_poses: Array[Dictionary],
) -> Node2D:
	if contained_ids.is_empty() or loader == null:
		return null
	var has_any: bool = false
	for cid_check: int in contained_ids:
		if cid_check > 0:
			has_any = true
			break
	if not has_any:
		return null
	var odef: Dictionary = loader.resolve_object(owner_object_id) if owner_object_id > 0 else {}
	var slots_v: Variant = odef.get("slots", [])
	var odef_slots: Array = slots_v if slots_v is Array else []

	var cont_root: Node2D = Node2D.new()
	cont_root.name = container_node_name
	cont_root.z_index = 0
	owner.add_child(cont_root)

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
				var soid: int = HudStatsBinder.safe_int_val(sv, 0)
				sub_ids.append(soid if soid > 0 else 0)
				if soid > 0:
					has_sub = true
			if has_sub:
				cv.set_contained_items(sub_ids, loader, "SubContained")
		slot_views.append(cv)
		slot_rest_poses.append({
			"position": rest_pos,
			"rotation": rest_rot,
			"scale": rest_scale,
			"parent_layer": parent_layer,
			"slot_index": ci,
		})
	return cont_root


static func reorder_children_for_slots(
	owner: Node2D,
	contained_root: Node2D,
	has_behind_slots: bool,
	active_sprites: Array[Sprite2D],
	active_behind_flags: Array[bool],
	contact_shadow: Node2D = null,
	source_sprites: Array[Sprite2D] = [],
	overlay_rules: Array[Dictionary] = [],
) -> void:
	var cursor: int = 0
	if contact_shadow != null and is_instance_valid(contact_shadow) and contact_shadow.get_parent() == owner:
		owner.move_child(contact_shadow, 0)
		cursor = 1
	if not overlay_rules.is_empty():
		var cursor_ov: int = cursor
		var src_count: int = source_sprites.size()
		for raw_idx: int in range(src_count):
			for rule: Dictionary in overlay_rules:
				if str(rule.get("mode", "")) == "before" and int(rule.get("raw_idx", -1)) == raw_idx:
					var ov_b: Node = rule.get("node", null)
					if ov_b != null and is_instance_valid(ov_b) and ov_b.get_parent() == owner:
						owner.move_child(ov_b, cursor_ov)
						cursor_ov += 1
			var sp_raw: Sprite2D = source_sprites[raw_idx]
			if sp_raw != null and is_instance_valid(sp_raw) and sp_raw.get_parent() == owner:
				owner.move_child(sp_raw, cursor_ov)
				cursor_ov += 1
			for rule_a: Dictionary in overlay_rules:
				if str(rule_a.get("mode", "")) == "after" and int(rule_a.get("raw_idx", -1)) == raw_idx:
					var ov_a: Node = rule_a.get("node", null)
					if ov_a != null and is_instance_valid(ov_a) and ov_a.get_parent() == owner:
						owner.move_child(ov_a, cursor_ov)
						cursor_ov += 1
		for rule_e: Dictionary in overlay_rules:
			var mode_e: String = str(rule_e.get("mode", "end"))
			var ridx_e: int = int(rule_e.get("raw_idx", -1))
			if mode_e == "end" or ridx_e < 0 or ridx_e >= src_count:
				var ov_e: Node = rule_e.get("node", null)
				if ov_e != null and is_instance_valid(ov_e) and ov_e.get_parent() == owner:
					owner.move_child(ov_e, cursor_ov)
					cursor_ov += 1
		if contained_root != null and is_instance_valid(contained_root) and contained_root.get_parent() == owner:
			owner.move_child(contained_root, cursor_ov)
		return
	if contained_root == null or not is_instance_valid(contained_root):
		return
	if has_behind_slots:
		for i: int in range(active_sprites.size()):
			if i < active_behind_flags.size() and active_behind_flags[i]:
				var sp_b: Sprite2D = active_sprites[i]
				if is_instance_valid(sp_b) and sp_b.get_parent() == owner:
					owner.move_child(sp_b, cursor)
					cursor += 1
		owner.move_child(contained_root, cursor)
		cursor += 1
		for i: int in range(active_sprites.size()):
			if i >= active_behind_flags.size() or not active_behind_flags[i]:
				var sp_f: Sprite2D = active_sprites[i]
				if is_instance_valid(sp_f) and sp_f.get_parent() == owner:
					owner.move_child(sp_f, cursor)
					cursor += 1
	else:
		for sp_all: Sprite2D in active_sprites:
			if is_instance_valid(sp_all) and sp_all.get_parent() == owner:
				owner.move_child(sp_all, cursor)
				cursor += 1
		owner.move_child(contained_root, cursor)


static func apply_fallback_sprite(
	owner: Node2D,
	fallback_sprite: Sprite2D,
	oid: int,
	loader: AssetBundleLoader,
) -> Sprite2D:
	var fb_tex: Texture2D = loader.get_object_texture(oid)
	if fb_tex == null:
		return fallback_sprite
	var sp: Sprite2D = fallback_sprite
	if sp == null:
		sp = Sprite2D.new()
		sp.name = "Fallback"
		sp.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		owner.add_child(sp)
	sp.texture = fb_tex
	sp.position = Vector2.ZERO
	sp.offset = Vector2.ZERO
	sp.rotation = 0.0
	sp.flip_h = false
	sp.modulate = Color.WHITE
	var fb_sz: Vector2 = fb_tex.get_size()
	if fb_sz.x > 0.0 and fb_sz.y > 0.0:
		var fit_scale: float = BASE_TILE_SIZE / maxf(fb_sz.x, fb_sz.y)
		sp.scale = Vector2(fit_scale, fit_scale)
	else:
		sp.scale = Vector2.ONE
	sp.material = null
	sp.z_index = 0
	sp.visible = true
	return sp


static func reset_sprite_pool(layer_pool: Array[Sprite2D], fallback_sprite: Sprite2D) -> void:
	for sp: Sprite2D in layer_pool:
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
	if fallback_sprite != null and is_instance_valid(fallback_sprite):
		fallback_sprite.visible = false
		fallback_sprite.texture = null
		fallback_sprite.offset = Vector2.ZERO
		fallback_sprite.position = Vector2.ZERO
		fallback_sprite.rotation = 0.0
		fallback_sprite.flip_h = false
		fallback_sprite.modulate = Color.WHITE
		fallback_sprite.scale = Vector2.ONE
		fallback_sprite.material = null


static func reset_slot_views_to_rest(slot_views: Array[Node2D], slot_rest_poses: Array[Dictionary]) -> void:
	for si: int in range(slot_views.size()):
		var sv: Node2D = slot_views[si]
		if sv == null or not is_instance_valid(sv):
			continue
		if si < slot_rest_poses.size() and not slot_rest_poses[si].is_empty():
			var srest: Dictionary = slot_rest_poses[si]
			sv.position = srest.get("position", Vector2.ZERO)
			sv.rotation = float(srest.get("rotation", 0.0))
			sv.scale = srest.get("scale", Vector2(0.75, 0.75))
			sv.modulate = Color.WHITE


static func update_age_bracket(layer: Dictionary, render_age: float, cur_min: float, cur_max: float) -> Vector2:
	var lo: float = cur_min
	var hi: float = cur_max
	var age_start: float = float(layer.get("age_start", -1.0))
	var age_end: float = float(layer.get("age_end", -1.0))
	if age_start >= 0.0:
		if age_start <= render_age:
			lo = maxf(lo, age_start)
		else:
			hi = minf(hi, age_start)
	if age_end >= 0.0 and age_end < 60.0:
		if age_end <= render_age:
			lo = maxf(lo, age_end)
		else:
			hi = minf(hi, age_end)
	return Vector2(lo, hi)


static func is_age_filtered(layer: Dictionary, render_age: float) -> bool:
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
