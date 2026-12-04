extends SceneTree
## Headless audit test covering Module F UX/UI interaction & wiring fixes (Items 9 to 16).

const HelperScript = preload("res://tests/ux_ui_audit_test_helper.gd")

var _failures: Array[String] = []
var _done: bool = false


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("ASSERT FAILED: " + msg)


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	var ctx: Dictionary = HelperScript.build_test_main(root)
	var m: OneLifeMain = ctx["main"]
	var ws: WSClient = ctx["ws"]
	var wv: WorldView = ctx["wv"]
	var sent_actions: Array[Dictionary] = ws.get("sent_actions")
	var sent_chats: Array[String] = ws.get("sent_chats")
	var sent_admin_cmds: Array[String] = ws.get("sent_admin_cmds")
	var sent_moves: Array[Vector2i] = ws.get("sent_moves")
	var action_feedbacks: Array[Dictionary] = wv.get("action_feedbacks")
	m._force_input_ready = true

	# Enter ready state with admin role for items 9..16
	ws.set("mock_state", WSClient.State.READY)
	m._on_welcome_received({"player_entity_id": 10, "role": "admin", "birth_x": 0, "birth_y": 0})

	# --- 9. CompassWidget biome terrain minimap ---
	var chunk_biomes: PackedInt32Array = PackedInt32Array()
	chunk_biomes.resize(1024)
	for bi: int in range(1024):
		chunk_biomes[bi] = bi % 6
	wv.chunk_biomes_updated.emit(0, 0, chunk_biomes)
	_assert(m.hud.compass_widget.get_biome_tile_count() == 1024, "9: compass_widget must ingest 32x32 biome chunk")
	_assert(CompassWidget.get_biome_color(0) != CompassWidget.get_biome_color(4), "9: different biomes must have distinct colors")

	# --- 10. AssetBundleLoader base_name search & RecipePanel >64 truncation fix ---
	var found_en: Array[int] = m.asset_loader.search_objects("sharp stone", 10)
	_assert(found_en.has(101), "10: English search must match base_name field")
	m.hud.recipe_panel.set_panel_visible(true)
	m.hud.recipe_panel.select_object(101)
	var recipe_txt: String = m.hud.recipe_panel._recipe_log.get_parsed_text()
	_assert(recipe_txt.contains("如何制作") and recipe_txt.contains("Flint"), "10: creation sources after 70 usages must not be truncated")

	# --- 11. 1280x720 HUD layout zero overlap ---
	var vp1280: Vector2 = Vector2(1280.0, 720.0)
	m.hud.adapt_layout_to_viewport(vp1280)
	var r_bl: Rect2 = HelperScript.rect_from_control(m.hud._hud_corners[1], vp1280)
	var r_br: Rect2 = HelperScript.rect_from_control(m.hud._hud_corners[2], vp1280)
	var r_eq: Rect2 = HelperScript.rect_from_control(m.hud.equipment_bar, vp1280)
	var r_chat: Rect2 = HelperScript.rect_from_control(m.hud.chat_panel, vp1280)
	var r_soc: Rect2 = HelperScript.rect_from_control(m.hud.social_panel._panel, vp1280)
	var r_mini: Rect2 = HelperScript.rect_from_control(m.hud.compass_widget._minimap_popup, vp1280)
	_assert(not r_eq.intersects(r_bl), "11: equipment_bar must not overlap bottom-left food card at 1280x720")
	_assert(not r_eq.intersects(r_br), "11: equipment_bar must not overlap bottom-right temp card at 1280x720")
	_assert(not r_eq.intersects(r_chat), "11: equipment_bar must not overlap chat_panel at 1280x720")
	_assert(not r_soc.intersects(r_mini), "11: social_panel must not overlap minimap popup at 1280x720")

	var vp_narrow: Vector2 = Vector2(960.0, 600.0)
	m.hud.adapt_layout_to_viewport(vp_narrow)
	var r_soc_n: Rect2 = HelperScript.rect_from_control(m.hud.social_panel._panel, vp_narrow)
	var r_mini_n: Rect2 = HelperScript.rect_from_control(m.hud.compass_widget._minimap_popup, vp_narrow)
	_assert(not r_soc_n.intersects(r_mini_n), "11: social_panel must not overlap minimap popup at 960x600")
	m.hud.adapt_layout_to_viewport(vp1280)

	# --- 12. ESC blocking + modal backdrop z_index > minimap ---
	m.hud.recipe_panel.set_panel_visible(false)
	_assert(m.hud._modal_backdrop.z_index > m.hud.compass_widget._minimap_popup.z_index, "12: modal backdrop z_index must be above minimap popup")
	m.hud.update_modal.show_update_plan({"version": "1.2.0", "forced": false, "files": []})
	_assert(m.hud.update_modal.is_modal_open(), "12: update_modal opened")
	m._input(HelperScript.make_key_event(KEY_ESCAPE, true))
	_assert(not m.hud.update_modal.is_modal_open() and not m.hud.settings_page.visible, "12: ESC must close update_modal without opening settings")

	m.hud.show_reconnect_modal("test_disc", true)
	m._input(HelperScript.make_key_event(KEY_ESCAPE, true))
	_assert(not m.hud.reconnect_modal.is_modal_open() and not m.hud.settings_page.visible, "12: ESC must close reconnect_modal without opening settings")
	# Restore active game UI
	m._on_welcome_received({"player_entity_id": 10, "role": "admin", "birth_x": 0, "birth_y": 0})

	# --- 13. No optimistic eat sound; play only on server stats confirmation ---
	HelperScript.set_entity(wv, Vector2i(0, 0), 200, [], 0)
	action_feedbacks.clear()
	sent_actions.clear()
	m._unhandled_input(HelperScript.make_key_event(KEY_F, true))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "eat", "13: F key holding food must send eat")
	_assert(action_feedbacks.is_empty(), "13: eat must NOT play optimistic local audio before server confirmation")
	m._on_stats_received({"food": 20, "max_food": 20, "last_ate_id": 0, "age": 20.0, "temperature": 0.5})
	m._on_stats_received({"food": 20, "max_food": 20, "last_ate_id": 0, "age": 20.0, "temperature": 0.5})
	_assert(action_feedbacks.is_empty(), "13: full/rejected eat must NOT play audio")
	m._on_stats_received({"food": 15, "max_food": 20, "last_ate_id": 0, "age": 20.0, "temperature": 0.5})
	m._on_stats_received({"food": 20, "max_food": 20, "last_ate_id": 200, "age": 20.0, "temperature": 0.5})
	_assert(action_feedbacks.size() == 1 and str(action_feedbacks[0]["action"]) == "eat", "13: server-confirmed food increase must play eat feedback")

	# --- 14. RecipePanel no focus hijack & lookup held refreshes left list ---
	m.hud.recipe_panel.set_held_object_id(101)
	m.hud.recipe_panel.set_panel_visible(true)
	_assert(not m.hud.recipe_panel._search_edit.has_focus(), "14: opening recipe_panel must not hijack search_edit focus")
	m.hud.recipe_panel._list_box.get_children().map(func(c: Node) -> void: c.queue_free())
	m.hud.recipe_panel._on_lookup_held_pressed()
	_assert(m.hud.recipe_panel.get_selected_object_id() == 101 and m.hud.recipe_panel._list_box.get_child_count() > 0, "14: lookup held must refresh left list")
	m._unhandled_input(HelperScript.make_key_event(KEY_T, true))
	_assert(not m.hud.recipe_panel.visible, "14: pressing T must immediately close recipe_panel")

	# --- 15. Full container fallback, held container put/take, distant right-click pathfinding ---
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 601, "contained_ids": [101], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 102, [], 0)
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "swap", "15: right-clicking full container must fallback to swap")

	# Held container right-click self -> take; right-click ground item -> put
	wv.apply_tile_delta({"x": 0, "y": 0, "object_id": 0, "contained_ids": [], "floor_id": 0})
	wv.apply_tile_delta({"x": 1, "y": 0, "object_id": 102, "contained_ids": [], "floor_id": 0})
	HelperScript.set_entity(wv, Vector2i(0, 0), 600, [], 0, [101])
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(0, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "take", "15: right-click self holding non-empty container must take")
	sent_actions.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(1, 0))
	_assert(sent_actions.size() == 1 and str(sent_actions[0]["action"]) == "put", "15: right-click ground item holding non-full container must put")

	# Distant right-click auto-pathfinding
	sent_moves.clear()
	m._move_cooldown_sec = 0.0
	m._in_flight_steps.clear()
	m._handle_right_click(Vector2i(0, 0), Vector2i(5, 0))
	_assert(str(m._pending_use.get("kind", "")) == "right_click" and not sent_moves.is_empty(), "15: distant right-click must start pathfinding with pending right_click")

	# --- 16. Admin /heal routing & tutorialEnabled=0 Tab ---
	HelperScript.set_entity(wv, Vector2i(0, 0), 400, [], 0)
	sent_admin_cmds.clear()
	sent_chats.clear()
	m._on_chat_submitted("/heal Alice")
	_assert(sent_admin_cmds.size() == 1 and sent_admin_cmds[0] == "/heal Alice" and sent_chats.is_empty(), "16: admin /heal <target> must route consistently to admin_cmd")
	sent_admin_cmds.clear()
	sent_chats.clear()
	m._on_chat_submitted("/bandage Alice")
	_assert(sent_chats.size() == 1 and sent_chats[0] == "/bandage Alice" and sent_admin_cmds.is_empty(), "16: admin /bandage <target> must pass to say_chat")
	sent_admin_cmds.clear()
	sent_chats.clear()
	m._on_chat_submitted("/heal")
	_assert(sent_admin_cmds.size() == 1 and sent_admin_cmds[0] == "/heal", "16: bare admin /heal must route to admin_cmd")

	ClientSettings.set_value("tutorialEnabled", 0, false)
	m.hud._hint_panel.visible = false
	m.hud.cycle_hint(1)
	_assert(not m.hud._hint_panel.visible, "16: Tab/cycle_hint must not show hint when tutorialEnabled=0")
	ClientSettings.set_value("tutorialEnabled", 1, false)

	m.queue_free()
	if _failures.is_empty():
		print("UX_UI_AUDIT_PART2_OK (8/8)")
		quit(0)
	else:
		for f: String in _failures:
			printerr("FAIL: " + f)
		quit(1)
	return true
