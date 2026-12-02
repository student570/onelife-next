class_name HudPanel
extends CanvasLayer
## Complete 002.md/003.md walnut + warm amber HUD hosting stats, lineage, login, and modular panels.

const UiThemeScript := preload("res://scripts/ui/ui_theme.gd")
const ChatPanelScript := preload("res://scripts/ui/chat_panel.gd")
const SocialPanelScript := preload("res://scripts/ui/social_panel.gd")
const DeathModalScript := preload("res://scripts/ui/death_modal.gd")
const AdminPanelScript := preload("res://scripts/ui/admin_panel.gd")
const RecipePanelScript := preload("res://scripts/ui/recipe_panel.gd")
const SettingsPageScript := preload("res://scripts/ui/settings_page.gd")
const SettingsScript := preload("res://scripts/settings.gd")

const Z_BACKDROP: int = 25
const Z_PANEL: int = 30
const Z_LOGIN: int = 35
const Z_SETTINGS: int = 40
const Z_DEATH: int = 50
const DEBUG_REFRESH_INTERVAL: float = 0.25

const HINTS: Array[String] = [
	"提示 1/5: 左键点击地面行走，左键物体拾取/使用，右键容器存取/骑乘。",
	"提示 2/5: 靠近火堆或室内墙体可保暖；吃不同食物可积累美食加成(+Yum)。",
	"提示 3/5: 18岁觉醒灵魂后可用 I AM <名字> 自命名，母亲可用 YOU ARE <名字> 给子女取名。",
	"提示 4/5: 按 [T] 查询全量合成配方，按 [R] 打开社交羁绊，按 [Tab] 翻页提示。",
	"提示 5/5: 常用命令 /fps /ping /net /die /fam /leader /nochat /yeschat /write <内容>。",
]
const LOGIN_PREFS_PATH: String = "user://login_prefs.cfg"
const DEFAULT_ENDPOINT_FILE: String = "res://assets/client_endpoint.txt"
const FALLBACK_WS_URL: String = "ws://127.0.0.1:8005"

signal login_requested(url: String, identifier: String, key: String)
signal mute_toggled(muted: bool)
signal cancel_login_requested
signal quit_game_requested

var asset_loader: AssetBundleLoader = null
var chat_panel: ChatPanelScript = null
var social_panel: SocialPanelScript = null
var death_modal: DeathModalScript = null
var admin_panel: AdminPanelScript = null
var recipe_panel: RecipePanelScript = null
var settings_page: SettingsPageScript = null

var _hud_corners: Array[Control] = []
var _login_box: PanelContainer = null
var _login_status_lbl: Label = null
var _login_btn: Button = null
var _cancel_btn: Button = null
var _modal_backdrop: ColorRect = null
var _tr_v: VBoxContainer = null
var _reopen_login_after_settings: bool = false
var _url_edit: LineEdit = null
var _id_edit: LineEdit = null
var _key_edit: LineEdit = null
var _status_label: Label = null
var _food_bar: ProgressBar = null
var _food_pips: Array[ColorRect] = []
var _food_lbl: Label = null
var _yum_bar: ProgressBar = null
var _craving_lbl: Label = null
var _temp_lbl: Label = null
var _home_lbl: Label = null
var _curse_lbl: Label = null
var _debug_lbl: Label = null
var _hint_panel: PanelContainer = null
var _hint_lbl: Label = null
var _hint_idx: int = 0
var _show_fps: bool = false
var _show_ping: bool = false
var _show_net: bool = false
var _last_ping_ms: int = 0
var _has_ping: bool = false
var _debug_accum: float = 0.0
var _last_debug_refresh_ms: int = 0
var _net_status: String = "WS-OK"
var _last_ate_lbl: Label = null
var _lineage_label: Label = null
var _held_lbl: Label = null
var _equip_lbl: Label = null
var _tooltip_lbl: Label = null
var _vog_banner: Label = null
var _mute_btn: Button = null
var _social_btn: Button = null
var _admin_btn: Button = null
var _recipe_btn: Button = null

var _muted: bool = false
var _local_entity_id: int = 0
var _char_name: String = ""
var _pending_url: String = ""
var _pending_identifier: String = ""
var _is_eve: bool = false
var _mother_name: String = ""
var _lineage_eve_id: int = 0
var _has_home: bool = false
var _home_x: int = 0
var _home_y: int = 0
var _soul_id: String = ""
var _player_tile: Vector2i = Vector2i.ZERO
var _is_cursed: bool = false
var _is_dying: bool = false
var _is_bleeding: bool = false


