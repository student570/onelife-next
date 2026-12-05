class_name HudStatsBinder
extends RefCounted
## Stateless formatting, stats binding, debug overlay, visibility, and session reset helpers for HudPanel.

static func safe_int_val(v: Variant, fallback: int = 0) -> int:
	return int(v) if (v != null and (v is int or v is float or v is bool or v is String)) else fallback

static func safe_float_val(v: Variant, fallback: float = 0.0) -> float:
	return float(v) if (v != null and (v is float or v is int or v is bool or v is String)) else fallback

static func safe_int(d: Dictionary, key: String, fallback: int = 0) -> int:
	return safe_int_val(d.get(key, fallback), fallback)

static func safe_float(d: Dictionary, key: String, fallback: float = 0.0) -> float:
	return safe_float_val(d.get(key, fallback), fallback)

static func safe_bool_val(v: Variant, fallback: bool = false) -> bool:
	if v == null:
		return fallback
	if v is bool:
		return v
	if v is int or v is float:
		return float(v) != 0.0
	if v is String:
		var s: String = str(v).strip_edges().to_lower()
		if s in ["true", "1", "yes"]:
			return true
		if s in ["false", "0", "no", ""]:
			return false
	return fallback

static func safe_bool(d: Dictionary, key: String, fallback: bool = false) -> bool:
	return safe_bool_val(d.get(key, fallback), fallback)

static func safe_str(d: Dictionary, key: String, fallback: String = "") -> String:
	var v: Variant = d.get(key, null)
	if v == null:
		return fallback
	var s: String = str(v)
	return fallback if s == "<null>" else s

static func format_home_label(has_home: bool, hx: int, hy: int, tile: Vector2i) -> String:
	if not has_home:
		return "归巢: 无"
	var dx: int = hx - tile.x
	var dy: int = hy - tile.y
	var dist_h: int = maxi(absi(dx), absi(dy))
	if dist_h >= 10:
		var arrows: Array[String] = ["↙", "↓", "↘", "←", "•", "→", "↖", "↑", "↗"]
		var idx: int = (signi(dy) + 1) * 3 + (signi(dx) + 1)
		return "归巢: %s (%d,%d) Δ(%+d,%+d)" % [arrows[idx], hx, hy, dx, dy]
	return "归巢: 附近 (%d,%d) [%d格]" % [hx, hy, dist_h]

static func age_stage_label(age: float) -> String:
	if age < 3.0:
		return "婴儿"
	if age < 14.0:
		return "幼童"
	if age < 18.0:
		return "少年"
	if age < 40.0:
		return "青年"
	return "中年" if age < 55.0 else "老年"

static func temp_stage_label(temp: float) -> String:
	if temp < StatusVignette.TEMP_COLD_THRESHOLD:
		return "极冷"
	if temp < 0.35:
		return "偏冷"
	if temp <= 0.65:
		return "适温"
	return "偏热" if temp <= StatusVignette.TEMP_HOT_THRESHOLD else "过热"

static func net_dot_color(status_txt: String) -> Color:
	var low: String = status_txt.to_lower()
	if low in ["ready", "ws-ok", "ok"]:
		return UiTheme.COLOR_MINT
	if "disconnect" in low or "fail" in low or "err" in low or "lag" in low:
		return UiTheme.COLOR_CRIMSON
	return UiTheme.COLOR_AMBER

static func refresh_condition(hud: HudPanel) -> void:
	if hud._curse_lbl == null:
		return
	var parts: PackedStringArray = []
	if hud._is_dying:
		parts.append("濒死！立即进食或等待喂食")
	if hud._is_bleeding:
		parts.append("流血中！请速用绷带/无菌羊毛垫（蛇咬用抗蛇毒道具）或 /bandage")
	if hud._is_fever:
		parts.append("黄热病/发烧！体温升高且饥饿加快，注意避热进食等待自愈")
	if hud._is_cursed:
		parts.append("诅咒: C+ (被诅咒)")
	if not parts.is_empty():
		hud._curse_lbl.text = " | ".join(parts)
		hud._curse_lbl.tooltip_text = "\n".join(parts)
		var col: Color = UiTheme.COLOR_CRIMSON if (hud._is_dying or hud._is_bleeding or hud._is_cursed) else Color(1.0, 0.72, 0.16)
		hud._curse_lbl.add_theme_color_override("font_color", col)
	else:
		hud._curse_lbl.text = "状态: 正常"
		hud._curse_lbl.tooltip_text = ""
		hud._curse_lbl.add_theme_color_override("font_color", UiTheme.COLOR_MINT)

