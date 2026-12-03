class_name OneLifeMain
extends Node2D
## Main scene controller wiring WSClient, AssetBundleLoader, WorldView, AudioManager, and Phase 3B-3 UI panels.

const HEARTBEAT_INTERVAL_SEC: float = 15.0
const MOVE_STEP_INTERVAL_SEC: float = 0.25
const MAX_CLICK_PATH_STEPS: int = 64
const ASTAR_EXPANSION_BUDGET: int = 512
const CLICK_STEP_TIMEOUT_SEC: float = 0.45
const MAX_IN_FLIGHT_STEPS: int = 2
const PREDICTION_SNAP_DIST: float = 2.5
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
var _predicted_tile: Vector2i = Vector2i.ZERO
var _has_predicted_tile: bool = false
var _in_flight_steps: Array[Vector2i] = []
var _in_flight_wait_sec: float = 0.0
var _pending_use: Dictionary = {}
var _last_move_dir: Vector2i = Vector2i(1, 0)
const HEAL_ITEM_IDS: PackedInt32Array = [192, 1126, 1378, 1389]
const HEAL_ITEM_KEYWORDS: PackedStringArray = [
	"bandage", "sterile", "sterile wool pad", "无菌羊毛垫", "salve", "poultice", "sanitary pad", "gauze pad", "绷带", "药膏"
]
const HEAL_ITEM_EXCLUDED_KEYWORDS: PackedStringArray = [
	"dirty", "bloody"
]
const NON_RIDEABLE_TEST_IDS: PackedInt32Array = [4735, 4960, 4963]

var _last_hover_tile: Vector2i = Vector2i(2147483647, 2147483647)
var _has_last_hover_tile: bool = false
var _last_login_url: String = ""
var _last_login_identifier: String = ""
var _last_login_key: String = ""
var _was_in_game: bool = false
var _manual_disconnect: bool = false
var _rejoining_from_death: bool = false
var _reconnect_attempting: bool = false
var _session_needs_hud_reset: bool = false
var _last_welcome_entity_id: int = 0
var _has_prev_stats: bool = false
var _prev_food: int = 0
var _prev_last_ate_id: int = 0
var _pending_eat_oid: int = 0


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
	anim_loader = AnimationBundleLoader.new()
	asset_loader.animation_loader = anim_loader
	var _ae: int = 0
	_ae = asset_loader.catalog_load_completed.connect(_on_catalog_load_completed)
	_ae = asset_loader.animations_load_completed.connect(_on_animations_load_completed)

	var cat_path: String = UpdateManager.resolve_asset_path("client_catalog.msgpack", "res://assets")
	var anim_path: String = UpdateManager.resolve_asset_path("client_animations.msgpack", "res://assets")
	asset_loader.register_animations_hook(anim_path)
	var has_cat: bool = FileAccess.file_exists(cat_path)
	var has_anim: bool = FileAccess.file_exists(anim_path)
	if has_cat and has_anim:
		asset_loader.load_bundle_async(cat_path, anim_path, "res://assets", false)
	else:
		if has_cat:
			var _cat_tid: int = asset_loader.load_catalog_async(cat_path, "res://assets", false)
		else:
			push_warning("Main: catalog file not found: %s" % cat_path)
		if has_anim:
			var _anim_tid: int = asset_loader.load_animations_async(anim_path, false)
		else:
			push_warning("Main: animations bundle not found: %s" % anim_path)
	UiTheme.configure_assets_root(asset_loader.get_assets_root())

	audio_manager = AudioManager.new()
	add_child(audio_manager)
	var music_paths_v: Variant = asset_loader.call("get_music_paths") if asset_loader.has_method("get_music_paths") else ([] as Array[String])
	var music_paths: Array = music_paths_v if music_paths_v is Array else []
	audio_manager.configure("res://assets", asset_loader.sounds, music_paths)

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
	_e = world_view.tile_object_moved.connect(_on_tile_object_moved)
	if world_view.has_signal("chunk_biomes_updated"):
		_e = world_view.connect("chunk_biomes_updated", _on_chunk_biomes_updated)
	_e = hud.login_requested.connect(_on_login_requested)
	_e = hud.mute_toggled.connect(audio_manager.set_muted)
	_e = hud.death_rejoin_requested.connect(_on_death_rejoin_requested)
	if is_instance_valid(hud.chat_panel):
		_e = hud.chat_panel.chat_submitted.connect(_on_chat_submitted)
	if is_instance_valid(hud.social_panel):
		_e = hud.social_panel.social_cmd_requested.connect(ws_client.send_social_cmd)
	if is_instance_valid(hud.admin_panel):
		_e = hud.admin_panel.admin_cmd_requested.connect(ws_client.send_admin_cmd)
	if is_instance_valid(hud.death_modal):
		_e = hud.death_modal.return_to_login_requested.connect(_on_death_return_to_login)
	if is_instance_valid(hud.reconnect_modal):
		_e = hud.reconnect_modal.reconnect_requested.connect(_on_reconnect_requested)
		_e = hud.reconnect_modal.return_to_login_requested.connect(_on_reconnect_return_to_login)
	if is_instance_valid(hud.equipment_bar):
		_e = hud.equipment_bar.clothing_slot_clicked.connect(_on_equipment_clothing_slot_clicked)
		_e = hud.equipment_bar.contained_slot_clicked.connect(_on_equipment_contained_slot_clicked)
		_e = hud.equipment_bar.mount_badge_clicked.connect(_on_equipment_mount_badge_clicked)
	_e = hud.cancel_login_requested.connect(_on_disconnect_requested)
	_e = hud.quit_game_requested.connect(_on_quit_game_requested)
	if is_instance_valid(hud.settings_page):
		_e = hud.settings_page.settings_applied.connect(_apply_settings_to_world_and_audio)
		_e = hud.settings_page.sfx_volume_changed.connect(_on_sfx_volume_changed)
		_e = hud.settings_page.music_off_changed.connect(_on_music_off_changed)
		_e = hud.settings_page.music_volume_changed.connect(_on_music_volume_changed)
		_e = hud.settings_page.hover_highlight_changed.connect(_on_hover_highlight_changed)
		_e = hud.settings_page.check_update_requested.connect(_on_check_update_requested)
		_e = hud.settings_page.disconnect_requested.connect(_on_disconnect_requested)
		_e = hud.settings_page.quit_game_requested.connect(_on_quit_game_requested)

	_e = ws_client.auth_received.connect(_on_auth_received)
	_e = ws_client.welcome_received.connect(_on_welcome_received)
	_e = ws_client.chunk_delta_received.connect(_on_chunk_delta)
	_e = ws_client.entity_delta_received.connect(_on_entity_delta)
	_e = ws_client.stats_received.connect(_on_stats_received)
	_apply_settings_to_world_and_audio(false)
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
	_e = update_manager.update_not_needed.connect(_on_update_not_needed)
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
	_manual_disconnect = true
	_was_in_game = false
	_reconnect_attempting = false
	_rejoining_from_death = false
	_last_login_key = ""
	if is_instance_valid(ws_client):
		ws_client.disconnect_from_server("user_disconnect")


func _on_quit_game_requested() -> void:
	if is_instance_valid(ws_client):
		ws_client.disconnect_from_server("client_quit")
	var tree: SceneTree = get_tree()
	if tree != null:
		tree.quit()


func _on_catalog_load_completed(cat_res: Dictionary) -> void:
	if not bool(cat_res.get("ok", false)):
		push_error("Main: failed to load catalog: %s" % str(cat_res.get("error", "unknown")))
		return
	UiTheme.configure_assets_root(asset_loader.get_assets_root())
	if is_instance_valid(audio_manager):
		var music_paths_v: Variant = asset_loader.call("get_music_paths") if asset_loader.has_method("get_music_paths") else ([] as Array[String])
		var music_paths: Array = music_paths_v if music_paths_v is Array else []
		audio_manager.configure("res://assets", asset_loader.sounds, music_paths)
	if is_instance_valid(hud) and is_instance_valid(hud.login_screen):
		hud.login_screen.refresh_asset_status(asset_loader)


func _on_animations_load_completed(anim_res: Dictionary) -> void:
	if not bool(anim_res.get("ok", false)):
		push_warning("Main: failed to load animations: %s" % str(anim_res.get("error", "unknown")))


func _exit_tree() -> void:
	if asset_loader != null:
		asset_loader.wait_all_async()


