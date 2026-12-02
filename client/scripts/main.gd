class_name OneLifeMain
extends Node2D
## Main scene controller wiring WSClient, AssetBundleLoader, WorldView, AudioManager, and Phase 3B-3 UI panels.

const HEARTBEAT_INTERVAL_SEC: float = 15.0
const MOVE_STEP_INTERVAL_SEC: float = 0.25
const MAX_CLICK_PATH_STEPS: int = 64
const ASTAR_EXPANSION_BUDGET: int = 512
const CLICK_STEP_TIMEOUT_SEC: float = 1.5
const MIN_TARGET_FPS: int = 30
const MAX_TARGET_FPS: int = 240
const SOFTWARE_RENDERER_MAX_FPS: int = 60
const DEFAULT_TARGET_FPS: int = 60
var ws_client: WSClient = null
var asset_loader: AssetBundleLoader = null
var anim_loader: AnimationBundleLoader = null
var audio_manager: AudioManager = null
var world_view: WorldView = null
var hud: HudPanel = null
var update_manager: UpdateManager = null
var _ping_acc: float = 0.0
var _last_death_summary: String = ""
var _last_auth_error: String = ""
var _pending_chat_admin_cmd: String = ""
var _returning_from_death: bool = false
var _is_admin: bool = false
var _force_input_ready: bool = false
var _vog_active: bool = false
var _move_cooldown_sec: float = 0.0
var _click_path_queue: Array[Vector2i] = []
var _pending_step_target: Vector2i = Vector2i.ZERO
var _has_pending_step: bool = false
var _pending_step_wait_sec: float = 0.0

static func _compute_target_fps(refresh_hz: float, adapter_name: String) -> int:
	var base_fps: int = roundi(refresh_hz) if refresh_hz > 0.0 else DEFAULT_TARGET_FPS
	var clamped: int = clampi(base_fps, MIN_TARGET_FPS, MAX_TARGET_FPS)
	var lower_adapter: String = adapter_name.to_lower()
	if lower_adapter.contains("llvmpipe") or lower_adapter.contains("softpipe") or lower_adapter.contains("swiftshader"):
		return mini(clamped, SOFTWARE_RENDERER_MAX_FPS)
	return clamped

func _compute_auto_fps() -> int:
	var refresh_hz: float = DisplayServer.screen_get_refresh_rate()
	var adapter_name: String = RenderingServer.get_video_adapter_name()
	return _compute_target_fps(refresh_hz, adapter_name)

func _ready() -> void:
	var _patch_loaded: bool = UpdateManager.apply_startup_patches()
	var auto_fps: int = _compute_auto_fps()
	ClientSettings.apply_runtime(auto_fps)

	asset_loader = AssetBundleLoader.new()
	var cat_path: String = UpdateManager.resolve_asset_path("client_catalog.msgpack", "res://assets")
	if FileAccess.file_exists(cat_path):
		var cat_res: Dictionary = asset_loader.load_catalog(cat_path, "res://assets")
		if not bool(cat_res.get("ok", false)):
			push_error("Main: failed to load catalog (%s): %s" % [cat_path, str(cat_res.get("error", "unknown"))])
	else:
		push_warning("Main: catalog file not found: %s" % cat_path)
	UiTheme.configure_assets_root(asset_loader.get_assets_root())

	anim_loader = AnimationBundleLoader.new()
	var anim_path: String = UpdateManager.resolve_asset_path("client_animations.msgpack", "res://assets")
	asset_loader.register_animations_hook(anim_path)
	if FileAccess.file_exists(anim_path):
		var anim_res: Dictionary = anim_loader.load_animations(anim_path)
		if not bool(anim_res.get("ok", false)):
			push_warning("Main: failed to load animations (%s): %s" % [anim_path, str(anim_res.get("error", "unknown"))])
	else:
		push_warning("Main: animations bundle not found: %s" % anim_path)

	audio_manager = AudioManager.new()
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

	var _e: int = 0
	_e = hud.login_requested.connect(_on_login_requested)
	_e = hud.mute_toggled.connect(audio_manager.set_muted)
	if is_instance_valid(hud.chat_panel):
		_e = hud.chat_panel.chat_submitted.connect(_on_chat_submitted)
	if is_instance_valid(hud.social_panel):
		_e = hud.social_panel.social_cmd_requested.connect(ws_client.send_social_cmd)
	if is_instance_valid(hud.admin_panel):
		_e = hud.admin_panel.admin_cmd_requested.connect(ws_client.send_admin_cmd)
	if is_instance_valid(hud.death_modal):
		_e = hud.death_modal.return_to_login_requested.connect(_on_death_return_to_login)
	_e = hud.cancel_login_requested.connect(_on_disconnect_requested)
	_e = hud.quit_game_requested.connect(_on_quit_game_requested)
	if is_instance_valid(hud.settings_page):
		_e = hud.settings_page.settings_applied.connect(audio_manager.sync_from_settings)
		_e = hud.settings_page.disconnect_requested.connect(_on_disconnect_requested)
		_e = hud.settings_page.quit_game_requested.connect(_on_quit_game_requested)

	_e = ws_client.auth_received.connect(_on_auth_received)
	_e = ws_client.welcome_received.connect(_on_welcome_received)
	_e = ws_client.chunk_delta_received.connect(world_view.apply_chunk_delta)
	_e = ws_client.entity_delta_received.connect(_on_entity_delta)
	_e = ws_client.stats_received.connect(hud.update_stats)
	_e = ws_client.death_received.connect(_on_death_received)
	_e = ws_client.soul_awaken_received.connect(hud.set_soul_awaken)
	if is_instance_valid(hud.social_panel):
		_e = ws_client.social_invite_received.connect(hud.social_panel.show_invite)
		_e = ws_client.social_update_received.connect(hud.social_panel.update_social)
	_e = ws_client.chat_event_received.connect(_on_chat_event)
	_e = ws_client.admin_resp_received.connect(_on_admin_resp)
	_e = ws_client.vog_state_received.connect(_on_vog_state)
	_e = ws_client.disconnected.connect(_on_disconnected)
	_e = ws_client.protocol_error.connect(_on_protocol_error)
	_e = ws_client.pong_received.connect(_on_pong_received)

	update_manager = UpdateManager.new()
	add_child(update_manager)
	_e = update_manager.update_available.connect(_on_update_available)
	_e = update_manager.update_check_failed.connect(_on_update_check_failed)
	_e = update_manager.update_progress.connect(_on_update_progress)
	_e = update_manager.update_completed.connect(_on_update_completed)
	_e = update_manager.update_failed.connect(_on_update_failed)
	if is_instance_valid(hud.update_modal):
		_e = hud.update_modal.update_confirmed.connect(update_manager.start_incremental_update)
		_e = hud.update_modal.update_cancelled.connect(update_manager.cancel_update)
		_e = hud.update_modal.restart_requested.connect(_on_update_restart_requested)
	if DisplayServer.get_name() != "headless":
		update_manager.check_for_updates(false)

