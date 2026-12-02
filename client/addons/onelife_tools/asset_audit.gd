@tool
class_name AssetAudit
extends RefCounted
## Read-only structural audit of a loaded client catalog (+ optional animation bundle).

const AnimLoaderScript := preload("res://scripts/assets/animation_bundle_loader.gd")

const MAX_DEPTH: int = 8


static func _dict_has_id(d: Dictionary, oid: int) -> bool:
	return d.has(oid) or d.has(str(oid))


static func _dict_get_id(d: Dictionary, oid: int) -> Variant:
	if d.has(oid):
		return d[oid]
	var ks: String = str(oid)
	if d.has(ks):
		return d[ks]
	return null


static func run(loader: AssetBundleLoader, anim_loader: AnimLoaderScript, assets_root: String) -> Dictionary:
	var errors: Array[String] = []
	var stats: Dictionary = {
		"schema_version": 0,
		"data_version": 0,
		"base_objects": 0,
		"dummy_overrides": 0,
		"sprites": 0,
		"atlas_pages": 0,
		"ground_textures": 0,
		"sounds": 0,
		"animations": 0,
	}
	if loader == null or not loader.loaded:
		errors.append("catalog_not_loaded")
		return {"stats": stats, "errors": errors}
	var loaded_schema: int = loader.schema_version
	if loaded_schema <= 0:
		loaded_schema = GeneratedProtocol.ASSET_SCHEMA_VERSION
	stats["schema_version"] = loaded_schema
	stats["data_version"] = loader.data_version
	stats["base_objects"] = loader.base_objects.size()
	stats["dummy_overrides"] = loader.dummy_overrides.size()
	stats["sprites"] = loader.sprites.size()
	stats["atlas_pages"] = loader.atlas_pages.size()
	stats["ground_textures"] = loader.ground_textures.size()
	stats["sounds"] = loader.sounds.size()
	if anim_loader != null and anim_loader.loaded:
		stats["animations"] = anim_loader.get_animation_count()
	_check_dummies(loader, errors)
	_check_atlas_pages(loader, assets_root, errors)
	_check_atlas_entries(loader, errors)
	_check_sprite_refs(loader, errors)
	_check_ground_textures(loader, assets_root, errors)
	_check_sounds(loader, assets_root, errors)
	_check_animations(loader, anim_loader, errors)
	return {"stats": stats, "errors": errors}


static func _check_dummies(loader: AssetBundleLoader, errors: Array[String]) -> void:
	for oid_v: Variant in loader.dummy_overrides.keys():
		var oid: int = int(oid_v)
		var orig_ov_v: Variant = _dict_get_id(loader.dummy_overrides, oid)
		var orig_ov: Dictionary = orig_ov_v if orig_ov_v is Dictionary else {}
		var cur: int = oid
		var seen: Dictionary = {}
		var depth: int = 0
		var resolved_base_id: int = 0
		while true:
			if seen.has(cur):
				errors.append("dummy_cycle:%d" % oid)
				break
			seen[cur] = true
			var ov_v: Variant = _dict_get_id(loader.dummy_overrides, cur)
			if not (ov_v is Dictionary):
				break
			var ov: Dictionary = ov_v
			var parent_id: int = int(ov.get("parent_id", 0))
			if parent_id <= 0:
				errors.append("dummy_invalid_parent:%d->%d" % [oid, parent_id])
				break
			var in_base: bool = _dict_has_id(loader.base_objects, parent_id)
			var in_dummy: bool = _dict_has_id(loader.dummy_overrides, parent_id)
			if not in_base and not in_dummy:
				errors.append("dummy_missing_parent:%d->%d" % [oid, parent_id])
				break
			depth += 1
			if depth > MAX_DEPTH:
				errors.append("dummy_depth_exceeded:%d" % oid)
				break
			if in_base:
				resolved_base_id = parent_id
				break
			cur = parent_id
		if resolved_base_id > 0:
			var hidden_v: Variant = orig_ov.get("hidden_layer_indices", [])
			if hidden_v is Array:
				var hidden_arr: Array = hidden_v
				if not hidden_arr.is_empty():
					var base_v: Variant = _dict_get_id(loader.base_objects, resolved_base_id)
					var base_obj: Dictionary = base_v if base_v is Dictionary else {}
					var layers_v: Variant = base_obj.get("layers", [])
					var layer_count: int = 0
					if layers_v is Array:
						var layers_arr: Array = layers_v
						layer_count = layers_arr.size()
					for idx_v: Variant in hidden_arr:
						var idx: int = int(idx_v)
						if idx < 0 or idx >= layer_count:
							errors.append("dummy_hidden_layer_oob:%d:%d" % [oid, idx])


static func _check_atlas_pages(loader: AssetBundleLoader, assets_root: String, errors: Array[String]) -> void:
	for i: int in range(loader.atlas_pages.size()):
		var rel: String = str(loader.atlas_pages[i])
		if rel == "" or not FileAccess.file_exists(assets_root.path_join(rel)):
			errors.append("atlas_page_missing:%d:%s" % [i, rel])


