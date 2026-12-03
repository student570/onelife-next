class_name HudPanel
extends CanvasLayer
## Modular walnut + warm amber HUD coordinator with strict login/in-game state isolation.

const Z_LOGIN_BG: int = 20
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
	"提示 4/5: 按 [T] 查询全量合成配方，按 [R] 打开社交羁绊，按 [H] 查快捷键，按 [Tab] 翻页提示。",
	"提示 5/5: 常用命令 /fps /ping /net /die /kin /fam /leader /nochat /yeschat /write /read。",
]

signal login_requested(url: String, identifier: String, key: String)
signal mute_toggled(muted: bool)
signal cancel_login_requested
signal quit_game_requested
signal reconnect_requested
signal death_rejoin_requested

var asset_loader: AssetBundleLoader = null
var login_backdrop: LoginBackdrop = null
var login_screen: LoginScreen = null
var equipment_bar: EquipmentBar = null
var compass_widget: CompassWidget = null
var status_vignette: StatusVignette = null
var keybinds_modal: KeybindsModal = null
var reconnect_modal: ReconnectModal = null
var chat_panel: ChatPanel = null
var social_panel: SocialPanel = null
var death_modal: DeathModal = null
var update_modal: UpdateModal = null
var admin_panel: AdminPanel = null
var recipe_panel: RecipePanel = null
var settings_page: SettingsPage = null

var _hud_corners: Array[Control] = []
var _login_box: Control = null
var _login_status_lbl: Label = null
var _login_btn: Button = null
var _cancel_btn: Button = null
var _url_edit: LineEdit = null
var _id_edit: LineEdit = null
var _key_edit: LineEdit = null
var _modal_backdrop: ColorRect = null
var _tr_v: VBoxContainer = null
var _bc_v: VBoxContainer = null
var _net_dot: ColorRect = null
var _temp_gauge: StatusVignette.TempGauge = null
var _status_label: Label = null
var _lineage_label: Label = null
var _held_lbl: Label = null
var _equip_lbl: Label = null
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
var _last_ate_lbl: Label = null
var _tooltip_lbl: Label = null
var _vog_banner: Label = null
var _mute_btn: Button = null
var _social_btn: Button = null
var _recipe_btn: Button = null
var _help_btn: Button = null
var _admin_btn: Button = null

var _game_ui_active: bool = false
var _reopen_login_after_settings: bool = false
var _hint_idx: int = 0
var _show_fps: bool = false
var _show_ping: bool = false
var _show_net: bool = false
var _last_ping_ms: int = 0
var _has_ping: bool = false
var _debug_accum: float = 0.0
var _last_debug_refresh_ms: int = 0
var _net_status: String = "WS-OK"
var _muted: bool = false
var _local_entity_id: int = 0
var _char_name: String = ""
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
var _is_fever: bool = false
var _last_temperature: float = 0.5

func _ready() -> void:
	var th: Theme = UiTheme.get_theme()
	HudCorners.build_all_corners(self, th)
	HudCorners.build_modular_panels(self, th)
	ClientSettings.ensure_loaded()
	_sync_flags_from_settings()
	refresh_debug_overlay(true)
	set_game_ui_active(false)
	var vp: Viewport = get_viewport()
	if vp != null:
		var _ce_vp: int = vp.size_changed.connect(_on_viewport_size_changed)
		adapt_layout_to_viewport(vp.get_visible_rect().size)

func _on_viewport_size_changed() -> void:
	var vp: Viewport = get_viewport()
	if vp != null:
		adapt_layout_to_viewport(vp.get_visible_rect().size)

func adapt_layout_to_viewport(vp_size: Vector2) -> void:
	if vp_size.x <= 0.0 or vp_size.y <= 0.0:
		return
	if equipment_bar != null:
		equipment_bar.adapt_to_viewport(vp_size)
	if compass_widget != null:
		compass_widget.adapt_to_viewport(vp_size)
	if social_panel != null:
		social_panel.adapt_to_viewport(vp_size)
	if _bc_v != null:
		if vp_size.x < 1100.0:
			_bc_v.offset_top = -108.0
			_bc_v.offset_bottom = -74.0
		else:
			_bc_v.offset_top = -40.0
			_bc_v.offset_bottom = -6.0

