class_name UpdateFileOps
extends RefCounted
## Stateless path validation, SHA-256 hashing, atomic manifest writing,
## and backup/rollback helpers for UpdateManager.


static func read_bundled_client_config() -> Dictionary:
	for cfg_path: String in ["res://assets/client_config.json", "res://client_config.json"]:
		if FileAccess.file_exists(cfg_path):
			var raw: String = FileAccess.get_file_as_string(cfg_path)
			var parsed: Variant = JSON.parse_string(raw)
			if parsed is Dictionary:
				var d: Dictionary = parsed
				return d
	return {}


static func load_local_manifest(local_manifest_path: String) -> Dictionary:
	if not FileAccess.file_exists(local_manifest_path):
		return {}
	var raw: String = FileAccess.get_file_as_string(local_manifest_path)
	if raw == "":
		return {}
	var parsed: Variant = JSON.parse_string(raw)
	if parsed is Dictionary:
		var d: Dictionary = parsed
		return d
	return {}


static func get_base_client_version() -> String:
	var cfg: Dictionary = read_bundled_client_config()
	var bundled_ver: String = str(cfg.get("client_version", "")).strip_edges()
	if bundled_ver != "":
		return bundled_ver
	return str(ProjectSettings.get_setting("application/config/version", "0.4.0")).strip_edges()


static func get_base_data_version() -> int:
	var cfg: Dictionary = read_bundled_client_config()
	return int(cfg.get("data_version", 0))


static func get_local_client_version(local_manifest_path: String) -> String:
	var local_meta: Dictionary = load_local_manifest(local_manifest_path)
	var override_ver: String = str(local_meta.get("client_version", "")).strip_edges()
	if override_ver != "":
		return override_ver
	return get_base_client_version()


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


static func _is_truthy_env(raw: String) -> bool:
	var s: String = raw.strip_edges().to_lower()
	return s == "1" or s == "true" or s == "yes" or s == "on"


static func _collect_runtime_cmdline_args() -> PackedStringArray:
	var out: PackedStringArray = PackedStringArray()
	for a: String in OS.get_cmdline_user_args():
		out.append(a)
	for b: String in OS.get_cmdline_args():
		out.append(b)
	return out


static func is_dev_runtime() -> bool:
	return OS.has_feature("editor") or not OS.has_feature("standalone")


static func evaluate_overlay_policy(cmdline_args: PackedStringArray, env_no_updates: String, env_enable_updates: String, is_dev_build: bool) -> Dictionary:
	var has_no_flag: bool = _is_truthy_env(env_no_updates)
	var has_en_flag: bool = _is_truthy_env(env_enable_updates)
	for arg: String in cmdline_args:
		var trimmed: String = arg.strip_edges()
		if trimmed == "--no-updates":
			has_no_flag = true
		elif trimmed == "--enable-updates":
			has_en_flag = true
	if has_no_flag:
		return {"allowed": false, "reason": "disabled_by_flag"}
	if has_en_flag:
		return {"allowed": true, "reason": "forced_enabled"}
	if is_dev_build:
		return {"allowed": false, "reason": "dev_build_default_skip"}
	return {"allowed": true, "reason": "release_default"}


static func evaluate_downgrade_guard(local_manifest: Dictionary, base_client_version: String, local_data_version: int = 0) -> Dictionary:
	var cached_ver: String = str(local_manifest.get("client_version", "")).strip_edges()
	if cached_ver != "" and base_client_version != "" and UpdateDeltaPlanner.compare_semver(cached_ver, base_client_version) < 0:
		return {
			"allowed": false,
			"reason": "client_version_downgrade",
			"cached_version": cached_ver,
			"local_version": base_client_version,
		}
	var cached_dv: int = int(local_manifest.get("data_version", 0))
	var effective_local_dv: int = local_data_version if local_data_version > 0 else get_base_data_version()
	if cached_dv > 0 and effective_local_dv > 0 and cached_dv < effective_local_dv:
		return {
			"allowed": false,
			"reason": "data_version_downgrade",
			"cached_data_version": cached_dv,
			"local_data_version": effective_local_dv,
		}
	return {"allowed": true, "reason": "ok"}


