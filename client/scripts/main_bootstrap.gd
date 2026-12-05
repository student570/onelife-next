class_name MainBootstrap
extends RefCounted
## Scene bootstrap, signal wiring, settings application, and lifecycle helpers for OneLifeMain.


const MISSING_CATALOG_UI_MSG: String = "未找到本地资产包（client_catalog.msgpack），请先编译资产或使用 --assets-dir / ONELIFE_ASSETS_DIR 指定路径"


static func _normalize_assets_dir(raw_path: String) -> String:
	var p: String = raw_path.strip_edges()
	if p == "":
		return ""
	if p == "res://" or p == "user://" or p == "/":
		return p
	while p.ends_with("/") and p.length() > 1 and not p.ends_with("://"):
		p = p.substr(0, p.length() - 1)
	return p


static func extract_cmdline_assets_dir(cmdline_args: PackedStringArray) -> String:
	var n: int = cmdline_args.size()
	for i: int in range(n):
		var arg: String = cmdline_args[i].strip_edges()
		if arg.begins_with("--assets-dir="):
			var val: String = _normalize_assets_dir(arg.substr("--assets-dir=".length()))
			if val != "":
				return val
		elif arg == "--assets-dir" and i + 1 < n:
			var next_val: String = _normalize_assets_dir(cmdline_args[i + 1])
			if next_val != "" and not next_val.begins_with("--"):
				return next_val
	return ""


static func resolve_assets_root_from(cmdline_args: PackedStringArray, env_assets_dir: String, res_assets_dir: String, dev_dist_assets_dir: String, allow_dev_fallback: bool) -> String:
	for raw_arg: String in cmdline_args:
		if raw_arg.strip_edges() == "--no-auto-assets":
			return ""
	var cli_dir: String = extract_cmdline_assets_dir(cmdline_args)
	if cli_dir != "":
		return cli_dir
	var env_dir: String = _normalize_assets_dir(env_assets_dir)
	if env_dir.to_lower() == "none":
		return ""
	if env_dir != "":
		return env_dir
	var norm_res: String = _normalize_assets_dir(res_assets_dir)
	if norm_res != "" and FileAccess.file_exists(norm_res.path_join("client_catalog.msgpack")):
		return norm_res
	var norm_dev: String = _normalize_assets_dir(dev_dist_assets_dir)
	if allow_dev_fallback and norm_dev != "" and FileAccess.file_exists(norm_dev.path_join("client_catalog.msgpack")):
		return norm_dev
	return norm_res if norm_res != "" else "res://assets"


static func resolve_assets_root() -> String:
	var args: PackedStringArray = UpdateFileOps._collect_runtime_cmdline_args()
	var env_dir: String = OS.get_environment("ONELIFE_ASSETS_DIR")
	var proj_abs: String = _normalize_assets_dir(ProjectSettings.globalize_path("res://"))
	var dev_dist_dir: String = proj_abs.get_base_dir().path_join("dist/assets")
	return resolve_assets_root_from(args, env_dir, "res://assets", dev_dist_dir, UpdateFileOps.is_dev_runtime())


static func is_local_catalog_missing(main: OneLifeMain) -> bool:
	return main.asset_loader == null or not main.asset_loader.loaded


static func handle_missing_catalog_on_login(main: OneLifeMain) -> void:
	var cat_path: String = str(main.get_meta("_missing_catalog_path", ""))
	var detail: String = MISSING_CATALOG_UI_MSG if cat_path == "" else ("%s (预期路径: %s)" % [MISSING_CATALOG_UI_MSG, cat_path])
	push_warning("Main: " + detail)
	if is_instance_valid(main.hud):
		main.hud.set_login_busy(false)
		main.hud.set_status(MISSING_CATALOG_UI_MSG)
		main.hud.set_login_feedback(MISSING_CATALOG_UI_MSG, true)
		if is_instance_valid(main.hud.login_screen):
			main.hud.login_screen.refresh_asset_status(main.asset_loader, true)


