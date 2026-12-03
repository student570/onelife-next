extends SceneTree
## Headless regression test for pure GDScript MsgPack background multithreaded async pipeline.


func _init() -> void:
	var ok: bool = _run_all()
	quit(0 if ok else 1)


func _write_bytes(path: String, data: PackedByteArray) -> bool:
	var f: FileAccess = FileAccess.open(path, FileAccess.WRITE)
	if f == null:
		push_error("Failed to open for write: " + path)
		return false
	f.store_buffer(data)
	f.close()
	return true


func _poll_until_idle(loader: AssetBundleLoader, timeout_ms: int = 120000) -> bool:
	var start_ms: int = Time.get_ticks_msec()
	while loader.is_loading_async():
		var remaining: int = loader.poll_async_tasks()
		if remaining == 0:
			break
		if Time.get_ticks_msec() - start_ms > timeout_ms:
			push_error("Timed out waiting for async tasks (remaining=%d)" % remaining)
			return false
		OS.delay_msec(5)
	return not loader.is_loading_async()


func _build_synthetic_fixtures(tmp_dir: String) -> Dictionary:
	var cat_dict: Dictionary = {
		"schema_version": GeneratedProtocol.ASSET_SCHEMA_VERSION,
		"data_version": 999,
		"base_objects": {
			101: {
				"id": 101,
				"base_name": "Locked Chest",
				"slots_locked": true,
				"num_uses": 1,
				"tags": {"slots_locked": true},
				"layers": [{"sprite_id": 1, "skip_drawing": false}],
			},
			102: {
				"id": 102,
				"base_name": "Open Basket",
				"slots_locked": false,
				"num_uses": 1,
				"tags": {"slots_locked": false},
				"layers": [{"sprite_id": 2, "skip_drawing": false}],
			},
			103: {
				"id": 103,
				"base_name": "Tag Locked Box",
				"num_uses": 1,
				"tags": {"slots_locked": true},
				"layers": [{"sprite_id": 1, "skip_drawing": false}],
			},
		},
		"dummy_overrides": {
			201: {
				"id": 201,
				"parent_id": 101,
				"base_name": "Inherited Locked Chest",
			},
			202: {
				"id": 202,
				"parent_id": 101,
				"base_name": "Unlocked Override Chest",
				"slots_locked": false,
			},
		},
		"sprites": {
			1: {"path": "1.png"},
			2: {"path": "2.png"},
		},
		"atlas_entries": {},
		"atlas_pages": [],
		"ground_textures": {},
		"sounds": {},
		"music": {"theme": "audio/theme.ogg"},
		"i18n": {"objects_chinese": {101: "锁定箱子"}},
		"transitions": [[101, 102, 101, 103]],
	}

	var track_vals: Array = []
	for i: int in range(AnimationBundleLoader.EXPECTED_TRACK_FIELD_COUNT):
		track_vals.append(float(i) * 0.25)

	var anim_dict: Dictionary = {
		"schema_version": AnimationBundleLoader.EXPECTED_SCHEMA_VERSION,
		"track_schema_version": AnimationBundleLoader.EXPECTED_TRACK_SCHEMA_VERSION,
		"track_field_order": AnimationBundleLoader.EXPECTED_TRACK_FIELD_ORDER.duplicate(),
		"data_version": 999,
		"animations": [
			{
				"object_id": 101,
				"anim_type": 0,
				"extra_index": -1,
				"sprite_tracks": [track_vals],
			},
			{
				"object_id": 102,
				"anim_type": 1,
				"extra_index": 0,
				"sprite_tracks": [track_vals],
			},
		],
	}

	var cat_enc: MsgPack.EncodeResult = MsgPack.encode(cat_dict)
	if not cat_enc.ok:
		push_error("Failed to encode synthetic catalog: " + cat_enc.error)
		return {}
	var anim_enc: MsgPack.EncodeResult = MsgPack.encode(anim_dict)
	if not anim_enc.ok:
		push_error("Failed to encode synthetic animations: " + anim_enc.error)
		return {}

	var cat_path: String = tmp_dir.path_join("synthetic_catalog.msgpack")
	var anim_path: String = tmp_dir.path_join("synthetic_animations.msgpack")
	var corrupt_path: String = tmp_dir.path_join("corrupt.msgpack")
	var corrupt_bytes: PackedByteArray = PackedByteArray([0xDF, 0x00, 0x00, 0x00, 0x05, 0xA3, 0x61])

	if not _write_bytes(cat_path, cat_enc.bytes):
		return {}
	if not _write_bytes(anim_path, anim_enc.bytes):
		return {}
	if not _write_bytes(corrupt_path, corrupt_bytes):
		return {}

	return {
		"cat_path": cat_path,
		"anim_path": anim_path,
		"corrupt_path": corrupt_path,
	}


