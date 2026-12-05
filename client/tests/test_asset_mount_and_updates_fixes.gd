extends SceneTree
## Regression tests for local asset mounting, .gitignore, missing-catalog login guard,
## and runtime hot-update isolation / anti-downgrade protections.

var _done: bool = false
var _failed: bool = false


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		printerr("FAIL: " + msg)


func _write_text(path: String, text: String) -> void:
	var abs_p: String = ProjectSettings.globalize_path(path)
	var _mk: Error = DirAccess.make_dir_recursive_absolute(abs_p.get_base_dir())
	var f: FileAccess = FileAccess.open(path, FileAccess.WRITE)
	if f != null:
		f.store_string(text)
		f.close()


func _write_minimal_catalog(dir_path: String, data_ver: int) -> String:
	var abs_dir: String = ProjectSettings.globalize_path(dir_path)
	var _mk: Error = DirAccess.make_dir_recursive_absolute(abs_dir)
	var cat_path: String = dir_path.path_join("client_catalog.msgpack")
	var payload: Dictionary = {
		"schema_version": GeneratedProtocol.ASSET_SCHEMA_VERSION,
		"data_version": data_ver,
		"base_objects": {1: {"id": 1, "name": "TestStone", "layers": []}},
		"dummy_overrides": {},
		"sprites": {},
		"atlas_entries": {},
		"atlas_pages": [],
		"ground_textures": {},
		"sounds": {},
		"music": {},
		"i18n": {"objects_chinese": {1: "测试石头"}},
		"transitions": [],
	}
	var enc: MsgPack.EncodeResult = MsgPack.encode(payload)
	_assert(enc.ok, "encode minimal catalog must succeed")
	var f: FileAccess = FileAccess.open(cat_path, FileAccess.WRITE)
	_assert(f != null, "open minimal catalog for write must succeed: " + cat_path)
	if f != null:
		f.store_buffer(enc.bytes)
		f.close()
	return cat_path


func _test_1_assets_root_resolution_and_external_load() -> void:
	# CLI flag parsing (--assets-dir=<path> and --assets-dir <path>)
	_assert(
		MainBootstrap.extract_cmdline_assets_dir(PackedStringArray(["--foo", "--assets-dir=/tmp/a/"])) == "/tmp/a",
		"Fix 1: --assets-dir=<path> parsed and trailing slash stripped"
	)
	_assert(
		MainBootstrap.extract_cmdline_assets_dir(PackedStringArray(["--assets-dir", "/tmp/b/"])) == "/tmp/b",
		"Fix 1: --assets-dir <path> parsed"
	)
	_assert(
		MainBootstrap.extract_cmdline_assets_dir(PackedStringArray(["--assets-dir", "--no-updates"])) == "",
		"Fix 1: --assets-dir followed by another flag must not consume flag"
	)

	var tmp_root: String = ProjectSettings.globalize_path("user://test_mount_root")
	UpdateFileOps.remove_dir_recursive_abs(tmp_root)
	var res_dir: String = tmp_root.path_join("res_assets")
	var dev_dir: String = tmp_root.path_join("dist_assets")
	var ext_dir: String = tmp_root.path_join("ext_assets")
	var _dev_cat: String = _write_minimal_catalog(dev_dir, 437)
	var ext_cat: String = _write_minimal_catalog(ext_dir, 437)

	# Priority: CLI > ENV > res://assets (if catalog exists) > dev ../dist/assets (dev only)
	var r_cli: String = MainBootstrap.resolve_assets_root_from(
		PackedStringArray(["--assets-dir=" + ext_dir]), "/env/path", res_dir, dev_dir, true
	)
	_assert(r_cli == ext_dir, "Fix 1: CLI --assets-dir has highest priority, got " + r_cli)

	var r_env: String = MainBootstrap.resolve_assets_root_from(
		PackedStringArray(), ext_dir, res_dir, dev_dir, true
	)
	_assert(r_env == ext_dir, "Fix 1: ONELIFE_ASSETS_DIR beats res/dev fallback, got " + r_env)

	var r_none_lower: String = MainBootstrap.resolve_assets_root_from(
		PackedStringArray(), "none", res_dir, dev_dir, true
	)
	_assert(r_none_lower == "", "Fix 1: ONELIFE_ASSETS_DIR=none must return empty string, got " + r_none_lower)

	var r_none_upper: String = MainBootstrap.resolve_assets_root_from(
		PackedStringArray(), "NONE", res_dir, dev_dir, true
	)
	_assert(r_none_upper == "", "Fix 1: ONELIFE_ASSETS_DIR=NONE must return empty string, got " + r_none_upper)

	var r_no_auto: String = MainBootstrap.resolve_assets_root_from(
		PackedStringArray(["--no-auto-assets"]), "", res_dir, dev_dir, true
	)
	_assert(r_no_auto == "", "Fix 1: --no-auto-assets must return empty string, got " + r_no_auto)

	var r_dev: String = MainBootstrap.resolve_assets_root_from(
		PackedStringArray(), "", res_dir, dev_dir, true
	)
	_assert(r_dev == dev_dir, "Fix 1: dev mode falls back to dist/assets when res catalog missing, got " + r_dev)

	var r_nodev: String = MainBootstrap.resolve_assets_root_from(
		PackedStringArray(), "", res_dir, dev_dir, false
	)
	_assert(r_nodev == res_dir, "Fix 1: release mode must NOT fall back to dev dist/assets, got " + r_nodev)

	var _res_cat: String = _write_minimal_catalog(res_dir, 441)
	var r_res: String = MainBootstrap.resolve_assets_root_from(
		PackedStringArray(), "", res_dir, dev_dir, true
	)
	_assert(r_res == res_dir, "Fix 1: existing res catalog beats dev dist/assets, got " + r_res)

	# External absolute path FileAccess loading works end-to-end
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var load_res: Dictionary = loader.load_catalog(ext_cat, ext_dir)
	_assert(bool(load_res.get("ok", false)), "Fix 1: external absolute catalog load must succeed")
	_assert(loader.data_version == 437, "Fix 1: external catalog data_version=437, got %d" % loader.data_version)
	_assert(loader.get_assets_root() == ext_dir, "Fix 1: assets_root propagated to AssetBundleLoader")

	UpdateFileOps.remove_dir_recursive_abs(tmp_root)


