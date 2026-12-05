class_name UpdateModal
extends Control
## Modal dialog prompting older clients to perform incremental updates or open engine download page.

signal update_confirmed(plan: Dictionary)
signal update_cancelled()
signal update_later_requested()
signal restart_requested()
signal retry_check_requested()
signal open_settings_requested()

var _panel: PanelContainer = null
var _title_lbl: Label = null
var _version_lbl: Label = null
var _summary_lbl: Label = null
var _changelog_lbl: RichTextLabel = null
var _progress_bar: ProgressBar = null
var _status_lbl: Label = null
var _primary_btn: Button = null
var _later_btn: Button = null
var _cancel_btn: Button = null
var _settings_btn: Button = null
var _plan: Dictionary = {}
var _is_forced: bool = false
var _is_downloading: bool = false
var _is_completed: bool = false
var _needs_restart: bool = false
var _can_dismiss_error: bool = false


func _ready() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_STOP
	visible = false
	theme = UiTheme.get_theme()

	var center: CenterContainer = CenterContainer.new()
	center.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	add_child(center)

	_panel = PanelContainer.new()
	_panel.custom_minimum_size = Vector2(500.0, 340.0)
	_panel.add_theme_stylebox_override("panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT, UiTheme.COLOR_GOLD))
	center.add_child(_panel)

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 10)
	_panel.add_child(vbox)

	_title_lbl = UiTheme.make_label("发现新版本", UiTheme.COLOR_GOLD, 20)
	_title_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(_title_lbl)

	_version_lbl = UiTheme.make_label("", UiTheme.COLOR_AMBER, 13)
	_version_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(_version_lbl)

	_summary_lbl = UiTheme.make_label("", UiTheme.COLOR_CREAM, 13)
	_summary_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	vbox.add_child(_summary_lbl)

	_changelog_lbl = RichTextLabel.new()
	_changelog_lbl.custom_minimum_size = Vector2(460.0, 100.0)
	_changelog_lbl.fit_content = false
	_changelog_lbl.scroll_active = true
	vbox.add_child(_changelog_lbl)

	_progress_bar = ProgressBar.new()
	_progress_bar.min_value = 0.0
	_progress_bar.max_value = 100.0
	_progress_bar.value = 0.0
	_progress_bar.visible = false
	vbox.add_child(_progress_bar)

	_status_lbl = UiTheme.make_label("", UiTheme.COLOR_MUTED, 12)
	_status_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	vbox.add_child(_status_lbl)

	var btn_row: HBoxContainer = HBoxContainer.new()
	btn_row.alignment = BoxContainer.ALIGNMENT_CENTER
	btn_row.add_theme_constant_override("separation", 12)
	vbox.add_child(btn_row)

	_primary_btn = UiTheme.make_button("立即增量更新")
	var _ce: int = _primary_btn.pressed.connect(_on_primary_pressed)
	btn_row.add_child(_primary_btn)

	_later_btn = UiTheme.make_button("稍后提醒")
	_ce = _later_btn.pressed.connect(_on_later_pressed)
	btn_row.add_child(_later_btn)

	_cancel_btn = UiTheme.make_button("取消下载")
	_cancel_btn.visible = false
	_ce = _cancel_btn.pressed.connect(_on_cancel_pressed)
	btn_row.add_child(_cancel_btn)

	_settings_btn = UiTheme.make_button("打开设置")
	_settings_btn.visible = false
	_ce = _settings_btn.pressed.connect(_on_settings_pressed)
	btn_row.add_child(_settings_btn)


func is_modal_open() -> bool:
	return visible


func _has_valid_plan() -> bool:
	if bool(_plan.get("engine_upgrade_required", false)):
		return false
	if not _plan.has("delta_files"):
		return false
	var files_raw: Variant = _plan.get("delta_files", null)
	if not (files_raw is Array):
		return false
	var latest_ver: String = str(_plan.get("latest_version", "")).strip_edges()
	if latest_ver == "" or not UpdateFileOps.is_safe_version_tag(latest_ver):
		return false
	var files_arr: Array = files_raw
	if not files_arr.is_empty():
		return true
	var needs_up: bool = bool(_plan.get("needs_update", false)) or bool(_plan.get("has_update", false)) or bool(_plan.get("forced", false))
	return needs_up


