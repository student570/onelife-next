@tool
class_name AnimationBundleLoader
extends RefCounted
## Runtime loader for client_animations.msgpack (CompactAnimationDef 23-float64 tracks).

const EXPECTED_SCHEMA_VERSION: int = 1
const EXPECTED_TRACK_SCHEMA_VERSION: int = 1
const EXPECTED_TRACK_FIELD_COUNT: int = 23
const MAX_INHERITANCE_DEPTH: int = 8

var loaded: bool = false
var data_version: int = 0
var _by_obj_type: Dictionary = {}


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


func load_animations(anim_path: String) -> Dictionary:
	_by_obj_type.clear()
	data_version = 0
	loaded = false

	if not FileAccess.file_exists(anim_path):
		return {"ok": false, "error": "animations_not_found:" + anim_path}
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(anim_path)
	if raw.is_empty():
		return {"ok": false, "error": "empty_animations:" + anim_path}
	var dec: MsgPack.DecodeResult = MsgPack.decode(raw)
	if not dec.ok:
		return {"ok": false, "error": "animations_decode_failed:" + dec.error}
	if typeof(dec.value) != TYPE_DICTIONARY:
		return {"ok": false, "error": "animations_must_be_map"}

	var root: Dictionary = dec.value
	var schema_ver: int = int(root.get("schema_version", -1))
	if schema_ver != EXPECTED_SCHEMA_VERSION:
		return {"ok": false, "error": "schema_version_mismatch:%d" % schema_ver}
	var track_ver: int = int(root.get("track_schema_version", -1))
	if track_ver != EXPECTED_TRACK_SCHEMA_VERSION:
		return {"ok": false, "error": "track_schema_version_mismatch:%d" % track_ver}
	var field_order: Array = _to_arr(root.get("track_field_order", []))
	if field_order.size() != EXPECTED_TRACK_FIELD_COUNT:
		return {"ok": false, "error": "track_field_order_size_mismatch:%d" % field_order.size()}

	data_version = int(root.get("data_version", 0))
	var anims: Array = _to_arr(root.get("animations", []))
	for a_v: Variant in anims:
		var ad: Dictionary = _to_dict(a_v)
		if ad.is_empty():
			continue
		var oid: int = int(ad.get("object_id", 0))
		var atype: int = int(ad.get("anim_type", 0))
		var key: String = "%d:%d" % [oid, atype]
		if not _by_obj_type.has(key):
			_by_obj_type[key] = []
		var bucket: Array = _to_arr(_by_obj_type[key])
		bucket.append(ad)
	loaded = true
	return {
		"ok": true,
		"data_version": data_version,
		"anim_count": anims.size(),
	}


func get_animation(
	object_id: int,
	anim_type: int,
	catalog_loader: AssetBundleLoader = null,
	extra_index: int = -1,
) -> Dictionary:
	# Pass 1: if extra_index >= 0, walk full inheritance chain for exact extra_index match first.
	if extra_index >= 0:
		var cur_ex: int = object_id
		var vis_ex: Dictionary = {}
		for _d: int in range(MAX_INHERITANCE_DEPTH + 1):
			if cur_ex <= 0 or vis_ex.has(cur_ex):
				break
			vis_ex[cur_ex] = true
			var key_ex: String = "%d:%d" % [cur_ex, anim_type]
			if _by_obj_type.has(key_ex):
				var bucket_ex: Array = _to_arr(_by_obj_type[key_ex])
				for item_v: Variant in bucket_ex:
					var item: Dictionary = _to_dict(item_v)
					if int(item.get("extra_index", -1)) == extra_index:
						return item
			if catalog_loader == null or not catalog_loader.dummy_overrides.has(cur_ex):
				break
			var ov_ex: Dictionary = _to_dict(catalog_loader.dummy_overrides[cur_ex])
			cur_ex = int(ov_ex.get("parent_id", 0))

	# Pass 2: fallback to first animation along inheritance chain.
	var cur_id: int = object_id
	var visited: Dictionary = {}
	for _depth: int in range(MAX_INHERITANCE_DEPTH + 1):
		if cur_id <= 0 or visited.has(cur_id):
			break
		visited[cur_id] = true
		var key: String = "%d:%d" % [cur_id, anim_type]
		if _by_obj_type.has(key):
			var bucket: Array = _to_arr(_by_obj_type[key])
			if not bucket.is_empty():
				return _to_dict(bucket[0])
		if catalog_loader == null or not catalog_loader.dummy_overrides.has(cur_id):
			break
		var ov: Dictionary = _to_dict(catalog_loader.dummy_overrides[cur_id])
		cur_id = int(ov.get("parent_id", 0))
	return {}


func has_animation(object_id: int, anim_type: int, catalog_loader: AssetBundleLoader = null) -> bool:
	return not get_animation(object_id, anim_type, catalog_loader).is_empty()


func get_animation_count() -> int:
	return _by_obj_type.size()