static func refresh_lineage(hud: HudPanel) -> void:
	var name_txt: String = (hud._char_name + " | ") if hud._char_name != "" else ""
	var origin_txt: String = "夏娃始祖" if hud._is_eve else ("母亲: " + (hud._mother_name if hud._mother_name != "" else "未知"))
	if hud._home_lbl != null:
		hud._home_lbl.text = format_home_label(hud._has_home, hud._home_x, hud._home_y, hud._player_tile)
	var soul_txt: String = " | 灵魂: " + hud._soul_id if hud._soul_id != "" else ""
	if hud._lineage_label != null:
		hud._lineage_label.text = "%s%s | 家族 #%d%s" % [name_txt, origin_txt, hud._lineage_eve_id, soul_txt]

static func apply_welcome(hud: HudPanel, msg: Dictionary) -> void:
	var eid: int = safe_int(msg, "player_entity_id", 0)
	hud._local_entity_id = eid
	hud.login_screen.commit_pending_prefs()
	var is_admin: bool = str(msg.get("role", "player")).strip_edges().to_lower() == "admin"
	for btn: Button in [hud._chat_btn, hud._social_btn, hud._recipe_btn, hud._help_btn]:
		btn.visible = true
	hud._chat_open = false
	hud._admin_btn.visible = is_admin
	hud.admin_panel.set_admin_enabled(is_admin)
	hud.recipe_panel.asset_loader = hud.asset_loader
	hud.equipment_bar.asset_loader = hud.asset_loader
	hud._is_eve = safe_bool(msg, "is_eve", false)
	hud._mother_name = safe_str(msg, "mother_name", "")
	hud._lineage_eve_id = safe_int(msg, "lineage_eve_id", 0)
	hud._has_home = safe_bool(msg, "has_home", false)
	hud._home_x = safe_int(msg, "home_x", 0)
	hud._home_y = safe_int(msg, "home_y", 0)
	var w_soul: Variant = msg.get("soul_id", null)
	if w_soul != null and str(w_soul) != "":
		hud._soul_id = str(w_soul)
	hud._player_tile = Vector2i(safe_int(msg, "birth_x", 0), safe_int(msg, "birth_y", 0))
	hud.compass_widget.set_home(hud._has_home, hud._home_x, hud._home_y)
	hud.compass_widget.set_player_tile(hud._player_tile)
	hud.death_modal.reset()
	hud.reconnect_modal.reset()
	hud.set_logged_in(eid)
	hud.refresh_debug_overlay(true)
	refresh_lineage(hud)

static func _sync_equipment_world_view(hud: HudPanel) -> void:
	if hud.equipment_bar == null or (hud.equipment_bar.world_view != null and is_instance_valid(hud.equipment_bar.world_view)):
		return
	var parent_node: Node = hud.get_parent()
	if parent_node != null and is_instance_valid(parent_node):
		var raw_wv: Variant = parent_node.get("world_view")
		if raw_wv is WorldView and is_instance_valid(raw_wv):
			hud.equipment_bar.world_view = raw_wv

static func _trigger_hungry_alert(hud: HudPanel, is_hungry: bool) -> void:
	var parent_node: Node = hud.get_parent()
	if parent_node == null or not is_instance_valid(parent_node):
		return
	var raw_alerts: Variant = parent_node.get("_survival_alerts")
	if raw_alerts is SurvivalAlertController:
		var alerts: SurvivalAlertController = raw_alerts
		var raw_am: Variant = parent_node.get("audio_manager")
		var am: AudioManager = raw_am if raw_am is AudioManager else null
		var _al: String = alerts.check_and_trigger(am, hud._is_bleeding, hud._is_fever, hud._is_dying, -1, is_hungry)
		if is_hungry:
			alerts.mark_hud_hungry_synced()