func _ready() -> void:
	var shared_theme: Theme = UiThemeScript.get_theme()

	# 1. Top-Left: compact character, age, lineage, held & clothing card
	var tl_box: PanelContainer = PanelContainer.new()
	tl_box.theme = shared_theme
	tl_box.set_anchors_preset(Control.PRESET_TOP_LEFT)
	tl_box.offset_left = 12.0
	tl_box.offset_top = 12.0
	tl_box.offset_right = 470.0
	tl_box.offset_bottom = 86.0
	tl_box.add_theme_stylebox_override("panel", UiThemeScript.make_panel_style(UiThemeScript.COLOR_WALNUT_SOFT))
	add_child(tl_box)
	_hud_corners.append(tl_box)
	var tl_v: VBoxContainer = VBoxContainer.new()
	tl_box.add_child(tl_v)
	_status_label = UiThemeScript.make_label("OneLife-Next | 未连接", UiThemeScript.COLOR_CREAM, 13)
	_status_label.clip_text = true
	_status_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	tl_v.add_child(_status_label)
	_lineage_label = UiThemeScript.make_label("谱系: 未进入世界", UiThemeScript.COLOR_AMBER, 12)
	_lineage_label.clip_text = true
	_lineage_label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	tl_v.add_child(_lineage_label)
	var tl_inv: HBoxContainer = HBoxContainer.new()
	tl_v.add_child(tl_inv)
	_held_lbl = UiThemeScript.make_label("手持: 空", UiThemeScript.COLOR_CREAM, 12)
	_held_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_held_lbl.clip_text = true
	_held_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	tl_inv.add_child(_held_lbl)
	_equip_lbl = UiThemeScript.make_label("衣物: 0/6", UiThemeScript.COLOR_CREAM, 12)
	tl_inv.add_child(_equip_lbl)

	# 2. Top-Right: compact menu/panel toggles + VoG indicator
	var tr_v: VBoxContainer = VBoxContainer.new()
	tr_v.theme = shared_theme
	_tr_v = tr_v
	tr_v.set_anchors_preset(Control.PRESET_TOP_RIGHT)
	tr_v.grow_horizontal = Control.GROW_DIRECTION_BEGIN
	tr_v.offset_left = -520.0
	tr_v.offset_right = -12.0
	tr_v.offset_top = 12.0
	tr_v.offset_bottom = 68.0
	add_child(tr_v)
	var tr_row: HBoxContainer = HBoxContainer.new()
	tr_row.alignment = BoxContainer.ALIGNMENT_END
	tr_row.mouse_filter = Control.MOUSE_FILTER_STOP
	tr_v.add_child(tr_row)
	_mute_btn = UiThemeScript.make_button("静音")
	var _ce: int = _mute_btn.pressed.connect(_on_mute_pressed)
	tr_row.add_child(_mute_btn)
	_social_btn = UiThemeScript.make_button("社交 [R]")
	_social_btn.visible = false
	_ce = _social_btn.pressed.connect(func() -> void: toggle_exclusive_panel("social"))
	tr_row.add_child(_social_btn)
	_recipe_btn = UiThemeScript.make_button("配方 [T]")
	_recipe_btn.visible = false
	_ce = _recipe_btn.pressed.connect(func() -> void: toggle_exclusive_panel("recipe"))
	tr_row.add_child(_recipe_btn)
	_admin_btn = UiThemeScript.make_button("管理 [F1]")
	_admin_btn.visible = false
	_ce = _admin_btn.pressed.connect(func() -> void: toggle_exclusive_panel("admin"))
	tr_row.add_child(_admin_btn)
	var set_btn: Button = UiThemeScript.make_button("菜单 [ESC]")
	_ce = set_btn.pressed.connect(func() -> void: open_settings_modal())
	tr_row.add_child(set_btn)
	_vog_banner = UiThemeScript.make_label("", UiThemeScript.COLOR_GOLD, 13)
	_vog_banner.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	_vog_banner.visible = false
	tr_v.add_child(_vog_banner)
	_debug_lbl = UiThemeScript.make_label("", UiThemeScript.COLOR_MINT, 12)
	_debug_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	_debug_lbl.visible = false
	tr_v.add_child(_debug_lbl)

	# 3. Bottom-Left (OneLife original 20-pip Food + Yum + Craving corner)
	var bl_box: PanelContainer = PanelContainer.new()
	bl_box.theme = shared_theme
	bl_box.set_anchors_preset(Control.PRESET_BOTTOM_LEFT)
	bl_box.offset_left = 12.0
	bl_box.offset_right = 348.0
	bl_box.offset_top = -102.0
	bl_box.offset_bottom = -12.0
	bl_box.add_theme_stylebox_override("panel", UiThemeScript.make_panel_style(UiThemeScript.COLOR_WALNUT_SOFT))
	add_child(bl_box)
	_hud_corners.append(bl_box)
	var bl_v: VBoxContainer = VBoxContainer.new()
	bl_box.add_child(bl_v)
	var pip_row: HBoxContainer = HBoxContainer.new()
	pip_row.add_theme_constant_override("separation", 2)
	bl_v.add_child(pip_row)
	for _pi: int in range(20):
		var pip: ColorRect = ColorRect.new()
		pip.custom_minimum_size = Vector2(10.0, 12.0)
		pip.color = Color(0.25, 0.18, 0.12, 0.7)
		pip_row.add_child(pip)
		_food_pips.append(pip)
	var food_row: HBoxContainer = HBoxContainer.new()
	bl_v.add_child(food_row)
	_food_bar = ProgressBar.new()
	_food_bar.custom_minimum_size = Vector2(120.0, 12.0)
	_food_bar.show_percentage = false
	_food_bar.max_value = 20.0
	_food_bar.value = 0.0
	food_row.add_child(_food_bar)
	_yum_bar = ProgressBar.new()
	_yum_bar.custom_minimum_size = Vector2(56.0, 12.0)
	_yum_bar.show_percentage = false
	_yum_bar.max_value = 20.0
	_yum_bar.value = 0.0
	_yum_bar.modulate = UiThemeScript.COLOR_GOLD
	food_row.add_child(_yum_bar)
	_food_lbl = UiThemeScript.make_label("饱食: 0/20 | +0", UiThemeScript.COLOR_CREAM, 12)
	bl_v.add_child(_food_lbl)
	_craving_lbl = UiThemeScript.make_label("渴望: 无", UiThemeScript.COLOR_GOLD, 12)
	_craving_lbl.clip_text = true
	_craving_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	bl_v.add_child(_craving_lbl)

	# 4. Bottom-Center (OneLife original hovered object & last-ate strip)
	var bc_v: VBoxContainer = VBoxContainer.new()
	bc_v.theme = shared_theme
	bc_v.anchor_left = 0.5
	bc_v.anchor_right = 0.5
	bc_v.anchor_top = 1.0
	bc_v.anchor_bottom = 1.0
	bc_v.offset_left = -260.0
	bc_v.offset_right = 260.0
	bc_v.offset_top = -62.0
	bc_v.offset_bottom = -10.0
	bc_v.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(bc_v)
	_tooltip_lbl = UiThemeScript.make_label("", UiThemeScript.COLOR_GOLD, 14)
	_tooltip_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_tooltip_lbl.visible = false
	bc_v.add_child(_tooltip_lbl)
	_last_ate_lbl = UiThemeScript.make_label("", UiThemeScript.COLOR_CREAM, 12)
	_last_ate_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_last_ate_lbl.visible = false
	bc_v.add_child(_last_ate_lbl)

	# 5. Bottom-Right (OneLife original Thermometer + Home Slip corner)
	var br_box: PanelContainer = PanelContainer.new()
	br_box.theme = shared_theme
	br_box.set_anchors_preset(Control.PRESET_BOTTOM_RIGHT)
	br_box.offset_left = -340.0
	br_box.offset_right = -12.0
	br_box.offset_top = -96.0
	br_box.offset_bottom = -12.0
	br_box.add_theme_stylebox_override("panel", UiThemeScript.make_panel_style(UiThemeScript.COLOR_WALNUT_SOFT))
	add_child(br_box)
	var br_v: VBoxContainer = VBoxContainer.new()
	br_box.add_child(br_v)
	_temp_lbl = UiThemeScript.make_label("体温: 适温 (0.50)", UiThemeScript.COLOR_CREAM, 13)
	_temp_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	br_v.add_child(_temp_lbl)
	_home_lbl = UiThemeScript.make_label("归巢: 无", UiThemeScript.COLOR_AMBER, 12)
	_home_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	_home_lbl.clip_text = true
	_home_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	br_v.add_child(_home_lbl)
	_curse_lbl = UiThemeScript.make_label("状态: 正常", UiThemeScript.COLOR_MINT, 12)
	_curse_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
	br_v.add_child(_curse_lbl)
	_hud_corners.append(br_box)

	# Hint & Tutorial Sheet (Tab / Shift+Tab) positioned below top bar
	_hint_panel = PanelContainer.new()
	_hint_panel.theme = shared_theme
	_hint_panel.anchor_left = 0.5
	_hint_panel.anchor_right = 0.5
	_hint_panel.offset_left = -260.0
	_hint_panel.offset_right = 260.0
	_hint_panel.offset_top = 92.0
	_hint_panel.offset_bottom = 124.0
	_hint_panel.visible = false
	_hint_panel.add_theme_stylebox_override("panel", UiThemeScript.make_panel_style(UiThemeScript.COLOR_WALNUT_SOFT))
	add_child(_hint_panel)
	_hint_lbl = UiThemeScript.make_label(HINTS[0], UiThemeScript.COLOR_CREAM, 12)
	_hint_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_hint_lbl.clip_text = true
	_hint_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_hint_panel.add_child(_hint_lbl)

	chat_panel = ChatPanelScript.new()
	chat_panel.theme = shared_theme
	chat_panel.visible = false
	add_child(chat_panel)

	_modal_backdrop = ColorRect.new()
	_modal_backdrop.set_anchors_preset(Control.PRESET_FULL_RECT)
	_modal_backdrop.color = Color(0.04, 0.03, 0.02, 0.52)
	_modal_backdrop.mouse_filter = Control.MOUSE_FILTER_STOP
	_modal_backdrop.visible = false
	_modal_backdrop.z_index = Z_BACKDROP
	add_child(_modal_backdrop)

	social_panel = SocialPanelScript.new()
	social_panel.theme = shared_theme
	social_panel.z_index = Z_PANEL
	_ce = social_panel.panel_toggled.connect(func(_is_open: bool) -> void: _update_modal_backdrop())
	add_child(social_panel)

	admin_panel = AdminPanelScript.new()
	admin_panel.theme = shared_theme
	admin_panel.z_index = Z_PANEL
	_ce = admin_panel.visibility_changed.connect(_update_modal_backdrop)
	add_child(admin_panel)

	recipe_panel = RecipePanelScript.new()
	recipe_panel.theme = shared_theme
	recipe_panel.asset_loader = asset_loader
	recipe_panel.z_index = Z_PANEL
	_ce = recipe_panel.panel_toggled.connect(func(_is_open: bool) -> void: _update_modal_backdrop())
	add_child(recipe_panel)

	death_modal = DeathModalScript.new()
	death_modal.theme = shared_theme
	death_modal.z_index = Z_DEATH
	_ce = death_modal.visibility_changed.connect(_update_modal_backdrop)
	_ce = death_modal.return_to_login_requested.connect(func() -> void: show_login_panel("已返回登录"))
	add_child(death_modal)

	settings_page = SettingsPageScript.new()
	settings_page.theme = shared_theme
	settings_page.z_index = Z_SETTINGS
	_ce = settings_page.visibility_changed.connect(_update_modal_backdrop)
	_ce = settings_page.settings_applied.connect(apply_settings_visibility)
	_ce = settings_page.closed.connect(_on_settings_closed)
	_ce = settings_page.mute_changed.connect(_sync_mute_from_settings)
	_ce = settings_page.debug_flags_changed.connect(_on_debug_flags_changed)
	add_child(settings_page)

	_build_login_box(shared_theme)
	SettingsScript.ensure_loaded()
	_muted = SettingsScript.get_int("soundEffectsOff", 0) == 1
	if _mute_btn != null:
		_mute_btn.text = "取消静音" if _muted else "静音"
	_show_fps = SettingsScript.get_int("showFps", 0) == 1
	_show_ping = SettingsScript.get_int("showPing", 0) == 1
	_show_net = SettingsScript.get_int("showNet", 0) == 1
	refresh_debug_overlay(true)
	apply_settings_visibility()


