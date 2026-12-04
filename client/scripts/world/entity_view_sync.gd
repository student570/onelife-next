class_name EntityViewSync
extends RefCounted
## Node construction, server delta synchronization, carried pose, and clothing diff for EntityView.


static func setup_nodes(ev: EntityView) -> void:
	ev.mount_view = LayeredObjectView.new()
	ev.mount_view.name = "Mount"
	ev.mount_view.visible = false
	ev.add_child(ev.mount_view)
	for code: String in ["s2", "p"]:
		ev.clothing_views[code] = ev._make_slot_view("Cloth_" + code)
	ev.body_view = LayeredObjectView.new()
	ev.body_view.name = "Body"
	ev.add_child(ev.body_view)
	for code: String in ["b", "t", "s", "h"]:
		ev.clothing_views[code] = ev._make_slot_view("Cloth_" + code)
	ev.held_view = LayeredObjectView.new()
	ev.held_view.name = "Held"
	ev.held_view.position = EntityView.DEFAULT_HELD_OFFSET
	ev.add_child(ev.held_view)

	var world_font: Font = UiTheme.get_font()
	ev._name_label = Label.new()
	ev._name_label.position = Vector2(-80.0, -112.0)
	ev._name_label.custom_minimum_size = Vector2(160.0, 20.0)
	ev._name_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	ev._name_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	ev._name_label.z_index = 20
	ev._name_label.add_theme_font_override("font", world_font)
	ev._name_label.add_theme_font_size_override("font_size", 13)
	ev._name_label.add_theme_constant_override("outline_size", 3)
	ev._name_label.add_theme_color_override("font_outline_color", Color(0.0, 0.0, 0.0, 0.92))
	ev._name_label.visible = false
	ev.add_child(ev._name_label)

	ev._bubble_label = Label.new()
	ev._bubble_label.position = Vector2(-125.0, -148.0)
	ev._bubble_label.custom_minimum_size = Vector2(250.0, 22.0)
	ev._bubble_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	ev._bubble_label.vertical_alignment = VERTICAL_ALIGNMENT_BOTTOM
	ev._bubble_label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	ev._bubble_label.grow_vertical = Control.GROW_DIRECTION_BEGIN
	ev._bubble_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	ev._bubble_label.z_index = 21
	ev._bubble_label.add_theme_font_override("font", world_font)
	ev._bubble_label.add_theme_font_size_override("font_size", 14)
	ev._bubble_label.add_theme_constant_override("outline_size", 3)
	ev._bubble_label.add_theme_color_override("font_outline_color", Color(0.0, 0.0, 0.0, 0.92))
	ev._bubble_label.visible = false
	ev.add_child(ev._bubble_label)

	ev._leader_badge = EntityViewBadges.LeaderBadgeView.new(world_font)
	ev._leader_badge.position = Vector2(0.0, -118.0)
	ev.add_child(ev._leader_badge)

	ev._emote_badge = EntityViewBadges.EmoteBadgeView.new(world_font)
	ev._emote_badge.position = ev._emote_base_pos
	ev.add_child(ev._emote_badge)
	ev._emote_label = ev._emote_badge.label


static func notify_predicted_move(ev: EntityView, dx: int, step_interval: float) -> void:
	if ev.carried_by_id > 0:
		return
	var clamped_step: float = maxf(0.08, step_interval)
	ev._is_moving = true
	ev._move_hold_sec = maxf(0.18, clamped_step * 1.25)
	if dx != 0:
		var next_flipped: bool = dx < 0
		ev._predicted_facing_lock_sec = maxf(0.18, clamped_step * 1.2)
		if next_flipped != ev._last_flipped:
			ev._last_flipped = next_flipped
			if ev.body_view != null:
				ev.body_view.set_facing_flipped(ev._last_flipped)
			if ev.mount_view != null and ev.mount_view.visible:
				ev.mount_view.set_facing_flipped(ev._last_flipped)
				ev._cached_mounted_flipped = ev._last_flipped
			if ev.held_view != null:
				ev.held_view.set_facing_flipped(ev._last_flipped)
				ev._cached_held_flipped = ev._last_flipped
				ev._sync_held_position(ev._last_flipped)
			for code: String in EntityView.SLOT_DRAW_ORDER:
				var cview: LayeredObjectView = ev.clothing_views[code]
				if cview != null and cview.visible:
					cview.set_facing_flipped(ev._last_flipped)
			ev._cached_clothing_flipped = ev._last_flipped
			ev._sync_clothing_positions(ev._last_flipped)