func _test_2_gitignore_ignores_client_assets() -> void:
	var proj_abs: String = ProjectSettings.globalize_path("res://").rstrip("/")
	var repo_gitignore: String = proj_abs.get_base_dir().path_join(".gitignore")
	_assert(FileAccess.file_exists(repo_gitignore), "Fix 2: repo .gitignore must exist")
	var content: String = FileAccess.get_file_as_string(repo_gitignore)
	var found: bool = false
	for line: String in content.split("\n"):
		if line.strip_edges() == "client/assets/":
			found = true
			break
	_assert(found, "Fix 2: .gitignore must ignore client/assets/")


func _test_3_missing_catalog_guard_and_prompt() -> void:
	var prev_assets_env: String = OS.get_environment("ONELIFE_ASSETS_DIR")
	OS.set_environment("ONELIFE_ASSETS_DIR", "none")
	var main: OneLifeMain = OneLifeMain.new()
	root.add_child(main)

	# With ONELIFE_ASSETS_DIR=none, dist/assets fallback is skipped and guard assertions always run
	_assert(not main.asset_loader.loaded, "Fix 3: ONELIFE_ASSETS_DIR=none must keep catalog unloaded")
	_assert(MainBootstrap.is_local_catalog_missing(main), "Fix 3: missing catalog state flagged")
	_assert(
		main.hud.login_screen.asset_badge_lbl.text.contains("缺失"),
		"Fix 3: login asset badge must indicate missing catalog"
	)
	_assert(
		main.hud.login_screen.status_lbl.text.contains("client_catalog.msgpack"),
		"Fix 3: login status must prompt missing client_catalog.msgpack"
	)

	MainNetHandlers.on_login_requested(main, "ws://127.0.0.1:1", "tester", "")
	_assert(
		main.ws_client.get_state() == WSClient.State.DISCONNECTED,
		"Fix 3: login must not silently connect with fallback 441 when catalog missing"
	)
	_assert(
		main.hud.login_screen.status_lbl.text.contains("未找到本地资产包"),
		"Fix 3: login attempt with missing catalog shows explicit error"
	)

	MainNetHandlers.on_auth_received(main, {"ok": false, "error_code": "version_mismatch", "message": "expected data=437"})
	_assert(
		not main.hud.update_modal.is_modal_open(),
		"Fix 3: version_mismatch with missing catalog must not open misleading outdated-client modal"
	)

	# Once catalog IS loaded with data_version=437, login proceeds with 437
	main.asset_loader.loaded = true
	main.asset_loader.data_version = 437
	_assert(not MainBootstrap.is_local_catalog_missing(main), "Fix 3: loaded catalog clears missing state")
	MainNetHandlers.on_login_requested(main, "ws://127.0.0.1:1", "tester", "")
	_assert(
		main.ws_client._pending_data_version == 437,
		"Fix 3: loaded catalog sends actual data_version=437, got %d" % main.ws_client._pending_data_version
	)
	main.ws_client.disconnect_from_server("test_cleanup")
	main.free()
	OS.set_environment("ONELIFE_ASSETS_DIR", prev_assets_env)