func _on_disconnect_requested() -> void:
	if is_instance_valid(ws_client):
		ws_client.disconnect_from_server("user_disconnect")

func _on_quit_game_requested() -> void:
	if is_instance_valid(ws_client):
		ws_client.disconnect_from_server("client_quit")
	var tree: SceneTree = get_tree()
	if tree != null:
		tree.quit()

func _process(delta: float) -> void:
	if is_instance_valid(hud):
		hud.tick_debug_overlay(delta)
	if is_instance_valid(ws_client):
		ws_client.poll_network()
		if ws_client.is_connected_ready():
			_ping_acc += delta
			if _ping_acc >= HEARTBEAT_INTERVAL_SEC:
				_ping_acc = 0.0
				var _ping_ok: bool = ws_client.send_ping()
	_process_movement_pacing(delta)

func _input(event: InputEvent) -> void:
	if event is InputEventKey:
		var kev: InputEventKey = event as InputEventKey
		if kev.pressed and not kev.echo and kev.keycode == KEY_ESCAPE:
			var vp: Viewport = get_viewport()
			var focus_owner: Control = vp.gui_get_focus_owner() if vp != null else null
			if focus_owner is LineEdit or focus_owner is TextEdit:
				focus_owner.release_focus()
				if vp != null:
					vp.set_input_as_handled()
				return
			if is_instance_valid(hud):
				if hud.close_active_secondary_modal():
					if vp != null:
						vp.set_input_as_handled()
					return
				var death_open: bool = is_instance_valid(hud.death_modal) and hud.death_modal.is_modal_open()
				if _is_input_connected() and not death_open:
					_clear_click_path()
					hud.open_settings_modal()
					if vp != null:
						vp.set_input_as_handled()
	elif event is InputEventMouseMotion:
		if is_instance_valid(hud):
			var vp_m: Viewport = get_viewport()
			var hovered: Control = vp_m.gui_get_hovered_control() if vp_m != null else null
			if hovered != null or hud.is_blocking_modal_open():
				hud.set_hover_info("")

func _is_input_connected() -> bool:
	return _force_input_ready or (is_instance_valid(ws_client) and ws_client.is_connected_ready())

func _has_text_focus() -> bool:
	var vp: Viewport = get_viewport()
	var focus_owner: Control = vp.gui_get_focus_owner() if vp != null else null
	return focus_owner is LineEdit or focus_owner is TextEdit

func _can_accept_gameplay_input() -> bool:
	if not _is_input_connected():
		return false
	if is_instance_valid(hud) and hud.is_blocking_modal_open():
		return false
	if _has_text_focus():
		return false
	return true

