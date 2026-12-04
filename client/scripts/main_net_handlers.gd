class_name MainNetHandlers
extends RefCounted
## Network session, delta, death, and reconnect handlers for OneLifeMain.

static func on_disconnect_requested(main: OneLifeMain) -> void:
	var had_pending_login: bool = main.has_meta("_pending_catalog_login")
	if had_pending_login:
		main.remove_meta("_pending_catalog_login")
	main._manual_disconnect = true
	main._was_in_game = false
	main._reconnect_attempting = false
	main._rejoining_from_death = false
	main._session_needs_hud_reset = true
	main._last_login_key = ""
	main._pending_chat_admin_cmd = ""
	main._reset_movement_prediction()
	if is_instance_valid(main.world_view):
		main.world_view.clear_world()
	if is_instance_valid(main.ws_client):
		main.ws_client.disconnect_from_server("user_disconnect")
	if is_instance_valid(main.hud) and main.hud.is_game_ui_active():
		main.hud.show_login_panel("已手动断开连接")
	elif had_pending_login and is_instance_valid(main.hud):
		main.hud.set_login_busy(false)
		main.hud.set_status("已取消连接")
		main.hud.set_login_feedback("已取消连接", false)

static func sync_biomes_to_compass(main: OneLifeMain, fallback_chunk_msg: Dictionary = {}) -> void:
	if not is_instance_valid(main.hud) or not is_instance_valid(main.hud.compass_widget):
		return
	if is_instance_valid(main.world_view) and main.world_view.has_method("get_loaded_chunk_biomes"):
		var loaded_biomes: Variant = main.world_view.call("get_loaded_chunk_biomes")
		if loaded_biomes is Dictionary:
			var lb_dict: Dictionary = loaded_biomes
			if not lb_dict.is_empty():
				main.hud.compass_widget.update_biome_chunks(lb_dict)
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
						tile_map[Vector2i(HudStatsBinder.safe_int(td, "x", 0), HudStatsBinder.safe_int(td, "y", 0))] = HudStatsBinder.safe_int(td, "biome_id", 0)
			if not tile_map.is_empty():
				main.hud.compass_widget.update_biome_chunks(tile_map)

static func _reset_stats_state(main: OneLifeMain) -> void:
	main._has_prev_stats = false
	main._prev_food = 0
	main._prev_last_ate_id = 0
	main._pending_eat_oid = 0
	if main._survival_alerts != null:
		main._survival_alerts.reset()

static func on_stats_received(main: OneLifeMain, msg: Dictionary) -> void:
	if not main._was_in_game:
		return
	if is_instance_valid(main.hud):
		main.hud.update_stats(msg)
	if main._survival_alerts != null:
		var _alert: String = main._survival_alerts.check_and_trigger(
			main.audio_manager,
			HudStatsBinder.safe_bool(msg, "bleeding", false),
			HudStatsBinder.safe_bool(msg, "fever", false),
			HudStatsBinder.safe_bool(msg, "dying", false),
		)
	var new_food: int = HudStatsBinder.safe_int(msg, "food", 0)
	var new_last_ate_id: int = HudStatsBinder.safe_int(msg, "last_ate_id", 0)
	if main._has_prev_stats:
		var ate_confirmed: bool = (new_food > main._prev_food) or (new_last_ate_id > 0 and new_last_ate_id != main._prev_last_ate_id)
		if ate_confirmed:
			var ate_oid: int = new_last_ate_id if new_last_ate_id > 0 else main._pending_eat_oid
			if ate_oid > 0 and is_instance_valid(main.world_view):
				main.world_view.play_local_action_feedback("eat", ate_oid)
			main._pending_eat_oid = 0
	main._has_prev_stats = true
	main._prev_food = new_food
	main._prev_last_ate_id = new_last_ate_id

