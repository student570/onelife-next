class_name EntityViewEquipment
extends RefCounted
## Body anchor scanning, clothing slots, held/mount offsets, and contained-item diff helpers for EntityView.

const SLOT_DRAW_ORDER: Array[String] = ["s", "s2", "b", "t", "p", "h"]
const CLOTHING_SLOT_CODES: Array[String] = ["h", "t", "b", "s", "s2", "p"]
const LAYER_SCALE: float = 48.0 / 128.0
const DEFAULT_HELD_OFFSET: Vector2 = Vector2(10.0, -26.0)
const HELD_IN_HAND_Y_LIFT: float = -36.0 * LAYER_SCALE
const DEFAULT_MOUNT_OFFSET_Y: float = -20.0


static func compute_mount_offset_y(mount_oid: int, asset_loader: AssetBundleLoader) -> float:
	if mount_oid <= 0:
		return 0.0
	if asset_loader != null:
		var mdef: Dictionary = asset_loader.resolve_object(mount_oid)
		var ch: int = int(mdef.get("cached_height", -1))
		if ch > 0:
			return -clampf(float(ch) * LAYER_SCALE * 0.4, 14.0, 32.0)
	return DEFAULT_MOUNT_OFFSET_Y


static func get_anchor_pose(body_view: LayeredObjectView, a_idx: int) -> Dictionary:
	var live: Dictionary = body_view.get_layer_live_pose(a_idx)
	if not live.is_empty():
		return live
	var asp: Sprite2D = body_view.get_layer_sprite_by_source_index(a_idx)
	if asp != null and is_instance_valid(asp):
		return {"position": asp.position, "rotation": asp.rotation, "fade": asp.modulate.a}
	var rest: Dictionary = body_view.get_layer_rest_pose(a_idx)
	if not rest.is_empty():
		return {"position": rest.get("position", Vector2.ZERO), "rotation": float(rest.get("rotation", 0.0)), "fade": 1.0}
	return {"position": Vector2.ZERO, "rotation": 0.0, "fade": 1.0}


static func sync_held_position(ev: EntityView, flipped: bool) -> void:
	if ev.held_view == null:
		return
	var grip_lift: Vector2 = Vector2(0.0, HELD_IN_HAND_Y_LIFT) if ev._held_in_hand else Vector2.ZERO
	ev.held_view.scale = Vector2.ONE
	ev.held_view.set_facing_flipped(flipped)
	var hand_key: String = "hand_front" if ev._anchor_indices.has("hand_front") else ("hand_back" if ev._anchor_indices.has("hand_back") else "")
	if hand_key != "":
		var h_idx: int = int(ev._anchor_indices[hand_key])
		var pose: Dictionary = get_anchor_pose(ev.body_view, h_idx)
		var anchor_pos: Vector2 = pose.get("position", Vector2.ZERO)
		var anchor_rot: float = float(pose.get("rotation", 0.0))
		ev.held_view.position = anchor_pos + (ev._held_offset + grip_lift).rotated(anchor_rot)
		ev.held_view.rotation = anchor_rot
	else:
		var item_off: Vector2 = ev._held_offset if ev._has_held_offset else Vector2.ZERO
		ev.held_view.position = DEFAULT_HELD_OFFSET + item_off + grip_lift
		ev.held_view.rotation = 0.0


static func normalize_contained(
	owner_id: int,
	raw_cont: Variant,
	raw_sub: Variant,
	asset_loader: AssetBundleLoader,
) -> Dictionary:
	var norm: Array[int] = []
	var norm_sub: Array = []
	var slots: Array = []
	if owner_id > 0 and raw_cont is Array:
		if asset_loader != null:
			var odef: Dictionary = asset_loader.resolve_object(owner_id)
			var sv: Variant = odef.get("slots", [])
			if sv is Array:
				slots = sv
		var raw_arr: Array = raw_cont
		var max_c: int = mini(maxi(slots.size(), 4), 16)
		var has_any: bool = false
		for ci: int in range(mini(raw_arr.size(), max_c)):
			var coid: int = int(raw_arr[ci])
			norm.append(coid if coid > 0 else 0)
			if coid > 0:
				has_any = true
		if not has_any:
			norm.clear()
		elif raw_sub is Array:
			var raw_sub_arr: Array = raw_sub
			for sci: int in range(mini(raw_sub_arr.size(), max_c)):
				var sub_entry: Array[int] = []
				if raw_sub_arr[sci] is Array:
					var sub_src: Array = raw_sub_arr[sci]
					for sub_v: Variant in sub_src:
						var soid: int = int(sub_v)
						sub_entry.append(soid if soid > 0 else 0)
				norm_sub.append(sub_entry)
	return {"norm": norm, "norm_sub": norm_sub}


