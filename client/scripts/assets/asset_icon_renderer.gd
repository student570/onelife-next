@tool
class_name AssetIconRenderer
extends RefCounted
## Multi-layer object icon collector, compositor, and LRU icon cache helper for AssetBundleLoader.

static var _placeholder_icon: Texture2D = null


static func get_placeholder_icon() -> Texture2D:
	if _placeholder_icon != null:
		return _placeholder_icon
	var img: Image = Image.create(28, 28, false, Image.FORMAT_RGBA8)
	img.fill(Color(0.35, 0.30, 0.24, 0.22))
	_placeholder_icon = ImageTexture.create_from_image(img)
	return _placeholder_icon


static func get_cached_object_icon(
	icon_cache: Dictionary,
	object_id: int,
	size: int,
	icon_base_size: int,
) -> Texture2D:
	if object_id <= 0:
		return null
	var icon_size: int = maxi(icon_base_size, size)
	var cache_key: String = "%d:%d" % [object_id, icon_size]
	if icon_cache.has(cache_key):
		var cached: Variant = icon_cache[cache_key]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex
	return null


static func store_icon_cache(icon_cache: Dictionary, max_entries: int, cache_key: String, tex: Texture2D) -> void:
	if icon_cache.has(cache_key):
		var _erased_existing: bool = icon_cache.erase(cache_key)
	elif icon_cache.size() >= max_entries:
		var keys: Array = icon_cache.keys()
		if not keys.is_empty():
			var _erased: bool = icon_cache.erase(keys[0])
	icon_cache[cache_key] = tex


