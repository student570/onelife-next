@tool
class_name AssetBundleLoader
extends RefCounted
## Runtime loader for client_catalog.msgpack + AtlasTexture + PNG ImageTextures + ClientDummyOverride.
## Uses FileAccess.get_file_as_bytes + load_png_from_buffer for PCK compatibility.

const MAX_INHERITANCE_DEPTH: int = 8
const ASSET_BUNDLE_MAX_NODES: int = 8000000
const FALLBACK_PALETTE_SLOTS: int = 64
const MAX_ICON_CACHE_ENTRIES: int = 512
const ICON_BASE_SIZE: int = 36

signal catalog_load_progress(stage: String, progress: float)
signal catalog_load_completed(result: Dictionary)
signal animations_load_completed(result: Dictionary)
signal bundle_load_completed(result: Dictionary)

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
var _icon_cache: Dictionary = {}
var _sprite_cache: Dictionary = {}
var _atlas_page_cache: Dictionary = {}
var _ground_cache: Dictionary = {}
var _fallback_cache: Dictionary = {}
var _resolved_cache: Dictionary = {}
var _search_index: Array[Dictionary] = []
var _recipes_by_oid: Dictionary = {}
var _assets_root: String = ""
var _async_tasks: Array[AssetAsyncLoader.TaskSlot] = []
var _next_bundle_id: int = 1
var _active_bundles: Dictionary = {}


static func _to_dict(v: Variant) -> Dictionary:
	return AssetCatalogParser.to_dict(v)


static func _to_arr(v: Variant) -> Array:
	return AssetCatalogParser.to_arr(v)


static func _normalize_int_keys(raw: Dictionary) -> Dictionary:
	return AssetCatalogParser.normalize_int_keys(raw)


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
	_icon_cache.clear()
	_sprite_cache.clear()
	_atlas_page_cache.clear()
	_ground_cache.clear()
	_fallback_cache.clear()
	catalog_generation += 1


static func decode_catalog_payload(catalog_path: String, progress_slot: AssetAsyncLoader.TaskSlot = null) -> Dictionary:
	return AssetCatalogParser.decode_catalog_payload(catalog_path, progress_slot)


func _apply_decoded_catalog(payload: Dictionary, assets_root: String) -> Dictionary:
	_assets_root = assets_root
	clear_runtime_texture_caches()
	_resolved_cache = {}
	_search_index = []
	_recipes_by_oid = {}
	base_objects = {}
	dummy_overrides = {}
	sprites = {}
	atlas_entries = {}
	atlas_pages = []
	ground_textures = {}
	sounds = {}
	music = {}
	i18n_objects_chinese = {}
	transitions = []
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
	if bool(payload.get("prebuilt_indices", false)):
		var pre_search: Variant = payload.get("search_index", null)
		if pre_search is Array[Dictionary]:
			var typed_search: Array[Dictionary] = pre_search
			_search_index = typed_search
		else:
			for entry_v: Variant in _to_arr(pre_search):
				if entry_v is Dictionary:
					_search_index.append(entry_v)
		_recipes_by_oid = _to_dict(payload.get("recipes_by_oid", {}))
		var pre_resolved: Variant = payload.get("resolved_cache", null)
		if pre_resolved is Dictionary:
			_resolved_cache = pre_resolved
	else:
		_build_search_and_recipe_indices()
	return {
		"ok": true,
		"schema_version": schema_version,
		"data_version": data_version,
		"base_count": base_objects.size(),
		"dummy_count": dummy_overrides.size(),
	}


func load_catalog(catalog_path: String, assets_root: String = "") -> Dictionary:
	return _apply_decoded_catalog(AssetCatalogParser.decode_catalog_payload(catalog_path), assets_root)


func load_animations(anim_path: String) -> Dictionary:
	animations_bundle_path = anim_path
	return _ensure_animation_loader().load_animations(anim_path)


func load_catalog_async(catalog_path: String, assets_root: String = "", force_threaded: bool = false) -> int:
	if not AssetAsyncLoader.should_use_threaded(force_threaded):
		catalog_load_progress.emit("loading", 0.0)
		var res: Dictionary = load_catalog(catalog_path, assets_root)
		catalog_load_progress.emit("completed" if bool(res.get("ok", false)) else "failed", 1.0)
		catalog_load_completed.emit(res)
		return -1
	return AssetAsyncLoader.enqueue_catalog_task(self, _async_tasks, catalog_path, assets_root, 0)


func load_animations_async(anim_path: String, force_threaded: bool = false) -> int:
	animations_bundle_path = anim_path
	if not AssetAsyncLoader.should_use_threaded(force_threaded):
		var res: Dictionary = load_animations(anim_path)
		animations_load_completed.emit(res)
		return -1
	return AssetAsyncLoader.enqueue_animations_task(self, _async_tasks, anim_path, 0)


func load_bundle_async(
	catalog_path: String,
	anim_path: String,
	assets_root: String = "",
	force_threaded: bool = false,
) -> void:
	if not AssetAsyncLoader.should_use_threaded(force_threaded):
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
		"catalog_done": false, "anim_done": false, "catalog_result": {}, "anim_result": {},
	}
	var _cat_tid: int = AssetAsyncLoader.enqueue_catalog_task(self, _async_tasks, catalog_path, assets_root, bid)
	var _anim_tid: int = AssetAsyncLoader.enqueue_animations_task(self, _async_tasks, anim_path, bid)