func set_game_ui_active(active: bool) -> void:
	_game_ui_active = active
	login_backdrop.set_asset_loader(asset_loader)
	login_backdrop.set_backdrop_active(not active)
	login_screen.refresh_asset_status(asset_loader)
	apply_settings_visibility()
	_update_modal_backdrop()

func is_game_ui_active() -> bool:
	return _game_ui_active

func _on_login_pressed() -> void:
	login_screen.submit_login()

func _on_held_slot_clicked(oid: int) -> void:
	if oid <= 0:
		return
	if not recipe_panel.visible:
		toggle_exclusive_panel("recipe")
	recipe_panel.select_object(oid)

func _on_death_rejoin_requested() -> void:
	set_status("正在重新进入世界...")
	set_net_status("connecting")
	_update_modal_backdrop()
	death_rejoin_requested.emit()
	reconnect_requested.emit()

func set_login_busy(busy: bool) -> void:
	login_screen.set_login_busy(busy)

func set_login_feedback(msg: String, is_error: bool = false) -> void:
	login_screen.set_login_feedback(msg, is_error)

func _on_mute_pressed() -> void:
	_muted = not _muted
	_mute_btn.text = "取消静音" if _muted else "静音"
	ClientSettings.set_value("soundEffectsOff", 1 if _muted else 0, true)
	mute_toggled.emit(_muted)

func _sync_mute_from_settings(is_muted: bool) -> void:
	_muted = is_muted
	_mute_btn.text = "取消静音" if _muted else "静音"
	mute_toggled.emit(_muted)

func _sync_flags_from_settings() -> void:
	_muted = ClientSettings.get_int("soundEffectsOff", 0) == 1
	_mute_btn.text = "取消静音" if _muted else "静音"
	_show_fps = ClientSettings.get_int("showFps", 0) == 1
	_show_ping = ClientSettings.get_int("showPing", 0) == 1
	_show_net = ClientSettings.get_int("showNet", 0) == 1

func _on_debug_flags_changed(show_fps: bool, show_ping: bool, show_net: bool) -> void:
	_show_fps = show_fps
	_show_ping = show_ping
	_show_net = show_net
	refresh_debug_overlay(true)

func _update_modal_backdrop() -> void:
	var blocking: bool = is_blocking_modal_open()
	if social_panel != null:
		social_panel.set_modal_suppressed(blocking)
	if _modal_backdrop != null:
		_modal_backdrop.visible = blocking

func is_blocking_modal_open() -> bool:
	return (
		(_login_box != null and _login_box.visible) or (settings_page != null and settings_page.visible)
		or (recipe_panel != null and recipe_panel.visible) or (social_panel != null and social_panel.is_panel_visible())
		or (admin_panel != null and admin_panel.visible) or (keybinds_modal != null and keybinds_modal.visible)
		or (death_modal != null and death_modal.is_modal_open()) or (reconnect_modal != null and reconnect_modal.is_modal_open())
		or (update_modal != null and update_modal.is_modal_open())
	)

func is_modal_open() -> bool:
	return is_blocking_modal_open()

func get_summary_text() -> String:
	return death_modal.get_summary_text() if death_modal != null else ""

func close_active_secondary_modal() -> bool:
	if update_modal != null and update_modal.is_modal_open():
		update_modal._on_later_pressed()
		_update_modal_backdrop()
		return true
	if reconnect_modal != null and reconnect_modal.is_modal_open():
		reconnect_modal.cancel_to_login()
		_update_modal_backdrop()
		return true
	if settings_page.visible:
		settings_page.close_panel()
		return true
	if recipe_panel.visible:
		recipe_panel.set_panel_visible(false)
		_update_modal_backdrop()
		return true
	if social_panel.is_panel_visible():
		social_panel.set_panel_visible(false)
		_update_modal_backdrop()
		return true
	if admin_panel.visible:
		admin_panel.set_panel_visible(false)
		_update_modal_backdrop()
		return true
	if keybinds_modal.visible:
		keybinds_modal.set_panel_visible(false)
		_update_modal_backdrop()
		return true
	if compass_widget.is_minimap_open():
		compass_widget.close_minimap()
		return true
	return false

