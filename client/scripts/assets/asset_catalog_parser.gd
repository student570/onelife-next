@tool
class_name AssetCatalogParser
extends RefCounted
## Catalog payload decoding, safe path validation, inheritance resolution, and i18n name lookup.

const MAX_INHERITANCE_DEPTH: int = 8
const ASSET_BUNDLE_MAX_NODES: int = 8000000


static func to_dict(v: Variant) -> Dictionary:
	if v is Dictionary:
		var d: Dictionary = v
		return d
	return {}


static func to_arr(v: Variant) -> Array:
	if v is Array:
		var a: Array = v
		return a
	return []


static func normalize_int_keys(raw: Dictionary) -> Dictionary:
	var out: Dictionary = {}
	for k: Variant in raw.keys():
		if typeof(k) == TYPE_INT:
			out[int(k)] = raw[k]
		elif typeof(k) == TYPE_STRING and String(k).is_valid_int():
			out[int(String(k))] = raw[k]
		else:
			out[k] = raw[k]
	return out


static func is_safe_rel_path(rel_path: String) -> bool:
	if rel_path == "" or rel_path.is_absolute_path():
		return false
	if rel_path.contains("\\") or rel_path.contains(":") or rel_path.begins_with("/"):
		return false
	for seg: String in rel_path.split("/"):
		if seg == "..":
			return false
	return true


static func decode_catalog_payload(catalog_path: String, progress_slot: AssetAsyncLoader.TaskSlot = null) -> Dictionary:
	## Thread-safe off-main-thread file read + MsgPack decode + normalization + recipe/search indexing.
	if progress_slot != null:
		progress_slot.mutex.lock()
		progress_slot.stage = "reading"
		progress_slot.progress = 0.1
		progress_slot.mutex.unlock()
	if not FileAccess.file_exists(catalog_path):
		return {"ok": false, "error": "catalog_not_found:" + catalog_path}
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(catalog_path)
	if raw.is_empty():
		return {"ok": false, "error": "empty_catalog:" + catalog_path}
	if progress_slot != null:
		progress_slot.mutex.lock()
		progress_slot.stage = "decoding"
		progress_slot.progress = 0.3
		progress_slot.mutex.unlock()
	var dec: MsgPack.DecodeResult = MsgPack.decode(raw, MsgPack.DEFAULT_MAX_DEPTH, ASSET_BUNDLE_MAX_NODES)
	if not dec.ok:
		return {"ok": false, "error": "catalog_decode_failed:" + dec.error}
	if typeof(dec.value) != TYPE_DICTIONARY:
		return {"ok": false, "error": "catalog_must_be_map"}

	var root: Dictionary = dec.value
	var schema_ver: int = int(root.get("schema_version", -1))
	if schema_ver != GeneratedProtocol.ASSET_SCHEMA_VERSION:
		return {"ok": false, "error": "schema_version_mismatch:%d" % schema_ver}

	if progress_slot != null:
		progress_slot.mutex.lock()
		progress_slot.stage = "indexing"
		progress_slot.progress = 0.75
		progress_slot.mutex.unlock()

	var parsed_music: Dictionary = {}
	var raw_music: Dictionary = to_dict(root.get("music", {}))
	for mk: Variant in raw_music.keys():
		var rel_m: String = str(raw_music[mk]).strip_edges()
		if rel_m != "" and is_safe_rel_path(rel_m):
			parsed_music[str(mk)] = rel_m
	var i18n_dict: Dictionary = to_dict(root.get("i18n", {}))
	var norm_base_objects: Dictionary = normalize_int_keys(to_dict(root.get("base_objects", {})))
	var norm_dummy_overrides: Dictionary = normalize_int_keys(to_dict(root.get("dummy_overrides", {})))
	var norm_i18n_zh: Dictionary = normalize_int_keys(to_dict(i18n_dict.get("objects_chinese", {})))
	var norm_transitions: Array = to_arr(root.get("transitions", [])).duplicate()
	var resolved_cache: Dictionary = {}
	var prebuilt_indices: Dictionary = AssetRecipeIndex.build_indices_from_data(
		norm_base_objects, norm_dummy_overrides, norm_transitions, norm_i18n_zh, resolved_cache
	)
	return {
		"ok": true,
		"schema_version": schema_ver,
		"data_version": int(root.get("data_version", 0)),
		"base_objects": norm_base_objects,
		"dummy_overrides": norm_dummy_overrides,
		"sprites": normalize_int_keys(to_dict(root.get("sprites", {}))),
		"atlas_entries": normalize_int_keys(to_dict(root.get("atlas_entries", {}))),
		"atlas_pages": to_arr(root.get("atlas_pages", [])).duplicate(),
		"ground_textures": normalize_int_keys(to_dict(root.get("ground_textures", {}))),
		"sounds": normalize_int_keys(to_dict(root.get("sounds", {}))),
		"music": parsed_music,
		"i18n_objects_chinese": norm_i18n_zh,
		"transitions": norm_transitions,
		"prebuilt_indices": true,
		"search_index": prebuilt_indices["search_index"],
		"recipes_by_oid": prebuilt_indices["recipes_by_oid"],
		"resolved_cache": resolved_cache,
	}


