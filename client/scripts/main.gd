extends Node2D
## Main scene controller wiring WSClient, AssetBundleLoader, WorldView, AudioManager, and Phase 3B-3 UI panels.

const HEARTBEAT_INTERVAL_SEC: float = 15.0
const MOVE_STEP_INTERVAL_SEC: float = 0.25
const MAX_CLICK_PATH_STEPS: int = 64
const MIN_TARGET_FPS: int = 30
const MAX_TARGET_FPS: int = 240
const SOFTWARE_RENDERER_MAX_FPS: int = 60
const DEFAULT_TARGET_FPS: int = 60
const AnimationBundleLoaderScript = preload("res://scripts/assets/animation_bundle_loader.gd")
const AudioManagerScript = preload("res://scripts/audio/audio_manager.gd")
const SettingsScript = preload("res://scripts/settings.gd")

var ws_client: WSClient = null
var asset_loader: AssetBundleLoader = null
var anim_loader: AnimationBundleLoaderScript = null
var audio_manager: AudioManagerScript = null
var world_view: WorldView = null
var hud: HudPanel = null
var _ping_acc: float = 0.0
var _last_death_summary: String = ""
var _is_admin: bool = false
var _force_input_ready: bool = false
var _vog_active: bool = false
var _move_cooldown_sec: float = 0.0
var _click_path_queue: Array[Vector2i] = []
var _last_step_origin: Vector2i = Vector2i.ZERO
var _has_step_origin: bool = false
var _stuck_step_count: int = 0


static func _compute_target_fps(refresh_hz: float, adapter_name: String) -> int:
	var base_fps: int = roundi(refresh_hz) if refresh_hz > 0.0 else DEFAULT_TARGET_FPS
	var clamped: int = clampi(base_fps, MIN_TARGET_FPS, MAX_TARGET_FPS)
	var lower_adapter: String = adapter_name.to_lower()
	if lower_adapter.contains("llvmpipe") or lower_adapter.contains("softpipe") or lower_adapter.contains("swiftshader"):
		return mini(clamped, SOFTWARE_RENDERER_MAX_FPS)
	return clamped


func _configure_target_fps() -> void:
	var refresh_hz: float = DisplayServer.screen_get_refresh_rate()
	var adapter_name: String = RenderingServer.get_video_adapter_name()
	Engine.max_fps = _compute_target_fps(refresh_hz, adapter_name)


func _ready() -> void:
	_configure_target_fps()
	SettingsScript.apply_runtime()
	asset_loader = AssetBundleLoader.new()
	var cat_path: String = "res://assets/client_catalog.msgpack"
	if FileAccess.file_exists(cat_path):
		asset_loader.load_catalog(cat_path, "res://assets")
	UiTheme.configure_assets_root(asset_loader.get_assets_root())

	anim_loader = AnimationBundleLoaderScript.new()
	var anim_path: String = "res://assets/client_animations.msgpack"
	asset_loader.register_animations_hook(anim_path)
	if FileAccess.file_exists(anim_path):
		anim_loader.load_animations(anim_path)

	audio_manager = AudioManagerScript.new()
	add_child(audio_manager)
	audio_manager.configure("res://assets", asset_loader.sounds)

	ws_client = WSClient.new()
	add_child(ws_client)

	world_view = WorldView.new()
	world_view.asset_loader = asset_loader
	world_view.anim_loader = anim_loader
	world_view.audio_manager = audio_manager
	add_child(world_view)

	hud = HudPanel.new()
	hud.asset_loader = asset_loader
	add_child(hud)

	hud.login_requested.connect(_on_login_requested)
	hud.mute_toggled.connect(audio_manager.set_muted)
	hud.chat_panel.chat_submitted.connect(_on_chat_submitted)
	hud.social_panel.social_cmd_requested.connect(ws_client.send_social_cmd)
	hud.admin_panel.admin_cmd_requested.connect(ws_client.send_admin_cmd)
	hud.death_modal.return_to_login_requested.connect(_on_death_return_to_login)

	ws_client.auth_received.connect(_on_auth_received)
	ws_client.welcome_received.connect(_on_welcome_received)
	ws_client.chunk_delta_received.connect(world_view.apply_chunk_delta)
	ws_client.entity_delta_received.connect(_on_entity_delta)
	ws_client.stats_received.connect(hud.update_stats)
	ws_client.death_received.connect(_on_death_received)
	ws_client.soul_awaken_received.connect(hud.set_soul_awaken)
	ws_client.social_invite_received.connect(hud.social_panel.show_invite)
	ws_client.social_update_received.connect(hud.social_panel.update_social)
	ws_client.chat_event_received.connect(_on_chat_event)
	ws_client.admin_resp_received.connect(_on_admin_resp)
	ws_client.vog_state_received.connect(_on_vog_state)
	ws_client.disconnected.connect(_on_disconnected)
	ws_client.protocol_error.connect(_on_protocol_error)


