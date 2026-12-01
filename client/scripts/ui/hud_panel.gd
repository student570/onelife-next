class_name HudPanel
extends CanvasLayer
## Complete 002.md/003.md walnut + warm amber HUD hosting stats, lineage, login, and modular panels.

const UiThemeScript = preload("res://scripts/ui/ui_theme.gd")
const ChatPanelScript = preload("res://scripts/ui/chat_panel.gd")
const SocialPanelScript = preload("res://scripts/ui/social_panel.gd")
const DeathModalScript = preload("res://scripts/ui/death_modal.gd")
const AdminPanelScript = preload("res://scripts/ui/admin_panel.gd")
const LOGIN_PREFS_PATH: String = "user://login_prefs.cfg"
const DEFAULT_ENDPOINT_FILE: String = "res://assets/client_endpoint.txt"
const FALLBACK_WS_URL: String = "ws://127.0.0.1:8005"

signal login_requested(url: String, identifier: String, key: String)
signal mute_toggled(muted: bool)

var asset_loader: AssetBundleLoader = null
var chat_panel: ChatPanelScript = null
var social_panel: SocialPanelScript = null
var death_modal: DeathModalScript = null
var admin_panel: AdminPanelScript = null

var _login_box: PanelContainer = null
var _url_edit: LineEdit = null
var _id_edit: LineEdit = null
var _key_edit: LineEdit = null
var _status_label: Label = null
var _food_bar: ProgressBar = null
var _lineage_label: Label = null
var _vog_banner: Label = null
var _mute_btn: Button = null
var _social_btn: Button = null
var _admin_btn: Button = null

var _muted: bool = false
var _is_eve: bool = false
var _mother_name: String = ""
var _lineage_eve_id: int = 0
var _has_home: bool = false
var _home_x: int = 0
var _home_y: int = 0
var _soul_id: String = ""
var _player_tile: Vector2i = Vector2i.ZERO


func _ready() -> void:
	var top_bar: PanelContainer = PanelContainer.new()
	top_bar.set_anchors_preset(Control.PRESET_TOP_WIDE)
	top_bar.custom_minimum_size = Vector2(0.0, 68.0)
	top_bar.add_theme_stylebox_override("panel", UiThemeScript.make_panel_style())
	add_child(top_bar)

	var top_vbox: VBoxContainer = VBoxContainer.new()
	top_bar.add_child(top_vbox)

	var row1: HBoxContainer = HBoxContainer.new()
	top_vbox.add_child(row1)
	_status_label = UiThemeScript.make_label("OneLife-Next Thin Client | 未连接", UiThemeScript.COLOR_CREAM, 14)
	_status_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row1.add_child(_status_label)

	_food_bar = ProgressBar.new()
	_food_bar.custom_minimum_size = Vector2(120.0, 16.0)
	_food_bar.show_percentage = false
	_food_bar.max_value = 20.0
	_food_bar.value = 0.0
	row1.add_child(_food_bar)

	_mute_btn = UiThemeScript.make_button("静音")
	_mute_btn.pressed.connect(_on_mute_pressed)
	row1.add_child(_mute_btn)

	_social_btn = UiThemeScript.make_button("社交 [R]")
	_social_btn.visible = false
	_social_btn.pressed.connect(func() -> void: social_panel.toggle_panel())
	row1.add_child(_social_btn)

	_admin_btn = UiThemeScript.make_button("管理 [F1]")
	_admin_btn.visible = false
	_admin_btn.pressed.connect(func() -> void: admin_panel.toggle_panel())
	row1.add_child(_admin_btn)

	var row2: HBoxContainer = HBoxContainer.new()
	top_vbox.add_child(row2)
	_lineage_label = UiThemeScript.make_label("谱系: 未进入世界", UiThemeScript.COLOR_AMBER, 13)
	_lineage_label.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row2.add_child(_lineage_label)

	_vog_banner = UiThemeScript.make_label("", UiThemeScript.COLOR_GOLD, 13)
	_vog_banner.visible = false
	row2.add_child(_vog_banner)

	chat_panel = ChatPanelScript.new()
	chat_panel.visible = false
	add_child(chat_panel)

	social_panel = SocialPanelScript.new()
	add_child(social_panel)

	admin_panel = AdminPanelScript.new()
	add_child(admin_panel)

	death_modal = DeathModalScript.new()
	death_modal.return_to_login_requested.connect(func() -> void: show_login_panel("已返回登录"))
	add_child(death_modal)

	_build_login_box()