static func apply_local_entity_info(hud: HudPanel, ed: Dictionary) -> void:
	var raw_name: Variant = ed.get("name", "")
	var new_name: String = str(raw_name) if raw_name != null else ""
	var name_changed: bool = new_name != hud._char_name
	hud._char_name = new_name
	_sync_equipment_world_view(hud)
	var held_pid: int = safe_int(ed, "held_player_id", 0)
	var held_oid: int = safe_int(ed, "held_object_id", 0)
	var held_txt: String = "空"
	if held_pid > 0:
		var baby_name: String = hud.equipment_bar.resolve_held_player_name(ed, held_pid) if hud.equipment_bar != null else str(ed.get("held_player_name", "")).strip_edges()
		held_txt = ("婴儿 %s (#%d)" % [baby_name, held_pid]) if baby_name != "" else ("婴儿 #%d" % held_pid)
	elif held_oid > 0:
		held_txt = hud._resolve_food_name(held_oid)
	hud._held_lbl.text = "手持: " + held_txt
	var eq_ed: Dictionary = ed
	if ed.get("held_object_id", 0) == null or ed.get("held_player_id", 0) == null or ed.get("mounted_object_id", 0) == null:
		eq_ed = ed.duplicate()
		eq_ed["held_object_id"] = held_oid
		eq_ed["held_player_id"] = held_pid
		eq_ed["mounted_object_id"] = safe_int(ed, "mounted_object_id", 0)
	hud.equipment_bar.asset_loader = hud.asset_loader
	hud.equipment_bar.update_from_entity(eq_ed)
	hud.recipe_panel.set_held_object_id(held_oid)
	hud._equip_lbl.text = "衣物: %d/6" % hud.equipment_bar.get_clothing_count()
	hud._is_cursed = safe_bool(ed, "cursed", false)
	if ed.has("bleeding"):
		hud._is_bleeding = safe_bool(ed, "bleeding", false)
	if ed.has("fever"):
		hud._is_fever = safe_bool(ed, "fever", false)
	hud.status_vignette.update_state(hud._last_temperature, hud._is_dying, hud._is_bleeding, hud._is_fever, hud._is_hungry)
	refresh_condition(hud)
	if name_changed:
		refresh_lineage(hud)

static func refresh_debug(hud: HudPanel, force: bool) -> void:
	if not hud._show_fps and not hud._show_ping and not hud._show_net:
		hud._debug_accum = 0.0
		hud._last_debug_refresh_ms = 0
		hud._debug_lbl.text = ""
		hud._debug_lbl.visible = false
		return
	var now_ms: int = Time.get_ticks_msec()
	if not force and hud._last_debug_refresh_ms > 0 and (now_ms - hud._last_debug_refresh_ms) < int(HudPanel.DEBUG_REFRESH_INTERVAL * 1000.0):
		return
	hud._last_debug_refresh_ms = now_ms
	if force:
		hud._debug_accum = 0.0
	var parts: PackedStringArray = []
	if hud._show_fps:
		parts.append("FPS: %d" % Engine.get_frames_per_second())
	if hud._show_ping:
		parts.append("Ping: %dms" % hud._last_ping_ms if hud._has_ping else "Ping: --")
	if hud._show_net:
		parts.append("Net: " + hud._net_status)
	hud._debug_lbl.text = " | ".join(parts)
	hud._debug_lbl.visible = not parts.is_empty()

static func apply_visibility(hud: HudPanel) -> void:
	var show_game: bool = hud._game_ui_active and ClientSettings.get_int("hideGameUI", 0) == 0
	for c: Control in hud._hud_corners:
		c.visible = show_game
	hud._bc_v.visible = show_game
	hud.equipment_bar.visible = show_game
	hud.compass_widget.visible = show_game
	if not show_game:
		hud.compass_widget.close_minimap()
	hud.status_vignette.visible = show_game
	hud._tr_v.visible = show_game
	hud._net_dot.visible = show_game
	hud.chat_panel.set_no_chat(ClientSettings.get_int("noChat", 0) == 1)
	var allow_chat: bool = show_game and hud._local_entity_id > 0 and hud._chat_open
	if hud.chat_panel.visible != allow_chat:
		hud.chat_panel.visible = allow_chat
		if not allow_chat:
			hud.chat_panel.unfocus_input()
	refresh_chat_button(hud)
	if not show_game or ClientSettings.get_int("tutorialEnabled", 1) == 0:
		hud._hint_panel.visible = false
	if hud.tutorial_banner != null:
		hud.tutorial_banner.visible = show_game and hud.tutorial_banner.is_tutorial_active()
	HudModalCoordinator.sync_invite_banner_suppression(hud)

