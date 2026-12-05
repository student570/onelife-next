class_name MainInputController
extends RefCounted
## Input and unhandled-input routing for OneLifeMain.


static func _resolve_effective_key(kev: InputEventKey) -> Key:
	if kev.keycode != KEY_NONE and kev.keycode != KEY_UNKNOWN:
		return kev.keycode
	if kev.physical_keycode != KEY_NONE and kev.physical_keycode != KEY_UNKNOWN:
		return kev.physical_keycode
	return KEY_NONE


static func clear_hover_state(main: OneLifeMain) -> void:
	main._has_last_hover_tile = false
	if is_instance_valid(main.hud):
		main.hud.set_hover_info("")
	if is_instance_valid(main.world_view) and main.world_view.has_method("set_hover_tile"):
		main.world_view.set_hover_tile(Vector2i.ZERO, false)


static func _toggle_modal_panel(main: OneLifeMain, panel_name: String, vp: Viewport) -> void:
	if not is_instance_valid(main.hud):
		return
	main.hud.toggle_exclusive_panel(panel_name)
	if main.hud.is_blocking_modal_open():
		clear_hover_state(main)
	if vp != null:
		vp.set_input_as_handled()


static func _is_slash_key(kev: InputEventKey, eff_key: Key) -> bool:
	return (
		eff_key == KEY_SLASH
		or eff_key == KEY_KP_DIVIDE
		or kev.physical_keycode == KEY_SLASH
		or kev.unicode == 47
		or kev.unicode == 0xFF0F
	)


static func handle_input(main: OneLifeMain, event: InputEvent) -> void:
	if event is InputEventKey:
		var kev: InputEventKey = event as InputEventKey
		if kev.pressed and not kev.echo:
			var eff_key: Key = _resolve_effective_key(kev)
			var vp: Viewport = main.get_viewport()
			var focus_owner: Control = vp.gui_get_focus_owner() if vp != null else null
			if eff_key == KEY_ESCAPE:
				if focus_owner is LineEdit or focus_owner is TextEdit:
					var in_recipe: bool = is_instance_valid(main.hud) and is_instance_valid(main.hud.recipe_panel) and main.hud.recipe_panel.visible and main.hud.recipe_panel.is_ancestor_of(focus_owner)
					var in_chat: bool = is_instance_valid(main.hud) and is_instance_valid(main.hud.chat_panel) and main.hud.chat_panel.visible and main.hud.chat_panel.is_ancestor_of(focus_owner)
					var in_admin: bool = is_instance_valid(main.hud) and is_instance_valid(main.hud.admin_panel) and main.hud.admin_panel.visible and main.hud.admin_panel.is_ancestor_of(focus_owner)
					var in_social: bool = is_instance_valid(main.hud) and is_instance_valid(main.hud.social_panel) and main.hud.social_panel.is_panel_visible() and main.hud.social_panel.is_ancestor_of(focus_owner)
					focus_owner.release_focus()
					if in_recipe:
						main.hud.recipe_panel.set_panel_visible(false)
						main.hud._update_modal_backdrop()
					elif in_chat:
						main.hud.set_chat_panel_visible(false)
					elif in_admin:
						main.hud.admin_panel.set_panel_visible(false)
						main.hud._update_modal_backdrop()
					elif in_social:
						main.hud.social_panel.set_panel_visible(false)
						main.hud._update_modal_backdrop()
					elif is_instance_valid(main.hud) and ClientSettings.get_int("hideGameUI", 0) == 1:
						main.hud.set_chat_panel_visible(false)
					if vp != null:
						vp.set_input_as_handled()
					return
				if is_instance_valid(main.hud):
					if main.hud.close_active_secondary_modal():
						if vp != null:
							vp.set_input_as_handled()
						return
					if main._is_input_connected() and not main.hud.is_blocking_modal_open():
						main._clear_click_path()
						main.hud.open_settings_modal()
						clear_hover_state(main)
						if vp != null:
							vp.set_input_as_handled()
				return
			if main._is_input_connected() and not main._is_hard_blocking_modal_open():
				var no_mod: bool = not kev.ctrl_pressed and not kev.alt_pressed and not kev.meta_pressed
				var in_text: bool = focus_owner is LineEdit or focus_owner is TextEdit
				var in_admin_text: bool = in_text and is_instance_valid(main.hud) and is_instance_valid(main.hud.admin_panel) and main.hud.admin_panel.visible and main.hud.admin_panel.is_ancestor_of(focus_owner)
				if no_mod and (not in_text or in_admin_text) and eff_key == KEY_F1 and main._is_admin:
					var settings_open: bool = is_instance_valid(main.hud) and is_instance_valid(main.hud.settings_page) and main.hud.settings_page.visible
					if is_instance_valid(main.hud) and not settings_open:
						_toggle_modal_panel(main, "admin", vp)
					return
				var modal_open: bool = is_instance_valid(main.hud) and main.hud.is_blocking_modal_open()
				if no_mod and not in_text and not modal_open:
					if eff_key == KEY_TAB:
						if is_instance_valid(main.hud):
							main.hud.cycle_hint(-1 if kev.shift_pressed else 1)
							if vp != null:
								vp.set_input_as_handled()
						return
					if (eff_key == KEY_ENTER or eff_key == KEY_KP_ENTER) and not (focus_owner is BaseButton):
						open_chat_input(main, "")
						return
					if _is_slash_key(kev, eff_key):
						open_chat_input(main, "/")
						return
					if eff_key == KEY_SPACE and not (focus_owner is BaseButton) and is_instance_valid(main.world_view):
						var paused: bool = main.world_view.toggle_camera_pause()
						main._sys_chat("摄像机已暂停跟随" if paused else "摄像机已恢复跟随")
						if vp != null:
							vp.set_input_as_handled()
						return
	elif event is InputEventMouseMotion:
		if is_instance_valid(main.hud):
			var vp_m: Viewport = main.get_viewport()
			var hovered: Control = vp_m.gui_get_hovered_control() if vp_m != null else null
			if hovered != null or main.hud.is_blocking_modal_open():
				clear_hover_state(main)