func _release_all_text_focus() -> void:
	login_screen.release_inputs_focus()
	var vp: Viewport = get_viewport()
	if vp != null:
		vp.gui_release_focus()

func open_settings_modal() -> void:
	if death_modal.is_modal_open():
		return
	_release_all_text_focus()
	_close_non_settings_panels("")
	if _login_box.visible:
		_login_box.visible = false
		_reopen_login_after_settings = true
	else:
		_reopen_login_after_settings = false
	settings_page.open_panel(_local_entity_id > 0, _show_fps, _show_ping, _show_net)
	_update_modal_backdrop()

func _on_settings_closed() -> void:
	if _reopen_login_after_settings and _local_entity_id <= 0:
		_login_box.visible = true
	_reopen_login_after_settings = false
	_update_modal_backdrop()

func _close_non_settings_panels(except_kind: String) -> void:
	if except_kind != "recipe" and recipe_panel.visible:
		recipe_panel.set_panel_visible(false)
	if except_kind != "social" and social_panel.is_panel_visible():
		social_panel.set_panel_visible(false)
	if except_kind != "admin" and admin_panel.visible:
		admin_panel.set_panel_visible(false)
	if except_kind != "keybinds" and keybinds_modal.visible:
		keybinds_modal.set_panel_visible(false)

func toggle_exclusive_panel(panel_kind: String) -> void:
	if death_modal.is_modal_open():
		return
	_release_all_text_focus()
	if settings_page.visible:
		settings_page.close_panel(true)
	_close_non_settings_panels(panel_kind)
	if panel_kind == "recipe":
		recipe_panel.toggle_panel()
	elif panel_kind == "social":
		social_panel.toggle_panel()
	elif panel_kind == "admin":
		admin_panel.toggle_panel()
	elif panel_kind == "keybinds":
		keybinds_modal.toggle_panel()
	_update_modal_backdrop()

func get_lineage_eve_id() -> int:
	return _lineage_eve_id

func set_auth_soul_id(sid: Variant) -> void:
	_soul_id = str(sid) if (sid != null and str(sid) != "") else ""

func set_welcome(msg: Dictionary) -> void:
	HudStatsBinder.apply_welcome(self, msg)

func set_logged_in(entity_id: int) -> void:
	_local_entity_id = entity_id
	set_login_busy(false)
	set_login_feedback("", false)
	login_screen.clear_secret_key()
	login_screen.release_inputs_focus()
	login_screen.visible = false
	set_game_ui_active(true)
	set_status("在线 | 实体 #%d | WASD 移动 | E 拾取 | Q 放下 | H 帮助 | ESC 菜单" % entity_id)

func set_soul_awaken(msg: Dictionary) -> void:
	if _local_entity_id > 0 and int(msg.get("entity_id", 0)) != _local_entity_id:
		return
	_soul_id = str(msg.get("soul_id", ""))
	HudStatsBinder.refresh_lineage(self)

func set_local_entity_info(ed: Dictionary) -> void:
	HudStatsBinder.apply_local_entity_info(self, ed)

func toggle_fps() -> void:
	_show_fps = not _show_fps
	ClientSettings.set_value("showFps", 1 if _show_fps else 0, true)
	refresh_debug_overlay(true)

func toggle_ping() -> void:
	_show_ping = not _show_ping
	ClientSettings.set_value("showPing", 1 if _show_ping else 0, true)
	refresh_debug_overlay(true)

func toggle_net() -> void:
	_show_net = not _show_net
	ClientSettings.set_value("showNet", 1 if _show_net else 0, true)
	refresh_debug_overlay(true)

