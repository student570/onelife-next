class_name UpdateManager
extends Node
## Cloudflare R2 version checker and SHA-256 delta/incremental updater.

signal update_available(plan: Dictionary)
signal update_not_needed()
signal update_check_failed(error_msg: String)
signal update_progress(done_bytes: int, total_bytes: int, done_files: int, total_files: int, current_file: String)
signal update_completed(needs_restart: bool)
signal update_failed(error_msg: String)

const UPDATES_ROOT: String = "user://updates"
const OVERLAY_ASSETS_DIR: String = "user://updates/assets"
const STAGING_DIR: String = "user://updates/staging"
const BACKUP_DIR: String = "user://updates/backup"
const ACTIVE_PCK_PATH: String = "user://updates/OneLifeNext.pck"
const LOCAL_MANIFEST_PATH: String = "user://updates/local_manifest.json"
const DEFAULT_ENGINE_VERSION: String = "4.3-stable"
const MAX_MANIFEST_BYTES: int = 8 * 1024 * 1024
const MAX_DOWNLOAD_FILE_BYTES: int = 512 * 1024 * 1024

static var _local_data_version: int = 0
static var _base_assets_root: String = "res://assets"

var _http: HTTPRequest = null
var _busy: bool = false
var _mode: String = ""
var _force_prompt: bool = false
var _active_plan: Dictionary = {}
var _download_queue: Array[Dictionary] = []
var _download_index: int = 0
var _done_bytes: int = 0
var _total_bytes: int = 0
var _current_stage_dir: String = ""
var _staged_files: Array[Dictionary] = []
var _request_seq: int = 0
var _active_request_seq: int = 0
var _current_http_callback: Callable = Callable()


func _ready() -> void:
	_http = HTTPRequest.new()
	_http.use_threads = true
	_http.timeout = 30.0
	_http.body_size_limit = MAX_MANIFEST_BYTES
	add_child(_http)


static func _read_bundled_client_config() -> Dictionary:
	return UpdateFileOps.read_bundled_client_config()


static func get_local_client_version() -> String:
	return UpdateFileOps.get_local_client_version(LOCAL_MANIFEST_PATH)


static func get_local_engine_version() -> String:
	return UpdateFileOps.get_local_engine_version()


static func get_platform_key() -> String:
	return UpdateFileOps.get_platform_key()


static func load_local_manifest() -> Dictionary:
	return UpdateFileOps.load_local_manifest(LOCAL_MANIFEST_PATH)


static func set_local_data_version(ver: int) -> void:
	_local_data_version = maxi(0, ver)


static func set_base_assets_root(path: String) -> void:
	var trimmed: String = path.strip_edges()
	_base_assets_root = trimmed if trimmed != "" else "res://assets"


static func get_base_assets_root() -> String:
	return _base_assets_root


static func evaluate_updates_guard(cmdline_override: Variant = null, env_no_override: Variant = null, env_enable_override: Variant = null, is_dev_override: int = -1, base_ver_override: String = "", local_manifest_path: String = LOCAL_MANIFEST_PATH, local_data_version: int = -1) -> Dictionary:
	var dv: int = local_data_version if local_data_version >= 0 else _local_data_version
	return UpdateFileOps.evaluate_updates_guard(local_manifest_path, dv, cmdline_override, env_no_override, env_enable_override, is_dev_override, base_ver_override)


static func is_overlay_updates_allowed() -> bool:
	return bool(evaluate_updates_guard().get("allowed", false))


static func apply_startup_patches() -> bool:
	return UpdateFileOps.apply_startup_patches(ACTIVE_PCK_PATH, LOCAL_MANIFEST_PATH, _local_data_version)


static func resolve_asset_path(rel_path: String, fallback_root: String = "res://assets") -> String:
	return UpdateFileOps.resolve_asset_path(rel_path, OVERLAY_ASSETS_DIR, fallback_root, LOCAL_MANIFEST_PATH, _local_data_version)


static func get_configured_manifest_url() -> String:
	return UpdateFileOps.get_configured_manifest_url()


static func compare_semver(a: String, b: String) -> int:
	return UpdateDeltaPlanner.compare_semver(a, b)


