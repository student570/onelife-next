@tool
class_name AssetTextureStore
extends RefCounted
## Sprite, atlas page, ground, PNG, music path, and fallback texture loading helpers for AssetBundleLoader.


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
	var rel: String = ""
	if loader.ground_textures.has(biome_id):
		rel = str(loader.ground_textures[biome_id])
	else:
		var key_str: String = str(biome_id)
		if loader.ground_textures.has(key_str):
			rel = str(loader.ground_textures[key_str])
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
	return ImageTexture.create_from_image(img)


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
