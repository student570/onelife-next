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


func _ready() -> void:
	_http = HTTPRequest.new()
	_http.use_threads = true
	_http.timeout = 30.0
	add_child(_http)
	var _ce: int = _http.request_completed.connect(_on_request_completed)


static func _read_bundled_client_config() -> Dictionary:
	for cfg_path: String in ["res://assets/client_config.json", "res://client_config.json"]:
		if FileAccess.file_exists(cfg_path):
			var raw: String = FileAccess.get_file_as_string(cfg_path)
			var parsed: Variant = JSON.parse_string(raw)
			if parsed is Dictionary:
				var d: Dictionary = parsed
				return d
	return {}


static func get_local_client_version() -> String:
	var local_meta: Dictionary = load_local_manifest()
	var override_ver: String = str(local_meta.get("client_version", "")).strip_edges()
	if override_ver != "":
		return override_ver
	var cfg: Dictionary = _read_bundled_client_config()
	var bundled_ver: String = str(cfg.get("client_version", "")).strip_edges()
	if bundled_ver != "":
		return bundled_ver
	return str(ProjectSettings.get_setting("application/config/version", "0.4.0")).strip_edges()


static func get_local_engine_version() -> String:
	var info: Dictionary = Engine.get_version_info()
	var major: int = int(info.get("major", 4))
	var minor: int = int(info.get("minor", 3))
	var status: String = str(info.get("status", "stable"))
	return "%d.%d-%s" % [major, minor, status]


static func get_platform_key() -> String:
	var os_name: String = OS.get_name().to_lower()
	if os_name.contains("win"):
		return "windows"
	if os_name.contains("mac") or os_name.contains("osx"):
		return "macos"
	return "linux"


static func load_local_manifest() -> Dictionary:
	if not FileAccess.file_exists(LOCAL_MANIFEST_PATH):
		return {}
	var raw: String = FileAccess.get_file_as_string(LOCAL_MANIFEST_PATH)
	if raw == "":
		return {}
	var parsed: Variant = JSON.parse_string(raw)
	if parsed is Dictionary:
		var d: Dictionary = parsed
		return d
	return {}


static func apply_startup_patches() -> bool:
	if not FileAccess.file_exists(ACTIVE_PCK_PATH):
		return false
	return ProjectSettings.load_resource_pack(ACTIVE_PCK_PATH, true)


static func resolve_asset_path(rel_path: String, fallback_root: String = "res://assets") -> String:
	var clean_rel: String = rel_path.lstrip("/")
	var overlay_candidate: String = OVERLAY_ASSETS_DIR.path_join(clean_rel)
	if FileAccess.file_exists(overlay_candidate):
		return overlay_candidate
	return fallback_root.path_join(clean_rel)


static func get_configured_manifest_url() -> String:
	ClientSettings.ensure_loaded()
	var from_settings: String = ClientSettings.get_string("updateManifestUrl", "").strip_edges()
	if from_settings != "":
		return from_settings
	var cfg: Dictionary = _read_bundled_client_config()
	return str(cfg.get("update_manifest_url", "")).strip_edges()


static func compare_semver(a: String, b: String) -> int:
	var pa: PackedStringArray = a.strip_edges().lstrip("vV").split("-")[0].split(".")
	var pb: PackedStringArray = b.strip_edges().lstrip("vV").split("-")[0].split(".")
	var n: int = maxi(pa.size(), pb.size())
	for i: int in range(n):
		var va: int = int(pa[i]) if (i < pa.size() and pa[i].is_valid_int()) else 0
		var vb: int = int(pb[i]) if (i < pb.size() and pb[i].is_valid_int()) else 0
		if va < vb:
			return -1
		if va > vb:
			return 1
	return 0


static func compute_file_sha256(path: String) -> String:
	if not FileAccess.file_exists(path):
		return ""
	var f: FileAccess = FileAccess.open(path, FileAccess.READ)
	if f == null:
		return ""
	var ctx: HashingContext = HashingContext.new()
	if ctx.start(HashingContext.HASH_SHA256) != OK:
		f.close()
		return ""
	while not f.eof_reached():
		var chunk: PackedByteArray = f.get_buffer(65536)
		if chunk.is_empty():
			break
		var _u: int = ctx.update(chunk)
	f.close()
	return ctx.finish().hex_encode()


