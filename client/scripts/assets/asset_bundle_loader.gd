@tool
class_name AssetBundleLoader
extends RefCounted
## Runtime loader for client_catalog.msgpack + AtlasTexture + PNG ImageTextures + ClientDummyOverride.
## Uses FileAccess.get_file_as_bytes + load_png_from_buffer for PCK compatibility.

const MAX_INHERITANCE_DEPTH: int = 8

var loaded: bool = false
var data_version: int = 0
var base_objects: Dictionary = {}
var dummy_overrides: Dictionary = {}
var sprites: Dictionary = {}
var atlas_entries: Dictionary = {}
var atlas_pages: Array = []
var ground_textures: Dictionary = {}
var sounds: Dictionary = {}
var i18n_objects_chinese: Dictionary = {}
var transitions: Array = []
var animations_bundle_path: String = ""

var _texture_cache: Dictionary = {}
var _sprite_cache: Dictionary = {}
var _atlas_page_cache: Dictionary = {}
var _ground_cache: Dictionary = {}
var _fallback_cache: Dictionary = {}
var _resolved_cache: Dictionary = {}
var _assets_root: String = ""


func _to_dict(v: Variant) -> Dictionary:
	if v is Dictionary:
		var d: Dictionary = v
		return d
	return {}


func _to_arr(v: Variant) -> Array:
	if v is Array:
		var a: Array = v
		return a
	return []


func get_assets_root() -> String:
	return _assets_root


func load_catalog(catalog_path: String, assets_root: String = "") -> Dictionary:
	_assets_root = assets_root
	_texture_cache.clear()
	_sprite_cache.clear()
	_atlas_page_cache.clear()
	_ground_cache.clear()
	_fallback_cache.clear()
	_resolved_cache.clear()
	base_objects.clear()
	dummy_overrides.clear()
	sprites.clear()
	atlas_entries.clear()
	atlas_pages.clear()
	ground_textures.clear()
	sounds.clear()
	i18n_objects_chinese.clear()
	data_version = 0
	loaded = false

	if not FileAccess.file_exists(catalog_path):
		return {"ok": false, "error": "catalog_not_found:" + catalog_path}
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(catalog_path)
	if raw.is_empty():
		return {"ok": false, "error": "empty_catalog:" + catalog_path}
	var dec: MsgPack.DecodeResult = MsgPack.decode(raw)
	if not dec.ok:
		return {"ok": false, "error": "catalog_decode_failed:" + dec.error}
	if typeof(dec.value) != TYPE_DICTIONARY:
		return {"ok": false, "error": "catalog_must_be_map"}

	var root: Dictionary = dec.value
	var schema_ver: int = int(root.get("schema_version", -1))
	if schema_ver != GeneratedProtocol.ASSET_SCHEMA_VERSION:
		return {"ok": false, "error": "schema_version_mismatch:%d" % schema_ver}

	data_version = int(root.get("data_version", 0))
	base_objects = _to_dict(root.get("base_objects", {})).duplicate()
	dummy_overrides = _to_dict(root.get("dummy_overrides", {})).duplicate()
	sprites = _to_dict(root.get("sprites", {})).duplicate()
	atlas_entries = _to_dict(root.get("atlas_entries", {})).duplicate()
	atlas_pages = _to_arr(root.get("atlas_pages", [])).duplicate()
	ground_textures = _to_dict(root.get("ground_textures", {})).duplicate()
	sounds = _to_dict(root.get("sounds", {})).duplicate()
	var i18n_dict: Dictionary = _to_dict(root.get("i18n", {}))
	i18n_objects_chinese = _to_dict(i18n_dict.get("objects_chinese", {})).duplicate()
	transitions = _to_arr(root.get("transitions", [])).duplicate()
	loaded = true
	return {
		"ok": true,
		"data_version": data_version,
		"base_count": base_objects.size(),
		"dummy_count": dummy_overrides.size(),
	}


func search_objects(query: String, limit: int = 24) -> Array[int]:
	var q: String = query.strip_edges().to_lower()
	var out: Array[int] = []
	for oid_v: Variant in base_objects.keys():
		var oid: int = int(oid_v)
		var name_str: String = get_object_display_name(oid).to_lower()
		if q == "" or name_str.contains(q) or str(oid) == q:
			out.append(oid)
			if out.size() >= limit:
				break
	return out