func _build_login_box(shared_theme: Theme) -> void:
	_login_box = PanelContainer.new()
	_login_box.theme = shared_theme
	_login_box.anchor_left = 0.5
	_login_box.anchor_right = 0.5
	_login_box.anchor_top = 0.5
	_login_box.anchor_bottom = 0.5
	_login_box.grow_horizontal = Control.GROW_DIRECTION_BOTH
	_login_box.grow_vertical = Control.GROW_DIRECTION_BOTH
	_login_box.custom_minimum_size = Vector2(440.0, 0.0)
	_login_box.z_index = Z_LOGIN
	_login_box.add_theme_stylebox_override("panel", UiThemeScript.make_panel_style())
	var _ce_lb: int = _login_box.visibility_changed.connect(_update_modal_backdrop)
	add_child(_login_box)

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 6)
	_login_box.add_child(vbox)
	vbox.add_child(UiThemeScript.make_label("连接 OneLife-Next 服务端", UiThemeScript.COLOR_AMBER, 17))

	vbox.add_child(UiThemeScript.make_label("服务器地址 (WebSocket URL)", UiThemeScript.COLOR_MUTED, 12))
	_url_edit = LineEdit.new()
	_url_edit.text = _resolve_default_ws_url()
	var _ce: int = _url_edit.text_submitted.connect(func(_t: String) -> void: _on_login_pressed())
	vbox.add_child(_url_edit)

	vbox.add_child(UiThemeScript.make_label("账号邮箱 / 灵魂 ID", UiThemeScript.COLOR_MUTED, 12))
	_id_edit = LineEdit.new()
	_id_edit.text = _resolve_default_identifier()
	_id_edit.placeholder_text = "账号邮箱或灵魂 ID"
	_ce = _id_edit.text_submitted.connect(func(_t: String) -> void: _on_login_pressed())
	vbox.add_child(_id_edit)

	vbox.add_child(UiThemeScript.make_label("登录密钥", UiThemeScript.COLOR_MUTED, 12))
	_key_edit = LineEdit.new()
	_key_edit.secret = true
	_key_edit.placeholder_text = "输入登录密钥"
	_ce = _key_edit.text_submitted.connect(func(_t: String) -> void: _on_login_pressed())
	vbox.add_child(_key_edit)

	_login_status_lbl = UiThemeScript.make_label("", UiThemeScript.COLOR_CREAM, 13)
	_login_status_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_login_status_lbl.visible = false
	vbox.add_child(_login_status_lbl)

	var login_row: HBoxContainer = HBoxContainer.new()
	login_row.add_theme_constant_override("separation", 8)
	vbox.add_child(login_row)
	_login_btn = UiThemeScript.make_button("登录并进入世界")
	_login_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = _login_btn.pressed.connect(_on_login_pressed)
	login_row.add_child(_login_btn)
	_cancel_btn = UiThemeScript.make_button("取消连接")
	_cancel_btn.visible = false
	_ce = _cancel_btn.pressed.connect(func() -> void:
		set_login_busy(false)
		set_login_feedback("已取消连接", false)
		cancel_login_requested.emit()
	)
	login_row.add_child(_cancel_btn)

	var foot_row: HBoxContainer = HBoxContainer.new()
	foot_row.add_theme_constant_override("separation", 8)
	vbox.add_child(foot_row)
	var sbtn: Button = UiThemeScript.make_button("游戏设置 (Settings)")
	sbtn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_ce = sbtn.pressed.connect(func() -> void: open_settings_modal())
	foot_row.add_child(sbtn)
	var qbtn: Button = UiThemeScript.make_button("退出游戏")
	_ce = qbtn.pressed.connect(func() -> void: quit_game_requested.emit())
	foot_row.add_child(qbtn)
	_update_modal_backdrop()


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
	var _load_err: Error = cfg.load(LOGIN_PREFS_PATH)
	cfg.set_value("login", "url", url)
	cfg.set_value("login", "identifier", identifier)
	var _save_err: Error = cfg.save(LOGIN_PREFS_PATH)