func _test_concurrent_threaded_parity(cat_path: String, anim_path: String, tmp_dir: String) -> bool:
	var sync_loader: AssetBundleLoader = AssetBundleLoader.new()
	var sync_cat_res: Dictionary = sync_loader.load_catalog(cat_path, tmp_dir)
	var sync_anim_res: Dictionary = sync_loader.load_animations(anim_path)
	if not bool(sync_cat_res.get("ok", false)) or not bool(sync_anim_res.get("ok", false)):
		push_error("Sync reference load failed: %s / %s" % [str(sync_cat_res), str(sync_anim_res)])
		return false

	var async_loader: AssetBundleLoader = AssetBundleLoader.new()
	var cat_results: Array[Dictionary] = []
	var anim_results: Array[Dictionary] = []
	var progress_stages: Array[String] = []

	var _e: int = 0
	_e = async_loader.catalog_load_progress.connect(
		func(stage: String, _prog: float) -> void:
			progress_stages.append(stage)
	)
	_e = async_loader.catalog_load_completed.connect(
		func(res: Dictionary) -> void:
			cat_results.append(res)
	)
	_e = async_loader.animations_load_completed.connect(
		func(res: Dictionary) -> void:
			anim_results.append(res)
	)

	var tid_cat: int = async_loader.load_catalog_async(cat_path, tmp_dir, true)
	var tid_anim: int = async_loader.load_animations_async(anim_path, true)
	if tid_cat < 0 or tid_anim < 0:
		push_error("Expected non-negative WorkerThreadPool task IDs, got %d / %d" % [tid_cat, tid_anim])
		return false
	if not async_loader.is_loading_async():
		push_error("Expected is_loading_async() == true after enqueuing threaded tasks")
		return false

	if not _poll_until_idle(async_loader):
		async_loader.wait_all_async()
		return false

	if cat_results.size() != 1 or anim_results.size() != 1:
		push_error("Expected 1 catalog & 1 anim completion signal, got %d / %d" % [cat_results.size(), anim_results.size()])
		return false
	if progress_stages.is_empty() or progress_stages[progress_stages.size() - 1] != "completed":
		push_error("Expected completed progress stage, got: " + str(progress_stages))
		return false
	if cat_results[0] != sync_cat_res:
		push_error("Async catalog result mismatch: %s != %s" % [str(cat_results[0]), str(sync_cat_res)])
		return false
	if anim_results[0] != sync_anim_res:
		push_error("Async animations result mismatch: %s != %s" % [str(anim_results[0]), str(sync_anim_res)])
		return false

	var check_oids: Array[int] = [101, 102, 103, 201, 202]
	var expected_locked: Dictionary = {101: true, 102: false, 103: true, 201: true, 202: false}
	for oid: int in check_oids:
		var sdef: Dictionary = sync_loader.resolve_object(oid)
		var adef: Dictionary = async_loader.resolve_object(oid)
		if bool(adef.get("slots_locked", false)) != bool(expected_locked[oid]):
			push_error("Unexpected slots_locked for oid %d: %s" % [oid, str(adef.get("slots_locked"))])
			return false
		if bool(adef.get("slots_locked", false)) != bool(sdef.get("slots_locked", false)):
			push_error("Sync vs async slots_locked mismatch for oid %d" % oid)
			return false
		if str(adef.get("base_name", "")) != str(sdef.get("base_name", "")):
			push_error("Sync vs async base_name mismatch for oid %d" % oid)
			return false

	if async_loader.get_object_display_name(101) != sync_loader.get_object_display_name(101):
		push_error("i18n display name mismatch")
		return false
	if async_loader.get_animation_loader().get_animation_count() != sync_loader.get_animation_loader().get_animation_count():
		push_error("Animation count mismatch")
		return false
	var a_anim: Dictionary = async_loader.get_animation_loader().get_animation(101, 0, async_loader)
	var s_anim: Dictionary = sync_loader.get_animation_loader().get_animation(101, 0, sync_loader)
	if a_anim.is_empty() or int(a_anim.get("object_id", 0)) != int(s_anim.get("object_id", 0)):
		push_error("Decoded animation entry mismatch")
		return false

	async_loader.wait_all_async()
	return true


