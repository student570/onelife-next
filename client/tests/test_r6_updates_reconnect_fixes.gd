extends SceneTree
## Regression tests for R6 Wave 2: empty-delta version advance & anti-loop,
## local_manifest data_version persistence, external base_assets_root dedup,
## and ReconnectModal friendly Chinese disconnect messages.

var _done: bool = false
var _failed: bool = false


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		printerr("FAIL: " + msg)


func _test_p1_2_empty_delta_modal_and_version_advance() -> void:
	# Backup existing local_manifest.json if present
	var manifest_path: String = UpdateManager.LOCAL_MANIFEST_PATH
	var had_orig: bool = FileAccess.file_exists(manifest_path)
	var orig_bytes: PackedByteArray = FileAccess.get_file_as_bytes(manifest_path) if had_orig else PackedByteArray()
	var orig_base_root: String = UpdateManager.get_base_assets_root()

	# Prepare external assets dir with an already up-to-date file
	var tmp_root: String = "user://test_r6_empty_delta"
	var tmp_assets: String = tmp_root.path_join("assets")
	var tmp_overlay: String = tmp_root.path_join("overlay")
	var _mk1: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(tmp_assets))
	var _mk2: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(tmp_overlay))

	var asset_path: String = tmp_assets.path_join("catalog.bin")
	var af: FileAccess = FileAccess.open(asset_path, FileAccess.WRITE)
	af.store_string("already-latest-content")
	af.close()
	var asset_sha: String = UpdateManager.compute_file_sha256(asset_path)

	# Seed local_manifest.json at older version 0.4.0
	var _w0: Error = UpdateFileOps.write_local_manifest_atomic({"client_version": "0.4.0", "data_version": 440}, manifest_path)
	_assert(_w0 == OK, "P1-2: seed local_manifest.json must succeed")
	_assert(UpdateManager.get_local_client_version() == "0.4.0", "P1-2: initial local version must be 0.4.0")

	UpdateManager.set_base_assets_root(tmp_assets)
	var remote_manifest: Dictionary = {
		"client_version": "0.4.9",
		"min_compatible_version": "0.4.0",
		"engine_version": UpdateManager.get_local_engine_version(),
		"data_version": 445,
		"changelog": ["元版本号升级，资产无变更"],
		"assets": [
			{
				"path": "catalog.bin",
				"size": 22,
				"sha256": asset_sha,
				"url": "https://cdn.example.com/assets/catalog.bin",
			},
		],
	}

	var plan: Dictionary = UpdateManager.compute_delta_plan(
		remote_manifest, "", "", "linux", "", tmp_overlay, "user://r6_nonexistent.pck"
	)
	_assert(bool(plan.get("has_update", false)), "P1-2: newer client_version with empty delta must report has_update=true")
	_assert(int(plan.get("delta_file_count", -1)) == 0, "P1-2: matching local hash must yield 0 delta files")
	_assert(int(plan.get("skipped_file_count", -1)) == 1, "P1-2: matching local hash must skip 1 file via base_assets_root")
	_assert(int(plan.get("data_version", 0)) == 445, "P1-2: compute_delta_plan must propagate data_version=445")

	# Verify UpdateModal accepts valid empty-delta metadata advance plan without looping to 重新检查更新
	var modal: UpdateModal = UpdateModal.new()
	root.add_child(modal)
	var counts: Dictionary = {"confirmed": 0, "retry": 0}
	var _c1: int = modal.update_confirmed.connect(func(_p: Dictionary) -> void: counts["confirmed"] = int(counts["confirmed"]) + 1)
	var _c2: int = modal.retry_check_requested.connect(func() -> void: counts["retry"] = int(counts["retry"]) + 1)

	modal.show_update_plan(plan)
	_assert(modal._has_valid_plan(), "P1-2: UpdateModal._has_valid_plan() must return true for valid empty-delta plan")
	_assert(modal._primary_btn.text == "立即增量更新", "P1-2: primary button must read 立即增量更新, got: " + modal._primary_btn.text)
	modal._primary_btn.pressed.emit()
	_assert(int(counts["confirmed"]) == 1 and int(counts["retry"]) == 0, "P1-2: clicking primary on empty-delta plan must emit update_confirmed, not retry_check")

	# Also test explicit needs_update=true empty-delta plan
	modal.show_update_plan({
		"current_version": "0.4.0",
		"latest_version": "0.4.9",
		"needs_update": true,
		"engine_upgrade_required": false,
		"delta_files": [],
		"delta_file_count": 0,
		"skipped_file_count": 1,
	})
	_assert(modal._has_valid_plan(), "P1-2: UpdateModal._has_valid_plan() must accept needs_update=true empty-delta plan")

	# No-update empty plan must NOT be treated as valid actionable plan
	modal.show_update_plan({
		"current_version": "0.4.9",
		"latest_version": "0.4.9",
		"has_update": false,
		"needs_update": false,
		"engine_upgrade_required": false,
		"delta_files": [],
	})
	_assert(not modal._has_valid_plan(), "P1-2: no-update empty plan must return _has_valid_plan()=false")
	modal.queue_free()

	# Execute empty-delta update in UpdateManager -> must atomically advance local_manifest.json
	var um: UpdateManager = UpdateManager.new()
	root.add_child(um)
	var completed: Array[bool] = []
	var failed: Array[String] = []
	var _c3: int = um.update_completed.connect(func(nr: bool) -> void: completed.append(nr))
	var _c4: int = um.update_failed.connect(func(m: String) -> void: failed.append(m))

	um.start_incremental_update(plan)
	_assert(failed.is_empty(), "P1-2: empty-delta advance must not fail")
	_assert(completed.size() == 1 and completed[0] == false, "P1-2: empty-delta advance must emit update_completed(false)")
	_assert(UpdateManager.get_local_client_version() == "0.4.9", "P1-2: local_manifest.json client_version must advance to 0.4.9")
	var saved_meta: Dictionary = UpdateManager.load_local_manifest()
	_assert(int(saved_meta.get("data_version", 0)) == 445, "P1-2: local_manifest.json must persist data_version=445")

	# Re-checking the same remote manifest must now report has_update == false (no infinite loop!)
	var plan_after: Dictionary = UpdateManager.compute_delta_plan(
		remote_manifest, "", "", "linux", "", tmp_overlay, "user://r6_nonexistent.pck"
	)
	_assert(not bool(plan_after.get("has_update", true)), "P1-2: second check after empty-delta advance must report has_update=false")
	um.queue_free()

	# Restore state & cleanup
	UpdateManager.set_base_assets_root(orig_base_root)
	UpdateFileOps.remove_dir_recursive_abs(ProjectSettings.globalize_path(tmp_root))
	if had_orig:
		var rf: FileAccess = FileAccess.open(manifest_path, FileAccess.WRITE)
		rf.store_buffer(orig_bytes)
		rf.close()
	elif FileAccess.file_exists(manifest_path):
		var _rm: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(manifest_path))