static func evaluate_updates_guard(local_manifest_path: String, local_data_version: int = 0, cmdline_override: Variant = null, env_no_override: Variant = null, env_enable_override: Variant = null, is_dev_override: int = -1, base_ver_override: String = "") -> Dictionary:
	var args: PackedStringArray = cmdline_override if cmdline_override is PackedStringArray else _collect_runtime_cmdline_args()
	var env_no: String = str(env_no_override) if env_no_override != null else OS.get_environment("ONELIFE_NO_UPDATES")
	var env_en: String = str(env_enable_override) if env_enable_override != null else OS.get_environment("ONELIFE_ENABLE_UPDATES")
	var is_dev: bool = (is_dev_override != 0) if is_dev_override >= 0 else is_dev_runtime()
	var policy: Dictionary = evaluate_overlay_policy(args, env_no, env_en, is_dev)
	if not bool(policy.get("allowed", false)):
		return policy
	var base_ver: String = base_ver_override.strip_edges() if base_ver_override.strip_edges() != "" else get_base_client_version()
	var local_meta: Dictionary = load_local_manifest(local_manifest_path) if local_manifest_path != "" else {}
	var dg: Dictionary = evaluate_downgrade_guard(local_meta, base_ver, local_data_version)
	if not bool(dg.get("allowed", false)):
		return dg
	return policy


static func format_guard_skip_log(guard: Dictionary, target_desc: String) -> String:
	var reason: String = str(guard.get("reason", "unknown"))
	if reason == "client_version_downgrade":
		return "UpdateManager: 拒绝热更降级覆写 %s (缓存版本 %s < 本地客户端版本 %s)" % [
			target_desc, str(guard.get("cached_version", "")), str(guard.get("local_version", ""))
		]
	if reason == "data_version_downgrade":
		return "UpdateManager: 拒绝热更资产降级覆写 %s (缓存数据版本 %d < 本地数据版本 %d)" % [
			target_desc, int(guard.get("cached_data_version", 0)), int(guard.get("local_data_version", 0))
		]
	return "UpdateManager: 跳过热更覆写 %s (原因: %s)" % [target_desc, reason]


static func apply_startup_patches(active_pck_path: String, local_manifest_path: String = "", local_data_version: int = 0) -> bool:
	var guard: Dictionary = evaluate_updates_guard(local_manifest_path, local_data_version)
	if not bool(guard.get("allowed", false)):
		if FileAccess.file_exists(active_pck_path) or str(guard.get("reason", "")).ends_with("downgrade"):
			push_warning(format_guard_skip_log(guard, active_pck_path))
		return false
	if not FileAccess.file_exists(active_pck_path):
		return false
	return ProjectSettings.load_resource_pack(active_pck_path, true)


static func resolve_asset_path(rel_path: String, overlay_assets_dir: String, fallback_root: String = "res://assets", local_manifest_path: String = "", local_data_version: int = 0) -> String:
	var clean_rel: String = rel_path.lstrip("/")
	var overlay_candidate: String = overlay_assets_dir.path_join(clean_rel)
	if FileAccess.file_exists(overlay_candidate):
		var guard: Dictionary = evaluate_updates_guard(local_manifest_path, local_data_version)
		if bool(guard.get("allowed", false)):
			return overlay_candidate
		if str(guard.get("reason", "")).ends_with("downgrade"):
			push_warning(format_guard_skip_log(guard, overlay_candidate))
	return fallback_root.path_join(clean_rel)


static func get_configured_manifest_url() -> String:
	ClientSettings.ensure_loaded()
	var from_settings: String = ClientSettings.get_string("updateManifestUrl", "").strip_edges()
	if from_settings != "":
		return from_settings
	var cfg: Dictionary = read_bundled_client_config()
	return str(cfg.get("update_manifest_url", "")).strip_edges()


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
	if rel_path == "" or rel_path.begins_with("/") or rel_path.contains("\\"):
		return false
	if rel_path.contains("..") or rel_path.contains(":"):
		return false
	return true