static func open_chat_input(main: OneLifeMain, prefill: String = "") -> void:
	if not is_instance_valid(main.hud) or not is_instance_valid(main.hud.chat_panel):
		return
	main.hud.set_chat_panel_visible(true)
	if ClientSettings.get_int("hideGameUI", 0) == 1:
		main.hud.chat_panel.set_panel_visible(true)
	main.hud.chat_panel.focus_input()
	if prefill != "" and main.hud.chat_panel._input != null:
		main.hud.chat_panel._input.text = prefill
		main.hud.chat_panel._input.caret_column = prefill.length()
	var vp: Viewport = main.get_viewport()
	if vp != null:
		vp.set_input_as_handled()


static func handle_unhandled_input(main: OneLifeMain, event: InputEvent) -> void:
	if not main._is_input_connected():
		return
	if main._is_hard_blocking_modal_open():
		return
	var vp: Viewport = main.get_viewport()
	var focus_owner: Control = vp.gui_get_focus_owner() if vp != null else null
	if focus_owner is LineEdit or focus_owner is TextEdit:
		if event is InputEventMouseButton:
			var fmev: InputEventMouseButton = event as InputEventMouseButton
			var is_click_btn: bool = (
				fmev.button_index == MOUSE_BUTTON_LEFT
				or fmev.button_index == MOUSE_BUTTON_RIGHT
				or fmev.button_index == MOUSE_BUTTON_MIDDLE
			)
			if fmev.pressed and is_click_btn:
				focus_owner.release_focus()
				if is_instance_valid(main.hud) and ClientSettings.get_int("hideGameUI", 0) == 1:
					main.hud.set_chat_panel_visible(false)
				if vp != null:
					vp.set_input_as_handled()
		return
	if is_instance_valid(main.hud) and main.hud.is_blocking_modal_open():
		var settings_open: bool = is_instance_valid(main.hud.settings_page) and main.hud.settings_page.visible
		if not settings_open and event is InputEventKey:
			var mkev: InputEventKey = event as InputEventKey
			var meff: Key = _resolve_effective_key(mkev)
			if mkev.pressed and not mkev.echo and not mkev.ctrl_pressed and not mkev.alt_pressed and not mkev.meta_pressed:
				if meff == KEY_T:
					_toggle_modal_panel(main, "recipe", vp)
				elif meff == KEY_R:
					_toggle_modal_panel(main, "social", vp)
				elif meff == KEY_H:
					_toggle_modal_panel(main, "keybinds", vp)
		return

	if not is_instance_valid(main.world_view):
		return

	if event is InputEventKey:
		_handle_gameplay_key(main, event as InputEventKey, vp)
	elif event is InputEventMouseMotion:
		_handle_mouse_motion(main, event as InputEventMouseMotion)
	elif event is InputEventMouseButton:
		_handle_mouse_button(main, event as InputEventMouseButton)


