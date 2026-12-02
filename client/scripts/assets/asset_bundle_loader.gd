@tool
class_name AssetBundleLoader
extends RefCounted
## Runtime loader for client_catalog.msgpack + AtlasTexture + PNG ImageTextures + ClientDummyOverride.
## Uses FileAccess.get_file_as_bytes + load_png_from_buffer for PCK compatibility.

const MAX_INHERITANCE_DEPTH: int = 8
const ASSET_BUNDLE_MAX_NODES: int = 8000000
const FALLBACK_PALETTE_SLOTS: int = 64

var loaded: bool = false
var schema_version: int = 0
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
var _search_index: Array[Dictionary] = []
var _recipes_by_oid: Dictionary = {}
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


func _normalize_int_keys(raw: Dictionary) -> Dictionary:
	var out: Dictionary = {}
	for k: Variant in raw.keys():
		if typeof(k) == TYPE_INT:
			out[int(k)] = raw[k]
		elif typeof(k) == TYPE_STRING and String(k).is_valid_int():
			out[int(String(k))] = raw[k]
		else:
			out[k] = raw[k]
	return out


func get_assets_root() -> String:
	return _assets_root


func clear_runtime_texture_caches() -> void:
	_texture_cache.clear()
	_sprite_cache.clear()
	_atlas_page_cache.clear()
	_ground_cache.clear()
	_fallback_cache.clear()


func load_catalog(catalog_path: String, assets_root: String = "") -> Dictionary:
	_assets_root = assets_root
	clear_runtime_texture_caches()
	_resolved_cache.clear()
	_search_index.clear()
	_recipes_by_oid.clear()
	base_objects.clear()
	dummy_overrides.clear()
	sprites.clear()
	atlas_entries.clear()
	atlas_pages.clear()
	ground_textures.clear()
	sounds.clear()
	i18n_objects_chinese.clear()
	transitions.clear()
	schema_version = 0
	data_version = 0
	loaded = false

	if not FileAccess.file_exists(catalog_path):
		return {"ok": false, "error": "catalog_not_found:" + catalog_path}
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(catalog_path)
	if raw.is_empty():
		return {"ok": false, "error": "empty_catalog:" + catalog_path}
	var dec: MsgPack.DecodeResult = MsgPack.decode(raw, MsgPack.DEFAULT_MAX_DEPTH, ASSET_BUNDLE_MAX_NODES)
	if not dec.ok:
		return {"ok": false, "error": "catalog_decode_failed:" + dec.error}
	if typeof(dec.value) != TYPE_DICTIONARY:
		return {"ok": false, "error": "catalog_must_be_map"}

	var root: Dictionary = dec.value
	var schema_ver: int = int(root.get("schema_version", -1))
	if schema_ver != GeneratedProtocol.ASSET_SCHEMA_VERSION:
		return {"ok": false, "error": "schema_version_mismatch:%d" % schema_ver}

	schema_version = schema_ver
	data_version = int(root.get("data_version", 0))
	base_objects = _normalize_int_keys(_to_dict(root.get("base_objects", {})))
	dummy_overrides = _normalize_int_keys(_to_dict(root.get("dummy_overrides", {})))
	sprites = _normalize_int_keys(_to_dict(root.get("sprites", {})))
	atlas_entries = _normalize_int_keys(_to_dict(root.get("atlas_entries", {})))
	atlas_pages = _to_arr(root.get("atlas_pages", [])).duplicate()
	ground_textures = _normalize_int_keys(_to_dict(root.get("ground_textures", {})))
	sounds = _normalize_int_keys(_to_dict(root.get("sounds", {})))
	var i18n_dict: Dictionary = _to_dict(root.get("i18n", {}))
	i18n_objects_chinese = _normalize_int_keys(_to_dict(i18n_dict.get("objects_chinese", {})))
	transitions = _to_arr(root.get("transitions", [])).duplicate()
	loaded = true

	_build_search_and_recipe_indices()

	return {
		"ok": true,
		"schema_version": schema_version,
		"data_version": data_version,
		"base_count": base_objects.size(),
		"dummy_count": dummy_overrides.size(),
	}


func _build_search_and_recipe_indices() -> void:
	_search_index.clear()
	_recipes_by_oid.clear()
	var seen_oids: Dictionary = {}
	for oid_v: Variant in base_objects.keys():
		if typeof(oid_v) != TYPE_INT:
			continue
		var oid: int = int(oid_v)
		if oid <= 0:
			continue
		seen_oids[oid] = true
		var raw_en: String = str(_to_dict(base_objects[oid_v]).get("name", "")).to_lower()
		_search_index.append({
			"oid": oid,
			"name_lower": get_object_display_name(oid).to_lower(),
			"en_name_lower": raw_en,
			"oid_str": str(oid),
		})
	for oid_v: Variant in dummy_overrides.keys():
		if typeof(oid_v) != TYPE_INT:
			continue
		var oid: int = int(oid_v)
		if oid <= 0 or seen_oids.has(oid):
			continue
		var ov: Dictionary = _to_dict(dummy_overrides[oid])
		if bool(ov.get("is_variable_hidden", false)):
			continue
		seen_oids[oid] = true
		var ov_en: String = str(ov.get("name", "")).to_lower()
		_search_index.append({
			"oid": oid,
			"name_lower": get_object_display_name(oid).to_lower(),
			"en_name_lower": ov_en,
			"oid_str": str(oid),
		})

	for tr_v: Variant in transitions:
		var tr: Array = _to_arr(tr_v)
		if tr.size() < 4:
			continue
		var a: int = int(tr[0])
		var t: int = int(tr[1])
		var na: int = int(tr[2])
		var nt: int = int(tr[3])
		var rec: Dictionary = {"actor": a, "target": t, "new_actor": na, "new_target": nt}
		var involved: Array[int] = [a, t, na, nt]
		var added_for_rec: Dictionary = {}
		for rid: int in involved:
			if rid <= 0 or added_for_rec.has(rid):
				continue
			added_for_rec[rid] = true
			if not _recipes_by_oid.has(rid):
				_recipes_by_oid[rid] = []
			var bucket: Array = _to_arr(_recipes_by_oid[rid])
			bucket.append(rec)