static func compute_file_sha256(path: String) -> String:
	return UpdateFileOps.compute_file_sha256(path)


static func is_safe_rel_path(rel_path: String) -> bool:
	return UpdateFileOps.is_safe_rel_path(rel_path)


static func is_safe_version_tag(ver: String) -> bool:
	return UpdateFileOps.is_safe_version_tag(ver)


static func is_path_under_staging(candidate_path: String) -> bool:
	return UpdateFileOps.is_path_under_staging(candidate_path, STAGING_DIR)


static func is_valid_sha256(sha: String) -> bool:
	return UpdateFileOps.is_valid_sha256(sha)


static func make_backup_filename(idx: int, rel: String) -> String:
	return UpdateFileOps.make_backup_filename(idx, rel)


static func _write_local_manifest_atomic(meta: Dictionary, target_path: String = LOCAL_MANIFEST_PATH) -> Error:
	return UpdateFileOps.write_local_manifest_atomic(meta, target_path, _local_data_version)


static func _remove_dir_recursive_abs(abs_dir: String) -> void:
	UpdateFileOps.remove_dir_recursive_abs(abs_dir)


static func _cleanup_stage_dir(stage_dir: String) -> void:
	UpdateFileOps.cleanup_stage_dir(stage_dir, STAGING_DIR)


static func _resolve_local_pck_sha256(local_pck_path: String, cur_ver: String) -> String:
	return UpdateDeltaPlanner.resolve_local_pck_sha256(local_pck_path, ACTIVE_PCK_PATH, cur_ver)


static func compute_delta_plan(manifest: Dictionary, local_version: String = "", local_engine: String = "", platform_key: String = "", base_assets_root: String = "", overlay_assets_root: String = OVERLAY_ASSETS_DIR, local_pck_path: String = ACTIVE_PCK_PATH) -> Dictionary:
	var eff_base: String = base_assets_root.strip_edges() if base_assets_root.strip_edges() != "" else _base_assets_root
	var plan: Dictionary = UpdateDeltaPlanner.compute_delta_plan(manifest, local_version, local_engine, platform_key, eff_base, overlay_assets_root, local_pck_path, ACTIVE_PCK_PATH, LOCAL_MANIFEST_PATH)
	var manifest_dv: int = int(manifest.get("data_version", 0))
	if manifest_dv > 0:
		plan["data_version"] = manifest_dv
	return plan


static func _is_version_advance_plan(plan: Dictionary, latest_ver: String) -> bool:
	if latest_ver == "" or bool(plan.get("engine_upgrade_required", false)):
		return false
	if bool(plan.get("needs_update", false)) or bool(plan.get("has_update", false)) or bool(plan.get("forced", false)):
		return true
	if plan.has("needs_update") or plan.has("has_update"):
		return false
	return compare_semver(get_local_client_version(), latest_ver) < 0


func _disconnect_http_callback() -> void:
	if _http != null and _current_http_callback.is_valid():
		if _http.request_completed.is_connected(_current_http_callback):
			_http.request_completed.disconnect(_current_http_callback)
	_current_http_callback = Callable()


func _start_http_request(url: String, download_file: String, size_limit: int) -> Error:
	_request_seq += 1
	var req_seq: int = _request_seq
	_active_request_seq = req_seq
	_disconnect_http_callback()
	_current_http_callback = _on_request_completed_with_seq.bind(req_seq)
	var _ce: int = _http.request_completed.connect(_current_http_callback, CONNECT_ONE_SHOT)
	_http.download_file = download_file
	_http.body_size_limit = size_limit
	var err: Error = _http.request(url)
	if err != OK:
		_disconnect_http_callback()
		_active_request_seq = 0
	return err


func _reset_update_state(cleanup_staging: bool) -> void:
	_disconnect_http_callback()
	_request_seq += 1
	_active_request_seq = 0
	if _http != null:
		_http.download_file = ""
		_http.body_size_limit = MAX_MANIFEST_BYTES
	if cleanup_staging and _current_stage_dir != "":
		_cleanup_stage_dir(_current_stage_dir)
	_busy = false
	_mode = ""
	_force_prompt = false
	_active_plan.clear()
	_download_queue.clear()
	_download_index = 0
	_done_bytes = 0
	_total_bytes = 0
	_current_stage_dir = ""
	_staged_files.clear()