func get_recipes_for(oid: int, limit: int = 16) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	for tr_v: Variant in transitions:
		var tr: Array = _to_arr(tr_v)
		if tr.size() < 4:
			continue
		var a: int = int(tr[0])
		var t: int = int(tr[1])
		var na: int = int(tr[2])
		var nt: int = int(tr[3])
		if a == oid or t == oid or na == oid or nt == oid:
			out.append({"actor": a, "target": t, "new_actor": na, "new_target": nt})
			if out.size() >= limit:
				break
	return out


func get_object_display_name(object_id: int) -> String:
	if object_id <= 0:
		return ""
	if i18n_objects_chinese.has(object_id):
		var zh: String = str(i18n_objects_chinese[object_id])
		if zh != "":
			return zh
	var key_str: String = str(object_id)
	if i18n_objects_chinese.has(key_str):
		var zh2: String = str(i18n_objects_chinese[key_str])
		if zh2 != "":
			return zh2
	var obj_def: Dictionary = resolve_object(object_id)
	var base: String = str(obj_def.get("base_name", ""))
	if base != "":
		return base
	var tags: Dictionary = _to_dict(obj_def.get("tags", {}))
	var tag_base: String = str(tags.get("base_name", ""))
	if tag_base != "":
		return tag_base
	return "#%d" % object_id


func register_animations_hook(animations_path: String) -> void:
	## Reserved hook for Phase 3B client_animations.msgpack playback.
	animations_bundle_path = animations_path


func resolve_object(object_id: int, visited: Dictionary = {}, depth: int = 0) -> Dictionary:
	## Resolve base_object or ClientDummyOverride inheritance chain with cycle & depth guards.
	## Returned dictionary is read-only; callers must NOT mutate it in place.
	if depth == 0 and _resolved_cache.has(object_id):
		return _to_dict(_resolved_cache[object_id])
	if depth > MAX_INHERITANCE_DEPTH or visited.has(object_id):
		return {}
	if base_objects.has(object_id):
		return _to_dict(base_objects[object_id])
	if not dummy_overrides.has(object_id):
		return {}

	var next_visited: Dictionary = visited.duplicate()
	next_visited[object_id] = true
	var ov: Dictionary = _to_dict(dummy_overrides[object_id])
	var parent_id: int = int(ov.get("parent_id", 0))
	var parent_def: Dictionary = resolve_object(parent_id, next_visited, depth + 1)
	if parent_def.is_empty():
		return {}

	var merged: Dictionary = parent_def.duplicate(true)
	merged["id"] = object_id
	var tags: Dictionary = _to_dict(merged.get("tags", {})).duplicate(true)
	var ov_raw: String = str(ov.get("raw_description", ""))
	var ov_base: String = str(ov.get("base_name", ""))
	if ov_raw != "":
		merged["raw_description"] = ov_raw
		tags["raw_description"] = ov_raw
	if ov_base != "":
		merged["base_name"] = ov_base
		tags["base_name"] = ov_base
	if ov.has("is_variable_hidden"):
		tags["is_variable_hidden"] = bool(ov.get("is_variable_hidden", false))
	merged["tags"] = tags

	var mc_ov: Variant = ov.get("map_chance_override", null)
	if mc_ov != null:
		merged["map_chance"] = float(mc_ov)
	var cs_ov: Variant = ov.get("creation_sound_override", null)
	if cs_ov != null and str(cs_ov) != "":
		merged["creation_sound"] = str(cs_ov)

	var hidden: Array = _to_arr(ov.get("hidden_layer_indices", []))
	if not hidden.is_empty() and merged.has("layers"):
		var layers: Array = _to_arr(merged["layers"]).duplicate(true)
		for idx_v: Variant in hidden:
			var idx: int = int(idx_v)
			if idx >= 0 and idx < layers.size():
				var layer_dict: Dictionary = _to_dict(layers[idx])
				layer_dict["skip_drawing"] = true
		merged["layers"] = layers
	_resolved_cache[object_id] = merged
	return merged


func get_object_texture(object_id: int) -> Texture2D:
	if _texture_cache.has(object_id):
		var cached: Variant = _texture_cache[object_id]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex

	var obj_def: Dictionary = resolve_object(object_id)
	if not obj_def.is_empty() and obj_def.has("layers"):
		var layers: Array = _to_arr(obj_def["layers"])
		for layer_v: Variant in layers:
			var layer: Dictionary = _to_dict(layer_v)
			if bool(layer.get("skip_drawing", false)):
				continue
			var sid: int = int(layer.get("sprite_id", 0))
			var tex: Texture2D = _load_sprite_texture(sid)
			if tex != null:
				_texture_cache[object_id] = tex
				return tex

	var fb: Texture2D = _get_fallback_texture(object_id)
	_texture_cache[object_id] = fb
	return fb