static func resolve_object(
	object_id: int,
	base_objects: Dictionary,
	dummy_overrides: Dictionary,
	resolved_cache: Dictionary,
	visited: Dictionary = {},
	depth: int = 0,
) -> Dictionary:
	if depth == 0 and resolved_cache.has(object_id):
		return to_dict(resolved_cache[object_id])
	if depth > MAX_INHERITANCE_DEPTH or visited.has(object_id):
		return {}
	if base_objects.has(object_id):
		var bdef: Dictionary = to_dict(base_objects[object_id])
		if depth > 0:
			return bdef
		var out_base: Dictionary = bdef
		var has_use_appear: bool = false
		if int(bdef.get("num_uses", 1)) > 1 and bdef.has("layers"):
			var raw_layers: Array = to_arr(bdef["layers"])
			for lv: Variant in raw_layers:
				var ld: Dictionary = to_dict(lv)
				if bool(ld.get("use_appear", false)) and not bool(ld.get("skip_drawing", false)):
					has_use_appear = true
					break
		var needs_slots_locked: bool = not bdef.has("slots_locked")
		if has_use_appear or needs_slots_locked:
			out_base = bdef.duplicate(true)
			if needs_slots_locked:
				var btags: Dictionary = to_dict(out_base.get("tags", {}))
				out_base["slots_locked"] = bool(btags.get("slots_locked", false))
			if has_use_appear:
				var patched_layers: Array = to_arr(out_base["layers"])
				for li: int in range(patched_layers.size()):
					var ld2: Dictionary = to_dict(patched_layers[li])
					if bool(ld2.get("use_appear", false)):
						ld2["skip_drawing"] = true
						patched_layers[li] = ld2
				out_base["layers"] = patched_layers
		out_base.make_read_only()
		resolved_cache[object_id] = out_base
		return out_base
	if not dummy_overrides.has(object_id):
		return {}

	var next_visited: Dictionary = visited.duplicate()
	next_visited[object_id] = true
	var ov: Dictionary = to_dict(dummy_overrides[object_id])
	var parent_id: int = int(ov.get("parent_id", 0))
	var parent_def: Dictionary = resolve_object(
		parent_id, base_objects, dummy_overrides, resolved_cache, next_visited, depth + 1
	)
	if parent_def.is_empty():
		return {}

	var merged: Dictionary = parent_def.duplicate(true)
	merged["id"] = object_id
	merged["parent_id"] = parent_id
	var dkind: String = str(ov.get("dummy_kind", ""))
	if dkind != "":
		merged["dummy_kind"] = dkind
	if ov.has("dummy_index"):
		merged["dummy_index"] = int(ov.get("dummy_index", -1))
	if dkind == "use" or bool(ov.get("is_use_dummy", false)):
		merged["is_use_dummy"] = true
		merged["use_dummy_parent"] = parent_id
		merged["use_dummy_index"] = int(ov.get("dummy_index", ov.get("use_dummy_index", -1)))
	var tags: Dictionary = to_dict(merged.get("tags", {})).duplicate(true)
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
	if ov.has("slots_locked"):
		merged["slots_locked"] = bool(ov.get("slots_locked", false))
	elif not merged.has("slots_locked"):
		merged["slots_locked"] = bool(tags.get("slots_locked", false))

	var mc_ov: Variant = ov.get("map_chance_override", null)
	if mc_ov != null:
		merged["map_chance"] = float(mc_ov)
	var cs_ov: Variant = ov.get("creation_sound_override", null)
	if cs_ov != null:
		merged["creation_sound"] = str(cs_ov)

	var hidden: Array = to_arr(ov.get("hidden_layer_indices", []))
	if not hidden.is_empty() and merged.has("layers"):
		var layers: Array = to_arr(merged["layers"]).duplicate(true)
		for idx_v: Variant in hidden:
			var idx: int = int(idx_v)
			if idx >= 0 and idx < layers.size():
				var layer_dict: Dictionary = to_dict(layers[idx])
				layer_dict["skip_drawing"] = true
		merged["layers"] = layers
	merged.make_read_only()
	resolved_cache[object_id] = merged
	return merged


static func get_object_display_name(
	object_id: int,
	i18n_objects_chinese: Dictionary,
	obj_def: Dictionary,
) -> String:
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
	var base: String = str(obj_def.get("base_name", ""))
	if base != "":
		return base
	var tags: Dictionary = to_dict(obj_def.get("tags", {}))
	var tag_base: String = str(tags.get("base_name", ""))
	if tag_base != "":
		return tag_base
	return "#%d" % object_id