func _is_valid_ws_url(url: String) -> bool:
	if " " in url or "\t" in url or "\n" in url or "\r" in url:
		return false
	if url.begins_with("ws://"):
		return url.length() > 5
	if url.begins_with("wss://"):
		return url.length() > 6
	return false


func _on_login_pressed() -> void:
	if _login_btn != null and _login_btn.disabled:
		return
	var url: String = _url_edit.text.strip_edges()
	var identifier: String = _id_edit.text.strip_edges()
	if not _is_valid_ws_url(url):
		set_login_feedback("服务器地址无效，必须以 ws:// 或 wss:// 开头", true)
		return
	if identifier == "":
		set_login_feedback("请输入账号邮箱或灵魂 ID", true)
		return
	_pending_url = url
	_pending_identifier = identifier
	var key: String = _key_edit.text.strip_edges()
	set_login_busy(true)
	set_login_feedback("正在连接服务端...", false)
	login_requested.emit(_pending_url, _pending_identifier, key)


func set_login_busy(busy: bool) -> void:
	if _login_btn != null:
		_login_btn.disabled = busy
		_login_btn.text = "连接中..." if busy else "登录并进入世界"
	if _cancel_btn != null:
		_cancel_btn.visible = busy


func set_login_feedback(msg: String, is_error: bool = false) -> void:
	if _login_status_lbl == null:
		return
	_login_status_lbl.text = msg
	_login_status_lbl.visible = msg != ""
	_login_status_lbl.add_theme_color_override(
		"font_color", UiThemeScript.COLOR_CRIMSON if is_error else UiThemeScript.COLOR_AMBER
	)