func _process(delta: float) -> void:
	if hud != null:
		hud.refresh_debug_overlay()
	if ws_client != null:
		ws_client.poll_network()
		if ws_client.is_connected_ready():
			_ping_acc += delta
			if _ping_acc >= HEARTBEAT_INTERVAL_SEC:
				_ping_acc = 0.0
				ws_client.send_ping()
	_process_movement_pacing(delta)


func _input(event: InputEvent) -> void:
	if event is InputEventKey:
		var kev: InputEventKey = event as InputEventKey
		if kev.pressed and kev.keycode == KEY_ESCAPE:
			var vp: Viewport = get_viewport()
			var focus_owner: Control = vp.gui_get_focus_owner() if vp != null else null
			if focus_owner is LineEdit or focus_owner is TextEdit:
				focus_owner.release_focus()
				if vp != null:
					vp.set_input_as_handled()


func _is_input_connected() -> bool:
	return _force_input_ready or (ws_client != null and ws_client.is_connected_ready())


func _has_text_focus() -> bool:
	var vp: Viewport = get_viewport()
	var focus_owner: Control = vp.gui_get_focus_owner() if vp != null else null
	return focus_owner is LineEdit or focus_owner is TextEdit


func _can_accept_gameplay_input() -> bool:
	if not _is_input_connected():
		return false
	if hud != null and hud.death_modal != null and hud.death_modal.is_modal_open():
		return false
	if _has_text_focus():
		return false
	return true


func _clear_click_path() -> void:
	_click_path_queue.clear()
	_has_step_origin = false
	_stuck_step_count = 0


func _get_held_move_dir() -> Vector2i:
	var dx: int = 0
	var dy: int = 0
	if Input.is_key_pressed(KEY_W) or Input.is_key_pressed(KEY_UP):
		dy += 1
	if Input.is_key_pressed(KEY_S) or Input.is_key_pressed(KEY_DOWN):
		dy -= 1
	if Input.is_key_pressed(KEY_A) or Input.is_key_pressed(KEY_LEFT):
		dx -= 1
	if Input.is_key_pressed(KEY_D) or Input.is_key_pressed(KEY_RIGHT):
		dx += 1
	if dx != 0 and dy != 0:
		dy = 0
	return Vector2i(dx, dy)


func _send_move_to_tile(tile: Vector2i) -> void:
	if ws_client != null:
		ws_client.send_move(tile.x, tile.y)


func _build_click_path(start: Vector2i, goal: Vector2i) -> void:
	_clear_click_path()
	var cx: int = start.x
	var cy: int = start.y
	while (cx != goal.x or cy != goal.y) and _click_path_queue.size() < MAX_CLICK_PATH_STEPS:
		var rem_x: int = goal.x - cx
		var rem_y: int = goal.y - cy
		if absi(rem_x) >= absi(rem_y) and rem_x != 0:
			cx += 1 if rem_x > 0 else -1
		elif rem_y != 0:
			cy += 1 if rem_y > 0 else -1
		_click_path_queue.append(Vector2i(cx, cy))