static func _check_atlas_entries(loader: AssetBundleLoader, errors: Array[String]) -> void:
	for sid_v: Variant in loader.atlas_entries.keys():
		var entry_v: Variant = loader.atlas_entries[sid_v]
		if not (entry_v is Dictionary):
			errors.append("atlas_entry_invalid:%s" % str(sid_v))
			continue
		var entry: Dictionary = entry_v
		var page_idx: int = int(entry.get("atlas_index", entry.get("page", -1)))
		if page_idx < 0 or page_idx >= loader.atlas_pages.size():
			errors.append("atlas_entry_page_oob:%s:%d" % [str(sid_v), page_idx])
		var w: float = float(entry.get("width", entry.get("w", 0.0)))
		var h: float = float(entry.get("height", entry.get("h", 0.0)))
		if w <= 0.0 or h <= 0.0:
			errors.append("atlas_entry_size_invalid:%s" % str(sid_v))


static func _check_sprite_refs(loader: AssetBundleLoader, errors: Array[String]) -> void:
	for oid_v: Variant in loader.base_objects.keys():
		var obj_v: Variant = loader.base_objects[oid_v]
		if not (obj_v is Dictionary):
			continue
		var obj: Dictionary = obj_v
		var layers_v: Variant = obj.get("layers", [])
		if not (layers_v is Array):
			continue
		var layers: Array = layers_v
		for layer_v: Variant in layers:
			if not (layer_v is Dictionary):
				continue
			var layer: Dictionary = layer_v
			var sid: int = int(layer.get("sprite_id", 0))
			if sid > 0 and not _dict_has_id(loader.sprites, sid):
				errors.append("sprite_missing:%d:%d" % [int(oid_v), sid])


static func _check_ground_textures(loader: AssetBundleLoader, assets_root: String, errors: Array[String]) -> void:
	for biome_v: Variant in loader.ground_textures.keys():
		var rel: String = str(loader.ground_textures[biome_v])
		if rel == "" or not FileAccess.file_exists(assets_root.path_join(rel)):
			errors.append("ground_texture_missing:%s:%s" % [str(biome_v), rel])


static func _check_sounds(loader: AssetBundleLoader, assets_root: String, errors: Array[String]) -> void:
	for sid_v: Variant in loader.sounds.keys():
		var meta_v: Variant = loader.sounds[sid_v]
		if not (meta_v is Dictionary):
			continue
		var meta: Dictionary = meta_v
		var rel: String = str(meta.get("rel_path", ""))
		if rel == "":
			errors.append("sound_empty_path:%s" % str(sid_v))
		elif not FileAccess.file_exists(assets_root.path_join(rel)):
			errors.append("sound_file_missing:%s:%s" % [str(sid_v), rel])


static func _check_animations(
	loader: AssetBundleLoader, anim_loader: AnimLoaderScript, errors: Array[String]
) -> void:
	if anim_loader == null or not anim_loader.loaded:
		return
	for key_v: Variant in anim_loader._by_obj_type.keys():
		var bucket_v: Variant = anim_loader._by_obj_type[key_v]
		if not (bucket_v is Array):
			continue
		var bucket: Array = bucket_v
		for ad_v: Variant in bucket:
			if not (ad_v is Dictionary):
				continue
			var ad: Dictionary = ad_v
			var oid: int = int(ad.get("object_id", 0))
			if oid <= 0 or (not _dict_has_id(loader.base_objects, oid) and not _dict_has_id(loader.dummy_overrides, oid)):
				errors.append("anim_missing_object:%d" % oid)
			var tracks_v: Variant = ad.get("sprite_tracks", null)
			if not (tracks_v is Array):
				errors.append("anim_invalid_tracks:%d" % oid)
				continue
			var tracks: Array = tracks_v
			for ti: int in range(tracks.size()):
				var tr_v: Variant = tracks[ti]
				if tr_v is Array:
					var tr_arr: Array = tr_v
					if tr_arr.size() != AnimLoaderScript.EXPECTED_TRACK_FIELD_COUNT:
						errors.append("anim_track_length_invalid:%d:%d" % [oid, ti])
				else:
					errors.append("anim_track_invalid:%d:%d" % [oid, ti])


static func format_report(result: Dictionary) -> Array[String]:
	var lines: Array[String] = []
	var stats_v: Variant = result.get("stats", {})
	var stats: Dictionary = stats_v if stats_v is Dictionary else {}
	for k_v: Variant in stats.keys():
		lines.append("%s: %s" % [str(k_v), str(stats[k_v])])
	var errs_v: Variant = result.get("errors", [])
	var errs: Array = errs_v if errs_v is Array else []
	lines.append("errors: %d" % errs.size())
	for e_v: Variant in errs:
		lines.append("  ! " + str(e_v))
	return lines
