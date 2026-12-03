extends SceneTree
## Dedicated tests for Problem 1 client performance, UI responsiveness, and input continuity fixes (WorldView).

var _failures: int = 0
var _passed: int = 0


func _assert_true(cond: bool, msg: String) -> void:
	if cond:
		_passed += 1
	else:
		_failures += 1
		push_error("FAIL: %s" % msg)


func _initialize() -> void:
	call_deferred("_run_all")


func _run_all() -> void:
	await process_frame
	_test_world_view_cull_budget_camera_and_visual_target()
	_test_world_view_waypoint_facing_remainder_and_low_rtt_corner()

	if _failures > 0:
		print("PROBLEM1_CLIENT_FIXES_WORLD_FAILED: %d failure(s), %d passed" % [_failures, _passed])
		quit(1)
	else:
		print("PROBLEM1_CLIENT_FIXES_WORLD_OK (%d/%d)" % [_passed, _passed])
		quit(0)


func _test_world_view_cull_budget_camera_and_visual_target() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	wv._ensure_layers()

	# 1. Camera2D smooth follow enabled with speed 12.0
	var cam: Camera2D = wv._camera
	_assert_true(cam != null, "WorldView: Camera2D created")
	if cam != null:
		_assert_true(cam.position_smoothing_enabled, "WorldView: Camera2D position_smoothing_enabled must be true")
		_assert_true(
			is_equal_approx(cam.position_smoothing_speed, 12.0),
			"WorldView: Camera2D position_smoothing_speed must be 12.0"
		)

	# 2. Incremental chunk_biome_bytes_updated signal
	var received_bytes: Array = []
	wv.chunk_biome_bytes_updated.connect(func(cx: int, cy: int, packed: PackedByteArray) -> void:
		received_bytes.append({"cx": cx, "cy": cy, "len": packed.size()})
	)
	var bgrid: PackedByteArray = PackedByteArray()
	var _rb: int = bgrid.resize(1024)
	bgrid.fill(1)
	wv.apply_chunk_delta({"chunk_x": 2, "chunk_y": -1, "biome_grid": bgrid, "tiles": []})
	_assert_true(
		received_bytes.size() == 1 and int(received_bytes[0]["len"]) == 1024,
		"WorldView: emits chunk_biome_bytes_updated with PackedByteArray(1024)"
	)

	# 3. _cull_far_chunks enqueues into _pending_cull_queue and drains <= 30 nodes/frame
	for tx: int in range(320, 355):
		wv.apply_tile_delta({"x": tx, "y": 0, "object_id": 101}, true)
	wv._cull_far_chunks(Vector2i(0, 0))
	var queued: int = wv.get_pending_cull_count()
	_assert_true(queued == 35, "WorldView: _cull_far_chunks enqueues 35 far tile nodes, got %d" % queued)
	wv._process(0.016)
	var rem1: int = wv.get_pending_cull_count()
	_assert_true(
		rem1 == 5,
		"WorldView: first _process drains at most 30 culled nodes (35 -> 5), got %d" % rem1
	)
	wv._process(0.016)
	_assert_true(wv.get_pending_cull_count() == 0, "WorldView: second _process finishes remaining 5 culled nodes")

	# 4. Local visual waypoint queue: deduplication, tile-by-tile cornering, authoritative truncation
	wv.local_entity_id = 201
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 201, "x": 0.0, "y": 0.0, "age": 20.0, "object_id": 19, "speed_mult": 1.0, "leader_entity_id": 0},
			{"entity_id": 202, "x": 2.0, "y": 0.0, "age": 20.0, "object_id": 19, "speed_mult": 1.0, "leader_entity_id": 201},
		],
		"removed_ids": [],
	})
	var leader_ev: EntityView = wv._entity_nodes[201]
	var follower_ev: EntityView = wv._entity_nodes[202]
	_assert_true(
		leader_ev.get_leader_badge_mode() == "leader",
		"WorldView: followed entity 201 displays golden leader crown badge"
	)
	_assert_true(
		follower_ev.get_leader_badge_mode() == "follower",
		"WorldView: following entity 202 displays follower badge"
	)

	# Queue L-shaped turn (1,0) -> (1,1) with duplicate push protection
	wv.set_local_visual_target(Vector2i(1, 0))
	wv.set_local_visual_target(Vector2i(1, 0))
	wv.set_local_visual_target(Vector2i(1, 1))
	_assert_true(
		wv._local_visual_queue.size() == 2 and wv._local_visual_queue[0] == Vector2i(1, 0) and wv._local_visual_queue[1] == Vector2i(1, 1),
		"WorldView: _local_visual_queue appends unique waypoints in order"
	)

	# First step moves strictly East toward (1,0) without cutting diagonally toward (1,1)
	wv._process(0.1)
	_assert_true(
		leader_ev.position.x > 0.0 and is_equal_approx(leader_ev.position.y, 0.0),
		"WorldView: advances toward front waypoint (1,0) without corner cutting"
	)
	# Reaching (1,0) pops front waypoint and advances toward (1,1)
	wv._process(0.3)
	_assert_true(
		wv._local_visual_queue.size() == 1 and wv._local_visual_queue[0] == Vector2i(1, 1),
		"WorldView: pops reached front waypoint and targets next waypoint (1,1)"
	)

	# Authoritative hit truncates matched tile and prior tiles when visual position is within 0.35 tile
	wv.set_local_visual_target(Vector2i(2, 1))
	wv.set_local_visual_target(Vector2i(3, 1))
	leader_ev.position = Vector2(2.0 * WorldView.TILE_SIZE - 8.0, -1.0 * WorldView.TILE_SIZE)
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 201, "x": 2.0, "y": 1.0, "age": 20.0, "object_id": 19, "speed_mult": 1.0, "leader_entity_id": 0},
		],
		"removed_ids": [202],
	})
	_assert_true(
		wv._local_visual_queue.size() == 1 and wv._local_visual_queue[0] == Vector2i(3, 1),
		"WorldView: authoritative tile hit near corner truncates matched/prior waypoints while preserving remaining queue"
	)
	_assert_true(
		leader_ev.get_leader_badge_mode() == "",
		"WorldView: removing last follower clears leader crown badge"
	)
	wv.clear_local_visual_target()
	_assert_true(wv._local_visual_queue.is_empty(), "WorldView: clear_local_visual_target clears waypoint queue")

	wv.clear_world()
	wv.queue_free()


