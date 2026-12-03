@tool
class_name AssetBundleLoader
extends RefCounted
## Runtime loader for client_catalog.msgpack + AtlasTexture + PNG ImageTextures + ClientDummyOverride.
## Uses FileAccess.get_file_as_bytes + load_png_from_buffer for PCK compatibility.

const MAX_INHERITANCE_DEPTH: int = 8
const ASSET_BUNDLE_MAX_NODES: int = 8000000
const FALLBACK_PALETTE_SLOTS: int = 64

signal catalog_load_progress(stage: String, progress: float)
signal catalog_load_completed(result: Dictionary)
signal animations_load_completed(result: Dictionary)
signal bundle_load_completed(result: Dictionary)


class _AsyncTaskSlot:
	extends RefCounted
	var task_id: int = -1
	var kind: String = ""
	var path: String = ""
	var assets_root: String = ""
	var bundle_id: int = 0
	var stage: String = "queued"
	var progress: float = 0.0
	var last_emitted_stage: String = ""
	var done: bool = false
	var payload: Dictionary = {}
	var mutex: Mutex = Mutex.new()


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
var music: Dictionary = {}
var catalog_generation: int = 0
var i18n_objects_chinese: Dictionary = {}
var transitions: Array = []
var animations_bundle_path: String = ""
var animation_loader: AnimationBundleLoader = null

var _texture_cache: Dictionary = {}
var _sprite_cache: Dictionary = {}
var _atlas_page_cache: Dictionary = {}
var _ground_cache: Dictionary = {}
var _fallback_cache: Dictionary = {}
var _resolved_cache: Dictionary = {}
var _search_index: Array[Dictionary] = []
var _recipes_by_oid: Dictionary = {}
var _assets_root: String = ""
var _async_tasks: Array[_AsyncTaskSlot] = []
var _next_bundle_id: int = 1
var _active_bundles: Dictionary = {}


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


static func _normalize_int_keys(raw: Dictionary) -> Dictionary:
	var out: Dictionary = {}
	for k: Variant in raw.keys():
		if typeof(k) == TYPE_INT:
			out[int(k)] = raw[k]
		elif typeof(k) == TYPE_STRING and String(k).is_valid_int():
			out[int(String(k))] = raw[k]
		else:
			out[k] = raw[k]
	return out


func _ensure_animation_loader() -> AnimationBundleLoader:
	if animation_loader == null:
		animation_loader = AnimationBundleLoader.new()
	return animation_loader


func get_animation_loader() -> AnimationBundleLoader:
	return _ensure_animation_loader()


func get_assets_root() -> String:
	return _assets_root


func clear_runtime_texture_caches() -> void:
	_texture_cache.clear()
	_sprite_cache.clear()
	_atlas_page_cache.clear()
	_ground_cache.clear()
	_fallback_cache.clear()
	catalog_generation += 1


static func decode_catalog_payload(catalog_path: String, progress_slot: _AsyncTaskSlot = null) -> Dictionary:
	## Thread-safe off-main-thread file read + MsgPack decode + pure data normalization.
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
	var raw_music: Dictionary = _to_dict(root.get("music", {}))
	for mk: Variant in raw_music.keys():
		var rel_m: String = str(raw_music[mk]).strip_edges()
		if rel_m != "" and _is_safe_rel_path(rel_m):
			parsed_music[str(mk)] = rel_m
	var i18n_dict: Dictionary = _to_dict(root.get("i18n", {}))
	return {
		"ok": true,
		"schema_version": schema_ver,
		"data_version": int(root.get("data_version", 0)),
		"base_objects": _normalize_int_keys(_to_dict(root.get("base_objects", {}))),
		"dummy_overrides": _normalize_int_keys(_to_dict(root.get("dummy_overrides", {}))),
		"sprites": _normalize_int_keys(_to_dict(root.get("sprites", {}))),
		"atlas_entries": _normalize_int_keys(_to_dict(root.get("atlas_entries", {}))),
		"atlas_pages": _to_arr(root.get("atlas_pages", [])).duplicate(),
		"ground_textures": _normalize_int_keys(_to_dict(root.get("ground_textures", {}))),
		"sounds": _normalize_int_keys(_to_dict(root.get("sounds", {}))),
		"music": parsed_music,
		"i18n_objects_chinese": _normalize_int_keys(_to_dict(i18n_dict.get("objects_chinese", {}))),
		"transitions": _to_arr(root.get("transitions", [])).duplicate(),
	}