static func is_safe_rel_path(rel_path: String) -> bool:
	if rel_path == "" or rel_path.begins_with("/") or rel_path.begins_with("\\"):
		return false
	if rel_path.contains("..") or rel_path.contains(":"):
		return false
	return true


static func _resolve_local_pck_sha256(local_pck_path: String, cur_ver: String) -> String:
	if FileAccess.file_exists(local_pck_path):
		return compute_file_sha256(local_pck_path)
	if local_pck_path == ACTIVE_PCK_PATH:
		var exe_path: String = OS.get_executable_path()
		if exe_path != "":
			var exe_dir: String = exe_path.get_base_dir()
			var candidates: PackedStringArray = [
				exe_path.get_basename() + ".pck",
				exe_dir.path_join("OneLifeNext-%s.pck" % cur_ver),
				exe_dir.path_join("OneLifeNext.pck"),
			]
			for cand: String in candidates:
				if FileAccess.file_exists(cand):
					return compute_file_sha256(cand)
	return ""


static func compute_delta_plan(
	manifest: Dictionary,
	local_version: String = "",
	local_engine: String = "",
	platform_key: String = "",
	base_assets_root: String = "res://assets",
	overlay_assets_root: String = OVERLAY_ASSETS_DIR,
	local_pck_path: String = ACTIVE_PCK_PATH
) -> Dictionary:
	var cur_ver: String = local_version if local_version != "" else get_local_client_version()
	var cur_eng: String = local_engine if local_engine != "" else DEFAULT_ENGINE_VERSION
	var plat: String = platform_key if platform_key != "" else get_platform_key()

	var latest_ver: String = str(manifest.get("client_version", "")).strip_edges()
	var min_ver: String = str(manifest.get("min_compatible_version", "0.0.0")).strip_edges()
	var remote_eng: String = str(manifest.get("engine_version", cur_eng)).strip_edges()
	var is_forced: bool = latest_ver != "" and compare_semver(cur_ver, min_ver) < 0
	var is_newer: bool = latest_ver != "" and compare_semver(cur_ver, latest_ver) < 0
	var engine_upgrade: bool = remote_eng != "" and remote_eng != cur_eng

	var delta_files: Array[Dictionary] = []
	var total_download_bytes: int = 0
	var skipped_count: int = 0

	var platforms_raw: Variant = manifest.get("platforms", {})
	var full_pkg_url: String = ""
	if platforms_raw is Dictionary:
		var platforms_d: Dictionary = platforms_raw
		var plat_raw: Variant = platforms_d.get(plat, {})
		if plat_raw is Dictionary:
			var plat_d: Dictionary = plat_raw
			full_pkg_url = str(plat_d.get("full_package_url", "")).strip_edges()
			var pck_raw: Variant = plat_d.get("pck", {})
			if pck_raw is Dictionary and not engine_upgrade:
				var pck_d: Dictionary = pck_raw
				var pck_sha: String = str(pck_d.get("sha256", "")).strip_edges().to_lower()
				var pck_url: String = str(pck_d.get("url", "")).strip_edges()
				var pck_size: int = int(pck_d.get("size", 0))
				if pck_sha != "" and pck_url != "":
					var cur_pck_sha: String = _resolve_local_pck_sha256(local_pck_path, cur_ver)
					if cur_pck_sha != pck_sha:
						delta_files.append({
							"kind": "pck",
							"path": "OneLifeNext.pck",
							"sha256": pck_sha,
							"size": pck_size,
							"url": pck_url,
						})
						total_download_bytes += maxi(0, pck_size)
					else:
						skipped_count += 1

	var assets_raw: Variant = manifest.get("assets", [])
	if assets_raw is Array and not engine_upgrade:
		var assets_arr: Array = assets_raw
		for item_v: Variant in assets_arr:
			if not (item_v is Dictionary):
				continue
			var item: Dictionary = item_v
			var rel: String = str(item.get("path", "")).strip_edges()
			var want_sha: String = str(item.get("sha256", "")).strip_edges().to_lower()
			var url: String = str(item.get("url", "")).strip_edges()
			var sz: int = int(item.get("size", 0))
			if not is_safe_rel_path(rel) or want_sha == "" or url == "":
				continue
			var overlay_p: String = overlay_assets_root.path_join(rel)
			var base_p: String = base_assets_root.path_join(rel)
			var local_sha: String = ""
			if FileAccess.file_exists(overlay_p):
				local_sha = compute_file_sha256(overlay_p)
			elif FileAccess.file_exists(base_p):
				local_sha = compute_file_sha256(base_p)
			if local_sha != want_sha:
				delta_files.append({
					"kind": "asset",
					"path": rel,
					"sha256": want_sha,
					"size": sz,
					"url": url,
				})
				total_download_bytes += maxi(0, sz)
			else:
				skipped_count += 1

	var changelog_out: PackedStringArray = []
	var cl_raw: Variant = manifest.get("changelog", [])
	if cl_raw is Array:
		var cl_arr: Array = cl_raw
		for line_v: Variant in cl_arr:
			changelog_out.append(str(line_v))

	return {
		"current_version": cur_ver,
		"latest_version": latest_ver,
		"min_compatible_version": min_ver,
		"engine_version": remote_eng,
		"forced": is_forced,
		"has_update": is_newer or is_forced or (not delta_files.is_empty()),
		"engine_upgrade_required": engine_upgrade,
		"full_package_url": full_pkg_url,
		"changelog": changelog_out,
		"delta_files": delta_files,
		"delta_file_count": delta_files.size(),
		"skipped_file_count": skipped_count,
		"total_download_bytes": total_download_bytes,
	}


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
	_http.download_file = ""
	var err: Error = _http.request(manifest_url)
	if err != OK:
		_busy = false
		_mode = ""
		update_check_failed.emit("请求更新清单失败 (错误码 %d)" % err)