func _test_p2_1_data_version_and_base_assets_root() -> void:
	# 1. write_local_manifest_atomic persists optional data_version argument
	var tmp_manifest: String = "user://updates/test_r6_p2_1_manifest.json"
	var err1: Error = UpdateFileOps.write_local_manifest_atomic({"client_version": "0.5.0"}, tmp_manifest, 451)
	_assert(err1 == OK, "P2-1: write_local_manifest_atomic with data_version must succeed")
	var m1: Dictionary = UpdateFileOps.load_local_manifest(tmp_manifest)
	_assert(int(m1.get("data_version", 0)) == 451, "P2-1: write_local_manifest_atomic must persist data_version=451")

	# 2. apply_staged_files persists data_version from active_plan
	var stage_dir: String = "user://updates/staging/test_r6_p2_1"
	var overlay_dir: String = "user://updates/test_r6_p2_1_overlay"
	var backup_dir: String = "user://updates/test_r6_p2_1_backup"
	var _mk: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(stage_dir))
	var staged_file: String = stage_dir.path_join("patch.txt")
	var sf: FileAccess = FileAccess.open(staged_file, FileAccess.WRITE)
	sf.store_string("patched")
	sf.close()

	var apply_res: Dictionary = UpdateFileOps.apply_staged_files(
		[{"kind": "asset", "path": "patch.txt", "stage_path": staged_file}],
		{"latest_version": "0.5.1", "engine_version": "4.3-stable", "data_version": 452},
		"user://updates/test_r6_p2_1.pck",
		overlay_dir,
		backup_dir,
		tmp_manifest,
		451
	)
	_assert(bool(apply_res.get("ok", false)), "P2-1: apply_staged_files must succeed")
	var m2: Dictionary = UpdateFileOps.load_local_manifest(tmp_manifest)
	_assert(str(m2.get("client_version", "")) == "0.5.1", "P2-1: apply_staged_files must update client_version")
	_assert(int(m2.get("data_version", 0)) == 452, "P2-1: apply_staged_files must persist plan data_version=452")

	# 3. set_base_assets_root defaults to res://assets and supports external mount dedup
	var prev_root: String = UpdateManager.get_base_assets_root()
	UpdateManager.set_base_assets_root("")
	_assert(UpdateManager.get_base_assets_root() == "res://assets", "P2-1: empty set_base_assets_root must fall back to res://assets")

	var ext_dir: String = "user://test_r6_ext_assets"
	var _mke: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(ext_dir))
	var ext_file: String = ext_dir.path_join("atlas_0.png")
	var ef: FileAccess = FileAccess.open(ext_file, FileAccess.WRITE)
	ef.store_string("fake-png-bytes")
	ef.close()
	var ext_sha: String = UpdateManager.compute_file_sha256(ext_file)

	UpdateManager.set_base_assets_root(ext_dir)
	_assert(UpdateManager.get_base_assets_root() == ext_dir, "P2-1: set_base_assets_root must store external path")
	var p_dedup: Dictionary = UpdateManager.compute_delta_plan(
		{
			"client_version": "0.5.1",
			"min_compatible_version": "0.5.0",
			"engine_version": UpdateManager.get_local_engine_version(),
			"assets": [{"path": "atlas_0.png", "size": 14, "sha256": ext_sha, "url": "https://cdn.example.com/atlas_0.png"}],
		},
		"0.5.1",
		"",
		"linux",
		"",
		overlay_dir,
		"user://r6_nonexistent.pck"
	)
	_assert(int(p_dedup.get("skipped_file_count", 0)) == 1 and int(p_dedup.get("delta_file_count", -1)) == 0, "P2-1: injected base_assets_root must hit SHA-256 dedup")

	# Cleanup
	UpdateManager.set_base_assets_root(prev_root)
	if FileAccess.file_exists(tmp_manifest):
		var _rmm: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(tmp_manifest))
	UpdateFileOps.remove_dir_recursive_abs(ProjectSettings.globalize_path(stage_dir))
	UpdateFileOps.remove_dir_recursive_abs(ProjectSettings.globalize_path(overlay_dir))
	UpdateFileOps.remove_dir_recursive_abs(ProjectSettings.globalize_path(backup_dir))
	UpdateFileOps.remove_dir_recursive_abs(ProjectSettings.globalize_path(ext_dir))


