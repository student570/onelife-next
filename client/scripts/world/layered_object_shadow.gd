@tool
class_name LayeredObjectShadow
extends RefCounted
## Dual-layer procedural ground contact shadow (ContactAO + SoftShadow) for LayeredObjectView.
## Uses a single shared radial-feathered ImageTexture with CanvasItemMaterial.BLEND_MODE_MUL.
## Under Godot 4 BLEND_MODE_MUL (GL_DST_COLOR, GL_ZERO), RGB=(1,1,1) at edges guarantees 100%
## transparent borders with zero dark box, while center darkness stacks naturally across biomes.

const SHADOW_NODE_NAME: String = "ContactShadow"
const AO_NODE_NAME: String = "ContactAO"
const SOFT_NODE_NAME: String = "SoftShadow"

const SHADOW_TEX_WIDTH: int = 128
const SHADOW_TEX_HEIGHT: int = 64

const AO_OPACITY: float = 0.38
const SOFT_OPACITY: float = 0.19
## Per-pass center darkening baked into RGB (1.0 - 0.21 = 0.79):
## SoftShadow alone darkens by ~21% (16%-22%); ContactAO + SoftShadow overlap darkens by
## 1 - 0.79^2 = ~37.6% (35%-42%) under Godot 4 BLEND_MODE_MUL (src.rgb * dst.rgb).
const TEX_CENTER_DARKNESS: float = 0.21

const MIN_AO_WIDTH: float = 10.0
const MAX_AO_WIDTH: float = 56.0
const MIN_AO_HEIGHT: float = 4.5
const MAX_AO_HEIGHT: float = 20.0
const MIN_SOFT_WIDTH: float = 14.0
const MAX_SOFT_WIDTH: float = 74.0
const MIN_SOFT_HEIGHT: float = 6.0
const MAX_SOFT_HEIGHT: float = 26.0

const FLAT_EXACT_NAMES: Array[String] = [
	"floor", "road", "rug", "carpet", "tile", "paving", "path",
	"地板", "道路", "地毯", "地砖", "路面",
]
const FLAT_SUFFIX_NAMES: Array[String] = [
	" floor", " road", " rug", " carpet", " tile", " paving",
	"地板", "道路", "地毯", "地砖", "路面",
]

static var _shadow_tex: ImageTexture = null


static func get_shadow_texture() -> ImageTexture:
	if _shadow_tex != null:
		return _shadow_tex
	var img: Image = Image.create(SHADOW_TEX_WIDTH, SHADOW_TEX_HEIGHT, false, Image.FORMAT_RGBA8)
	var half_w: float = float(SHADOW_TEX_WIDTH) * 0.5
	var half_h: float = float(SHADOW_TEX_HEIGHT) * 0.5
	var inv_rx: float = 1.0 / (half_w - 1.5)
	var inv_ry: float = 1.0 / (half_h - 1.5)
	for py: int in range(SHADOW_TEX_HEIGHT):
		var ny: float = (float(py) + 0.5 - half_h) * inv_ry
		var ny2: float = ny * ny
		for px: int in range(SHADOW_TEX_WIDTH):
			var nx: float = (float(px) + 0.5 - half_w) * inv_rx
			var dist: float = sqrt(nx * nx + ny2)
			if dist >= 1.0:
				img.set_pixel(px, py, Color(1.0, 1.0, 1.0, 1.0))
			else:
				var t: float = 1.0 - dist
				var falloff: float = t * t * (3.0 - 2.0 * t)
				var v: float = 1.0 - TEX_CENTER_DARKNESS * falloff
				img.set_pixel(px, py, Color(v, v, v, 1.0))
	_shadow_tex = ImageTexture.create_from_image(img)
	return _shadow_tex


static func clear_shared_resources() -> void:
	_shadow_tex = null


static func is_ground_flat_object(obj_def: Dictionary, obj_tags: Dictionary) -> bool:
	if bool(obj_tags.get("floor", obj_def.get("floor", false))):
		return true
	if bool(obj_tags.get("floor_hugging", obj_def.get("floor_hugging", false))):
		return true
	if bool(obj_tags.get("is_road", obj_def.get("is_road", false))):
		return true
	if int(obj_tags.get("road_parent_id", obj_def.get("road_parent_id", -1))) >= 0:
		return true
	var raw_name: String = str(obj_tags.get("base_name", obj_def.get("base_name", ""))).strip_edges().to_lower()
	if raw_name == "":
		raw_name = str(obj_tags.get("raw_description", obj_def.get("raw_description", ""))).strip_edges().to_lower()
		var hash_idx: int = raw_name.find("#")
		if hash_idx >= 0:
			raw_name = raw_name.substr(0, hash_idx).strip_edges()
	if raw_name != "":
		for exact: String in FLAT_EXACT_NAMES:
			if raw_name == exact:
				return true
		for suffix: String in FLAT_SUFFIX_NAMES:
			if raw_name.ends_with(suffix):
				return true
	return false