static func setup(main: OneLifeMain) -> void:
	var _patch_loaded: bool = UpdateManager.apply_startup_patches()
	var auto_fps: int = main._compute_auto_fps()
	ClientSettings.apply_runtime(auto_fps)

	var resolved_root: String = resolve_assets_root()
	main.set_meta("_resolved_assets_root", resolved_root)

	main.asset_loader = AssetBundleLoader.new()
	main.asset_loader._assets_root = resolved_root
	main.anim_loader = AnimationBundleLoader.new()
	main.asset_loader.animation_loader = main.anim_loader
	var _ae: int = 0
	_ae = main.asset_loader.catalog_load_completed.connect(main._on_catalog_load_completed)
	_ae = main.asset_loader.animations_load_completed.connect(main._on_animations_load_completed)

	var cat_path: String = "" if resolved_root == "" else UpdateManager.resolve_asset_path("client_catalog.msgpack", resolved_root)
	var anim_path: String = "" if resolved_root == "" else UpdateManager.resolve_asset_path("client_animations.msgpack", resolved_root)
	main.asset_loader.register_animations_hook(anim_path)
	var has_cat: bool = cat_path != "" and FileAccess.file_exists(cat_path)
	var has_anim: bool = anim_path != "" and FileAccess.file_exists(anim_path)
	main.set_meta("_missing_local_catalog", not has_cat)
	main.set_meta("_missing_catalog_path", cat_path)
	if has_cat and has_anim:
		main.asset_loader.load_bundle_async(cat_path, anim_path, resolved_root, false)
	else:
		if has_cat:
			var _cat_tid: int = main.asset_loader.load_catalog_async(cat_path, resolved_root, false)
		else:
			push_warning("Main: 未找到本地资产包（client_catalog.msgpack）: %s" % cat_path)
		if has_anim:
			var _anim_tid: int = main.asset_loader.load_animations_async(anim_path, false)
		else:
			push_warning("Main: animations bundle not found: %s" % anim_path)
	var init_assets_root: String = main.asset_loader.get_assets_root()
	if init_assets_root == "":
		init_assets_root = resolved_root
	UiTheme.configure_assets_root(init_assets_root)

	main.audio_manager = AudioManager.new()
	main.add_child(main.audio_manager)
	var music_paths_v: Variant = main.asset_loader.call("get_music_paths") if main.asset_loader.has_method("get_music_paths") else ([] as Array[String])
	var music_paths: Array = music_paths_v if music_paths_v is Array else []
	main.audio_manager.configure(init_assets_root, main.asset_loader.sounds, music_paths)

	main.ws_client = WSClient.new()
	main.add_child(main.ws_client)

	main.world_view = WorldView.new()
	main.world_view.asset_loader = main.asset_loader
	main.world_view.anim_loader = main.anim_loader
	main.world_view.audio_manager = main.audio_manager
	main.add_child(main.world_view)

	main.hud = HudPanel.new()
	main.hud.asset_loader = main.asset_loader
	main.add_child(main.hud)
	if not has_cat and is_instance_valid(main.hud):
		if is_instance_valid(main.hud.login_screen):
			main.hud.login_screen.refresh_asset_status(main.asset_loader, true)
		main.hud.set_login_feedback(MISSING_CATALOG_UI_MSG, true)

	_wire_signals(main)


