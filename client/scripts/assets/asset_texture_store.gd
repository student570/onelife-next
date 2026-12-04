@tool
class_name AssetTextureStore
extends RefCounted
## Sprite, atlas page, ground, PNG, music path, fallback texture loading, and VRAM stats helpers for AssetBundleLoader.

const DEFAULT_GROUND_TILE_SPAN: float = 4.0
const MIN_TILED_GROUND_PX: float = 256.0

static var _manifest_span_cache: Dictionary = {}


static func clear_manifest_cache() -> void:
	_manifest_span_cache.clear()


static func create_mipmapped_image_texture(img: Image) -> ImageTexture:
	if img == null or img.is_empty():
		return null
	var w: int = img.get_width()
	var h: int = img.get_height()
	if not img.is_compressed() and (w > 1 or h > 1):
		var _mm_err: Error = img.generate_mipmaps()
	return ImageTexture.create_from_image(img)


static func _parse_tile_span_value(raw: Variant, out_per_biome: Dictionary) -> float:
	if raw is Dictionary:
		var raw_dict: Dictionary = raw
		for k: Variant in raw_dict.keys():
			var sv: float = float(raw_dict[k])
			if sv > 0.0:
				out_per_biome[str(k)] = sv
		return 0.0
	if raw is int or raw is float:
		var fv: float = float(raw)
		return fv if fv > 0.0 else 0.0
	return 0.0


static func _get_manifest_ground_spans(assets_root: String) -> Dictionary:
	if assets_root == "":
		return {}
	if _manifest_span_cache.has(assets_root):
		return AssetCatalogParser.to_dict(_manifest_span_cache[assets_root])
	var entry: Dictionary = {"default_span": 0.0, "per_biome": {}}
	var manifest_path: String = UpdateManager.resolve_asset_path("manifest.json", assets_root)
	if FileAccess.file_exists(manifest_path):
		var raw_text: String = FileAccess.get_file_as_string(manifest_path)
		if raw_text != "":
			var parsed: Variant = JSON.parse_string(raw_text)
			if parsed is Dictionary:
				var root: Dictionary = parsed
				var per_biome: Dictionary = {}
				var def_span: float = 0.0
				if root.has("tile_span"):
					def_span = _parse_tile_span_value(root["tile_span"], per_biome)
				elif root.has("ground_tile_span"):
					def_span = _parse_tile_span_value(root["ground_tile_span"], per_biome)
				if root.has("ground") and root["ground"] is Dictionary:
					var gdict: Dictionary = root["ground"]
					if gdict.has("tile_span"):
						var gspan: float = _parse_tile_span_value(gdict["tile_span"], per_biome)
						if gspan > 0.0:
							def_span = gspan
				entry["default_span"] = def_span
				entry["per_biome"] = per_biome
	_manifest_span_cache[assets_root] = entry
	return entry


static func get_manifest_ground_tile_span(loader: AssetBundleLoader, biome_id: int) -> float:
	if loader == null:
		return 0.0
	var raw_entry: Variant = null
	if loader.ground_textures.has(biome_id):
		raw_entry = loader.ground_textures[biome_id]
	else:
		var key_str: String = str(biome_id)
		if loader.ground_textures.has(key_str):
			raw_entry = loader.ground_textures[key_str]
	if raw_entry is Dictionary:
		var entry_dict: Dictionary = raw_entry
		var inline_span: float = float(entry_dict.get("tile_span", 0.0))
		if inline_span > 0.0:
			return inline_span
	var spans: Dictionary = _get_manifest_ground_spans(loader.get_assets_root())
	if not spans.is_empty():
		var per_biome: Dictionary = AssetCatalogParser.to_dict(spans.get("per_biome", {}))
		var bk: String = str(biome_id)
		if per_biome.has(bk):
			var bspan: float = float(per_biome[bk])
			if bspan > 0.0:
				return bspan
		var def_span: float = float(spans.get("default_span", 0.0))
		if def_span > 0.0:
			return def_span
	return 0.0


