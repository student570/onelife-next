class_name UpdateDeltaPlanner
extends RefCounted
## Semver comparison, local PCK SHA-256 resolution, and delta plan computation for UpdateManager.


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


static func resolve_local_pck_sha256(local_pck_path: String, active_pck_path: String, cur_ver: String) -> String:
	if FileAccess.file_exists(local_pck_path):
		return UpdateFileOps.compute_file_sha256(local_pck_path)
	if local_pck_path == active_pck_path:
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
					return UpdateFileOps.compute_file_sha256(cand)
	return ""


static func compute_delta_plan(
	manifest: Dictionary,
	local_version: String,
	local_engine: String,
	platform_key: String,
	base_assets_root: String,
	overlay_assets_root: String,
	local_pck_path: String,
	active_pck_path: String,
	local_manifest_path: String
) -> Dictionary:
	var cur_ver: String = local_version if local_version != "" else UpdateFileOps.get_local_client_version(local_manifest_path)
	var cur_eng: String = local_engine if local_engine != "" else UpdateFileOps.get_local_engine_version()
	var plat: String = platform_key if platform_key != "" else UpdateFileOps.get_platform_key()

	var latest_ver: String = str(manifest.get("client_version", "")).strip_edges()
	var min_ver: String = str(manifest.get("min_compatible_version", "0.0.0")).strip_edges()
	var remote_eng: String = str(manifest.get("engine_version", cur_eng)).strip_edges()
	if latest_ver != "" and not UpdateFileOps.is_safe_version_tag(latest_ver):
		var empty_files: Array[Dictionary] = []
		return {
			"current_version": cur_ver,
			"latest_version": "",
			"min_compatible_version": min_ver,
			"engine_version": remote_eng,
			"forced": false,
			"has_update": false,
			"engine_upgrade_required": false,
			"full_package_url": "",
			"changelog": PackedStringArray(),
			"delta_files": empty_files,
			"delta_file_count": 0,
			"skipped_file_count": 0,
			"total_download_bytes": 0,
			"error": "invalid_latest_version",
		}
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
				if UpdateFileOps.is_valid_sha256(pck_sha) and pck_url != "":
					var cur_pck_sha: String = resolve_local_pck_sha256(local_pck_path, active_pck_path, cur_ver)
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
			if not UpdateFileOps.is_safe_rel_path(rel) or not UpdateFileOps.is_valid_sha256(want_sha) or url == "":
				continue
			var overlay_p: String = overlay_assets_root.path_join(rel)
			var base_p: String = base_assets_root.path_join(rel)
			var local_sha: String = ""
			if FileAccess.file_exists(overlay_p):
				local_sha = UpdateFileOps.compute_file_sha256(overlay_p)
			elif FileAccess.file_exists(base_p):
				local_sha = UpdateFileOps.compute_file_sha256(base_p)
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
