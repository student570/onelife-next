extends SceneTree
## Headless regression tests for Wave 2 Track UX-Impl-B:
## RecipePanel search & recents, KeybindsModal sync & viewport adapt, HudCorners tooltip card & layout,
## ChatPanel slash hints & Tab completion, EquipmentBar held tooltip, HudStatsBinder condition/craving/hungry,
## StatusVignette hungry & extreme-temp pulse, SurvivalAlertController dual-tone hungry alert, and DeathModal.

var _failed: bool = false
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return false
	_done = true
	call_deferred("_run_all_tests")
	return false


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _run_all_tests() -> void:
	_test_recipe_panel_search_and_recents()
	_test_keybinds_modal_and_hud_corners()
	_test_chat_panel_slash_hints_and_tab()
	_test_equipment_held_tooltip_and_hud_stats()
	_test_status_vignette_and_survival_alerts()
	_test_death_modal_epitaph_copy_and_adapt()
	if _failed:
		quit(1)
		return
	print("UX_HUD_PANELS_TESTS_OK")
	quit(0)


func _make_mock_loader() -> AssetBundleLoader:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.base_objects = {
		10: {"id": 10, "base_name": "Wild Gooseberry", "food_value": 4, "num_slots": 0},
		20: {"id": 20, "base_name": "Basket", "food_value": 0, "num_slots": 3},
		30: {"id": 30, "base_name": "Wheat Sheaf", "food_value": 0, "num_slots": 0},
		40: {"id": 40, "base_name": "Baked Pie", "food_value": 12, "num_slots": 0},
		50: {"id": 50, "base_name": "Sharp Stone", "food_value": 0, "num_slots": 0},
		60: {"id": 60, "base_name": "Clay Bowl", "food_value": 0, "num_slots": 1},
		70: {"id": 70, "base_name": "Cooked Mutton", "food_value": 14, "num_slots": 0},
		80: {"id": 80, "base_name": "Steel Axe", "food_value": 0, "num_slots": 0},
	}
	loader._build_search_and_recipe_indices()
	return loader


func _test_recipe_panel_search_and_recents() -> void:
	var loader: AssetBundleLoader = _make_mock_loader()
	var panel: RecipePanel = RecipePanel.new()
	panel.asset_loader = loader
	root.add_child(panel)

	_assert(panel._search_edit.clear_button_enabled, "RecipePanel: _search_edit must enable clear button")
	panel.set_panel_visible(true)

	# Debounced filter via text_changed (fires after debounce window)
	panel._search_edit.text = "Pie"
	panel._search_edit.text_changed.emit("Pie")
	_assert(panel.has_pending_debounced_search(), "RecipePanel: text_changed must schedule debounced search")
	panel._process(RecipePanel.SEARCH_DEBOUNCE_SEC + 0.02)
	_assert(panel.get_selected_object_id() == 40, "RecipePanel: debounced text_changed must filter and select Baked Pie (#40)")

	# Record > 6 recents to verify deduplication, head insertion, and max-6 cap
	for oid: int in [10, 20, 30, 40, 50, 60, 70, 20]:
		panel._show_recipes(oid)
	var recents: Array[int] = panel.get_recent_object_ids()
	_assert(recents.size() == 6, "RecipePanel: _recent_oids must cap at 6, got %d" % recents.size())
	_assert(recents[0] == 20 and recents[1] == 70, "RecipePanel: _recent_oids must deduplicate and prepend latest oid")

	# Empty search shows "最近查看" header + recent quick buttons before default list
	panel._search_edit.text = ""
	panel._search_edit.text_changed.emit("")
	panel._process(RecipePanel.SEARCH_DEBOUNCE_SEC + 0.02)
	var has_recent_hdr: bool = false
	var first_child: Node = panel._list_box.get_child(0) if panel._list_box.get_child_count() > 0 else null
	if first_child is Label:
		var lbl: Label = first_child
		has_recent_hdr = lbl.text == "最近查看"
	_assert(has_recent_hdr, "RecipePanel: empty search with recents must show 最近查看 header at top")
	_assert(panel._list_box.get_child_count() >= 8, "RecipePanel: list must include recent buttons and default items")

	# reset() clears recents
	panel.reset()
	_assert(panel.get_recent_object_ids().is_empty(), "RecipePanel: reset() must clear _recent_oids")
	panel.queue_free()


