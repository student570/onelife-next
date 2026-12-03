extends SceneTree
## Wave 3 regression test suite covering all 9 client fixes (4 P1 + 5 P2).

var _failed: bool = false
var _done: bool = false


class _MockAsyncAssetLoader:
	extends AssetBundleLoader

	var mock_loading_async: bool = true

	func is_loading_async() -> bool:
		return mock_loading_async


func _process(_delta: float) -> bool:
	if _done:
		return false
	_done = true
	call_deferred("_run_all_tests")
	return false


func _run_all_tests() -> void:
	_test_fix1_async_catalog_login_and_world_refresh()
	_test_fix2_update_settings_state_machine()
	await _test_fix3_4_5_multires_layout_collisions()
	_test_fix6_hide_game_ui_cycle_hint_guard()
	_test_fix7_death_resets_vog_state()
	_test_fix8_audio_update_catalog_preserves_bgm()
	_test_fix9_detach_moving_source_preserves_floor_id()
	if _failed:
		quit(1)
		return
	print("WAVE3_CLIENT_FIXES_OK")
	quit(0)


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _wait_layout_frames() -> void:
	await process_frame
	await process_frame


func _make_minimal_wav_bytes() -> PackedByteArray:
	var data_bytes: int = 8
	var buf: PackedByteArray = PackedByteArray()
	buf.resize(44 + data_bytes)
	var header: PackedByteArray = "RIFF".to_utf8_buffer()
	for i: int in range(4):
		buf[i] = header[i]
	buf.encode_u32(4, 36 + data_bytes)
	var wave_fmt: PackedByteArray = "WAVEfmt ".to_utf8_buffer()
	for i: int in range(8):
		buf[8 + i] = wave_fmt[i]
	buf.encode_u32(16, 16)
	buf.encode_u16(20, 1)
	buf.encode_u16(22, 1)
	buf.encode_u32(24, 8000)
	buf.encode_u32(28, 16000)
	buf.encode_u16(32, 2)
	buf.encode_u16(34, 16)
	var data_tag: PackedByteArray = "data".to_utf8_buffer()
	for i: int in range(4):
		buf[36 + i] = data_tag[i]
	buf.encode_u32(40, data_bytes)
	return buf


func _test_fix1_async_catalog_login_and_world_refresh() -> void:
	var ws: WSClient = WSClient.new()
	_assert(ws._pending_data_version == GeneratedProtocol.DEFAULT_DATA_VERSION, "Fix 1: WSClient default data_version")
	ws.free()

	var main: OneLifeMain = OneLifeMain.new()
	root.add_child(main)
	var loader: _MockAsyncAssetLoader = _MockAsyncAssetLoader.new()
	loader.loaded = false
	loader.mock_loading_async = true
	loader.data_version = 0
	loader._assets_root = "user://wave3_custom_assets"
	main.asset_loader = loader
	main.world_view.asset_loader = loader
	main.hud.asset_loader = loader

	MainNetHandlers.on_login_requested(main, "ws://127.0.0.1:1", "tester", "secret")
	_assert(main.has_meta("_pending_catalog_login"), "Fix 1: login deferred while catalog loading async")
	_assert(main.ws_client.get_state() == WSClient.State.DISCONNECTED, "Fix 1: ws_client stays disconnected while deferred")
	_assert(main.hud._login_status_lbl.text.contains("正在加载游戏资源，加载完成后自动连接"), "Fix 1: login status prompt")

	MainNetHandlers.on_disconnect_requested(main)
	_assert(not main.has_meta("_pending_catalog_login"), "Fix 1: cancel clears pending login")

	main.world_view.apply_tile_delta({"x": 3, "y": 4, "object_id": 101, "floor_id": 202}, false)
	main.world_view.apply_entity_delta({"entities": [{"entity_id": 77, "x": 3, "y": 4, "name": "Tester", "age": 20.0}]})
	MainNetHandlers.on_login_requested(main, "ws://127.0.0.1:1", "tester", "secret")
	loader.loaded = true
	loader.data_version = 999
	loader.base_objects[101] = {"id": 101, "name": "TestObj", "layers": []}
	loader.base_objects[202] = {"id": 202, "name": "TestFloor", "layers": []}
	MainBootstrap.on_catalog_load_completed(main, {"ok": true})
	_assert(not main.has_meta("_pending_catalog_login"), "Fix 1: pending login consumed on catalog completion")
	_assert(main.ws_client._pending_data_version == 999, "Fix 1: auto-triggered login uses loaded data_version=999")
	_assert(main.audio_manager._assets_root == "user://wave3_custom_assets", "Fix 8: audio_manager uses asset_loader root")
	_assert(main.world_view._tile_nodes.has(Vector2i(3, 4)) and main.world_view._entity_nodes.has(77), "Fix 1: world_view refreshed")

	main.ws_client.disconnect_from_server("test_done")
	main.free()