func _on_mute_pressed() -> void:
	_muted = not _muted
	_mute_btn.text = "取消静音" if _muted else "静音"
	SettingsScript.set_value("soundEffectsOff", 1 if _muted else 0, true)
	mute_toggled.emit(_muted)


func _sync_mute_from_settings(is_muted: bool) -> void:
	_muted = is_muted
	if _mute_btn != null:
		_mute_btn.text = "取消静音" if _muted else "静音"
	mute_toggled.emit(_muted)


func _on_debug_flags_changed(show_fps: bool, show_ping: bool, show_net: bool) -> void:
	_show_fps = show_fps
	_show_ping = show_ping
	_show_net = show_net
	refresh_debug_overlay(true)


func _update_modal_backdrop() -> void:
	if _modal_backdrop == null:
		return
	var any_open: bool = (
		(_login_box != null and _login_box.visible)
		or (settings_page != null and settings_page.visible)
		or (recipe_panel != null and recipe_panel.visible)
		or (social_panel != null and social_panel.is_panel_visible())
		or (admin_panel != null and admin_panel.visible)
		or (death_modal != null and death_modal.is_modal_open())
	)
	_modal_backdrop.visible = any_open


func is_blocking_modal_open() -> bool:
	return (
		(_login_box != null and _login_box.visible)
		or (settings_page != null and settings_page.visible)
		or (recipe_panel != null and recipe_panel.visible)
		or (social_panel != null and social_panel.is_panel_visible())
		or (admin_panel != null and admin_panel.visible)
		or (death_modal != null and death_modal.is_modal_open())
	)


func close_active_secondary_modal() -> bool:
	if settings_page != null and settings_page.visible:
		settings_page.close_panel()
		return true
	if recipe_panel != null and recipe_panel.visible:
		recipe_panel.set_panel_visible(false)
		_update_modal_backdrop()
		return true
	if social_panel != null and social_panel.is_panel_visible():
		social_panel.set_panel_visible(false)
		_update_modal_backdrop()
		return true
	if admin_panel != null and admin_panel.visible:
		admin_panel.set_panel_visible(false)
		_update_modal_backdrop()
		return true
	return false


func _release_login_focus() -> void:
	if _url_edit != null:
		_url_edit.release_focus()
	if _id_edit != null:
		_id_edit.release_focus()
	if _key_edit != null:
		_key_edit.release_focus()


func _release_all_text_focus() -> void:
	_release_login_focus()
	var vp: Viewport = get_viewport()
	if vp != null:
		vp.gui_release_focus()


func open_settings_modal() -> void:
	if death_modal != null and death_modal.is_modal_open():
		return
	_release_all_text_focus()
	if recipe_panel != null and recipe_panel.visible:
		recipe_panel.set_panel_visible(false)
	if social_panel != null and social_panel.is_panel_visible():
		social_panel.set_panel_visible(false)
	if admin_panel != null and admin_panel.visible:
		admin_panel.set_panel_visible(false)
	if _login_box != null and _login_box.visible:
		_release_login_focus()
		_login_box.visible = false
		_reopen_login_after_settings = true
	else:
		_reopen_login_after_settings = false
	if settings_page != null:
		settings_page.open_panel(_local_entity_id > 0, _show_fps, _show_ping, _show_net)
	_update_modal_backdrop()


func _on_settings_closed() -> void:
	if _reopen_login_after_settings and _local_entity_id <= 0 and _login_box != null:
		_login_box.visible = true
	_reopen_login_after_settings = false
	_update_modal_backdrop()


func toggle_exclusive_panel(panel_kind: String) -> void:
	if death_modal != null and death_modal.is_modal_open():
		return
	_release_all_text_focus()
	if settings_page != null and settings_page.visible:
		settings_page.close_panel(true)
	if panel_kind != "recipe" and recipe_panel != null and recipe_panel.visible:
		recipe_panel.set_panel_visible(false)
	if panel_kind != "social" and social_panel != null and social_panel.is_panel_visible():
		social_panel.set_panel_visible(false)
	if panel_kind != "admin" and admin_panel != null and admin_panel.visible:
		admin_panel.set_panel_visible(false)
	if panel_kind == "recipe" and recipe_panel != null:
		recipe_panel.toggle_panel()
	elif panel_kind == "social" and social_panel != null:
		social_panel.toggle_panel()
	elif panel_kind == "admin" and admin_panel != null:
		admin_panel.toggle_panel()
	_update_modal_backdrop()


func get_lineage_eve_id() -> int:
	return _lineage_eve_id


func set_auth_soul_id(sid: Variant) -> void:
	if sid != null and str(sid) != "":
		_soul_id = str(sid)
	else:
		_soul_id = ""


func set_welcome(msg: Dictionary) -> void:
	var eid: int = int(msg.get("player_entity_id", 0))
	_local_entity_id = eid
	if _pending_url != "" or _pending_identifier != "":
		_save_login_prefs(_pending_url, _pending_identifier)
	var role_str: String = str(msg.get("role", "player"))
	var is_admin: bool = role_str == "admin"
	if _social_btn != null:
		_social_btn.visible = true
	if _recipe_btn != null:
		_recipe_btn.visible = true
	if recipe_panel != null:
		recipe_panel.asset_loader = asset_loader
	if _admin_btn != null:
		_admin_btn.visible = is_admin
	if admin_panel != null:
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
	if chat_panel != null:
		chat_panel.visible = true
	if death_modal != null:
		death_modal.reset()
	set_logged_in(eid)
	apply_settings_visibility()
	refresh_debug_overlay(true)
	_refresh_lineage_label()


