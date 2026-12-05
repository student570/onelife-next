class_name LoginScreen
extends Control
## Full-screen OneLife-Next login screen layered above LoginBackdrop.

const LOGIN_PREFS_PATH: String = "user://login_prefs.cfg"
const DEFAULT_ENDPOINT_FILE: String = "res://assets/client_endpoint.txt"
const FALLBACK_WS_URL: String = "ws://127.0.0.1:8005"

signal login_requested(url: String, identifier: String, key: String)
signal tutorial_requested(url: String, identifier: String, key: String)
signal cancel_login_requested
signal settings_requested
signal quit_game_requested

var url_edit: LineEdit = null
var id_edit: LineEdit = null
var key_edit: LineEdit = null
var status_lbl: Label = null
var login_btn: Button = null
var tutorial_btn: Button = null
var cancel_btn: Button = null
var key_toggle_btn: Button = null
var version_badge_lbl: Label = null
var asset_badge_lbl: Label = null
var card_panel: PanelContainer = null

var _pending_url: String = ""
var _pending_identifier: String = ""


func _init() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_STOP
	theme = UiTheme.get_theme()

	var center: CenterContainer = CenterContainer.new()
	center.set_anchors_preset(Control.PRESET_FULL_RECT)
	center.mouse_filter = Control.MOUSE_FILTER_PASS
	add_child(center)

	var root_v: VBoxContainer = VBoxContainer.new()
	root_v.custom_minimum_size = Vector2(490.0, 0.0)
	root_v.add_theme_constant_override("separation", 10)
	center.add_child(root_v)

	# Brand title & subtitle
	var brand_v: VBoxContainer = VBoxContainer.new()
	brand_v.add_theme_constant_override("separation", 2)
	root_v.add_child(brand_v)

	var title_lbl: Label = UiTheme.make_label("OneLife-Next", UiTheme.COLOR_GOLD, 32)
	title_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	brand_v.add_child(title_lbl)

	var sub_lbl: Label = UiTheme.make_label("一小时人生 · 现代化联机重制客户端", UiTheme.COLOR_CREAM, 13)
	sub_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	brand_v.add_child(sub_lbl)

	# Version & asset bundle status badges
	var badge_row: HBoxContainer = HBoxContainer.new()
	badge_row.alignment = BoxContainer.ALIGNMENT_CENTER
	badge_row.add_theme_constant_override("separation", 10)
	root_v.add_child(badge_row)

	version_badge_lbl = _make_badge("客户端 Godot " + UpdateManager.DEFAULT_ENGINE_VERSION, UiTheme.COLOR_AMBER)
	badge_row.add_child(version_badge_lbl)

	asset_badge_lbl = _make_badge("资产包: 待加载", UiTheme.COLOR_MUTED)
	badge_row.add_child(asset_badge_lbl)

	# Main Login Card
	card_panel = PanelContainer.new()
	card_panel.add_theme_stylebox_override(
		"panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT, UiTheme.COLOR_GOLD, 2, 10, 14)
	)
	root_v.add_child(card_panel)

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 7)
	card_panel.add_child(vbox)

	var card_hdr: Label = UiTheme.make_label("连接游戏服务端", UiTheme.COLOR_AMBER, 16)
	vbox.add_child(card_hdr)

	# Server URL + quick-fill presets
	var url_hdr_row: HBoxContainer = HBoxContainer.new()
	vbox.add_child(url_hdr_row)
	var url_lbl: Label = UiTheme.make_label("服务器地址 (WebSocket URL)", UiTheme.COLOR_MUTED, 12)
	url_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	url_hdr_row.add_child(url_lbl)

	var preset_local: Button = UiTheme.make_button("本地测试")
	var _ce: int = preset_local.pressed.connect(func() -> void: _fill_server_url(FALLBACK_WS_URL))
	url_hdr_row.add_child(preset_local)

	var preset_default: Button = UiTheme.make_button("默认端点")
	_ce = preset_default.pressed.connect(func() -> void: _fill_server_url(resolve_baked_or_fallback_url()))
	url_hdr_row.add_child(preset_default)

	url_edit = LineEdit.new()
	url_edit.text = resolve_default_ws_url()
	url_edit.placeholder_text = "ws://127.0.0.1:8005 或 wss://..."
	_ce = url_edit.text_submitted.connect(func(_t: String) -> void: submit_login())
	vbox.add_child(url_edit)

	# Account email
	vbox.add_child(UiTheme.make_label("账号邮箱", UiTheme.COLOR_MUTED, 12))
	id_edit = LineEdit.new()
	id_edit.text = resolve_default_identifier()
	id_edit.placeholder_text = "请输入邮箱地址（如 player@example.com）"
	_ce = id_edit.text_submitted.connect(func(_t: String) -> void: submit_login())
	vbox.add_child(id_edit)

	# Secret key + show/hide toggle
	vbox.add_child(UiTheme.make_label("账号密钥", UiTheme.COLOR_MUTED, 12))
	var key_row: HBoxContainer = HBoxContainer.new()
	key_row.add_theme_constant_override("separation", 6)
	vbox.add_child(key_row)

	key_edit = LineEdit.new()
	key_edit.secret = true
	key_edit.placeholder_text = "请输入账号密钥"
	key_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = key_edit.text_submitted.connect(func(_t: String) -> void: submit_login())
	key_row.add_child(key_edit)

	key_toggle_btn = UiTheme.make_button("显示")
	key_toggle_btn.custom_minimum_size = Vector2(62.0, 0.0)
	_ce = key_toggle_btn.pressed.connect(_on_toggle_key_visibility)
	key_row.add_child(key_toggle_btn)

	# Status feedback
	status_lbl = UiTheme.make_label("", UiTheme.COLOR_CREAM, 13)
	status_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	status_lbl.visible = false
	vbox.add_child(status_lbl)

	# Login / Cancel row
	var login_row: HBoxContainer = HBoxContainer.new()
	login_row.add_theme_constant_override("separation", 8)
	vbox.add_child(login_row)

	login_btn = UiTheme.make_button("登录并进入世界")
	login_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	login_btn.custom_minimum_size = Vector2(0.0, 36.0)
	_ce = login_btn.pressed.connect(submit_login)
	login_row.add_child(login_btn)

	cancel_btn = UiTheme.make_button("取消连接")
	cancel_btn.visible = false
	_ce = cancel_btn.pressed.connect(func() -> void:
		set_login_busy(false)
		set_login_feedback("已取消连接", false)
		cancel_login_requested.emit()
	)
	login_row.add_child(cancel_btn)

	# Tutorial entry button
	tutorial_btn = UiTheme.make_button("新手教程（推荐）")
	tutorial_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	tutorial_btn.custom_minimum_size = Vector2(0.0, 32.0)
	_ce = tutorial_btn.pressed.connect(submit_tutorial)
	vbox.add_child(tutorial_btn)
	refresh_tutorial_button()

	# Footer actions
	var foot_row: HBoxContainer = HBoxContainer.new()
	foot_row.add_theme_constant_override("separation", 8)
	vbox.add_child(foot_row)

	var sbtn: Button = UiTheme.make_button("游戏设置")
	sbtn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = sbtn.pressed.connect(func() -> void: settings_requested.emit())
	foot_row.add_child(sbtn)

	var qbtn: Button = UiTheme.make_button("退出游戏")
	_ce = qbtn.pressed.connect(func() -> void: quit_game_requested.emit())
	foot_row.add_child(qbtn)

	# Concise onboarding guide strip
	var guide_panel: PanelContainer = PanelContainer.new()
	guide_panel.add_theme_stylebox_override(
		"panel", UiTheme.make_panel_style(UiTheme.COLOR_WALNUT_SOFT, Color(0.55, 0.40, 0.22, 0.55), 1, 6)
	)
	root_v.add_child(guide_panel)
	var guide_lbl: Label = UiTheme.make_label(
		"快捷指引：WASD 移动 · E 拾取 · Q 放下 · T 配方图鉴 · R 社交 · H 帮助 · ESC 系统菜单",
		UiTheme.COLOR_MUTED,
		11,
	)
	guide_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	guide_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	guide_panel.add_child(guide_lbl)


