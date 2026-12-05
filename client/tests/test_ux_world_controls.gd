extends SceneTree
## Regression tests for Wave 2 Track UX-Impl-A: hover hints, path overlay, speech bubble card, and zoom/input controls.

var _failed: bool = false
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_hover_hints_and_border_colors()
	_test_hover_object_id_lookup()
	_test_path_overlay_lifecycle()
	_test_speech_bubble_card_and_fade()
	_test_exponential_zoom_and_reset()
	_test_shift_t_and_middle_click_controls()
	if _failed:
		quit(1)
		return true
	print("UX_WORLD_CONTROLS_OK")
	quit(0)
	return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _make_mock_loader() -> AssetBundleLoader:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		10: {"id": 10, "base_name": "Sharp Stone", "containable": true, "contain_size": 1.0},
		20: {"id": 20, "base_name": "Straight Branch", "containable": true, "contain_size": 1.0},
		30: {"id": 30, "base_name": "Shaft"},
		40: {"id": 40, "base_name": "Basket", "num_slots": 3, "slot_size": 2.0},
		50: {"id": 50, "base_name": "Stone Wall", "blocks_walking": true, "permanent": true, "wall_layer": true},
		60: {"id": 60, "base_name": "Horse", "rideable": true, "speed_mult": 1.5},
		70: {"id": 70, "base_name": "Note", "permanent": true},
		80: {"id": 80, "base_name": "Berry", "food_value": 4, "containable": true, "contain_size": 0.5},
		90: {"id": 90, "base_name": "Pine Floor", "floor": true},
	}
	loader.i18n_objects_chinese = {
		"10": "锋利石头",
		"20": "直树枝",
		"30": "长木杆",
		"40": "篮子",
		"50": "石墙",
		"60": "马",
		"70": "便条",
		"80": "浆果",
		"90": "松木地板",
	}
	loader.transitions = [
		[10, 20, 10, 30],
	]
	loader._recipes_by_oid = {
		20: [{"actor": 10, "target": 20, "new_actor": 10, "new_target": 30}],
		30: [{"actor": 10, "target": 20, "new_actor": 10, "new_target": 30}],
	}
	AssetRecipeIndex.build_indices(loader, loader._search_index, loader._recipes_by_oid)
	return loader


func _make_world_view(loader: AssetBundleLoader) -> WorldView:
	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	wv.local_entity_id = 1
	root.add_child(wv)
	wv.apply_entity_delta({"entities": [{"entity_id": 1, "x": 0.0, "y": 0.0, "age": 20.0, "held_object_id": 0}]})
	return wv


func _test_hover_hints_and_border_colors() -> void:
	var loader: AssetBundleLoader = _make_mock_loader()
	var wv: WorldView = _make_world_view(loader)
	wv._tiles[Vector2i(1, 0)] = {"object_id": 20}
	wv._tiles[Vector2i(2, 0)] = {"object_id": 40, "contained_ids": [80]}
	wv._tiles[Vector2i(3, 0)] = {"object_id": 50}
	wv._tiles[Vector2i(4, 0)] = {"object_id": 60}
	wv._tiles[Vector2i(5, 0)] = {"object_id": 70, "metadata_id": 123}
	wv._tiles[Vector2i(6, 0)] = {"object_id": 0, "floor_id": 90}

	# Bare hands: pickup / take container / blocked / rideable / readable / default
	_assert(WorldHoverHintHelper.format_action_hint(wv, Vector2i(1, 0)).contains("拾取"), "bare hand branch must hint pickup")
	_assert(WorldHoverHintHelper.resolve_hover_border_color(wv, Vector2i(1, 0)) == WorldHoverHintHelper.COLOR_INTERACT, "pickable item must use interact color")
	_assert(WorldHoverHintHelper.format_action_hint(wv, Vector2i(2, 0)).contains("取出"), "container with item must hint take")
	_assert(WorldHoverHintHelper.resolve_hover_border_color(wv, Vector2i(2, 0)) == WorldHoverHintHelper.COLOR_INTERACT, "container must use interact color")
	_assert(WorldHoverHintHelper.format_action_hint(wv, Vector2i(3, 0)) == "", "plain wall must have empty action hint")
	_assert(WorldHoverHintHelper.resolve_hover_border_color(wv, Vector2i(3, 0)) == WorldHoverHintHelper.COLOR_BLOCKED, "wall must use blocked color")
	_assert(WorldHoverHintHelper.format_action_hint(wv, Vector2i(4, 0)).contains("骑乘"), "horse must hint ride")
	_assert(WorldHoverHintHelper.format_action_hint(wv, Vector2i(5, 0)).contains("阅读"), "note must hint read")
	_assert(WorldHoverHintHelper.resolve_hover_border_color(wv, Vector2i(6, 0)) == WorldHoverHintHelper.COLOR_DEFAULT, "plain floor must use default color")

	# Holding Sharp Stone (10): craft with Straight Branch (20) -> Shaft (30), or put into Basket (40)
	wv.apply_entity_delta({"entities": [{"entity_id": 1, "x": 0.0, "y": 0.0, "age": 20.0, "held_object_id": 10}]})
	var craft_hint: String = WorldHoverHintHelper.format_action_hint(wv, Vector2i(1, 0))
	_assert(craft_hint.contains("合成") and craft_hint.contains("长木杆"), "held stone on branch must show craft result: " + craft_hint)
	_assert(WorldHoverHintHelper.resolve_hover_border_color(wv, Vector2i(1, 0)) == WorldHoverHintHelper.COLOR_CRAFT, "craftable target must use amber gold color")
	var summary: String = WorldViewQueries.get_hover_summary_for_tile(wv, Vector2i(1, 0))
	_assert(summary.contains(" · ") and summary.contains("长木杆"), "hover summary must append action hint with separator: " + summary)
	_assert(WorldHoverHintHelper.format_action_hint(wv, Vector2i(2, 0)).contains("放入"), "held containable on basket must hint put")

	# Holding Berry (80): eat on self tile, feed on other entity tile
	wv.apply_entity_delta({"entities": [
		{"entity_id": 1, "x": 0.0, "y": 0.0, "age": 20.0, "held_object_id": 80},
		{"entity_id": 2, "x": 7.0, "y": 0.0, "age": 1.0, "held_object_id": 0},
	]})
	_assert(WorldHoverHintHelper.format_action_hint(wv, Vector2i(0, 0)).contains("食用"), "held food on self must hint eat")
	_assert(WorldHoverHintHelper.format_action_hint(wv, Vector2i(7, 0)).contains("喂食"), "held food on other entity must hint feed")
	wv.queue_free()