func _test_world_view_waypoint_facing_remainder_and_low_rtt_corner() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	wv._ensure_layers()
	wv.local_entity_id = 301
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 301, "x": 0.0, "y": 0.0, "age": 20.0, "object_id": 19, "speed_mult": 1.0, "leader_entity_id": 0},
		],
		"removed_ids": [],
	})
	var ev: EntityView = wv._entity_nodes[301]

	# 1. Queuing subsequent turn-back waypoint must NOT prematurely flip facing
	wv.set_local_visual_target(Vector2i(1, 0))
	_assert_true(
		not ev._last_flipped,
		"WorldView: first waypoint East sets facing right (not flipped)"
	)
	wv.set_local_visual_target(Vector2i(1, 1))
	wv.set_local_visual_target(Vector2i(0, 1))
	_assert_true(
		not ev._last_flipped,
		"WorldView: queuing subsequent West waypoint must not prematurely flip facing"
	)

	# 2. _process corner remainder inheritance: step_px > dist_px continues onto next segment without stutter
	# Speed = 4.0 * 1.0 * 48.0 = 192 px/s. At delta = 0.3s, step_px = 57.6 px (> 48 px).
	# Should reach (1,0) at (48, 0) and inherit rem_px = 9.6 px North to (48, -9.6).
	wv._process(0.3)
	_assert_true(
		wv._local_visual_queue.size() == 2 and wv._local_visual_queue[0] == Vector2i(1, 1),
		"WorldView: corner remainder pops (1,0) and advances head to (1,1)"
	)
	_assert_true(
		is_equal_approx(ev.position.x, 48.0) and is_equal_approx(ev.position.y, -9.6),
		"WorldView: corner remainder inherits 9.6px North onto next segment, got %s" % str(ev.position)
	)
	_assert_true(
		not ev._last_flipped,
		"WorldView: moving North to (1,1) keeps facing right until (1,1) is reached"
	)

	# Reaching (1,1) with remainder toward (0,1) should flip facing West and carry remainder West
	# Remaining dist to (1,1) is 38.4px. At delta = 0.25s, step_px = 48.0px -> rem_px = 9.6px West -> (38.4, -48.0).
	wv._process(0.25)
	_assert_true(
		wv._local_visual_queue.size() == 1 and wv._local_visual_queue[0] == Vector2i(0, 1),
		"WorldView: second corner pops (1,1) and targets (0,1)"
	)
	_assert_true(
		is_equal_approx(ev.position.x, 38.4) and is_equal_approx(ev.position.y, -48.0),
		"WorldView: second corner inherits 9.6px West, got %s" % str(ev.position)
	)
	_assert_true(
		ev._last_flipped,
		"WorldView: facing flips West once (0,1) becomes active head waypoint"
	)

	# 3. _refresh_entity_visual low-latency L-turn anti-corner-cutting
	wv.clear_local_visual_target()
	ev.position = Vector2(0.0, 0.0)
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 301, "x": 0.0, "y": 0.0, "age": 20.0, "object_id": 19, "speed_mult": 1.0, "leader_entity_id": 0},
		],
		"removed_ids": [],
	})
	wv.set_local_visual_target(Vector2i(1, 0))
	wv.set_local_visual_target(Vector2i(1, 1))
	# Ultra-low RTT: server confirms (1,0) while ev.position is still at (4.0, 0.0) (> 0.35 * 48 = 16.8px away)
	ev.position = Vector2(4.0, 0.0)
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 301, "x": 1.0, "y": 0.0, "age": 20.0, "object_id": 19, "speed_mult": 1.0, "leader_entity_id": 0},
		],
		"removed_ids": [],
	})
	_assert_true(
		wv._local_visual_queue.size() == 2 and wv._local_visual_queue[0] == Vector2i(1, 0) and wv._local_visual_queue[1] == Vector2i(1, 1),
		"WorldView: low-RTT authoritative hit far from corner retains (1,0) as head to prevent diagonal corner cutting"
	)

	# Once ev.position is within 0.35 tile (<= 16.8px) of (1,0), authoritative hit trims (1,0)
	ev.position = Vector2(WorldView.TILE_SIZE - 12.0, 0.0)
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 301, "x": 1.0, "y": 0.0, "age": 20.0, "object_id": 19, "speed_mult": 1.0, "leader_entity_id": 0},
		],
		"removed_ids": [],
	})
	_assert_true(
		wv._local_visual_queue.size() == 1 and wv._local_visual_queue[0] == Vector2i(1, 1),
		"WorldView: authoritative hit within 0.35 tile trims (1,0) and advances head to (1,1)"
	)

	# Authoritative hit matching tail waypoint clears queue so auth_pos takes over
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 301, "x": 1.0, "y": 1.0, "age": 20.0, "object_id": 19, "speed_mult": 1.0, "leader_entity_id": 0},
		],
		"removed_ids": [],
	})
	_assert_true(
		wv._local_visual_queue.is_empty(),
		"WorldView: authoritative hit at tail waypoint clears _local_visual_queue"
	)

	wv.clear_world()
	wv.queue_free()
