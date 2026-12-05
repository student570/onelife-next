class_name MainPathfinding
extends RefCounted
## A* pathfinding, movement prediction, and step pacing helpers for OneLifeMain.

const IN_FLIGHT_REJECT_GRACE_SEC: float = 0.12

static func _clear_in_flight_meta(main: OneLifeMain) -> void:
	main.set_meta("_in_flight_sent_msecs", [])
	main.set_meta("_in_flight_same_pos_hits", 0)

static func is_in_flight_reject_grace(main: OneLifeMain) -> bool:
	if main._in_flight_steps.is_empty() or main._in_flight_wait_sec >= IN_FLIGHT_REJECT_GRACE_SEC:
		return false
	var raw_sent: Variant = main.get_meta("_in_flight_sent_msecs", [])
	if not (raw_sent is Array):
		return false
	var sent_arr: Array = raw_sent
	if sent_arr.is_empty():
		return false
	var elapsed_msec: int = Time.get_ticks_msec() - int(sent_arr[0])
	return elapsed_msec >= 0 and elapsed_msec < int(IN_FLIGHT_REJECT_GRACE_SEC * 1000.0)

static func should_trigger_reject_pushback(main: OneLifeMain, cur_ed: Dictionary, prev_ed: Dictionary) -> bool:
	if not is_in_flight_reject_grace(main):
		main.set_meta("_in_flight_same_pos_hits", 0)
		return true
	var cur_age: float = HudStatsBinder.safe_float(cur_ed, "age", 0.0)
	var prev_age: float = HudStatsBinder.safe_float(prev_ed, "age", 0.0)
	if not is_equal_approx(cur_age, prev_age):
		return false
	var hits: int = int(main.get_meta("_in_flight_same_pos_hits", 0)) + 1
	main.set_meta("_in_flight_same_pos_hits", hits)
	return hits >= 2

static func heap_push(nodes: Array[Vector2i], scores: Array[int], node: Vector2i, score: int) -> void:
	nodes.append(node)
	scores.append(score)
	var idx: int = nodes.size() - 1
	while idx > 0:
		var parent: int = (idx - 1) >> 1
		if scores[idx] < scores[parent]:
			var tn: Vector2i = nodes[parent]
			var ts: int = scores[parent]
			nodes[parent] = nodes[idx]
			scores[parent] = scores[idx]
			nodes[idx] = tn
			scores[idx] = ts
			idx = parent
		else:
			break

static func heap_pop(nodes: Array[Vector2i], scores: Array[int]) -> Vector2i:
	var top: Vector2i = nodes[0]
	var last_idx: int = nodes.size() - 1
	if last_idx == 0:
		nodes.clear()
		scores.clear()
		return top
	nodes[0] = nodes[last_idx]
	scores[0] = scores[last_idx]
	nodes.resize(last_idx)
	scores.resize(last_idx)
	var idx: int = 0
	var count: int = nodes.size()
	while true:
		var left: int = (idx << 1) + 1
		if left >= count:
			break
		var smallest: int = left
		var right: int = left + 1
		if right < count and scores[right] < scores[left]:
			smallest = right
		if scores[smallest] < scores[idx]:
			var tn: Vector2i = nodes[idx]
			var ts: int = scores[idx]
			nodes[idx] = nodes[smallest]
			scores[idx] = scores[smallest]
			nodes[smallest] = tn
			scores[smallest] = ts
			idx = smallest
		else:
			break
	return top