func _process(delta: float) -> void:
	if asset_loader != null and asset_loader.is_loading_async():
		var _active_async: int = asset_loader.poll_async_tasks()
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
				var in_recipe: bool = is_instance_valid(hud) and is_instance_valid(hud.recipe_panel) and hud.recipe_panel.visible and hud.recipe_panel.is_ancestor_of(focus_owner)
				focus_owner.release_focus()
				if in_recipe:
					hud.recipe_panel.set_panel_visible(false)
					hud._update_modal_backdrop()
				elif is_instance_valid(hud) and ClientSettings.get_int("hideGameUI", 0) == 1:
					hud.apply_settings_visibility()
				if vp != null:
					vp.set_input_as_handled()
				return
			if is_instance_valid(hud):
				if hud.close_active_secondary_modal():
					if vp != null:
						vp.set_input_as_handled()
					return
				if _is_input_connected() and not hud.is_blocking_modal_open():
					_clear_click_path()
					hud.open_settings_modal()
					if vp != null:
						vp.set_input_as_handled()
	elif event is InputEventMouseMotion:
		if is_instance_valid(hud):
			var vp_m: Viewport = get_viewport()
			var hovered: Control = vp_m.gui_get_hovered_control() if vp_m != null else null
			if hovered != null or hud.is_blocking_modal_open():
				_has_last_hover_tile = false
				hud.set_hover_info("")
				if is_instance_valid(world_view) and world_view.has_method("set_hover_tile"):
					world_view.call("set_hover_tile", Vector2i.ZERO, false)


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
	_pending_use.clear()


func _reset_movement_prediction() -> void:
	_click_path_queue.clear()
	_pending_use.clear()
	_in_flight_steps.clear()
	_in_flight_wait_sec = 0.0
	_has_predicted_tile = false
	_predicted_tile = Vector2i.ZERO


func _get_held_move_dir(allow_diagonal: bool = true) -> Vector2i:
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


func _dispatch_predicted_step(next_tile: Vector2i, dir_hint: Vector2i) -> void:
	if dir_hint != Vector2i.ZERO:
		_last_move_dir = dir_hint
	_predicted_tile = next_tile
	_has_predicted_tile = true
	_in_flight_steps.append(next_tile)
	_in_flight_wait_sec = 0.0
	_send_move_to_tile(next_tile)
	_move_cooldown_sec = _effective_move_step_interval()


static func _heap_push(nodes: Array[Vector2i], scores: Array[int], node: Vector2i, score: int) -> void:
	nodes.append(node)
	scores.append(score)
	var idx: int = nodes.size() - 1
	while idx > 0:
		var parent: int = (idx - 1) >> 1
		if scores[idx] < scores[parent]:
			var tn: Vector2i = nodes[parent]
			var ts: int = scores[parent]
			nodes[parent] = nodes[idx]
			scores[parent] = scores[idx]
			nodes[idx] = tn
			scores[idx] = ts
			idx = parent
		else:
			break


static func _heap_pop(nodes: Array[Vector2i], scores: Array[int]) -> Vector2i:
	var top: Vector2i = nodes[0]
	var last_idx: int = nodes.size() - 1
	if last_idx == 0:
		nodes.clear()
		scores.clear()
		return top
	nodes[0] = nodes[last_idx]
	scores[0] = scores[last_idx]
	nodes.resize(last_idx)
	scores.resize(last_idx)
	var idx: int = 0
	var count: int = nodes.size()
	while true:
		var left: int = (idx << 1) + 1
		if left >= count:
			break
		var smallest: int = left
		var right: int = left + 1
		if right < count and scores[right] < scores[left]:
			smallest = right
		if scores[smallest] < scores[idx]:
			var tn: Vector2i = nodes[idx]
			var ts: int = scores[idx]
			nodes[idx] = nodes[smallest]
			scores[idx] = scores[smallest]
			nodes[smallest] = tn
			scores[smallest] = ts
			idx = smallest
		else:
			break
	return top


func _build_click_path(start: Vector2i, goal: Vector2i) -> void:
	_clear_click_path()
	if start == goal:
		return
	var goal_walkable: bool = (not is_instance_valid(world_view)) or world_view.is_tile_walkable(goal)
	var start_h: int = absi(goal.x - start.x) + absi(goal.y - start.y)
	if not goal_walkable and start_h <= 1:
		return
	var heap_nodes: Array[Vector2i] = []
	var heap_f: Array[int] = []
	_heap_push(heap_nodes, heap_f, start, start_h)
	var came_from: Dictionary = {}
	var g_score: Dictionary = {start: 0}
	var f_score: Dictionary = {start: start_h}
	var closed: Dictionary = {}
	var dirs: Array[Vector2i] = [Vector2i(1, 0), Vector2i(-1, 0), Vector2i(0, 1), Vector2i(0, -1)]
	var expanded: int = 0
	var found: bool = false
	var best_node: Vector2i = start
	var best_h: int = start_h
	while not heap_nodes.is_empty() and expanded < ASTAR_EXPANSION_BUDGET:
		var cur_f: int = heap_f[0]
		var cur: Vector2i = _heap_pop(heap_nodes, heap_f)
		if closed.has(cur) or cur_f > int(f_score.get(cur, 999999)):
			continue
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
				var nf: int = tent_g + absi(goal.x - nxt.x) + absi(goal.y - nxt.y)
				came_from[nxt] = cur
				g_score[nxt] = tent_g
				f_score[nxt] = nf
				_heap_push(heap_nodes, heap_f, nxt, nf)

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
	var speed_mult: float = 1.0
	if is_instance_valid(world_view):
		var ed: Dictionary = world_view.get_local_entity_data()
		if ed.has("speed_mult"):
			speed_mult = float(ed.get("speed_mult", 1.0))
		else:
			var age: float = float(ed.get("age", 20.0))
			if age < 3.0:
				speed_mult = 0.6 + 0.1 * maxf(0.0, age)
			elif age < 14.0:
				speed_mult = 0.9 + 0.1 * ((age - 3.0) / 11.0)
			elif age > 45.0:
				speed_mult = maxf(0.75, 1.0 - 0.25 * ((age - 45.0) / 15.0))
			if int(ed.get("mounted_object_id", 0)) > 0:
				speed_mult *= 1.5
	return MOVE_STEP_INTERVAL_SEC / maxf(0.35, speed_mult)


func _sync_prediction_from_authority() -> void:
	if not is_instance_valid(world_view):
		return
	var auth_tile: Vector2i = world_view.get_local_tile_pos()
	if not _has_predicted_tile:
		_predicted_tile = auth_tile
		_has_predicted_tile = true
		_in_flight_steps.clear()
		_in_flight_wait_sec = 0.0
		return
	var match_idx: int = -1
	for i: int in range(_in_flight_steps.size()):
		if _in_flight_steps[i] == auth_tile:
			match_idx = i
			break
	if match_idx >= 0:
		_in_flight_steps = _in_flight_steps.slice(match_idx + 1)
		_in_flight_wait_sec = 0.0
		if _in_flight_steps.is_empty():
			_predicted_tile = auth_tile
	elif _in_flight_steps.is_empty():
		_predicted_tile = auth_tile
	elif Vector2(auth_tile).distance_to(Vector2(_predicted_tile)) > PREDICTION_SNAP_DIST:
		_predicted_tile = auth_tile
		_in_flight_steps.clear()
		_in_flight_wait_sec = 0.0
		_clear_click_path()


func _resolve_entity_tile(target_eid: int, fallback_tile: Vector2i) -> Vector2i:
	if target_eid > 0 and is_instance_valid(world_view):
		var raw_ent: Variant = world_view._entities.get(target_eid, null)
		if raw_ent is Dictionary:
			var ent_d: Dictionary = raw_ent
			return Vector2i(
				roundi(float(ent_d.get("x", fallback_tile.x))),
				roundi(float(ent_d.get("y", fallback_tile.y)))
			)
	return fallback_tile