static func apply_stats(hud: HudPanel, msg: Dictionary) -> void:
	var age: float = safe_float(msg, "age", 0.0)
	var food: int = safe_int(msg, "food", 0)
	var max_food: int = safe_int(msg, "max_food", 0)
	var temp: float = safe_float(msg, "temperature", 0.5)
	var yum: int = safe_int(msg, "yum_bonus", 0)
	var yum_chain: int = safe_int(msg, "yum_chain", 0)
	if msg.has("has_home"):
		hud._has_home = safe_bool(msg, "has_home", false)
		hud._home_x = safe_int(msg, "home_x", hud._home_x) if hud._has_home else 0
		hud._home_y = safe_int(msg, "home_y", hud._home_y) if hud._has_home else 0
		if hud.compass_widget != null:
			hud.compass_widget.set_home(hud._has_home, hud._home_x, hud._home_y)
		refresh_lineage(hud)
	hud._last_temperature = temp
	hud._is_dying = safe_bool(msg, "dying", false)
	hud._is_bleeding = safe_bool(msg, "bleeding", false)
	if msg.has("fever"):
		hud._is_fever = safe_bool(msg, "fever", false)
	var is_hungry: bool = food > 0 and food <= 3
	hud._is_hungry = is_hungry
	refresh_condition(hud)
	hud.status_vignette.update_state(temp, hud._is_dying, hud._is_bleeding, hud._is_fever, is_hungry)
	_trigger_hungry_alert(hud, is_hungry)
	hud._temp_gauge.set_temperature(temp)
	hud._food_bar.max_value = maxf(1.0, float(max_food))
	hud._food_bar.value = float(food)
	hud._food_bar.modulate = UiTheme.COLOR_CRIMSON if food <= 3 else Color.WHITE
	for pi: int in range(hud._food_pips.size()):
		hud._food_pips[pi].color = (UiTheme.COLOR_CRIMSON if food <= 3 else UiTheme.COLOR_AMBER) if pi < food else (Color(0.28, 0.20, 0.14, 0.85) if pi < max_food else Color(0.16, 0.12, 0.08, 0.35))
	hud._yum_bar.max_value = 100.0
	hud._yum_bar.value = clampf(float(yum), 0.0, 100.0)
	var state_tag: String = "饱足" if (max_food > 0 and food >= max_food) else ("饥饿!" if food <= 3 else "适中")
	var yum_txt: String = ("YUM +%d (x%d)" % [yum, yum_chain]) if yum_chain > 0 else ("YUM +%d" % yum)
	hud._food_lbl.text = "饱食: %d/%d (%s) | %s" % [food, max_food, state_tag, yum_txt]
	hud._food_lbl.tooltip_text = "饱食 %d/%d (%s) | 美食加成 %s" % [food, max_food, state_tag, yum_txt]
	var crave_id: int = safe_int(msg, "craving_id", 0)
	var crave_name: String = hud._resolve_food_name(crave_id)
	var held_oid: int = hud.equipment_bar.get_held_object_id() if hud.equipment_bar != null else 0
	var crave_held: bool = crave_id > 0 and held_oid == crave_id
	hud._craving_lbl.text = ("渴望: %s [已手持·按F]" % crave_name) if crave_held else ("渴望: " + (crave_name if crave_name != "" else "无"))
	hud._craving_lbl.add_theme_color_override("font_color", UiTheme.COLOR_MINT if crave_held else UiTheme.COLOR_GOLD)
	hud._craving_lbl.tooltip_text = ("渴望食物: %s（食用可获得额外美食加成）" % crave_name) if crave_name != "" else "当前无特定渴望食物"
	var ate_name: String = hud._resolve_food_name(safe_int(msg, "last_ate_id", 0))
	hud._last_ate_lbl.text = "上次进食: " + ate_name if ate_name != "" else ""
	hud._last_ate_lbl.visible = ate_name != ""
	hud._temp_lbl.text = "体温: %s (%.2f)" % [temp_stage_label(temp), temp]
	hud._temp_lbl.add_theme_color_override("font_color", UiTheme.COLOR_FROST if temp < StatusVignette.TEMP_COLD_THRESHOLD else (Color(1.0, 0.52, 0.36) if temp > StatusVignette.TEMP_HOT_THRESHOLD else UiTheme.COLOR_CREAM))
	hud.set_status("年龄: %.1f/60 (%s) | 位置: (%d,%d)" % [age, age_stage_label(age), hud._player_tile.x, hud._player_tile.y])