static func on_login_requested(main: OneLifeMain, url: String, identifier: String, key: String) -> void:
	main._last_login_url = url
	main._last_login_identifier = identifier
	main._last_login_key = key
	main._manual_disconnect = false
	main._ping_acc = 0.0
	main._last_death_summary = ""
	main._last_auth_error = ""
	main._pending_chat_admin_cmd = ""
	main._returning_from_death = false
	main._is_admin = false
	main._vog_active = false
	main._move_cooldown_sec = 0.0
	main._has_last_hover_tile = false
	_reset_stats_state(main)
	main._reset_movement_prediction()
	if main.asset_loader != null and not main.asset_loader.loaded and main.asset_loader.is_loading_async():
		main.set_meta("_pending_catalog_login", {"url": url, "identifier": identifier, "key": key})
		if is_instance_valid(main.hud):
			var wait_msg: String = "正在加载游戏资源，加载完成后自动连接..."
			main.hud.set_status(wait_msg)
			main.hud.set_login_busy(true)
			main.hud.set_login_feedback(wait_msg, false)
		return
	if main.has_meta("_pending_catalog_login"):
		main.remove_meta("_pending_catalog_login")
	if MainBootstrap.is_local_catalog_missing(main):
		MainBootstrap.handle_missing_catalog_on_login(main)
		return
	if is_instance_valid(main.hud):
		main.hud.set_status("正在连接 " + url + " ...")
		main.hud.set_net_status("connecting")
	var dv: int = main.asset_loader.data_version if main.asset_loader.data_version > 0 else GeneratedProtocol.DEFAULT_DATA_VERSION
	if is_instance_valid(main.ws_client):
		var err: int = main.ws_client.connect_to_server(url, identifier, key, dv)
		if err != OK and is_instance_valid(main.hud):
			var conn_err: String = "连接失败 (错误码 %d)" % err
			main.hud.set_status(conn_err)
			if main._reconnect_attempting and is_instance_valid(main.hud.reconnect_modal):
				main._reconnect_attempting = false
				main.hud.show_reconnect_modal(conn_err, main._can_quick_reconnect())
			else:
				main.hud.set_login_busy(false)
				main.hud.set_login_feedback(conn_err, true)

static func on_auth_received(main: OneLifeMain, msg: Dictionary) -> void:
	if not is_instance_valid(main.hud):
		return
	if bool(msg.get("ok", false)):
		main.hud.set_auth_soul_id(msg.get("soul_id", null))
		main.hud.set_net_status("authed")
	else:
		var err_code: String = HudStatsBinder.safe_str(msg, "error_code", "unknown")
		var err_msg: String = HudStatsBinder.safe_str(msg, "message", "").strip_edges()
		var auth_err: String = ("鉴权失败: " + err_msg) if err_msg != "" else ("鉴权失败: " + err_code)
		main._last_auth_error = auth_err
		main.hud.set_status(auth_err)
		main.hud.set_net_status("auth_failed")
		main.hud.set_login_busy(false)
		main.hud.set_login_feedback(auth_err, true)
		if is_instance_valid(main.hud.reconnect_modal) and main.hud.reconnect_modal.is_modal_open():
			main._reconnect_attempting = false
			main.hud.reconnect_modal.set_reconnecting(false)
		if err_code == "version_mismatch" or err_code == "client_outdated":
			if MainBootstrap.is_local_catalog_missing(main):
				MainBootstrap.handle_missing_catalog_on_login(main)
			else:
				main.hud.show_outdated_fallback(auth_err)
				if is_instance_valid(main.update_manager):
					main.update_manager.check_for_updates(true)

static func on_welcome_received(main: OneLifeMain, msg: Dictionary) -> void:
	var eid: int = HudStatsBinder.safe_int(msg, "player_entity_id", 0)
	var should_reset_hud: bool = main._session_needs_hud_reset or (main._last_welcome_entity_id > 0 and eid != main._last_welcome_entity_id)
	main._session_needs_hud_reset = false
	main._last_welcome_entity_id = eid
	main._is_admin = str(msg.get("role", "player")).strip_edges().to_lower() == "admin"
	main._was_in_game = true
	main._manual_disconnect = false
	main._rejoining_from_death = false
	main._reconnect_attempting = false
	_reset_stats_state(main)
	main._reset_movement_prediction()
	if is_instance_valid(main.world_view):
		main.world_view.local_entity_id = eid
	if is_instance_valid(main.hud):
		if is_instance_valid(main.hud.equipment_bar) and is_instance_valid(main.world_view):
			main.hud.equipment_bar.world_view = main.world_view
		if should_reset_hud:
			var saved_soul: String = main.hud._soul_id
			main.hud.reset_session_panels()
			if saved_soul != "" and str(msg.get("soul_id", "")) == "":
				main.hud.set_auth_soul_id(saved_soul)
		main.hud.set_welcome(msg)
		main.hud.set_net_status("ready")
	if is_instance_valid(main.ws_client):
		var _p: bool = main.ws_client.send_ping()

