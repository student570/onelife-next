class_name OneLifeMain
extends Node2D
## Main scene controller wiring WSClient, AssetBundleLoader, WorldView, AudioManager, and Phase 3B-3 UI panels.

const HEARTBEAT_INTERVAL_SEC: float = 15.0
const MOVE_STEP_INTERVAL_SEC: float = 0.25
const MAX_CLICK_PATH_STEPS: int = 64
const ASTAR_EXPANSION_BUDGET: int = 512
const CLICK_STEP_TIMEOUT_SEC: float = 0.45
const MAX_IN_FLIGHT_STEPS: int = 3
const MOVE_TAP_BUFFER_SEC: float = 0.14
const PREDICTION_SNAP_DIST: float = 2.5
const MIN_TARGET_FPS: int = 30
const MAX_TARGET_FPS: int = 240
const SOFTWARE_RENDERER_MAX_FPS: int = 60
const DEFAULT_TARGET_FPS: int = 60
const HEAL_ITEM_IDS: PackedInt32Array = [
	192, 1126, 1373, 1374, 1378, 1386, 1389, 3068, 3605, 5860, 5861, 5862, 5863
]
const HEAL_ITEM_KEYWORDS: PackedStringArray = [
	"bandage", "sterile", "sterile wool pad", "无菌羊毛垫", "salve", "poultice", "sanitary pad", "gauze pad", "antivenom", "绷带", "药膏"
]
const HEAL_ITEM_EXCLUDED_KEYWORDS: PackedStringArray = ["dirty", "bloody", "sealed"]
const NON_RIDEABLE_TEST_IDS: PackedInt32Array = [4735, 4960, 4963]
const ADMIN_SLASH_CMDS: PackedStringArray = [
	"/who", "/pos", "/tp", "/summon", "/spawn", "/age", "/say", "/kick", "/ban", "/unban", "/vog", "/heal", "/give"
]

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
var _buffered_move_dir: Vector2i = Vector2i.ZERO
var _buffered_move_ttl: float = 0.0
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
var _survival_alerts: SurvivalAlertController = SurvivalAlertController.new()

static func _compute_target_fps(refresh_hz: float, adapter_name: String) -> int:
	var base_fps: int = roundi(refresh_hz) if refresh_hz > 0.0 else DEFAULT_TARGET_FPS
	var clamped: int = clampi(base_fps, MIN_TARGET_FPS, MAX_TARGET_FPS)
	var lower_adapter: String = adapter_name.to_lower()
	if lower_adapter.contains("llvmpipe") or lower_adapter.contains("softpipe") or lower_adapter.contains("swiftshader"):
		return mini(clamped, SOFTWARE_RENDERER_MAX_FPS)
	return clamped

func _compute_auto_fps() -> int:
	return _compute_target_fps(DisplayServer.screen_get_refresh_rate(), RenderingServer.get_video_adapter_name())

func _ready() -> void:
	MainBootstrap.setup(self)
	if is_instance_valid(hud) and is_instance_valid(hud.equipment_bar):
		var _ce_mc: int = hud.equipment_bar.mount_contained_slot_clicked.connect(_on_equipment_mount_contained_slot_clicked)

func _on_disconnect_requested() -> void:
	MainNetHandlers.on_disconnect_requested(self)

func _on_quit_game_requested() -> void:
	if is_instance_valid(ws_client):
		ws_client.disconnect_from_server("client_quit")
	var tree: SceneTree = get_tree()
	if tree != null:
		tree.quit()

func _on_catalog_load_completed(cat_res: Dictionary) -> void:
	MainBootstrap.on_catalog_load_completed(self, cat_res)

func _on_animations_load_completed(anim_res: Dictionary) -> void:
	if not bool(anim_res.get("ok", false)):
		push_warning("Main: failed to load animations: %s" % str(anim_res.get("error", "unknown")))

func _exit_tree() -> void:
	if asset_loader != null:
		asset_loader.wait_all_async()

func _process(delta: float) -> void:
	MainBootstrap.process_frame(self, delta)

func _input(event: InputEvent) -> void:
	MainInputController.handle_input(self, event)

func _is_input_connected() -> bool:
	return _force_input_ready or (is_instance_valid(ws_client) and ws_client.is_connected_ready())

func _has_text_focus() -> bool:
	var vp: Viewport = get_viewport()
	var focus_owner: Control = vp.gui_get_focus_owner() if vp != null else null
	return focus_owner is LineEdit or focus_owner is TextEdit

func _can_accept_gameplay_input() -> bool:
	return _is_input_connected() and not (is_instance_valid(hud) and hud.is_blocking_modal_open()) and not _has_text_focus()

func _clear_click_path() -> void:
	_click_path_queue.clear()
	_pending_use.clear()
	_buffered_move_dir = Vector2i.ZERO
	_buffered_move_ttl = 0.0

func _reset_movement_prediction() -> void:
	MainBootstrap.reset_movement_prediction(self)