func _test_error_paths_threaded(corrupt_path: String, tmp_dir: String) -> bool:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var cat_results: Array[Dictionary] = []
	var anim_results: Array[Dictionary] = []
	var _e: int = 0
	_e = loader.catalog_load_completed.connect(func(r: Dictionary) -> void: cat_results.append(r))
	_e = loader.animations_load_completed.connect(func(r: Dictionary) -> void: anim_results.append(r))

	var missing_cat: String = tmp_dir.path_join("does_not_exist_catalog.msgpack")
	var missing_anim: String = tmp_dir.path_join("does_not_exist_animations.msgpack")

	var _t1: int = loader.load_catalog_async(missing_cat, tmp_dir, true)
	var _t2: int = loader.load_animations_async(missing_anim, true)
	var _t3: int = loader.load_catalog_async(corrupt_path, tmp_dir, true)
	var _t4: int = loader.load_animations_async(corrupt_path, true)

	if not _poll_until_idle(loader):
		loader.wait_all_async()
		return false

	if cat_results.size() != 2 or anim_results.size() != 2:
		push_error("Expected 2 catalog & 2 anim error results, got %d / %d" % [cat_results.size(), anim_results.size()])
		return false

	for r: Dictionary in cat_results:
		if bool(r.get("ok", true)) or str(r.get("error", "")) == "":
			push_error("Expected catalog error result, got: " + str(r))
			return false
	for r: Dictionary in anim_results:
		if bool(r.get("ok", true)) or str(r.get("error", "")) == "":
			push_error("Expected animations error result, got: " + str(r))
			return false
	if loader.loaded or loader.is_loading_async() or loader.poll_async_tasks() != 0:
		push_error("Error path left loader in dirty or leaked state")
		return false

	loader.wait_all_async()
	return true


func _test_headless_sync_and_wait_all_idempotent(cat_path: String, anim_path: String, tmp_dir: String) -> bool:
	if DisplayServer.get_name() != "headless":
		push_error("Expected headless DisplayServer in test")
		return false

	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var cat_done: Array[Dictionary] = []
	var anim_done: Array[Dictionary] = []
	var bundle_done: Array[Dictionary] = []
	var _e: int = 0
	_e = loader.catalog_load_completed.connect(func(r: Dictionary) -> void: cat_done.append(r))
	_e = loader.animations_load_completed.connect(func(r: Dictionary) -> void: anim_done.append(r))
	_e = loader.bundle_load_completed.connect(func(r: Dictionary) -> void: bundle_done.append(r))

	# Headless default (force_threaded=false) must run deterministic sync fast path
	var tid_c: int = loader.load_catalog_async(cat_path, tmp_dir, false)
	var tid_a: int = loader.load_animations_async(anim_path, false)
	if tid_c != -1 or tid_a != -1 or loader.is_loading_async():
		push_error("Headless fast path should return -1 and not leave active tasks")
		return false
	if cat_done.size() != 1 or anim_done.size() != 1 or not loader.loaded:
		push_error("Headless fast path did not emit signals synchronously")
		return false

	loader.load_bundle_async(cat_path, anim_path, tmp_dir, false)
	if bundle_done.size() != 1 or not bool(bundle_done[0].get("ok", false)):
		push_error("Headless load_bundle_async did not emit bundle_load_completed synchronously")
		return false

	# Threaded bundle joined synchronously via wait_all_async() + idempotency check
	loader.load_bundle_async(cat_path, anim_path, tmp_dir, true)
	if not loader.is_loading_async():
		push_error("Expected active threaded bundle tasks before wait_all_async()")
		return false
	loader.wait_all_async()
	loader.wait_all_async()
	if loader.is_loading_async() or loader.poll_async_tasks() != 0:
		push_error("wait_all_async() did not reap all tasks")
		return false
	if bundle_done.size() != 2 or not bool(bundle_done[1].get("ok", false)):
		push_error("wait_all_async() did not commit threaded bundle completion")
		return false

	return true