func _try_execute_pending_use() -> bool:
	if _pending_use.is_empty() or not is_instance_valid(world_view):
		return false
	var target_tile: Vector2i = _pending_use.get("tile", Vector2i.ZERO)
	var target_oid: int = int(_pending_use.get("oid", 0))
	var kind: String = str(_pending_use.get("kind", "left_click"))
	if kind == "entity_left_click":
		var target_eid: int = int(_pending_use.get("target_eid", 0))
		if target_eid <= 0 or not world_view._entities.has(target_eid):
			_pending_use.clear()
			return false
		var ent_tile: Vector2i = _resolve_entity_tile(target_eid, target_tile)
		var cur_tile_e: Vector2i = world_view.get_local_tile_pos()
		var dist_e: int = maxi(absi(ent_tile.x - cur_tile_e.x), absi(ent_tile.y - cur_tile_e.y))
		if dist_e > 2:
			return false
		var action_e: String = str(_pending_use.get("action", "use"))
		var ed_e: Dictionary = world_view.get_local_entity_data()
		var held_id_e: int = int(ed_e.get("held_object_id", 0))
		_clear_click_path()
		if is_instance_valid(ws_client):
			var _ok_e: bool = ws_client.send_tile_action(action_e, ent_tile.x, ent_tile.y)
		if action_e == "feed" or action_e == "use":
			world_view.play_local_action_feedback(action_e, held_id_e)
		return true
	var td: Dictionary = world_view.get_tile_data(target_tile)
	if kind == "floor_left_click":
		var expected_floor: int = int(_pending_use.get("floor_id", 0))
		if int(td.get("object_id", 0)) != 0 or int(td.get("floor_id", 0)) != expected_floor:
			_pending_use.clear()
			return false
		var cur_tile_f: Vector2i = world_view.get_local_tile_pos()
		var dist_f: int = maxi(absi(target_tile.x - cur_tile_f.x), absi(target_tile.y - cur_tile_f.y))
		if dist_f > 1:
			return false
		var ed_f: Dictionary = world_view.get_local_entity_data()
		var held_id_f: int = int(ed_f.get("held_object_id", 0))
		_clear_click_path()
		if held_id_f > 0 and is_instance_valid(ws_client):
			var _ok_fl: bool = ws_client.send_tile_action("use", target_tile.x, target_tile.y)
			world_view.play_local_action_feedback("use", held_id_f)
		return true
	if int(td.get("object_id", 0)) != target_oid:
		_pending_use.clear()
		return false
	var cur_tile: Vector2i = world_view.get_local_tile_pos()
	var dist: int = maxi(absi(target_tile.x - cur_tile.x), absi(target_tile.y - cur_tile.y))
	var manhattan: int = absi(target_tile.x - cur_tile.x) + absi(target_tile.y - cur_tile.y)
	var tdef: Dictionary = asset_loader.resolve_object(target_oid) if (target_oid > 0 and asset_loader != null) else {}
	var target_side_access: bool = _is_object_side_access(tdef)
	if kind == "right_click":
		if dist > 2:
			return false
		if target_side_access and cur_tile.y != target_tile.y:
			return false
		_clear_click_path()
		_handle_right_click(cur_tile, target_tile)
		return true
	var ed: Dictionary = world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	var hdef: Dictionary = asset_loader.resolve_object(held_id) if (held_id > 0 and asset_loader != null) else {}
	var use_dist: int = maxi(2, int(hdef.get("use_distance", 1)))
	var action: String = str(_pending_use.get("action", "use"))
	if action == "read":
		if manhattan > 1:
			return false
	else:
		if dist > use_dist:
			return false
		if target_side_access and cur_tile.y != target_tile.y:
			return false
	_clear_click_path()
	if is_instance_valid(ws_client):
		if action == "read":
			var _ok_r: bool = ws_client.send_say_chat("/read")
		else:
			var _ok: bool = ws_client.send_tile_action(action, target_tile.x, target_tile.y)
	if action == "use":
		world_view.play_local_action_feedback("use", held_id)
	return true


func _on_tile_object_moved(from_coord: Vector2i, to_coord: Vector2i, oid: int) -> void:
	if _pending_use.is_empty() or not is_instance_valid(world_view):
		return
	var tracked_tile: Vector2i = _pending_use.get("tile", Vector2i.ZERO)
	var tracked_oid: int = int(_pending_use.get("oid", 0))
	if tracked_tile != from_coord or tracked_oid != oid:
		return
	var action: String = str(_pending_use.get("action", "use"))
	var kind: String = str(_pending_use.get("kind", "left_click"))
	_pending_use["tile"] = to_coord
	if _try_execute_pending_use():
		return
	var saved_pending: Dictionary = {"tile": to_coord, "oid": oid, "action": action, "kind": kind}
	var start_tile: Vector2i = _predicted_tile if _has_predicted_tile else world_view.get_local_tile_pos()
	_build_click_path(start_tile, to_coord)
	_pending_use = saved_pending


func _resolve_wasd_step(base_tile: Vector2i, held_dir: Vector2i) -> Vector2i:
	if held_dir == Vector2i.ZERO or not is_instance_valid(world_view):
		return Vector2i.ZERO
	var target_tile: Vector2i = base_tile + held_dir
	if held_dir.x != 0 and held_dir.y != 0:
		var alt_x: Vector2i = Vector2i(target_tile.x, base_tile.y)
		var alt_y: Vector2i = Vector2i(base_tile.x, target_tile.y)
		var alt_x_ok: bool = world_view.is_tile_walkable(alt_x)
		var alt_y_ok: bool = world_view.is_tile_walkable(alt_y)
		if world_view.is_tile_walkable(target_tile) and (alt_x_ok or alt_y_ok):
			return held_dir
		if alt_x_ok:
			return Vector2i(held_dir.x, 0)
		if alt_y_ok:
			return Vector2i(0, held_dir.y)
		return Vector2i.ZERO
	if not world_view.is_tile_walkable(target_tile):
		return Vector2i.ZERO
	return held_dir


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

	if _try_execute_pending_use():
		return

	if not _in_flight_steps.is_empty():
		_in_flight_wait_sec += delta
		if _in_flight_wait_sec >= CLICK_STEP_TIMEOUT_SEC:
			_predicted_tile = world_view.get_local_tile_pos()
			_has_predicted_tile = true
			_in_flight_steps.clear()
			_in_flight_wait_sec = 0.0
			_clear_click_path()
			return

	if _move_cooldown_sec > 0.0 or _in_flight_steps.size() >= MAX_IN_FLIGHT_STEPS:
		return

	var held_dir: Vector2i = _get_held_move_dir(true)
	if held_dir != Vector2i.ZERO:
		_clear_click_path()
		var base_tile: Vector2i = _predicted_tile if _has_predicted_tile else world_view.get_local_tile_pos()
		var chosen_dir: Vector2i = _resolve_wasd_step(base_tile, held_dir)
		if chosen_dir == Vector2i.ZERO:
			return
		_dispatch_predicted_step(base_tile + chosen_dir, chosen_dir)
		return

	if not _click_path_queue.is_empty():
		var next_tile: Vector2i = _click_path_queue.pop_front()
		if not world_view.is_tile_walkable(next_tile):
			_clear_click_path()
			return
		var prev_ref: Vector2i = _predicted_tile if _has_predicted_tile else world_view.get_local_tile_pos()
		_dispatch_predicted_step(next_tile, next_tile - prev_ref)


func _open_chat_input(prefill: String = "") -> void:
	if not is_instance_valid(hud) or not is_instance_valid(hud.chat_panel):
		return
	if ClientSettings.get_int("hideGameUI", 0) == 1:
		hud.chat_panel.visible = true
	hud.chat_panel.focus_input()
	if prefill != "" and hud.chat_panel._input != null:
		hud.chat_panel._input.text = prefill
		hud.chat_panel._input.caret_column = prefill.length()
	var vp: Viewport = get_viewport()
	if vp != null:
		vp.set_input_as_handled()


func _find_f_key_target(cur: Vector2i, ed: Dictionary, hdef: Dictionary) -> Vector2i:
	var cur_td: Dictionary = world_view.get_tile_data(cur)
	if int(cur_td.get("object_id", 0)) > 0:
		return cur
	var facing_sign: int = -1 if int(ed.get("facing", 1)) < 0 else 1
	var dir: Vector2i = _last_move_dir if _last_move_dir != Vector2i.ZERO else Vector2i(facing_sign, 0)
	if dir.x != 0 and ((dir.x < 0) != (facing_sign < 0)):
		dir.x = facing_sign
	var use_dist: int = int(hdef.get("use_distance", 1))
	if use_dist > 2:
		var best_tile: Vector2i = cur
		var best_score: int = 999999
		for dy: int in range(-use_dist, use_dist + 1):
			for dx: int in range(-use_dist, use_dist + 1):
				if dx == 0 and dy == 0:
					continue
				if dx * dir.x + dy * dir.y <= 0:
					continue
				var cand: Vector2i = cur + Vector2i(dx, dy)
				if int(world_view.get_tile_data(cand).get("object_id", 0)) <= 0:
					continue
				var cheb: int = maxi(absi(dx), absi(dy))
				var cross_pen: int = absi(dx * dir.y - dy * dir.x)
				var score: int = cheb * 16 + cross_pen
				if score < best_score:
					best_score = score
					best_tile = cand
		return best_tile
	var front: Vector2i = cur + Vector2i(clampi(dir.x, -1, 1), clampi(dir.y, -1, 1))
	if int(world_view.get_tile_data(front).get("object_id", 0)) > 0:
		return front
	return cur


func _is_hard_blocking_modal_open() -> bool:
	if not is_instance_valid(hud):
		return false
	return (
		(is_instance_valid(hud.death_modal) and hud.death_modal.is_modal_open())
		or (is_instance_valid(hud.reconnect_modal) and hud.reconnect_modal.is_modal_open())
		or (is_instance_valid(hud.update_modal) and hud.update_modal.is_modal_open())
		or (is_instance_valid(hud.login_screen) and hud.login_screen.visible)
	)