static func _handle_gameplay_key(main: OneLifeMain, kev: InputEventKey, vp: Viewport) -> void:
	if not kev.pressed or kev.echo or kev.ctrl_pressed or kev.alt_pressed or kev.meta_pressed:
		return
	var eff_key: Key = _resolve_effective_key(kev)
	if _is_slash_key(kev, eff_key):
		open_chat_input(main, "/")
		return
	var cur: Vector2i = main.world_view.get_local_tile_pos()
	var base_tile: Vector2i = main._predicted_tile if main._has_predicted_tile else cur
	match eff_key:
		KEY_W, KEY_UP, KEY_S, KEY_DOWN, KEY_A, KEY_LEFT, KEY_D, KEY_RIGHT:
			main._clear_click_path()
			if not main._vog_active:
				var key_dir: Vector2i = Vector2i.ZERO
				if eff_key == KEY_W or eff_key == KEY_UP:
					key_dir = Vector2i(0, 1)
				elif eff_key == KEY_S or eff_key == KEY_DOWN:
					key_dir = Vector2i(0, -1)
				elif eff_key == KEY_A or eff_key == KEY_LEFT:
					key_dir = Vector2i(-1, 0)
				elif eff_key == KEY_D or eff_key == KEY_RIGHT:
					key_dir = Vector2i(1, 0)
				var held_dir: Vector2i = main._get_held_move_dir(true)
				var desired_dir: Vector2i = held_dir if held_dir != Vector2i.ZERO else key_dir
				if main._move_cooldown_sec <= 0.0 and main._in_flight_steps.size() < OneLifeMain.MAX_IN_FLIGHT_STEPS:
					var chosen_dir: Vector2i = main._resolve_wasd_step(base_tile, desired_dir)
					if chosen_dir != Vector2i.ZERO:
						main._dispatch_predicted_step(base_tile + chosen_dir, chosen_dir)
				else:
					main._buffered_move_dir = desired_dir
					main._buffered_move_ttl = OneLifeMain.MOVE_TAP_BUFFER_SEC
		KEY_E:
			if main._vog_active:
				return
			main._clear_click_path()
			if ClientSettings.get_int("eKeyForRightClick", 0) == 1:
				if vp != null:
					var m_tile: Vector2i = main.world_view.screen_to_tile(vp.get_mouse_position())
					main._handle_right_click(base_tile, m_tile)
			elif is_instance_valid(main.ws_client):
				var _ok: bool = main.ws_client.send_tile_action("pickup", base_tile.x, base_tile.y)
				main.world_view.play_local_action_feedback("pickup", 0)
		KEY_Q:
			if main._vog_active:
				return
			main._clear_click_path()
			if is_instance_valid(main.ws_client):
				var _ok: bool = main.ws_client.send_tile_action("drop", base_tile.x, base_tile.y)
				main.world_view.play_local_action_feedback("drop", 0)
		KEY_F:
			if main._vog_active:
				return
			main._clear_click_path()
			var ed: Dictionary = main.world_view.get_local_entity_data()
			var held_id: int = HudStatsBinder.safe_int(ed, "held_object_id", 0)
			var hdef: Dictionary = main.asset_loader.resolve_object(held_id) if (held_id > 0 and main.asset_loader != null) else {}
			if HudStatsBinder.safe_int(hdef, "food_value", 0) > 0:
				main._pending_eat_oid = held_id
				if is_instance_valid(main.ws_client):
					var _ok: bool = main.ws_client.send_tile_action("eat", base_tile.x, base_tile.y)
			else:
				var f_target: Vector2i = main._find_f_key_target(base_tile, ed, hdef)
				if is_instance_valid(main.ws_client):
					var _ok: bool = main.ws_client.send_tile_action("use", f_target.x, f_target.y)
				main.world_view.play_local_action_feedback("use", held_id)
		KEY_C:
			if main._vog_active:
				return
			main._clear_click_path()
			if is_instance_valid(main.ws_client):
				var _ok: bool = main.ws_client.send_tile_action("swap", base_tile.x, base_tile.y)
				main.world_view.play_local_action_feedback("swap", 0)
		KEY_M:
			if main._vog_active:
				return
			main._clear_click_path()
			var ed_m: Dictionary = main.world_view.get_local_entity_data()
			if is_instance_valid(main.ws_client):
				if HudStatsBinder.safe_int(ed_m, "mounted_object_id", 0) > 0:
					var dismount_tile: Vector2i = main._find_dismount_target_tile(base_tile)
					var _ok: bool = main.ws_client.send_tile_action("dismount", dismount_tile.x, dismount_tile.y)
				else:
					var mount_tile: Vector2i = main._find_mount_target_tile(base_tile)
					var _ok: bool = main.ws_client.send_tile_action("mount", mount_tile.x, mount_tile.y)
		KEY_T:
			if kev.shift_pressed and main._has_last_hover_tile and is_instance_valid(main.hud) and is_instance_valid(main.hud.recipe_panel):
				var hover_oid: int = WorldViewQueries.get_hover_object_id_for_tile(main.world_view, main._last_hover_tile)
				if hover_oid > 0:
					if not main.hud.recipe_panel.visible:
						_toggle_modal_panel(main, "recipe", vp)
					main.hud.recipe_panel.select_object(hover_oid)
					if vp != null:
						vp.set_input_as_handled()
					return
			_toggle_modal_panel(main, "recipe", vp)
		KEY_H:
			_toggle_modal_panel(main, "keybinds", vp)
		KEY_TAB:
			if is_instance_valid(main.hud):
				main.hud.cycle_hint(-1 if kev.shift_pressed else 1)
				if vp != null:
					vp.set_input_as_handled()
		KEY_SPACE:
			var paused: bool = main.world_view.toggle_camera_pause()
			main._sys_chat("摄像机已暂停跟随" if paused else "摄像机已恢复跟随")
			if vp != null:
				vp.set_input_as_handled()
		KEY_V:
			if main._is_admin and is_instance_valid(main.ws_client):
				var _ok: bool = main.ws_client.send_admin_cmd("/vog")
		KEY_ENTER, KEY_KP_ENTER:
			open_chat_input(main, "")
		KEY_R:
			_toggle_modal_panel(main, "social", vp)
		KEY_F1:
			if main._is_admin:
				_toggle_modal_panel(main, "admin", vp)