func _apply_decoded_catalog(payload: Dictionary, assets_root: String) -> Dictionary:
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
	music.clear()
	i18n_objects_chinese.clear()
	transitions.clear()
	schema_version = 0
	data_version = 0
	loaded = false

	if not bool(payload.get("ok", false)):
		return {"ok": false, "error": str(payload.get("error", "catalog_decode_failed"))}

	schema_version = int(payload.get("schema_version", 0))
	data_version = int(payload.get("data_version", 0))
	base_objects = _to_dict(payload.get("base_objects", {}))
	dummy_overrides = _to_dict(payload.get("dummy_overrides", {}))
	sprites = _to_dict(payload.get("sprites", {}))
	atlas_entries = _to_dict(payload.get("atlas_entries", {}))
	atlas_pages = _to_arr(payload.get("atlas_pages", []))
	ground_textures = _to_dict(payload.get("ground_textures", {}))
	sounds = _to_dict(payload.get("sounds", {}))
	music = _to_dict(payload.get("music", {}))
	i18n_objects_chinese = _to_dict(payload.get("i18n_objects_chinese", {}))
	transitions = _to_arr(payload.get("transitions", []))
	loaded = true
	catalog_generation += 1

	_build_search_and_recipe_indices()

	return {
		"ok": true,
		"schema_version": schema_version,
		"data_version": data_version,
		"base_count": base_objects.size(),
		"dummy_count": dummy_overrides.size(),
	}


func load_catalog(catalog_path: String, assets_root: String = "") -> Dictionary:
	var payload: Dictionary = AssetBundleLoader.decode_catalog_payload(catalog_path)
	return _apply_decoded_catalog(payload, assets_root)


func load_animations(anim_path: String) -> Dictionary:
	animations_bundle_path = anim_path
	return _ensure_animation_loader().load_animations(anim_path)


static func _worker_decode_catalog(slot: _AsyncTaskSlot) -> void:
	var payload: Dictionary = AssetBundleLoader.decode_catalog_payload(slot.path, slot)
	slot.mutex.lock()
	slot.payload = payload
	slot.stage = "decoded" if bool(payload.get("ok", false)) else "failed"
	slot.progress = 0.95
	slot.done = true
	slot.mutex.unlock()


static func _worker_decode_animations(slot: _AsyncTaskSlot) -> void:
	slot.mutex.lock()
	slot.stage = "decoding"
	slot.progress = 0.25
	slot.mutex.unlock()
	var payload: Dictionary = AnimationBundleLoader.decode_animations_payload(slot.path)
	slot.mutex.lock()
	slot.payload = payload
	slot.stage = "decoded" if bool(payload.get("ok", false)) else "failed"
	slot.progress = 0.95
	slot.done = true
	slot.mutex.unlock()


func _should_use_threaded(force_threaded: bool) -> bool:
	return force_threaded or DisplayServer.get_name() != "headless"


func _enqueue_catalog_task(catalog_path: String, assets_root: String, bundle_id: int) -> int:
	var slot: _AsyncTaskSlot = _AsyncTaskSlot.new()
	slot.kind = "catalog"
	slot.path = catalog_path
	slot.assets_root = assets_root
	slot.bundle_id = bundle_id
	slot.stage = "queued"
	slot.progress = 0.0
	slot.last_emitted_stage = "queued"
	catalog_load_progress.emit("queued", 0.0)
	var task_id: int = WorkerThreadPool.add_task(
		AssetBundleLoader._worker_decode_catalog.bind(slot),
		false,
		"AssetBundleLoader.catalog",
	)
	if task_id < 0:
		var fallback_res: Dictionary = load_catalog(catalog_path, assets_root)
		catalog_load_progress.emit("completed" if bool(fallback_res.get("ok", false)) else "failed", 1.0)
		catalog_load_completed.emit(fallback_res)
		_record_bundle_part(bundle_id, "catalog", fallback_res)
		return -1
	slot.task_id = task_id
	_async_tasks.append(slot)
	return task_id


