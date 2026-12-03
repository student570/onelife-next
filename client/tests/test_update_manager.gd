extends SceneTree
## Headless unit test for UpdateManager semver/delta calculation & UpdateModal state machine.


func _fail(msg: String) -> void:
	printerr("FAIL: " + msg)
	quit(1)


func _initialize() -> void:
	# 1. Semver comparisons
	if UpdateManager.compare_semver("0.4.0", "0.4.1") != -1:
		_fail("0.4.0 should be < 0.4.1")
	if UpdateManager.compare_semver("0.4.1", "0.4.1") != 0:
		_fail("0.4.1 should equal 0.4.1")
	if UpdateManager.compare_semver("1.0.0", "0.9.9") != 1:
		_fail("1.0.0 should be > 0.9.9")

	# 2. Path traversal guard
	if UpdateManager.is_safe_rel_path("../secret.txt"):
		_fail("path traversal must be rejected")
	if UpdateManager.is_safe_rel_path("/etc/passwd"):
		_fail("absolute path must be rejected")
	if not UpdateManager.is_safe_rel_path("atlases/page_0.png"):
		_fail("normal relative path must be accepted")

	# 3. Delta plan computation with temporary local directory
	var tmp_base: String = "user://test_upd_base"
	var tmp_overlay: String = "user://test_upd_overlay"
	var _mk1: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(tmp_base))
	var _mk2: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(tmp_overlay))

	var same_path: String = tmp_base.path_join("same.bin")
	var f1: FileAccess = FileAccess.open(same_path, FileAccess.WRITE)
	f1.store_string("hello-unchanged")
	f1.close()
	var same_sha: String = UpdateManager.compute_file_sha256(same_path)

	var changed_path: String = tmp_base.path_join("changed.bin")
	var f2: FileAccess = FileAccess.open(changed_path, FileAccess.WRITE)
	f2.store_string("old-content")
	f2.close()

	var manifest: Dictionary = {
		"client_version": "0.4.2",
		"min_compatible_version": "0.4.1",
		"engine_version": "4.3-stable",
		"changelog": ["修复 UI 缺陷", "支持增量更新"],
		"platforms": {
			"linux": {
				"pck": {
					"path": "OneLifeNext.pck",
					"size": 1024,
					"sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
					"url": "https://cdn.example.com/releases/0.4.2/linux/OneLifeNext.pck",
				},
				"full_package_url": "https://cdn.example.com/releases/0.4.2/linux/full.tar.gz",
			},
		},
		"assets": [
			{
				"path": "same.bin",
				"size": 15,
				"sha256": same_sha,
				"url": "https://cdn.example.com/assets/same.bin",
			},
			{
				"path": "changed.bin",
				"size": 256,
				"sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
				"url": "https://cdn.example.com/assets/changed.bin",
			},
		],
	}

	var plan: Dictionary = UpdateManager.compute_delta_plan(
		manifest, "0.4.0", "4.3-stable", "linux", tmp_base, tmp_overlay, "user://nonexistent.pck"
	)
	if not bool(plan.get("forced", false)):
		_fail("0.4.0 < min 0.4.1 should be forced")
	if int(plan.get("skipped_file_count", 0)) != 1:
		_fail("expected 1 unchanged asset skipped, got %d" % int(plan.get("skipped_file_count", -1)))
	if int(plan.get("delta_file_count", 0)) != 2:
		_fail("expected 2 delta files (pck + changed.bin), got %d" % int(plan.get("delta_file_count", -1)))
	if int(plan.get("total_download_bytes", 0)) != 1280:
		_fail("expected 1280 delta bytes, got %d" % int(plan.get("total_download_bytes", -1)))

	# 3b. Matching local PCK & asset should report up-to-date (no redundant download)
	var up_to_date_pck: String = tmp_base.path_join("current.pck")
	var fpck: FileAccess = FileAccess.open(up_to_date_pck, FileAccess.WRITE)
	fpck.store_string("pck-bytes")
	fpck.close()
	var pck_sha_ok: String = UpdateManager.compute_file_sha256(up_to_date_pck)
	var up_to_date_manifest: Dictionary = {
		"client_version": "0.4.6",
		"min_compatible_version": "0.4.6",
		"engine_version": "4.3-stable",
		"platforms": {
			"linux": {
				"pck": {
					"path": "OneLifeNext.pck",
					"size": 9,
					"sha256": pck_sha_ok,
					"url": "https://cdn.example.com/releases/0.4.6/linux/OneLifeNext.pck",
				},
			},
		},
		"assets": [
			{
				"path": "same.bin",
				"size": 15,
				"sha256": same_sha,
				"url": "https://cdn.example.com/assets/same.bin",
			},
		],
	}
	var up_plan: Dictionary = UpdateManager.compute_delta_plan(
		up_to_date_manifest, "0.4.6", "4.3-stable", "linux", tmp_base, tmp_overlay, up_to_date_pck
	)
	if bool(up_plan.get("has_update", true)):
		_fail("matching version, PCK, and asset must report has_update=false")

	# 4. UpdateModal UI smoke test
	var modal: UpdateModal = UpdateModal.new()
	root.add_child(modal)
	modal.show_update_plan(plan)
	if not modal.is_modal_open():
		_fail("UpdateModal should be open after show_update_plan")
	modal.set_progress(640, 1280, 1, 2, "changed.bin")
	modal.set_completed(true)
	modal.queue_free()

	print("PASS: test_update_manager")
	quit(0)
