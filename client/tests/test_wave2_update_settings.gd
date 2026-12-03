extends SceneTree
## Wave 2 regression tests for UpdateManager and ClientSettings hardening (P0-1, P0-2, P1-3, P1-4, P2-9, P2-11).

var _done: bool = false
var _failed: bool = false


func _fail(msg: String) -> void:
	printerr("FAIL: " + msg)
	_failed = true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_fail(msg)


func _test_p0_1_version_and_staging_traversal() -> void:
	_assert(UpdateManager.is_safe_version_tag("0.4.2"), "P0-1: valid semver must pass")
	_assert(UpdateManager.is_safe_version_tag("v1.2.3-rc.1_build9"), "P0-1: valid tag with -._ must pass")
	_assert(not UpdateManager.is_safe_version_tag(""), "P0-1: empty version must fail")
	_assert(not UpdateManager.is_safe_version_tag("."), "P0-1: dot version must fail")
	_assert(not UpdateManager.is_safe_version_tag(".."), "P0-1: dotdot version must fail")
	_assert(not UpdateManager.is_safe_version_tag("../evil"), "P0-1: ../ traversal must fail")
	_assert(not UpdateManager.is_safe_version_tag("0.4.2/../../escape"), "P0-1: slash traversal must fail")
	_assert(not UpdateManager.is_safe_version_tag("0.4.2\\evil"), "P0-1: backslash must fail")
	_assert(not UpdateManager.is_safe_version_tag("C:evil"), "P0-1: colon must fail")
	_assert(not UpdateManager.is_safe_version_tag("0.4.2 evil"), "P0-1: space must fail")

	_assert(UpdateManager.is_path_under_staging("user://updates/staging/0.4.2"), "P0-1: valid staging dir must pass")
	_assert(UpdateManager.is_path_under_staging("user://updates/staging/0.4.2/atlases/p0.png"), "P0-1: valid staged file must pass")
	_assert(not UpdateManager.is_path_under_staging("user://updates/staging"), "P0-1: staging root itself must fail")
	_assert(not UpdateManager.is_path_under_staging("user://updates/staging_evil/x"), "P0-1: sibling prefix must fail")
	_assert(not UpdateManager.is_path_under_staging("user://updates/staging/0.4.2/../../escape.txt"), "P0-1: simplified traversal must fail")

	var bad_manifest: Dictionary = {
		"client_version": "../../evil",
		"min_compatible_version": "0.1.0",
		"engine_version": UpdateManager.get_local_engine_version(),
		"assets": [],
	}
	var bad_plan: Dictionary = UpdateManager.compute_delta_plan(bad_manifest, "0.4.0", "", "linux")
	_assert(not bool(bad_plan.get("has_update", true)), "P0-1: malicious client_version must not report has_update")
	_assert(str(bad_plan.get("error", "")) == "invalid_latest_version", "P0-1: malicious client_version must report error")

	var um: UpdateManager = UpdateManager.new()
	root.add_child(um)
	var fail_msgs: Array[String] = []
	var _c: int = um.update_failed.connect(func(m: String) -> void: fail_msgs.append(m))
	um.start_incremental_update({
		"latest_version": "../escape",
		"delta_files": [{"kind": "asset", "path": "a.txt", "url": "https://example.com/a.txt", "sha256": "a".repeat(64)}],
	})
	_assert(fail_msgs.size() == 1, "P0-1: start_incremental_update with traversal latest_version must fail")
	_assert(not um._busy, "P0-1: rejected update must not stay busy")
	um.queue_free()