static func contained_equals(
	owner_id: int,
	cached_oid: int,
	norm: Array[int],
	cached_norm: Array[int],
	norm_sub: Array,
	cached_sub: Array,
) -> bool:
	if owner_id != cached_oid or norm.size() != cached_norm.size() or norm_sub.size() != cached_sub.size():
		return false
	for i: int in range(norm.size()):
		if norm[i] != cached_norm[i]:
			return false
	for j: int in range(norm_sub.size()):
		if norm_sub[j] != cached_sub[j]:
			return false
	return true


static func pick_first_valid_part_index(body_view: LayeredObjectView, indices: Array, layer_count: int) -> int:
	var fallback_idx: int = -1
	for idx_v: Variant in indices:
		var idx: int = int(idx_v)
		if idx < 0 or idx >= layer_count:
			continue
		if body_view.get_layer_sprite_by_source_index(idx) != null:
			return idx
		if fallback_idx < 0:
			fallback_idx = idx
	return fallback_idx


static func rebuild_body_anchors(
	body_view: LayeredObjectView,
	oid: int,
	asset_loader: AssetBundleLoader,
	anchor_indices: Dictionary,
) -> void:
	anchor_indices.clear()
	var bdef: Dictionary = asset_loader.resolve_object(oid)
	var layers_v: Variant = bdef.get("layers", [])
	if not (layers_v is Array):
		return
	var layers: Array = layers_v
	var layer_count: int = layers.size()

	var parts: Dictionary = asset_loader.get_body_part_indices(oid)
	var head_idx: int = pick_first_valid_part_index(body_view, parts.get("head_indices", []), layer_count)
	if head_idx >= 0:
		anchor_indices["h"] = head_idx
	var body_idx: int = pick_first_valid_part_index(body_view, parts.get("body_indices", []), layer_count)
	if body_idx >= 0:
		anchor_indices["t"] = body_idx
		anchor_indices["b"] = body_idx
		anchor_indices["p"] = body_idx
	var front_foot_idx: int = pick_first_valid_part_index(body_view, parts.get("front_foot_indices", []), layer_count)
	if front_foot_idx >= 0:
		anchor_indices["s"] = front_foot_idx
	var back_foot_idx: int = pick_first_valid_part_index(body_view, parts.get("back_foot_indices", []), layer_count)
	if back_foot_idx >= 0:
		anchor_indices["s2"] = back_foot_idx

	for pass_idx: int in range(4):
		var require_active: bool = pass_idx < 2
		var exact_only: bool = (pass_idx % 2) == 0
		for raw_idx: int in range(layer_count):
			if require_active and body_view.get_layer_sprite_by_source_index(raw_idx) == null:
				continue
			var l_v: Variant = layers[raw_idx]
			if not (l_v is Dictionary):
				continue
			var layer: Dictionary = l_v
			var sid: int = int(layer.get("sprite_id", 0))
			var tag: String = str(asset_loader.get_sprite_meta(sid).get("tag", "")).strip_edges().to_lower()
			if tag == "" or tag.contains("shadow"):
				continue
			if exact_only:
				if tag == "head" and not anchor_indices.has("h"):
					anchor_indices["h"] = raw_idx
				elif tag == "body" and not anchor_indices.has("t"):
					anchor_indices["t"] = raw_idx
					anchor_indices["b"] = raw_idx
					anchor_indices["p"] = raw_idx
				elif (tag == "frontfoot" or tag == "footfront" or tag == "footright") and not anchor_indices.has("s"):
					anchor_indices["s"] = raw_idx
				elif (tag == "backfoot" or tag == "footback" or tag == "footleft") and not anchor_indices.has("s2"):
					anchor_indices["s2"] = raw_idx
				elif (tag == "fronthand" or tag == "front_hand" or tag == "handfront" or tag == "handright" or tag == "hand") and not anchor_indices.has("hand_front"):
					anchor_indices["hand_front"] = raw_idx
				elif (tag == "backhand" or tag == "back_hand" or tag == "handback" or tag == "handleft") and not anchor_indices.has("hand_back"):
					anchor_indices["hand_back"] = raw_idx
			else:
				if tag.contains("head") and not anchor_indices.has("h"):
					anchor_indices["h"] = raw_idx
				elif tag.contains("body") and not anchor_indices.has("t"):
					anchor_indices["t"] = raw_idx
					anchor_indices["b"] = raw_idx
					anchor_indices["p"] = raw_idx
				elif (tag.contains("frontfoot") or tag.contains("footright") or tag.contains("legright")) and not anchor_indices.has("s"):
					anchor_indices["s"] = raw_idx
				elif (tag.contains("backfoot") or tag.contains("footleft") or tag.contains("legleft")) and not anchor_indices.has("s2"):
					anchor_indices["s2"] = raw_idx
				elif (tag.contains("fronthand") or tag.contains("handright") or tag.contains("hand")) and not tag.contains("back") and not anchor_indices.has("hand_front"):
					anchor_indices["hand_front"] = raw_idx
				elif (tag.contains("backhand") or tag.contains("handleft")) and not anchor_indices.has("hand_back"):
					anchor_indices["hand_back"] = raw_idx

	if not anchor_indices.has("hand_front") or not anchor_indices.has("hand_back"):
		_resolve_arm_hand_anchors(body_view, layers, asset_loader, anchor_indices)


	# Detect OneLife front-arm start boundary (topBackArmIndex) and real hand layers across all 24 characters & ages.
	var resolved_body: int = int(anchor_indices.get("t", -1))
	var resolved_head: int = int(anchor_indices.get("h", -1))
	var upper_bound: int = resolved_head if (resolved_head > resolved_body and resolved_head >= 0) else layer_count
	if resolved_body >= 0:
		for require_active_arm: bool in [true, false]:
			if anchor_indices.has("front_arm_start"):
				break
			for raw_idx: int in range(resolved_body + 1, upper_bound):
				if require_active_arm and body_view.get_layer_sprite_by_source_index(raw_idx) == null:
					continue
				var l_v: Variant = layers[raw_idx]
				if not (l_v is Dictionary):
					continue
				var layer: Dictionary = l_v
				var sid: int = int(layer.get("sprite_id", 0))
				var tag: String = str(asset_loader.get_sprite_meta(sid).get("tag", "")).strip_edges().to_lower()
				if sid in [65, 66, 67, 75, 76, 77, 78, 79] or tag in ["armfront", "childarm", "babyarm"] or tag.contains("armfront"):
					anchor_indices["front_arm_start"] = raw_idx
					break

		# Real front/back hand detection (OneLife hand sprites have invis_holding=true and tags ArmFront/ArmBack/ChildArm/BabyArm)
		for require_active_h: bool in [true, false]:
			if anchor_indices.has("hand_front") and anchor_indices.has("hand_back"):
				break
			for raw_idx: int in range(layer_count):
				if require_active_h and body_view.get_layer_sprite_by_source_index(raw_idx) == null:
					continue
				var l_v: Variant = layers[raw_idx]
				if not (l_v is Dictionary):
					continue
				var layer: Dictionary = l_v
				var sid: int = int(layer.get("sprite_id", 0))
				var invis_hold: bool = bool(layer.get("invis_holding", false))
				if raw_idx > resolved_body and raw_idx < upper_bound and not anchor_indices.has("hand_front"):
					if sid in [67, 79, 76] or invis_hold:
						anchor_indices["hand_front"] = raw_idx
				elif raw_idx < resolved_body and not anchor_indices.has("hand_back"):
					if sid == 70 or invis_hold:
						anchor_indices["hand_back"] = raw_idx