func _build_login_box() -> void:
	_login_box = PanelContainer.new()
	_login_box.anchor_left = 0.5
	_login_box.anchor_right = 0.5
	_login_box.anchor_top = 0.5
	_login_box.anchor_bottom = 0.5
	_login_box.offset_left = -200.0
	_login_box.offset_right = 200.0
	_login_box.offset_top = -110.0
	_login_box.offset_bottom = 110.0
	_login_box.add_theme_stylebox_override("panel", UiThemeScript.make_panel_style())
	add_child(_login_box)

	var vbox: VBoxContainer = VBoxContainer.new()
	_login_box.add_child(vbox)
	vbox.add_child(UiThemeScript.make_label("连接 OneLife-Next 服务端", UiThemeScript.COLOR_AMBER, 16))

	_url_edit = LineEdit.new()
	_url_edit.text = _resolve_default_ws_url()
	_url_edit.text_submitted.connect(func(_t: String) -> void: _on_login_pressed())
	vbox.add_child(_url_edit)

	_id_edit = LineEdit.new()
	_id_edit.text = _resolve_default_identifier()
	_id_edit.placeholder_text = "账号邮箱或灵魂 ID"
	_id_edit.text_submitted.connect(func(_t: String) -> void: _on_login_pressed())
	vbox.add_child(_id_edit)

	_key_edit = LineEdit.new()
	_key_edit.secret = true
	_key_edit.placeholder_text = "输入登录密钥"
	_key_edit.text_submitted.connect(func(_t: String) -> void: _on_login_pressed())
	vbox.add_child(_key_edit)

	var btn: Button = UiThemeScript.make_button("登录并进入世界")
	btn.pressed.connect(_on_login_pressed)
	vbox.add_child(btn)


func _resolve_default_ws_url() -> String:
	var cfg: ConfigFile = ConfigFile.new()
	if cfg.load(LOGIN_PREFS_PATH) == OK:
		var saved_url: String = str(cfg.get_value("login", "url", "")).strip_edges()
		if saved_url != "":
			return saved_url
	if FileAccess.file_exists(DEFAULT_ENDPOINT_FILE):
		var f: FileAccess = FileAccess.open(DEFAULT_ENDPOINT_FILE, FileAccess.READ)
		if f != null:
			var baked_url: String = f.get_as_text().strip_edges()
			f.close()
			if baked_url != "":
				return baked_url
	return FALLBACK_WS_URL


func _resolve_default_identifier() -> String:
	var cfg: ConfigFile = ConfigFile.new()
	if cfg.load(LOGIN_PREFS_PATH) == OK:
		var saved_id: String = str(cfg.get_value("login", "identifier", "")).strip_edges()
		if saved_id != "":
			return saved_id
	return "player1"


func _save_login_prefs(url: String, identifier: String) -> void:
	var cfg: ConfigFile = ConfigFile.new()
	cfg.load(LOGIN_PREFS_PATH)
	cfg.set_value("login", "url", url)
	cfg.set_value("login", "identifier", identifier)
	cfg.save(LOGIN_PREFS_PATH)


func _on_login_pressed() -> void:
	var url: String = _url_edit.text.strip_edges()
	var identifier: String = _id_edit.text.strip_edges()
	var key: String = _key_edit.text.strip_edges()
	_save_login_prefs(url, identifier)
	login_requested.emit(url, identifier, key)


func _on_mute_pressed() -> void:
	_muted = not _muted
	_mute_btn.text = "取消静音" if _muted else "静音"
	mute_toggled.emit(_muted)


func set_auth_soul_id(sid: Variant) -> void:
	if sid != null and str(sid) != "":
		_soul_id = str(sid)
	else:
		_soul_id = ""


func set_welcome(msg: Dictionary) -> void:
	var eid: int = int(msg.get("player_entity_id", 0))
	var role_str: String = str(msg.get("role", "player"))
	var is_admin: bool = role_str == "admin"
	_social_btn.visible = true
	_admin_btn.visible = is_admin
	admin_panel.set_admin_enabled(is_admin)
	_is_eve = bool(msg.get("is_eve", false))
	_mother_name = str(msg.get("mother_name", ""))
	_lineage_eve_id = int(msg.get("lineage_eve_id", 0))
	_has_home = bool(msg.get("has_home", false))
	_home_x = int(msg.get("home_x", 0))
	_home_y = int(msg.get("home_y", 0))
	var w_soul: Variant = msg.get("soul_id", null)
	if w_soul != null and str(w_soul) != "":
		_soul_id = str(w_soul)
	_player_tile = Vector2i(int(msg.get("birth_x", 0)), int(msg.get("birth_y", 0)))
	chat_panel.visible = true
	death_modal.visible = false
	set_logged_in(eid)
	_refresh_lineage_label()