static func get_ground_tile_span(loader: AssetBundleLoader, biome_id: int, tex: Texture2D = null) -> float:
	var manifest_span: float = get_manifest_ground_tile_span(loader, biome_id)
	if manifest_span > 0.0:
		return manifest_span
	if tex != null:
		var sz: Vector2 = tex.get_size()
		return DEFAULT_GROUND_TILE_SPAN if sz.x >= MIN_TILED_GROUND_PX else 1.0
	return DEFAULT_GROUND_TILE_SPAN


static func estimate_texture_vram_bytes(tex: Texture2D, include_mipmaps: bool = true) -> int:
	if tex == null:
		return 0
	var sz: Vector2 = tex.get_size()
	var w: int = int(sz.x)
	var h: int = int(sz.y)
	if w <= 0 or h <= 0:
		return 0
	var base_bytes: int = w * h * 4
	if include_mipmaps and (w > 1 or h > 1):
		return int((base_bytes * 4) / 3)
	return base_bytes


static func get_vram_stats(loader: AssetBundleLoader) -> Dictionary:
	var atlas_loaded: int = 0
	var atlas_bytes: int = 0
	var ground_loaded: int = 0
	var ground_bytes: int = 0
	var atlas_total: int = 0
	var sprite_cached: int = 0
	if loader != null:
		atlas_total = loader.atlas_pages.size()
		sprite_cached = loader._sprite_cache.size()
		for tv: Variant in loader._atlas_page_cache.values():
			if tv is Texture2D:
				var atex: Texture2D = tv
				atlas_loaded += 1
				atlas_bytes += estimate_texture_vram_bytes(atex, true)
		for gv: Variant in loader._ground_cache.values():
			if gv is Texture2D:
				var gtex: Texture2D = gv
				ground_loaded += 1
				ground_bytes += estimate_texture_vram_bytes(gtex, true)
	return {
		"atlas_pages_total": atlas_total,
		"atlas_pages_loaded": atlas_loaded,
		"ground_textures_loaded": ground_loaded,
		"sprite_entries_cached": sprite_cached,
		"atlas_vram_bytes": atlas_bytes,
		"ground_vram_bytes": ground_bytes,
		"total_estimated_vram_bytes": atlas_bytes + ground_bytes,
	}


static func get_object_texture(loader: AssetBundleLoader, texture_cache: Dictionary, object_id: int) -> Texture2D:
	if texture_cache.has(object_id):
		var cached: Variant = texture_cache[object_id]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex
	var obj_def: Dictionary = loader.resolve_object(object_id)
	if not obj_def.is_empty() and obj_def.has("layers"):
		var layers: Array = AssetCatalogParser.to_arr(obj_def["layers"])
		for layer_v: Variant in layers:
			var layer: Dictionary = AssetCatalogParser.to_dict(layer_v)
			if bool(layer.get("skip_drawing", false)):
				continue
			var sid: int = int(layer.get("sprite_id", 0))
			var tex: Texture2D = loader._load_sprite_texture(sid)
			if tex != null:
				texture_cache[object_id] = tex
				return tex
	var fb: Texture2D = loader._get_fallback_texture(object_id)
	texture_cache[object_id] = fb
	return fb


static func get_ground_texture(loader: AssetBundleLoader, ground_cache: Dictionary, biome_id: int) -> Texture2D:
	if ground_cache.has(biome_id):
		var cached: Variant = ground_cache[biome_id]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex
	var raw_rel: Variant = null
	if loader.ground_textures.has(biome_id):
		raw_rel = loader.ground_textures[biome_id]
	else:
		var key_str: String = str(biome_id)
		if loader.ground_textures.has(key_str):
			raw_rel = loader.ground_textures[key_str]
	var rel: String = ""
	if raw_rel is Dictionary:
		var rel_dict: Dictionary = raw_rel
		rel = str(rel_dict.get("path", ""))
	elif raw_rel != null:
		rel = str(raw_rel)
	if rel != "":
		var loaded_tex: Texture2D = loader._load_png_texture(rel)
		if loaded_tex != null:
			ground_cache[biome_id] = loaded_tex
			return loaded_tex
	var fb: Texture2D = loader._get_fallback_texture(-(biome_id + 1))
	ground_cache[biome_id] = fb
	return fb