static func is_safe_version_tag(ver: String) -> bool:
	var trimmed: String = ver.strip_edges()
	if trimmed == "" or trimmed == "." or trimmed.contains("..") or trimmed.contains("/") or trimmed.contains("\\") or trimmed.contains(":"):
		return false
	var re: RegEx = RegEx.new()
	if re.compile("^[A-Za-z0-9._-]+$") != OK:
		return false
	return re.search(trimmed) != null


static func is_path_under_staging(candidate_path: String, staging_dir: String) -> bool:
	if candidate_path == "" or candidate_path.contains("\\"):
		return false
	var norm_root: String = staging_dir.simplify_path()
	if not norm_root.ends_with("/"):
		norm_root += "/"
	var norm_cand: String = candidate_path.simplify_path()
	if not (norm_cand.begins_with(norm_root) and norm_cand.length() > norm_root.length()):
		return false
	var abs_root: String = ProjectSettings.globalize_path(staging_dir).simplify_path()
	if not abs_root.ends_with("/"):
		abs_root += "/"
	var abs_cand: String = ProjectSettings.globalize_path(candidate_path).simplify_path()
	return abs_cand.begins_with(abs_root) and abs_cand.length() > abs_root.length()


static func is_valid_sha256(sha: String) -> bool:
	var s: String = sha.strip_edges().to_lower()
	if s.length() != 64:
		return false
	var re: RegEx = RegEx.new()
	if re.compile("^[0-9a-f]{64}$") != OK:
		return false
	return re.search(s) != null


static func make_backup_filename(idx: int, rel: String) -> String:
	return "%04d_%s.bak" % [idx, rel.sha256_text().substr(0, 16)]


static func build_local_manifest_meta(active_plan: Dictionary, local_manifest_path: String = "", local_data_version: int = 0) -> Dictionary:
	var meta: Dictionary = {
		"client_version": str(active_plan.get("latest_version", "")).strip_edges(),
		"engine_version": str(active_plan.get("engine_version", get_local_engine_version())).strip_edges(),
		"updated_at_unix": int(Time.get_unix_time_from_system()),
	}
	var plan_dv: int = int(active_plan.get("data_version", 0))
	var eff_dv: int = plan_dv if plan_dv > 0 else local_data_version
	if eff_dv <= 0 and local_manifest_path != "":
		eff_dv = int(load_local_manifest(local_manifest_path).get("data_version", 0))
	if eff_dv > 0:
		meta["data_version"] = eff_dv
	return meta


static func write_local_manifest_atomic(meta: Dictionary, target_path: String, data_version: int = 0) -> Error:
	var out_meta: Dictionary = meta.duplicate()
	if int(out_meta.get("data_version", 0)) <= 0 and data_version > 0:
		out_meta["data_version"] = data_version
	var abs_dst: String = ProjectSettings.globalize_path(target_path)
	var mk_err: Error = DirAccess.make_dir_recursive_absolute(abs_dst.get_base_dir())
	if mk_err != OK:
		return mk_err
	var tmp_path: String = target_path + ".tmp"
	var abs_tmp: String = ProjectSettings.globalize_path(tmp_path)
	var mf: FileAccess = FileAccess.open(tmp_path, FileAccess.WRITE)
	if mf == null:
		return FileAccess.get_open_error()
	mf.store_string(JSON.stringify(out_meta, "  ") + "\n")
	mf.close()
	var rename_err: Error = DirAccess.rename_absolute(abs_tmp, abs_dst)
	if rename_err != OK:
		if FileAccess.file_exists(target_path):
			var _rm_dst: Error = DirAccess.remove_absolute(abs_dst)
			rename_err = DirAccess.rename_absolute(abs_tmp, abs_dst)
		if rename_err != OK:
			var _rm_tmp: Error = DirAccess.remove_absolute(abs_tmp)
			return rename_err
	return OK