func _test_keybinds_modal_and_hud_corners() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_logged_in(42)

	# Verify KeybindsModal synced content
	var all_text: String = ""
	for grp: Dictionary in KeybindsModal.SHORTCUT_GROUPS:
		var items_v: Variant = grp.get("items", [])
		if items_v is Array:
			var items: Array = items_v
			for pair_v: Variant in items:
				if pair_v is Array:
					var pair: Array = pair_v
					for s: Variant in pair:
						all_text += " " + str(s)
	for expected: String in ["/name", "CURSE YOU", "Shift+T", "手持槽", "衣物槽", "+N", "罗盘", "模拟右键", "重玩"]:
		_assert(all_text.contains(expected), "KeybindsModal: missing synced entry '%s'" % expected)

	# Check k_lbl autowrap_mode in rendered cards
	var checked_k: int = 0
	for card_n: Node in hud.keybinds_modal._content_box.get_children():
		if card_n is PanelContainer and card_n.get_child_count() > 0:
			var cv: Node = card_n.get_child(0)
			for row_n: Node in cv.get_children():
				if row_n is HBoxContainer and row_n.get_child_count() >= 2:
					var k_n: Node = row_n.get_child(0)
					if k_n is Label:
						var k_lbl: Label = k_n
						_assert(k_lbl.autowrap_mode == TextServer.AUTOWRAP_WORD_SMART, "KeybindsModal: k_lbl must enable AUTOWRAP_WORD_SMART")
						checked_k += 1
	_assert(checked_k >= 20, "KeybindsModal: expected >= 20 shortcut rows, got %d" % checked_k)

	# Multi-resolution viewport adaptation via HudPanel -> HudCorners
	hud.adapt_layout_to_viewport(Vector2(1280.0, 720.0))
	var bc_w_1280: float = hud._bc_v.offset_right - hud._bc_v.offset_left
	_assert(absf(bc_w_1280 - 540.0) <= 1.0, "HudCorners: _bc_v width at 1280x720 must be 540px, got %.1f" % bc_w_1280)

	hud.adapt_layout_to_viewport(Vector2(560.0, 400.0))
	var kb_w: float = hud.keybinds_modal.offset_right - hud.keybinds_modal.offset_left
	var kb_h: float = hud.keybinds_modal.offset_bottom - hud.keybinds_modal.offset_top
	var dm_w: float = hud.death_modal.offset_right - hud.death_modal.offset_left
	var hint_w: float = hud._hint_panel.offset_right - hud._hint_panel.offset_left
	_assert(kb_w <= 560.0 and kb_h <= 400.0, "KeybindsModal: adapt_to_viewport must fit inside 560x400")
	_assert(dm_w <= 560.0, "DeathModal: adapt_to_viewport must fit inside 560x400")
	_assert(hint_w <= 520.0 and hint_w <= 560.0, "HudCorners: _hint_panel width must fit inside viewport")

	# Tooltip card visibility behavior (set_hover_info and direct _tooltip_lbl mutation)
	_assert(hud._tooltip_panel != null and not hud._tooltip_panel.visible, "HudCorners: _tooltip_panel must start hidden")
	hud.set_hover_info("Wild Gooseberry")
	_assert(hud._tooltip_panel.visible and hud._tooltip_lbl.visible, "HudCorners: _tooltip_panel must show when tooltip non-empty")
	hud.set_hover_info("")
	_assert(not hud._tooltip_panel.visible and not hud._tooltip_lbl.visible, "HudCorners: _tooltip_panel must hide when tooltip cleared")
	hud._tooltip_lbl.text = "Direct Label Write"
	hud._tooltip_lbl.visible = true
	_assert(hud._tooltip_panel.visible, "HudCorners: direct _tooltip_lbl.visible=true with text must show _tooltip_panel")
	hud._tooltip_lbl.visible = false
	_assert(not hud._tooltip_panel.visible, "HudCorners: direct _tooltip_lbl.visible=false must hide _tooltip_panel")
	hud.queue_free()