func _clear_click_path() -> void:
	_click_path_queue.clear()
	_has_pending_step = false
	_pending_step_wait_sec = 0.0

func _get_held_move_dir(allow_diagonal: bool = false) -> Vector2i:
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
	if not allow_diagonal and dx != 0 and dy != 0:
		dy = 0
	return Vector2i(dx, dy)

func _send_move_to_tile(tile: Vector2i) -> void:
	if is_instance_valid(ws_client):
		var _sent: bool = ws_client.send_move(tile.x, tile.y)

func _build_click_path(start: Vector2i, goal: Vector2i) -> void:
	_clear_click_path()
	if start == goal:
		return
	var goal_walkable: bool = (not is_instance_valid(world_view)) or world_view.is_tile_walkable(goal)
	var start_h: int = absi(goal.x - start.x) + absi(goal.y - start.y)
	if not goal_walkable and start_h <= 1:
		return
	var open_list: Array[Vector2i] = [start]
	var open_set: Dictionary = {start: true}
	var came_from: Dictionary = {}
	var g_score: Dictionary = {start: 0}
	var f_score: Dictionary = {start: start_h}
	var closed: Dictionary = {}
	var dirs: Array[Vector2i] = [Vector2i(1, 0), Vector2i(-1, 0), Vector2i(0, 1), Vector2i(0, -1)]
	var expanded: int = 0
	var found: bool = false
	var best_node: Vector2i = start
	var best_h: int = start_h
	while not open_list.is_empty() and expanded < ASTAR_EXPANSION_BUDGET:
		var best_idx: int = 0
		var best_f: int = int(f_score.get(open_list[0], 999999))
		for i: int in range(1, open_list.size()):
			var cf: int = int(f_score.get(open_list[i], 999999))
			if cf < best_f:
				best_f = cf
				best_idx = i
		var cur: Vector2i = open_list[best_idx]
		open_list.remove_at(best_idx)
		var _erased_open: bool = open_set.erase(cur)
		var cur_h: int = absi(goal.x - cur.x) + absi(goal.y - cur.y)
		if cur != start and cur_h < best_h:
			best_h = cur_h
			best_node = cur
		if goal_walkable and cur == goal:
			found = true
			best_node = cur
			break
		if not goal_walkable and cur_h == 1:
			found = true
			best_node = cur
			break
		closed[cur] = true
		expanded += 1
		var cur_g: int = int(g_score.get(cur, 0))
		if cur_g >= MAX_CLICK_PATH_STEPS:
			continue
		for d: Vector2i in dirs:
			var nxt: Vector2i = cur + d
			if closed.has(nxt):
				continue
			if is_instance_valid(world_view) and not world_view.is_tile_walkable(nxt):
				continue
			var tent_g: int = cur_g + 1
			if not g_score.has(nxt) or tent_g < int(g_score[nxt]):
				came_from[nxt] = cur
				g_score[nxt] = tent_g
				f_score[nxt] = tent_g + absi(goal.x - nxt.x) + absi(goal.y - nxt.y)
				if not open_set.has(nxt):
					open_set[nxt] = true
					open_list.append(nxt)

	var target_node: Vector2i = goal if (found and goal_walkable) else best_node
	if target_node == start:
		return
	var rev: Array[Vector2i] = []
	var node: Vector2i = target_node
	while node != start and came_from.has(node):
		rev.append(node)
		node = came_from[node]
	rev.reverse()
	for step_tile: Vector2i in rev:
		if _click_path_queue.size() >= MAX_CLICK_PATH_STEPS:
			break
		_click_path_queue.append(step_tile)

func _effective_move_step_interval() -> float:
	var age_mult: float = 1.0
	if is_instance_valid(world_view):
		var ed: Dictionary = world_view.get_local_entity_data()
		var age: float = float(ed.get("age", 20.0))
		if age < 3.0:
			age_mult = 0.6 + 0.1 * maxf(0.0, age)
		elif age < 14.0:
			age_mult = 0.9 + 0.1 * ((age - 3.0) / 11.0)
		elif age > 45.0:
			age_mult = maxf(0.75, 1.0 - 0.25 * ((age - 45.0) / 15.0))
		if int(ed.get("mounted_object_id", 0)) > 0:
			age_mult *= 1.5
	return MOVE_STEP_INTERVAL_SEC / maxf(0.5, age_mult)