func _make_badge(txt: String, col: Color) -> Label:
	var lbl: Label = UiTheme.make_label(txt, col, 12)
	lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	return lbl


func _fill_server_url(url: String) -> void:
	if url_edit != null:
		url_edit.text = url


func _on_toggle_key_visibility() -> void:
	if key_edit == null or key_toggle_btn == null:
		return
	key_edit.secret = not key_edit.secret
	key_toggle_btn.text = "显示" if key_edit.secret else "隐藏"


func refresh_asset_status(loader: AssetBundleLoader, catalog_missing: bool = false) -> void:
	if asset_badge_lbl == null:
		return
	if loader != null and loader.loaded:
		asset_badge_lbl.text = "资产包: 已就绪 (%d 物品)" % loader.base_objects.size()
		asset_badge_lbl.add_theme_color_override("font_color", UiTheme.COLOR_MINT)
	elif catalog_missing:
		asset_badge_lbl.text = "资产包: 缺失 (未找到 client_catalog.msgpack)"
		asset_badge_lbl.add_theme_color_override("font_color", UiTheme.COLOR_CRIMSON)
	else:
		asset_badge_lbl.text = "资产包: 离线基础模式"
		asset_badge_lbl.add_theme_color_override("font_color", UiTheme.COLOR_MUTED)