static func update_from_delta(ev: EntityView, ed: Dictionary, asset_loader: AssetBundleLoader) -> void:
	var carried_by: int = HudStatsBinder.safe_int(ed, "carried_by_entity_id", 0)
	ev.carried_by_id = carried_by
	ev._cached_speed_mult = clampf(HudStatsBinder.safe_float(ed, "speed_mult", 1.0), 0.35, 3.0)
	var new_tile: Vector2 = Vector2(HudStatsBinder.safe_float(ed, "x", 0.0), HudStatsBinder.safe_float(ed, "y", 0.0))
	var moved_this_delta: bool = ev._has_target and new_tile.distance_to(ev._target_tile) > 0.01
	if carried_by > 0:
		ev._is_moving = false
		ev._move_hold_sec = 0.0
		ev._predicted_facing_lock_sec = 0.0
	elif moved_this_delta:
		var step_interval: float = EntityView.BASE_STEP_INTERVAL_SEC / maxf(0.35, ev._cached_speed_mult)
		if not ev._is_moving:
			ev._is_moving = true
			ev._move_hold_sec = maxf(0.35, step_interval * 1.6)
		elif ev._predicted_facing_lock_sec <= 0.0:
			ev._move_hold_sec = maxf(ev._move_hold_sec, maxf(0.25, step_interval * 1.35))
	ev._target_tile = new_tile
	ev._has_target = true

	var auth_flipped: bool = HudStatsBinder.safe_int(ed, "facing", 1) < 0
	if ev._predicted_facing_lock_sec > 0.0:
		if auth_flipped == ev._last_flipped:
			ev._predicted_facing_lock_sec = 0.0
	else:
		ev._last_flipped = auth_flipped
	ev.z_index = 0

	var mount_oid: int = HudStatsBinder.safe_int(ed, "mounted_object_id", 0)
	if ev.mount_view != null and (mount_oid != ev._cached_mounted_id or ev._last_flipped != ev._cached_mounted_flipped):
		var prev_mounted_id: int = ev._cached_mounted_id
		ev._cached_mounted_id = mount_oid
		ev._cached_mounted_flipped = ev._last_flipped
		ev.mount_view.visible = mount_oid > 0
		if mount_oid != prev_mounted_id:
			ev._mount_contained_oid = -1
			ev._mount_contained_cache.clear()
			ev._mount_contained_sub_cache.clear()
		if mount_oid > 0:
			ev.mount_view.set_object(mount_oid, asset_loader)
			ev.mount_view.set_facing_flipped(ev._last_flipped)
			ev._mount_offset_y = ev._compute_mount_offset_y(mount_oid, asset_loader)
		else:
			ev.mount_view.set_object(0, asset_loader)
			ev._cached_mount_oid = -1
			ev._cached_mount_type = -1
			ev._cached_mount_anim = {}
			ev._mount_offset_y = 0.0
	elif mount_oid <= 0:
		ev._mount_offset_y = 0.0
	if ev.mount_view != null:
		ev._update_mount_contained(
			mount_oid,
			ed.get("mounted_contained_ids", []) if mount_oid > 0 else [],
			asset_loader,
			ed.get("mounted_contained_sub_ids", []) if mount_oid > 0 else [],
		)

	var obj_id: int = HudStatsBinder.safe_int(ed, "object_id", 19)
	var render_age: float = HudStatsBinder.safe_float(ed, "age", 20.0)
	ev._render_age = render_age
	ev._age_scale = EntityView.compute_age_scale(render_age)
	if carried_by > 0:
		ev.body_view.position = Vector2(10.0 if not ev._last_flipped else -10.0, -14.0)
	elif mount_oid > 0:
		ev.body_view.position = Vector2(0.0, ev._mount_offset_y)
	else:
		ev.body_view.position = Vector2.ZERO
	ev.body_view.scale = Vector2(ev._age_scale, ev._age_scale)
	ev.body_view.set_facing_flipped(ev._last_flipped)
	ev.body_view.set_object(obj_id, asset_loader, false, render_age, false, false)
	if (obj_id != ev._anchor_oid or ev.body_view.rebuild_generation != ev._anchor_gen) and asset_loader != null:
		ev._rebuild_body_anchors(obj_id, asset_loader)
	ev._update_label_offsets(render_age, mount_oid > 0)

	var raw_ename: Variant = ed.get("name", "")
	var ename: String = str(raw_ename) if raw_ename != null else ""
	var is_cursed: bool = bool(ed.get("cursed", false))
	if not ev._has_cached_name or ename != ev._cached_name or is_cursed != ev._cached_cursed:
		ev._has_cached_name = true
		ev._cached_name = ename
		ev._cached_cursed = is_cursed
		if is_cursed:
			ev._name_label.text = ("[诅咒] " + ename) if ename != "" else "[诅咒]"
			ev._name_label.add_theme_color_override("font_color", Color(0.92, 0.32, 0.28, 1.0))
			ev._name_label.visible = true
		elif ename != "":
			ev._name_label.text = ename
			ev._name_label.add_theme_color_override("font_color", Color(0.945, 0.902, 0.824, 1.0))
			ev._name_label.visible = true
		else:
			ev._name_label.text = ""
			ev._name_label.visible = false

	var held_id: int = HudStatsBinder.safe_int(ed, "held_object_id", 0)
	if held_id != ev._cached_held_id or ev._last_flipped != ev._cached_held_flipped:
		ev._cached_held_id = held_id
		ev._cached_held_flipped = ev._last_flipped
		if held_id > 0:
			ev.held_view.visible = true
			ev.held_view.set_object(held_id, asset_loader, false, -1.0, false, true)
			ev._held_offset = Vector2.ZERO
			ev._has_held_offset = false
			if asset_loader != null:
				var hdef: Dictionary = asset_loader.resolve_object(held_id)
				var hox: float = HudStatsBinder.safe_float(hdef, "held_offset_x", 0.0)
				var hoy: float = HudStatsBinder.safe_float(hdef, "held_offset_y", 0.0)
				if hox != 0.0 or hoy != 0.0:
					ev._held_offset = Vector2(hox * EntityView.LAYER_SCALE, -hoy * EntityView.LAYER_SCALE)
					ev._has_held_offset = true
		else:
			ev.held_view.visible = false
			ev.held_view.set_object(0, asset_loader)
			ev._cached_held_oid = -1
			ev._cached_held_anim = {}
			ev._held_offset = Vector2.ZERO
			ev._has_held_offset = false
	ev.held_view.set_facing_flipped(ev._last_flipped)
	ev._sync_held_position(ev._last_flipped)
	ev._update_held_contained(
		held_id,
		ed.get("held_contained_ids", []) if held_id > 0 else [],
		asset_loader,
		ed.get("held_contained_sub_ids", []) if held_id > 0 else [],
	)

	var is_bleeding: bool = bool(ed.get("bleeding", false))
	var is_fever: bool = bool(ed.get("fever", false))
	if not ev._has_cached_bleeding or is_bleeding != ev._cached_bleeding or not ev._has_cached_fever or is_fever != ev._cached_fever:
		ev._has_cached_bleeding = true
		ev._cached_bleeding = is_bleeding
		ev._has_cached_fever = true
		ev._cached_fever = is_fever
		ev._apply_body_status_modulate()

	apply_clothing_diff(ev, ed.get("clothing_ids", []), asset_loader, ev._last_flipped)
	EntityViewEquipment.sync_clothing_contained(ev, ed.get("clothing_contained", []), asset_loader)
	ev._sync_clothing_positions(ev._last_flipped)

	var new_leader_id: int = HudStatsBinder.safe_int(ed, "leader_entity_id", 0)
	var new_is_leader: bool = bool(ed.get("is_leader", ev._is_leader))
	if not ev._has_cached_leader or new_leader_id != ev.leader_entity_id or new_is_leader != ev._is_leader:
		ev._has_cached_leader = true
		ev.leader_entity_id = new_leader_id
		ev._is_leader = new_is_leader
		ev._refresh_leader_badge()
		ev._update_label_offsets(render_age, mount_oid > 0)

	var emote_str: String = EntityView._normalize_emote_key(str(ed.get("emote", "")).strip_edges().to_lower())
	if emote_str == "":
		ev.clear_emote()
	elif emote_str != ev._last_emote or not ev.is_emote_visible():
		ev.show_emote(emote_str, 0.0)