static func remove_dir_recursive_abs(abs_dir: String) -> void:
	var dir: DirAccess = DirAccess.open(abs_dir)
	if dir == null:
		return
	var _lb: Error = dir.list_dir_begin()
	var entry_name: String = dir.get_next()
	while entry_name != "":
		if entry_name != "." and entry_name != "..":
			var child_abs: String = abs_dir.path_join(entry_name)
			if dir.current_is_dir():
				remove_dir_recursive_abs(child_abs)
			else:
				var _rm_f: Error = DirAccess.remove_absolute(child_abs)
		entry_name = dir.get_next()
	dir.list_dir_end()
	var _rm_d: Error = DirAccess.remove_absolute(abs_dir)


static func cleanup_stage_dir(stage_dir: String, staging_dir: String) -> void:
	if stage_dir == "" or not is_path_under_staging(stage_dir, staging_dir):
		return
	var abs_stage: String = ProjectSettings.globalize_path(stage_dir).simplify_path()
	if DirAccess.dir_exists_absolute(abs_stage):
		remove_dir_recursive_abs(abs_stage)


static func rollback_backups(backups: Array[Dictionary]) -> void:
	for i: int in range(backups.size() - 1, -1, -1):
		var b: Dictionary = backups[i]
		var dst: String = str(b.get("dst", ""))
		var bak: String = str(b.get("bak", ""))
		if FileAccess.file_exists(dst):
			var _rm: Error = DirAccess.remove_absolute(dst)
		if bool(b.get("had_old", false)) and FileAccess.file_exists(bak):
			var _rb: Error = DirAccess.rename_absolute(bak, dst)


static func apply_staged_files(staged_files: Array[Dictionary], active_plan: Dictionary, active_pck_path: String, overlay_assets_dir: String, backup_dir: String, local_manifest_path: String, local_data_version: int = 0) -> Dictionary:
	var backups: Array[Dictionary] = []
	var has_pck: bool = false
	var abs_backup_dir: String = ProjectSettings.globalize_path(backup_dir)
	var _mk_b: Error = DirAccess.make_dir_recursive_absolute(abs_backup_dir)

	for idx: int in range(staged_files.size()):
		var item: Dictionary = staged_files[idx]
		var kind: String = str(item.get("kind", "asset"))
		var rel: String = str(item.get("path", ""))
		var stage_path: String = str(item.get("stage_path", ""))
		var dst_path: String = active_pck_path if kind == "pck" else overlay_assets_dir.path_join(rel)
		if kind == "pck":
			has_pck = true
		var abs_src: String = ProjectSettings.globalize_path(stage_path)
		var abs_dst: String = ProjectSettings.globalize_path(dst_path)
		var mk_err: Error = DirAccess.make_dir_recursive_absolute(abs_dst.get_base_dir())
		if mk_err != OK:
			rollback_backups(backups)
			return {"ok": false, "error": "创建目标目录失败: " + rel}
		var abs_bak: String = abs_backup_dir.path_join(make_backup_filename(idx, rel))
		var had_old: bool = FileAccess.file_exists(dst_path)
		if had_old:
			if FileAccess.file_exists(abs_bak):
				var _rm_b: Error = DirAccess.remove_absolute(abs_bak)
			var bak_err: Error = DirAccess.rename_absolute(abs_dst, abs_bak)
			if bak_err != OK:
				rollback_backups(backups)
				return {"ok": false, "error": "备份旧文件失败: " + rel}
		var mv_err: Error = DirAccess.rename_absolute(abs_src, abs_dst)
		if mv_err != OK:
			if had_old:
				var _rb: Error = DirAccess.rename_absolute(abs_bak, abs_dst)
			rollback_backups(backups)
			return {"ok": false, "error": "替换新文件失败: " + rel}
		backups.append({"dst": abs_dst, "bak": abs_bak, "had_old": had_old})

	var meta: Dictionary = build_local_manifest_meta(active_plan, local_manifest_path, local_data_version)
	var wm_err: Error = write_local_manifest_atomic(meta, local_manifest_path, int(meta.get("data_version", 0)))
	if wm_err != OK:
		push_warning("UpdateManager: failed to write local manifest (%d)" % wm_err)
	for b: Dictionary in backups:
		if bool(b.get("had_old", false)):
			var _rm_ok: Error = DirAccess.remove_absolute(str(b.get("bak", "")))
	return {"ok": true, "has_pck": has_pck}