func _test_p2_3_reconnect_modal_friendly_messages() -> void:
	var modal: ReconnectModal = ReconnectModal.new()
	root.add_child(modal)

	for raw_unexpected: String in ["-1:", "-1", "1006:", ""]:
		modal.show_disconnected(raw_unexpected, true)
		var txt: String = modal.get_reason_text()
		_assert(txt.contains("意外中断"), "P2-3: '%s' must map to friendly unexpected disconnect message, got: %s" % [raw_unexpected, txt])
		_assert(txt != raw_unexpected, "P2-3: '%s' must not display raw code" % raw_unexpected)

	modal.show_disconnected("4001:session_replaced", true)
	_assert(
		modal.get_reason_text() == "你的账号已在其他设备登录，当前连接已断开",
		"P2-3: 4001:session_replaced must map to duplicate login message, got: " + modal.get_reason_text()
	)

	modal.show_disconnected("1000:session_ended", true)
	_assert(
		modal.get_reason_text().contains("会话已结束"),
		"P2-3: 1000:session_ended must map to friendly session ended message, got: " + modal.get_reason_text()
	)

	modal.show_disconnected("1001:server_shutdown", true)
	_assert(
		modal.get_reason_text().contains("维护") or modal.get_reason_text().contains("重启"),
		"P2-3: 1001:* must map to friendly server restart/maintenance message, got: " + modal.get_reason_text()
	)

	# Unknown / custom reasons must be preserved as fallback (compatible with existing tests)
	modal.show_disconnected("服务端重启维护", true)
	_assert(
		modal.get_reason_text().contains("服务端重启维护"),
		"P2-3: custom Chinese reason must be preserved, got: " + modal.get_reason_text()
	)
	modal.show_disconnected("4099:custom_policy_kick", true)
	_assert(
		modal.get_reason_text() == "4099:custom_policy_kick",
		"P2-3: unknown code reason must fall back to raw reason, got: " + modal.get_reason_text()
	)
	modal.show_disconnected("已断开: -1:", true)
	_assert(
		modal.get_reason_text().contains("意外中断"),
		"R2-P1-1: prefixed '已断开: -1:' must still map to friendly message, got: " + modal.get_reason_text()
	)
	modal.queue_free()

	# End-to-end MainNetHandlers.on_disconnected -> ReconnectModal localization
	OS.set_environment("ONELIFE_ASSETS_DIR", "none")
	var main: OneLifeMain = OneLifeMain.new()
	root.add_child(main)
	main._last_login_url = "ws://127.0.0.1:8765"
	main._last_login_identifier = "tester"
	main._last_login_key = "secret"
	for raw_code: String in ["-1:", "1006:abnormal_closure", "network_timeout", "4001:session_replaced"]:
		MainNetHandlers.on_welcome_received(main, {"player_entity_id": 101, "birth_x": 0, "birth_y": 0})
		MainNetHandlers.on_disconnected(main, raw_code)
		_assert(main.hud.reconnect_modal.is_modal_open(), "R2-P1-1 E2E: reconnect modal must open for " + raw_code)
		var shown: String = main.hud.reconnect_modal.get_reason_text()
		_assert(not shown.begins_with("已断开:"), "R2-P1-1 E2E: '%s' must not show raw prefix, got: %s" % [raw_code, shown])
		_assert(not shown.contains(raw_code), "R2-P1-1 E2E: '%s' must not leak raw code, got: %s" % [raw_code, shown])
	main.free()


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_p1_2_empty_delta_modal_and_version_advance()
	_test_p2_1_data_version_and_base_assets_root()
	_test_p2_3_reconnect_modal_friendly_messages()
	if _failed:
		quit(1)
		return true
	print("PASS: test_r6_updates_reconnect_fixes")
	quit(0)
	return true