func set_logged_in(entity_id: int) -> void:
	set_login_busy(false)
	set_login_feedback("", false)
	if _key_edit != null:
		_key_edit.text = ""
	_release_login_focus()
	if _login_box != null:
		_login_box.visible = false
	_update_modal_backdrop()
	set_status("在线 | 实体 #%d | WASD 移动 | E 拾取 | Q 放下 | ESC 菜单" % entity_id)


func set_soul_awaken(msg: Dictionary) -> void:
	if _local_entity_id > 0 and int(msg.get("entity_id", 0)) != _local_entity_id:
		return
	_soul_id = str(msg.get("soul_id", ""))
	_refresh_lineage_label()


func _refresh_condition_label() -> void:
	if _curse_lbl == null:
		return
	if _is_dying:
		_curse_lbl.text = "濒死！立即进食或等待喂食"
		_curse_lbl.add_theme_color_override("font_color", UiThemeScript.COLOR_CRIMSON)
	elif _is_bleeding:
		_curse_lbl.text = "流血中！请速用绷带/针线 /heal"
		_curse_lbl.add_theme_color_override("font_color", UiThemeScript.COLOR_CRIMSON)
	elif _is_cursed:
		_curse_lbl.text = "诅咒: C+ (被诅咒)"
		_curse_lbl.add_theme_color_override("font_color", UiThemeScript.COLOR_CRIMSON)
	else:
		_curse_lbl.text = "状态: 正常"
		_curse_lbl.add_theme_color_override("font_color", UiThemeScript.COLOR_MINT)


func set_local_entity_info(ed: Dictionary) -> void:
	_char_name = str(ed.get("name", ""))
	var held_pid: int = int(ed.get("held_player_id", 0))
	var held_oid: int = int(ed.get("held_object_id", 0))
	if _held_lbl != null:
		var held_txt: String = "空"
		if held_pid > 0:
			var baby_name: String = str(ed.get("held_player_name", "")).strip_edges()
			held_txt = ("婴儿 %s (#%d)" % [baby_name, held_pid]) if baby_name != "" else ("婴儿 #%d" % held_pid)
		elif held_oid > 0:
			held_txt = _resolve_food_name(held_oid)
		_held_lbl.text = "手持: " + held_txt
	var raw_cloth: Variant = ed.get("clothing_ids", [])
	var cloth_count: int = 0
	if raw_cloth is Array:
		var cloth_arr: Array = raw_cloth
		for cid_v: Variant in cloth_arr:
			if int(cid_v) > 0:
				cloth_count += 1
	if _equip_lbl != null:
		_equip_lbl.text = "衣物: %d/6" % cloth_count
	_is_cursed = bool(ed.get("cursed", false))
	_refresh_condition_label()
	_refresh_lineage_label()


func toggle_fps() -> void:
	_show_fps = not _show_fps
	SettingsScript.set_value("showFps", 1 if _show_fps else 0, true)
	refresh_debug_overlay(true)


func toggle_ping() -> void:
	_show_ping = not _show_ping
	SettingsScript.set_value("showPing", 1 if _show_ping else 0, true)
	refresh_debug_overlay(true)


func toggle_net() -> void:
	_show_net = not _show_net
	SettingsScript.set_value("showNet", 1 if _show_net else 0, true)
	refresh_debug_overlay(true)


func set_ping_ms(ms: int) -> void:
	_last_ping_ms = ms
	_has_ping = true
	if _show_ping or _show_net:
		refresh_debug_overlay(true)


func set_net_status(status_txt: String) -> void:
	_net_status = status_txt if status_txt != "" else "WS-OK"
	if _show_net:
		refresh_debug_overlay(true)


func tick_debug_overlay(delta: float) -> void:
	if not _show_fps and not _show_ping and not _show_net:
		return
	_debug_accum += delta
	if _debug_accum < DEBUG_REFRESH_INTERVAL:
		return
	_debug_accum = 0.0
	refresh_debug_overlay(true)


func refresh_debug_overlay(force: bool = false) -> void:
	if _debug_lbl == null:
		return
	if not _show_fps and not _show_ping and not _show_net:
		_debug_accum = 0.0
		_last_debug_refresh_ms = 0
		_debug_lbl.text = ""
		_debug_lbl.visible = false
		return
	var now_ms: int = Time.get_ticks_msec()
	if not force and _last_debug_refresh_ms > 0 and (now_ms - _last_debug_refresh_ms) < int(DEBUG_REFRESH_INTERVAL * 1000.0):
		return
	_last_debug_refresh_ms = now_ms
	if force:
		_debug_accum = 0.0
	var parts: PackedStringArray = []
	if _show_fps:
		parts.append("FPS: %d" % Engine.get_frames_per_second())
	if _show_ping:
		parts.append("Ping: %dms" % _last_ping_ms if _has_ping else "Ping: --")
	if _show_net:
		parts.append("Net: " + _net_status)
	_debug_lbl.text = " | ".join(parts)
	_debug_lbl.visible = not parts.is_empty()


func cycle_hint(dir: int) -> void:
	if _hint_panel == null or _hint_lbl == null:
		return
	if not _hint_panel.visible:
		_hint_panel.visible = true
	else:
		_hint_idx = posmod(_hint_idx + dir, HINTS.size())
	_hint_lbl.text = HINTS[_hint_idx]