func _unhandled_input(event: InputEvent) -> void:
	if not _is_input_connected():
		return
	if _is_hard_blocking_modal_open():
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
				if is_instance_valid(hud) and ClientSettings.get_int("hideGameUI", 0) == 1:
					hud.apply_settings_visibility()
		return
	if is_instance_valid(hud) and hud.is_blocking_modal_open():
		var settings_open: bool = is_instance_valid(hud.settings_page) and hud.settings_page.visible
		if not settings_open and event is InputEventKey:
			var mkev: InputEventKey = event as InputEventKey
			if mkev.pressed and not mkev.echo and not mkev.ctrl_pressed and not mkev.alt_pressed and not mkev.meta_pressed:
				var handled_modal_key: bool = false
				if mkev.keycode == KEY_T:
					hud.toggle_exclusive_panel("recipe")
					handled_modal_key = true
				elif mkev.keycode == KEY_R:
					hud.toggle_exclusive_panel("social")
					handled_modal_key = true
				elif mkev.keycode == KEY_H:
					hud.toggle_exclusive_panel("keybinds")
					handled_modal_key = true
				elif mkev.keycode == KEY_F1 and _is_admin:
					hud.toggle_exclusive_panel("admin")
					handled_modal_key = true
				if handled_modal_key and vp != null:
					vp.set_input_as_handled()
		return

	if not is_instance_valid(world_view):
		return

	if event is InputEventKey:
		var kev: InputEventKey = event as InputEventKey
		if not kev.pressed or kev.echo or kev.ctrl_pressed or kev.alt_pressed or kev.meta_pressed:
			return
		var cur: Vector2i = world_view.get_local_tile_pos()
		var base_tile: Vector2i = _predicted_tile if _has_predicted_tile else cur
		match kev.keycode:
			KEY_W, KEY_UP:
				_clear_click_path()
				if not _vog_active and _move_cooldown_sec <= 0.0 and _in_flight_steps.size() < MAX_IN_FLIGHT_STEPS:
					var next_w: Vector2i = Vector2i(base_tile.x, base_tile.y + 1)
					if world_view.is_tile_walkable(next_w):
						_dispatch_predicted_step(next_w, Vector2i(0, 1))
			KEY_S, KEY_DOWN:
				_clear_click_path()
				if not _vog_active and _move_cooldown_sec <= 0.0 and _in_flight_steps.size() < MAX_IN_FLIGHT_STEPS:
					var next_s: Vector2i = Vector2i(base_tile.x, base_tile.y - 1)
					if world_view.is_tile_walkable(next_s):
						_dispatch_predicted_step(next_s, Vector2i(0, -1))
			KEY_A, KEY_LEFT:
				_clear_click_path()
				if not _vog_active and _move_cooldown_sec <= 0.0 and _in_flight_steps.size() < MAX_IN_FLIGHT_STEPS:
					var next_a: Vector2i = Vector2i(base_tile.x - 1, base_tile.y)
					if world_view.is_tile_walkable(next_a):
						_dispatch_predicted_step(next_a, Vector2i(-1, 0))
			KEY_D, KEY_RIGHT:
				_clear_click_path()
				if not _vog_active and _move_cooldown_sec <= 0.0 and _in_flight_steps.size() < MAX_IN_FLIGHT_STEPS:
					var next_d: Vector2i = Vector2i(base_tile.x + 1, base_tile.y)
					if world_view.is_tile_walkable(next_d):
						_dispatch_predicted_step(next_d, Vector2i(1, 0))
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
					_pending_eat_oid = held_id
					if is_instance_valid(ws_client):
						var _ok: bool = ws_client.send_tile_action("eat", cur.x, cur.y)
				else:
					var f_target: Vector2i = _find_f_key_target(cur, ed, hdef)
					if is_instance_valid(ws_client):
						var _ok: bool = ws_client.send_tile_action("use", f_target.x, f_target.y)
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
						var dismount_tile: Vector2i = _find_dismount_target_tile(cur)
						var _ok: bool = ws_client.send_tile_action("dismount", dismount_tile.x, dismount_tile.y)
					else:
						var mount_tile: Vector2i = _find_mount_target_tile(cur)
						var _ok: bool = ws_client.send_tile_action("mount", mount_tile.x, mount_tile.y)
			KEY_T:
				if is_instance_valid(hud):
					hud.toggle_exclusive_panel("recipe")
					if vp != null:
						vp.set_input_as_handled()
			KEY_H:
				if is_instance_valid(hud):
					hud.toggle_exclusive_panel("keybinds")
					if vp != null:
						vp.set_input_as_handled()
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
				_open_chat_input("")
			KEY_SLASH:
				_open_chat_input("/")
			KEY_R:
				if is_instance_valid(hud):
					hud.toggle_exclusive_panel("social")
					if vp != null:
						vp.set_input_as_handled()
			KEY_F1:
				if _is_admin and is_instance_valid(hud):
					hud.toggle_exclusive_panel("admin")
					if vp != null:
						vp.set_input_as_handled()
	elif event is InputEventMouseMotion:
		var mmev: InputEventMouseMotion = event as InputEventMouseMotion
		if is_instance_valid(hud):
			if ClientSettings.get_int("showMouseOverHighlights", 1) == 0:
				_has_last_hover_tile = false
				hud.set_hover_info("")
				if world_view.has_method("set_hover_tile"):
					world_view.call("set_hover_tile", Vector2i.ZERO, false)
			else:
				var hover_tile: Vector2i = world_view.screen_to_tile(mmev.position)
				if not _has_last_hover_tile or hover_tile != _last_hover_tile:
					_has_last_hover_tile = true
					_last_hover_tile = hover_tile
					if world_view.has_method("set_hover_tile"):
						world_view.call("set_hover_tile", hover_tile, true)
					hud.set_hover_info(world_view.get_hover_summary_for_tile(hover_tile))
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


func _resolve_left_click_action(held_id: int, target_oid: int) -> String:
	if held_id > 0:
		return "use"
	var tdef: Dictionary = asset_loader.resolve_object(target_oid) if asset_loader != null else {}
	var ttags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
	if bool(ttags.get("permanent", false)) or bool(ttags.get("blocks_walking", false)):
		return "use"
	return "pickup"


func _is_healing_item(obj_def: Dictionary) -> bool:
	if obj_def.is_empty():
		return false
	var oid: int = int(obj_def.get("id", 0))
	if HEAL_ITEM_IDS.has(oid):
		return true
	var tags: Dictionary = obj_def.get("tags", {}) if obj_def.get("tags", {}) is Dictionary else {}
	var hay: String = (
		str(obj_def.get("base_name", "")) + " "
		+ str(obj_def.get("raw_description", "")) + " "
		+ str(tags.get("base_name", "")) + " "
		+ str(tags.get("raw_description", ""))
	).to_lower()
	for ex_kw: String in HEAL_ITEM_EXCLUDED_KEYWORDS:
		if hay.contains(ex_kw):
			return false
	for kw: String in HEAL_ITEM_KEYWORDS:
		if hay.contains(kw):
			return true
	return false


func _is_object_rideable(obj_def: Dictionary) -> bool:
	if obj_def.is_empty():
		return false
	var oid: int = int(obj_def.get("id", 0))
	if NON_RIDEABLE_TEST_IDS.has(oid):
		return false
	var tags: Dictionary = obj_def.get("tags", {}) if obj_def.get("tags", {}) is Dictionary else {}
	var rideable: bool = bool(obj_def.get("rideable", false)) or bool(tags.get("rideable", false))
	if not rideable:
		return false
	var is_floor: bool = bool(obj_def.get("floor", false)) or bool(tags.get("floor", false))
	if is_floor:
		return false
	var speed_mult: float = float(obj_def.get("speed_mult", 1.0))
	if is_nan(speed_mult) or is_inf(speed_mult) or speed_mult <= 0.0:
		return false
	if int(obj_def.get("food_value", 0)) > 0:
		return false
	var hay: String = (
		str(obj_def.get("base_name", "")) + " "
		+ str(obj_def.get("raw_description", "")) + " "
		+ str(tags.get("base_name", "")) + " "
		+ str(tags.get("raw_description", ""))
	).to_lower()
	if hay.contains("pile of"):
		return false
	return true


func _is_object_side_access(obj_def: Dictionary) -> bool:
	if obj_def.is_empty():
		return false
	if bool(obj_def.get("side_access", false)):
		return true
	var tags: Dictionary = obj_def.get("tags", {}) if obj_def.get("tags", {}) is Dictionary else {}
	return bool(tags.get("side_access", false))


