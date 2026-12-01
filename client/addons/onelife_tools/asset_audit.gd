@tool
class_name AssetAudit
extends RefCounted
## Read-only structural audit of a loaded client catalog (+ optional animation bundle).

const AnimLoaderScript = preload("res://scripts/assets/animation_bundle_loader.gd")

const MAX_DEPTH: int = 8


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
	stats["schema_version"] = GeneratedProtocol.ASSET_SCHEMA_VERSION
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
	_check_sprite_refs(loader, errors)
	_check_sounds(loader, assets_root, errors)
	return {"stats": stats, "errors": errors}


static func _check_dummies(loader: AssetBundleLoader, errors: Array[String]) -> void:
	for oid_v: Variant in loader.dummy_overrides.keys():
		var oid: int = int(oid_v)
		var cur: int = oid
		var seen: Dictionary = {}
		var depth: int = 0
		while true:
			if seen.has(cur):
				errors.append("dummy_cycle:%d" % oid)
				break
			seen[cur] = true
			var ov_v: Variant = loader.dummy_overrides.get(cur, null)
			if not (ov_v is Dictionary):
				break
			var ov: Dictionary = ov_v
			var parent_id: int = int(ov.get("parent_id", 0))
			if not loader.base_objects.has(parent_id) and not loader.dummy_overrides.has(parent_id):
				errors.append("dummy_missing_parent:%d->%d" % [oid, parent_id])
				break
			depth += 1
			if depth > MAX_DEPTH:
				errors.append("dummy_depth_exceeded:%d" % oid)
				break
			cur = parent_id


static func _check_atlas_pages(loader: AssetBundleLoader, assets_root: String, errors: Array[String]) -> void:
	for i: int in range(loader.atlas_pages.size()):
		var rel: String = str(loader.atlas_pages[i])
		if rel == "" or not FileAccess.file_exists(assets_root.path_join(rel)):
			errors.append("atlas_page_missing:%d:%s" % [i, rel])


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
			if sid > 0 and not loader.sprites.has(sid) and not loader.sprites.has(str(sid)):
				errors.append("sprite_missing:%d:%d" % [int(oid_v), sid])


static func _check_sounds(loader: AssetBundleLoader, assets_root: String, errors: Array[String]) -> void:
	for sid_v: Variant in loader.sounds.keys():
		var meta_v: Variant = loader.sounds[sid_v]
		if not (meta_v is Dictionary):
			continue
		var meta: Dictionary = meta_v
		var rel: String = str(meta.get("rel_path", ""))
		if rel != "" and not FileAccess.file_exists(assets_root.path_join(rel)):
			errors.append("sound_file_missing:%s:%s" % [str(sid_v), rel])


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