func show_update_plan(plan: Dictionary) -> void:
	_plan = plan
	_is_forced = bool(plan.get("forced", false))
	_is_downloading = false
	_is_completed = false
	_needs_restart = false
	_can_dismiss_error = false

	var cur_v: String = str(plan.get("current_version", "?"))
	var new_v: String = str(plan.get("latest_version", "?"))
	var engine_up: bool = bool(plan.get("engine_upgrade_required", false))
	var delta_cnt: int = int(plan.get("delta_file_count", 0))
	var skip_cnt: int = int(plan.get("skipped_file_count", 0))
	var total_b: int = int(plan.get("total_download_bytes", 0))
	var valid_plan: bool = _has_valid_plan()

	if _title_lbl != null:
		_title_lbl.text = "必须更新客户端" if _is_forced else "发现客户端新版本"
	if _version_lbl != null:
		_version_lbl.text = "当前版本: v%s  →  最新版本: v%s" % [cur_v, new_v]
	if _summary_lbl != null:
		if engine_up:
			_summary_lbl.text = "本次更新包含引擎升级，请点击下方按钮前往下载新版安装包。"
		elif delta_cnt == 0 and valid_plan:
			_summary_lbl.text = "本地文件已与最新版本一致（自动跳过 %d 个未变文件），点击确认即可同步版本号。" % skip_cnt
		else:
			_summary_lbl.text = "增量更新仅需下载 %d 个变更文件（%s），自动跳过 %d 个未变文件。" % [
				delta_cnt,
				_format_bytes(total_b),
				skip_cnt,
			]
	if _changelog_lbl != null:
		_changelog_lbl.clear()
		var cl_raw: Variant = plan.get("changelog", [])
		if cl_raw is PackedStringArray:
			var cl_psa: PackedStringArray = cl_raw
			for line: String in cl_psa:
				_changelog_lbl.add_text("• " + line + "\n")
		elif cl_raw is Array:
			var cl_arr: Array = cl_raw
			for line_v: Variant in cl_arr:
				_changelog_lbl.add_text("• " + str(line_v) + "\n")
	if _progress_bar != null:
		_progress_bar.visible = false
		_progress_bar.value = 0.0
	if _status_lbl != null:
		_status_lbl.text = "当前版本过旧，请更新后继续连接服务器。" if _is_forced else "更新过程中不会覆盖你的本地设置。"
		_status_lbl.add_theme_color_override("font_color", UiTheme.COLOR_CRIMSON if _is_forced else UiTheme.COLOR_MUTED)
	if _primary_btn != null:
		_primary_btn.disabled = false
		if engine_up:
			_primary_btn.text = "前往下载页面"
		elif not valid_plan:
			_primary_btn.text = "重新检查更新"
		else:
			_primary_btn.text = "立即增量更新"
	if _later_btn != null:
		_later_btn.text = "稍后提醒"
		_later_btn.visible = not _is_forced
	if _cancel_btn != null:
		_cancel_btn.visible = false
	if _settings_btn != null:
		_settings_btn.visible = _is_forced and not valid_plan and not engine_up
	visible = true


func show_outdated_fallback(reason: String) -> void:
	_plan = {"forced": true}
	_is_forced = true
	_is_downloading = false
	_is_completed = false
	_needs_restart = false
	_can_dismiss_error = false
	if _title_lbl != null:
		_title_lbl.text = "客户端版本过旧"
	if _version_lbl != null:
		_version_lbl.text = "当前版本: v%s" % UpdateManager.get_local_client_version()
	if _summary_lbl != null:
		_summary_lbl.text = "服务端拒绝了旧版连接：%s" % reason
	if _changelog_lbl != null:
		_changelog_lbl.clear()
		_changelog_lbl.add_text("正在查询 Cloudflare R2 最新增量更新清单...\n")
	if _progress_bar != null:
		_progress_bar.visible = false
	if _status_lbl != null:
		_status_lbl.text = "若长时间无响应，请检查网络或在设置中确认更新源地址。"
		_status_lbl.add_theme_color_override("font_color", UiTheme.COLOR_CRIMSON)
	if _primary_btn != null:
		_primary_btn.disabled = true
		_primary_btn.text = "检查更新中..."
	if _later_btn != null:
		_later_btn.visible = false
	if _cancel_btn != null:
		_cancel_btn.visible = false
	if _settings_btn != null:
		_settings_btn.visible = false
	visible = true


