extends SceneTree
## Headless UI test suite covering login backdrop & HUD isolation, assetless fallback,
## EquipmentBar, CompassWidget, StatusVignette, KeybindsModal, ReconnectModal, DeathModal,
## RecipePanel bidirectional jump & held-item lookup, and SettingsPage new fields persistence.

var _failed: bool = false
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_login_backdrop_and_isolation()
	_test_assetless_resilience()
	_test_equipment_bar()
	_test_compass_and_minimap()
	_test_status_vignette_and_temp_gauge()
	_test_keybinds_and_reconnect_and_death()
	_test_recipe_bidirectional_and_held()
	_test_settings_new_fields_persistence()
	if _failed:
		quit(1)
		return true
	print("LOGIN_AND_HUD_PANELS_OK")
	quit(0)
	return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _test_login_backdrop_and_isolation() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)

	# Initial unauthenticated state: login backdrop & screen visible, all game HUD hidden
	_assert(not hud.is_game_ui_active(), "Initial state must have game UI inactive")
	_assert(hud.login_backdrop != null and hud.login_backdrop.visible, "LoginBackdrop must be visible before login")
	_assert(hud.login_screen != null and hud.login_screen.visible, "LoginScreen must be visible before login")
	for c: Control in hud._hud_corners:
		_assert(not c.visible, "All HUD corner cards must be hidden before login")
	_assert(not hud.chat_panel.visible, "ChatPanel must be hidden before login")
	_assert(not hud.equipment_bar.visible, "EquipmentBar must be hidden before login")
	_assert(not hud.compass_widget.visible, "CompassWidget must be hidden before login")
	_assert(not hud.status_vignette.visible, "StatusVignette must be hidden before login")
	_assert(not hud._tr_v.visible, "Top-right game toolbar must be hidden before login")

	# Secret key visibility toggle
	_assert(hud.login_screen.key_edit.secret, "Key input must default to secret")
	hud.login_screen.key_toggle_btn.pressed.emit()
	_assert(not hud.login_screen.key_edit.secret and hud.login_screen.key_toggle_btn.text == "隐藏", "Toggle must reveal key")
	hud.login_screen.key_toggle_btn.pressed.emit()
	_assert(hud.login_screen.key_edit.secret and hud.login_screen.key_toggle_btn.text == "显示", "Second toggle must hide key")

	# Login transition via set_welcome
	hud.set_welcome({"player_entity_id": 101, "role": "player", "lineage_eve_id": 5, "has_home": true, "home_x": 10, "home_y": 20})
	_assert(hud.is_game_ui_active(), "set_welcome must activate game UI")
	_assert(not hud.login_backdrop.visible, "LoginBackdrop must hide after login")
	_assert(not hud.login_screen.visible, "LoginScreen must hide after login")
	for c: Control in hud._hud_corners:
		_assert(c.visible, "HUD corner cards must show after login")
	_assert(not hud.chat_panel.visible, "ChatPanel must default to hidden after login until toggled")
	_assert(hud._chat_btn != null and hud._chat_btn.visible, "Top-right chat shortcut button must show after login")
	hud._chat_btn.pressed.emit()
	_assert(hud.chat_panel.visible and hud._chat_btn.text == "收起聊天", "Chat shortcut button must pop up ChatPanel")
	hud._chat_btn.pressed.emit()
	_assert(not hud.chat_panel.visible, "Second chat shortcut click must hide ChatPanel")
	hud.chat_panel.append_chat({"speaker_name": "Alice", "text": "hello", "is_system": false})
	_assert(hud.chat_panel.get_unread_count() == 1 and hud._chat_btn.text == "聊天 (1)", "Hidden chat must show unread badge on shortcut button")
	hud._chat_btn.pressed.emit()
	_assert(hud.chat_panel.visible and hud.chat_panel.get_unread_count() == 0, "Opening chat must clear unread count")
	_assert(hud.equipment_bar.visible, "EquipmentBar must show after login")
	_assert(hud.compass_widget.visible, "CompassWidget must show after login")
	_assert(hud.status_vignette.visible, "StatusVignette must show after login")
	_assert(hud._tr_v.visible and hud._help_btn.visible and hud._net_dot.visible, "Top-right toolbar, help btn & net dot must show")

	# Return to login panel isolates game UI again
	hud.show_login_panel("连接已断开")
	_assert(not hud.is_game_ui_active(), "show_login_panel must deactivate game UI")
	_assert(hud.login_backdrop.visible and hud.login_screen.visible, "show_login_panel must show backdrop and login screen")
	_assert(not hud.equipment_bar.visible and not hud.compass_widget.visible, "Game widgets must hide on return to login")
	hud.free()


