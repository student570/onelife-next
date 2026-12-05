extends SceneTree
## Wave 4 regression test suite covering 4 client fixes:
## 1. Movement prediction rollback checks all 17 mutable EntityDelta fields.
## 2. Held baby name lookup from WorldView synced entities with fallback.
## 3. Unexpected disconnect preserves "disconnected" net indicator after panel reset.
## 4. EquipmentBar signature & tooltips include held/mounted 2nd-level nested items.

var _failed: bool = false
var _done: bool = false


func _init() -> void:
	OS.set_environment("ONELIFE_ASSETS_DIR", "none")


func _process(_delta: float) -> bool:
	if _done:
		return false
	_done = true
	call_deferred("_run_all_tests")
	return false


func _run_all_tests() -> void:
	_test_fix1_prediction_reject_checks_all_mutable_fields()
	_test_fix2_held_baby_name_from_world_view_and_fallback()
	_test_fix3_unexpected_disconnect_keeps_disconnected_net_status()
	_test_fix4_equipment_bar_nested_sub_items_sig_and_tooltips()
	if _failed:
		quit(1)
		return
	print("WAVE4_CLIENT_FIXES_OK")
	quit(0)


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _make_base_entity(eid: int, x: int, y: int) -> Dictionary:
	return {
		"entity_id": eid,
		"x": x,
		"y": y,
		"held_object_id": 100,
		"mounted_object_id": 200,
		"emote": "",
		"clothing_ids": [0, 0, 0, 0, 0, 0],
		"clothing_contained": [[], [], [], [], [], []],
		"held_contained_ids": [101],
		"held_contained_sub_ids": [[102]],
		"mounted_contained_ids": [201],
		"mounted_contained_sub_ids": [[202]],
		"held_player_id": 0,
		"carried_by_entity_id": 0,
		"leader_entity_id": 0,
		"bleeding": false,
		"fever": false,
		"cursed": false,
		"name": "Eve",
		"age": 20.0,
	}


func _test_fix1_prediction_reject_checks_all_mutable_fields() -> void:
	var main: OneLifeMain = OneLifeMain.new()
	root.add_child(main)
	MainNetHandlers.on_welcome_received(main, {"player_entity_id": 101, "birth_x": 5, "birth_y": 5})

	var base_ed: Dictionary = _make_base_entity(101, 5, 5)
	MainNetHandlers.on_entity_delta(main, {"entities": [base_ed.duplicate(true)]})

	var mutations: Array[Dictionary] = [
		{"field": "mounted_contained_ids", "val": [201, 205]},
		{"field": "mounted_contained_sub_ids", "val": [[202, 203]]},
		{"field": "held_contained_sub_ids", "val": [[102, 103]]},
		{"field": "clothing_contained", "val": [[], [], [], [], [], [301]]},
		{"field": "held_player_id", "val": 202},
		{"field": "carried_by_entity_id", "val": 303},
		{"field": "leader_entity_id", "val": 404},
		{"field": "bleeding", "val": true},
		{"field": "fever", "val": true},
		{"field": "cursed", "val": true},
		{"field": "name", "val": "EveRenamed"},
		{"field": "age", "val": 21.0},
	]

	var current_ed: Dictionary = base_ed.duplicate(true)
	for mut: Dictionary in mutations:
		var field_name: String = str(mut.get("field", ""))
		main._in_flight_steps = [Vector2i(6, 5)]
		main._predicted_tile = Vector2i(6, 5)
		main._has_predicted_tile = true
		main._click_path_queue = [Vector2i(7, 5), Vector2i(8, 5)]

		current_ed[field_name] = mut.get("val")
		MainNetHandlers.on_entity_delta(main, {"entities": [current_ed.duplicate(true)]})

		_assert(
			main._in_flight_steps.size() == 1,
			"Fix 1 (%s): non-pos delta must NOT trigger pushback clearing _in_flight_steps" % field_name
		)
		_assert(
			main._predicted_tile == Vector2i(6, 5),
			"Fix 1 (%s): _predicted_tile must remain (6,5)" % field_name
		)
		_assert(
			main._click_path_queue.size() == 2,
			"Fix 1 (%s): _click_path_queue must NOT be cleared" % field_name
		)

	# Control case: identical non-pos state with unchanged auth tile MUST trigger pushback.
	main._in_flight_steps = [Vector2i(6, 5)]
	main._predicted_tile = Vector2i(6, 5)
	main._has_predicted_tile = true
	main._click_path_queue = [Vector2i(7, 5)]
	MainNetHandlers.on_entity_delta(main, {"entities": [current_ed.duplicate(true)]})
	_assert(main._in_flight_steps.is_empty(), "Fix 1 control: true move reject must clear _in_flight_steps")
	_assert(main._predicted_tile == Vector2i(5, 5), "Fix 1 control: true move reject must snap _predicted_tile back")
	_assert(main._click_path_queue.is_empty(), "Fix 1 control: true move reject must clear _click_path_queue")

	main.free()