static func dispatch_predicted_step(main: OneLifeMain, next_tile: Vector2i, dir_hint: Vector2i) -> void:
	if dir_hint != Vector2i.ZERO:
		main._last_move_dir = dir_hint
	main._predicted_tile = next_tile
	main._has_predicted_tile = true
	var was_empty: bool = main._in_flight_steps.is_empty()
	main._in_flight_steps.append(next_tile)
	main._in_flight_wait_sec = 0.0
	var raw_sent: Variant = main.get_meta("_in_flight_sent_msecs", [])
	var sent_arr: Array = [] if (was_empty or not (raw_sent is Array)) else raw_sent
	sent_arr.append(Time.get_ticks_msec())
	main.set_meta("_in_flight_sent_msecs", sent_arr)
	main.set_meta("_in_flight_same_pos_hits", 0)
	if is_instance_valid(main.world_view):
		main.world_view.set_local_visual_target(next_tile)
	main._send_move_to_tile(next_tile)
	var step_dist: float = 1.41421356 if (dir_hint.x != 0 and dir_hint.y != 0) else 1.0
	main._move_cooldown_sec = effective_move_step_interval(main) * step_dist

static func build_click_path(main: OneLifeMain, start: Vector2i, goal: Vector2i) -> void:
	main._clear_click_path()
	if start == goal:
		return
	var goal_walkable: bool = (not is_instance_valid(main.world_view)) or main.world_view.is_tile_walkable(goal)
	var start_h: int = absi(goal.x - start.x) + absi(goal.y - start.y)
	if not goal_walkable and start_h <= 1:
		return
	var heap_nodes: Array[Vector2i] = []
	var heap_f: Array[int] = []
	heap_push(heap_nodes, heap_f, start, start_h)
	var came_from: Dictionary = {}
	var g_score: Dictionary = {start: 0}
	var f_score: Dictionary = {start: start_h}
	var closed: Dictionary = {}
	var dirs: Array[Vector2i] = [Vector2i(1, 0), Vector2i(-1, 0), Vector2i(0, 1), Vector2i(0, -1), Vector2i(1, 1), Vector2i(1, -1), Vector2i(-1, 1), Vector2i(-1, -1)]
	var expanded: int = 0
	var found: bool = false
	var best_node: Vector2i = start
	var best_h: int = start_h
	var max_g_cost: int = OneLifeMain.MAX_CLICK_PATH_STEPS * 10
	while not heap_nodes.is_empty() and expanded < OneLifeMain.ASTAR_EXPANSION_BUDGET:
		var cur_f: int = heap_f[0]
		var cur: Vector2i = heap_pop(heap_nodes, heap_f)
		if closed.has(cur) or cur_f > int(f_score.get(cur, 999999)):
			continue
		var cur_h: int = absi(goal.x - cur.x) + absi(goal.y - cur.y)
		if cur != start and cur_h < best_h:
			best_h = cur_h
			best_node = cur
		if goal_walkable and cur == goal:
			found = true
			best_node = cur
			break
		if not goal_walkable and cur_h == 1:
			found = true
			best_node = cur
			break
		closed[cur] = true
		expanded += 1
		var cur_g: int = int(g_score.get(cur, 0))
		if cur_g >= max_g_cost:
			continue
		for d: Vector2i in dirs:
			var nxt: Vector2i = cur + d
			if closed.has(nxt):
				continue
			if is_instance_valid(main.world_view) and not main.world_view.is_tile_walkable(nxt):
				continue
			var is_diag: bool = d.x != 0 and d.y != 0
			if is_diag and is_instance_valid(main.world_view):
				if not main.world_view.is_tile_walkable(Vector2i(cur.x + d.x, cur.y)) and not main.world_view.is_tile_walkable(Vector2i(cur.x, cur.y + d.y)):
					continue
			var step_cost: int = 14 if is_diag else 10
			var tent_g: int = cur_g + step_cost
			if not g_score.has(nxt) or tent_g < int(g_score[nxt]):
				var dx_h: int = absi(goal.x - nxt.x)
				var dy_h: int = absi(goal.y - nxt.y)
				var oct_h: int = 10 * (dx_h + dy_h) - 6 * mini(dx_h, dy_h)
				var nf: int = tent_g + oct_h
				came_from[nxt] = cur
				g_score[nxt] = tent_g
				f_score[nxt] = nf
				heap_push(heap_nodes, heap_f, nxt, nf)

	var target_node: Vector2i = goal if (found and goal_walkable) else best_node
	if target_node == start:
		return
	var rev: Array[Vector2i] = []
	var node: Vector2i = target_node
	while node != start and came_from.has(node):
		rev.append(node)
		node = came_from[node]
	rev.reverse()
	for step_tile: Vector2i in rev:
		if main._click_path_queue.size() >= OneLifeMain.MAX_CLICK_PATH_STEPS:
			break
		main._click_path_queue.append(step_tile)