func _get_held_move_dir(allow_diagonal: bool = true) -> Vector2i:
	return MainBootstrap.get_held_move_dir(allow_diagonal)

func _send_move_to_tile(tile: Vector2i) -> void:
	if is_instance_valid(ws_client):
		var _sent: bool = ws_client.send_move(tile.x, tile.y)

func _dispatch_predicted_step(next_tile: Vector2i, dir_hint: Vector2i) -> void:
	MainPathfinding.dispatch_predicted_step(self, next_tile, dir_hint)

static func _heap_push(nodes: Array[Vector2i], scores: Array[int], node: Vector2i, score: int) -> void:
	MainPathfinding.heap_push(nodes, scores, node, score)

static func _heap_pop(nodes: Array[Vector2i], scores: Array[int]) -> Vector2i:
	return MainPathfinding.heap_pop(nodes, scores)

func _build_click_path(start: Vector2i, goal: Vector2i) -> void:
	MainPathfinding.build_click_path(self, start, goal)

func _effective_move_step_interval() -> float:
	return MainPathfinding.effective_move_step_interval(self)

func _sync_prediction_from_authority(local_delta_unchanged_state: bool = false) -> void:
	MainPathfinding.sync_prediction_from_authority(self, local_delta_unchanged_state)

func _resolve_entity_tile(target_eid: int, fallback_tile: Vector2i) -> Vector2i:
	return MainClickActions.resolve_entity_tile(self, target_eid, fallback_tile)

func _try_execute_pending_use() -> bool:
	return MainClickActions.try_execute_pending_use(self)

func _on_tile_object_moved(from_coord: Vector2i, to_coord: Vector2i, oid: int) -> void:
	MainClickActions.on_tile_object_moved(self, from_coord, to_coord, oid)

func _resolve_wasd_step(base_tile: Vector2i, held_dir: Vector2i) -> Vector2i:
	return MainPathfinding.resolve_wasd_step(self, base_tile, held_dir)

func _process_movement_pacing(delta: float) -> void:
	MainPathfinding.process_movement_pacing(self, delta)

func _open_chat_input(prefill: String = "") -> void:
	MainInputController.open_chat_input(self, prefill)

func _find_f_key_target(cur: Vector2i, ed: Dictionary, hdef: Dictionary) -> Vector2i:
	return MainItemHelpers.find_f_key_target(self, cur, ed, hdef)

func _is_hard_blocking_modal_open() -> bool:
	return MainBootstrap.is_hard_blocking_modal_open(self)

func _unhandled_input(event: InputEvent) -> void:
	MainInputController.handle_unhandled_input(self, event)

func _resolve_left_click_action(held_id: int, target_oid: int) -> String:
	return MainItemHelpers.resolve_left_click_action(self, held_id, target_oid)

func _is_healing_item(obj_def: Dictionary) -> bool:
	return MainItemHelpers.is_healing_item(obj_def)

func _is_object_rideable(obj_def: Dictionary) -> bool:
	return MainItemHelpers.is_object_rideable(obj_def)

func _is_object_side_access(obj_def: Dictionary) -> bool:
	return MainItemHelpers.is_object_side_access(obj_def)

func _find_side_access_goal(start: Vector2i, target: Vector2i, tdef: Dictionary) -> Vector2i:
	return MainPathfinding.find_side_access_goal(self, start, target, tdef)

func _can_put_into(item_def: Dictionary, container_def: Dictionary) -> bool:
	return MainItemHelpers.can_put_into(item_def, container_def)

func _find_mount_target_tile(cur: Vector2i) -> Vector2i:
	return MainItemHelpers.find_mount_target_tile(self, cur)

func _find_dismount_target_tile(cur: Vector2i) -> Vector2i:
	return MainItemHelpers.find_dismount_target_tile(self, cur)

func _has_any_worn_clothing(ed: Dictionary) -> bool:
	return MainItemHelpers.has_any_worn_clothing(ed)

func _handle_left_click(cur_tile: Vector2i, tile: Vector2i) -> void:
	MainClickActions.handle_left_click(self, cur_tile, tile)

func _handle_right_click(cur_tile: Vector2i, tile: Vector2i) -> void:
	MainClickActions.handle_right_click(self, cur_tile, tile)

func _can_quick_reconnect() -> bool:
	return _last_login_url != "" and _last_login_identifier != ""

func _apply_settings_to_world_and_audio(sync_audio: bool = true) -> void:
	MainBootstrap.apply_settings_to_world_and_audio(self, sync_audio)

func _on_sfx_volume_changed(volume: float) -> void:
	ClientSettings.set_value("soundEffectsLoudness", clampf(volume, 0.0, 1.0), false)

func _on_music_off_changed(music_off: bool) -> void:
	if is_instance_valid(audio_manager):
		audio_manager.set_music_off(music_off)

func _on_music_volume_changed(volume: float) -> void:
	if is_instance_valid(audio_manager):
		audio_manager.set_music_volume(volume)

func _on_hover_highlight_changed(enabled: bool) -> void:
	MainBootstrap.on_hover_highlight_changed(self, enabled)