func _process_movement_pacing(delta: float) -> void:
	if _move_cooldown_sec > 0.0:
		_move_cooldown_sec = maxf(0.0, _move_cooldown_sec - delta)
	if not _can_accept_gameplay_input() or not is_instance_valid(world_view):
		return
	if _vog_active:
		var pan_dir: Vector2i = _get_held_move_dir(true)
		if pan_dir != Vector2i.ZERO:
			world_view.pan_vog(pan_dir, delta)
		return

	if _has_pending_step:
		var cur_pos: Vector2i = world_view.get_local_tile_pos()
		if cur_pos == _pending_step_target:
			_has_pending_step = false
			_pending_step_wait_sec = 0.0
		else:
			_pending_step_wait_sec += delta
			if _pending_step_wait_sec >= CLICK_STEP_TIMEOUT_SEC:
				_clear_click_path()
				return

	if _move_cooldown_sec > 0.0:
		return

	var held_dir: Vector2i = _get_held_move_dir(false)
	if held_dir != Vector2i.ZERO:
		_clear_click_path()
		var cur: Vector2i = world_view.get_local_tile_pos()
		_send_move_to_tile(cur + held_dir)
		_move_cooldown_sec = _effective_move_step_interval()
		return

	if not _has_pending_step and not _click_path_queue.is_empty():
		var next_tile: Vector2i = _click_path_queue.pop_front()
		if not world_view.is_tile_walkable(next_tile):
			_clear_click_path()
			return
		_pending_step_target = next_tile
		_has_pending_step = true
		_pending_step_wait_sec = 0.0
		_send_move_to_tile(next_tile)
		_move_cooldown_sec = _effective_move_step_interval()

func _unhandled_input(event: InputEvent) -> void:
	if not _is_input_connected():
		return
	if is_instance_valid(hud) and is_instance_valid(hud.death_modal) and hud.death_modal.is_modal_open():
		return
	var vp: Viewport = get_viewport()
	var focus_owner: Control = vp.gui_get_focus_owner() if vp != null else null
	if focus_owner is LineEdit or focus_owner is TextEdit:
		if event is InputEventKey:
			var fkev: InputEventKey = event as InputEventKey
			if fkev.pressed and not fkev.echo and fkev.keycode == KEY_F1 and _is_admin:
				if is_instance_valid(hud):
					hud.toggle_exclusive_panel("admin")
				if vp != null:
					vp.set_input_as_handled()
		elif event is InputEventMouseButton:
			var fmev: InputEventMouseButton = event as InputEventMouseButton
			if fmev.pressed:
				focus_owner.release_focus()
		return
	if is_instance_valid(hud) and hud.is_blocking_modal_open():
		var settings_open: bool = is_instance_valid(hud.settings_page) and hud.settings_page.visible
		if not settings_open and event is InputEventKey:
			var mkev: InputEventKey = event as InputEventKey
			if mkev.pressed and not mkev.echo and not mkev.ctrl_pressed and not mkev.alt_pressed and not mkev.meta_pressed:
				if mkev.keycode == KEY_T:
					hud.toggle_exclusive_panel("recipe")
				elif mkev.keycode == KEY_R:
					hud.toggle_exclusive_panel("social")
				elif mkev.keycode == KEY_F1 and _is_admin:
					hud.toggle_exclusive_panel("admin")
		return

	if not is_instance_valid(world_view):
		return

	if event is InputEventKey:
		var kev: InputEventKey = event as InputEventKey
		if not kev.pressed or kev.echo or kev.ctrl_pressed or kev.alt_pressed or kev.meta_pressed:
			return
		var cur: Vector2i = world_view.get_local_tile_pos()
		match kev.keycode:
			KEY_W, KEY_UP:
				_clear_click_path()
				if not _vog_active and _move_cooldown_sec <= 0.0:
					_send_move_to_tile(Vector2i(cur.x, cur.y + 1))
					_move_cooldown_sec = _effective_move_step_interval()
			KEY_S, KEY_DOWN:
				_clear_click_path()
				if not _vog_active and _move_cooldown_sec <= 0.0:
					_send_move_to_tile(Vector2i(cur.x, cur.y - 1))
					_move_cooldown_sec = _effective_move_step_interval()
			KEY_A, KEY_LEFT:
				_clear_click_path()
				if not _vog_active and _move_cooldown_sec <= 0.0:
					_send_move_to_tile(Vector2i(cur.x - 1, cur.y))
					_move_cooldown_sec = _effective_move_step_interval()
			KEY_D, KEY_RIGHT:
				_clear_click_path()
				if not _vog_active and _move_cooldown_sec <= 0.0:
					_send_move_to_tile(Vector2i(cur.x + 1, cur.y))
					_move_cooldown_sec = _effective_move_step_interval()
			KEY_E:
				_clear_click_path()
				if ClientSettings.get_int("eKeyForRightClick", 0) == 1:
					if vp != null:
						var m_tile: Vector2i = world_view.screen_to_tile(vp.get_mouse_position())
						_handle_right_click(cur, m_tile)
				elif is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_tile_action("pickup", cur.x, cur.y)
			KEY_Q:
				_clear_click_path()
				if is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_tile_action("drop", cur.x, cur.y)
			KEY_F:
				_clear_click_path()
				var ed: Dictionary = world_view.get_local_entity_data()
				var held_id: int = int(ed.get("held_object_id", 0))
				var hdef: Dictionary = asset_loader.resolve_object(held_id) if (held_id > 0 and asset_loader != null) else {}
				if int(hdef.get("food_value", 0)) > 0:
					if is_instance_valid(ws_client):
						var _ok: bool = ws_client.send_tile_action("eat", cur.x, cur.y)
					world_view.play_local_action_feedback("eat", held_id)
				else:
					if is_instance_valid(ws_client):
						var _ok: bool = ws_client.send_tile_action("use", cur.x, cur.y)
					world_view.play_local_action_feedback("use", held_id)
			KEY_C:
				_clear_click_path()
				if is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_tile_action("swap", cur.x, cur.y)
			KEY_M:
				_clear_click_path()
				var ed_m: Dictionary = world_view.get_local_entity_data()
				if is_instance_valid(ws_client):
					if int(ed_m.get("mounted_object_id", 0)) > 0:
						var _ok: bool = ws_client.send_tile_action("dismount", cur.x, cur.y)
					else:
						var _ok: bool = ws_client.send_tile_action("mount", cur.x, cur.y)
			KEY_T:
				if is_instance_valid(hud):
					hud.toggle_exclusive_panel("recipe")
			KEY_TAB:
				if is_instance_valid(hud):
					hud.cycle_hint(-1 if kev.shift_pressed else 1)
			KEY_SPACE:
				var paused: bool = world_view.toggle_camera_pause()
				_sys_chat("摄像机已暂停跟随" if paused else "摄像机已恢复跟随")
			KEY_V:
				if _is_admin and is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_admin_cmd("/vog")
			KEY_ENTER, KEY_KP_ENTER:
				if is_instance_valid(hud) and is_instance_valid(hud.chat_panel):
					hud.chat_panel.focus_input()
			KEY_R:
				if is_instance_valid(hud):
					hud.toggle_exclusive_panel("social")
			KEY_F1:
				if _is_admin and is_instance_valid(hud):
					hud.toggle_exclusive_panel("admin")
	elif event is InputEventMouseMotion:
		var mmev: InputEventMouseMotion = event as InputEventMouseMotion
		if is_instance_valid(hud):
			hud.set_hover_info(world_view.get_hover_summary(mmev.position))
	elif event is InputEventMouseButton:
		var mev: InputEventMouseButton = event as InputEventMouseButton
		if mev.pressed:
			if mev.button_index == MOUSE_BUTTON_WHEEL_UP:
				world_view.adjust_zoom(0.1)
				return
			if mev.button_index == MOUSE_BUTTON_WHEEL_DOWN:
				world_view.adjust_zoom(-0.1)
				return
			if not _vog_active:
				var tile: Vector2i = world_view.screen_to_tile(mev.position)
				var cur_tile: Vector2i = world_view.get_local_tile_pos()
				if mev.button_index == MOUSE_BUTTON_RIGHT:
					_handle_right_click(cur_tile, tile)
				elif mev.button_index == MOUSE_BUTTON_LEFT:
					_handle_left_click(cur_tile, tile)