static func should_show_shadow(
	obj_def: Dictionary,
	obj_tags: Dictionary,
	active_sprites: Array[Sprite2D],
	is_worn: bool,
	is_held: bool,
	is_contained: bool,
	suppressed: bool,
	has_mul_layer: bool,
	mul_mat: CanvasItemMaterial,
) -> bool:
	if is_worn or is_held or is_contained or suppressed:
		return false
	if active_sprites.is_empty() or has_mul_layer:
		return false
	if is_ground_flat_object(obj_def, obj_tags):
		return false
	for sp: Sprite2D in active_sprites:
		if sp != null and is_instance_valid(sp) and sp.visible and sp.material == mul_mat:
			return false
	return true


static func estimate_footprint(active_sprites: Array[Sprite2D], mul_mat: CanvasItemMaterial) -> Dictionary:
	var boxes: Array[Dictionary] = []
	var g_min_x: float = INF
	var g_max_x: float = -INF
	var g_min_y: float = INF
	var g_max_y: float = -INF

	for sp: Sprite2D in active_sprites:
		if sp == null or not is_instance_valid(sp) or not sp.visible:
			continue
		if sp.material == mul_mat or sp.texture == null:
			continue
		var tex_sz: Vector2 = sp.texture.get_size()
		if tex_sz.x <= 0.0 or tex_sz.y <= 0.0:
			continue
		var sx: float = absf(sp.scale.x)
		var sy: float = absf(sp.scale.y)
		if sx <= 0.0001 or sy <= 0.0001:
			continue
		var half_sz: Vector2 = tex_sz * 0.5
		var off: Vector2 = sp.offset if sp.centered else (sp.offset + half_sz)
		var min_x: float = 0.0
		var max_x: float = 0.0
		var min_y: float = 0.0
		var max_y: float = 0.0
		if absf(sp.rotation) <= 0.0001:
			var cx: float = sp.position.x + off.x * sx
			var cy: float = sp.position.y + off.y * sy
			var hw: float = half_sz.x * sx
			var hh: float = half_sz.y * sy
			min_x = cx - hw
			max_x = cx + hw
			min_y = cy - hh
			max_y = cy + hh
		else:
			var c0: Vector2 = Vector2((off.x - half_sz.x) * sx, (off.y - half_sz.y) * sy).rotated(sp.rotation) + sp.position
			var c1: Vector2 = Vector2((off.x + half_sz.x) * sx, (off.y - half_sz.y) * sy).rotated(sp.rotation) + sp.position
			var c2: Vector2 = Vector2((off.x + half_sz.x) * sx, (off.y + half_sz.y) * sy).rotated(sp.rotation) + sp.position
			var c3: Vector2 = Vector2((off.x - half_sz.x) * sx, (off.y + half_sz.y) * sy).rotated(sp.rotation) + sp.position
			min_x = minf(minf(c0.x, c1.x), minf(c2.x, c3.x))
			max_x = maxf(maxf(c0.x, c1.x), maxf(c2.x, c3.x))
			min_y = minf(minf(c0.y, c1.y), minf(c2.y, c3.y))
			max_y = maxf(maxf(c0.y, c1.y), maxf(c2.y, c3.y))
		boxes.append({"min_x": min_x, "max_x": max_x, "min_y": min_y, "max_y": max_y})
		g_min_x = minf(g_min_x, min_x)
		g_max_x = maxf(g_max_x, max_x)
		g_min_y = minf(g_min_y, min_y)
		g_max_y = maxf(g_max_y, max_y)

	if boxes.is_empty():
		return {"valid": false}

	var total_h: float = maxf(1.0, g_max_y - g_min_y)
	var band_top: float = g_max_y - maxf(10.0, total_h * 0.25)
	var base_min_x: float = INF
	var base_max_x: float = -INF
	for b: Dictionary in boxes:
		if float(b["max_y"]) >= band_top:
			base_min_x = minf(base_min_x, float(b["min_x"]))
			base_max_x = maxf(base_max_x, float(b["max_x"]))
	if base_min_x > base_max_x:
		base_min_x = g_min_x
		base_max_x = g_max_x

	var base_span: float = maxf(0.0, base_max_x - base_min_x)
	var full_span: float = maxf(0.0, g_max_x - g_min_x)
	var center_x: float = clampf((base_min_x + base_max_x) * 0.5, -24.0, 24.0)
	var ground_y: float = clampf(g_max_y - minf(total_h * 0.08, 4.0), -8.0, 26.0)

	var ao_w: float = clampf(base_span * 0.72, MIN_AO_WIDTH, MAX_AO_WIDTH)
	var ao_h: float = clampf(ao_w * 0.34, MIN_AO_HEIGHT, MAX_AO_HEIGHT)
	var soft_w: float = clampf(maxf(ao_w * 1.32, minf(full_span * 0.62, MAX_SOFT_WIDTH)), MIN_SOFT_WIDTH, MAX_SOFT_WIDTH)
	var soft_h: float = clampf(soft_w * 0.38, MIN_SOFT_HEIGHT, MAX_SOFT_HEIGHT)
	var soft_off: Vector2 = Vector2(clampf(soft_w * 0.12, 2.0, 7.0), clampf(soft_h * 0.14, 1.2, 4.0))

	return {
		"valid": true,
		"center_x": center_x,
		"ground_y": ground_y,
		"ao_size": Vector2(ao_w, ao_h),
		"soft_size": Vector2(soft_w, soft_h),
		"soft_offset": soft_off,
	}