func _process_movement_pacing(delta: float) -> void:
	if _move_cooldown_sec > 0.0:
		_move_cooldown_sec = maxf(0.0, _move_cooldown_sec - delta)
	if not _can_accept_gameplay_input():
		return
	if _vog_active:
		var pan_dir: Vector2i = _get_held_move_dir()
		if pan_dir != Vector2i.ZERO:
			world_view.pan_vog(pan_dir, delta)
		return
	if _move_cooldown_sec > 0.0:
		return

	var held_dir: Vector2i = _get_held_move_dir()
	if held_dir != Vector2i.ZERO:
		_clear_click_path()
		var cur: Vector2i = world_view.get_local_tile_pos()
		_send_move_to_tile(cur + held_dir)
		_move_cooldown_sec = MOVE_STEP_INTERVAL_SEC
		return

	if not _click_path_queue.is_empty():
		var cur_pos: Vector2i = world_view.get_local_tile_pos()
		if _has_step_origin and cur_pos == _last_step_origin:
			_stuck_step_count += 1
			if _stuck_step_count >= 2:
				_clear_click_path()
				return
		else:
			_stuck_step_count = 0
		_last_step_origin = cur_pos
		_has_step_origin = true
		var next_tile: Vector2i = _click_path_queue.pop_front()
		_send_move_to_tile(next_tile)
		_move_cooldown_sec = MOVE_STEP_INTERVAL_SEC


func _unhandled_input(event: InputEvent) -> void:
	if not _is_input_connected():
		return
	if hud != null and hud.death_modal != null and hud.death_modal.is_modal_open():
		return
	var vp: Viewport = get_viewport()
	var focus_owner: Control = vp.gui_get_focus_owner() if vp != null else null
	if focus_owner is LineEdit or focus_owner is TextEdit:
		if event is InputEventKey:
			var fkev: InputEventKey = event as InputEventKey
			if fkev.pressed and not fkev.echo:
				if fkev.keycode == KEY_F1:
					hud.admin_panel.toggle_panel()
					vp.set_input_as_handled()
				elif fkev.keycode == KEY_ESCAPE:
					focus_owner.release_focus()
					vp.set_input_as_handled()
		elif event is InputEventMouseButton:
			var fmev: InputEventMouseButton = event as InputEventMouseButton
			if fmev.pressed:
				focus_owner.release_focus()
		return

	if event is InputEventKey:
		var kev: InputEventKey = event as InputEventKey
		if not kev.pressed or kev.echo:
			return
		var cur: Vector2i = world_view.get_local_tile_pos()
		match kev.keycode:
			KEY_W, KEY_UP:
				_clear_click_path()
				if not _vog_active:
					_send_move_to_tile(Vector2i(cur.x, cur.y + 1))
					_move_cooldown_sec = MOVE_STEP_INTERVAL_SEC
			KEY_S, KEY_DOWN:
				_clear_click_path()
				if not _vog_active:
					_send_move_to_tile(Vector2i(cur.x, cur.y - 1))
					_move_cooldown_sec = MOVE_STEP_INTERVAL_SEC
			KEY_A, KEY_LEFT:
				_clear_click_path()
				if not _vog_active:
					_send_move_to_tile(Vector2i(cur.x - 1, cur.y))
					_move_cooldown_sec = MOVE_STEP_INTERVAL_SEC
			KEY_D, KEY_RIGHT:
				_clear_click_path()
				if not _vog_active:
					_send_move_to_tile(Vector2i(cur.x + 1, cur.y))
					_move_cooldown_sec = MOVE_STEP_INTERVAL_SEC
			KEY_E:
				_clear_click_path()
				if SettingsScript.get_int("eKeyForRightClick", 0) == 1:
					var m_tile: Vector2i = world_view.screen_to_tile(get_viewport().get_mouse_position())
					_handle_right_click(cur, m_tile)
				else:
					ws_client.send_tile_action("pickup", cur.x, cur.y)
			KEY_Q:
				_clear_click_path()
				ws_client.send_tile_action("drop", cur.x, cur.y)
			KEY_F:
				_clear_click_path()
				var ed: Dictionary = world_view.get_local_entity_data()
				var held_id: int = int(ed.get("held_object_id", 0))
				var hdef: Dictionary = asset_loader.resolve_object(held_id) if (held_id > 0 and asset_loader != null) else {}
				if int(hdef.get("food_value", 0)) > 0:
					ws_client.send_tile_action("eat", cur.x, cur.y)
				else:
					ws_client.send_tile_action("use", cur.x, cur.y)
			KEY_C:
				_clear_click_path()
				ws_client.send_tile_action("swap", cur.x, cur.y)
			KEY_M:
				_clear_click_path()
				var ed_m: Dictionary = world_view.get_local_entity_data()
				if int(ed_m.get("mounted_object_id", 0)) > 0:
					ws_client.send_tile_action("dismount", cur.x, cur.y)
				else:
					ws_client.send_tile_action("mount", cur.x, cur.y)
			KEY_T:
				if hud.recipe_panel != null:
					hud.recipe_panel.toggle_panel()
			KEY_TAB:
				hud.cycle_hint(-1 if kev.shift_pressed else 1)
			KEY_SPACE:
				var paused: bool = world_view.toggle_camera_pause()
				hud.chat_panel.append_chat({
					"speaker_name": "",
					"text": "摄像机已暂停跟随" if paused else "摄像机已恢复跟随",
					"is_system": true,
				})
			KEY_V:
				if _is_admin:
					ws_client.send_admin_cmd("/vog")
			KEY_ENTER, KEY_KP_ENTER:
				hud.chat_panel.focus_input()
			KEY_R:
				hud.social_panel.toggle_panel()
			KEY_F1:
				hud.admin_panel.toggle_panel()
	elif event is InputEventMouseMotion:
		var mmev: InputEventMouseMotion = event as InputEventMouseMotion
		if hud != null and world_view != null:
			hud.set_hover_info(world_view.get_hover_summary(mmev.position))
	elif event is InputEventMouseButton:
		var mev: InputEventMouseButton = event as InputEventMouseButton
		if mev.pressed and not _vog_active:
			var tile: Vector2i = world_view.screen_to_tile(mev.position)
			var cur_tile: Vector2i = world_view.get_local_tile_pos()
			if mev.button_index == MOUSE_BUTTON_RIGHT:
				_handle_right_click(cur_tile, tile)
			elif mev.button_index == MOUSE_BUTTON_LEFT:
				_handle_left_click(cur_tile, tile)


