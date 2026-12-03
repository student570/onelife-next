@tool
class_name AnimationBundleLoader
extends RefCounted
## Runtime loader for client_animations.msgpack (CompactAnimationDef 23-float64 tracks).

const EXPECTED_SCHEMA_VERSION: int = 1
const EXPECTED_TRACK_SCHEMA_VERSION: int = 1
const EXPECTED_TRACK_FIELD_COUNT: int = 23
const MAX_INHERITANCE_DEPTH: int = 8
const ASSET_BUNDLE_MAX_NODES: int = 8000000
const EXPECTED_TRACK_FIELD_ORDER: Array[String] = [
	"offset_x",
	"offset_y",
	"start_pause_sec",
	"x_osc_per_sec",
	"x_amp",
	"x_phase",
	"y_osc_per_sec",
	"y_amp",
	"y_phase",
	"rot_center_x",
	"rot_center_y",
	"rot_per_sec",
	"rot_phase",
	"rock_osc_per_sec",
	"rock_amp",
	"rock_phase",
	"duration_sec",
	"pause_sec",
	"fade_osc_per_sec",
	"fade_hardness",
	"fade_min",
	"fade_max",
	"fade_phase",
]

var loaded: bool = false
var data_version: int = 0
var _by_obj_type: Dictionary = {}
var _query_cache: Dictionary = {}
var _total_anim_count: int = 0


static func _to_dict(v: Variant) -> Dictionary:
	if v is Dictionary:
		var d: Dictionary = v
		return d
	return {}


static func _to_arr(v: Variant) -> Array:
	if v is Array:
		var a: Array = v
		return a
	return []


static func _is_valid_int_field(raw: Variant) -> bool:
	match typeof(raw):
		TYPE_INT:
			return true
		TYPE_FLOAT:
			var fv: float = raw
			return not is_nan(fv) and not is_inf(fv)
		TYPE_STRING:
			return String(raw).strip_edges().is_valid_int()
		_:
			return false


static func _to_int_safe(raw: Variant, fallback: int) -> int:
	match typeof(raw):
		TYPE_INT:
			var iv: int = raw
			return iv
		TYPE_FLOAT:
			var fv: float = raw
			if is_nan(fv) or is_inf(fv):
				return fallback
			return int(fv)
		TYPE_BOOL:
			var bv: bool = raw
			return 1 if bv else 0
		TYPE_STRING:
			var sv: String = String(raw).strip_edges()
			if sv.is_valid_int():
				return int(sv)
			return fallback
		_:
			return fallback


static func _is_valid_numeric_track(track_v: Variant) -> bool:
	if track_v is PackedFloat32Array:
		var pf32: PackedFloat32Array = track_v
		if pf32.size() < EXPECTED_TRACK_FIELD_COUNT:
			return false
		for v: float in pf32:
			if is_nan(v) or is_inf(v):
				return false
		return true
	if track_v is PackedFloat64Array:
		var pf64: PackedFloat64Array = track_v
		if pf64.size() < EXPECTED_TRACK_FIELD_COUNT:
			return false
		for v: float in pf64:
			if is_nan(v) or is_inf(v):
				return false
		return true
	if track_v is PackedInt32Array:
		var pi32: PackedInt32Array = track_v
		return pi32.size() >= EXPECTED_TRACK_FIELD_COUNT
	if track_v is PackedInt64Array:
		var pi64: PackedInt64Array = track_v
		return pi64.size() >= EXPECTED_TRACK_FIELD_COUNT
	if not (track_v is Array):
		return false
	var arr: Array = track_v
	if arr.size() < EXPECTED_TRACK_FIELD_COUNT:
		return false
	for elem: Variant in arr:
		var t: int = typeof(elem)
		if t == TYPE_INT:
			continue
		if t == TYPE_FLOAT:
			var fv: float = elem
			if is_nan(fv) or is_inf(fv):
				return false
			continue
		return false
	return true


func _get_dummy_override(catalog_loader: AssetBundleLoader, oid: int) -> Dictionary:
	if catalog_loader == null:
		return {}
	if catalog_loader.dummy_overrides.has(oid):
		return _to_dict(catalog_loader.dummy_overrides[oid])
	var ks: String = str(oid)
	if catalog_loader.dummy_overrides.has(ks):
		return _to_dict(catalog_loader.dummy_overrides[ks])
	return {}