static func effective_move_step_interval(main: OneLifeMain) -> float:
	var speed_mult: float = 1.0
	if is_instance_valid(main.world_view):
		var ed: Dictionary = main.world_view.get_local_entity_data()
		if ed.get("speed_mult", null) != null:
			speed_mult = HudStatsBinder.safe_float(ed, "speed_mult", 1.0)
		else:
			var age: float = HudStatsBinder.safe_float(ed, "age", 20.0)
			if age < 3.0:
				speed_mult = 0.6 + 0.1 * maxf(0.0, age)
			elif age < 14.0:
				speed_mult = 0.9 + 0.1 * ((age - 3.0) / 11.0)
			elif age > 45.0:
				speed_mult = maxf(0.75, 1.0 - 0.25 * ((age - 45.0) / 15.0))
			if HudStatsBinder.safe_int(ed, "mounted_object_id", 0) > 0:
				speed_mult *= 1.5
	return OneLifeMain.MOVE_STEP_INTERVAL_SEC / maxf(0.35, speed_mult)

static func sync_prediction_from_authority(main: OneLifeMain, local_delta_unchanged_state: bool = false) -> void:
	if not is_instance_valid(main.world_view):
		return
	var auth_tile: Vector2i = main.world_view.get_local_tile_pos()
	if not main._has_predicted_tile:
		main._predicted_tile = auth_tile
		main._has_predicted_tile = true
		main._in_flight_steps.clear()
		main._in_flight_wait_sec = 0.0
		_clear_in_flight_meta(main)
		return
	var match_idx: int = -1
	for i: int in range(main._in_flight_steps.size()):
		if main._in_flight_steps[i] == auth_tile:
			match_idx = i
			break
	if match_idx >= 0:
		main._in_flight_steps = main._in_flight_steps.slice(match_idx + 1)
		main._in_flight_wait_sec = 0.0
		var raw_sent: Variant = main.get_meta("_in_flight_sent_msecs", [])
		var sent_arr: Array = raw_sent if raw_sent is Array else []
		main.set_meta("_in_flight_sent_msecs", sent_arr.slice(match_idx + 1) if sent_arr.size() > match_idx + 1 else [])
		main.set_meta("_in_flight_same_pos_hits", 0)
		if main._in_flight_steps.is_empty():
			main._predicted_tile = auth_tile
	elif main._in_flight_steps.is_empty():
		var jumped: bool = Vector2(auth_tile).distance_to(Vector2(main._predicted_tile)) > OneLifeMain.PREDICTION_SNAP_DIST
		main._predicted_tile = auth_tile
		if jumped:
			main._clear_click_path()
			main.world_view.clear_local_visual_target()
	else:
		var snap_dist: float = maxf(OneLifeMain.PREDICTION_SNAP_DIST, float(main._in_flight_steps.size()) * 1.5 + 0.5)
		if local_delta_unchanged_state or Vector2(auth_tile).distance_to(Vector2(main._predicted_tile)) > snap_dist:
			main._predicted_tile = auth_tile
			main._in_flight_steps.clear()
			main._in_flight_wait_sec = 0.0
			_clear_in_flight_meta(main)
			main._clear_click_path()
			main.world_view.clear_local_visual_target()