static func collect_icon_layers(
	loader: AssetBundleLoader,
	layers: Array,
	allow_multiplicative: bool,
	target_size: int = 36,
) -> Dictionary:
	var prepared: Array[Dictionary] = []
	var has_est: bool = false
	var est_min_x: float = 0.0
	var est_min_y: float = 0.0
	var est_max_x: float = 0.0
	var est_max_y: float = 0.0

	for layer_v: Variant in layers:
		var layer: Dictionary = AssetCatalogParser.to_dict(layer_v)
		if bool(layer.get("skip_drawing", false)):
			continue
		if int(layer.get("invis_worn", 0)) == 2:
			continue
		if int(layer.get("invis_contained", 0)) == 2:
			continue
		if AssetIconImageOps.is_icon_layer_age_filtered(layer, 20.0):
			continue
		var sid: int = int(layer.get("sprite_id", 0))
		var smeta: Dictionary = loader.get_sprite_meta(sid)
		if not allow_multiplicative:
			if bool(layer.get("multiplicative_blend", false)) or bool(smeta.get("multiplicative_blend", false)):
				continue
		var tex: Texture2D = loader.get_sprite_texture(sid)
		if tex == null:
			continue
		var raw_img: Image = tex.get_image()
		if raw_img == null or raw_img.is_empty():
			continue
		var img: Image = null
		var raw_w: int = raw_img.get_width()
		var raw_h: int = raw_img.get_height()
		var used: Rect2i = Rect2i()
		if not raw_img.is_compressed() and raw_img.get_format() == Image.FORMAT_RGBA8:
			used = raw_img.get_used_rect()
			if used.size.x <= 0 or used.size.y <= 0:
				continue
			img = raw_img.get_region(used)
			if img.has_mipmaps():
				img.clear_mipmaps()
		else:
			var dup_v: Variant = raw_img.duplicate()
			if not (dup_v is Image):
				continue
			img = dup_v
			if img.is_compressed():
				var _dec_err: Error = img.decompress()
			if img.has_mipmaps():
				img.clear_mipmaps()
			if img.get_format() != Image.FORMAT_RGBA8:
				img.convert(Image.FORMAT_RGBA8)
			used = img.get_used_rect()
			if used.size.x <= 0 or used.size.y <= 0:
				continue
			if used.position.x != 0 or used.position.y != 0 or used.size.x != raw_w or used.size.y != raw_h:
				img = img.get_region(used)
		var sprite_scale: float = loader.get_sprite_scale(sid)
		var inv_scale: float = (1.0 / sprite_scale) if (sprite_scale > 0.0 and absf(sprite_scale - 1.0) > 0.01) else 1.0
		var lw0: float = float(used.size.x) * inv_scale
		var lh0: float = float(used.size.y) * inv_scale
		var crop_dx: float = ((float(used.position.x) + float(used.size.x) * 0.5) - float(raw_w) * 0.5) * inv_scale
		var crop_dy: float = ((float(used.position.y) + float(used.size.y) * 0.5) - float(raw_h) * 0.5) * inv_scale
		var h_flip: bool = bool(layer.get("h_flip", false))
		var rot_rad: float = float(layer.get("rot", 0.0)) * TAU
		var lx: float = float(layer.get("x", 0.0))
		var ly: float = -float(layer.get("y", 0.0))
		var anchor_x: float = float(smeta.get("center_anchor_x", 0.0))
		var anchor_y: float = float(smeta.get("center_anchor_y", 0.0))
		var eff_crop_dx: float = -crop_dx if h_flip else crop_dx
		var total_off: Vector2 = Vector2((anchor_x if h_flip else -anchor_x) + eff_crop_dx, -anchor_y + crop_dy)
		if absf(rot_rad) > 0.001:
			total_off = total_off.rotated(rot_rad)
		var cx: float = lx + total_off.x
		var cy: float = ly + total_off.y
		var abs_c: float = absf(cos(rot_rad))
		var abs_s: float = absf(sin(rot_rad))
		var rw0: float = lw0 * abs_c + lh0 * abs_s
		var rh0: float = lw0 * abs_s + lh0 * abs_c
		var e_left: float = cx - rw0 * 0.5
		var e_top: float = cy - rh0 * 0.5
		var e_right: float = cx + rw0 * 0.5
		var e_bottom: float = cy + rh0 * 0.5
		if not has_est:
			est_min_x = e_left
			est_min_y = e_top
			est_max_x = e_right
			est_max_y = e_bottom
			has_est = true
		else:
			est_min_x = minf(est_min_x, e_left)
			est_min_y = minf(est_min_y, e_top)
			est_max_x = maxf(est_max_x, e_right)
			est_max_y = maxf(est_max_y, e_bottom)
		prepared.append({
			"img": img,
			"lw0": lw0,
			"lh0": lh0,
			"cx": cx,
			"cy": cy,
			"h_flip": h_flip,
			"rot_rad": rot_rad,
			"tint": AssetIconImageOps.extract_layer_color(layer),
			"additive": bool(layer.get("additive_blend", false)),
		})

	if prepared.is_empty():
		return {"drawn_layers": [], "has_bounds": false, "min_x": 0, "min_y": 0, "max_x": 0, "max_y": 0}

	var work_cap: float = float(maxi(target_size * 2, 128))
	var obj_span: float = maxf(est_max_x - est_min_x, est_max_y - est_min_y)
	var pre_scale: float = (work_cap / obj_span) if obj_span > work_cap else 1.0

	var drawn_layers: Array[Dictionary] = []
	var has_bounds: bool = false
	var min_x: int = 0
	var min_y: int = 0
	var max_x: int = 0
	var max_y: int = 0

	for item: Dictionary in prepared:
		var img: Image = item["img"]
		var tw: int = maxi(1, roundi(float(item["lw0"]) * pre_scale))
		var th: int = maxi(1, roundi(float(item["lh0"]) * pre_scale))
		if tw != img.get_width() or th != img.get_height():
			img.resize(tw, th, Image.INTERPOLATE_BILINEAR)
		if bool(item["h_flip"]):
			img.flip_x()
		var rot_rad: float = float(item["rot_rad"])
		if absf(rot_rad) > 0.001:
			img = AssetIconImageOps.rotate_image(img, rot_rad)
		var tint: Color = item["tint"]
		AssetIconImageOps.tint_image_inplace(img, tint)

		var cx_s: float = float(item["cx"]) * pre_scale
		var cy_s: float = float(item["cy"]) * pre_scale
		var lw: int = img.get_width()
		var lh: int = img.get_height()
		var left: int = roundi(cx_s - float(lw) * 0.5)
		var top: int = roundi(cy_s - float(lh) * 0.5)
		var right: int = left + lw
		var bottom: int = top + lh
		if not has_bounds:
			min_x = left
			min_y = top
			max_x = right
			max_y = bottom
			has_bounds = true
		else:
			min_x = mini(min_x, left)
			min_y = mini(min_y, top)
			max_x = maxi(max_x, right)
			max_y = maxi(max_y, bottom)
		drawn_layers.append({
			"img": img,
			"left": left,
			"top": top,
			"w": lw,
			"h": lh,
			"additive": bool(item["additive"]),
		})

	return {
		"drawn_layers": drawn_layers,
		"has_bounds": has_bounds,
		"min_x": min_x,
		"min_y": min_y,
		"max_x": max_x,
		"max_y": max_y,
	}