static func _wire_signals(main: OneLifeMain) -> void:
	var _e: int = 0
	_e = main.world_view.tile_object_moved.connect(main._on_tile_object_moved)
	if main.world_view.has_signal("chunk_biomes_updated"):
		_e = main.world_view.connect("chunk_biomes_updated", main._on_chunk_biomes_updated)
	_e = main.hud.login_requested.connect(main._on_login_requested)
	_e = main.hud.mute_toggled.connect(main.audio_manager.set_muted)
	_e = main.hud.death_rejoin_requested.connect(main._on_death_rejoin_requested)
	if is_instance_valid(main.hud.chat_panel):
		_e = main.hud.chat_panel.chat_submitted.connect(main._on_chat_submitted)
	if is_instance_valid(main.hud.social_panel):
		_e = main.hud.social_panel.social_cmd_requested.connect(main.ws_client.send_social_cmd)
	if is_instance_valid(main.hud.admin_panel):
		_e = main.hud.admin_panel.admin_cmd_requested.connect(main.ws_client.send_admin_cmd)
	if is_instance_valid(main.hud.death_modal):
		_e = main.hud.death_modal.return_to_login_requested.connect(main._on_death_return_to_login)
	if is_instance_valid(main.hud.reconnect_modal):
		_e = main.hud.reconnect_modal.reconnect_requested.connect(main._on_reconnect_requested)
		_e = main.hud.reconnect_modal.return_to_login_requested.connect(main._on_reconnect_return_to_login)
	if is_instance_valid(main.hud.equipment_bar):
		_e = main.hud.equipment_bar.clothing_slot_clicked.connect(main._on_equipment_clothing_slot_clicked)
		_e = main.hud.equipment_bar.contained_slot_clicked.connect(main._on_equipment_contained_slot_clicked)
		_e = main.hud.equipment_bar.mount_badge_clicked.connect(main._on_equipment_mount_badge_clicked)
	_e = main.hud.cancel_login_requested.connect(main._on_disconnect_requested)
	_e = main.hud.quit_game_requested.connect(main._on_quit_game_requested)
	if is_instance_valid(main.hud.settings_page):
		_e = main.hud.settings_page.settings_applied.connect(main._apply_settings_to_world_and_audio)
		_e = main.hud.settings_page.mute_changed.connect(func(is_muted: bool) -> void: main.audio_manager.set_muted(is_muted, false))
		_e = main.hud.settings_page.sfx_volume_changed.connect(main.audio_manager.set_sfx_volume)
		_e = main.hud.settings_page.music_off_changed.connect(main._on_music_off_changed)
		_e = main.hud.settings_page.music_volume_changed.connect(main._on_music_volume_changed)
		_e = main.hud.settings_page.hover_highlight_changed.connect(main._on_hover_highlight_changed)
		_e = main.hud.settings_page.check_update_requested.connect(main._on_check_update_requested)
		_e = main.hud.settings_page.disconnect_requested.connect(main._on_disconnect_requested)
		_e = main.hud.settings_page.quit_game_requested.connect(main._on_quit_game_requested)

	_e = main.ws_client.auth_received.connect(main._on_auth_received)
	_e = main.ws_client.welcome_received.connect(main._on_welcome_received)
	_e = main.ws_client.chunk_delta_received.connect(main._on_chunk_delta)
	_e = main.ws_client.entity_delta_received.connect(main._on_entity_delta)
	_e = main.ws_client.stats_received.connect(main._on_stats_received)
	main._apply_settings_to_world_and_audio(false)
	_e = main.ws_client.death_received.connect(main._on_death_received)
	_e = main.ws_client.soul_awaken_received.connect(main.hud.set_soul_awaken)
	if is_instance_valid(main.hud.social_panel):
		_e = main.ws_client.social_invite_received.connect(main.hud.social_panel.show_invite)
		_e = main.ws_client.social_update_received.connect(main.hud.social_panel.update_social)
	_e = main.ws_client.chat_event_received.connect(main._on_chat_event)
	_e = main.ws_client.admin_resp_received.connect(main._on_admin_resp)
	_e = main.ws_client.vog_state_received.connect(main._on_vog_state)
	_e = main.ws_client.disconnected.connect(main._on_disconnected)
	_e = main.ws_client.protocol_error.connect(main._on_protocol_error)
	_e = main.ws_client.pong_received.connect(main._on_pong_received)

	main.update_manager = UpdateManager.new()
	main.add_child(main.update_manager)
	_e = main.update_manager.update_available.connect(main._on_update_available)
	_e = main.update_manager.update_not_needed.connect(main._on_update_not_needed)
	_e = main.update_manager.update_check_failed.connect(main._on_update_check_failed)
	_e = main.update_manager.update_progress.connect(main._on_update_progress)
	_e = main.update_manager.update_completed.connect(main._on_update_completed)
	_e = main.update_manager.update_failed.connect(main._on_update_failed)
	if is_instance_valid(main.hud.update_modal):
		_e = main.hud.update_modal.update_confirmed.connect(main.update_manager.start_incremental_update)
		_e = main.hud.update_modal.update_cancelled.connect(main.update_manager.cancel_update)
		_e = main.hud.update_modal.restart_requested.connect(main._on_update_restart_requested)
		_e = main.hud.update_modal.retry_check_requested.connect(main._on_update_retry_check_requested)
		_e = main.hud.update_modal.open_settings_requested.connect(main._on_update_open_settings_requested)
	if DisplayServer.get_name() != "headless" and UpdateManager.is_overlay_updates_allowed():
		main.update_manager.check_for_updates(false)