func _test_real_v437_bundles_if_present() -> bool:
	var home: String = OS.get_environment("HOME")
	if home == "":
		return true
	var audit_dir: String = home.path_join(".cache/onelife_r2_compile_audit")
	var real_cat: String = audit_dir.path_join("client_catalog.msgpack")
	var real_anim: String = audit_dir.path_join("client_animations.msgpack")
	if not FileAccess.file_exists(real_cat) or not FileAccess.file_exists(real_anim):
		print("REAL_V437_BUNDLE_SKIPPED (not found in %s)" % audit_dir)
		return true

	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var bundle_results: Array[Dictionary] = []
	var _e: int = loader.bundle_load_completed.connect(func(r: Dictionary) -> void: bundle_results.append(r))

	var t0: int = Time.get_ticks_msec()
	loader.load_bundle_async(real_cat, real_anim, audit_dir, true)
	if not loader.is_loading_async():
		push_error("Real bundle async load did not enqueue WorkerThreadPool tasks")
		return false
	if not _poll_until_idle(loader, 120000):
		loader.wait_all_async()
		return false
	var elapsed_ms: int = Time.get_ticks_msec() - t0

	if bundle_results.size() != 1 or not bool(bundle_results[0].get("ok", false)):
		push_error("Real v437 bundle async load failed: " + str(bundle_results))
		return false

	var total_objects: int = loader.base_objects.size() + loader.dummy_overrides.size()
	if total_objects != 10810:
		push_error("Expected 10810 total objects, got %d (base=%d, dummy=%d)" % [
			total_objects,
			loader.base_objects.size(),
			loader.dummy_overrides.size(),
		])
		return false

	var locked_count: int = 0
	for oid_v: Variant in loader.base_objects.keys():
		var odef: Dictionary = loader.resolve_object(int(oid_v))
		if bool(odef.get("slots_locked", false)):
			locked_count += 1
	for oid_v: Variant in loader.dummy_overrides.keys():
		var odef: Dictionary = loader.resolve_object(int(oid_v))
		if bool(odef.get("slots_locked", false)):
			locked_count += 1
	if locked_count != 106:
		push_error("Expected 106 slots_locked=true objects, got %d" % locked_count)
		return false

	var anim_count: int = loader.get_animation_loader().get_animation_count()
	if anim_count != 3517:
		push_error("Expected 3517 animations, got %d" % anim_count)
		return false

	loader.wait_all_async()
	print("REAL_V437_ASYNC_OK objects=%d (base=%d, dummy=%d) slots_locked=%d animations=%d elapsed_ms=%d" % [
		total_objects,
		loader.base_objects.size(),
		loader.dummy_overrides.size(),
		locked_count,
		anim_count,
		elapsed_ms,
	])
	return true


func _run_all() -> bool:
	var tmp_dir: String = OS.get_cache_dir().path_join("onelife_async_msgpack_test")
	var mk_err: Error = DirAccess.make_dir_recursive_absolute(tmp_dir)
	if mk_err != OK and mk_err != ERR_ALREADY_EXISTS:
		push_error("Failed to create temp dir: " + tmp_dir)
		return false

	var fixtures: Dictionary = _build_synthetic_fixtures(tmp_dir)
	if fixtures.is_empty():
		return false
	var cat_path: String = str(fixtures["cat_path"])
	var anim_path: String = str(fixtures["anim_path"])
	var corrupt_path: String = str(fixtures["corrupt_path"])

	var ok: bool = true
	if ok and not _test_concurrent_threaded_parity(cat_path, anim_path, tmp_dir):
		ok = false
	if ok and not _test_error_paths_threaded(corrupt_path, tmp_dir):
		ok = false
	if ok and not _test_headless_sync_and_wait_all_idempotent(cat_path, anim_path, tmp_dir):
		ok = false
	if ok and not _test_real_v437_bundles_if_present():
		ok = false

	# Cleanup temporary fixtures
	var _rm1: Error = DirAccess.remove_absolute(cat_path)
	var _rm2: Error = DirAccess.remove_absolute(anim_path)
	var _rm3: Error = DirAccess.remove_absolute(corrupt_path)

	if ok:
		print("ASYNC_MSGPACK_LOADER_OK")
	return ok
