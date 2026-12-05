class_name HudModalCoordinator
extends RefCounted
## Modal stack, backdrop z-ordering, exclusive panel switching, and death/reconnect transitions for HudPanel.


static func _is_tutorial_modal_open(hud: HudPanel) -> bool:
	return hud.tutorial_banner != null and hud.tutorial_banner.is_completion_modal_open()


static func update_modal_backdrop(hud: HudPanel) -> void:
	if (
		hud._reopen_login_after_settings
		and not hud._game_ui_active
		and hud._local_entity_id <= 0
		and hud._login_box != null
		and not hud._login_box.visible
		and not (hud.settings_page != null and hud.settings_page.visible)
		and not (hud.update_modal != null and hud.update_modal.is_modal_open())
		and not (hud.death_modal != null and hud.death_modal.is_modal_open())
		and not (hud.reconnect_modal != null and hud.reconnect_modal.is_modal_open())
	):
		hud._login_box.visible = true
		hud._reopen_login_after_settings = false
	var blocking: bool = is_blocking_modal_open(hud)
	sync_invite_banner_suppression(hud)
	if hud._modal_backdrop != null:
		hud._modal_backdrop.visible = blocking
		var top_z: int = HudPanel.Z_BACKDROP + 1
		if hud.update_modal != null and hud.update_modal.is_modal_open():
			top_z = hud.update_modal.z_index
		elif hud.reconnect_modal != null and hud.reconnect_modal.is_modal_open():
			top_z = hud.reconnect_modal.z_index
		elif hud.death_modal != null and hud.death_modal.is_modal_open():
			top_z = hud.death_modal.z_index
		elif hud.settings_page != null and hud.settings_page.visible:
			top_z = hud.settings_page.z_index
		elif hud._login_box != null and hud._login_box.visible:
			top_z = hud._login_box.z_index
		elif (
			(hud.recipe_panel != null and hud.recipe_panel.visible)
			or (hud.social_panel != null and hud.social_panel.is_panel_visible())
			or (hud.admin_panel != null and hud.admin_panel.visible)
			or (hud.keybinds_modal != null and hud.keybinds_modal.visible)
			or _is_tutorial_modal_open(hud)
		):
			top_z = HudPanel.Z_PANEL
		hud._modal_backdrop.z_index = top_z - 1
		var only_login: bool = (
			hud._login_box != null and hud._login_box.visible
			and not (hud.settings_page != null and hud.settings_page.visible)
			and not (hud.recipe_panel != null and hud.recipe_panel.visible)
			and not (hud.social_panel != null and hud.social_panel.is_panel_visible())
			and not (hud.admin_panel != null and hud.admin_panel.visible)
			and not (hud.keybinds_modal != null and hud.keybinds_modal.visible)
			and not _is_tutorial_modal_open(hud)
			and not (hud.death_modal != null and hud.death_modal.is_modal_open())
			and not (hud.reconnect_modal != null and hud.reconnect_modal.is_modal_open())
			and not (hud.update_modal != null and hud.update_modal.is_modal_open())
		)
		hud._modal_backdrop.color = Color(0.04, 0.03, 0.02, 0.08) if only_login else Color(0.04, 0.03, 0.02, 0.52)


static func sync_invite_banner_suppression(hud: HudPanel) -> void:
	if hud.social_panel == null:
		return
	var suppress_invite: bool = (
		ClientSettings.get_int("hideGameUI", 0) == 1
		or (hud._login_box != null and hud._login_box.visible)
		or (hud.settings_page != null and hud.settings_page.visible)
		or (hud.recipe_panel != null and hud.recipe_panel.visible)
		or (hud.admin_panel != null and hud.admin_panel.visible)
		or (hud.keybinds_modal != null and hud.keybinds_modal.visible)
		or _is_tutorial_modal_open(hud)
		or (hud.death_modal != null and hud.death_modal.is_modal_open())
		or (hud.reconnect_modal != null and hud.reconnect_modal.is_modal_open())
		or (hud.update_modal != null and hud.update_modal.is_modal_open())
	)
	hud.social_panel.set_modal_suppressed(suppress_invite)


static func is_blocking_modal_open(hud: HudPanel) -> bool:
	return (
		(hud._login_box != null and hud._login_box.visible)
		or (hud.settings_page != null and hud.settings_page.visible)
		or (hud.recipe_panel != null and hud.recipe_panel.visible)
		or (hud.social_panel != null and hud.social_panel.is_panel_visible())
		or (hud.admin_panel != null and hud.admin_panel.visible)
		or (hud.keybinds_modal != null and hud.keybinds_modal.visible)
		or _is_tutorial_modal_open(hud)
		or (hud.death_modal != null and hud.death_modal.is_modal_open())
		or (hud.reconnect_modal != null and hud.reconnect_modal.is_modal_open())
		or (hud.update_modal != null and hud.update_modal.is_modal_open())
	)