func start_incremental_update(plan: Dictionary) -> void:
	if _busy or _http == null:
		return
	var files_raw: Variant = plan.get("delta_files", [])
	if not (files_raw is Array):
		update_failed.emit("无效的增量更新计划")
		return
	var files_arr: Array = files_raw
	_download_queue.clear()
	for entry_v: Variant in files_arr:
		if entry_v is Dictionary:
			var entry: Dictionary = entry_v
			_download_queue.append(entry)
	if _download_queue.is_empty():
		update_completed.emit(false)
		return
	_active_plan = plan
	_download_index = 0
	_done_bytes = 0
	_total_bytes = int(plan.get("total_download_bytes", 0))
	_staged_files.clear()
	var ver_tag: String = str(plan.get("latest_version", "next")).strip_edges()
	_current_stage_dir = STAGING_DIR.path_join(ver_tag)
	var mk_err: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(_current_stage_dir))
	if mk_err != OK:
		update_failed.emit("无法创建更新暂存目录 (错误码 %d)" % mk_err)
		return
	_busy = true
	_mode = "download"
	_download_next_file()


func cancel_update() -> void:
	if _http != null and _busy:
		_http.cancel_request()
	_busy = false
	_mode = ""
	_download_queue.clear()
	_staged_files.clear()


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
	var stage_path: String = _current_stage_dir.path_join(rel)
	var parent_abs: String = ProjectSettings.globalize_path(stage_path.get_base_dir())
	var mk_err: Error = DirAccess.make_dir_recursive_absolute(parent_abs)
	if mk_err != OK:
		_abort_update("无法创建暂存子目录: " + rel)
		return
	update_progress.emit(_done_bytes, _total_bytes, _download_index, _download_queue.size(), rel)
	_http.download_file = stage_path
	var req_err: Error = _http.request(url)
	if req_err != OK:
		_abort_update("发起下载失败 (%s, 错误码 %d)" % [rel, req_err])