static func get_music_paths(music: Dictionary) -> Array[String]:
	var out: Array[String] = []
	var seen: Dictionary = {}
	for mk: Variant in music.keys():
		var p: String = str(music[mk]).strip_edges()
		if p != "" and not seen.has(p):
			seen[p] = true
			out.append(p)
	out.sort()
	return out


static func get_sprite_scale(loader: AssetBundleLoader, sprite_id: int) -> float:
	if loader.atlas_entries.has(sprite_id):
		var entry: Dictionary = AssetCatalogParser.to_dict(loader.atlas_entries[sprite_id])
		if entry.has("scale"):
			var sc: float = float(entry.get("scale", 1.0))
			if sc > 0.0:
				return sc
	var smeta: Dictionary = loader.get_sprite_meta(sprite_id)
	if smeta.has("hd_scale"):
		var hs: float = float(smeta.get("hd_scale", 1.0))
		if hs > 0.0:
			return hs
	return 1.0


static func get_sprite_meta(sprites: Dictionary, sprite_id: int) -> Dictionary:
	if sprites.has(sprite_id):
		return AssetCatalogParser.to_dict(sprites[sprite_id])
	var key_str: String = str(sprite_id)
	if sprites.has(key_str):
		return AssetCatalogParser.to_dict(sprites[key_str])
	return {}


static func load_sprite_texture(
	loader: AssetBundleLoader,
	sprite_cache: Dictionary,
	assets_root: String,
	sprite_id: int,
) -> Texture2D:
	if sprite_cache.has(sprite_id):
		var cached: Variant = sprite_cache[sprite_id]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex
		return null

	if loader.atlas_entries.has(sprite_id):
		var entry: Dictionary = AssetCatalogParser.to_dict(loader.atlas_entries[sprite_id])
		var page_idx: int = int(entry.get("atlas_index", entry.get("page", -1)))
		var w: float = float(entry.get("width", entry.get("w", 0)))
		var h: float = float(entry.get("height", entry.get("h", 0)))
		if page_idx >= 0 and page_idx < loader.atlas_pages.size() and w > 0.0 and h > 0.0:
			var page_tex: Texture2D = loader._get_atlas_page_texture(page_idx)
			if page_tex != null:
				var atex: AtlasTexture = AtlasTexture.new()
				atex.atlas = page_tex
				atex.region = Rect2(float(entry.get("x", 0)), float(entry.get("y", 0)), w, h)
				atex.filter_clip = true
				sprite_cache[sprite_id] = atex
				return atex

	if assets_root != "" and loader.sprites.has(sprite_id):
		var meta: Dictionary = AssetCatalogParser.to_dict(loader.sprites[sprite_id])
		var rel_path: String = str(meta.get("path", ""))
		if rel_path == "":
			rel_path = "%d.png" % sprite_id
		var tex: Texture2D = loader._load_png_texture(rel_path)
		if tex != null:
			sprite_cache[sprite_id] = tex
			return tex
	sprite_cache[sprite_id] = null
	return null


static func load_png_texture(assets_root: String, rel_path: String) -> Texture2D:
	if assets_root == "" or not AssetCatalogParser.is_safe_rel_path(rel_path):
		return null
	var full_path: String = UpdateManager.resolve_asset_path(rel_path, assets_root)
	if not FileAccess.file_exists(full_path):
		return null
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(full_path)
	if raw.is_empty():
		return null
	var img: Image = Image.new()
	if img.load_png_from_buffer(raw) != OK or img.is_empty():
		return null
	return create_mipmapped_image_texture(img)


static func get_fallback_texture(
	fallback_cache: Dictionary,
	palette_slots: int,
	object_id: int,
) -> Texture2D:
	var slot: int = posmod(object_id, palette_slots)
	if fallback_cache.has(slot):
		var cached: Variant = fallback_cache[slot]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex
	var img: Image = Image.create(32, 32, false, Image.FORMAT_RGBA8)
	var r: float = float(posmod(slot * 53, 180) + 60) / 255.0
	var g: float = float(posmod(slot * 97, 180) + 60) / 255.0
	var b: float = float(posmod(slot * 151, 180) + 60) / 255.0
	img.fill(Color(r, g, b, 1.0))
	var tex: ImageTexture = ImageTexture.create_from_image(img)
	fallback_cache[slot] = tex
	return tex