func _handle_left_click(cur_tile: Vector2i, tile: Vector2i) -> void:
	if not is_instance_valid(world_view):
		return
	var ed: Dictionary = world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	var held_player_id: int = int(ed.get("held_player_id", 0))
	var hdef: Dictionary = asset_loader.resolve_object(held_id) if (held_id > 0 and asset_loader != null) else {}
	if tile == cur_tile:
		_clear_click_path()
		if held_id > 0:
			if int(hdef.get("food_value", 0)) > 0:
				if is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_tile_action("eat", tile.x, tile.y)
				world_view.play_local_action_feedback("eat", held_id)
			elif str(hdef.get("clothing", "n")) != "n":
				if is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_tile_action("wear", tile.x, tile.y)
			else:
				if is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_tile_action("use", tile.x, tile.y)
		elif held_player_id == 0 and is_instance_valid(ws_client):
			var _ok: bool = ws_client.send_tile_action("unwear", tile.x, tile.y)
		return
	var dist: int = maxi(absi(tile.x - cur_tile.x), absi(tile.y - cur_tile.y))
	var other_eid: int = world_view.get_other_entity_at_tile(tile)
	if other_eid > 0 and dist <= 2:
		if int(hdef.get("food_value", 0)) > 0:
			_clear_click_path()
			if is_instance_valid(ws_client):
				var _ok: bool = ws_client.send_tile_action("feed", tile.x, tile.y)
			world_view.play_local_action_feedback("feed", held_id)
			return
		elif held_id == 0 and held_player_id == 0 and world_view.get_pickupable_baby_at_tile(tile) > 0:
			_clear_click_path()
			if is_instance_valid(ws_client):
				var _ok: bool = ws_client.send_tile_action("pickup", tile.x, tile.y)
			return
	var td: Dictionary = world_view.get_tile_data(tile)
	var target_oid: int = int(td.get("object_id", 0))
	var use_dist: int = maxi(2, int(hdef.get("use_distance", 1)))
	if target_oid > 0 and dist <= use_dist:
		_clear_click_path()
		if held_id > 0:
			if is_instance_valid(ws_client):
				var _ok: bool = ws_client.send_tile_action("use", tile.x, tile.y)
			world_view.play_local_action_feedback("use", held_id)
		else:
			var tdef: Dictionary = asset_loader.resolve_object(target_oid) if asset_loader != null else {}
			var ttags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
			if is_instance_valid(ws_client):
				if bool(ttags.get("permanent", false)) or bool(ttags.get("blocks_walking", false)):
					var _ok: bool = ws_client.send_tile_action("use", tile.x, tile.y)
				else:
					var _ok: bool = ws_client.send_tile_action("pickup", tile.x, tile.y)
		return
	_build_click_path(cur_tile, tile)
	if not _click_path_queue.is_empty() and _move_cooldown_sec <= 0.0:
		var first_tile: Vector2i = _click_path_queue.pop_front()
		_pending_step_target = first_tile
		_has_pending_step = true
		_pending_step_wait_sec = 0.0
		_send_move_to_tile(first_tile)
		_move_cooldown_sec = _effective_move_step_interval()