func _on_request_completed(result: int, response_code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	if _mode == "manifest":
		_busy = false
		_mode = ""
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
		if bool(plan.get("has_update", false)):
			update_available.emit(plan)
		else:
			update_not_needed.emit()
		return

	if _mode == "download":
		var entry: Dictionary = _download_queue[_download_index]
		var rel: String = str(entry.get("path", ""))
		if result != HTTPRequest.RESULT_SUCCESS or response_code < 200 or response_code >= 300:
			_abort_update("下载失败: %s (HTTP %d)" % [rel, response_code])
			return
		var stage_path: String = _current_stage_dir.path_join(rel)
		var want_sha: String = str(entry.get("sha256", "")).to_lower()
		var got_sha: String = compute_file_sha256(stage_path)
		if want_sha != "" and got_sha != want_sha:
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
	var backups: Array[Dictionary] = []
	var has_pck: bool = false
	var abs_backup_dir: String = ProjectSettings.globalize_path(BACKUP_DIR)
	var _mk_b: Error = DirAccess.make_dir_recursive_absolute(abs_backup_dir)

	for item: Dictionary in _staged_files:
		var kind: String = str(item.get("kind", "asset"))
		var rel: String = str(item.get("path", ""))
		var stage_path: String = str(item.get("stage_path", ""))
		var dst_path: String = ACTIVE_PCK_PATH if kind == "pck" else OVERLAY_ASSETS_DIR.path_join(rel)
		if kind == "pck":
			has_pck = true
		var abs_src: String = ProjectSettings.globalize_path(stage_path)
		var abs_dst: String = ProjectSettings.globalize_path(dst_path)
		var mk_err: Error = DirAccess.make_dir_recursive_absolute(abs_dst.get_base_dir())
		if mk_err != OK:
			_rollback_backups(backups)
			_abort_update("创建目标目录失败: " + rel)
			return
		var abs_bak: String = abs_backup_dir.path_join(rel.replace("/", "_") + ".bak")
		var had_old: bool = FileAccess.file_exists(dst_path)
		if had_old:
			if FileAccess.file_exists(abs_bak):
				var _rm_b: Error = DirAccess.remove_absolute(abs_bak)
			var bak_err: Error = DirAccess.rename_absolute(abs_dst, abs_bak)
			if bak_err != OK:
				_rollback_backups(backups)
				_abort_update("备份旧文件失败: " + rel)
				return
		var mv_err: Error = DirAccess.rename_absolute(abs_src, abs_dst)
		if mv_err != OK:
			if had_old:
				var _rb: Error = DirAccess.rename_absolute(abs_bak, abs_dst)
			_rollback_backups(backups)
			_abort_update("替换新文件失败: " + rel)
			return
		backups.append({"dst": abs_dst, "bak": abs_bak, "had_old": had_old})

	var meta: Dictionary = {
		"client_version": str(_active_plan.get("latest_version", "")),
		"engine_version": str(_active_plan.get("engine_version", DEFAULT_ENGINE_VERSION)),
		"updated_at_unix": int(Time.get_unix_time_from_system()),
	}
	var mf: FileAccess = FileAccess.open(LOCAL_MANIFEST_PATH, FileAccess.WRITE)
	if mf != null:
		mf.store_string(JSON.stringify(meta, "  ") + "\n")
		mf.close()
	for b: Dictionary in backups:
		if bool(b.get("had_old", false)):
			var _rm_ok: Error = DirAccess.remove_absolute(str(b.get("bak", "")))

	_busy = false
	_mode = ""
	_download_queue.clear()
	_staged_files.clear()
	update_completed.emit(has_pck)


func _rollback_backups(backups: Array[Dictionary]) -> void:
	for i: int in range(backups.size() - 1, -1, -1):
		var b: Dictionary = backups[i]
		var dst: String = str(b.get("dst", ""))
		var bak: String = str(b.get("bak", ""))
		if FileAccess.file_exists(dst):
			var _rm: Error = DirAccess.remove_absolute(dst)
		if bool(b.get("had_old", false)) and FileAccess.file_exists(bak):
			var _rb: Error = DirAccess.rename_absolute(bak, dst)


func _abort_update(msg: String) -> void:
	_busy = false
	_mode = ""
	_download_queue.clear()
	_staged_files.clear()
	update_failed.emit(msg)