static func reset_session(hud: HudPanel) -> void:
	hud.social_panel.reset()
	hud.chat_panel.reset()
	hud.admin_panel.reset()
	hud.recipe_panel.reset()
	hud.keybinds_modal.reset()
	hud.death_modal.reset()
	hud.reconnect_modal.reset()
	hud.equipment_bar.reset()
	hud.compass_widget.reset()
	hud.status_vignette.reset()
	hud.set_tutorial_mode(false)
	for btn: Button in [hud._chat_btn, hud._social_btn, hud._recipe_btn, hud._help_btn, hud._admin_btn]:
		btn.visible = false
	hud._chat_open = false
	refresh_chat_button(hud)
	hud._vog_banner.visible = false
	for pip: ColorRect in hud._food_pips:
		pip.color = Color(0.25, 0.18, 0.12, 0.7)
	hud._food_bar.max_value = 20.0
	hud._food_bar.value = 0.0
	hud._food_bar.modulate = Color.WHITE
	hud._yum_bar.max_value = 100.0
	hud._yum_bar.value = 0.0
	hud._temp_gauge.set_temperature(0.5)
	hud._food_lbl.text = "饱食: 0/20 | YUM +0"
	hud._food_lbl.tooltip_text = ""
	hud._craving_lbl.text = "渴望: 无"
	hud._craving_lbl.add_theme_color_override("font_color", UiTheme.COLOR_GOLD)
	hud._craving_lbl.tooltip_text = ""
	hud._temp_lbl.text = "体温: 适温 (0.50)"
	hud._temp_lbl.add_theme_color_override("font_color", UiTheme.COLOR_CREAM)
	hud._home_lbl.text = "归巢: 无"
	hud._held_lbl.text = "手持: 空"
	hud._equip_lbl.text = "衣物: 0/6"
	hud._last_ate_lbl.text = ""
	hud._last_ate_lbl.visible = false
	hud._tooltip_lbl.text = ""
	hud._tooltip_lbl.visible = false
	hud._hint_idx = 0
	hud._hint_lbl.text = HudPanel.HINTS[0]
	hud._hint_panel.visible = false
	hud._last_ping_ms = 0
	hud._has_ping = false
	hud._debug_accum = 0.0
	hud._last_debug_refresh_ms = 0
	hud.set_net_status("WS-OK")
	ClientSettings.ensure_loaded()
	hud._sync_flags_from_settings()
	hud.refresh_debug_overlay(true)
	hud._reopen_update_after_settings = false
	hud._reopen_login_after_settings = false
	if hud.settings_page.visible:
		hud.settings_page.close_panel(true)
	hud.login_screen.clear_secret_key()
	hud.login_screen.clear_pending()
	hud.login_screen.set_login_busy(false)
	hud._local_entity_id = 0
	hud._char_name = ""
	hud._is_eve = false
	hud._mother_name = ""
	hud._lineage_eve_id = 0
	hud._has_home = false
	hud._home_x = 0
	hud._home_y = 0
	hud._soul_id = ""
	hud._player_tile = Vector2i.ZERO
	hud._is_cursed = false
	hud._is_dying = false
	hud._is_bleeding = false
	hud._is_fever = false
	hud._is_hungry = false
	hud._last_temperature = 0.5
	refresh_condition(hud)
	hud._lineage_label.text = "谱系: 未进入世界"
	hud._update_modal_backdrop()

static func set_chat_panel_visible(hud: HudPanel, open: bool) -> void:
	if hud.chat_panel == null:
		return
	var can_open: bool = open and hud._game_ui_active and hud._local_entity_id > 0
	hud._chat_open = can_open
	hud.chat_panel.set_panel_visible(can_open and ClientSettings.get_int("hideGameUI", 0) == 0)
	refresh_chat_button(hud)

static func on_chat_panel_toggled(hud: HudPanel, is_open: bool) -> void:
	hud._chat_open = is_open
	refresh_chat_button(hud)

static func refresh_chat_button(hud: HudPanel) -> void:
	if hud._chat_btn == null:
		return
	var unread: int = hud.chat_panel.get_unread_count() if hud.chat_panel != null else 0
	if hud._chat_open and hud.chat_panel != null and hud.chat_panel.visible:
		hud._chat_btn.text = "收起聊天"
	else:
		hud._chat_btn.text = ("聊天 (%d)" % unread) if unread > 0 else "聊天 [Enter]"