func _record_bundle_part(bundle_id: int, kind: String, result: Dictionary) -> void:
	AssetAsyncLoader.record_bundle_part(self, _active_bundles, bundle_id, kind, result)


func poll_async_tasks() -> int:
	_async_tasks = AssetAsyncLoader.poll_tasks(self, _async_tasks)
	return _async_tasks.size()


func is_loading_async() -> bool:
	return not _async_tasks.is_empty()


func wait_all_async() -> void:
	AssetAsyncLoader.wait_all(self, _async_tasks)


func normalize_recipe_object_id(oid: int) -> int:
	return AssetRecipeIndex.normalize_recipe_object_id(oid, base_objects, dummy_overrides)


func _build_search_and_recipe_indices() -> void:
	AssetRecipeIndex.build_indices(self, _search_index, _recipes_by_oid)


func search_objects(query: String, limit: int = 24) -> Array[int]:
	return AssetRecipeIndex.search_objects(self, _search_index, query, limit)


func get_recipes_for(oid: int, limit: int = 16) -> Array[Dictionary]:
	return AssetRecipeIndex.get_recipes_for(self, _recipes_by_oid, oid, limit)


func get_structured_recipes(object_id: int) -> Dictionary:
	return AssetRecipeIndex.get_structured_recipes(self, _recipes_by_oid, object_id)


func get_object_display_name(object_id: int) -> String:
	var obj_def: Dictionary = resolve_object(object_id) if object_id > 0 else {}
	return AssetCatalogParser.get_object_display_name(object_id, i18n_objects_chinese, obj_def)


func get_body_part_indices(object_id: int) -> Dictionary:
	var obj_def: Dictionary = resolve_object(object_id)
	return {
		"head_indices": _to_arr(obj_def.get("head_indices", [])),
		"body_indices": _to_arr(obj_def.get("body_indices", [])),
		"back_foot_indices": _to_arr(obj_def.get("back_foot_indices", [])),
		"front_foot_indices": _to_arr(obj_def.get("front_foot_indices", [])),
	}


func register_animations_hook(animations_path: String) -> void:
	animations_bundle_path = animations_path


func resolve_object(object_id: int, visited: Dictionary = {}, depth: int = 0) -> Dictionary:
	return AssetCatalogParser.resolve_object(object_id, base_objects, dummy_overrides, _resolved_cache, visited, depth)


func get_object_texture(object_id: int) -> Texture2D:
	return AssetTextureStore.get_object_texture(self, _texture_cache, object_id)


static func _extract_layer_color(layer: Dictionary) -> Color:
	return AssetIconImageOps.extract_layer_color(layer)


static func _tint_image_inplace(img: Image, tint: Color) -> void:
	AssetIconImageOps.tint_image_inplace(img, tint)


func _store_icon_cache(cache_key: String, tex: Texture2D) -> void:
	AssetIconRenderer.store_icon_cache(_icon_cache, MAX_ICON_CACHE_ENTRIES, cache_key, tex)


static func _is_icon_layer_age_filtered(layer: Dictionary, render_age: float = 20.0) -> bool:
	return AssetIconImageOps.is_icon_layer_age_filtered(layer, render_age)


static func _rotate_image(src: Image, rot_rad: float) -> Image:
	return AssetIconImageOps.rotate_image(src, rot_rad)


static func _blend_additive_rect(dst: Image, src: Image, dx: int, dy: int) -> void:
	AssetIconImageOps.blend_additive_rect(dst, src, dx, dy)


static func _crop_and_fit_icon_image(src_img: Image, icon_size: int) -> ImageTexture:
	return AssetIconImageOps.crop_and_fit_icon_image(src_img, icon_size)


func _collect_icon_layers(layers: Array, allow_multiplicative: bool, target_size: int = ICON_BASE_SIZE) -> Dictionary:
	return AssetIconRenderer.collect_icon_layers(self, layers, allow_multiplicative, target_size)


func get_object_icon(object_id: int, size: int = 32) -> Texture2D:
	return AssetIconRenderer.get_object_icon(self, _icon_cache, object_id, size, ICON_BASE_SIZE, MAX_ICON_CACHE_ENTRIES)


func get_ground_texture(biome_id: int) -> Texture2D:
	return AssetTextureStore.get_ground_texture(self, _ground_cache, biome_id)


func get_music_paths() -> Array[String]:
	return AssetTextureStore.get_music_paths(music)


func get_sprite_scale(sprite_id: int) -> float:
	return AssetTextureStore.get_sprite_scale(self, sprite_id)


func get_sprite_meta(sprite_id: int) -> Dictionary:
	return AssetTextureStore.get_sprite_meta(sprites, sprite_id)


func get_sprite_texture(sprite_id: int) -> Texture2D:
	return _load_sprite_texture(sprite_id)


func _load_sprite_texture(sprite_id: int) -> Texture2D:
	return AssetTextureStore.load_sprite_texture(self, _sprite_cache, _assets_root, sprite_id)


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
	return AssetCatalogParser.is_safe_rel_path(rel_path)


func _load_png_texture(rel_path: String) -> Texture2D:
	return AssetTextureStore.load_png_texture(_assets_root, rel_path)


func _get_fallback_texture(object_id: int) -> Texture2D:
	return AssetTextureStore.get_fallback_texture(_fallback_cache, FALLBACK_PALETTE_SLOTS, object_id)