static func _resolve_arm_hand_anchors(
	body_view: LayeredObjectView,
	layers: Array,
	asset_loader: AssetBundleLoader,
	anchor_indices: Dictionary,
) -> void:
	var body_idx: int = int(anchor_indices.get("t", -1))
	for require_active_pass: int in range(2):
		if anchor_indices.has("hand_front") and anchor_indices.has("hand_back"):
			return
		var require_active: bool = require_active_pass == 0
		var arm_indices: Array[int] = []
		var arm_parents: Dictionary = {}
		for raw_idx: int in range(layers.size()):
			if require_active and body_view.get_layer_sprite_by_source_index(raw_idx) == null:
				continue
			var l_v: Variant = layers[raw_idx]
			if not (l_v is Dictionary):
				continue
			var layer: Dictionary = l_v
			var sid: int = int(layer.get("sprite_id", 0))
			var tag: String = str(asset_loader.get_sprite_meta(sid).get("tag", "")).strip_edges().to_lower()
			if tag == "" or tag.contains("shadow") or not tag.contains("arm"):
				continue
			arm_indices.append(raw_idx)
			var p_idx: int = int(layer.get("parent", -1))
			if p_idx >= 0:
				arm_parents[p_idx] = true
		if arm_indices.is_empty():
			continue
		var best_front: int = -1
		var best_front_leaf: bool = false
		var best_front_y: float = INF
		var best_back: int = -1
		var best_back_leaf: bool = false
		var best_back_y: float = INF
		for idx: int in arm_indices:
			var layer: Dictionary = layers[idx]
			var sid: int = int(layer.get("sprite_id", 0))
			var tag: String = str(asset_loader.get_sprite_meta(sid).get("tag", "")).strip_edges().to_lower()
			var is_leaf: bool = not arm_parents.has(idx)
			var ly: float = float(layer.get("y", 0.0))
			var is_front: bool = false
			if tag.contains("armfront") or tag.contains("frontarm") or tag.contains("armright"):
				is_front = true
			elif tag.contains("armback") or tag.contains("backarm") or tag.contains("armleft"):
				is_front = false
			elif body_idx >= 0:
				is_front = idx > body_idx
			else:
				is_front = float(layer.get("x", 0.0)) <= 0.0
			if is_front:
				if best_front < 0 or (is_leaf and not best_front_leaf) or (is_leaf == best_front_leaf and ly < best_front_y):
					best_front = idx
					best_front_leaf = is_leaf
					best_front_y = ly
			else:
				if best_back < 0 or (is_leaf and not best_back_leaf) or (is_leaf == best_back_leaf and ly < best_back_y):
					best_back = idx
					best_back_leaf = is_leaf
					best_back_y = ly
		if best_front >= 0 and not anchor_indices.has("hand_front"):
			anchor_indices["hand_front"] = best_front
		if best_back >= 0 and not anchor_indices.has("hand_back"):
			anchor_indices["hand_back"] = best_back