func _find_side_access_goal(start: Vector2i, target: Vector2i, tdef: Dictionary) -> Vector2i:
	var tags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
	var left_r: int = maxi(0, int(tdef.get("left_blocking_radius", tags.get("left_blocking_radius", 0))))
	var right_r: int = maxi(0, int(tdef.get("right_blocking_radius", tags.get("right_blocking_radius", 0))))
	var candidates: Array[Vector2i] = [
		Vector2i(target.x - 1 - left_r, target.y),
		Vector2i(target.x + 1 + right_r, target.y),
	]
	if left_r > 0:
		candidates.append(Vector2i(target.x - 1, target.y))
	if right_r > 0:
		candidates.append(Vector2i(target.x + 1, target.y))
	var best_tile: Vector2i = target
	var best_dist: int = 999999
	for cand: Vector2i in candidates:
		if is_instance_valid(world_view) and not world_view.is_tile_walkable(cand):
			continue
		var d: int = absi(cand.x - start.x) + absi(cand.y - start.y)
		if d < best_dist:
			best_dist = d
			best_tile = cand
	return best_tile


func _can_put_into(item_def: Dictionary, container_def: Dictionary) -> bool:
	if item_def.is_empty() or container_def.is_empty():
		return false
	var c_tags: Dictionary = container_def.get("tags", {}) if container_def.get("tags", {}) is Dictionary else {}
	var num_slots: int = int(container_def.get("num_slots", 0))
	if num_slots <= 0:
		return false
	var c_locked: bool = bool(container_def.get("slots_locked", false)) or bool(c_tags.get("slots_locked", false))
	if c_locked:
		return false
	var slot_size: float = float(container_def.get("slot_size", 0.0))
	if is_nan(slot_size) or is_inf(slot_size) or slot_size < 0.0:
		return false
	var i_tags: Dictionary = item_def.get("tags", {}) if item_def.get("tags", {}) is Dictionary else {}
	var is_containable: bool = bool(item_def.get("containable", false)) or bool(i_tags.get("containable", false))
	if not is_containable:
		return false
	var is_permanent: bool = bool(item_def.get("permanent", false)) or bool(i_tags.get("permanent", false))
	if is_permanent:
		return false
	var contain_size: float = float(item_def.get("contain_size", i_tags.get("contain_size", 1.0)))
	if is_nan(contain_size) or is_inf(contain_size) or contain_size < 0.0:
		return false
	if contain_size > slot_size:
		return false
	var c_id: int = int(container_def.get("id", 0))
	var i_id: int = int(item_def.get("id", 0))
	if c_id > 0 and i_id > 0 and c_id == i_id:
		return false
	var c_base: int = int(container_def.get("use_dummy_parent", 0)) if bool(container_def.get("is_use_dummy", false)) else c_id
	if c_base <= 0:
		c_base = c_id
	var i_base: int = int(item_def.get("use_dummy_parent", 0)) if bool(item_def.get("is_use_dummy", false)) else i_id
	if i_base <= 0:
		i_base = i_id
	if c_base > 0 and i_base > 0 and c_base == i_base:
		return false
	return true


func _find_mount_target_tile(cur: Vector2i) -> Vector2i:
	if not is_instance_valid(world_view):
		return cur
	var candidates: Array[Vector2i] = [
		cur,
		cur + Vector2i(1, 0),
		cur + Vector2i(-1, 0),
		cur + Vector2i(0, 1),
		cur + Vector2i(0, -1),
	]
	for cand: Vector2i in candidates:
		var td: Dictionary = world_view.get_tile_data(cand)
		var oid: int = int(td.get("object_id", 0))
		if oid > 0 and asset_loader != null:
			var odef: Dictionary = asset_loader.resolve_object(oid)
			if _is_object_rideable(odef):
				return cand
	return cur


func _find_dismount_target_tile(cur: Vector2i) -> Vector2i:
	if not is_instance_valid(world_view):
		return cur
	var candidates: Array[Vector2i] = [
		cur,
		cur + Vector2i(1, 0),
		cur + Vector2i(-1, 0),
		cur + Vector2i(0, 1),
		cur + Vector2i(0, -1),
	]
	for cand: Vector2i in candidates:
		var td: Dictionary = world_view.get_tile_data(cand)
		if int(td.get("object_id", 0)) == 0 and world_view.is_tile_walkable(cand):
			return cand
	return cur


func _has_any_worn_clothing(ed: Dictionary) -> bool:
	var raw_cloth: Variant = ed.get("clothing_ids", [])
	if raw_cloth is Array:
		var arr: Array = raw_cloth
		for v: Variant in arr:
			if int(v) > 0:
				return true
	return false


func _handle_left_click(cur_tile: Vector2i, tile: Vector2i) -> void:
	if not is_instance_valid(world_view):
		return
	var ed: Dictionary = world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	var held_player_id: int = int(ed.get("held_player_id", 0))
	var hdef: Dictionary = asset_loader.resolve_object(held_id) if (held_id > 0 and asset_loader != null) else {}
	if tile == cur_tile:
		_clear_click_path()
		var cur_td: Dictionary = world_view.get_tile_data(cur_tile)
		var ground_oid: int = int(cur_td.get("object_id", 0))
		var is_bleeding: bool = is_instance_valid(hud) and hud._is_bleeding
		if held_id > 0:
			if _is_healing_item(hdef) and (is_bleeding or ground_oid == 0):
				if is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_tile_action("use", tile.x, tile.y)
				world_view.play_local_action_feedback("use", held_id)
			elif ground_oid > 0:
				if is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_tile_action("use", tile.x, tile.y)
				world_view.play_local_action_feedback("use", held_id)
			elif int(hdef.get("food_value", 0)) > 0:
				_pending_eat_oid = held_id
				if is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_tile_action("eat", tile.x, tile.y)
			elif str(hdef.get("clothing", "n")) != "n":
				if is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_tile_action("wear", tile.x, tile.y)
			else:
				if is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_tile_action("use", tile.x, tile.y)
		elif held_player_id == 0 and is_instance_valid(ws_client):
			if ground_oid > 0:
				var ground_act: String = _resolve_left_click_action(0, ground_oid)
				if ground_act == "use" and int(cur_td.get("metadata_id", 0)) > 0:
					var _ok_read: bool = ws_client.send_say_chat("/read")
				else:
					var _ok: bool = ws_client.send_tile_action(ground_act, tile.x, tile.y)
					if ground_act == "use":
						world_view.play_local_action_feedback("use", 0)
			elif _has_any_worn_clothing(ed):
				var _ok: bool = ws_client.send_tile_action("unwear", tile.x, tile.y)
		return
	var dist: int = maxi(absi(tile.x - cur_tile.x), absi(tile.y - cur_tile.y))
	var other_eid: int = world_view.get_other_entity_at_tile(tile)
	var pending_entity_act: String = ""
	if other_eid > 0:
		if int(hdef.get("food_value", 0)) > 0:
			pending_entity_act = "feed"
		elif held_id > 0 and _is_healing_item(hdef):
			pending_entity_act = "use"
		elif held_id == 0 and held_player_id == 0 and world_view.get_pickupable_baby_at_tile(tile) > 0:
			pending_entity_act = "pickup"
	if other_eid > 0 and dist <= 2 and pending_entity_act != "":
		_clear_click_path()
		if is_instance_valid(ws_client):
			var _ok: bool = ws_client.send_tile_action(pending_entity_act, tile.x, tile.y)
		if pending_entity_act == "feed" or pending_entity_act == "use":
			world_view.play_local_action_feedback(pending_entity_act, held_id)
		return
	var td: Dictionary = world_view.get_tile_data(tile)
	var target_oid: int = int(td.get("object_id", 0))
	var target_floor_id: int = int(td.get("floor_id", 0))
	var target_meta_id: int = int(td.get("metadata_id", 0))
	var tdef: Dictionary = asset_loader.resolve_object(target_oid) if (target_oid > 0 and asset_loader != null) else {}
	var target_side_access: bool = _is_object_side_access(tdef)
	var manhattan: int = absi(tile.x - cur_tile.x) + absi(tile.y - cur_tile.y)
	var use_dist: int = maxi(2, int(hdef.get("use_distance", 1)))
	if target_oid > 0 and dist <= use_dist:
		var action_now: String = _resolve_left_click_action(held_id, target_oid)
		var wants_read: bool = held_id == 0 and held_player_id == 0 and target_meta_id > 0 and action_now == "use"
		if wants_read:
			if manhattan <= 1:
				_clear_click_path()
				if is_instance_valid(ws_client):
					var _ok_r: bool = ws_client.send_say_chat("/read")
				return
		elif not target_side_access or cur_tile.y == tile.y:
			_clear_click_path()
			if is_instance_valid(ws_client):
				var _ok: bool = ws_client.send_tile_action(action_now, tile.x, tile.y)
			if action_now == "use":
				world_view.play_local_action_feedback("use", held_id)
			return
	if target_oid == 0 and target_floor_id > 0 and held_id > 0 and dist <= 1:
		_clear_click_path()
		if is_instance_valid(ws_client):
			var _ok_fl: bool = ws_client.send_tile_action("use", tile.x, tile.y)
		world_view.play_local_action_feedback("use", held_id)
		return
	var start_tile: Vector2i = _predicted_tile if _has_predicted_tile else cur_tile
	var path_goal: Vector2i = _find_side_access_goal(start_tile, tile, tdef) if (target_oid > 0 and target_side_access) else tile
	_build_click_path(start_tile, path_goal)
	if other_eid > 0 and pending_entity_act != "":
		_pending_use = {
			"tile": tile,
			"oid": 0,
			"target_eid": other_eid,
			"action": pending_entity_act,
			"kind": "entity_left_click",
		}
	elif target_oid > 0:
		var pending_act: String = _resolve_left_click_action(held_id, target_oid)
		if held_id == 0 and held_player_id == 0 and target_meta_id > 0 and pending_act == "use":
			pending_act = "read"
		_pending_use = {
			"tile": tile,
			"oid": target_oid,
			"action": pending_act,
			"kind": "left_click",
		}
	elif target_floor_id > 0 and held_id > 0:
		_pending_use = {
			"tile": tile,
			"oid": 0,
			"floor_id": target_floor_id,
			"action": "use",
			"kind": "floor_left_click",
		}
	if not _click_path_queue.is_empty() and _move_cooldown_sec <= 0.0 and _in_flight_steps.size() < MAX_IN_FLIGHT_STEPS:
		var first_tile: Vector2i = _click_path_queue.pop_front()
		_dispatch_predicted_step(first_tile, first_tile - start_tile)