static func process_frame(main: OneLifeMain, delta: float) -> void:
	if main.asset_loader != null and main.asset_loader.is_loading_async():
		var _active_async: int = main.asset_loader.poll_async_tasks()
	if is_instance_valid(main.hud):
		main.hud.tick_debug_overlay(delta)
	if is_instance_valid(main.ws_client):
		main.ws_client.poll_network()
		if main.ws_client.is_connected_ready():
			main._ping_acc += delta
			if main._ping_acc >= OneLifeMain.HEARTBEAT_INTERVAL_SEC:
				main._ping_acc = 0.0
				var _ping_ok: bool = main.ws_client.send_ping()
	main._process_movement_pacing(delta)


static func reset_movement_prediction(main: OneLifeMain) -> void:
	main._click_path_queue.clear()
	main._pending_use.clear()
	main._in_flight_steps.clear()
	main._in_flight_wait_sec = 0.0
	main._has_predicted_tile = false
	main._predicted_tile = Vector2i.ZERO
	main._buffered_move_dir = Vector2i.ZERO
	main._buffered_move_ttl = 0.0
	if is_instance_valid(main.world_view):
		main.world_view.clear_local_visual_target()


static func get_held_move_dir(allow_diagonal: bool = true) -> Vector2i:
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


static func is_hard_blocking_modal_open(main: OneLifeMain) -> bool:
	if not is_instance_valid(main.hud):
		return false
	return (
		(is_instance_valid(main.hud.death_modal) and main.hud.death_modal.is_modal_open())
		or (is_instance_valid(main.hud.reconnect_modal) and main.hud.reconnect_modal.is_modal_open())
		or (is_instance_valid(main.hud.update_modal) and main.hud.update_modal.is_modal_open())
		or (is_instance_valid(main.hud.login_screen) and main.hud.login_screen.visible)
	)


static func _refresh_world_after_catalog(wv: WorldView) -> void:
	if not is_instance_valid(wv):
		return
	if not wv._tiles.is_empty():
		wv._tile_contained_cache.clear()
		for coord_v: Variant in wv._tiles.keys():
			if coord_v is Vector2i:
				var coord: Vector2i = coord_v
				var td: Dictionary = wv._to_dict(wv._tiles.get(coord, {}))
				var floor_id: int = int(td.get("floor_id", 0))
				var oid: int = int(td.get("object_id", 0))
				if floor_id > 0:
					WorldViewTiles.refresh_floor_visual(wv, coord, floor_id)
				if oid > 0:
					WorldViewTiles.refresh_tile_visual(wv, coord, oid, false)
	if not wv._entities.is_empty():
		for eid_v: Variant in wv._entities.keys():
			var eid: int = int(eid_v)
			var ed: Dictionary = wv._to_dict(wv._entities.get(eid_v, {}))
			WorldViewEntities.refresh_entity_visual(wv, eid, ed)


static func on_catalog_load_completed(main: OneLifeMain, cat_res: Dictionary) -> void:
	if not bool(cat_res.get("ok", false)):
		var err_txt: String = str(cat_res.get("error", "unknown"))
		main.set_meta("_missing_local_catalog", true)
		push_error("Main: failed to load catalog: %s" % err_txt)
		if is_instance_valid(main.hud) and is_instance_valid(main.hud.login_screen):
			main.hud.login_screen.refresh_asset_status(main.asset_loader, true)
		if main.has_meta("_pending_catalog_login"):
			main.remove_meta("_pending_catalog_login")
			if is_instance_valid(main.hud):
				main.hud.set_login_busy(false)
				main.hud.set_login_feedback("资源加载失败: " + err_txt, true)
		return
	main.set_meta("_missing_local_catalog", false)
	UpdateManager.set_local_data_version(main.asset_loader.data_version)
	var cat_root: String = main.asset_loader.get_assets_root()
	if cat_root == "":
		cat_root = str(main.get_meta("_resolved_assets_root", "res://assets"))
	UiTheme.configure_assets_root(cat_root)
	if is_instance_valid(main.audio_manager):
		var music_paths_v: Variant = main.asset_loader.call("get_music_paths") if main.asset_loader.has_method("get_music_paths") else ([] as Array[String])
		var music_paths: Array = music_paths_v if music_paths_v is Array else []
		main.audio_manager.update_catalog_audio(cat_root, main.asset_loader.sounds, music_paths)
	if is_instance_valid(main.world_view) and (not main.world_view._tiles.is_empty() or not main.world_view._entities.is_empty()):
		_refresh_world_after_catalog(main.world_view)
	if is_instance_valid(main.hud) and is_instance_valid(main.hud.login_screen):
		main.hud.login_screen.refresh_asset_status(main.asset_loader)
	if is_instance_valid(main.hud) and is_instance_valid(main.hud.login_backdrop):
		main.hud.login_backdrop.refresh_ground_overlay()
	if main.has_meta("_pending_catalog_login"):
		var pending_v: Variant = main.get_meta("_pending_catalog_login")
		main.remove_meta("_pending_catalog_login")
		if pending_v is Dictionary:
			var pending: Dictionary = pending_v
			MainNetHandlers.on_login_requested(
				main,
				str(pending.get("url", "")),
				str(pending.get("identifier", "")),
				str(pending.get("key", ""))
			)