func _test_assetless_resilience() -> void:
	var hud: HudPanel = HudPanel.new()
	hud.asset_loader = null
	root.add_child(hud)
	_assert(hud.login_screen.asset_badge_lbl.text.contains("离线"), "Null asset_loader must show offline badge")
	hud.set_welcome({"player_entity_id": 7, "role": "player"})
	hud.set_local_entity_info({"held_object_id": 55, "held_contained_ids": [1, 2], "clothing_ids": [3, 4], "mounted_object_id": 9})
	hud.toggle_exclusive_panel("recipe")
	_assert(hud.recipe_panel._recipe_log.get_parsed_text().contains("资产包未加载"), "RecipePanel must handle null asset_loader safely")
	hud.free()


func _test_equipment_bar() -> void:
	var hud: HudPanel = HudPanel.new()
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects[10] = {"id": 10, "base_name": "Basket"}
	loader.base_objects[11] = {"id": 11, "base_name": "Berry"}
	loader.base_objects[12] = {"id": 12, "base_name": "Flint"}
	loader.base_objects[21] = {"id": 21, "base_name": "Hat"}
	loader.base_objects[23] = {"id": 23, "base_name": "Tunic"}
	loader.base_objects[99] = {"id": 99, "base_name": "Horse"}
	hud.asset_loader = loader
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 12, "role": "player"})

	hud.set_local_entity_info({
		"name": "Tester",
		"held_object_id": 10,
		"held_contained_ids": [11, 12],
		"clothing_ids": [21, 0, 23, 0, 0, 0],
		"mounted_object_id": 99,
	})
	_assert(hud.equipment_bar.get_held_object_id() == 10, "EquipmentBar must track held_object_id")
	_assert(hud.equipment_bar.get_contained_count() == 2, "EquipmentBar must render 2 contained sub-slots")
	_assert(hud.equipment_bar.get_clothing_count() == 2, "EquipmentBar must count 2 worn clothing items")
	_assert(hud.equipment_bar.is_mounted(), "EquipmentBar must show mount badge when mounted_object_id > 0")
	_assert(hud._equip_lbl.text == "衣物: 2/6", "Top-left equip label must sync with EquipmentBar")

	hud.set_local_entity_info({"held_object_id": 0, "held_contained_ids": [], "clothing_ids": [], "mounted_object_id": 0})
	_assert(hud.equipment_bar.get_held_object_id() == 0 and not hud.equipment_bar.is_mounted(), "EquipmentBar must clear on empty entity")
	hud.free()


func _test_compass_and_minimap() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 15, "role": "player", "birth_x": 0, "birth_y": 0, "has_home": true, "home_x": 12, "home_y": 0})
	hud.set_player_tile(Vector2i(1, 0))
	hud.set_player_tile(Vector2i(2, 0))
	_assert(hud.compass_widget.get_explored_count() == 3, "CompassWidget must record explored tiles")
	_assert(absf(hud.compass_widget.get_compass_angle()) < 0.01, "Home directly east (+X) must yield angle ~0 rad")
	_assert(not hud.compass_widget.is_minimap_open(), "Minimap must start closed")
	hud.compass_widget.toggle_minimap()
	_assert(hud.compass_widget.is_minimap_open(), "toggle_minimap must open minimap popup")
	var closed: bool = hud.close_active_secondary_modal()
	_assert(closed and not hud.compass_widget.is_minimap_open(), "ESC/close_active_secondary_modal must close minimap")
	hud.free()