func _enqueue_animations_task(anim_path: String, bundle_id: int) -> int:
	animations_bundle_path = anim_path
	var slot: _AsyncTaskSlot = _AsyncTaskSlot.new()
	slot.kind = "animations"
	slot.path = anim_path
	slot.bundle_id = bundle_id
	slot.stage = "queued"
	slot.progress = 0.0
	var task_id: int = WorkerThreadPool.add_task(
		AssetBundleLoader._worker_decode_animations.bind(slot),
		false,
		"AssetBundleLoader.animations",
	)
	if task_id < 0:
		var fallback_res: Dictionary = load_animations(anim_path)
		animations_load_completed.emit(fallback_res)
		_record_bundle_part(bundle_id, "animations", fallback_res)
		return -1
	slot.task_id = task_id
	_async_tasks.append(slot)
	return task_id


func load_catalog_async(catalog_path: String, assets_root: String = "", force_threaded: bool = false) -> int:
	if not _should_use_threaded(force_threaded):
		catalog_load_progress.emit("loading", 0.0)
		var res: Dictionary = load_catalog(catalog_path, assets_root)
		catalog_load_progress.emit("completed" if bool(res.get("ok", false)) else "failed", 1.0)
		catalog_load_completed.emit(res)
		return -1
	return _enqueue_catalog_task(catalog_path, assets_root, 0)


func load_animations_async(anim_path: String, force_threaded: bool = false) -> int:
	animations_bundle_path = anim_path
	if not _should_use_threaded(force_threaded):
		var res: Dictionary = load_animations(anim_path)
		animations_load_completed.emit(res)
		return -1
	return _enqueue_animations_task(anim_path, 0)


func load_bundle_async(
	catalog_path: String,
	anim_path: String,
	assets_root: String = "",
	force_threaded: bool = false,
) -> void:
	if not _should_use_threaded(force_threaded):
		catalog_load_progress.emit("loading", 0.0)
		var cat_res: Dictionary = load_catalog(catalog_path, assets_root)
		catalog_load_progress.emit("completed" if bool(cat_res.get("ok", false)) else "failed", 1.0)
		catalog_load_completed.emit(cat_res)
		var anim_res: Dictionary = load_animations(anim_path)
		animations_load_completed.emit(anim_res)
		bundle_load_completed.emit({
			"ok": bool(cat_res.get("ok", false)) and bool(anim_res.get("ok", false)),
			"catalog": cat_res,
			"animations": anim_res,
		})
		return
	var bid: int = _next_bundle_id
	_next_bundle_id += 1
	_active_bundles[bid] = {
		"catalog_done": false,
		"anim_done": false,
		"catalog_result": {},
		"anim_result": {},
	}
	var _cat_tid: int = _enqueue_catalog_task(catalog_path, assets_root, bid)
	var _anim_tid: int = _enqueue_animations_task(anim_path, bid)


func _record_bundle_part(bundle_id: int, kind: String, result: Dictionary) -> void:
	if bundle_id <= 0 or not _active_bundles.has(bundle_id):
		return
	var bstate: Dictionary = _to_dict(_active_bundles[bundle_id])
	if kind == "catalog":
		bstate["catalog_done"] = true
		bstate["catalog_result"] = result
	elif kind == "animations":
		bstate["anim_done"] = true
		bstate["anim_result"] = result
	_active_bundles[bundle_id] = bstate
	if bool(bstate.get("catalog_done", false)) and bool(bstate.get("anim_done", false)):
		var _erased: bool = _active_bundles.erase(bundle_id)
		var cat_r: Dictionary = _to_dict(bstate.get("catalog_result", {}))
		var anim_r: Dictionary = _to_dict(bstate.get("anim_result", {}))
		bundle_load_completed.emit({
			"ok": bool(cat_r.get("ok", false)) and bool(anim_r.get("ok", false)),
			"catalog": cat_r,
			"animations": anim_r,
		})


func _commit_completed_slot(slot: _AsyncTaskSlot) -> void:
	slot.mutex.lock()
	var payload: Dictionary = slot.payload
	slot.payload = {}
	slot.mutex.unlock()
	if slot.kind == "catalog":
		var res: Dictionary = _apply_decoded_catalog(payload, slot.assets_root)
		catalog_load_progress.emit("completed" if bool(res.get("ok", false)) else "failed", 1.0)
		catalog_load_completed.emit(res)
		_record_bundle_part(slot.bundle_id, "catalog", res)
	elif slot.kind == "animations":
		var res_a: Dictionary = _ensure_animation_loader().apply_decoded_animations(payload)
		animations_load_completed.emit(res_a)
		_record_bundle_part(slot.bundle_id, "animations", res_a)