func _test_hover_object_id_lookup() -> void:
	var loader: AssetBundleLoader = _make_mock_loader()
	var wv: WorldView = _make_world_view(loader)
	wv._tiles[Vector2i(1, 1)] = {"object_id": 20, "floor_id": 90}
	wv._tiles[Vector2i(2, 1)] = {"object_id": 0, "floor_id": 90}
	wv._tiles[Vector2i(3, 1)] = {"object_id": 0, "floor_id": 0}
	_assert(WorldViewQueries.get_hover_object_id_for_tile(wv, Vector2i(1, 1)) == 20, "must prefer object_id over floor_id")
	_assert(WorldViewQueries.get_hover_object_id_for_tile(wv, Vector2i(2, 1)) == 90, "must fallback to floor_id when object_id is 0")
	_assert(WorldViewQueries.get_hover_object_id_for_tile(wv, Vector2i(3, 1)) == 0, "must return 0 on empty tile")
	_assert(WorldViewQueries.get_hover_object_id_for_tile(wv, Vector2i(9, 9)) == 0, "must return 0 on missing tile")
	wv.queue_free()


func _test_path_overlay_lifecycle() -> void:
	var loader: AssetBundleLoader = _make_mock_loader()
	var wv: WorldView = _make_world_view(loader)
	_assert(wv._path_overlay != null, "WorldView must mount _path_overlay")
	_assert(wv._path_overlay.z_index == -4, "WorldPathOverlay z_index must be -4")
	_assert(not wv._path_overlay.is_processing(), "WorldPathOverlay must disable _process when idle")

	var path: Array[Vector2i] = [Vector2i(1, 0), Vector2i(2, 0), Vector2i(3, 0)]
	wv.set_click_path_preview(path, true)
	_assert(wv._path_overlay.has_active_path(), "set_click_path_preview must activate path")
	_assert(wv._path_overlay.has_pending_action(), "pending action flag must be stored")
	_assert(wv._path_overlay.is_ripple_active() and wv._path_overlay.is_processing(), "ripple must enable _process")

	wv._path_overlay._process(0.30)
	_assert(not wv._path_overlay.is_ripple_active() and not wv._path_overlay.is_processing(), "ripple must stop _process after 0.25s")

	# Advance path via entity delta
	wv.apply_entity_delta({"entities": [{"entity_id": 1, "x": 1.0, "y": 0.0, "age": 20.0}]})
	_assert(wv._path_overlay.get_path_nodes().size() == 2, "reaching first node must trim path to 2 nodes")
	wv.apply_entity_delta({"entities": [{"entity_id": 1, "x": 3.0, "y": 0.0, "age": 20.0}]})
	_assert(not wv._path_overlay.has_active_path(), "reaching goal node must clear path overlay")

	# Clear via clear_local_visual_target
	wv.set_click_path_preview([Vector2i(4, 0), Vector2i(5, 0)], false)
	_assert(wv._path_overlay.has_active_path(), "new move path must be active")
	wv.clear_local_visual_target()
	_assert(not wv._path_overlay.has_active_path(), "clear_local_visual_target must clear path preview")
	wv.queue_free()