func _handle_right_click(cur_tile: Vector2i, tile: Vector2i) -> void:
	_clear_click_path()
	if not is_instance_valid(world_view) or not is_instance_valid(ws_client):
		return
	var td: Dictionary = world_view.get_tile_data(tile)
	var target_oid: int = int(td.get("object_id", 0))
	var tdef: Dictionary = asset_loader.resolve_object(target_oid) if (target_oid > 0 and asset_loader != null) else {}
	var target_side_access: bool = _is_object_side_access(tdef)
	var dist: int = maxi(absi(tile.x - cur_tile.x), absi(tile.y - cur_tile.y))
	var manhattan: int = absi(tile.x - cur_tile.x) + absi(tile.y - cur_tile.y)
	if dist > 2 or (target_oid > 0 and target_side_access and cur_tile.y != tile.y):
		var start_tile: Vector2i = _predicted_tile if _has_predicted_tile else cur_tile
		var path_goal: Vector2i = _find_side_access_goal(start_tile, tile, tdef) if (target_oid > 0 and target_side_access) else tile
		_build_click_path(start_tile, path_goal)
		_pending_use = {
			"tile": tile,
			"oid": target_oid,
			"action": "right_click",
			"kind": "right_click",
		}
		if not _click_path_queue.is_empty() and _move_cooldown_sec <= 0.0 and _in_flight_steps.size() < MAX_IN_FLIGHT_STEPS:
			var first_tile: Vector2i = _click_path_queue.pop_front()
			_dispatch_predicted_step(first_tile, first_tile - start_tile)
		return
	var ed: Dictionary = world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	var held_player_id: int = int(ed.get("held_player_id", 0))
	var mounted_id: int = int(ed.get("mounted_object_id", 0))
	var hdef: Dictionary = asset_loader.resolve_object(held_id) if (held_id > 0 and asset_loader != null) else {}
	var htags: Dictionary = hdef.get("tags", {}) if hdef.get("tags", {}) is Dictionary else {}
	var held_slots: int = int(hdef.get("num_slots", 0))
	var held_locked: bool = bool(hdef.get("slots_locked", false)) or bool(htags.get("slots_locked", false))
	var held_cont_raw: Variant = ed.get("held_contained_ids", [])
	var held_cont_cnt: int = 0
	if held_cont_raw is Array:
		var held_cont_arr: Array = held_cont_raw
		held_cont_cnt = held_cont_arr.size()
	var ttags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
	var target_slots: int = int(tdef.get("num_slots", 0))
	var target_locked: bool = bool(tdef.get("slots_locked", false)) or bool(ttags.get("slots_locked", false))
	var is_rideable: bool = _is_object_rideable(tdef)
	var cont_raw: Variant = td.get("contained_ids", [])
	var cont_cnt: int = 0
	if cont_raw is Array:
		var cont_arr: Array = cont_raw
		cont_cnt = cont_arr.size()
	var held_is_floor: bool = bool(hdef.get("floor", false)) or bool(htags.get("floor", false))
	var target_meta_id: int = int(td.get("metadata_id", 0))
	var _ok: bool = false
	if held_player_id > 0:
		_ok = ws_client.send_tile_action("drop", tile.x, tile.y)
	elif held_id > 0 and held_is_floor:
		_ok = ws_client.send_tile_action("drop", tile.x, tile.y)
	elif held_id > 0 and target_oid > 0 and cont_cnt < target_slots and _can_put_into(hdef, tdef):
		_ok = ws_client.send_tile_action("put", tile.x, tile.y)
	elif held_id > 0 and target_oid > 0 and held_cont_cnt < held_slots and _can_put_into(tdef, hdef):
		_ok = ws_client.send_tile_action("put", tile.x, tile.y)
	elif held_id > 0 and held_slots > 0 and not held_locked and dist <= 1 and target_oid == 0 and held_cont_cnt > 0:
		_ok = ws_client.send_tile_action("take", tile.x, tile.y)
	elif held_id == 0 and target_oid > 0 and cont_cnt > 0 and not target_locked:
		_ok = ws_client.send_tile_action("take", tile.x, tile.y)
	elif held_id == 0 and target_oid > 0 and is_rideable and mounted_id == 0:
		_ok = ws_client.send_tile_action("mount", tile.x, tile.y)
	elif held_id == 0 and target_oid > 0 and target_meta_id > 0:
		if manhattan <= 1:
			_ok = ws_client.send_say_chat("/read")
		else:
			var start_r: Vector2i = _predicted_tile if _has_predicted_tile else cur_tile
			_build_click_path(start_r, tile)
			_pending_use = {
				"tile": tile,
				"oid": target_oid,
				"action": "read",
				"kind": "left_click",
			}
			if not _click_path_queue.is_empty() and _move_cooldown_sec <= 0.0 and _in_flight_steps.size() < MAX_IN_FLIGHT_STEPS:
				var first_r: Vector2i = _click_path_queue.pop_front()
				_dispatch_predicted_step(first_r, first_r - start_r)
	elif held_id > 0 and target_oid > 0:
		_ok = ws_client.send_tile_action("swap", tile.x, tile.y)
	elif mounted_id > 0 and held_id == 0 and target_oid == 0 and dist <= 1:
		var dismount_tile: Vector2i = _find_dismount_target_tile(cur_tile) if tile == cur_tile else tile
		_ok = ws_client.send_tile_action("dismount", dismount_tile.x, dismount_tile.y)
	elif held_id > 0:
		_ok = ws_client.send_tile_action("drop", tile.x, tile.y)


func _can_quick_reconnect() -> bool:
	return _last_login_url != "" and _last_login_identifier != ""


func _apply_settings_to_world_and_audio(sync_audio: bool = true) -> void:
	ClientSettings.ensure_loaded()
	if sync_audio and is_instance_valid(audio_manager):
		audio_manager.sync_from_settings()
	var hover_enabled: bool = ClientSettings.get_int("showMouseOverHighlights", 1) == 1
	if is_instance_valid(world_view):
		if world_view.has_method("set_hover_highlight_enabled"):
			world_view.call("set_hover_highlight_enabled", hover_enabled)
	if not hover_enabled and is_instance_valid(hud):
		_has_last_hover_tile = false
		hud.set_hover_info("")


func _on_sfx_volume_changed(volume: float) -> void:
	ClientSettings.set_value("soundEffectsLoudness", clampf(volume, 0.0, 1.0), false)


func _on_music_off_changed(music_off: bool) -> void:
	if is_instance_valid(audio_manager):
		audio_manager.set_music_off(music_off)


func _on_music_volume_changed(volume: float) -> void:
	if is_instance_valid(audio_manager):
		audio_manager.set_music_volume(volume)