static func resolve_wasd_step(main: OneLifeMain, base_tile: Vector2i, held_dir: Vector2i) -> Vector2i:
	if held_dir == Vector2i.ZERO or not is_instance_valid(main.world_view):
		return Vector2i.ZERO
	var target_tile: Vector2i = base_tile + held_dir
	if held_dir.x != 0 and held_dir.y != 0:
		var alt_x: Vector2i = Vector2i(target_tile.x, base_tile.y)
		var alt_y: Vector2i = Vector2i(base_tile.x, target_tile.y)
		var alt_x_ok: bool = main.world_view.is_tile_walkable(alt_x)
		var alt_y_ok: bool = main.world_view.is_tile_walkable(alt_y)
		if main.world_view.is_tile_walkable(target_tile) and (alt_x_ok or alt_y_ok):
			return held_dir
		if alt_x_ok:
			return Vector2i(held_dir.x, 0)
		if alt_y_ok:
			return Vector2i(0, held_dir.y)
		return Vector2i.ZERO
	if not main.world_view.is_tile_walkable(target_tile):
		return Vector2i.ZERO
	return held_dir

static func process_movement_pacing(main: OneLifeMain, delta: float) -> void:
	if main._move_cooldown_sec > 0.0:
		main._move_cooldown_sec = maxf(0.0, main._move_cooldown_sec - delta)
	if main._buffered_move_ttl > 0.0:
		main._buffered_move_ttl = maxf(0.0, main._buffered_move_ttl - delta)
		if main._buffered_move_ttl <= 0.0:
			main._buffered_move_dir = Vector2i.ZERO
	if not main._can_accept_gameplay_input() or not is_instance_valid(main.world_view):
		return
	if main._vog_active:
		var pan_dir: Vector2i = main._get_held_move_dir(true)
		if pan_dir != Vector2i.ZERO:
			main.world_view.pan_vog(pan_dir, delta)
		return

	if main._try_execute_pending_use():
		return

	if not main._in_flight_steps.is_empty():
		main._in_flight_wait_sec += delta
		if main._in_flight_wait_sec >= OneLifeMain.CLICK_STEP_TIMEOUT_SEC:
			main._predicted_tile = main.world_view.get_local_tile_pos()
			main._has_predicted_tile = true
			main._in_flight_steps.clear()
			main._in_flight_wait_sec = 0.0
			_clear_in_flight_meta(main)
			main._clear_click_path()
			main.world_view.clear_local_visual_target()
			return

	if main._move_cooldown_sec > 0.0 or main._in_flight_steps.size() >= OneLifeMain.MAX_IN_FLIGHT_STEPS:
		return

	var held_dir: Vector2i = main._get_held_move_dir(true)
	if held_dir == Vector2i.ZERO and main._buffered_move_dir != Vector2i.ZERO and main._buffered_move_ttl > 0.0:
		held_dir = main._buffered_move_dir
		main._buffered_move_dir = Vector2i.ZERO
		main._buffered_move_ttl = 0.0
	if held_dir != Vector2i.ZERO:
		main._clear_click_path()
		var base_tile: Vector2i = main._predicted_tile if main._has_predicted_tile else main.world_view.get_local_tile_pos()
		var chosen_dir: Vector2i = resolve_wasd_step(main, base_tile, held_dir)
		if chosen_dir == Vector2i.ZERO:
			return
		dispatch_predicted_step(main, base_tile + chosen_dir, chosen_dir)
		return

	if not main._click_path_queue.is_empty():
		var prev_ref: Vector2i = main._predicted_tile if main._has_predicted_tile else main.world_view.get_local_tile_pos()
		var next_tile: Vector2i = main._click_path_queue.pop_front()
		if not main.world_view.is_tile_walkable(next_tile):
			var saved_pending: Dictionary = main._pending_use.duplicate()
			var final_goal: Vector2i = main._click_path_queue[main._click_path_queue.size() - 1] if not main._click_path_queue.is_empty() else next_tile
			build_click_path(main, prev_ref, final_goal)
			main._pending_use = saved_pending
			if main._click_path_queue.is_empty():
				main._clear_click_path()
				return
			next_tile = main._click_path_queue.pop_front()
			if not main.world_view.is_tile_walkable(next_tile):
				main._clear_click_path()
				return
		dispatch_predicted_step(main, next_tile, next_tile - prev_ref)