func _test_fix2_held_baby_name_from_world_view_and_fallback() -> void:
	var main: OneLifeMain = OneLifeMain.new()
	root.add_child(main)
	MainNetHandlers.on_welcome_received(main, {"player_entity_id": 101, "birth_x": 0, "birth_y": 0})

	# Case A: Baby entity synced in WorldView has name, carrier delta has NO held_player_name.
	MainNetHandlers.on_entity_delta(main, {
		"entities": [
			{"entity_id": 202, "x": 0, "y": 0, "name": "小宝", "age": 0.5, "carried_by_entity_id": 101},
			{"entity_id": 101, "x": 0, "y": 0, "name": "Mom", "age": 22.0, "held_object_id": 0, "held_player_id": 202},
		],
	})
	_assert(main.hud._held_lbl.text == "手持: 婴儿 小宝 (#202)", "Fix 2a: HUD held label resolves baby name from WorldView, got: " + main.hud._held_lbl.text)
	_assert(main.hud.equipment_bar._held_name_lbl.text == "婴儿 小宝", "Fix 2a: EquipmentBar held label resolves baby name, got: " + main.hud.equipment_bar._held_name_lbl.text)
	_assert(main.hud.equipment_bar._held_panel.tooltip_text == "怀抱: 婴儿 小宝", "Fix 2a: EquipmentBar tooltip resolves baby name")

	# Case B: Baby gets renamed in a delta containing only the baby entity.
	var rebuilds_before: int = main.hud.equipment_bar.rebuild_count
	MainNetHandlers.on_entity_delta(main, {
		"entities": [
			{"entity_id": 202, "x": 0, "y": 0, "name": "安安", "age": 0.6, "carried_by_entity_id": 101},
		],
	})
	_assert(main.hud._held_lbl.text == "手持: 婴儿 安安 (#202)", "Fix 2b: HUD updates when held baby is renamed, got: " + main.hud._held_lbl.text)
	_assert(main.hud.equipment_bar._held_name_lbl.text == "婴儿 安安", "Fix 2b: EquipmentBar updates when held baby is renamed")
	_assert(main.hud.equipment_bar.rebuild_count > rebuilds_before, "Fix 2b: EquipmentBar signature changes on baby rename")

	# Case C: Unnamed baby in WorldView falls back to "婴儿 #<id>".
	MainNetHandlers.on_entity_delta(main, {
		"entities": [
			{"entity_id": 203, "x": 0, "y": 0, "name": "", "age": 0.1, "carried_by_entity_id": 101},
			{"entity_id": 101, "x": 0, "y": 0, "name": "Mom", "age": 22.1, "held_object_id": 0, "held_player_id": 203},
		],
	})
	_assert(main.hud._held_lbl.text == "手持: 婴儿 #203", "Fix 2c: unnamed baby falls back to ID in HUD")
	_assert(main.hud.equipment_bar._held_name_lbl.text == "婴儿 #203", "Fix 2c: unnamed baby falls back to ID in EquipmentBar")

	# Case D: Legacy fallback when held_player_name is provided directly without WorldView entity.
	main.hud.set_local_entity_info({"name": "Mom", "held_object_id": 0, "held_player_id": 305, "held_player_name": "Mia"})
	_assert(main.hud._held_lbl.text == "手持: 婴儿 Mia (#305)", "Fix 2d: legacy held_player_name fallback preserved in HUD")
	_assert(main.hud.equipment_bar._held_name_lbl.text == "婴儿 Mia", "Fix 2d: legacy held_player_name fallback preserved in EquipmentBar")

	main.free()


func _test_fix3_unexpected_disconnect_keeps_disconnected_net_status() -> void:
	var main: OneLifeMain = OneLifeMain.new()
	root.add_child(main)
	main._last_login_url = "ws://127.0.0.1:9000"
	main._last_login_identifier = "tester"
	main._last_login_key = "secret"

	MainNetHandlers.on_welcome_received(main, {"player_entity_id": 101, "birth_x": 0, "birth_y": 0})
	_assert(main.hud._net_status == "ready", "Fix 3 setup: welcome sets ready")
	_assert(main.hud._net_dot.color == UiTheme.COLOR_MINT, "Fix 3 setup: ready dot is green")

	# Unexpected disconnect while in-game opens reconnect modal and calls reset_session_panels().
	MainNetHandlers.on_disconnected(main, "1006:abnormal_closure")
	_assert(main.hud.reconnect_modal.is_modal_open(), "Fix 3: unexpected disconnect opens reconnect modal")
	_assert(main.hud._net_status == "disconnected", "Fix 3: net status must stay disconnected, got: " + main.hud._net_status)
	_assert(main.hud._net_dot.color == UiTheme.COLOR_CRIMSON, "Fix 3: net dot must stay crimson after unexpected disconnect")
	_assert(main.hud._net_dot.tooltip_text == "网络状态: disconnected", "Fix 3: net dot tooltip must reflect disconnected")

	# Re-auth and re-welcome restore healthy status transitions.
	MainNetHandlers.on_auth_received(main, {"ok": true, "soul_id": "S-1"})
	_assert(main.hud._net_status == "authed", "Fix 3: re-auth sets authed")
	MainNetHandlers.on_welcome_received(main, {"player_entity_id": 102, "birth_x": 1, "birth_y": 1})
	_assert(main.hud._net_status == "ready" and main.hud._net_dot.color == UiTheme.COLOR_MINT, "Fix 3: re-welcome restores ready green dot")

	# Direct reset_session_panels() still preserves existing contract ("WS-OK").
	main.hud.reset_session_panels()
	_assert(main.hud._net_status == "WS-OK", "Fix 3 compat: direct reset_session_panels keeps WS-OK")

	main.free()