static func _is_same_non_pos_state(cur_ed: Dictionary, prev_ed: Dictionary) -> bool:
	return (
		HudStatsBinder.safe_int(cur_ed, "held_object_id", 0) == HudStatsBinder.safe_int(prev_ed, "held_object_id", 0)
		and HudStatsBinder.safe_int(cur_ed, "mounted_object_id", 0) == HudStatsBinder.safe_int(prev_ed, "mounted_object_id", 0)
		and HudStatsBinder.safe_int(cur_ed, "held_player_id", 0) == HudStatsBinder.safe_int(prev_ed, "held_player_id", 0)
		and HudStatsBinder.safe_int(cur_ed, "carried_by_entity_id", 0) == HudStatsBinder.safe_int(prev_ed, "carried_by_entity_id", 0)
		and HudStatsBinder.safe_int(cur_ed, "leader_entity_id", 0) == HudStatsBinder.safe_int(prev_ed, "leader_entity_id", 0)
		and bool(cur_ed.get("bleeding", false)) == bool(prev_ed.get("bleeding", false))
		and bool(cur_ed.get("fever", false)) == bool(prev_ed.get("fever", false))
		and bool(cur_ed.get("cursed", false)) == bool(prev_ed.get("cursed", false))
		and int(floor(HudStatsBinder.safe_float(cur_ed, "age", 0.0))) == int(floor(HudStatsBinder.safe_float(prev_ed, "age", 0.0)))
		and str(cur_ed.get("emote", "")) == str(prev_ed.get("emote", ""))
		and str(cur_ed.get("name", "")) == str(prev_ed.get("name", ""))
		and cur_ed.get("clothing_ids", []) == prev_ed.get("clothing_ids", [])
		and cur_ed.get("clothing_contained", []) == prev_ed.get("clothing_contained", [])
		and cur_ed.get("held_contained_ids", []) == prev_ed.get("held_contained_ids", [])
		and cur_ed.get("held_contained_sub_ids", []) == prev_ed.get("held_contained_sub_ids", [])
		and cur_ed.get("mounted_contained_ids", []) == prev_ed.get("mounted_contained_ids", [])
		and cur_ed.get("mounted_contained_sub_ids", []) == prev_ed.get("mounted_contained_sub_ids", [])
	)