func _test_fix2_update_settings_state_machine() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	var sample_plan: Dictionary = {
		"current_version": "0.4.0", "latest_version": "0.5.0", "forced": false,
		"delta_file_count": 1, "skipped_file_count": 0, "total_download_bytes": 1024,
		"delta_files": [], "changelog": ["Test"],
	}

	hud.show_update_plan(sample_plan)
	hud.open_settings_modal(true)
	_assert(hud._reopen_update_after_settings and hud.settings_page.visible, "Fix 2a setup: settings opened from update modal")
	hud.reset_session_panels()
	_assert(not hud._reopen_update_after_settings and not hud._reopen_login_after_settings, "Fix 2a: reset clears reopen flags")
	_assert(not hud.update_modal.visible, "Fix 2a: update_modal must NOT reopen during reset_session_panels")

	hud._reopen_update_after_settings = true
	hud.show_update_plan(sample_plan)
	_assert(not hud._reopen_update_after_settings, "Fix 2b: show_update_plan clears _reopen_update_after_settings")
	hud._reopen_update_after_settings = true
	hud.show_outdated_fallback("version_mismatch")
	_assert(not hud._reopen_update_after_settings, "Fix 2b: show_outdated_fallback clears _reopen_update_after_settings")

	hud.update_modal.visible = false
	hud._reopen_update_after_settings = true
	hud.reconnect_modal.visible = true
	HudModalCoordinator.on_settings_closed(hud)
	_assert(not hud.update_modal.visible, "Fix 2c: on_settings_closed skips reopen over reconnect_modal")
	hud.reconnect_modal.visible = false

	hud._reopen_update_after_settings = true
	hud.death_modal.visible = true
	HudModalCoordinator.on_settings_closed(hud)
	_assert(not hud.update_modal.visible, "Fix 2c: on_settings_closed skips reopen over death_modal")
	hud.death_modal.visible = false
	hud.free()


func _rect_min_gap(a: Rect2, b: Rect2) -> float:
	if a.intersects(b):
		return -1.0
	return maxf(maxf(b.position.x - a.end.x, a.position.x - b.end.x), maxf(b.position.y - a.end.y, a.position.y - b.end.y))


func _test_fix3_4_5_multires_layout_collisions() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 101, "role": "admin", "name": "AdminStressTester"})
	hud.set_vog_state({"enabled": true, "center_x": 120, "center_y": -340})
	hud._show_fps = true
	hud._show_ping = true
	hud._show_net = true
	hud.set_ping_ms(42)
	hud.refresh_debug_overlay(true)
	hud._hint_panel.visible = true
	hud.social_panel.show_invite({"from_entity_id": 202, "from_label": "Alice", "bond_type": "lover", "expires_in_sec": 30.0})
	hud.social_panel.set_panel_visible(true)
	if not hud.compass_widget.is_minimap_open():
		hud.compass_widget.toggle_minimap()

	var six_items: Array[int] = [501, 502, 503, 504, 505, 506]
	hud.equipment_bar.update_from_entity({
		"held_object_id": 500, "held_contained_ids": six_items,
		"clothing_ids": six_items, "clothing_contained": [[], [], [], [], [], [507, 508, 509, 510]],
		"mounted_object_id": 511, "mounted_contained_ids": six_items,
	})

	var prev_scale_mode: Window.ContentScaleMode = root.content_scale_mode
	root.content_scale_mode = Window.CONTENT_SCALE_MODE_DISABLED
	for vp_i: Vector2i in [Vector2i(1024, 600), Vector2i(1280, 720), Vector2i(1920, 1080)]:
		root.size = vp_i
		hud.adapt_layout_to_viewport(Vector2(float(vp_i.x), float(vp_i.y)))
		await _wait_layout_frames()

		var r_eq: Rect2 = hud.equipment_bar.get_global_rect()
		var r_chat: Rect2 = hud.chat_panel.get_global_rect()
		var r_sp: Rect2 = hud.social_panel._panel.get_global_rect()
		var r_mm: Rect2 = hud.compass_widget._minimap_popup.get_global_rect()
		var r_tr: Rect2 = hud._tr_v.get_global_rect()
		var r_hint: Rect2 = hud._hint_panel.get_global_rect()
		var r_inv: Rect2 = hud.social_panel._invite_banner.get_global_rect()

		_assert(not r_eq.intersects(r_chat), "Fix 3: EQ %s vs Chat %s at %s" % [str(r_eq), str(r_chat), str(vp_i)])
		if vp_i == Vector2i(1280, 720):
			var gap: float = _rect_min_gap(r_eq, r_chat)
			_assert(gap >= 8.0, "Fix 3: EQ/Chat gap at 1280x720 must be >=8px, got %.1f" % gap)
		_assert(not r_sp.intersects(r_mm), "Fix 4: Social %s vs Minimap %s at %s" % [str(r_sp), str(r_mm), str(vp_i)])
		_assert(not r_tr.intersects(r_hint), "Fix 5: TopRight %s vs Hint %s at %s" % [str(r_tr), str(r_hint), str(vp_i)])
		_assert(not r_hint.intersects(r_inv), "Fix 5: Hint %s vs Invite %s at %s" % [str(r_hint), str(r_inv), str(vp_i)])

	root.content_scale_mode = prev_scale_mode
	hud.free()