func _handle_right_click(cur_tile: Vector2i, tile: Vector2i) -> void:
	_clear_click_path()
	if not is_instance_valid(world_view) or not is_instance_valid(ws_client):
		return
	var dist: int = maxi(absi(tile.x - cur_tile.x), absi(tile.y - cur_tile.y))
	if dist > 2:
		return
	var ed: Dictionary = world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	var held_player_id: int = int(ed.get("held_player_id", 0))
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
	var _ok: bool = false
	if held_player_id > 0:
		_ok = ws_client.send_tile_action("drop", tile.x, tile.y)
	elif held_id > 0 and int(tdef.get("num_slots", 0)) > 0:
		_ok = ws_client.send_tile_action("put", tile.x, tile.y)
	elif held_id == 0 and cont_cnt > 0:
		_ok = ws_client.send_tile_action("take", tile.x, tile.y)
	elif held_id > 0 and target_oid > 0:
		_ok = ws_client.send_tile_action("swap", tile.x, tile.y)
	elif target_oid > 0 and bool(ttags.get("rideable", false)) and mounted_id == 0:
		_ok = ws_client.send_tile_action("mount", tile.x, tile.y)
	elif mounted_id > 0:
		_ok = ws_client.send_tile_action("dismount", tile.x, tile.y)
	elif held_id > 0:
		_ok = ws_client.send_tile_action("drop", tile.x, tile.y)

func _on_login_requested(url: String, identifier: String, key: String) -> void:
	_ping_acc = 0.0
	_last_death_summary = ""
	_last_auth_error = ""
	_pending_chat_admin_cmd = ""
	_returning_from_death = false
	_is_admin = false
	_vog_active = false
	_move_cooldown_sec = 0.0
	_clear_click_path()
	if is_instance_valid(hud):
		hud.set_status("正在连接 " + url + " ...")
		hud.set_net_status("connecting")
	var dv: int = asset_loader.data_version if (asset_loader != null and asset_loader.loaded and asset_loader.data_version > 0) else 441
	if is_instance_valid(ws_client):
		var err: int = ws_client.connect_to_server(url, identifier, key, dv)
		if err != OK and is_instance_valid(hud):
			var conn_err: String = "连接失败 (错误码 %d)" % err
			hud.set_status(conn_err)
			hud.set_login_busy(false)
			hud.set_login_feedback(conn_err, true)

func _on_auth_received(msg: Dictionary) -> void:
	if not is_instance_valid(hud):
		return
	if bool(msg.get("ok", false)):
		hud.set_auth_soul_id(msg.get("soul_id", null))
		hud.set_net_status("authed")
	else:
		var err_code: String = str(msg.get("error_code", "unknown"))
		var err_msg: String = str(msg.get("message", "")).strip_edges()
		var auth_err: String = ("鉴权失败: " + err_msg) if err_msg != "" else ("鉴权失败: " + err_code)
		_last_auth_error = auth_err
		hud.set_status(auth_err)
		hud.set_net_status("auth_failed")
		hud.set_login_busy(false)
		hud.set_login_feedback(auth_err, true)
		if err_code == "version_mismatch" or err_code == "client_outdated":
			if is_instance_valid(hud.update_modal):
				hud.update_modal.show_outdated_fallback(auth_err)
			if is_instance_valid(update_manager):
				update_manager.check_for_updates(true)