static func get_object_icon(
	loader: AssetBundleLoader,
	icon_cache: Dictionary,
	object_id: int,
	size: int,
	icon_base_size: int,
	max_entries: int,
) -> Texture2D:
	var icon_size: int = maxi(icon_base_size, size)
	var cache_key: String = "%d:%d" % [object_id, icon_size]
	if icon_cache.has(cache_key):
		var cached: Variant = icon_cache[cache_key]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			var _erased_hit: bool = icon_cache.erase(cache_key)
			icon_cache[cache_key] = ctex
			return ctex

	var obj_def: Dictionary = loader.resolve_object(object_id)
	var collected: Dictionary = {}
	var drawn_layers: Array = []
	var has_bounds: bool = false

	if not obj_def.is_empty() and obj_def.has("layers"):
		var layers: Array = AssetCatalogParser.to_arr(obj_def["layers"])
		collected = collect_icon_layers(loader, layers, false, icon_size)
		drawn_layers = AssetCatalogParser.to_arr(collected.get("drawn_layers", []))
		has_bounds = bool(collected.get("has_bounds", false))
		if drawn_layers.is_empty() and not layers.is_empty():
			collected = collect_icon_layers(loader, layers, true, icon_size)
			drawn_layers = AssetCatalogParser.to_arr(collected.get("drawn_layers", []))
			has_bounds = bool(collected.get("has_bounds", false))

	if drawn_layers.is_empty() or not has_bounds:
		var fb_tex: Texture2D = loader.get_object_texture(object_id)
		if fb_tex != null:
			var fb_img: Image = fb_tex.get_image()
			if fb_img != null and not fb_img.is_empty():
				var scaled_fb: ImageTexture = AssetIconImageOps.crop_and_fit_icon_image(fb_img, icon_size)
				store_icon_cache(icon_cache, max_entries, cache_key, scaled_fb)
				return scaled_fb
		store_icon_cache(icon_cache, max_entries, cache_key, fb_tex)
		return fb_tex

	var min_x: int = int(collected.get("min_x", 0))
	var min_y: int = int(collected.get("min_y", 0))
	var max_x: int = int(collected.get("max_x", 0))
	var max_y: int = int(collected.get("max_y", 0))
	var bbox_w: int = clampi(max_x - min_x, 1, 2048)
	var bbox_h: int = clampi(max_y - min_y, 1, 2048)
	var comp: Image = Image.create(bbox_w, bbox_h, false, Image.FORMAT_RGBA8)
	for dl_v: Variant in drawn_layers:
		var dl: Dictionary = AssetCatalogParser.to_dict(dl_v)
		var l_img: Image = dl["img"]
		var lw2: int = int(dl["w"])
		var lh2: int = int(dl["h"])
		var dx: int = int(dl["left"]) - min_x
		var dy: int = int(dl["top"]) - min_y
		if bool(dl.get("additive", false)):
			AssetIconImageOps.blend_additive_rect(comp, l_img, dx, dy)
		else:
			comp.blend_rect(l_img, Rect2i(0, 0, lw2, lh2), Vector2i(dx, dy))

	var out_tex: ImageTexture = AssetIconImageOps.crop_and_fit_icon_image(comp, icon_size)
	store_icon_cache(icon_cache, max_entries, cache_key, out_tex)
	return out_tex