func _on_hover_highlight_changed(enabled: bool) -> void:
	ClientSettings.set_value("showMouseOverHighlights", 1 if enabled else 0, false)
	if is_instance_valid(world_view) and world_view.has_method("set_hover_highlight_enabled"):
		world_view.call("set_hover_highlight_enabled", enabled)
	if not enabled and is_instance_valid(hud):
		_has_last_hover_tile = false
		hud.set_hover_info("")


func _on_check_update_requested(manifest_url: String) -> void:
	if is_instance_valid(update_manager):
		update_manager.check_for_updates(true, manifest_url)


func _sync_biomes_to_compass(fallback_chunk_msg: Dictionary = {}) -> void:
	if not is_instance_valid(hud) or not is_instance_valid(hud.compass_widget):
		return
	if is_instance_valid(world_view) and world_view.has_method("get_loaded_chunk_biomes"):
		var loaded_biomes: Variant = world_view.call("get_loaded_chunk_biomes")
		if loaded_biomes is Dictionary:
			var lb_dict: Dictionary = loaded_biomes
			if not lb_dict.is_empty():
				hud.compass_widget.update_biome_chunks(lb_dict)
				return
	if not fallback_chunk_msg.is_empty():
		var raw_tiles: Variant = fallback_chunk_msg.get("tiles", [])
		if raw_tiles is Array:
			var tiles_arr: Array = raw_tiles
			var tile_map: Dictionary = {}
			for tv: Variant in tiles_arr:
				if tv is Dictionary:
					var td: Dictionary = tv
					if td.has("biome_id"):
						tile_map[Vector2i(int(td.get("x", 0)), int(td.get("y", 0)))] = int(td.get("biome_id", 0))
			if not tile_map.is_empty():
				hud.compass_widget.update_biome_chunks(tile_map)


func _on_chunk_biomes_updated(cx: int, cy: int, biomes: PackedInt32Array) -> void:
	if is_instance_valid(hud) and is_instance_valid(hud.compass_widget):
		if not biomes.is_empty():
			hud.compass_widget.update_biome_chunks({Vector2i(cx, cy): biomes})
			return
	_sync_biomes_to_compass()


func _on_chunk_delta(msg: Dictionary) -> void:
	if is_instance_valid(world_view):
		world_view.apply_chunk_delta(msg)
	_sync_biomes_to_compass(msg)


func _on_stats_received(msg: Dictionary) -> void:
	if is_instance_valid(hud):
		hud.update_stats(msg)
	var new_food: int = int(msg.get("food", 0))
	var new_last_ate_id: int = int(msg.get("last_ate_id", 0))
	if _has_prev_stats:
		var ate_confirmed: bool = (new_food > _prev_food) or (new_last_ate_id > 0 and new_last_ate_id != _prev_last_ate_id)
		if ate_confirmed:
			var ate_oid: int = new_last_ate_id if new_last_ate_id > 0 else _pending_eat_oid
			if ate_oid > 0 and is_instance_valid(world_view):
				world_view.play_local_action_feedback("eat", ate_oid)
			_pending_eat_oid = 0
	_has_prev_stats = true
	_prev_food = new_food
	_prev_last_ate_id = new_last_ate_id


func _on_equipment_clothing_slot_clicked(slot_index: int, worn_oid: int, button_index: int) -> void:
	if not _can_accept_gameplay_input() or not is_instance_valid(world_view) or not is_instance_valid(ws_client):
		return
	var cur: Vector2i = world_view.get_local_tile_pos()
	var ed: Dictionary = world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	var hdef: Dictionary = asset_loader.resolve_object(held_id) if (held_id > 0 and asset_loader != null) else {}
	var wdef: Dictionary = asset_loader.resolve_object(worn_oid) if (worn_oid > 0 and asset_loader != null) else {}
	var is_wearable_container: bool = worn_oid > 0 and int(wdef.get("num_slots", 0)) > 0
	if is_wearable_container and button_index == MOUSE_BUTTON_RIGHT:
		if held_id > 0:
			var _ok: bool = ws_client.send_tile_action("put_worn", cur.x, cur.y, slot_index)
		else:
			var _ok: bool = ws_client.send_tile_action("take_worn", cur.x, cur.y, slot_index)
		return
	if is_wearable_container and button_index == MOUSE_BUTTON_LEFT and held_id > 0 and str(hdef.get("clothing", "n")) == "n":
		var _ok: bool = ws_client.send_tile_action("put_worn", cur.x, cur.y, slot_index)
		return
	if held_id > 0 and str(hdef.get("clothing", "n")) != "n":
		var _ok: bool = ws_client.send_tile_action("wear", cur.x, cur.y, slot_index)
	elif held_id == 0 and worn_oid > 0:
		var _ok: bool = ws_client.send_tile_action("unwear", cur.x, cur.y, slot_index)


func _on_equipment_contained_slot_clicked(slot_index: int, _item_oid: int, _button_index: int) -> void:
	if not _can_accept_gameplay_input() or not is_instance_valid(world_view) or not is_instance_valid(ws_client):
		return
	var cur: Vector2i = world_view.get_local_tile_pos()
	var ed: Dictionary = world_view.get_local_entity_data()
	var held_id: int = int(ed.get("held_object_id", 0))
	if held_id > 0:
		var _ok: bool = ws_client.send_tile_action("take", cur.x, cur.y, slot_index)


func _on_equipment_mount_badge_clicked(_mounted_oid: int, _button_index: int) -> void:
	if not _can_accept_gameplay_input() or not is_instance_valid(world_view) or not is_instance_valid(ws_client):
		return
	var cur: Vector2i = world_view.get_local_tile_pos()
	var dismount_tile: Vector2i = _find_dismount_target_tile(cur)
	var _ok: bool = ws_client.send_tile_action("dismount", dismount_tile.x, dismount_tile.y)


func _on_login_requested(url: String, identifier: String, key: String) -> void:
	_last_login_url = url
	_last_login_identifier = identifier
	_last_login_key = key
	_manual_disconnect = false
	_ping_acc = 0.0
	_last_death_summary = ""
	_last_auth_error = ""
	_pending_chat_admin_cmd = ""
	_returning_from_death = false
	_is_admin = false
	_vog_active = false
	_move_cooldown_sec = 0.0
	_has_last_hover_tile = false
	_has_prev_stats = false
	_prev_food = 0
	_prev_last_ate_id = 0
	_pending_eat_oid = 0
	_reset_movement_prediction()
	if is_instance_valid(hud):
		hud.set_status("正在连接 " + url + " ...")
		hud.set_net_status("connecting")
	var dv: int = asset_loader.data_version if (asset_loader != null and asset_loader.loaded and asset_loader.data_version > 0) else 441
	if is_instance_valid(ws_client):
		var err: int = ws_client.connect_to_server(url, identifier, key, dv)
		if err != OK and is_instance_valid(hud):
			var conn_err: String = "连接失败 (错误码 %d)" % err
			hud.set_status(conn_err)
			if _reconnect_attempting and is_instance_valid(hud.reconnect_modal):
				_reconnect_attempting = false
				hud.show_reconnect_modal(conn_err, _can_quick_reconnect())
			else:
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
	var should_reset_hud: bool = _session_needs_hud_reset or (_last_welcome_entity_id > 0 and eid != _last_welcome_entity_id)
	_session_needs_hud_reset = false
	_last_welcome_entity_id = eid
	_is_admin = str(msg.get("role", "player")) == "admin"
	_was_in_game = true
	_manual_disconnect = false
	_rejoining_from_death = false
	_reconnect_attempting = false
	_has_prev_stats = false
	_prev_food = 0
	_prev_last_ate_id = 0
	_pending_eat_oid = 0
	_reset_movement_prediction()
	if is_instance_valid(world_view):
		world_view.local_entity_id = eid
	if is_instance_valid(hud):
		if should_reset_hud:
			var saved_soul: String = hud._soul_id
			hud.reset_session_panels()
			if saved_soul != "" and str(msg.get("soul_id", "")) == "":
				hud.set_auth_soul_id(saved_soul)
		hud.set_welcome(msg)
		hud.set_net_status("ready")
	if is_instance_valid(ws_client):
		var _p: bool = ws_client.send_ping()


func _on_entity_delta(msg: Dictionary) -> void:
	if not is_instance_valid(world_view):
		return
	world_view.apply_entity_delta(msg)
	_sync_prediction_from_authority()
	var _did_use: bool = _try_execute_pending_use()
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
	"/who", "/pos", "/tp", "/summon", "/spawn", "/age", "/say", "/kick", "/ban", "/unban", "/vog", "/heal", "/give"
]