func _test_speech_bubble_card_and_fade() -> void:
	var ev: EntityView = EntityView.new()
	ev.entity_id = 42
	root.add_child(ev)
	_assert(ev._speech_bubble != null, "EntityView must create _speech_bubble")
	_assert(ev._speech_bubble.z_index == 25, "SpeechBubbleView z_index must be 25")
	_assert(ev._speech_bubble.panel is PanelContainer, "SpeechBubbleView must contain a PanelContainer")
	_assert(ev._bubble_label == ev._speech_bubble.label, "_bubble_label must alias _speech_bubble.label")

	_assert(is_equal_approx(SpeechBubbleView.compute_duration("Hi"), 3.5), "short text must clamp duration to 3.5s")
	_assert(is_equal_approx(SpeechBubbleView.compute_duration("12345678901234567890"), 4.6), "20-char text must compute 4.6s")
	var long_txt: String = "a".repeat(80)
	_assert(is_equal_approx(SpeechBubbleView.compute_duration(long_txt), 7.0), "long text must clamp duration to 7.0s")

	ev.show_chat_bubble("你好世界", false)
	_assert(ev.is_chat_bubble_visible() and ev._speech_bubble.visible, "show_chat_bubble must show card and label")
	_assert(ev._bubble_timer >= 3.5 and ev._bubble_timer <= 7.0, "default duration must be dynamic")
	_assert(is_equal_approx(ev._speech_bubble.modulate.a, 1.0), "fresh bubble alpha must be 1.0")

	# Step into last 0.25s -> alpha should fade to ~0.5
	var step_to_fade: float = ev._bubble_timer - 0.25
	ev.step_animation(step_to_fade, null, null, true)
	_assert(ev.is_chat_bubble_visible(), "bubble must still be visible at 0.25s remaining")
	_assert(absf(ev._speech_bubble.modulate.a - 0.5) < 0.05, "bubble must fade alpha to ~0.5 at 0.25s remaining")

	# Step past expiry
	ev.step_animation(0.30, null, null, true)
	_assert(not ev.is_chat_bubble_visible() and not ev._speech_bubble.visible, "expired bubble must hide")
	_assert(is_equal_approx(ev._speech_bubble.modulate.a, 1.0), "hidden bubble must reset modulate.a to 1.0")
	ev.queue_free()


func _test_exponential_zoom_and_reset() -> void:
	var loader: AssetBundleLoader = _make_mock_loader()
	var wv: WorldView = _make_world_view(loader)
	wv.adjust_zoom(1.0)
	_assert(absf(wv._target_zoom - 1.12) < 0.0001, "adjust_zoom(1.0) must scale by 1.12x")
	wv.adjust_zoom(-1.0)
	_assert(absf(wv._target_zoom - 1.0) < 0.0001, "adjust_zoom(-1.0) must invert 1.12x cleanly")
	wv.adjust_zoom(20.0)
	_assert(is_equal_approx(wv._target_zoom, WorldView.ZOOM_MAX), "zoom must clamp to ZOOM_MAX")
	wv.adjust_zoom(-40.0)
	_assert(is_equal_approx(wv._target_zoom, WorldView.ZOOM_MIN), "zoom must clamp to ZOOM_MIN")
	wv.reset_zoom()
	_assert(is_equal_approx(wv._target_zoom, 1.0), "reset_zoom must restore 1.0")

	# Camera zoom snap without micro-jitter
	wv._camera.zoom = Vector2(1.001, 1.001)
	WorldViewEntities.process_entities_and_camera(wv, 0.016)
	_assert(wv._camera.zoom.x == 1.0 and wv._camera.zoom.y == 1.0, "camera zoom near target must snap cleanly")
	wv.queue_free()


func _test_shift_t_and_middle_click_controls() -> void:
	var main_node: OneLifeMain = OneLifeMain.new()
	root.add_child(main_node)
	main_node.set("_force_input_ready", true)
	main_node.hud.set_logged_in(true)
	var loader: AssetBundleLoader = _make_mock_loader()
	main_node.asset_loader = loader
	main_node.world_view.asset_loader = loader
	main_node.hud.recipe_panel.asset_loader = loader
	main_node.world_view._tiles[Vector2i(1, 0)] = {"object_id": 20}
	main_node._has_last_hover_tile = true
	main_node._last_hover_tile = Vector2i(1, 0)

	# Middle mouse button resets zoom
	main_node.world_view.adjust_zoom(2.0)
	var mmb: InputEventMouseButton = InputEventMouseButton.new()
	mmb.pressed = true
	mmb.button_index = MOUSE_BUTTON_MIDDLE
	MainInputController.handle_unhandled_input(main_node, mmb)
	_assert(is_equal_approx(main_node.world_view._target_zoom, 1.0), "middle mouse button must reset zoom")

	# Shift+T opens recipe panel and selects hovered object 20
	var kev: InputEventKey = InputEventKey.new()
	kev.pressed = true
	kev.keycode = KEY_T
	kev.shift_pressed = true
	MainInputController.handle_unhandled_input(main_node, kev)
	_assert(main_node.hud.recipe_panel.visible, "Shift+T on hovered object must open recipe panel")
	_assert(main_node.hud.recipe_panel._selected_oid == 20, "Shift+T must select hovered object id 20")
	main_node.queue_free()