func set_ping_ms(ms: int) -> void:
	_last_ping_ms = ms
	_has_ping = true
	if _show_ping or _show_net:
		refresh_debug_overlay(true)

func set_net_status(status_txt: String) -> void:
	_net_status = status_txt if status_txt != "" else "WS-OK"
	_net_dot.tooltip_text = "网络状态: " + _net_status
	_net_dot.color = HudStatsBinder.net_dot_color(_net_status)
	if _show_net:
		refresh_debug_overlay(true)

func tick_debug_overlay(delta: float) -> void:
	if not _show_fps and not _show_ping and not _show_net:
		return
	_debug_accum += delta
	if _debug_accum >= DEBUG_REFRESH_INTERVAL:
		_debug_accum = 0.0
		refresh_debug_overlay(true)

func refresh_debug_overlay(force: bool = false) -> void:
	HudStatsBinder.refresh_debug(self, force)

func cycle_hint(dir: int) -> void:
	if ClientSettings.get_int("tutorialEnabled", 1) == 0:
		if _hint_panel != null:
			_hint_panel.visible = false
		return
	if not _hint_panel.visible:
		_hint_panel.visible = true
	else:
		_hint_idx = posmod(_hint_idx + dir, HINTS.size())
	_hint_lbl.text = HINTS[_hint_idx]

func apply_settings_visibility() -> void:
	HudStatsBinder.apply_visibility(self)

func set_hover_info(txt: String) -> void:
	_tooltip_lbl.text = txt
	_tooltip_lbl.visible = _game_ui_active and txt != ""

func set_hover_summary(txt: String) -> void:
	set_hover_info(txt)

func set_player_tile(tile: Vector2i) -> void:
	_player_tile = tile
	compass_widget.set_player_tile(tile)
	HudStatsBinder.refresh_lineage(self)

func set_vog_state(msg: Dictionary) -> void:
	var enabled: bool = bool(msg.get("enabled", false))
	_vog_banner.visible = enabled
	if enabled:
		_vog_banner.text = "VoG 上帝视角 (%d, %d)" % [int(msg.get("center_x", 0)), int(msg.get("center_y", 0))]

func update_stats(msg: Dictionary) -> void:
	HudStatsBinder.apply_stats(self, msg)

func _resolve_food_name(oid: int) -> String:
	return (asset_loader.get_object_display_name(oid) if asset_loader != null else "#%d" % oid) if oid > 0 else ""

func reset_session_panels() -> void:
	HudStatsBinder.reset_session(self)

func show_death_modal(msg: Dictionary) -> void:
	_release_all_text_focus()
	_login_box.visible = false
	chat_panel.unfocus_input()
	chat_panel.visible = false
	social_panel.reset()
	recipe_panel.reset()
	keybinds_modal.reset()
	reconnect_modal.reset()
	admin_panel.set_admin_enabled(false)
	if settings_page.visible:
		settings_page.close_panel(true)
	_reopen_login_after_settings = false
	_hint_panel.visible = false
	_vog_banner.visible = false
	for btn: Button in [_social_btn, _recipe_btn, _help_btn, _admin_btn]:
		btn.visible = false
	death_modal.show_death(msg)
	_update_modal_backdrop()

func show_reconnect_modal(reason: String = "", can_reconnect: bool = true) -> void:
	if death_modal.is_modal_open():
		return
	_release_all_text_focus()
	reconnect_modal.show_disconnected(reason, can_reconnect)
	_update_modal_backdrop()

func show_login_panel(reason: String = "") -> void:
	if death_modal.is_modal_open():
		return
	reset_session_panels()
	set_game_ui_active(false)
	_login_box.visible = true
	set_login_busy(false)
	if reason != "":
		set_status(reason)
		set_login_feedback(reason, "失败" in reason or "错误" in reason or "拒绝" in reason or "断开" in reason)
	_update_modal_backdrop()

func set_status(txt: String) -> void:
	if _status_label != null:
		_status_label.text = txt