func apply_settings_visibility() -> void:
	var hide_ui: bool = SettingsScript.get_int("hideGameUI", 0) == 1
	for c: Control in _hud_corners:
		c.visible = not hide_ui
	if _tr_v != null:
		_tr_v.visible = not hide_ui
	if chat_panel != null:
		chat_panel.set_no_chat(SettingsScript.get_int("noChat", 0) == 1)
		if hide_ui:
			chat_panel.visible = false
		elif _local_entity_id > 0:
			chat_panel.visible = true
	if _hint_panel != null and (hide_ui or SettingsScript.get_int("tutorialEnabled", 1) == 0):
		_hint_panel.visible = false


func set_hover_info(txt: String) -> void:
	if _tooltip_lbl == null:
		return
	_tooltip_lbl.text = txt
	_tooltip_lbl.visible = txt != ""


func set_player_tile(tile: Vector2i) -> void:
	_player_tile = tile
	_refresh_lineage_label()


func set_vog_state(msg: Dictionary) -> void:
	if _vog_banner == null:
		return
	var enabled: bool = bool(msg.get("enabled", false))
	var cx: int = int(msg.get("center_x", 0))
	var cy: int = int(msg.get("center_y", 0))
	_vog_banner.visible = enabled
	if enabled:
		_vog_banner.text = "VoG 上帝视角 (%d, %d)" % [cx, cy]


func _age_stage_label(age: float) -> String:
	if age < 3.0:
		return "婴儿"
	if age < 14.0:
		return "幼童"
	if age < 18.0:
		return "少年"
	if age < 40.0:
		return "青年"
	if age < 55.0:
		return "中年"
	return "老年"


func _temp_stage_label(temp: float) -> String:
	if temp < 0.2:
		return "极冷"
	if temp < 0.35:
		return "偏冷"
	if temp <= 0.65:
		return "适温"
	if temp <= 0.8:
		return "偏热"
	return "过热"


func update_stats(msg: Dictionary) -> void:
	var age: float = float(msg.get("age", 0.0))
	var food: int = int(msg.get("food", 0))
	var max_food: int = int(msg.get("max_food", 0))
	var temp: float = float(msg.get("temperature", 0.5))
	var yum: int = int(msg.get("yum_bonus", 0))
	var craving_id: int = int(msg.get("craving_id", 0))
	var last_ate_id: int = int(msg.get("last_ate_id", 0))
	if msg.has("has_home"):
		var next_has_home: bool = bool(msg.get("has_home", false))
		if next_has_home:
			_has_home = true
			_home_x = int(msg.get("home_x", _home_x))
			_home_y = int(msg.get("home_y", _home_y))
		else:
			_has_home = false
			_home_x = 0
			_home_y = 0
		_refresh_lineage_label()
	_is_dying = bool(msg.get("dying", false))
	_is_bleeding = bool(msg.get("bleeding", false))
	_refresh_condition_label()
	if _food_bar != null:
		_food_bar.max_value = maxf(1.0, float(max_food))
		_food_bar.value = float(food)
		_food_bar.modulate = UiThemeScript.COLOR_CRIMSON if food <= 3 else Color.WHITE
	for pi: int in range(_food_pips.size()):
		if pi < food:
			_food_pips[pi].color = UiThemeScript.COLOR_CRIMSON if food <= 3 else UiThemeScript.COLOR_AMBER
		elif pi < max_food:
			_food_pips[pi].color = Color(0.28, 0.20, 0.14, 0.85)
		else:
			_food_pips[pi].color = Color(0.16, 0.12, 0.08, 0.35)
	if _yum_bar != null:
		_yum_bar.value = minf(20.0, float(yum))
	var state_tag: String = "饱足" if (max_food > 0 and food >= max_food) else ("饥饿!" if food <= 3 else "适中")
	if _food_lbl != null:
		_food_lbl.text = "饱食: %d/%d (%s) | 美食: +%d" % [food, max_food, state_tag, yum]
	var crave_name: String = _resolve_food_name(craving_id)
	if _craving_lbl != null:
		_craving_lbl.text = "渴望: " + (crave_name if crave_name != "" else "无")
	var ate_name: String = _resolve_food_name(last_ate_id)
	if _last_ate_lbl != null:
		_last_ate_lbl.text = "上次进食: " + ate_name if ate_name != "" else ""
		_last_ate_lbl.visible = ate_name != ""
	if _temp_lbl != null:
		_temp_lbl.text = "体温: %s (%.2f)" % [_temp_stage_label(temp), temp]
		var temp_col: Color = UiThemeScript.COLOR_CREAM
		if temp < 0.25:
			temp_col = Color(0.55, 0.82, 1.0)
		elif temp > 0.75:
			temp_col = Color(1.0, 0.52, 0.36)
		_temp_lbl.add_theme_color_override("font_color", temp_col)
	set_status("年龄: %.1f/60 (%s) | 位置: (%d,%d)" % [age, _age_stage_label(age), _player_tile.x, _player_tile.y])


func _resolve_food_name(oid: int) -> String:
	if oid <= 0:
		return ""
	if asset_loader != null:
		return asset_loader.get_object_display_name(oid)
	return "#%d" % oid