func check_for_updates(force_prompt: bool = false, override_url: String = "") -> void:
	if _busy:
		return
	var manifest_url: String = override_url.strip_edges() if override_url.strip_edges() != "" else get_configured_manifest_url()
	if manifest_url == "":
		if force_prompt:
			update_check_failed.emit("未配置更新清单地址 (updateManifestUrl)")
		return
	if _http == null:
		update_check_failed.emit("HTTP 客户端未初始化")
		return
	_busy = true
	_mode = "manifest"
	_force_prompt = force_prompt
	var err: Error = _start_http_request(manifest_url, "", MAX_MANIFEST_BYTES)
	if err != OK:
		_reset_update_state(false)
		update_check_failed.emit("请求更新清单失败 (错误码 %d)" % err)


func start_incremental_update(plan: Dictionary) -> void:
	if _busy:
		return
	if bool(plan.get("engine_upgrade_required", false)):
		update_failed.emit("需要升级客户端引擎，请下载完整安装包")
		return
	var latest_ver: String = str(plan.get("latest_version", "")).strip_edges()
	if not plan.has("delta_files") or not is_safe_version_tag(latest_ver):
		update_failed.emit("无效的更新计划")
		return
	var files_raw: Variant = plan.get("delta_files", [])
	if not (files_raw is Array):
		update_failed.emit("无效的更新计划")
		return
	var files_arr: Array = files_raw
	_download_queue.clear()
	for entry_v: Variant in files_arr:
		if entry_v is Dictionary:
			var entry: Dictionary = entry_v
			_download_queue.append(entry)
	if _download_queue.is_empty():
		if _is_version_advance_plan(plan, latest_ver):
			var meta: Dictionary = UpdateFileOps.build_local_manifest_meta(plan, LOCAL_MANIFEST_PATH, _local_data_version)
			var eff_dv: int = int(meta.get("data_version", 0))
			var wm_err: Error = UpdateFileOps.write_local_manifest_atomic(meta, LOCAL_MANIFEST_PATH, eff_dv)
			if wm_err != OK:
				update_failed.emit("写入本地版本清单失败 (错误码 %d)" % wm_err)
				return
			if eff_dv > 0:
				_local_data_version = eff_dv
		update_completed.emit(false)
		return
	if _http == null:
		update_failed.emit("HTTP 客户端未初始化")
		return
	var stage_dir: String = STAGING_DIR.path_join(latest_ver).simplify_path()
	if not is_path_under_staging(stage_dir):
		_download_queue.clear()
		update_failed.emit("非法的更新暂存路径")
		return
	var mk_err: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(stage_dir))
	if mk_err != OK:
		_download_queue.clear()
		update_failed.emit("无法创建更新暂存目录 (错误码 %d)" % mk_err)
		return
	_active_plan = plan
	_download_index = 0
	_done_bytes = 0
	_total_bytes = int(plan.get("total_download_bytes", 0))
	_staged_files.clear()
	_current_stage_dir = stage_dir
	_busy = true
	_mode = "download"
	_download_next_file()


func cancel_update() -> void:
	if _http != null and _busy:
		_http.cancel_request()
	_reset_update_state(true)


func _download_next_file() -> void:
	if _download_index >= _download_queue.size():
		_apply_staged_files()
		return
	var entry: Dictionary = _download_queue[_download_index]
	var rel: String = str(entry.get("path", ""))
	var url: String = str(entry.get("url", ""))
	if not is_safe_rel_path(rel) or url == "":
		_abort_update("清单包含非法文件路径或下载地址: " + rel)
		return
	var stage_path: String = _current_stage_dir.path_join(rel).simplify_path()
	if not is_path_under_staging(stage_path):
		_abort_update("非法暂存文件路径: " + rel)
		return
	var parent_abs: String = ProjectSettings.globalize_path(stage_path.get_base_dir())
	var mk_err: Error = DirAccess.make_dir_recursive_absolute(parent_abs)
	if mk_err != OK:
		_abort_update("无法创建暂存子目录: " + rel)
		return
	update_progress.emit(_done_bytes, _total_bytes, _download_index, _download_queue.size(), rel)
	var req_err: Error = _start_http_request(url, stage_path, MAX_DOWNLOAD_FILE_BYTES)
	if req_err != OK:
		_abort_update("发起下载失败 (%s, 错误码 %d)" % [rel, req_err])