func _test_p0_2_backup_collision_and_rollback() -> void:
	var b0: String = UpdateManager.make_backup_filename(0, "a/b.txt")
	var b1: String = UpdateManager.make_backup_filename(1, "a_b.txt")
	var b0_same_idx: String = UpdateManager.make_backup_filename(0, "a_b.txt")
	_assert(b0 != b1, "P0-2: backup names for a/b.txt and a_b.txt must differ")
	_assert(b0 != b0_same_idx, "P0-2: backup hash for a/b.txt and a_b.txt must differ even with same idx")

	var test_prefix: String = "wave2_p0_2"
	var rel_slash: String = test_prefix + "/sub/b.txt"
	var rel_under: String = test_prefix + "_sub_b.txt"
	var rel_fail: String = test_prefix + "/missing_stage.txt"

	var dst_slash: String = UpdateManager.OVERLAY_ASSETS_DIR.path_join(rel_slash)
	var dst_under: String = UpdateManager.OVERLAY_ASSETS_DIR.path_join(rel_under)
	var stage_dir: String = UpdateManager.STAGING_DIR.path_join("wave2_p0_2_test")
	var stage_slash: String = stage_dir.path_join(rel_slash)
	var stage_under: String = stage_dir.path_join(rel_under)
	var stage_missing: String = stage_dir.path_join(rel_fail)

	var _m1: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(dst_slash.get_base_dir()))
	var _m2: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(dst_under.get_base_dir()))
	var _m3: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(stage_slash.get_base_dir()))
	var _m4: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(stage_under.get_base_dir()))

	var f1: FileAccess = FileAccess.open(dst_slash, FileAccess.WRITE)
	f1.store_string("orig-slash")
	f1.close()
	var f2: FileAccess = FileAccess.open(dst_under, FileAccess.WRITE)
	f2.store_string("orig-under")
	f2.close()
	var s1: FileAccess = FileAccess.open(stage_slash, FileAccess.WRITE)
	s1.store_string("new-slash")
	s1.close()
	var s2: FileAccess = FileAccess.open(stage_under, FileAccess.WRITE)
	s2.store_string("new-under")
	s2.close()

	var um: UpdateManager = UpdateManager.new()
	root.add_child(um)
	var fail_msgs: Array[String] = []
	var _c: int = um.update_failed.connect(func(m: String) -> void: fail_msgs.append(m))
	um._active_plan = {"latest_version": "0.9.9", "engine_version": UpdateManager.get_local_engine_version()}
	um._current_stage_dir = stage_dir
	um._staged_files = [
		{"kind": "asset", "path": rel_slash, "stage_path": stage_slash},
		{"kind": "asset", "path": rel_under, "stage_path": stage_under},
		{"kind": "asset", "path": rel_fail, "stage_path": stage_missing},
	]
	um._apply_staged_files()

	_assert(fail_msgs.size() == 1, "P0-2: missing 3rd staged file must trigger rollback and update_failed")
	_assert(FileAccess.file_exists(dst_slash), "P0-2: a/b.txt must still exist after rollback")
	_assert(FileAccess.file_exists(dst_under), "P0-2: a_b.txt must still exist after rollback")
	_assert(FileAccess.get_file_as_string(dst_slash) == "orig-slash", "P0-2: a/b.txt content must be restored")
	_assert(FileAccess.get_file_as_string(dst_under) == "orig-under", "P0-2: a_b.txt content must be restored")

	var _rm1: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(dst_slash))
	var _rm2: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(dst_under))
	UpdateManager._remove_dir_recursive_abs(ProjectSettings.globalize_path(UpdateManager.OVERLAY_ASSETS_DIR.path_join(test_prefix)))
	um.queue_free()


func _test_p1_3_sha256_mandatory() -> void:
	_assert(not UpdateManager.is_valid_sha256(""), "P1-3: empty sha256 must be invalid")
	_assert(not UpdateManager.is_valid_sha256("abcd"), "P1-3: short sha256 must be invalid")
	_assert(not UpdateManager.is_valid_sha256("g".repeat(64)), "P1-3: non-hex sha256 must be invalid")
	_assert(UpdateManager.is_valid_sha256("0123456789abcdef".repeat(4)), "P1-3: 64-hex sha256 must be valid")

	var stage_dir: String = UpdateManager.STAGING_DIR.path_join("wave2_p1_3_test")
	var staged_file: String = stage_dir.path_join("sample.bin")
	var _mk: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(stage_dir))
	var f: FileAccess = FileAccess.open(staged_file, FileAccess.WRITE)
	f.store_string("payload")
	f.close()

	var um: UpdateManager = UpdateManager.new()
	root.add_child(um)
	var fail_msgs: Array[String] = []
	var _c: int = um.update_failed.connect(func(m: String) -> void: fail_msgs.append(m))

	# Empty want_sha must fail instead of skipping verification
	um._busy = true
	um._mode = "download"
	um._current_stage_dir = stage_dir
	um._download_index = 0
	um._download_queue = [{"kind": "asset", "path": "sample.bin", "sha256": "", "size": 7, "url": "https://example.com/s"}]
	um._on_request_completed(HTTPRequest.RESULT_SUCCESS, 200, PackedStringArray(), PackedByteArray())
	_assert(fail_msgs.size() == 1, "P1-3: empty want_sha must abort update")

	# Non-hex want_sha must fail
	var _mk2: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(stage_dir))
	var f2: FileAccess = FileAccess.open(staged_file, FileAccess.WRITE)
	f2.store_string("payload")
	f2.close()
	um._busy = true
	um._mode = "download"
	um._current_stage_dir = stage_dir
	um._download_index = 0
	um._download_queue = [{"kind": "asset", "path": "sample.bin", "sha256": "not-a-valid-sha", "size": 7, "url": "https://example.com/s"}]
	um._on_request_completed(HTTPRequest.RESULT_SUCCESS, 200, PackedStringArray(), PackedByteArray())
	_assert(fail_msgs.size() == 2, "P1-3: non-hex want_sha must abort update")

	um.queue_free()