func _test_chat_panel_slash_hints_and_tab() -> void:
	var chat: ChatPanel = ChatPanel.new()
	root.add_child(chat)
	chat.set_panel_visible(true)

	_assert(ChatPanel.SLASH_HINTS.size() >= 28, "ChatPanel: SLASH_HINTS must cover >= 28 commands")
	_assert(chat._cmd_hint_lbl != null and not chat._cmd_hint_lbl.visible, "ChatPanel: _cmd_hint_lbl must be hidden by default")
	_assert(chat._cmd_hint_lbl.clip_text, "ChatPanel: _cmd_hint_lbl must set clip_text=true")

	# Prefix match with half-width '/'
	chat._input.text = "/h"
	chat._input.text_changed.emit("/h")
	_assert(chat._cmd_hint_lbl.visible and chat._cmd_hint_lbl.text.contains("/help"), "ChatPanel: '/h' must show /help hint")
	_assert(chat._cmd_hint_lbl.text.count(" | ") <= 3, "ChatPanel: hint bar must show at most 4 candidates")

	# Full-width '／' support
	chat._input.text = "／ban"
	chat._input.text_changed.emit("／ban")
	_assert(chat._cmd_hint_lbl.visible and chat._cmd_hint_lbl.text.contains("/bandage"), "ChatPanel: full-width '／ban' must match /bandage")

	# KEY_TAB autocompletion
	var tab_ev: InputEventKey = InputEventKey.new()
	tab_ev.pressed = true
	tab_ev.keycode = KEY_TAB
	chat._on_input_gui_input(tab_ev)
	_assert(chat._input.text.begins_with("/bandage"), "ChatPanel: KEY_TAB must autocomplete to /bandage, got: " + chat._input.text)

	# Submit hides hint
	chat._on_text_submitted(chat._input.text)
	_assert(not chat._cmd_hint_lbl.visible, "ChatPanel: submit must hide _cmd_hint_lbl")

	# Closing & reset hide hint
	chat._input.text = "/f"
	chat._input.text_changed.emit("/f")
	_assert(chat._cmd_hint_lbl.visible, "ChatPanel: '/f' must show hints")
	chat.set_panel_visible(false)
	_assert(not chat._cmd_hint_lbl.visible, "ChatPanel: closing panel must hide _cmd_hint_lbl")
	chat.set_panel_visible(true)
	chat._input.text = "/k"
	chat._input.text_changed.emit("/k")
	chat.reset()
	_assert(not chat._cmd_hint_lbl.visible, "ChatPanel: reset() must hide _cmd_hint_lbl")
	chat.queue_free()