static func _handle_mouse_motion(main: OneLifeMain, mmev: InputEventMouseMotion) -> void:
	if not is_instance_valid(main.hud):
		return
	if ClientSettings.get_int("showMouseOverHighlights", 1) == 0:
		main._has_last_hover_tile = false
		main.hud.set_hover_info("")
		if main.world_view.has_method("set_hover_tile"):
			main.world_view.call("set_hover_tile", Vector2i.ZERO, false)
	else:
		var hover_tile: Vector2i = main.world_view.screen_to_tile(mmev.position)
		if not main._has_last_hover_tile or hover_tile != main._last_hover_tile:
			main._has_last_hover_tile = true
			main._last_hover_tile = hover_tile
			if main.world_view.has_method("set_hover_tile"):
				main.world_view.call("set_hover_tile", hover_tile, true)
			main.hud.set_hover_info(main.world_view.get_hover_summary_for_tile(hover_tile))


static func _handle_mouse_button(main: OneLifeMain, mev: InputEventMouseButton) -> void:
	if not mev.pressed:
		return
	if mev.button_index == MOUSE_BUTTON_WHEEL_UP:
		main.world_view.adjust_zoom(1.0)
		return
	if mev.button_index == MOUSE_BUTTON_WHEEL_DOWN:
		main.world_view.adjust_zoom(-1.0)
		return
	if mev.button_index == MOUSE_BUTTON_MIDDLE:
		main.world_view.reset_zoom()
		return
	if not main._vog_active:
		var tile: Vector2i = main.world_view.screen_to_tile(mev.position)
		var cur_tile: Vector2i = main._predicted_tile if main._has_predicted_tile else main.world_view.get_local_tile_pos()
		if mev.button_index == MOUSE_BUTTON_RIGHT:
			main._handle_right_click(cur_tile, tile)
		elif mev.button_index == MOUSE_BUTTON_LEFT:
			main._handle_left_click(cur_tile, tile)