func get_ground_texture(biome_id: int) -> Texture2D:
	if _ground_cache.has(biome_id):
		var cached: Variant = _ground_cache[biome_id]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex
	var key_str: String = str(biome_id)
	var rel: String = ""
	if ground_textures.has(key_str):
		rel = str(ground_textures[key_str])
	elif ground_textures.has(biome_id):
		rel = str(ground_textures[biome_id])
	if rel != "":
		var loaded_tex: Texture2D = _load_png_texture(rel)
		if loaded_tex != null:
			_ground_cache[biome_id] = loaded_tex
			return loaded_tex
	var fb: Texture2D = _get_fallback_texture(-(biome_id + 1))
	_ground_cache[biome_id] = fb
	return fb


func get_sprite_meta(sprite_id: int) -> Dictionary:
	if sprites.has(sprite_id):
		return _to_dict(sprites[sprite_id])
	var key_str: String = str(sprite_id)
	if sprites.has(key_str):
		return _to_dict(sprites[key_str])
	return {}


func get_sprite_texture(sprite_id: int) -> Texture2D:
	return _load_sprite_texture(sprite_id)


func _load_sprite_texture(sprite_id: int) -> Texture2D:
	if _sprite_cache.has(sprite_id):
		var cached: Variant = _sprite_cache[sprite_id]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex

	if atlas_entries.has(sprite_id):
		var entry: Dictionary = _to_dict(atlas_entries[sprite_id])
		var page_idx: int = int(entry.get("atlas_index", entry.get("page", -1)))
		var w: float = float(entry.get("width", entry.get("w", 0)))
		var h: float = float(entry.get("height", entry.get("h", 0)))
		if page_idx >= 0 and page_idx < atlas_pages.size() and w > 0.0 and h > 0.0:
			var page_tex: Texture2D = _get_atlas_page_texture(page_idx)
			if page_tex != null:
				var atex: AtlasTexture = AtlasTexture.new()
				atex.atlas = page_tex
				atex.region = Rect2(
					float(entry.get("x", 0)),
					float(entry.get("y", 0)),
					w,
					h,
				)
				_sprite_cache[sprite_id] = atex
				return atex

	if _assets_root != "" and sprites.has(sprite_id):
		var meta: Dictionary = _to_dict(sprites[sprite_id])
		var rel_path: String = str(meta.get("path", ""))
		if rel_path == "":
			rel_path = "%d.png" % sprite_id
		var tex: Texture2D = _load_png_texture(rel_path)
		if tex != null:
			_sprite_cache[sprite_id] = tex
			return tex
	return null


func _get_atlas_page_texture(page_idx: int) -> Texture2D:
	if _atlas_page_cache.has(page_idx):
		var cached: Variant = _atlas_page_cache[page_idx]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex
	var rel: String = str(atlas_pages[page_idx])
	var tex: Texture2D = _load_png_texture(rel)
	if tex != null:
		_atlas_page_cache[page_idx] = tex
	return tex


func _load_png_texture(rel_path: String) -> Texture2D:
	if _assets_root == "" or rel_path == "":
		return null
	var full_path: String = _assets_root.path_join(rel_path)
	if not FileAccess.file_exists(full_path):
		return null
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(full_path)
	if raw.is_empty():
		return null
	var img: Image = Image.new()
	if img.load_png_from_buffer(raw) != OK or img.is_empty():
		return null
	return ImageTexture.create_from_image(img)


func _get_fallback_texture(object_id: int) -> Texture2D:
	if _fallback_cache.has(object_id):
		var cached: Variant = _fallback_cache[object_id]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex
	var img: Image = Image.create(32, 32, false, Image.FORMAT_RGBA8)
	var r: float = float(posmod(object_id * 53, 180) + 60) / 255.0
	var g: float = float(posmod(object_id * 97, 180) + 60) / 255.0
	var b: float = float(posmod(object_id * 151, 180) + 60) / 255.0
	img.fill(Color(r, g, b, 1.0))
	var tex: ImageTexture = ImageTexture.create_from_image(img)
	_fallback_cache[object_id] = tex
	return tex