func poll_async_tasks() -> int:
	if _async_tasks.is_empty():
		return 0
	var remaining: Array[_AsyncTaskSlot] = []
	var completed: Array[_AsyncTaskSlot] = []
	for slot: _AsyncTaskSlot in _async_tasks:
		if slot.task_id >= 0 and WorkerThreadPool.is_task_completed(slot.task_id):
			var _wait_err: Error = WorkerThreadPool.wait_for_task_completion(slot.task_id)
			slot.task_id = -1
			completed.append(slot)
		else:
			if slot.kind == "catalog":
				slot.mutex.lock()
				var cur_stage: String = slot.stage
				var cur_prog: float = slot.progress
				slot.mutex.unlock()
				if cur_stage != slot.last_emitted_stage:
					slot.last_emitted_stage = cur_stage
					catalog_load_progress.emit(cur_stage, cur_prog)
			remaining.append(slot)
	_async_tasks = remaining
	for done_slot: _AsyncTaskSlot in completed:
		_commit_completed_slot(done_slot)
	return _async_tasks.size()


func is_loading_async() -> bool:
	return not _async_tasks.is_empty()


func wait_all_async() -> void:
	while not _async_tasks.is_empty():
		var pending: Array[_AsyncTaskSlot] = _async_tasks.duplicate()
		_async_tasks.clear()
		for slot: _AsyncTaskSlot in pending:
			if slot.task_id >= 0:
				var _wait_err: Error = WorkerThreadPool.wait_for_task_completion(slot.task_id)
				slot.task_id = -1
			_commit_completed_slot(slot)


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
		var bobj: Dictionary = _to_dict(base_objects[oid_v])
		var btags: Dictionary = _to_dict(bobj.get("tags", {}))
		var raw_en_str: String = str(bobj.get("base_name", ""))
		if raw_en_str == "":
			raw_en_str = str(btags.get("base_name", ""))
		if raw_en_str == "":
			raw_en_str = str(bobj.get("name", ""))
		var raw_en: String = raw_en_str.to_lower()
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
		var dkind: String = str(ov.get("dummy_kind", ""))
		if bool(ov.get("is_variable_hidden", false)) or bool(ov.get("is_use_dummy", false)) or dkind == "use":
			continue
		seen_oids[oid] = true
		var ov_en_str: String = str(ov.get("base_name", ""))
		if ov_en_str == "":
			var resolved_ov: Dictionary = resolve_object(oid)
			ov_en_str = str(resolved_ov.get("base_name", ""))
		if ov_en_str == "":
			ov_en_str = str(ov.get("name", ""))
		var ov_en: String = ov_en_str.to_lower()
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
	if limit == 0 or not _recipes_by_oid.has(oid):
		return out
	var bucket: Array = _to_arr(_recipes_by_oid[oid])
	var count: int = bucket.size() if limit < 0 else mini(bucket.size(), limit)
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
		var has_use_appear: bool = false
		if int(bdef.get("num_uses", 1)) > 1 and bdef.has("layers"):
			var raw_layers: Array = _to_arr(bdef["layers"])
			for lv: Variant in raw_layers:
				var ld: Dictionary = _to_dict(lv)
				if bool(ld.get("use_appear", false)) and not bool(ld.get("skip_drawing", false)):
					has_use_appear = true
					break
		var needs_slots_locked: bool = not bdef.has("slots_locked")
		if has_use_appear or needs_slots_locked:
			out_base = bdef.duplicate(true)
			if needs_slots_locked:
				var btags: Dictionary = _to_dict(out_base.get("tags", {}))
				out_base["slots_locked"] = bool(btags.get("slots_locked", false))
			if has_use_appear:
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


func get_music_paths() -> Array[String]:
	var out: Array[String] = []
	var seen: Dictionary = {}
	for mk: Variant in music.keys():
		var p: String = str(music[mk]).strip_edges()
		if p != "" and not seen.has(p):
			seen[p] = true
			out.append(p)
	out.sort()
	return out


func get_sprite_scale(sprite_id: int) -> float:
	if atlas_entries.has(sprite_id):
		var entry: Dictionary = _to_dict(atlas_entries[sprite_id])
		if entry.has("scale"):
			var sc: float = float(entry.get("scale", 1.0))
			if sc > 0.0:
				return sc
	var smeta: Dictionary = get_sprite_meta(sprite_id)
	if smeta.has("hd_scale"):
		var hs: float = float(smeta.get("hd_scale", 1.0))
		if hs > 0.0:
			return hs
	return 1.0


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