func _handle_left_click(cur_tile: Vector2i, tile: Vector2i) -> void:
	var ed: Dictionary = world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	var hdef: Dictionary = asset_loader.resolve_object(held_id) if (held_id > 0 and asset_loader != null) else {}
	if tile == cur_tile:
		_clear_click_path()
		if held_id > 0:
			if int(hdef.get("food_value", 0)) > 0:
				ws_client.send_tile_action("eat", tile.x, tile.y)
			elif str(hdef.get("clothing", "n")) != "n":
				ws_client.send_tile_action("wear", tile.x, tile.y)
			else:
				ws_client.send_tile_action("use", tile.x, tile.y)
		else:
			ws_client.send_tile_action("unwear", tile.x, tile.y)
		return
	var dist: int = maxi(absi(tile.x - cur_tile.x), absi(tile.y - cur_tile.y))
	var other_eid: int = world_view.get_other_entity_at_tile(tile)
	if other_eid > 0 and dist <= 2 and int(hdef.get("food_value", 0)) > 0:
		_clear_click_path()
		ws_client.send_tile_action("feed", tile.x, tile.y)
		return
	var td: Dictionary = world_view.get_tile_data(tile)
	var target_oid: int = int(td.get("object_id", 0))
	var use_dist: int = maxi(2, int(hdef.get("use_distance", 1)))
	if target_oid > 0 and dist <= use_dist:
		_clear_click_path()
		if held_id > 0:
			ws_client.send_tile_action("use", tile.x, tile.y)
		else:
			var tdef: Dictionary = asset_loader.resolve_object(target_oid) if asset_loader != null else {}
			var ttags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
			if bool(ttags.get("permanent", false)) or bool(ttags.get("blocks_walking", false)):
				ws_client.send_tile_action("use", tile.x, tile.y)
			else:
				ws_client.send_tile_action("pickup", tile.x, tile.y)
		return
	_build_click_path(cur_tile, tile)
	if not _click_path_queue.is_empty() and _move_cooldown_sec <= 0.0:
		_last_step_origin = cur_tile
		_has_step_origin = true
		var first_tile: Vector2i = _click_path_queue.pop_front()
		_send_move_to_tile(first_tile)
		_move_cooldown_sec = MOVE_STEP_INTERVAL_SEC