func _test_p1_4_body_limit_cancel_and_request_seq() -> void:
	var um: UpdateManager = UpdateManager.new()
	root.add_child(um)
	_assert(um._http != null, "P1-4: _http must be initialized")
	_assert(um._http.body_size_limit == UpdateManager.MAX_MANIFEST_BYTES, "P1-4: body_size_limit must default to MAX_MANIFEST_BYTES")

	# cancel_update must clean up state and staging temp files
	var stage_dir: String = UpdateManager.STAGING_DIR.path_join("wave2_p1_4_cancel")
	var tmp_file: String = stage_dir.path_join("partial.bin")
	var _mk: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(stage_dir))
	var f: FileAccess = FileAccess.open(tmp_file, FileAccess.WRITE)
	f.store_string("partial")
	f.close()

	um._busy = true
	um._mode = "download"
	um._active_plan = {"latest_version": "0.9.9"}
	um._download_queue = [{"kind": "asset", "path": "partial.bin"}]
	um._download_index = 1
	um._done_bytes = 512
	um._total_bytes = 1024
	um._current_stage_dir = stage_dir
	um._http.download_file = tmp_file
	um._request_seq = 5
	um._active_request_seq = 5

	um.cancel_update()
	_assert(not um._busy, "P1-4: cancel_update must clear _busy")
	_assert(um._mode == "", "P1-4: cancel_update must clear _mode")
	_assert(um._active_plan.is_empty(), "P1-4: cancel_update must clear _active_plan")
	_assert(um._download_queue.is_empty(), "P1-4: cancel_update must clear _download_queue")
	_assert(um._download_index == 0 and um._done_bytes == 0 and um._total_bytes == 0, "P1-4: cancel_update must reset counters")
	_assert(um._current_stage_dir == "", "P1-4: cancel_update must clear _current_stage_dir")
	_assert(um._http.download_file == "", "P1-4: cancel_update must clear _http.download_file")
	_assert(not FileAccess.file_exists(tmp_file), "P1-4: cancel_update must remove staging temp files")
	_assert(um._request_seq > 5 and um._active_request_seq == 0, "P1-4: cancel_update must advance _request_seq and clear _active_request_seq")

	# Stale _request_seq callback must be ignored
	var check_failed_count: int = 0
	var _cf: int = um.update_check_failed.connect(func(_m: String) -> void: check_failed_count += 1)
	um._busy = true
	um._mode = "manifest"
	um._request_seq = 10
	um._active_request_seq = 10
	um._on_request_completed(HTTPRequest.RESULT_SUCCESS, 500, PackedStringArray(), PackedByteArray(), 5)
	_assert(check_failed_count == 0, "P1-4: stale request_seq callback must be ignored")
	_assert(um._busy and um._mode == "manifest", "P1-4: stale callback must not corrupt active state")
	um.cancel_update()
	um.queue_free()