static func sync_carried_pose(ev: EntityView, carrier: EntityView) -> void:
	if carrier == null or not is_instance_valid(carrier):
		return
	ev.position = carrier.position + Vector2(0.0, 0.5)
	ev._last_flipped = carrier._last_flipped
	ev.body_view.set_facing_flipped(ev._last_flipped)
	ev.body_view.position = carrier.get_carry_anchor_local()
	if ev.held_view != null:
		ev.held_view.set_facing_flipped(ev._last_flipped)
		ev._cached_held_flipped = ev._last_flipped
	for code: String in EntityView.SLOT_DRAW_ORDER:
		var cview: LayeredObjectView = ev.clothing_views[code]
		if cview != null and cview.visible:
			cview.set_facing_flipped(ev._last_flipped)
	ev._cached_clothing_flipped = ev._last_flipped
	ev._is_moving = false
	ev._move_hold_sec = 0.0
	ev._update_label_offsets(ev._render_age, false)
	ev._sync_clothing_positions(ev._last_flipped)
	ev._sync_held_position(ev._last_flipped)


static func apply_clothing_diff(ev: EntityView, raw_ids: Variant, asset_loader: AssetBundleLoader, flipped: bool) -> void:
	var norm: Array[int] = []
	if raw_ids is Array:
		var ids: Array = raw_ids
		if ids.size() == 6:
			for slot_i: int in range(6):
				var cid6: int = HudStatsBinder.safe_int_val(ids[slot_i], 0)
				norm.append(cid6 if cid6 > 0 else 0)
		else:
			for cid_v: Variant in ids:
				var cid: int = HudStatsBinder.safe_int_val(cid_v, 0)
				if cid > 0:
					norm.append(cid)
	var same: bool = ev._has_cached_clothing and flipped == ev._cached_clothing_flipped and norm.size() == ev._cached_clothing_ids.size()
	if same:
		for i: int in range(norm.size()):
			if norm[i] != ev._cached_clothing_ids[i]:
				same = false
				break
	if same:
		return
	ev._has_cached_clothing = true
	ev._cached_clothing_ids = norm
	ev._cached_clothing_flipped = flipped
	ev._apply_clothing(norm, asset_loader, flipped)