func _test_4_updates_isolation_and_anti_downgrade() -> void:
	# a) --no-updates & ONELIFE_NO_UPDATES=1 disable overlay even in release build
	var g_cli_no: Dictionary = UpdateManager.evaluate_updates_guard(
		PackedStringArray(["--no-updates", "--enable-updates"]), "", "", 0, "0.4.0", ""
	)
	_assert(not bool(g_cli_no.get("allowed", true)), "Fix 4a: --no-updates must disable updates")
	_assert(str(g_cli_no.get("reason", "")) == "disabled_by_flag", "Fix 4a: reason=disabled_by_flag")

	var g_env_no: Dictionary = UpdateManager.evaluate_updates_guard(
		PackedStringArray(), "1", "1", 0, "0.4.0", ""
	)
	_assert(not bool(g_env_no.get("allowed", true)), "Fix 4a: ONELIFE_NO_UPDATES=1 must disable updates")

	# b) Dev/editor build skips updates by default unless --enable-updates / ONELIFE_ENABLE_UPDATES=1
	var g_dev_default: Dictionary = UpdateManager.evaluate_updates_guard(
		PackedStringArray(), "", "", 1, "0.4.0", ""
	)
	_assert(not bool(g_dev_default.get("allowed", true)), "Fix 4b: dev build must skip updates by default")
	_assert(str(g_dev_default.get("reason", "")) == "dev_build_default_skip", "Fix 4b: reason=dev_build_default_skip")

	var g_dev_force: Dictionary = UpdateManager.evaluate_updates_guard(
		PackedStringArray(["--enable-updates"]), "", "", 1, "0.4.0", ""
	)
	_assert(bool(g_dev_force.get("allowed", false)), "Fix 4b: --enable-updates overrides dev default skip")

	var g_rel_default: Dictionary = UpdateManager.evaluate_updates_guard(
		PackedStringArray(), "", "", 0, "0.4.0", ""
	)
	_assert(bool(g_rel_default.get("allowed", false)), "Fix 4b: release build allows updates by default")

	# Live resolve_asset_path in headless dev runtime must skip user://updates/assets
	var probe_rel: String = "_test_dev_skip_probe.txt"
	var probe_overlay: String = UpdateManager.OVERLAY_ASSETS_DIR.path_join(probe_rel)
	_write_text(probe_overlay, "stale-overlay")
	var resolved_probe: String = UpdateManager.resolve_asset_path(probe_rel, "/tmp/local_assets")
	_assert(
		resolved_probe == "/tmp/local_assets".path_join(probe_rel),
		"Fix 4b: dev runtime resolve_asset_path must skip user://updates/assets, got " + resolved_probe
	)
	var _rm_probe: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(probe_overlay))

	# c) Anti-downgrade guard (client semver & data_version)
	var tmp_manifest: String = "user://updates/_test_downgrade_manifest.json"
	var _w1: Error = UpdateFileOps.write_local_manifest_atomic(
		{"client_version": "0.3.9", "data_version": 441}, tmp_manifest
	)
	var g_cli_dg: Dictionary = UpdateManager.evaluate_updates_guard(
		PackedStringArray(), "", "", 0, "0.4.0", tmp_manifest, 437
	)
	_assert(not bool(g_cli_dg.get("allowed", true)), "Fix 4c: older cached client_version must be rejected")
	_assert(str(g_cli_dg.get("reason", "")) == "client_version_downgrade", "Fix 4c: reason=client_version_downgrade")
	_assert(UpdateFileOps.format_guard_skip_log(g_cli_dg, "test.pck").contains("0.3.9"), "Fix 4c: log contains cached version")

	var _w2: Error = UpdateFileOps.write_local_manifest_atomic(
		{"client_version": "0.4.0", "data_version": 435}, tmp_manifest
	)
	var g_dv_dg: Dictionary = UpdateManager.evaluate_updates_guard(
		PackedStringArray(), "", "", 0, "0.4.0", tmp_manifest, 437
	)
	_assert(not bool(g_dv_dg.get("allowed", true)), "Fix 4c: older cached data_version must be rejected")
	_assert(str(g_dv_dg.get("reason", "")) == "data_version_downgrade", "Fix 4c: reason=data_version_downgrade")

	var _w3: Error = UpdateFileOps.write_local_manifest_atomic(
		{"client_version": "0.4.1", "data_version": 441}, tmp_manifest
	)
	var g_ok: Dictionary = UpdateManager.evaluate_updates_guard(
		PackedStringArray(), "", "", 0, "0.4.0", tmp_manifest, 437
	)
	_assert(bool(g_ok.get("allowed", false)), "Fix 4c: newer cached version must be allowed")

	var _rm_m: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(tmp_manifest))


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_1_assets_root_resolution_and_external_load()
	_test_2_gitignore_ignores_client_assets()
	_test_3_missing_catalog_guard_and_prompt()
	_test_4_updates_isolation_and_anti_downgrade()
	if _failed:
		quit(1)
		return true
	print("PASS: test_asset_mount_and_updates_fixes")
	quit(0)
	return true