func _on_welcome_received(msg: Dictionary) -> void:
	var eid: int = int(msg.get("player_entity_id", 0))
	_is_admin = str(msg.get("role", "player")) == "admin"
	if is_instance_valid(world_view):
		world_view.local_entity_id = eid
	if is_instance_valid(hud):
		hud.set_welcome(msg)
		hud.set_net_status("ready")
	if is_instance_valid(ws_client):
		var _p: bool = ws_client.send_ping()

func _on_entity_delta(msg: Dictionary) -> void:
	if not is_instance_valid(world_view):
		return
	world_view.apply_entity_delta(msg)
	if is_instance_valid(hud):
		hud.set_player_tile(world_view.get_local_tile_pos())
	var raw_ents: Variant = msg.get("entities", [])
	if raw_ents is Array:
		var ents_arr: Array = raw_ents
		for ev: Variant in ents_arr:
			if ev is Dictionary:
				var ed: Dictionary = ev
				if int(ed.get("entity_id", 0)) == world_view.local_entity_id:
					if is_instance_valid(hud):
						hud.set_local_entity_info(ed)
					break

const ADMIN_SLASH_CMDS: PackedStringArray = [
	"/help", "/who", "/pos", "/tp", "/summon", "/spawn", "/age", "/say", "/kick", "/ban", "/unban", "/vog"
]

func _on_chat_submitted(text: String) -> void:
	var trimmed: String = text.strip_edges()
	if trimmed.begins_with("/"):
		var normalized: String = trimmed.replace("\t", " ").replace("\n", " ")
		var space_idx: int = normalized.find(" ")
		var cmd: String = (normalized.substr(0, space_idx) if space_idx >= 0 else normalized).to_lower()
		var full_arg: String = normalized.substr(space_idx + 1).strip_edges() if space_idx >= 0 else ""
		if _handle_client_slash_cmd(cmd, full_arg):
			return
		if _is_admin and ADMIN_SLASH_CMDS.has(cmd):
			if AdminPanel.DANGEROUS_CMDS.has(cmd):
				if _pending_chat_admin_cmd != trimmed:
					_pending_chat_admin_cmd = trimmed
					_sys_chat("高危管理命令确认: 请再次输入相同命令以执行 -> " + trimmed)
					return
			_pending_chat_admin_cmd = ""
			if is_instance_valid(ws_client):
				var _ok: bool = ws_client.send_admin_cmd(trimmed)
			return
	if is_instance_valid(ws_client):
		var _sent: bool = ws_client.send_say_chat(text)

func _handle_client_slash_cmd(cmd: String, arg: String) -> bool:
	match cmd:
		"/fps":
			if is_instance_valid(hud):
				hud.toggle_fps()
			return true
		"/ping":
			if is_instance_valid(hud):
				hud.toggle_ping()
			return true
		"/net":
			if is_instance_valid(hud):
				hud.toggle_net()
			return true
		"/nochat":
			ClientSettings.set_value("noChat", 1)
			if is_instance_valid(hud):
				hud.apply_settings_visibility()
			_sys_chat("已屏蔽普通玩家聊天 (/yeschat 恢复)")
			return true
		"/yeschat":
			ClientSettings.set_value("noChat", 0)
			if is_instance_valid(hud):
				hud.apply_settings_visibility()
			_sys_chat("已恢复显示玩家聊天")
			return true
		"/hideui":
			var cur_h: int = ClientSettings.get_int("hideGameUI", 0)
			ClientSettings.set_value("hideGameUI", 0 if cur_h == 1 else 1)
			if is_instance_valid(hud):
				hud.apply_settings_visibility()
			return true
		"/blacklist":
			if arg == "":
				_sys_chat("用法: /blacklist <玩家名称>")
			elif is_instance_valid(hud) and is_instance_valid(hud.chat_panel):
				var added: bool = hud.chat_panel.toggle_blacklist(arg)
				_sys_chat(("已拉黑: " if added else "已移出黑名单: ") + arg)
			return true
		"/disconnect":
			if is_instance_valid(ws_client):
				ws_client.disconnect_from_server("user_disconnect")
			if is_instance_valid(hud):
				hud.show_login_panel("已手动断开连接")
			return true
		"/fam":
			var eve_id: int = hud.get_lineage_eve_id() if is_instance_valid(hud) else 0
			_sys_chat("家族始祖 #%d | 出生坐标可见右上/左下状态" % eve_id)
			return true
		"/unfollow":
			if is_instance_valid(ws_client):
				var _ok: bool = ws_client.send_say_chat("/unfol")
			return true
		"/leader":
			if arg != "" and is_instance_valid(ws_client):
				var _ok: bool = ws_client.send_say_chat("/lead " + arg)
				return true
			return false
	return false