func _test_p2_9_update_manager_hardening() -> void:
	_assert(not UpdateManager.is_safe_rel_path("atlases\\page_0.png"), "P2-9: backslash in rel_path must be rejected")
	_assert(UpdateManager.is_safe_rel_path("atlases/page_0.png"), "P2-9: normal rel_path must be accepted")

	var eng_ver: String = UpdateManager.get_local_engine_version()
	var m_same_eng: Dictionary = {
		"client_version": "0.4.9",
		"min_compatible_version": "0.4.0",
		"engine_version": eng_ver,
		"assets": [],
	}
	var p_same: Dictionary = UpdateManager.compute_delta_plan(m_same_eng, "0.4.0", "", "linux")
	_assert(not bool(p_same.get("engine_upgrade_required", true)), "P2-9: compute_delta_plan must use get_local_engine_version()")

	var um: UpdateManager = UpdateManager.new()
	root.add_child(um)
	var failed_msgs: Array[String] = []
	var completed_count: int = 0
	var _c1: int = um.update_failed.connect(func(m: String) -> void: failed_msgs.append(m))
	var _c2: int = um.update_completed.connect(func(_nr: bool) -> void: completed_count += 1)
	um.start_incremental_update({
		"latest_version": "0.5.0",
		"engine_upgrade_required": true,
		"delta_files": [],
	})
	_assert(failed_msgs.size() == 1 and completed_count == 0, "P2-9: engine_upgrade_required must abort hot update")

	var atomic_manifest_path: String = "user://updates/wave2_atomic_manifest_test.json"
	var werr: Error = UpdateManager._write_local_manifest_atomic({"client_version": "0.9.9"}, atomic_manifest_path)
	_assert(werr == OK, "P2-9: atomic manifest write must succeed")
	_assert(FileAccess.file_exists(atomic_manifest_path), "P2-9: atomic manifest file must exist")
	_assert(not FileAccess.file_exists(atomic_manifest_path + ".tmp"), "P2-9: atomic manifest tmp file must be cleaned")
	var _rm: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(atomic_manifest_path))
	um.queue_free()


func _test_p2_11_settings_corrupt_backup_and_url_type() -> void:
	# Type check for updateManifestUrl
	_assert(str(ClientSettings._sanitize_value("updateManifestUrl", 12345)) == "", "P2-11: int updateManifestUrl must fallback to empty string")
	_assert(str(ClientSettings._sanitize_value("updateManifestUrl", {"url": "x"})) == "", "P2-11: dict updateManifestUrl must fallback to empty string")
	_assert(str(ClientSettings._sanitize_value("updateManifestUrl", "  https://cdn.example.com/m.json  ")) == "https://cdn.example.com/m.json", "P2-11: string updateManifestUrl must be preserved")

	# Corrupt settings file backup
	var had_orig: bool = FileAccess.file_exists(ClientSettings.SETTINGS_PATH)
	var orig_content: PackedByteArray = FileAccess.get_file_as_bytes(ClientSettings.SETTINGS_PATH) if had_orig else PackedByteArray()
	var bak_path: String = ClientSettings.SETTINGS_PATH + ".corrupt.bak"
	if FileAccess.file_exists(bak_path):
		var _rm0: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(bak_path))

	var cf: FileAccess = FileAccess.open(ClientSettings.SETTINGS_PATH, FileAccess.WRITE)
	cf.store_string("[settings\n<<<CORRUPT_INI>>>=unterminated\n")
	cf.close()
	ClientSettings._loaded = false
	ClientSettings.ensure_loaded()

	_assert(FileAccess.file_exists(bak_path), "P2-11: corrupted settings.cfg must be backed up to settings.cfg.corrupt.bak")
	_assert(ClientSettings.get_int("fullscreen", -1) == 0, "P2-11: corrupted settings.cfg must fall back to defaults")

	# Restore original settings state cleanly
	if FileAccess.file_exists(bak_path):
		var _rmb: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(bak_path))
	if had_orig:
		var rf: FileAccess = FileAccess.open(ClientSettings.SETTINGS_PATH, FileAccess.WRITE)
		rf.store_buffer(orig_content)
		rf.close()
	elif FileAccess.file_exists(ClientSettings.SETTINGS_PATH):
		var _rms: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(ClientSettings.SETTINGS_PATH))
	ClientSettings._loaded = false
	ClientSettings.ensure_loaded()


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_p0_1_version_and_staging_traversal()
	_test_p0_2_backup_collision_and_rollback()
	_test_p1_3_sha256_mandatory()
	_test_p1_4_body_limit_cancel_and_request_seq()
	_test_p2_9_update_manager_hardening()
	_test_p2_11_settings_corrupt_backup_and_url_type()

	if _failed:
		quit(1)
		return true
	print("PASS: test_wave2_update_settings")
	quit(0)
	return true