func set_progress(done_bytes: int, total_bytes: int, done_files: int, total_files: int, current_file: String) -> void:
	_is_downloading = true
	_can_dismiss_error = false
	if _progress_bar != null:
		_progress_bar.visible = true
		var pct: float = (float(done_bytes) / float(maxi(1, total_bytes))) * 100.0 if total_bytes > 0 else (float(done_files) / float(maxi(1, total_files))) * 100.0
		_progress_bar.value = clampf(pct, 0.0, 100.0)
	if _status_lbl != null:
		_status_lbl.text = "正在下载 [%d/%d] %s (%s / %s)" % [
			done_files,
			total_files,
			current_file,
			_format_bytes(done_bytes),
			_format_bytes(total_bytes),
		]
		_status_lbl.add_theme_color_override("font_color", UiTheme.COLOR_CREAM)
	if _primary_btn != null:
		_primary_btn.disabled = true
	if _later_btn != null:
		_later_btn.visible = false
	if _cancel_btn != null:
		_cancel_btn.visible = true
	if _settings_btn != null:
		_settings_btn.visible = false


func set_completed(needs_restart: bool) -> void:
	_is_downloading = false
	_is_completed = true
	_needs_restart = needs_restart
	_can_dismiss_error = false
	if _progress_bar != null:
		_progress_bar.visible = true
		_progress_bar.value = 100.0
	if _status_lbl != null:
		_status_lbl.text = "增量更新已完成并通过 SHA-256 校验，请重启客户端以应用更新。" if needs_restart else "增量更新已完成！"
		_status_lbl.add_theme_color_override("font_color", UiTheme.COLOR_MINT)
	if _primary_btn != null:
		_primary_btn.disabled = false
		_primary_btn.text = "立即重启" if needs_restart else "完成"
	if _cancel_btn != null:
		_cancel_btn.visible = false
	if _later_btn != null:
		_later_btn.visible = false
	if _settings_btn != null:
		_settings_btn.visible = false


func set_error(err_msg: String) -> void:
	_is_downloading = false
	var valid_plan: bool = _has_valid_plan()
	if _status_lbl != null:
		_status_lbl.text = "更新失败: " + err_msg
		_status_lbl.add_theme_color_override("font_color", UiTheme.COLOR_CRIMSON)
	if _primary_btn != null:
		_primary_btn.disabled = false
		_primary_btn.text = "重试增量更新" if valid_plan else "重新检查更新"
	if _cancel_btn != null:
		_cancel_btn.visible = false
	_can_dismiss_error = _is_forced and not valid_plan
	if _later_btn != null:
		_later_btn.text = "返回登录" if _can_dismiss_error else "稍后提醒"
		_later_btn.visible = (not _is_forced) or _can_dismiss_error
	if _settings_btn != null:
		_settings_btn.visible = _is_forced and not valid_plan


func _on_primary_pressed() -> void:
	if _is_completed:
		visible = false
		if _needs_restart:
			restart_requested.emit()
		return
	if bool(_plan.get("engine_upgrade_required", false)):
		var url: String = str(_plan.get("full_package_url", "")).strip_edges()
		if url != "":
			var _err: Error = OS.shell_open(url)
		return
	if not _has_valid_plan():
		if _primary_btn != null:
			_primary_btn.disabled = true
			_primary_btn.text = "检查更新中..."
		retry_check_requested.emit()
		return
	update_confirmed.emit(_plan)


func _on_settings_pressed() -> void:
	open_settings_requested.emit()


func _on_later_pressed() -> void:
	if _is_downloading:
		if _status_lbl != null:
			_status_lbl.text = "更新进行中，请先点击取消下载"
			_status_lbl.add_theme_color_override("font_color", UiTheme.COLOR_AMBER)
		return
	if _is_completed and not _needs_restart:
		visible = false
		return
	if _is_forced and not _can_dismiss_error:
		if _status_lbl != null:
			_status_lbl.text = "必须完成此更新后才能继续"
			_status_lbl.add_theme_color_override("font_color", UiTheme.COLOR_CRIMSON)
		return
	visible = false
	update_later_requested.emit()


func _on_cancel_pressed() -> void:
	_is_downloading = false
	update_cancelled.emit()
	set_error("已取消下载")


static func _format_bytes(num_bytes: int) -> String:
	if num_bytes < 1024:
		return "%d B" % num_bytes
	if num_bytes < 1024 * 1024:
		return "%.1f KB" % (float(num_bytes) / 1024.0)
	return "%.2f MB" % (float(num_bytes) / (1024.0 * 1024.0))