static func sync_overlay_order(ev: EntityView) -> void:
	if ev.body_view == null:
		return
	var rules: Array[Dictionary] = []
	var has_arm_start: bool = ev._anchor_indices.has("front_arm_start")
	var arm_start_idx: int = int(ev._anchor_indices.get("front_arm_start", -1))
	var has_head: bool = ev._anchor_indices.has("h")
	var head_idx: int = int(ev._anchor_indices.get("h", -1))
	var has_body: bool = ev._anchor_indices.has("t")
	var body_idx: int = int(ev._anchor_indices.get("t", -1))

	# 1. Shoes directly after their respective foot layers
	if ev.clothing_views.has("s"):
		if ev._anchor_indices.has("s"):
			rules.append({"node": ev.clothing_views["s"], "mode": "after", "raw_idx": int(ev._anchor_indices["s"])})
		elif has_arm_start:
			rules.append({"node": ev.clothing_views["s"], "mode": "before", "raw_idx": arm_start_idx})
		else:
			rules.append({"node": ev.clothing_views["s"], "mode": "end", "raw_idx": -1})
	if ev.clothing_views.has("s2"):
		if ev._anchor_indices.has("s2"):
			rules.append({"node": ev.clothing_views["s2"], "mode": "after", "raw_idx": int(ev._anchor_indices["s2"])})
		elif has_arm_start:
			rules.append({"node": ev.clothing_views["s2"], "mode": "before", "raw_idx": arm_start_idx})
		else:
			rules.append({"node": ev.clothing_views["s2"], "mode": "end", "raw_idx": -1})

	# 2. Bottom -> Tunic -> Backpack/Cloak strictly before front arm (and behind head)
	var torso_mode: String = "end"
	var torso_idx: int = -1
	if has_arm_start:
		torso_mode = "before"
		torso_idx = arm_start_idx
	elif has_head:
		torso_mode = "before"
		torso_idx = head_idx
	elif has_body:
		torso_mode = "after"
		torso_idx = body_idx
	for code: String in ["b", "t", "p"]:
		if ev.clothing_views.has(code):
			rules.append({"node": ev.clothing_views[code], "mode": torso_mode, "raw_idx": torso_idx})

	# 3. Held item after front hand (above clothing & front arm, below head/hat)
	if ev.held_view != null:
		if ev._anchor_indices.has("hand_front"):
			rules.append({"node": ev.held_view, "mode": "after", "raw_idx": int(ev._anchor_indices["hand_front"])})
		elif has_head:
			rules.append({"node": ev.held_view, "mode": "before", "raw_idx": head_idx})
		else:
			rules.append({"node": ev.held_view, "mode": "end", "raw_idx": -1})

	# 4. Hat always on top of head & front hair
	if ev.clothing_views.has("h"):
		rules.append({"node": ev.clothing_views["h"], "mode": "end", "raw_idx": -1})

	ev.body_view.set_interleaved_overlays(rules)