func _test_fix6_hide_game_ui_cycle_hint_guard() -> void:
	var prev_hide: int = ClientSettings.get_int("hideGameUI", 0)
	var prev_tut: int = ClientSettings.get_int("tutorialEnabled", 1)
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)

	ClientSettings.set_value("hideGameUI", 0, false)
	ClientSettings.set_value("tutorialEnabled", 1, false)
	hud.set_game_ui_active(false)
	hud.cycle_hint(1)
	_assert(not hud._hint_panel.visible, "Fix 6: cycle_hint blocked when _game_ui_active=false")

	hud.set_game_ui_active(true)
	ClientSettings.set_value("hideGameUI", 1, false)
	hud.apply_settings_visibility()
	hud.cycle_hint(1)
	_assert(not hud._hint_panel.visible, "Fix 6: cycle_hint blocked when hideGameUI=1")

	ClientSettings.set_value("hideGameUI", 0, false)
	hud.apply_settings_visibility()
	hud.cycle_hint(1)
	_assert(hud._hint_panel.visible, "Fix 6: cycle_hint works when game UI active & visible")

	ClientSettings.set_value("hideGameUI", prev_hide, false)
	ClientSettings.set_value("tutorialEnabled", prev_tut, false)
	hud.free()


func _test_fix7_death_resets_vog_state() -> void:
	var main: OneLifeMain = OneLifeMain.new()
	root.add_child(main)

	main._vog_active = true
	main.world_view.set_vog_state({"enabled": true, "center_x": 15, "center_y": -20})
	MainNetHandlers.on_death_received(main, {"age_years": 28, "death_reason": "starvation"})
	_assert(not main._vog_active and not main.world_view._vog_enabled, "Fix 7: death resets _vog_active and world_view VoG")
	main.free()


func _test_fix8_audio_update_catalog_preserves_bgm() -> void:
	var prev_off: int = ClientSettings.get_int("musicOff", 0)
	var prev_vol: float = ClientSettings.get_float("musicLoudness", 1.0)
	ClientSettings.set_value("musicOff", 0, false)
	ClientSettings.set_value("musicLoudness", 0.8, false)

	var dir_path: String = "user://wave3_audio_test"
	var music_dir: String = dir_path.path_join("music")
	var _mk: int = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(music_dir))
	var wav_path: String = music_dir.path_join("theme.wav")
	var f: FileAccess = FileAccess.open(wav_path, FileAccess.WRITE)
	_assert(f != null, "Fix 8 setup: writable temp wav")
	if f != null:
		f.store_buffer(_make_minimal_wav_bytes())
		f.close()

	var am: AudioManager = AudioManager.new()
	root.add_child(am)
	am.configure(dir_path, {}, ["music/theme.wav"])
	_assert(am.is_bgm_playing() and am.get_current_bgm_track() == "music/theme.wav", "Fix 8 setup: BGM playing")
	var loads_before: int = am.bgm_disk_load_count
	var stream_before: AudioStream = am._bgm_player.stream

	am.update_catalog_audio(dir_path, {42: {"path": "sounds/click.wav"}}, ["music/theme.wav", "music/other.wav"])
	_assert(am.is_bgm_playing() and am.get_current_bgm_track() == "music/theme.wav", "Fix 8: BGM uninterrupted")
	_assert(am.bgm_disk_load_count == loads_before and am._bgm_player.stream == stream_before, "Fix 8: BGM stream preserved")
	_assert(am._sounds.has(42) and am.get_music_tracks().size() == 2, "Fix 8: sounds & music list updated")

	am.free()
	ClientSettings.set_value("musicOff", prev_off, false)
	ClientSettings.set_value("musicLoudness", prev_vol, false)


func _test_fix9_detach_moving_source_preserves_floor_id() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)

	var src_floor: Vector2i = Vector2i(10, 10)
	wv.apply_tile_delta({"x": 10, "y": 10, "object_id": 200, "floor_id": 300}, true)
	wv.apply_tile_delta({
		"x": 11, "y": 10, "object_id": 200, "floor_id": 0,
		"from_x": 10, "from_y": 10, "move_duration_ms": 250, "facing": 1,
	}, true)
	var after_src: Dictionary = wv.get_tile_data(src_floor)
	_assert(not after_src.is_empty() and int(after_src.get("floor_id", 0)) == 300, "Fix 9: floor_id=300 preserved")
	_assert(int(after_src.get("object_id", -1)) == 0 and int(after_src.get("x", -1)) == 10 and int(after_src.get("y", -1)) == 10, "Fix 9: object_id=0 and x/y preserved")
	_assert(wv._floor_nodes.has(src_floor), "Fix 9: source floor visual intact")

	var src_bare: Vector2i = Vector2i(20, 20)
	wv.apply_tile_delta({"x": 20, "y": 20, "object_id": 201, "floor_id": 0}, true)
	wv.apply_tile_delta({
		"x": 21, "y": 20, "object_id": 201, "floor_id": 0,
		"from_x": 20, "from_y": 20, "move_duration_ms": 250, "facing": 1,
	}, true)
	_assert(wv.get_tile_data(src_bare).is_empty(), "Fix 9: source tile with floor_id=0 still erased")
	wv.free()