static func resolve_baked_or_fallback_url() -> String:
	if FileAccess.file_exists(DEFAULT_ENDPOINT_FILE):
		var f: FileAccess = FileAccess.open(DEFAULT_ENDPOINT_FILE, FileAccess.READ)
		if f != null:
			var baked_url: String = f.get_as_text().strip_edges()
			f.close()
			if baked_url != "":
				return baked_url
	return FALLBACK_WS_URL


static func resolve_default_ws_url() -> String:
	var cfg: ConfigFile = ConfigFile.new()
	if cfg.load(LOGIN_PREFS_PATH) == OK:
		var saved_url: String = str(cfg.get_value("login", "url", "")).strip_edges()
		if saved_url != "":
			return saved_url
	return resolve_baked_or_fallback_url()


static func resolve_default_identifier() -> String:
	var cfg: ConfigFile = ConfigFile.new()
	if cfg.load(LOGIN_PREFS_PATH) == OK:
		var saved_id: String = str(cfg.get_value("login", "identifier", "")).strip_edges()
		if is_valid_email(saved_id):
			return saved_id
	return ""


static func save_login_prefs(url: String, identifier: String) -> void:
	var cfg: ConfigFile = ConfigFile.new()
	var _load_err: Error = cfg.load(LOGIN_PREFS_PATH)
	cfg.set_value("login", "url", url)
	cfg.set_value("login", "identifier", identifier)
	var _save_err: Error = cfg.save(LOGIN_PREFS_PATH)


static func is_valid_ws_url(url: String) -> bool:
	if " " in url or "\t" in url or "\n" in url or "\r" in url:
		return false
	if url.begins_with("ws://"):
		return url.length() > 5
	if url.begins_with("wss://"):
		return url.length() > 6
	return false


static func is_valid_email(raw: String) -> bool:
	if raw == "" or raw.length() > 254:
		return false
	for i: int in range(raw.length()):
		var code: int = raw.unicode_at(i)
		if code <= 32 or code == 127:
			return false
	var parts: PackedStringArray = raw.split("@", true)
	if parts.size() != 2:
		return false
	var local: String = parts[0]
	var domain: String = parts[1]
	if local == "" or local.length() > 64 or domain == "":
		return false
	if not domain.contains(".") or domain.begins_with(".") or domain.ends_with(".") or domain.contains(".."):
		return false
	return true