static func _is_tile_reachable(wv: WorldView, start: Vector2i, goal: Vector2i) -> bool:
	if start == goal:
		return true
	var heap_nodes: Array[Vector2i] = []
	var heap_f: Array[int] = []
	var start_h: int = 10 * (absi(goal.x - start.x) + absi(goal.y - start.y))
	heap_push(heap_nodes, heap_f, start, start_h)
	var g_score: Dictionary = {start: 0}
	var closed: Dictionary = {}
	var dirs: Array[Vector2i] = [Vector2i(1, 0), Vector2i(-1, 0), Vector2i(0, 1), Vector2i(0, -1), Vector2i(1, 1), Vector2i(1, -1), Vector2i(-1, 1), Vector2i(-1, -1)]
	var expanded: int = 0
	var max_g: int = OneLifeMain.MAX_CLICK_PATH_STEPS * 10
	while not heap_nodes.is_empty() and expanded < OneLifeMain.ASTAR_EXPANSION_BUDGET:
		var cur: Vector2i = heap_pop(heap_nodes, heap_f)
		if closed.has(cur):
			continue
		if cur == goal:
			return true
		closed[cur] = true
		expanded += 1
		var cur_g: int = int(g_score.get(cur, 0))
		if cur_g >= max_g:
			continue
		for d: Vector2i in dirs:
			var nxt: Vector2i = cur + d
			if closed.has(nxt) or not wv.is_tile_walkable(nxt):
				continue
			var is_diag: bool = d.x != 0 and d.y != 0
			if is_diag and not wv.is_tile_walkable(Vector2i(cur.x + d.x, cur.y)) and not wv.is_tile_walkable(Vector2i(cur.x, cur.y + d.y)):
				continue
			var tent_g: int = cur_g + (14 if is_diag else 10)
			if not g_score.has(nxt) or tent_g < int(g_score[nxt]):
				g_score[nxt] = tent_g
				var dx_h: int = absi(goal.x - nxt.x)
				var dy_h: int = absi(goal.y - nxt.y)
				heap_push(heap_nodes, heap_f, nxt, tent_g + 10 * (dx_h + dy_h) - 6 * mini(dx_h, dy_h))
	return false

static func find_side_access_goal(main: OneLifeMain, start: Vector2i, target: Vector2i, tdef: Dictionary) -> Vector2i:
	var tags: Dictionary = tdef.get("tags", {}) if tdef.get("tags", {}) is Dictionary else {}
	var left_r: int = maxi(0, HudStatsBinder.safe_int(tdef, "left_blocking_radius", HudStatsBinder.safe_int(tags, "left_blocking_radius", 0)))
	var right_r: int = maxi(0, HudStatsBinder.safe_int(tdef, "right_blocking_radius", HudStatsBinder.safe_int(tags, "right_blocking_radius", 0)))
	var candidates: Array[Vector2i] = [
		Vector2i(target.x - 1 - left_r, target.y),
		Vector2i(target.x + 1 + right_r, target.y),
	]
	if left_r > 0:
		candidates.append(Vector2i(target.x - 1, target.y))
	if right_r > 0:
		candidates.append(Vector2i(target.x + 1, target.y))
	var walkable: Array[Vector2i] = []
	for cand: Vector2i in candidates:
		if walkable.has(cand):
			continue
		if is_instance_valid(main.world_view) and not main.world_view.is_tile_walkable(cand):
			continue
		walkable.append(cand)
	if walkable.is_empty():
		return target
	for i: int in range(1, walkable.size()):
		var cur_c: Vector2i = walkable[i]
		var cur_d: int = absi(cur_c.x - start.x) + absi(cur_c.y - start.y)
		var j: int = i - 1
		while j >= 0 and (absi(walkable[j].x - start.x) + absi(walkable[j].y - start.y)) > cur_d:
			walkable[j + 1] = walkable[j]
			j -= 1
		walkable[j + 1] = cur_c
	if not is_instance_valid(main.world_view):
		return walkable[0]
	for cand: Vector2i in walkable:
		if _is_tile_reachable(main.world_view, start, cand):
			return cand
	return walkable[0]