static func decode_animations_payload(anim_path: String) -> Dictionary:
	## Thread-safe off-main-thread file read + MsgPack decode + pure data indexing.
	if not FileAccess.file_exists(anim_path):
		return {"ok": false, "error": "animations_not_found:" + anim_path}
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(anim_path)
	if raw.is_empty():
		return {"ok": false, "error": "empty_animations:" + anim_path}
	var dec: MsgPack.DecodeResult = MsgPack.decode(raw, MsgPack.DEFAULT_MAX_DEPTH, ASSET_BUNDLE_MAX_NODES)
	if not dec.ok:
		return {"ok": false, "error": "animations_decode_failed:" + dec.error}
	if typeof(dec.value) != TYPE_DICTIONARY:
		return {"ok": false, "error": "animations_must_be_map"}

	var root: Dictionary = dec.value
	var raw_schema_ver: Variant = root.get("schema_version", -1)
	if not _is_valid_int_field(raw_schema_ver):
		return {"ok": false, "error": "invalid_schema_version_type"}
	var schema_ver: int = _to_int_safe(raw_schema_ver, -1)
	if schema_ver != EXPECTED_SCHEMA_VERSION:
		return {"ok": false, "error": "schema_version_mismatch:%d" % schema_ver}
	var raw_track_ver: Variant = root.get("track_schema_version", -1)
	if not _is_valid_int_field(raw_track_ver):
		return {"ok": false, "error": "invalid_track_schema_version_type"}
	var track_ver: int = _to_int_safe(raw_track_ver, -1)
	if track_ver != EXPECTED_TRACK_SCHEMA_VERSION:
		return {"ok": false, "error": "track_schema_version_mismatch:%d" % track_ver}
	var field_order: Array = _to_arr(root.get("track_field_order", []))
	if field_order.size() != EXPECTED_TRACK_FIELD_COUNT:
		return {"ok": false, "error": "track_field_order_size_mismatch:%d" % field_order.size()}
	for fi: int in range(EXPECTED_TRACK_FIELD_COUNT):
		if str(field_order[fi]) != EXPECTED_TRACK_FIELD_ORDER[fi]:
			return {
				"ok": false,
				"error": "track_field_order_mismatch:%d:%s!=%s" % [fi, str(field_order[fi]), EXPECTED_TRACK_FIELD_ORDER[fi]],
			}

	var raw_data_ver: Variant = root.get("data_version", 0)
	if root.has("data_version") and not _is_valid_int_field(raw_data_ver):
		return {"ok": false, "error": "invalid_data_version_type"}
	var parsed_data_version: int = _to_int_safe(raw_data_ver, 0)
	var by_obj_type: Dictionary = {}
	var total_count: int = 0
	var anims_raw: Variant = root.get("animations", [])
	if root.has("animations") and not (anims_raw is Array):
		return {"ok": false, "error": "animations_field_not_array"}
	var anims: Array = _to_arr(anims_raw)
	for a_v: Variant in anims:
		var ad: Dictionary = _to_dict(a_v)
		if ad.is_empty():
			continue
		var raw_oid: Variant = ad.get("object_id", 0)
		if not _is_valid_int_field(raw_oid):
			return {"ok": false, "error": "invalid_object_id_type"}
		var oid: int = _to_int_safe(raw_oid, 0)
		if oid <= 0:
			continue
		var tracks_v: Variant = ad.get("sprite_tracks", null)
		if not (tracks_v is Array):
			return {"ok": false, "error": "invalid_sprite_tracks_type"}
		var tracks_arr: Array = tracks_v
		for tr_v: Variant in tracks_arr:
			if not _is_valid_numeric_track(tr_v):
				return {"ok": false, "error": "invalid_sprite_track_values"}
		var raw_atype: Variant = ad.get("anim_type", 0)
		if ad.has("anim_type") and not _is_valid_int_field(raw_atype):
			return {"ok": false, "error": "invalid_anim_type"}
		var atype: int = _to_int_safe(raw_atype, 0)
		var key: String = "%d:%d" % [oid, atype]
		if not by_obj_type.has(key):
			by_obj_type[key] = []
		var bucket: Array = _to_arr(by_obj_type[key])
		bucket.append(ad)
		total_count += 1
	return {
		"ok": true,
		"data_version": parsed_data_version,
		"anim_count": total_count,
		"by_obj_type": by_obj_type,
	}


func apply_decoded_animations(payload: Dictionary) -> Dictionary:
	_by_obj_type.clear()
	_query_cache.clear()
	_total_anim_count = 0
	data_version = 0
	loaded = false
	if not bool(payload.get("ok", false)):
		return {"ok": false, "error": str(payload.get("error", "animations_decode_failed"))}
	data_version = _to_int_safe(payload.get("data_version", 0), 0)
	_by_obj_type = _to_dict(payload.get("by_obj_type", {}))
	_total_anim_count = _to_int_safe(payload.get("anim_count", 0), 0)
	loaded = true
	return {
		"ok": true,
		"data_version": data_version,
		"anim_count": _total_anim_count,
	}


func load_animations(anim_path: String) -> Dictionary:
	var payload: Dictionary = AnimationBundleLoader.decode_animations_payload(anim_path)
	return apply_decoded_animations(payload)


func get_animation(
	object_id: int,
	anim_type: int,
	catalog_loader: AssetBundleLoader = null,
	extra_index: int = -1,
	allow_extra_fallback: bool = true,
) -> Dictionary:
	var cache_key: String = "%d:%d:%d:%d:%d" % [
		object_id,
		anim_type,
		extra_index,
		1 if allow_extra_fallback else 0,
		catalog_loader.get_instance_id() if catalog_loader != null else 0,
	]
	if _query_cache.has(cache_key):
		return _to_dict(_query_cache[cache_key])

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
					if _to_int_safe(item.get("extra_index", -1), -1) == extra_index:
						_query_cache[cache_key] = item
						return item
			var ov_ex: Dictionary = _get_dummy_override(catalog_loader, cur_ex)
			if ov_ex.is_empty():
				break
			cur_ex = _to_int_safe(ov_ex.get("parent_id", 0), 0)
		if not allow_extra_fallback:
			_query_cache[cache_key] = {}
			return {}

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
				var found_item: Dictionary = _to_dict(bucket[0])
				_query_cache[cache_key] = found_item
				return found_item
		var ov: Dictionary = _get_dummy_override(catalog_loader, cur_id)
		if ov.is_empty():
			break
		cur_id = _to_int_safe(ov.get("parent_id", 0), 0)
	_query_cache[cache_key] = {}
	return {}


func has_animation(object_id: int, anim_type: int, catalog_loader: AssetBundleLoader = null) -> bool:
	return not get_animation(object_id, anim_type, catalog_loader).is_empty()


func get_animation_count() -> int:
	return _total_anim_count