func _handle_right_click(cur_tile: Vector2i, tile: Vector2i) -> void:
	_clear_click_path()
	var dist: int = maxi(absi(tile.x - cur_tile.x), absi(tile.y - cur_tile.y))
	if dist > 2:
		return
	var ed: Dictionary = world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	var mounted_id: int = int(ed.get("mounted_object_id", 0))
	var td: Dictionary = world_view.get_tile_data(tile)
	var target_oid: int = int(td.get("object_id", 0))
	var tdef: Dictionary = asset_loader.resolve_object(target_oid) if (target_oid > 0 and asset_loader != null) else {}
	var ttags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
	var cont_raw: Variant = td.get("contained_ids", [])
	var cont_cnt: int = 0
	if cont_raw is Array:
		var cont_arr: Array = cont_raw
		cont_cnt = cont_arr.size()
	if held_id > 0 and int(tdef.get("num_slots", 0)) > 0:
		ws_client.send_tile_action("put", tile.x, tile.y)
	elif held_id == 0 and cont_cnt > 0:
		ws_client.send_tile_action("take", tile.x, tile.y)
	elif held_id > 0 and target_oid > 0:
		ws_client.send_tile_action("swap", tile.x, tile.y)
	elif target_oid > 0 and bool(ttags.get("rideable", false)) and mounted_id == 0:
		ws_client.send_tile_action("mount", tile.x, tile.y)
	elif mounted_id > 0:
		ws_client.send_tile_action("dismount", tile.x, tile.y)
	elif held_id > 0:
		ws_client.send_tile_action("drop", tile.x, tile.y)


func _on_login_requested(url: String, identifier: String, key: String) -> void:
	_ping_acc = 0.0
	_last_death_summary = ""
	_is_admin = false
	hud.set_status("正在连接 " + url + " ...")
	var dv: int = asset_loader.data_version if (asset_loader.loaded and asset_loader.data_version > 0) else 441
	ws_client.connect_to_server(url, identifier, key, dv)


func _on_auth_received(msg: Dictionary) -> void:
	if bool(msg.get("ok", false)):
		hud.set_auth_soul_id(msg.get("soul_id", null))
	else:
		hud.set_status("鉴权失败: " + str(msg.get("error_code", "unknown")))


func _on_welcome_received(msg: Dictionary) -> void:
	var eid: int = int(msg.get("player_entity_id", 0))
	_is_admin = str(msg.get("role", "player")) == "admin"
	world_view.local_entity_id = eid
	hud.set_welcome(msg)


func _on_entity_delta(msg: Dictionary) -> void:
	world_view.apply_entity_delta(msg)
	hud.set_player_tile(world_view.get_local_tile_pos())
	var raw_ents: Variant = msg.get("entities", [])
	if raw_ents is Array:
		var ents_arr: Array = raw_ents
		for ev: Variant in ents_arr:
			if ev is Dictionary:
				var ed: Dictionary = ev
				if int(ed.get("entity_id", 0)) == world_view.local_entity_id:
					hud.set_local_entity_info(ed)
					break


const SOCIAL_SLASH_CMDS: PackedStringArray = ["/invite", "/accept", "/decline", "/unrel", "/find", "/rel", "/soul"]


func _on_chat_submitted(text: String) -> void:
	var trimmed: String = text.strip_edges()
	if trimmed.begins_with("/"):
		var normalized: String = trimmed.replace("\t", " ").replace("\n", " ")
		var parts: PackedStringArray = normalized.split(" ", false)
		var cmd: String = parts[0].to_lower()
		var arg1: String = parts[1] if parts.size() > 1 else ""
		if _handle_client_slash_cmd(cmd, arg1):
			return
		if not SOCIAL_SLASH_CMDS.has(cmd) and _is_admin:
			ws_client.send_admin_cmd(trimmed)
			return
	ws_client.send_say_chat(text)