static func on_entity_delta(main: OneLifeMain, msg: Dictionary) -> void:
	if not main._was_in_game or not is_instance_valid(main.world_view):
		return
	var prev_local_ed: Dictionary = main.world_view.get_local_entity_data().duplicate(true)
	var prev_auth_tile: Vector2i = main.world_view.get_local_tile_pos()
	main.world_view.apply_entity_delta(msg)
	var local_in_batch: bool = false
	var raw_ents_pre: Variant = msg.get("entities", [])
	if raw_ents_pre is Array:
		var ents_pre_arr: Array = raw_ents_pre
		for ev_pre: Variant in ents_pre_arr:
			if ev_pre is Dictionary:
				var ev_pre_d: Dictionary = ev_pre
				if HudStatsBinder.safe_int(ev_pre_d, "entity_id", 0) == main.world_view.local_entity_id:
					local_in_batch = true
					break
	var local_reject_pushback: bool = false
	if local_in_batch and not prev_local_ed.is_empty() and not main._in_flight_steps.is_empty():
		var cur_local_ed: Dictionary = main.world_view.get_local_entity_data()
		var cur_auth_tile: Vector2i = main.world_view.get_local_tile_pos()
		if cur_auth_tile == prev_auth_tile and _is_same_non_pos_state(cur_local_ed, prev_local_ed):
			local_reject_pushback = true
	main._sync_prediction_from_authority(local_reject_pushback)
	var _did_use: bool = main._try_execute_pending_use()
	if is_instance_valid(main.hud):
		if is_instance_valid(main.hud.equipment_bar):
			main.hud.equipment_bar.world_view = main.world_view
		main.hud.set_player_tile(main.world_view.get_local_tile_pos())
	var cur_local_info: Dictionary = main.world_view.get_local_entity_data()
	var held_pid: int = HudStatsBinder.safe_int(cur_local_info, "held_player_id", 0)
	var updated_local_hud: bool = false
	var held_baby_in_batch: bool = false
	var raw_ents: Variant = msg.get("entities", [])
	if raw_ents is Array:
		var ents_arr: Array = raw_ents
		for ev: Variant in ents_arr:
			if ev is Dictionary:
				var ed: Dictionary = ev
				var ent_id: int = HudStatsBinder.safe_int(ed, "entity_id", 0)
				if ent_id == main.world_view.local_entity_id:
					if is_instance_valid(main.hud):
						main.hud.set_local_entity_info(ed)
						updated_local_hud = true
					if main._survival_alerts != null:
						var _ea: String = main._survival_alerts.check_and_trigger(main.audio_manager, main.hud._is_bleeding if is_instance_valid(main.hud) else HudStatsBinder.safe_bool(ed, "bleeding", false), main.hud._is_fever if is_instance_valid(main.hud) else HudStatsBinder.safe_bool(ed, "fever", false), is_instance_valid(main.hud) and main.hud._is_dying)
				elif held_pid > 0 and ent_id == held_pid:
					held_baby_in_batch = true
	if not updated_local_hud and held_baby_in_batch and is_instance_valid(main.hud) and not cur_local_info.is_empty():
		main.hud.set_local_entity_info(cur_local_info)

static func on_death_received(main: OneLifeMain, msg: Dictionary) -> void:
	if not main._was_in_game and (main._manual_disconnect or main._returning_from_death):
		return
	main._reset_movement_prediction()
	MainInputController.clear_hover_state(main)
	main._vog_active = false
	if is_instance_valid(main.world_view):
		main.world_view.set_vog_state({"enabled": false})
	var age_yrs: int = HudStatsBinder.safe_int(msg, "age_years", 0)
	var raw_reason: String = str(msg.get("death_reason", "")).strip_edges()
	if raw_reason == "" or raw_reason == "<null>":
		raw_reason = "unknown"
	var reason_lbl: String = str(DeathModal.REASON_LABELS.get(raw_reason, raw_reason))
	main._last_death_summary = "角色死亡 (享年 %d 岁, 死因: %s)" % [age_yrs, reason_lbl]
	if is_instance_valid(main.hud):
		var death_msg: Dictionary = msg
		if msg.get("age_years", 0) == null or msg.get("death_reason", "") == null:
			death_msg = msg.duplicate()
			death_msg["age_years"] = age_yrs
			death_msg["death_reason"] = raw_reason
		main.hud.set_status(main._last_death_summary)
		main.hud.show_death_modal(death_msg)

static func on_death_return_to_login(main: OneLifeMain) -> void:
	main._reset_movement_prediction()
	main._was_in_game = false
	main._rejoining_from_death = false
	main._reconnect_attempting = false
	main._last_login_key = ""
	if is_instance_valid(main.ws_client) and main.ws_client.get_state() != WSClient.State.DISCONNECTED:
		main._returning_from_death = true
		main.ws_client.disconnect_from_server("death_return_to_login")
	else:
		main._returning_from_death = false
	if is_instance_valid(main.world_view):
		main.world_view.clear_world()

static func on_death_rejoin_requested(main: OneLifeMain) -> void:
	main._reset_movement_prediction()
	main._returning_from_death = false
	main._session_needs_hud_reset = true
	main._last_death_summary = ""
	if is_instance_valid(main.world_view):
		main.world_view.clear_world()
	if is_instance_valid(main.hud):
		main.hud.reset_session_panels()
	if not main._can_quick_reconnect():
		main._was_in_game = false
		if is_instance_valid(main.hud):
			main.hud.show_login_panel("缺少上次登录凭据，请重新登录")
		return
	if is_instance_valid(main.ws_client) and main.ws_client.get_state() != WSClient.State.DISCONNECTED:
		main._rejoining_from_death = true
		if is_instance_valid(main.hud):
			main.hud.set_net_status("connecting")
			main.hud.set_status("正在重新进入世界...")
		main.ws_client.disconnect_from_server("death_rejoin")
	else:
		main._rejoining_from_death = false
		main._on_login_requested(main._last_login_url, main._last_login_identifier, main._last_login_key)