func search_objects(query: String, limit: int = 24) -> Array[int]:
	var q: String = query.strip_edges().to_lower()
	var out: Array[int] = []
	if limit <= 0:
		return out
	for entry: Dictionary in _search_index:
		var oid: int = int(entry["oid"])
		var name_lower: String = str(entry["name_lower"])
		var en_lower: String = str(entry.get("en_name_lower", ""))
		var oid_str: String = str(entry["oid_str"])
		if q == "" or name_lower.contains(q) or (en_lower != "" and en_lower.contains(q)) or oid_str == q:
			out.append(oid)
			if out.size() >= limit:
				break
	return out


func get_recipes_for(oid: int, limit: int = 16) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	if limit <= 0 or not _recipes_by_oid.has(oid):
		return out
	var bucket: Array = _to_arr(_recipes_by_oid[oid])
	var count: int = mini(bucket.size(), limit)
	for i: int in range(count):
		out.append(_to_dict(bucket[i]))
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


func get_body_part_indices(object_id: int) -> Dictionary:
	## Return parsed head/body/foot sprite layer indices (empty arrays if omitted in older bundles).
	var obj_def: Dictionary = resolve_object(object_id)
	return {
		"head_indices": _to_arr(obj_def.get("head_indices", [])),
		"body_indices": _to_arr(obj_def.get("body_indices", [])),
		"back_foot_indices": _to_arr(obj_def.get("back_foot_indices", [])),
		"front_foot_indices": _to_arr(obj_def.get("front_foot_indices", [])),
	}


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
		var bdef: Dictionary = _to_dict(base_objects[object_id])
		if depth > 0:
			# Return raw base definition for dummy_override inheritance so use_appear layers remain visible unless hidden by dummy.
			return bdef
		var out_base: Dictionary = bdef
		if int(bdef.get("num_uses", 1)) > 1 and bdef.has("layers"):
			var raw_layers: Array = _to_arr(bdef["layers"])
			var has_use_appear: bool = false
			for lv: Variant in raw_layers:
				var ld: Dictionary = _to_dict(lv)
				if bool(ld.get("use_appear", false)) and not bool(ld.get("skip_drawing", false)):
					has_use_appear = true
					break
			if has_use_appear:
				out_base = bdef.duplicate(true)
				var patched_layers: Array = _to_arr(out_base["layers"])
				for li: int in range(patched_layers.size()):
					var ld2: Dictionary = _to_dict(patched_layers[li])
					if bool(ld2.get("use_appear", false)):
						ld2["skip_drawing"] = true
						patched_layers[li] = ld2
				out_base["layers"] = patched_layers
		out_base.make_read_only()
		_resolved_cache[object_id] = out_base
		return out_base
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
	if cs_ov != null:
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
	merged.make_read_only()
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
	var rel: String = ""
	if ground_textures.has(biome_id):
		rel = str(ground_textures[biome_id])
	else:
		var key_str: String = str(biome_id)
		if ground_textures.has(key_str):
			rel = str(ground_textures[key_str])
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
		return null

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
				atex.filter_clip = true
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
	_sprite_cache[sprite_id] = null
	return null


func _get_atlas_page_texture(page_idx: int) -> Texture2D:
	if _atlas_page_cache.has(page_idx):
		var cached: Variant = _atlas_page_cache[page_idx]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex
		return null
	var rel: String = str(atlas_pages[page_idx])
	var tex: Texture2D = _load_png_texture(rel)
	_atlas_page_cache[page_idx] = tex
	return tex


static func _is_safe_rel_path(rel_path: String) -> bool:
	if rel_path == "" or rel_path.is_absolute_path():
		return false
	if rel_path.contains("\\") or rel_path.contains(":") or rel_path.begins_with("/"):
		return false
	for seg: String in rel_path.split("/"):
		if seg == "..":
			return false
	return true


func _load_png_texture(rel_path: String) -> Texture2D:
	if _assets_root == "" or not _is_safe_rel_path(rel_path):
		return null
	var full_path: String = UpdateManager.resolve_asset_path(rel_path, _assets_root)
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
	var slot: int = posmod(object_id, FALLBACK_PALETTE_SLOTS)
	if _fallback_cache.has(slot):
		var cached: Variant = _fallback_cache[slot]
		if cached is Texture2D:
			var ctex: Texture2D = cached
			return ctex
	var img: Image = Image.create(32, 32, false, Image.FORMAT_RGBA8)
	var r: float = float(posmod(slot * 53, 180) + 60) / 255.0
	var g: float = float(posmod(slot * 97, 180) + 60) / 255.0
	var b: float = float(posmod(slot * 151, 180) + 60) / 255.0
	img.fill(Color(r, g, b, 1.0))
	var tex: ImageTexture = ImageTexture.create_from_image(img)
	_fallback_cache[slot] = tex
	return tex