func _refresh_lineage_label() -> void:
	var name_txt: String = (_char_name + " | ") if _char_name != "" else ""
	var origin_txt: String = "夏娃始祖" if _is_eve else ("母亲: " + (_mother_name if _mother_name != "" else "未知"))
	var home_txt: String = "归巢: 无"
	if _has_home:
		var dx: int = _home_x - _player_tile.x
		var dy: int = _home_y - _player_tile.y
		var dist_h: int = maxi(absi(dx), absi(dy))
		var arrow: String = "•"
		if dist_h >= 10:
			var ax: int = signi(dx)
			var ay: int = signi(dy)
			if ax == 0 and ay > 0:
				arrow = "↑"
			elif ax > 0 and ay > 0:
				arrow = "↗"
			elif ax > 0 and ay == 0:
				arrow = "→"
			elif ax > 0 and ay < 0:
				arrow = "↘"
			elif ax == 0 and ay < 0:
				arrow = "↓"
			elif ax < 0 and ay < 0:
				arrow = "↙"
			elif ax < 0 and ay == 0:
				arrow = "←"
			else:
				arrow = "↖"
			home_txt = "归巢: %s (%d,%d) Δ(%+d,%+d)" % [arrow, _home_x, _home_y, dx, dy]
		else:
			home_txt = "归巢: 附近 (%d,%d) [%d格]" % [_home_x, _home_y, dist_h]
	if _home_lbl != null:
		_home_lbl.text = home_txt
	var soul_txt: String = " | 灵魂: " + _soul_id if _soul_id != "" else ""
	if _lineage_label != null:
		_lineage_label.text = "%s%s | 家族 #%d%s" % [name_txt, origin_txt, _lineage_eve_id, soul_txt]


func reset_session_panels() -> void:
	if social_panel != null:
		social_panel.reset()
	if chat_panel != null:
		chat_panel.reset()
	if admin_panel != null:
		admin_panel.reset()
	if recipe_panel != null:
		recipe_panel.reset()
	if death_modal != null:
		death_modal.reset()
	if _social_btn != null:
		_social_btn.visible = false
	if _admin_btn != null:
		_admin_btn.visible = false
	if _vog_banner != null:
		_vog_banner.visible = false
	for pip: ColorRect in _food_pips:
		pip.color = Color(0.25, 0.18, 0.12, 0.7)
	if _food_bar != null:
		_food_bar.max_value = 20.0
		_food_bar.value = 0.0
		_food_bar.modulate = Color.WHITE
	if _yum_bar != null:
		_yum_bar.value = 0.0
	if _food_lbl != null:
		_food_lbl.text = "饱食: 0/20 | +0"
	if _craving_lbl != null:
		_craving_lbl.text = "渴望: 无"
	if _temp_lbl != null:
		_temp_lbl.text = "体温: 适温 (0.50)"
	if _home_lbl != null:
		_home_lbl.text = "归巢: 无"
	if _last_ate_lbl != null:
		_last_ate_lbl.text = ""
		_last_ate_lbl.visible = false
	if _recipe_btn != null:
		_recipe_btn.visible = false
	if _held_lbl != null:
		_held_lbl.text = "手持: 空"
	if _equip_lbl != null:
		_equip_lbl.text = "衣物: 0/6"
	if _tooltip_lbl != null:
		_tooltip_lbl.text = ""
		_tooltip_lbl.visible = false
	_hint_idx = 0
	if _hint_lbl != null:
		_hint_lbl.text = HINTS[0]
	if _hint_panel != null:
		_hint_panel.visible = false
	_last_ping_ms = 0
	_has_ping = false
	_debug_accum = 0.0
	_last_debug_refresh_ms = 0
	_net_status = "WS-OK"
	SettingsScript.ensure_loaded()
	_muted = SettingsScript.get_int("soundEffectsOff", 0) == 1
	if _mute_btn != null:
		_mute_btn.text = "取消静音" if _muted else "静音"
	_show_fps = SettingsScript.get_int("showFps", 0) == 1
	_show_ping = SettingsScript.get_int("showPing", 0) == 1
	_show_net = SettingsScript.get_int("showNet", 0) == 1
	if _debug_lbl != null:
		_debug_lbl.text = ""
		_debug_lbl.visible = false
	refresh_debug_overlay(true)
	if settings_page != null and settings_page.visible:
		settings_page.close_panel(true)
	_reopen_login_after_settings = false
	if _key_edit != null:
		_key_edit.text = ""
	set_login_busy(false)
	_local_entity_id = 0
	_char_name = ""
	_pending_url = ""
	_pending_identifier = ""
	_is_eve = false
	_mother_name = ""
	_lineage_eve_id = 0
	_has_home = false
	_home_x = 0
	_home_y = 0
	_soul_id = ""
	_player_tile = Vector2i.ZERO
	_is_cursed = false
	_is_dying = false
	_is_bleeding = false
	_refresh_condition_label()
	if _lineage_label != null:
		_lineage_label.text = "谱系: 未进入世界"
	_update_modal_backdrop()


func show_death_modal(msg: Dictionary) -> void:
	_release_login_focus()
	if _login_box != null:
		_login_box.visible = false
	if chat_panel != null:
		chat_panel.unfocus_input()
		chat_panel.visible = false
	if social_panel != null:
		social_panel.reset()
	if recipe_panel != null:
		recipe_panel.reset()
	if admin_panel != null:
		admin_panel.set_admin_enabled(false)
	if settings_page != null and settings_page.visible:
		settings_page.close_panel(true)
	_reopen_login_after_settings = false
	if _hint_panel != null:
		_hint_panel.visible = false
	if _vog_banner != null:
		_vog_banner.visible = false
	# Hide top bar buttons
	if _social_btn != null:
		_social_btn.visible = false
	if _recipe_btn != null:
		_recipe_btn.visible = false
	if _admin_btn != null:
		_admin_btn.visible = false
	if death_modal != null:
		death_modal.show_death(msg)
	_update_modal_backdrop()


func show_login_panel(reason: String = "") -> void:
	if death_modal != null and death_modal.is_modal_open():
		return
	reset_session_panels()
	if _login_box != null:
		_login_box.visible = true
	set_login_busy(false)
	if reason != "":
		set_status(reason)
		set_login_feedback(reason, "失败" in reason or "错误" in reason or "拒绝" in reason or "断开" in reason)
	_update_modal_backdrop()


func set_status(txt: String) -> void:
	if _status_label != null:
		_status_label.text = txt