static func on_reconnect_requested(main: OneLifeMain) -> void:
	if not main._can_quick_reconnect():
		main._was_in_game = false
		main._reconnect_attempting = false
		if is_instance_valid(main.hud):
			main.hud.show_login_panel("缺少上次登录凭据，请重新登录")
		return
	main._reconnect_attempting = true
	if is_instance_valid(main.hud) and is_instance_valid(main.hud.reconnect_modal) and main.hud.reconnect_modal.is_modal_open():
		main.hud.reconnect_modal.set_reconnecting(true)
	main._on_login_requested(main._last_login_url, main._last_login_identifier, main._last_login_key)

static func on_reconnect_return_to_login(main: OneLifeMain) -> void:
	main._manual_disconnect = true
	main._was_in_game = false
	main._reconnect_attempting = false
	main._rejoining_from_death = false
	main._last_login_key = ""
	if is_instance_valid(main.ws_client) and main.ws_client.get_state() != WSClient.State.DISCONNECTED:
		main.ws_client.disconnect_from_server("user_cancel_reconnect")
	if is_instance_valid(main.world_view):
		main.world_view.clear_world()

static func on_disconnected(main: OneLifeMain, reason: String) -> void:
	main._ping_acc = 0.0
	main._is_admin = false
	main._vog_active = false
	main._move_cooldown_sec = 0.0
	main._has_last_hover_tile = false
	_reset_stats_state(main)
	main._reset_movement_prediction()
	if is_instance_valid(main.hud):
		main.hud.set_net_status("disconnected")
	if main._rejoining_from_death:
		main._rejoining_from_death = false
		main._session_needs_hud_reset = true
		main._last_death_summary = ""
		if is_instance_valid(main.world_view):
			main.world_view.clear_world()
		main._on_login_requested(main._last_login_url, main._last_login_identifier, main._last_login_key)
		return
	if main._returning_from_death:
		main._returning_from_death = false
		main._last_death_summary = ""
		if is_instance_valid(main.world_view):
			main.world_view.clear_world()
		return
	if is_instance_valid(main.hud) and is_instance_valid(main.hud.death_modal) and main.hud.death_modal.is_modal_open():
		main._last_death_summary = ""
		return
	if is_instance_valid(main.world_view):
		main.world_view.clear_world()
	main._pending_chat_admin_cmd = ""
	var display_reason: String = "已断开: " + reason
	var had_auth_error: bool = main._last_auth_error != ""
	var had_death_summary: bool = main._last_death_summary != ""
	if had_auth_error:
		display_reason = main._last_auth_error
		main._last_auth_error = ""
	elif had_death_summary:
		if reason == "1000:session_ended":
			display_reason = main._last_death_summary
		else:
			display_reason = main._last_death_summary + " (" + reason + ")"
		main._last_death_summary = ""
	elif main._manual_disconnect and reason.contains("user_disconnect"):
		display_reason = "已手动断开连接"
	var was_unexpected_ingame: bool = (
		(main._was_in_game or main._reconnect_attempting)
		and not main._manual_disconnect
		and not had_auth_error
		and not had_death_summary
	)
	main._reconnect_attempting = false
	if was_unexpected_ingame and is_instance_valid(main.hud):
		main._session_needs_hud_reset = true
		main.hud.reset_session_panels()
		main.hud.set_net_status("disconnected")
		main.hud.show_reconnect_modal(display_reason, main._can_quick_reconnect())
		return
	main._was_in_game = false
	main._manual_disconnect = false
	main._session_needs_hud_reset = true
	if is_instance_valid(main.hud):
		main.hud.show_login_panel(display_reason)
		main.hud.set_net_status("disconnected")