static func apply_clothing(
	ids: Array[int],
	asset_loader: AssetBundleLoader,
	flipped: bool,
	clothing_views: Dictionary,
	slot_offsets: Dictionary,
) -> void:
	var slot_map: Dictionary = {}
	if asset_loader != null:
		if ids.size() == 6:
			for slot_idx: int in range(6):
				var cid: int = ids[slot_idx]
				if cid <= 0:
					continue
				var cdef: Dictionary = asset_loader.resolve_object(cid)
				var code: String = CLOTHING_SLOT_CODES[slot_idx]
				if clothing_views.has(code):
					slot_map[code] = {"id": cid, "def": cdef}
		else:
			for cid: int in ids:
				if cid <= 0:
					continue
				var cdef: Dictionary = asset_loader.resolve_object(cid)
				var code: String = str(cdef.get("clothing", ""))
				if code == "s" and slot_map.has("s"):
					code = "s2"
				if clothing_views.has(code):
					slot_map[code] = {"id": cid, "def": cdef}

	for code: String in SLOT_DRAW_ORDER:
		var view: LayeredObjectView = clothing_views[code]
		if slot_map.has(code):
			var info: Dictionary = slot_map[code]
			var cid: int = int(info.get("id", 0))
			var cdef: Dictionary = info.get("def", {})
			view.visible = true
			view.set_object(cid, asset_loader, false, -1.0, true, false)
			view.set_facing_flipped(flipped)
			var ox: float = float(cdef.get("clothing_offset_x", 0.0)) * LAYER_SCALE
			var oy: float = -float(cdef.get("clothing_offset_y", 0.0)) * LAYER_SCALE
			slot_offsets[code] = Vector2(ox, oy)
		else:
			view.visible = false
			view.set_object(0, asset_loader)
			var _es: bool = slot_offsets.erase(code)


static func sync_clothing_positions(ev: EntityView, flipped: bool) -> void:
	for code: String in SLOT_DRAW_ORDER:
		var view: LayeredObjectView = ev.clothing_views[code]
		if not view.visible:
			continue
		var base_off: Vector2 = ev._slot_offsets.get(code, Vector2.ZERO)
		var anchor_pos: Vector2 = Vector2.ZERO
		var anchor_rot: float = 0.0
		var anchor_alpha: float = 1.0
		if ev._anchor_indices.has(code):
			var a_idx: int = int(ev._anchor_indices[code])
			var pose: Dictionary = get_anchor_pose(ev.body_view, a_idx)
			anchor_pos = pose.get("position", Vector2.ZERO)
			anchor_rot = float(pose.get("rotation", 0.0))
			anchor_alpha = float(pose.get("fade", 1.0))
		view.scale = Vector2.ONE
		view.set_facing_flipped(flipped)
		view.position = anchor_pos + base_off.rotated(anchor_rot)
		view.rotation = anchor_rot
		view.modulate = Color(1.0, 1.0, 1.0, anchor_alpha)


static func sync_clothing_contained(
	ev: EntityView, raw_cc: Variant, asset_loader: AssetBundleLoader
) -> void:
	var cc_arr: Array = raw_cc if raw_cc is Array else []
	for slot_idx: int in range(CLOTHING_SLOT_CODES.size()):
		var code: String = CLOTHING_SLOT_CODES[slot_idx]
		if not ev.clothing_views.has(code):
			continue
		var view: LayeredObjectView = ev.clothing_views[code]
		var owner_oid: int = view.object_id if (view != null and view.visible) else 0
		var slot_raw: Variant = cc_arr[slot_idx] if (owner_oid > 0 and slot_idx < cc_arr.size()) else []
		var res: Dictionary = normalize_contained(owner_oid, slot_raw, [], asset_loader)
		var norm: Array[int] = res["norm"]
		var cached_v: Variant = ev._clothing_contained_cache.get(code, null)
		if cached_v is Dictionary:
			var cached_d: Dictionary = cached_v
			var cached_oid: int = int(cached_d.get("oid", -1))
			var cached_norm: Array[int] = cached_d.get("norm", [])
			if contained_equals(owner_oid, cached_oid, norm, cached_norm, [], []):
				continue
		ev._clothing_contained_cache[code] = {"oid": owner_oid, "norm": norm}
		if view != null:
			view.set_contained_items(norm, asset_loader, "ClothContained_" + code, [])