func _on_chat_submitted(text: String) -> void:
	var trimmed: String = text.strip_edges()
	if trimmed.begins_with("／"):
		trimmed = "/" + trimmed.substr(1)
	var handled_locally: bool = false
	if trimmed.begins_with("/"):
		var normalized: String = trimmed.replace("\t", " ").replace("\n", " ")
		var space_idx: int = normalized.find(" ")
		var cmd: String = (normalized.substr(0, space_idx) if space_idx >= 0 else normalized).to_lower()
		var full_arg: String = normalized.substr(space_idx + 1).strip_edges() if space_idx >= 0 else ""
		if _handle_client_slash_cmd(cmd, full_arg):
			handled_locally = true
		elif _is_admin and ADMIN_SLASH_CMDS.has(cmd):
			var route_heal_to_chat: bool = false
			if cmd == "/heal" and full_arg != "" and is_instance_valid(world_view):
				var ed_h: Dictionary = world_view.get_local_entity_data()
				var h_oid: int = int(ed_h.get("held_object_id", 0))
				var h_def: Dictionary = asset_loader.resolve_object(h_oid) if (h_oid > 0 and asset_loader != null) else {}
				if _is_healing_item(h_def):
					route_heal_to_chat = true
			if route_heal_to_chat:
				handled_locally = false
			else:
				handled_locally = true
				if AdminPanel.DANGEROUS_CMDS.has(cmd):
					if _pending_chat_admin_cmd != trimmed:
						_pending_chat_admin_cmd = trimmed
						_sys_chat("高危管理命令确认: 请再次输入相同命令以执行 -> " + trimmed)
						if is_instance_valid(hud) and ClientSettings.get_int("hideGameUI", 0) == 1:
							hud.apply_settings_visibility()
						return
				_pending_chat_admin_cmd = ""
				if is_instance_valid(ws_client):
					var _ok: bool = ws_client.send_admin_cmd(trimmed)
	if not handled_locally and is_instance_valid(ws_client):
		var _sent: bool = ws_client.send_say_chat(trimmed if trimmed.begins_with("/") else text)
	if is_instance_valid(hud) and ClientSettings.get_int("hideGameUI", 0) == 1:
		hud.apply_settings_visibility()


func _handle_client_slash_cmd(cmd: String, arg: String) -> bool:
	match cmd:
		"/fps":
			if is_instance_valid(hud):
				hud.toggle_fps()
			_sys_chat("FPS 显示已开启" if ClientSettings.get_int("showFps", 0) == 1 else "FPS 显示已关闭")
			return true
		"/ping":
			if is_instance_valid(hud):
				hud.toggle_ping()
			_sys_chat("Ping 显示已开启" if ClientSettings.get_int("showPing", 0) == 1 else "Ping 显示已关闭")
			return true
		"/net":
			if is_instance_valid(hud):
				hud.toggle_net()
			_sys_chat("网络状态显示已开启" if ClientSettings.get_int("showNet", 0) == 1 else "网络状态显示已关闭")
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
			_manual_disconnect = true
			_was_in_game = false
			_last_login_key = ""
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
			if arg == "":
				_sys_chat("用法: /leader <玩家名称>")
			elif is_instance_valid(ws_client):
				var _ok: bool = ws_client.send_say_chat("/lead " + arg)
			return true
		"/follow":
			if arg == "":
				_sys_chat("用法: /follow <玩家名称>")
			elif is_instance_valid(ws_client):
				var _ok: bool = ws_client.send_say_chat("/lead " + arg)
			return true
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
	_reset_movement_prediction()
	var age_yrs: int = int(msg.get("age_years", 0))
	var raw_reason: String = str(msg.get("death_reason", "unknown"))
	var reason_lbl: String = str(DeathModal.REASON_LABELS.get(raw_reason, raw_reason))
	_last_death_summary = "角色死亡 (享年 %d 岁, 死因: %s)" % [age_yrs, reason_lbl]
	if is_instance_valid(hud):
		hud.set_status(_last_death_summary)
		hud.show_death_modal(msg)


func _on_death_return_to_login() -> void:
	_reset_movement_prediction()
	_was_in_game = false
	_rejoining_from_death = false
	_reconnect_attempting = false
	_last_login_key = ""
	if is_instance_valid(ws_client) and ws_client.get_state() != WSClient.State.DISCONNECTED:
		_returning_from_death = true
		ws_client.disconnect_from_server("death_return_to_login")
	else:
		_returning_from_death = false
	if is_instance_valid(world_view):
		world_view.clear_world()


func _on_death_rejoin_requested() -> void:
	_reset_movement_prediction()
	_returning_from_death = false
	_last_death_summary = ""
	if is_instance_valid(world_view):
		world_view.clear_world()
	if not _can_quick_reconnect():
		_was_in_game = false
		if is_instance_valid(hud):
			hud.show_login_panel("缺少上次登录凭据，请重新登录")
		return
	if is_instance_valid(ws_client) and ws_client.get_state() != WSClient.State.DISCONNECTED:
		_rejoining_from_death = true
		ws_client.disconnect_from_server("death_rejoin")
	else:
		_rejoining_from_death = false
		_on_login_requested(_last_login_url, _last_login_identifier, _last_login_key)


func _on_reconnect_requested() -> void:
	if not _can_quick_reconnect():
		_was_in_game = false
		_reconnect_attempting = false
		if is_instance_valid(hud):
			hud.show_login_panel("缺少上次登录凭据，请重新登录")
		return
	_reconnect_attempting = true
	if is_instance_valid(hud) and is_instance_valid(hud.reconnect_modal) and hud.reconnect_modal.is_modal_open():
		hud.reconnect_modal.set_reconnecting(true)
	_on_login_requested(_last_login_url, _last_login_identifier, _last_login_key)


func _on_reconnect_return_to_login() -> void:
	_manual_disconnect = true
	_was_in_game = false
	_reconnect_attempting = false
	_rejoining_from_death = false
	_last_login_key = ""
	if is_instance_valid(ws_client) and ws_client.get_state() != WSClient.State.DISCONNECTED:
		ws_client.disconnect_from_server("user_cancel_reconnect")
	if is_instance_valid(world_view):
		world_view.clear_world()


func _on_disconnected(reason: String) -> void:
	_ping_acc = 0.0
	_is_admin = false
	_vog_active = false
	_move_cooldown_sec = 0.0
	_has_last_hover_tile = false
	_has_prev_stats = false
	_prev_food = 0
	_prev_last_ate_id = 0
	_pending_eat_oid = 0
	_reset_movement_prediction()
	if is_instance_valid(hud):
		hud.set_net_status("disconnected")
	if _rejoining_from_death:
		_rejoining_from_death = false
		_session_needs_hud_reset = true
		_last_death_summary = ""
		if is_instance_valid(world_view):
			world_view.clear_world()
		_on_login_requested(_last_login_url, _last_login_identifier, _last_login_key)
		return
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
	var had_auth_error: bool = _last_auth_error != ""
	var had_death_summary: bool = _last_death_summary != ""
	if had_auth_error:
		display_reason = _last_auth_error
		_last_auth_error = ""
	elif had_death_summary:
		if reason == "1000:session_ended":
			display_reason = _last_death_summary
		else:
			display_reason = _last_death_summary + " (" + reason + ")"
		_last_death_summary = ""
	elif _manual_disconnect and reason.contains("user_disconnect"):
		display_reason = "已手动断开连接"
	var was_unexpected_ingame: bool = (
		(_was_in_game or _reconnect_attempting)
		and not _manual_disconnect
		and not had_auth_error
		and not had_death_summary
	)
	_reconnect_attempting = false
	if was_unexpected_ingame and is_instance_valid(hud):
		_session_needs_hud_reset = true
		hud.reset_session_panels()
		hud.show_reconnect_modal(display_reason, _can_quick_reconnect())
		return
	_was_in_game = false
	_manual_disconnect = false
	_session_needs_hud_reset = true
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
	if is_instance_valid(hud) and is_instance_valid(hud.settings_page) and hud.settings_page.visible:
		hud.settings_page.set_update_check_status("发现新版本 v%s" % str(plan.get("latest_version", "")))
	if is_instance_valid(hud) and is_instance_valid(hud.update_modal):
		hud.update_modal.show_update_plan(plan)


func _on_update_not_needed() -> void:
	if is_instance_valid(hud) and is_instance_valid(hud.settings_page):
		hud.settings_page.set_update_check_status("当前已是最新版本")
	if is_instance_valid(hud) and is_instance_valid(hud.update_modal) and hud.update_modal.is_modal_open():
		hud.update_modal.set_error("当前已是最新版本，请确认服务端版本要求")


func _on_update_check_failed(err_msg: String) -> void:
	if is_instance_valid(hud) and is_instance_valid(hud.update_modal) and hud.update_modal.is_modal_open():
		hud.update_modal.set_error(err_msg)
	elif is_instance_valid(hud) and is_instance_valid(hud.settings_page):
		hud.settings_page.set_update_check_status("检查更新失败: " + err_msg)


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
