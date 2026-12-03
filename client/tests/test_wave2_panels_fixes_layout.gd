extends SceneTree
## Wave 2 regression test suite for multi-resolution HUD layout and social invite banner auto-close.

var _failed: bool = false
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return false
	_done = true
	call_deferred("_run_all_tests")
	return false


func _run_all_tests() -> void:
	await _test_wave2_multires_layout_and_social_banner()
	if _failed:
		quit(1)
		return
	print("WAVE2_PANELS_FIXES_LAYOUT_OK")
	quit(0)


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _wait_layout_frames() -> void:
	await process_frame
	await process_frame


func _test_wave2_multires_layout_and_social_banner() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud.set_logged_in(101)
	hud.set_welcome({"player_entity_id": 101, "role": "player", "name": "TestLongPlayerName"})

	# Populate long strings & full equipment load to stress-test layout bounds
	hud._tooltip_lbl.text = "野生浆果灌木丛（成熟可采摘，附带超长悬停说明文字用于测试裁剪与防重叠行为）"
	hud._tooltip_lbl.visible = true
	hud._last_ate_lbl.text = "上次进食: 烤火鸡大餐 (+12 饱食 / +3 美食加成 / 渴望满足，超长测试文本)"
	hud._last_ate_lbl.visible = true
	hud._hint_panel.visible = true
	hud.compass_widget.set_player_tile(Vector2i(-1234, -5678))
	hud.compass_widget.set_home(true, 9999, -9999)
	hud.social_panel.show_invite({"from_entity_id": 201, "from_label": "Alice", "bond_type": "lover", "expires_in_sec": 30.0})

	var ten_items: Array[int] = [501, 502, 503, 504, 505, 506, 507, 508, 509, 510]
	var full_equip: Dictionary = {
		"held_object_id": 500,
		"held_contained_ids": ten_items,
		"clothing_ids": [501, 502, 503, 504, 505, 506],
		"clothing_contained": [[], [], [], [], [], [507, 508, 509, 510]],
		"mounted_object_id": 511,
		"mounted_contained_ids": ten_items,
	}
	hud.equipment_bar.update_from_entity(full_equip)

	# --- Fix 1: UpdateModal full-rect & centered panel across resolutions ---
	hud.update_modal.show_update_plan({
		"current_version": "0.4.0",
		"latest_version": "0.5.0",
		"forced": false,
		"delta_file_count": 2,
		"skipped_file_count": 10,
		"total_download_bytes": 4096,
		"delta_files": [],
		"changelog": ["Layout fix"],
	})

	var prev_scale_mode: Window.ContentScaleMode = root.content_scale_mode
	root.content_scale_mode = Window.CONTENT_SCALE_MODE_DISABLED
	for vp_i: Vector2i in [Vector2i(1280, 720), Vector2i(1024, 600), Vector2i(1920, 1080)]:
		root.size = vp_i
		var vp: Vector2 = Vector2(float(vp_i.x), float(vp_i.y))
		hud.adapt_layout_to_viewport(vp)
		await _wait_layout_frames()

		var r_um: Rect2 = hud.update_modal.get_global_rect()
		var r_um_panel: Rect2 = hud.update_modal._panel.get_global_rect()
		var um_center_dx: float = absf((r_um_panel.position.x + r_um_panel.size.x * 0.5) - vp.x * 0.5)
		var um_center_dy: float = absf((r_um_panel.position.y + r_um_panel.size.y * 0.5) - vp.y * 0.5)
		_assert(
			absf(r_um.size.x - vp.x) <= 1.0 and absf(r_um.size.y - vp.y) <= 1.0,
			"Fix 1: UpdateModal root must cover full viewport at %s, got %s" % [str(vp_i), str(r_um)]
		)
		_assert(
			um_center_dx <= 2.0 and um_center_dy <= 2.0,
			"Fix 1: UpdateModal._panel must be centered at %s, got %s" % [str(vp_i), str(r_um_panel)]
		)

		var r_tl: Rect2 = hud._hud_corners[0].get_global_rect()
		var r_bl: Rect2 = hud._hud_corners[1].get_global_rect()
		var r_br: Rect2 = hud._hud_corners[2].get_global_rect()
		var r_eq: Rect2 = hud.equipment_bar.get_global_rect()
		var r_bc: Rect2 = hud._bc_v.get_global_rect()
		var r_cw: Rect2 = hud.compass_widget.get_global_rect()
		var r_hint: Rect2 = hud._hint_panel.get_global_rect()
		var r_inv: Rect2 = hud.social_panel._invite_banner.get_global_rect()
		var r_chat: Rect2 = hud.chat_panel.get_global_rect()

		print(
			"RECT_AUDIT %dx%d | UM=%s UM_P=%s | TL=%s HINT=%s INV=%s | BL=%s BR=%s | EQ=%s | BC=%s | CW=%s"
			% [vp_i.x, vp_i.y, str(r_um), str(r_um_panel), str(r_tl), str(r_hint), str(r_inv), str(r_bl), str(r_br), str(r_eq), str(r_bc), str(r_cw)]
		)

		# --- Fix 2: EquipmentBar zero overlap with BL, BR, CompassWidget ---
		_assert(not r_eq.intersects(r_bl), "Fix 2: EquipmentBar %s must not overlap BottomLeft %s at %s" % [str(r_eq), str(r_bl), str(vp_i)])
		_assert(not r_eq.intersects(r_br), "Fix 2: EquipmentBar %s must not overlap BottomRight %s at %s" % [str(r_eq), str(r_br), str(vp_i)])
		_assert(not r_eq.intersects(r_cw), "Fix 2: EquipmentBar %s must not overlap CompassWidget %s at %s" % [str(r_eq), str(r_cw), str(vp_i)])
		_assert(r_eq.position.x >= 0.0 and r_eq.end.x <= vp.x, "Fix 2: EquipmentBar %s must stay within viewport width at %s" % [str(r_eq), str(vp_i)])
		if vp_i.x == 1280:
			_assert(
				r_eq.position.x >= 344.0 and r_eq.end.x <= 964.0 and r_eq.size.x <= 620.0,
				"Fix 2: EquipmentBar at 1280x720 must stay inside [344, 964] (w<=620), got %s" % str(r_eq)
			)

		# --- Fix 3: BottomCenterStrip bounds, clip_text, grow directions, zero overlap ---
		_assert(hud._tooltip_lbl.clip_text and hud._tooltip_lbl.text_overrun_behavior == TextServer.OVERRUN_TRIM_ELLIPSIS, "Fix 3: _tooltip_lbl must enable clip_text + ellipsis")
		_assert(hud._last_ate_lbl.clip_text and hud._last_ate_lbl.text_overrun_behavior == TextServer.OVERRUN_TRIM_ELLIPSIS, "Fix 3: _last_ate_lbl must enable clip_text + ellipsis")
		_assert(hud._bc_v.grow_horizontal == Control.GROW_DIRECTION_BOTH, "Fix 3: _bc_v must set GROW_DIRECTION_BOTH")
		_assert(hud._bc_v.grow_vertical == Control.GROW_DIRECTION_BEGIN, "Fix 3: _bc_v must set GROW_DIRECTION_BEGIN")
		_assert(r_bc.end.y <= vp.y, "Fix 3: BottomCenterStrip %s must not overflow viewport bottom (%.1f) at %s" % [str(r_bc), vp.y, str(vp_i)])
		_assert(not r_bc.intersects(r_bl), "Fix 3: BottomCenterStrip %s must not overlap BottomLeft %s at %s" % [str(r_bc), str(r_bl), str(vp_i)])
		_assert(not r_bc.intersects(r_br), "Fix 3: BottomCenterStrip %s must not overlap BottomRight %s at %s" % [str(r_bc), str(r_br), str(vp_i)])
		_assert(not r_bc.intersects(r_cw), "Fix 3: BottomCenterStrip %s must not overlap CompassWidget %s at %s" % [str(r_bc), str(r_cw), str(vp_i)])
		_assert(not r_bc.intersects(r_eq), "Fix 3: BottomCenterStrip %s must not overlap EquipmentBar %s at %s" % [str(r_bc), str(r_eq), str(vp_i)])
		_assert(not r_bc.intersects(r_chat), "Fix 3: BottomCenterStrip %s must not overlap ChatPanel %s at %s" % [str(r_bc), str(r_chat), str(vp_i)])

		# --- Fix 4: TopLeftCard, HintPanel, SocialInviteBanner vertical clearance ---
		_assert(not r_tl.intersects(r_hint), "Fix 4: TopLeftCard %s must not overlap HintPanel %s at %s" % [str(r_tl), str(r_hint), str(vp_i)])
		_assert(not r_hint.intersects(r_inv), "Fix 4: HintPanel %s must not overlap SocialInviteBanner %s at %s" % [str(r_hint), str(r_inv), str(vp_i)])

		# --- Fix 5: CompassWidget right edge aligned with BottomRightCard ---
		_assert(hud.compass_widget.grow_horizontal == Control.GROW_DIRECTION_BEGIN, "Fix 5: CompassWidget must set GROW_DIRECTION_BEGIN")
		_assert(
			absf(r_cw.end.x - r_br.end.x) <= 0.5 and r_cw.end.x <= vp.x - 11.5,
			"Fix 5: CompassWidget right edge %.1f must align with BottomRightCard %.1f at %s" % [r_cw.end.x, r_br.end.x, str(vp_i)]
		)

	root.content_scale_mode = prev_scale_mode
	hud.update_modal.visible = false

	# --- Fix 6: SocialPanel auto-closes expired/offline invite banner and advances queue ---
	var sp: SocialPanel = hud.social_panel
	sp.reset()
	for stale_msg: String in ["没有有效邀约或已过期", "邀约方已离线", "当前没有待处理的邀约"]:
		sp.show_invite({"from_entity_id": 301, "from_label": "Alice", "bond_type": "lover", "expires_in_sec": 30.0})
		sp.show_invite({"from_entity_id": 302, "from_label": "Bob", "bond_type": "bro", "expires_in_sec": 30.0})
		_assert(sp.is_invite_banner_visible() and sp.get_invite_queue_size() == 1, "Fix 6 setup: active + 1 queued invite for '%s'" % stale_msg)
		sp._accept_btn.pressed.emit()
		sp.update_social({"status_message": stale_msg, "bonds": []})
		_assert(sp.is_invite_banner_visible() and sp._invite_lbl.text.contains("Bob"), "Fix 6: '%s' must advance queue to Bob, got '%s'" % [stale_msg, sp._invite_lbl.text])
		_assert(sp.get_invite_queue_size() == 0, "Fix 6: queue size must drop to 0 after advancing on '%s'" % stale_msg)
		_assert(not sp._awaiting_invite_ack and not sp._accept_btn.disabled, "Fix 6: advancing must clear ack wait on '%s'" % stale_msg)
		sp.update_social({"status_message": stale_msg, "bonds": []})
		_assert(not sp.is_invite_banner_visible(), "Fix 6: '%s' with empty queue must close banner" % stale_msg)

	hud.free()