func _test_fix4_equipment_bar_nested_sub_items_sig_and_tooltips() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	loader.i18n_objects_chinese = {
		100: "篮子",
		101: "木碗",
		102: "浆果",
		103: "蘑菇",
		200: "马车",
		201: "木箱",
		202: "小麦",
		203: "胡萝卜",
	}

	var bar: EquipmentBar = EquipmentBar.new()
	bar.asset_loader = loader
	root.add_child(bar)

	var ed: Dictionary = {
		"held_object_id": 100,
		"held_contained_ids": [101],
		"held_contained_sub_ids": [[102]],
		"mounted_object_id": 200,
		"mounted_contained_ids": [201],
		"mounted_contained_sub_ids": [[202]],
	}
	bar.update_from_entity(ed)
	var rebuilds_initial: int = bar.rebuild_count
	_assert(bar._contained_box.get_child_count() == 1, "Fix 4a: 1 held sub-slot rendered")
	var held_slot0: Control = bar._contained_box.get_child(0) as Control
	_assert(held_slot0 != null and held_slot0.tooltip_text.contains("木碗") and held_slot0.tooltip_text.contains("浆果"), "Fix 4a: held sub-slot tooltip includes 2nd-level item name, got: " + (held_slot0.tooltip_text if held_slot0 != null else ""))

	_assert(bar._mount_contained_box.get_child_count() == 1, "Fix 4b: 1 mount sub-slot rendered")
	var mount_slot0: Control = bar._mount_contained_box.get_child(0) as Control
	_assert(mount_slot0 != null and mount_slot0.tooltip_text.contains("木箱") and mount_slot0.tooltip_text.contains("小麦"), "Fix 4b: mount sub-slot tooltip includes 2nd-level item name, got: " + (mount_slot0.tooltip_text if mount_slot0 != null else ""))
	_assert(bar._mount_panel.tooltip_text.contains("小麦"), "Fix 4b: mount panel tooltip includes 2nd-level item name, got: " + bar._mount_panel.tooltip_text)

	# Mutate ONLY held_contained_sub_ids -> signature must change & trigger rebuild.
	var ed_held_mut: Dictionary = ed.duplicate(true)
	ed_held_mut["held_contained_sub_ids"] = [[102, 103]]
	bar.update_from_entity(ed_held_mut)
	_assert(bar.rebuild_count == rebuilds_initial + 1, "Fix 4c: held_contained_sub_ids change must invalidate signature")
	var held_slot0_after: Control = bar._contained_box.get_child(0) as Control
	_assert(held_slot0_after != null and held_slot0_after.tooltip_text.contains("浆果") and held_slot0_after.tooltip_text.contains("蘑菇"), "Fix 4c: updated held sub-slot tooltip contains both nested items, got: " + (held_slot0_after.tooltip_text if held_slot0_after != null else ""))

	# Mutate ONLY mounted_contained_sub_ids -> signature must change & trigger rebuild.
	var ed_mount_mut: Dictionary = ed_held_mut.duplicate(true)
	ed_mount_mut["mounted_contained_sub_ids"] = [[202, 203]]
	bar.update_from_entity(ed_mount_mut)
	_assert(bar.rebuild_count == rebuilds_initial + 2, "Fix 4d: mounted_contained_sub_ids change must invalidate signature")
	var mount_slot0_after: Control = bar._mount_contained_box.get_child(0) as Control
	_assert(mount_slot0_after != null and mount_slot0_after.tooltip_text.contains("小麦") and mount_slot0_after.tooltip_text.contains("胡萝卜"), "Fix 4d: updated mount sub-slot tooltip contains both nested items, got: " + (mount_slot0_after.tooltip_text if mount_slot0_after != null else ""))
	_assert(bar._mount_panel.tooltip_text.contains("胡萝卜"), "Fix 4d: updated mount panel tooltip contains new nested item")

	bar.free()