static func sync_shadow(
	owner: Node2D,
	shadow_root: Node2D,
	obj_def: Dictionary,
	obj_tags: Dictionary,
	active_sprites: Array[Sprite2D],
	is_worn: bool,
	is_held: bool,
	is_contained: bool,
	suppressed: bool,
	has_mul_layer: bool,
	parent_flipped: bool,
	mul_mat: CanvasItemMaterial,
) -> Node2D:
	if not should_show_shadow(
		obj_def, obj_tags, active_sprites, is_worn, is_held, is_contained, suppressed, has_mul_layer, mul_mat
	):
		hide_and_reset(shadow_root)
		return shadow_root

	var fp: Dictionary = estimate_footprint(active_sprites, mul_mat)
	if not bool(fp.get("valid", false)):
		hide_and_reset(shadow_root)
		return shadow_root

	var root_node: Node2D = _ensure_shadow_nodes(owner, shadow_root)
	var soft_sp: Sprite2D = root_node.get_node(SOFT_NODE_NAME) as Sprite2D
	var ao_sp: Sprite2D = root_node.get_node(AO_NODE_NAME) as Sprite2D
	var tex: ImageTexture = get_shadow_texture()
	var inv_tex_w: float = 1.0 / float(SHADOW_TEX_WIDTH)
	var inv_tex_h: float = 1.0 / float(SHADOW_TEX_HEIGHT)

	var ao_size: Vector2 = fp["ao_size"]
	var soft_size: Vector2 = fp["soft_size"]
	var soft_offset: Vector2 = fp["soft_offset"]

	root_node.z_index = -2
	root_node.position = Vector2(float(fp["center_x"]), float(fp["ground_y"]))
	root_node.scale = Vector2(-1.0 if parent_flipped else 1.0, 1.0)
	root_node.visible = true
	if root_node.get_parent() == owner:
		owner.move_child(root_node, 0)

	soft_sp.texture = tex
	soft_sp.material = mul_mat
	soft_sp.position = soft_offset
	soft_sp.scale = Vector2(soft_size.x * inv_tex_w, soft_size.y * inv_tex_h)
	soft_sp.modulate = Color(1.0, 1.0, 1.0, SOFT_OPACITY)
	soft_sp.visible = true

	ao_sp.texture = tex
	ao_sp.material = mul_mat
	ao_sp.position = Vector2.ZERO
	ao_sp.scale = Vector2(ao_size.x * inv_tex_w, ao_size.y * inv_tex_h)
	ao_sp.modulate = Color(1.0, 1.0, 1.0, AO_OPACITY)
	ao_sp.visible = true

	return root_node


static func sync_facing_flip(shadow_root: Node2D, parent_flipped: bool) -> void:
	if shadow_root == null or not is_instance_valid(shadow_root):
		return
	shadow_root.scale = Vector2(-1.0 if parent_flipped else 1.0, 1.0)


static func hide_and_reset(shadow_root: Node2D) -> void:
	if shadow_root == null or not is_instance_valid(shadow_root):
		return
	shadow_root.visible = false
	shadow_root.position = Vector2.ZERO
	shadow_root.scale = Vector2.ONE
	var soft_sp: Sprite2D = shadow_root.get_node_or_null(SOFT_NODE_NAME) as Sprite2D
	if soft_sp != null and is_instance_valid(soft_sp):
		soft_sp.visible = false
		soft_sp.texture = null
		soft_sp.material = null
		soft_sp.position = Vector2.ZERO
		soft_sp.scale = Vector2.ONE
	var ao_sp: Sprite2D = shadow_root.get_node_or_null(AO_NODE_NAME) as Sprite2D
	if ao_sp != null and is_instance_valid(ao_sp):
		ao_sp.visible = false
		ao_sp.texture = null
		ao_sp.material = null
		ao_sp.position = Vector2.ZERO
		ao_sp.scale = Vector2.ONE


static func _ensure_shadow_nodes(owner: Node2D, existing: Node2D) -> Node2D:
	if existing != null and is_instance_valid(existing):
		if existing.get_parent() != owner:
			if existing.get_parent() != null:
				existing.get_parent().remove_child(existing)
			owner.add_child(existing)
		return existing
	var root_node: Node2D = Node2D.new()
	root_node.name = SHADOW_NODE_NAME
	root_node.z_index = -2

	var soft_sp: Sprite2D = Sprite2D.new()
	soft_sp.name = SOFT_NODE_NAME
	soft_sp.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR
	root_node.add_child(soft_sp)

	var ao_sp: Sprite2D = Sprite2D.new()
	ao_sp.name = AO_NODE_NAME
	ao_sp.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR
	root_node.add_child(ao_sp)

	owner.add_child(root_node)
	owner.move_child(root_node, 0)
	return root_node