func _test_equipment_held_tooltip_and_hud_stats() -> void:
	var loader: AssetBundleLoader = _make_mock_loader()
	var hud: HudPanel = HudPanel.new()
	hud.asset_loader = loader
	root.add_child(hud)
	hud.set_welcome({"player_entity_id": 77, "role": "player", "name": "Tester"})

	# Held food tooltip
	hud.set_local_entity_info({"held_object_id": 40, "name": "Tester"})
	var food_tip: String = hud.equipment_bar._held_panel.tooltip_text
	_assert(food_tip.contains("饱食 +12 ([F]食用)") and food_tip.contains("[点击查配方]"), "EquipmentBar: food held tooltip mismatch: " + food_tip)

	# Held container tooltip
	hud.set_local_entity_info({"held_object_id": 20, "name": "Tester"})
	var cont_tip: String = hud.equipment_bar._held_panel.tooltip_text
	_assert(cont_tip.contains("容量 3") and cont_tip.contains("[点击查配方]"), "EquipmentBar: container held tooltip mismatch: " + cont_tip)

	# Craving highlight when held_object_id == craving_id
	hud.set_local_entity_info({"held_object_id": 40, "name": "Tester"})
	hud.update_stats({"age": 20.0, "food": 10, "max_food": 20, "temperature": 0.5, "yum_bonus": 5, "yum_chain": 2, "craving_id": 40})
	_assert(hud._craving_lbl.text.contains("[已手持·按F]"), "HudStatsBinder: held craving must show [已手持·按F], got: " + hud._craving_lbl.text)
	_assert(hud._craving_lbl.get_theme_color("font_color") == UiTheme.COLOR_MINT, "HudStatsBinder: held craving must use COLOR_MINT")
	_assert(hud._craving_lbl.tooltip_text.contains("Baked Pie") and hud._food_lbl.tooltip_text.contains("10/20"), "HudStatsBinder: craving & food tooltips must be populated")

	# Non-held craving reverts to gold
	hud.update_stats({"age": 20.0, "food": 10, "max_food": 20, "temperature": 0.5, "craving_id": 10})
	_assert(not hud._craving_lbl.text.contains("[已手持·按F]"), "HudStatsBinder: non-held craving must not show [已手持·按F]")
	_assert(hud._craving_lbl.get_theme_color("font_color") == UiTheme.COLOR_GOLD, "HudStatsBinder: non-held craving must use COLOR_GOLD")

	# Full condition text + hover tooltip (protects against corner card clipping)
	hud.update_stats({"age": 20.0, "food": 10, "max_food": 20, "temperature": 0.5, "bleeding": true, "fever": true, "dying": false})
	_assert(hud._curse_lbl.clip_text, "HudStatsBinder: _curse_lbl must stay clipped to preserve corner card width")
	_assert(hud._curse_lbl.text.contains("流血中") and hud._curse_lbl.text.contains("/bandage") and hud._curse_lbl.text.contains("黄热病"), "HudStatsBinder: condition text mismatch: " + hud._curse_lbl.text)
	_assert(hud._curse_lbl.tooltip_text.contains("/bandage") and hud._curse_lbl.tooltip_text.contains("黄热病"), "HudStatsBinder: full treatment guidance must be in _curse_lbl.tooltip_text")

	hud.update_stats({"age": 20.0, "food": 10, "max_food": 20, "temperature": 0.5, "bleeding": false, "fever": false, "dying": false})
	_assert(hud._curse_lbl.text == "状态: 正常" and hud._curse_lbl.tooltip_text == "", "HudStatsBinder: normal condition must clear _curse_lbl.tooltip_text")
	hud.queue_free()