func _sys_chat(txt: String) -> void:
	if is_instance_valid(hud) and is_instance_valid(hud.chat_panel):
		hud.chat_panel.append_chat({"speaker_name": "", "text": txt, "is_system": true})

func _on_chat_event(msg: Dictionary) -> void:
	var blocked: bool = false
	if is_instance_valid(hud) and is_instance_valid(hud.chat_panel):
		blocked = hud.chat_panel.is_message_blocked(msg)
		hud.chat_panel.append_chat(msg)
	if not blocked and is_instance_valid(world_view):
		world_view.show_entity_chat_bubble(msg)

func _on_admin_resp(msg: Dictionary) -> void:
	if not is_instance_valid(hud):
		return
	if is_instance_valid(hud.admin_panel):
		hud.admin_panel.append_response(msg)
		if not hud.admin_panel.visible and is_instance_valid(hud.chat_panel):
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
	if is_instance_valid(hud):
		hud.set_vog_state(msg)
	if is_instance_valid(world_view):
		world_view.set_vog_state(msg)

func _on_death_received(msg: Dictionary) -> void:
	_clear_click_path()
	var age_yrs: int = int(msg.get("age_years", 0))
	var raw_reason: String = str(msg.get("death_reason", "unknown"))
	var reason_lbl: String = str(DeathModal.REASON_LABELS.get(raw_reason, raw_reason))
	_last_death_summary = "角色死亡 (享年 %d 岁, 死因: %s)" % [age_yrs, reason_lbl]
	if is_instance_valid(hud):
		hud.set_status(_last_death_summary)
		hud.show_death_modal(msg)

func _on_death_return_to_login() -> void:
	_clear_click_path()
	if is_instance_valid(ws_client) and ws_client.get_state() != WSClient.State.DISCONNECTED:
		_returning_from_death = true
		ws_client.disconnect_from_server("death_return_to_login")
	else:
		_returning_from_death = false
	if is_instance_valid(world_view):
		world_view.clear_world()

func _on_disconnected(reason: String) -> void:
	_ping_acc = 0.0
	_is_admin = false
	_vog_active = false
	_move_cooldown_sec = 0.0
	_clear_click_path()
	if is_instance_valid(hud):
		hud.set_net_status("disconnected")
	if _returning_from_death:
		_returning_from_death = false
		_last_death_summary = ""
		if is_instance_valid(world_view):
			world_view.clear_world()
		return
	if is_instance_valid(hud) and is_instance_valid(hud.death_modal) and hud.death_modal.is_modal_open():
		_last_death_summary = ""
		return
	if is_instance_valid(world_view):
		world_view.clear_world()
	_pending_chat_admin_cmd = ""
	var display_reason: String = "已断开: " + reason
	if _last_auth_error != "":
		display_reason = _last_auth_error
		_last_auth_error = ""
	elif _last_death_summary != "":
		if reason == "1000:session_ended":
			display_reason = _last_death_summary
		else:
			display_reason = _last_death_summary + " (" + reason + ")"
		_last_death_summary = ""
	if is_instance_valid(hud):
		hud.show_login_panel(display_reason)

func _on_protocol_error(err: String) -> void:
	if is_instance_valid(hud):
		hud.set_status("协议错误: " + err)

func _on_pong_received(msg: Dictionary) -> void:
	var sent_ms: int = int(msg.get("client_ts_ms", 0))
	if sent_ms > 0 and is_instance_valid(hud):
		hud.set_ping_ms(maxi(0, Time.get_ticks_msec() - sent_ms))

func _on_update_available(plan: Dictionary) -> void:
	if is_instance_valid(hud) and is_instance_valid(hud.update_modal):
		hud.update_modal.show_update_plan(plan)

func _on_update_check_failed(err_msg: String) -> void:
	if is_instance_valid(hud) and is_instance_valid(hud.update_modal) and hud.update_modal.is_modal_open():
		hud.update_modal.set_error(err_msg)

func _on_update_progress(done_bytes: int, total_bytes: int, done_files: int, total_files: int, current_file: String) -> void:
	if is_instance_valid(hud) and is_instance_valid(hud.update_modal):
		hud.update_modal.set_progress(done_bytes, total_bytes, done_files, total_files, current_file)

func _on_update_completed(needs_restart: bool) -> void:
	if is_instance_valid(hud) and is_instance_valid(hud.update_modal):
		hud.update_modal.set_completed(needs_restart)

func _on_update_failed(err_msg: String) -> void:
	if is_instance_valid(hud) and is_instance_valid(hud.update_modal):
		hud.update_modal.set_error(err_msg)

func _on_update_restart_requested() -> void:
	OS.set_restart_on_exit(true)
	_on_quit_game_requested()