func _validate_login_inputs(url: String, identifier: String, key: String) -> bool:
	if not is_valid_ws_url(url):
		set_login_feedback("服务器地址无效，必须以 ws:// 或 wss:// 开头", true)
		return false
	if not is_valid_email(identifier):
		set_login_feedback("请输入有效的邮箱地址", true)
		return false
	if key == "":
		set_login_feedback("请输入账号密钥", true)
		return false
	return true


func submit_login() -> void:
	if login_btn != null and login_btn.disabled:
		return
	var url: String = url_edit.text.strip_edges() if url_edit != null else ""
	var identifier: String = id_edit.text.strip_edges() if id_edit != null else ""
	var key: String = key_edit.text.strip_edges() if key_edit != null else ""
	if not _validate_login_inputs(url, identifier, key):
		return
	_pending_url = url
	_pending_identifier = identifier
	set_login_busy(true)
	set_login_feedback("正在连接服务端...", false)
	login_requested.emit(_pending_url, _pending_identifier, key)


func refresh_tutorial_button() -> void:
	if tutorial_btn == null:
		return
	ClientSettings.ensure_loaded()
	var done: bool = ClientSettings.get_int("tutorialDone", 0) == 1
	if done:
		tutorial_btn.text = "重玩新手教程（已完成）"
		tutorial_btn.add_theme_color_override("font_color", UiTheme.COLOR_MINT)
		tutorial_btn.add_theme_stylebox_override("normal", UiTheme._make_button_style(Color(0.11, 0.21, 0.14, 0.94), UiTheme.COLOR_MINT, 1))
		tutorial_btn.add_theme_stylebox_override("hover", UiTheme._make_button_style(Color(0.15, 0.28, 0.18, 0.98), UiTheme.COLOR_CREAM, 1))
	else:
		tutorial_btn.text = "新手教程（推荐）"
		tutorial_btn.add_theme_color_override("font_color", UiTheme.COLOR_GOLD)
		tutorial_btn.add_theme_stylebox_override("normal", UiTheme._make_button_style(Color(0.26, 0.18, 0.08, 0.96), UiTheme.COLOR_GOLD, 2))
		tutorial_btn.add_theme_stylebox_override("hover", UiTheme._make_button_style(Color(0.34, 0.24, 0.11, 0.98), UiTheme.COLOR_GOLD, 2))


func submit_tutorial() -> void:
	if tutorial_btn != null and tutorial_btn.disabled:
		return
	var url: String = url_edit.text.strip_edges() if url_edit != null else ""
	var identifier: String = id_edit.text.strip_edges() if id_edit != null else ""
	var key: String = key_edit.text.strip_edges() if key_edit != null else ""
	if not _validate_login_inputs(url, identifier, key):
		return
	_pending_url = url
	_pending_identifier = identifier
	set_login_busy(true)
	set_login_feedback("正在进入新手教程...", false)
	tutorial_requested.emit(_pending_url, _pending_identifier, key)


func commit_pending_prefs() -> void:
	if _pending_url != "" or _pending_identifier != "":
		save_login_prefs(_pending_url, _pending_identifier)


func clear_pending() -> void:
	_pending_url = ""
	_pending_identifier = ""


func clear_secret_key() -> void:
	if key_edit != null:
		key_edit.text = ""
		key_edit.secret = true
	if key_toggle_btn != null:
		key_toggle_btn.text = "显示"


func release_inputs_focus() -> void:
	if url_edit != null:
		url_edit.release_focus()
	if id_edit != null:
		id_edit.release_focus()
	if key_edit != null:
		key_edit.release_focus()


func set_login_busy(busy: bool) -> void:
	if login_btn != null:
		login_btn.disabled = busy
		login_btn.text = "连接中..." if busy else "登录并进入世界"
	if tutorial_btn != null:
		tutorial_btn.disabled = busy
	if cancel_btn != null:
		cancel_btn.visible = busy


func set_login_feedback(msg: String, is_error: bool = false) -> void:
	if status_lbl == null:
		return
	status_lbl.text = msg
	status_lbl.visible = msg != ""
	status_lbl.add_theme_color_override(
		"font_color", UiTheme.COLOR_CRIMSON if is_error else UiTheme.COLOR_AMBER
	)