func _test_status_vignette_and_survival_alerts() -> void:
	var vig: StatusVignette = StatusVignette.new()
	root.add_child(vig)

	# Backward compatibility (4 args)
	vig.update_state(0.5, false, false, false)
	_assert(not vig.is_crisis_active() and vig.get_crisis_kind() == "normal", "StatusVignette: normal 4-arg state must not be active")

	# Hungry pulse (food 1-3, not dying)
	vig.update_state(0.5, false, false, false, true)
	_assert(vig.is_crisis_active() and vig.get_crisis_kind() == "hungry", "StatusVignette: is_hungry must activate hungry crisis")
	_assert(vig._is_pulsing_active(), "StatusVignette: is_hungry (not dying) must enable pulsing")
	_assert(vig.get_active_crises().has("hungry"), "StatusVignette: active crises must include hungry")

	# Dying suppresses hungry entry
	vig.update_state(0.5, true, false, false, true)
	_assert(vig.get_crisis_kind() == "dying" and not vig.get_active_crises().has("hungry"), "StatusVignette: dying must take over from hungry")

	# Extreme temp pulse (< 0.12 or > 0.88) vs moderate cold/hot
	vig.update_state(0.20, false, false, false, false)
	_assert(vig.get_crisis_kind() == "cold" and not vig._is_pulsing_active(), "StatusVignette: moderate cold (0.20) must not pulse")
	vig.update_state(0.10, false, false, false, false)
	_assert(vig.get_crisis_kind() == "cold" and vig._is_pulsing_active(), "StatusVignette: extreme cold (< 0.12) must pulse")
	vig.update_state(0.90, false, false, false, false)
	_assert(vig.get_crisis_kind() == "hot" and vig._is_pulsing_active(), "StatusVignette: extreme hot (> 0.88) must pulse")
	vig.queue_free()

	# SurvivalAlertController hungry rising-edge + dual-tone WAV
	var alerts: SurvivalAlertController = SurvivalAlertController.new()
	var am: AudioManager = AudioManager.new()
	root.add_child(am)
	var k1: String = alerts.check_and_trigger(am, false, false, false, 1000, true)
	_assert(k1 == "hungry" and alerts.last_triggered_kind == "hungry", "SurvivalAlertController: hungry rising edge must trigger 'hungry'")
	var k2: String = alerts.check_and_trigger(am, false, false, false, 1500, true)
	_assert(k2 == "", "SurvivalAlertController: steady hungry must not re-trigger")
	var k3: String = alerts.check_and_trigger(am, false, false, false, 2000, false)
	_assert(k3 == "", "SurvivalAlertController: clearing hungry must not trigger")
	var k4: String = alerts.check_and_trigger(am, false, false, false, 5000, true)
	_assert(k4 == "hungry", "SurvivalAlertController: second rising edge after throttle must trigger 'hungry'")
	var wav: AudioStreamWAV = alerts._get_or_build_tone("hungry")
	_assert(wav != null and wav.data.size() > 10000, "SurvivalAlertController: hungry dual-tone WAV must contain audio PCM data")

	# HudStatsBinder integration: food in 1..3 sets is_hungry on StatusVignette
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_logged_in(88)
	hud.update_stats({"age": 25.0, "food": 2, "max_food": 20, "temperature": 0.5, "dying": false})
	_assert(hud.status_vignette.get_crisis_kind() == "hungry", "HudStatsBinder: food=2 must pass is_hungry=true to StatusVignette")
	hud.update_stats({"age": 25.0, "food": 6, "max_food": 20, "temperature": 0.5, "dying": false})
	_assert(hud.status_vignette.get_crisis_kind() == "normal", "HudStatsBinder: food=6 must clear is_hungry on StatusVignette")
	hud.queue_free()
	am.queue_free()


func _test_death_modal_epitaph_copy_and_adapt() -> void:
	var dm: DeathModal = DeathModal.new()
	root.add_child(dm)

	# old_age epitaph & mint color
	dm.show_death({"character_name": "Elder", "age_years": 60, "death_reason": "old_age", "yum_bonus": 18, "active_bond_count": 3})
	_assert(dm._subtitle_lbl.get_theme_color("font_color") == UiTheme.COLOR_MINT, "DeathModal: old_age subtitle must use COLOR_MINT")
	_assert(dm._subtitle_lbl.text.contains("圆满"), "DeathModal: old_age must show warm epitaph subtitle")
	_assert(dm._tip_lbl.visible and dm._tip_lbl.text != "", "DeathModal: tip label must be populated")

	# Copy button
	_assert(dm._copy_btn != null and dm._copy_btn.text == "复制纪念卡", "DeathModal: copy button must start with 复制纪念卡")
	dm._on_copy_pressed()
	_assert(dm._copy_btn.text == "已复制 ✓", "DeathModal: pressing copy button must switch text to 已复制 ✓")

	# Another death reason resets copy button and shows survival tip
	dm.show_death({"character_name": "Scout", "age_years": 19, "death_reason": "starvation", "yum_bonus": 1, "active_bond_count": 0})
	_assert(dm._copy_btn.text == "复制纪念卡", "DeathModal: show_death must reset copy button text")
	_assert(dm._tip_lbl.text.contains("复盘提示"), "DeathModal: starvation must show survival review tip")

	# Small viewport adaptation
	dm.adapt_to_viewport(Vector2(480.0, 360.0))
	var w: float = dm.offset_right - dm.offset_left
	var h: float = dm.offset_bottom - dm.offset_top
	_assert(w <= 480.0 and h <= 360.0, "DeathModal: adapt_to_viewport must constrain inside 480x360, got %.1fx%.1f" % [w, h])

	# Reset restores defaults
	dm._on_copy_pressed()
	dm.reset()
	_assert(dm._copy_btn.text == "复制纪念卡" and not dm._tip_lbl.visible, "DeathModal: reset() must reset copy button and hide tip")
	dm.queue_free()