func set_logged_in(entity_id: int) -> void:
	if _login_box != null:
		_login_box.visible = false
	set_status("在线 | 实体 #%d | WASD 移动 | E 拾取 | Q 放下" % entity_id)


func set_soul_awaken(msg: Dictionary) -> void:
	_soul_id = str(msg.get("soul_id", ""))
	_refresh_lineage_label()


func set_player_tile(tile: Vector2i) -> void:
	_player_tile = tile
	_refresh_lineage_label()


func set_vog_state(msg: Dictionary) -> void:
	var enabled: bool = bool(msg.get("enabled", false))
	var cx: int = int(msg.get("center_x", 0))
	var cy: int = int(msg.get("center_y", 0))
	_vog_banner.visible = enabled
	if enabled:
		_vog_banner.text = "VoG 上帝视角 (%d, %d)" % [cx, cy]


func update_stats(msg: Dictionary) -> void:
	var age: float = float(msg.get("age", 0.0))
	var food: int = int(msg.get("food", 0))
	var max_food: int = int(msg.get("max_food", 0))
	var temp: float = float(msg.get("temperature", 0.5))
	var yum: int = int(msg.get("yum_bonus", 0))
	var craving_id: int = int(msg.get("craving_id", 0))
	var last_ate_id: int = int(msg.get("last_ate_id", 0))
	if _food_bar != null:
		_food_bar.max_value = maxf(1.0, float(max_food))
		_food_bar.value = float(food)
	var crave_name: String = _resolve_food_name(craving_id)
	var ate_name: String = _resolve_food_name(last_ate_id)
	var extra: String = ""
	if crave_name != "":
		extra += " | 渴望: " + crave_name
	if ate_name != "":
		extra += " | 上次: " + ate_name
	set_status("年龄: %.1f | 饱食: %d/%d | 体温: %.2f | 美食: +%d%s" % [age, food, max_food, temp, yum, extra])


func _resolve_food_name(oid: int) -> String:
	if oid <= 0:
		return ""
	if asset_loader != null:
		return asset_loader.get_object_display_name(oid)
	return "#%d" % oid


func _refresh_lineage_label() -> void:
	var origin_txt: String = "夏娃始祖" if _is_eve else ("母亲: " + (_mother_name if _mother_name != "" else "未知"))
	var home_txt: String = "归巢: 无"
	if _has_home:
		var dx: int = _home_x - _player_tile.x
		var dy: int = _home_y - _player_tile.y
		home_txt = "归巢: (%d,%d) Δ(%+d,%+d)" % [_home_x, _home_y, dx, dy]
	var soul_txt: String = " | 灵魂: " + _soul_id if _soul_id != "" else ""
	_lineage_label.text = "%s | 家族 #%d | %s%s" % [origin_txt, _lineage_eve_id, home_txt, soul_txt]


func reset_session_panels() -> void:
	if social_panel != null:
		social_panel.reset()
	if chat_panel != null:
		chat_panel.clear_log()
		chat_panel.visible = false
	if admin_panel != null:
		admin_panel.clear_log()
		admin_panel.set_admin_enabled(false)
	if _social_btn != null:
		_social_btn.visible = false
	if _admin_btn != null:
		_admin_btn.visible = false
	if _vog_banner != null:
		_vog_banner.visible = false
	if _food_bar != null:
		_food_bar.value = 0.0
	_is_eve = false
	_mother_name = ""
	_lineage_eve_id = 0
	_has_home = false
	_soul_id = ""
	_player_tile = Vector2i.ZERO
	if _lineage_label != null:
		_lineage_label.text = "谱系: 未进入世界"


func show_death_modal(msg: Dictionary) -> void:
	if _login_box != null:
		_login_box.visible = false
	if chat_panel != null:
		chat_panel.visible = false
	if social_panel != null:
		social_panel.reset()
	if admin_panel != null:
		admin_panel.set_admin_enabled(false)
	if _vog_banner != null:
		_vog_banner.visible = false
	# Hide top bar buttons
	if _social_btn != null:
		_social_btn.visible = false
	if _admin_btn != null:
		_admin_btn.visible = false
	death_modal.show_death(msg)


func show_login_panel(reason: String = "") -> void:
	if death_modal != null and death_modal.is_modal_open():
		return
	reset_session_panels()
	if _login_box != null:
		_login_box.visible = true
	if reason != "":
		set_status(reason)


func set_status(txt: String) -> void:
	if _status_label != null:
		_status_label.text = txt