func _on_request_completed_with_seq(result: int, response_code: int, headers: PackedStringArray, body: PackedByteArray, req_seq: int) -> void:
	_on_request_completed(result, response_code, headers, body, req_seq)


func _on_request_completed(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray, req_seq: int = -1) -> void:
	if req_seq >= 0 and req_seq != _active_request_seq:
		return
	if not _busy or _mode == "":
		return
	if _mode == "manifest":
		_reset_update_state(false)
		if result != HTTPRequest.RESULT_SUCCESS or response_code < 200 or response_code >= 300:
			update_check_failed.emit("获取更新清单失败 (HTTP %d)" % response_code)
			return
		if body.size() > MAX_MANIFEST_BYTES:
			update_check_failed.emit("更新清单体积超出安全限制")
			return
		var parsed: Variant = JSON.parse_string(body.get_string_from_utf8())
		if not (parsed is Dictionary):
			update_check_failed.emit("更新清单 JSON 格式无效")
			return
		var manifest: Dictionary = parsed
		var plan: Dictionary = compute_delta_plan(manifest)
		if str(plan.get("error", "")) != "":
			update_check_failed.emit("更新清单版本号非法")
			return
		if bool(plan.get("has_update", false)):
			update_available.emit(plan)
		else:
			update_not_needed.emit()
		return

	if _mode == "download":
		if _download_index < 0 or _download_index >= _download_queue.size():
			_abort_update("下载队列索引越界")
			return
		var entry: Dictionary = _download_queue[_download_index]
		var rel: String = str(entry.get("path", ""))
		if result != HTTPRequest.RESULT_SUCCESS or response_code < 200 or response_code >= 300:
			_abort_update("下载失败: %s (HTTP %d)" % [rel, response_code])
			return
		var stage_path: String = _current_stage_dir.path_join(rel).simplify_path()
		if not is_path_under_staging(stage_path):
			_abort_update("非法暂存文件路径: " + rel)
			return
		var want_sha: String = str(entry.get("sha256", "")).strip_edges().to_lower()
		var got_sha: String = compute_file_sha256(stage_path).strip_edges().to_lower()
		if not is_valid_sha256(want_sha) or got_sha == "" or got_sha != want_sha:
			_abort_update("SHA-256 校验失败: " + rel)
			return
		var file_size: int = int(entry.get("size", 0))
		_done_bytes += maxi(0, file_size)
		_staged_files.append({
			"kind": str(entry.get("kind", "asset")),
			"path": rel,
			"stage_path": stage_path,
		})
		_download_index += 1
		update_progress.emit(_done_bytes, _total_bytes, _download_index, _download_queue.size(), rel)
		_download_next_file()


func _apply_staged_files() -> void:
	var res: Dictionary = UpdateFileOps.apply_staged_files(_staged_files, _active_plan, ACTIVE_PCK_PATH, OVERLAY_ASSETS_DIR, BACKUP_DIR, LOCAL_MANIFEST_PATH, _local_data_version)
	if not bool(res.get("ok", false)):
		_abort_update(str(res.get("error", "应用更新失败")))
		return
	var plan_dv: int = int(_active_plan.get("data_version", 0))
	if plan_dv > 0:
		_local_data_version = plan_dv
	var has_pck: bool = bool(res.get("has_pck", false))
	_reset_update_state(true)
	update_completed.emit(has_pck)


func _rollback_backups(backups: Array[Dictionary]) -> void:
	UpdateFileOps.rollback_backups(backups)


func _abort_update(msg: String) -> void:
	_reset_update_state(true)
	update_failed.emit(msg)