func _test_status_vignette_and_temp_gauge() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 18, "role": "player"})
	_assert(hud.status_vignette.mouse_filter == Control.MOUSE_FILTER_IGNORE, "StatusVignette must be non-blocking (MOUSE_FILTER_IGNORE)")

	hud.update_stats({"temperature": 0.50, "dying": false, "bleeding": false, "food": 10, "max_food": 20})
	_assert(not hud.status_vignette.is_crisis_active() and hud.status_vignette.get_crisis_kind() == "normal", "Normal stats must not trigger crisis")
	_assert(absf(hud._temp_gauge.temperature - 0.50) < 0.01, "TempGauge must sync temperature")

	hud.update_stats({"temperature": 0.12, "dying": false, "bleeding": false, "food": 10, "max_food": 20})
	_assert(hud.status_vignette.get_crisis_kind() == "cold", "Low temp must trigger cold crisis")
	hud.update_stats({"temperature": 0.88, "dying": false, "bleeding": false, "food": 10, "max_food": 20})
	_assert(hud.status_vignette.get_crisis_kind() == "hot", "High temp must trigger hot crisis")
	hud.update_stats({"temperature": 0.50, "dying": false, "bleeding": true, "food": 10, "max_food": 20})
	_assert(hud.status_vignette.get_crisis_kind() == "bleeding", "Bleeding must trigger bleeding crisis")
	hud.update_stats({"temperature": 0.50, "dying": true, "bleeding": true, "food": 0, "max_food": 20})
	_assert(hud.status_vignette.get_crisis_kind() == "dying", "Dying must take top crisis priority")
	hud.free()


func _test_keybinds_and_reconnect_and_death() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 22, "role": "player"})

	# KeybindsModal mutual exclusion & ESC close
	hud.toggle_exclusive_panel("recipe")
	_assert(hud.recipe_panel.visible, "RecipePanel should open")
	hud.toggle_exclusive_panel("keybinds")
	_assert(hud.keybinds_modal.visible and not hud.recipe_panel.visible, "KeybindsModal must be mutually exclusive with RecipePanel")
	_assert(hud.keybinds_modal.get_group_count() >= 3, "KeybindsModal must display grouped shortcuts")
	_assert(hud.close_active_secondary_modal() and not hud.keybinds_modal.visible, "ESC must close KeybindsModal")

	# ReconnectModal signals & return to login
	var counts: Dictionary = {"reconn": 0, "death_rejoin": 0}
	var _ce: int = hud.reconnect_requested.connect(func() -> void: counts["reconn"] = int(counts["reconn"]) + 1)
	_ce = hud.death_rejoin_requested.connect(func() -> void: counts["death_rejoin"] = int(counts["death_rejoin"]) + 1)
	hud.show_reconnect_modal("服务端重启维护", true)
	_assert(hud.reconnect_modal.is_modal_open() and hud.reconnect_modal.get_reason_text().contains("服务端重启维护"), "ReconnectModal must show reason")
	hud.reconnect_modal._on_reconnect_pressed()
	_assert(int(counts["reconn"]) == 1, "Clicking reconnect must emit HudPanel.reconnect_requested")
	hud.reconnect_modal._on_return_pressed()
	_assert(not hud.reconnect_modal.is_modal_open() and hud.login_screen.visible, "Return to login from ReconnectModal must show login screen")

	# DeathModal suicide label & rejoin button
	hud.set_welcome({"player_entity_id": 23, "role": "player"})
	hud.show_death_modal({"character_name": "Lin", "age_years": 31, "death_reason": "suicide", "yum_bonus": 4, "active_bond_count": 1})
	_assert(hud.death_modal.get_summary_text().contains("自我了断"), "suicide must map to 自我了断")
	hud.death_modal._on_rejoin_pressed()
	_assert(
		int(counts["death_rejoin"]) == 1 and int(counts["reconn"]) == 1 and not hud.death_modal.visible and not hud.death_modal.is_modal_open(),
		"Rejoin button must emit death_rejoin_requested without incrementing reconnect_requested and close modal"
	)
	hud.free()