func _on_check_update_requested(manifest_url: String) -> void:
	if is_instance_valid(update_manager):
		update_manager.check_for_updates(true, manifest_url)

func _sync_biomes_to_compass(fallback_chunk_msg: Dictionary = {}) -> void:
	MainNetHandlers.sync_biomes_to_compass(self, fallback_chunk_msg)

func _on_chunk_biomes_updated(cx: int, cy: int, biomes: PackedInt32Array) -> void:
	if is_instance_valid(hud) and is_instance_valid(hud.compass_widget) and not biomes.is_empty():
		hud.compass_widget.update_biome_chunks({Vector2i(cx, cy): biomes})
		return
	_sync_biomes_to_compass()

func _on_chunk_delta(msg: Dictionary) -> void:
	if is_instance_valid(world_view):
		world_view.apply_chunk_delta(msg)

func _on_stats_received(msg: Dictionary) -> void:
	MainNetHandlers.on_stats_received(self, msg)

func _on_equipment_clothing_slot_clicked(slot_index: int, worn_oid: int, button_index: int) -> void:
	MainClickActions.on_equipment_clothing_slot_clicked(self, slot_index, worn_oid, button_index)

func _on_equipment_contained_slot_clicked(slot_index: int, item_oid: int, button_index: int) -> void:
	MainClickActions.on_equipment_contained_slot_clicked(self, slot_index, item_oid, button_index)

func _on_equipment_mount_badge_clicked(mounted_oid: int, button_index: int) -> void:
	MainClickActions.on_equipment_mount_badge_clicked(self, mounted_oid, button_index)

func _on_equipment_mount_contained_slot_clicked(slot_index: int, item_oid: int, button_index: int) -> void:
	MainClickActions.on_equipment_mount_contained_slot_clicked(self, slot_index, item_oid, button_index)

func _on_login_requested(url: String, identifier: String, key: String) -> void:
	MainNetHandlers.on_login_requested(self, url, identifier, key)

func _on_auth_received(msg: Dictionary) -> void:
	MainNetHandlers.on_auth_received(self, msg)

func _on_welcome_received(msg: Dictionary) -> void:
	MainNetHandlers.on_welcome_received(self, msg)

func _on_entity_delta(msg: Dictionary) -> void:
	MainNetHandlers.on_entity_delta(self, msg)

func _on_chat_submitted(text: String) -> void:
	MainSlashCommands.on_chat_submitted(self, text)

func _handle_client_slash_cmd(cmd: String, arg: String) -> bool:
	return MainSlashCommands.handle_client_slash_cmd(self, cmd, arg)

func _sys_chat(txt: String) -> void:
	if is_instance_valid(hud) and is_instance_valid(hud.chat_panel):
		hud.chat_panel.append_chat({"speaker_name": "", "text": txt, "is_system": true})

func _on_chat_event(msg: Dictionary) -> void:
	MainBootstrap.on_chat_event(self, msg)

func _on_admin_resp(msg: Dictionary) -> void:
	MainBootstrap.on_admin_resp(self, msg)

func _on_vog_state(msg: Dictionary) -> void:
	_vog_active = HudStatsBinder.safe_bool(msg, "enabled", false)
	_clear_click_path()
	if is_instance_valid(hud):
		hud.set_vog_state(msg)
	if is_instance_valid(world_view):
		world_view.set_vog_state(msg)

func _on_death_received(msg: Dictionary) -> void:
	MainNetHandlers.on_death_received(self, msg)

func _on_death_return_to_login() -> void:
	MainNetHandlers.on_death_return_to_login(self)

func _on_death_rejoin_requested() -> void:
	MainNetHandlers.on_death_rejoin_requested(self)

func _on_reconnect_requested() -> void:
	MainNetHandlers.on_reconnect_requested(self)

func _on_reconnect_return_to_login() -> void:
	MainNetHandlers.on_reconnect_return_to_login(self)

func _on_disconnected(reason: String) -> void:
	MainNetHandlers.on_disconnected(self, reason)

func _on_protocol_error(err: String) -> void:
	if is_instance_valid(hud):
		hud.set_status("协议错误: " + err)

func _on_pong_received(msg: Dictionary) -> void:
	var sent_ms: int = HudStatsBinder.safe_int(msg, "client_ts_ms", 0)
	if sent_ms > 0 and is_instance_valid(hud):
		hud.set_ping_ms(maxi(0, Time.get_ticks_msec() - sent_ms))

func _on_update_available(plan: Dictionary) -> void:
	MainBootstrap.on_update_available(self, plan)

func _on_update_retry_check_requested() -> void:
	if is_instance_valid(update_manager):
		update_manager.check_for_updates(true)

func _on_update_open_settings_requested() -> void:
	if is_instance_valid(hud):
		hud.open_settings_modal(true)

func _on_update_not_needed() -> void:
	MainBootstrap.on_update_not_needed(self)

func _on_update_check_failed(err_msg: String) -> void:
	MainBootstrap.on_update_check_failed(self, err_msg)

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