func _handle_client_slash_cmd(cmd: String, arg1: String) -> bool:
	match cmd:
		"/fps":
			hud.toggle_fps()
			return true
		"/ping":
			hud.toggle_ping()
			return true
		"/net":
			hud.toggle_net()
			return true
		"/nochat":
			SettingsScript.set_value("noChat", 1)
			hud.apply_settings_visibility()
			_sys_chat("已屏蔽普通玩家聊天 (/yeschat 恢复)")
			return true
		"/yeschat":
			SettingsScript.set_value("noChat", 0)
			hud.apply_settings_visibility()
			_sys_chat("已恢复显示玩家聊天")
			return true
		"/hideui":
			var cur_h: int = SettingsScript.get_int("hideGameUI", 0)
			SettingsScript.set_value("hideGameUI", 0 if cur_h == 1 else 1)
			hud.apply_settings_visibility()
			return true
		"/blacklist":
			if arg1 == "":
				_sys_chat("用法: /blacklist <玩家名称>")
			else:
				var added: bool = hud.chat_panel.toggle_blacklist(arg1)
				_sys_chat(("已拉黑: " if added else "已移出黑名单: ") + arg1)
			return true
		"/disconnect":
			ws_client.disconnect_from_server()
			hud.show_login_panel("已手动断开连接")
			return true
		"/fam":
			_sys_chat("家族始祖 #%d | 出生坐标可见右上/左下状态" % hud._lineage_eve_id)
			return true
		"/leader", "/follower", "/ally", "/unfollow", "/property", "/order", "/mother", "/die":
			if cmd == "/unfollow":
				ws_client.send_say_chat("/unfol")
				return true
			if cmd == "/leader" and arg1 != "":
				ws_client.send_say_chat("/lead " + arg1)
				return true
			if cmd == "/die":
				_sys_chat("提示: 请确认角色状态或联系管理员使用 /kill")
				return true
			_sys_chat("命令 %s 已记录（如需服务端执行请确保对应关系已建立）" % cmd)
			return true
	return false


func _sys_chat(txt: String) -> void:
	hud.chat_panel.append_chat({"speaker_name": "", "text": txt, "is_system": true})


func _on_chat_event(msg: Dictionary) -> void:
	hud.chat_panel.append_chat(msg)
	world_view.show_entity_chat_bubble(msg)


func _on_admin_resp(msg: Dictionary) -> void:
	hud.admin_panel.append_response(msg)
	if not hud.admin_panel.visible:
		hud.chat_panel.append_chat({
			"speaker_name": "",
			"text": str(msg.get("text", "")),
			"is_system": true,
			"is_error": not bool(msg.get("ok", false)),
			"is_curse": false,
		})


func _on_vog_state(msg: Dictionary) -> void:
	_vog_active = bool(msg.get("enabled", false))
	_clear_click_path()
	hud.set_vog_state(msg)
	world_view.set_vog_state(msg)


func _on_death_received(msg: Dictionary) -> void:
	_clear_click_path()
	var age_yrs: int = int(msg.get("age_years", 0))
	var reason: String = str(msg.get("death_reason", "unknown"))
	_last_death_summary = "角色死亡 (享年 %d 岁, 死因: %s)" % [age_yrs, reason]
	hud.set_status(_last_death_summary)
	hud.show_death_modal(msg)


func _on_death_return_to_login() -> void:
	_clear_click_path()
	if ws_client != null and ws_client.is_connected_ready():
		ws_client.disconnect_from_server()
	world_view.clear_world()


func _on_disconnected(reason: String) -> void:
	_ping_acc = 0.0
	_is_admin = false
	_vog_active = false
	_move_cooldown_sec = 0.0
	_clear_click_path()
	world_view.clear_world()
	if hud.death_modal != null and hud.death_modal.is_modal_open():
		_last_death_summary = ""
		return
	var display_reason: String = "已断开: " + reason
	if _last_death_summary != "":
		if reason == "1000:session_ended":
			display_reason = _last_death_summary
		else:
			display_reason = _last_death_summary + " (" + reason + ")"
		_last_death_summary = ""
	hud.show_login_panel(display_reason)


func _on_protocol_error(err: String) -> void:
	hud.set_status("协议错误: " + err)