func _test_recipe_bidirectional_and_held() -> void:
	var hud: HudPanel = HudPanel.new()
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects[1] = {"id": 1, "base_name": "SharpStone"}
	loader.base_objects[2] = {"id": 2, "base_name": "Branch"}
	loader.base_objects[3] = {"id": 3, "base_name": "Shaft"}
	loader.base_objects[4] = {"id": 4, "base_name": "Rope"}
	loader.base_objects[5] = {"id": 5, "base_name": "Spear"}
	loader.transitions = [[1, 2, 0, 3], [3, 4, 0, 5]]
	loader._build_search_and_recipe_indices()
	hud.asset_loader = loader
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 30, "role": "player"})
	hud.set_local_entity_info({"held_object_id": 3})

	hud.toggle_exclusive_panel("recipe")
	hud.recipe_panel._on_lookup_held_pressed()
	_assert(hud.recipe_panel.get_selected_object_id() == 3, "Held lookup shortcut must select held item #3")
	var txt: String = hud.recipe_panel._recipe_log.get_parsed_text()
	_assert(txt.contains("如何制作") and txt.contains("用途"), "RecipePanel must split sources and usages sections")
	_assert(txt.contains("SharpStone") and txt.contains("Spear"), "RecipePanel must show both source and usage recipes for #3")

	# Bidirectional jump via meta click
	hud.recipe_panel._on_meta_clicked("5")
	_assert(hud.recipe_panel.get_selected_object_id() == 5, "Clicking item meta link must jump to target item #5")
	hud.free()


func _test_settings_new_fields_persistence() -> void:
	ClientSettings.ensure_loaded()
	var orig: Dictionary = {
		"musicOff": ClientSettings.get_int("musicOff", 0),
		"musicLoudness": ClientSettings.get_float("musicLoudness", 1.0),
		"countingOnVsync": ClientSettings.get_int("countingOnVsync", -1),
		"targetFrameRate": ClientSettings.get_int("targetFrameRate", -1),
		"showMouseOverHighlights": ClientSettings.get_int("showMouseOverHighlights", 1),
		"updateManifestUrl": ClientSettings.get_string("updateManifestUrl", ""),
	}

	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 40, "role": "player"})
	hud.open_settings_modal()
	var sp: SettingsPage = hud.settings_page
	sp._music_off_check.button_pressed = true
	sp._music_slider.value = 0.35
	sp._vsync_opt.selected = 2  # 1
	sp._fps_cap_opt.selected = 3  # 120
	sp._hover_hi_check.button_pressed = false
	sp._manifest_edit.text = "https://cdn.example.com/manifest.json"
	sp._on_save_pressed()

	_assert(ClientSettings.get_int("musicOff", 0) == 1, "musicOff must save")
	_assert(absf(ClientSettings.get_float("musicLoudness", 0.0) - 0.35) < 0.01, "musicLoudness must save")
	_assert(ClientSettings.get_int("countingOnVsync", -1) == 1, "countingOnVsync must save")
	_assert(ClientSettings.get_int("targetFrameRate", -1) == 120, "targetFrameRate must save")
	_assert(ClientSettings.get_int("showMouseOverHighlights", 1) == 0, "showMouseOverHighlights must save")
	_assert(ClientSettings.get_string("updateManifestUrl", "") == "https://cdn.example.com/manifest.json", "updateManifestUrl must save")

	# Re-open and verify read-back
	hud.open_settings_modal()
	_assert(sp._music_off_check.button_pressed, "musicOff must read back")
	_assert(absf(sp._music_slider.value - 0.35) < 0.01, "musicLoudness must read back")
	_assert(sp._vsync_opt.selected == 2, "countingOnVsync must read back")
	_assert(sp._fps_cap_opt.selected == 3, "targetFrameRate must read back")
	_assert(not sp._hover_hi_check.button_pressed, "showMouseOverHighlights must read back")
	_assert(sp._manifest_edit.text == "https://cdn.example.com/manifest.json", "updateManifestUrl must read back")
	_assert(not sp.has_unsaved_changes(), "Freshly read-back settings must have no unsaved changes")

	# Restore original values
	for k: Variant in orig.keys():
		ClientSettings.set_value(str(k), orig[k], false)
	var _err: Error = ClientSettings.save()
	hud.free()