static func apply_settings_to_world_and_audio(main: OneLifeMain, sync_audio: bool = true) -> void:
	ClientSettings.ensure_loaded()
	if sync_audio and is_instance_valid(main.audio_manager):
		main.audio_manager.sync_from_settings()
	var hover_enabled: bool = ClientSettings.get_int("showMouseOverHighlights", 1) == 1
	if is_instance_valid(main.world_view):
		if main.world_view.has_method("set_hover_highlight_enabled"):
			main.world_view.call("set_hover_highlight_enabled", hover_enabled)
	if not hover_enabled and is_instance_valid(main.hud):
		main._has_last_hover_tile = false
		main.hud.set_hover_info("")


static func on_hover_highlight_changed(main: OneLifeMain, enabled: bool) -> void:
	ClientSettings.set_value("showMouseOverHighlights", 1 if enabled else 0, false)
	if is_instance_valid(main.world_view) and main.world_view.has_method("set_hover_highlight_enabled"):
		main.world_view.call("set_hover_highlight_enabled", enabled)
	if not enabled and is_instance_valid(main.hud):
		main._has_last_hover_tile = false
		main.hud.set_hover_info("")


static func on_chat_event(main: OneLifeMain, msg: Dictionary) -> void:
	var blocked: bool = false
	if is_instance_valid(main.hud) and is_instance_valid(main.hud.chat_panel):
		blocked = main.hud.chat_panel.is_message_blocked(msg)
		main.hud.chat_panel.append_chat(msg)
	if not blocked and is_instance_valid(main.world_view):
		main.world_view.show_entity_chat_bubble(msg)


static func on_admin_resp(main: OneLifeMain, msg: Dictionary) -> void:
	if not is_instance_valid(main.hud) or not is_instance_valid(main.hud.admin_panel):
		return
	main.hud.admin_panel.append_response(msg)
	if not main.hud.admin_panel.visible and is_instance_valid(main.hud.chat_panel):
		main.hud.chat_panel.append_chat({
			"speaker_name": "", "text": str(msg.get("text", "")),
			"is_system": true, "is_error": not bool(msg.get("ok", false)), "is_curse": false,
		})


static func on_update_available(main: OneLifeMain, plan: Dictionary) -> void:
	if is_instance_valid(main.hud) and is_instance_valid(main.hud.settings_page) and main.hud.settings_page.visible:
		main.hud.settings_page.set_update_check_status("发现新版本 v%s" % str(plan.get("latest_version", "")))
	if is_instance_valid(main.hud):
		main.hud.show_update_plan(plan)


static func on_update_not_needed(main: OneLifeMain) -> void:
	if is_instance_valid(main.hud) and is_instance_valid(main.hud.settings_page):
		main.hud.settings_page.set_update_check_status("当前已是最新版本")
	if is_instance_valid(main.hud) and is_instance_valid(main.hud.update_modal) and (main.hud.update_modal.is_modal_open() or main.hud.is_update_modal_pending_reopen()):
		main.hud.update_modal.set_error("当前已是最新版本，请确认服务端版本要求")


static func on_update_check_failed(main: OneLifeMain, err_msg: String) -> void:
	var update_active: bool = is_instance_valid(main.hud) and is_instance_valid(main.hud.update_modal) and (main.hud.update_modal.is_modal_open() or main.hud.is_update_modal_pending_reopen())
	if update_active:
		main.hud.update_modal.set_error(err_msg)
	if is_instance_valid(main.hud) and is_instance_valid(main.hud.settings_page) and (not update_active or main.hud.settings_page.visible):
		main.hud.settings_page.set_update_check_status("检查更新失败: " + err_msg)