static func close_active_secondary_modal(hud: HudPanel) -> bool:
	if hud.update_modal != null and hud.update_modal.is_modal_open():
		hud.update_modal._on_later_pressed()
		update_modal_backdrop(hud)
		return true
	if hud.reconnect_modal != null and hud.reconnect_modal.is_modal_open():
		hud.reconnect_modal.cancel_to_login()
		update_modal_backdrop(hud)
		return true
	if hud.settings_page.visible:
		hud.settings_page.close_panel()
		return true
	if _is_tutorial_modal_open(hud):
		hud.tutorial_banner.close_completion_modal()
		update_modal_backdrop(hud)
		return true
	if hud.recipe_panel.visible:
		hud.recipe_panel.set_panel_visible(false)
		update_modal_backdrop(hud)
		return true
	if hud.social_panel.is_panel_visible():
		hud.social_panel.set_panel_visible(false)
		update_modal_backdrop(hud)
		return true
	if hud.admin_panel.visible:
		hud.admin_panel.set_panel_visible(false)
		update_modal_backdrop(hud)
		return true
	if hud.keybinds_modal.visible:
		hud.keybinds_modal.set_panel_visible(false)
		update_modal_backdrop(hud)
		return true
	if hud.compass_widget.is_minimap_open():
		hud.compass_widget.close_minimap()
		return true
	if hud.chat_panel != null and hud.chat_panel.visible:
		hud.set_chat_panel_visible(false)
		return true
	return false


static func open_settings_modal(hud: HudPanel, from_update_modal: bool = false) -> void:
	if hud.death_modal.is_modal_open() or hud.reconnect_modal.is_modal_open():
		return
	if hud.update_modal != null and hud.update_modal.is_modal_open() and not from_update_modal:
		return
	hud._release_all_text_focus()
	close_non_settings_panels(hud, "")
	if hud.compass_widget != null:
		hud.compass_widget.close_minimap()
	if from_update_modal and hud.update_modal != null and hud.update_modal.is_modal_open():
		hud.update_modal.visible = false
		hud._reopen_update_after_settings = true
	else:
		hud._reopen_update_after_settings = false
	if hud._login_box.visible:
		hud._login_box.visible = false
		hud._reopen_login_after_settings = true
	elif hud._local_entity_id > 0:
		hud._reopen_login_after_settings = false
	hud.settings_page.open_panel(hud._local_entity_id > 0, hud._show_fps, hud._show_ping, hud._show_net)
	update_modal_backdrop(hud)


static func on_settings_closed(hud: HudPanel) -> void:
	var reopened_update: bool = false
	if (
		hud._reopen_update_after_settings
		and hud.update_modal != null
		and not (hud.reconnect_modal != null and hud.reconnect_modal.visible)
		and not (hud.death_modal != null and hud.death_modal.visible)
	):
		hud.update_modal.visible = true
		reopened_update = true
	hud._reopen_update_after_settings = false
	if hud._reopen_login_after_settings and hud._local_entity_id <= 0 and not reopened_update:
		hud._login_box.visible = true
		hud._reopen_login_after_settings = false
	elif hud._local_entity_id > 0:
		hud._reopen_login_after_settings = false
	update_modal_backdrop(hud)


static func close_non_settings_panels(hud: HudPanel, except_kind: String) -> void:
	if except_kind != "tutorial_complete" and _is_tutorial_modal_open(hud):
		hud.tutorial_banner.close_completion_modal()
	if except_kind != "recipe" and hud.recipe_panel.visible:
		hud.recipe_panel.set_panel_visible(false)
	if except_kind != "social" and hud.social_panel.is_panel_visible():
		hud.social_panel.set_panel_visible(false)
	if except_kind != "admin" and hud.admin_panel.visible:
		hud.admin_panel.set_panel_visible(false)
	if except_kind != "keybinds" and hud.keybinds_modal.visible:
		hud.keybinds_modal.set_panel_visible(false)


static func toggle_exclusive_panel(hud: HudPanel, panel_kind: String) -> void:
	if hud.death_modal.is_modal_open() or hud.reconnect_modal.is_modal_open() or (hud.update_modal != null and hud.update_modal.is_modal_open()):
		return
	hud._release_all_text_focus()
	if hud.settings_page.visible:
		hud.settings_page.close_panel(true)
	close_non_settings_panels(hud, panel_kind)
	if hud.compass_widget != null:
		hud.compass_widget.close_minimap()
	if panel_kind == "recipe":
		hud.recipe_panel.toggle_panel()
	elif panel_kind == "social":
		hud.social_panel.toggle_panel()
	elif panel_kind == "admin":
		hud.admin_panel.toggle_panel()
	elif panel_kind == "keybinds":
		hud.keybinds_modal.toggle_panel()
	update_modal_backdrop(hud)


static func show_death_modal(hud: HudPanel, msg: Dictionary) -> void:
	hud._release_all_text_focus()
	hud._login_box.visible = false
	hud._chat_open = false
	hud.chat_panel.unfocus_input()
	hud.chat_panel.visible = false
	hud.social_panel.reset()
	hud.recipe_panel.reset()
	hud.keybinds_modal.reset()
	hud.reconnect_modal.reset()
	hud.admin_panel.set_admin_enabled(false)
	hud._reopen_login_after_settings = false
	hud._reopen_update_after_settings = false
	if hud.settings_page.visible:
		hud.settings_page.close_panel(true)
	if hud.update_modal != null and hud.update_modal.is_modal_open() and not hud.update_modal._is_forced and not hud.update_modal._is_downloading:
		hud.update_modal.visible = false
	if hud.status_vignette != null:
		hud.status_vignette.reset()
	if hud.compass_widget != null:
		hud.compass_widget.close_minimap()
	hud.set_hover_info("")
	hud._hint_panel.visible = false
	hud._vog_banner.visible = false
	hud.set_tutorial_mode(false)
	for btn: Button in [hud._chat_btn, hud._social_btn, hud._recipe_btn, hud._help_btn, hud._admin_btn]:
		btn.visible = false
	hud.death_modal.show_death(msg)
	update_modal_backdrop(hud)
