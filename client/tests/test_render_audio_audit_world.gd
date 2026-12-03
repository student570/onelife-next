extends SceneTree

## Comprehensive headless audit test for Module E (Part 2: WorldView Items 6-12, 15c, 16).
## Run: godot --headless --path client -s tests/test_render_audio_audit_world.gd

const Helper = preload("res://tests/_helper_render_audio_audit.gd")
const WorldViewScript: GDScript = preload("res://scripts/world/world_view.gd")
const AudioManagerScript: GDScript = preload("res://scripts/audio/audio_manager.gd")

var _failures: int = 0
var _biome_signal_calls: Array = []


func _assert_true(cond: bool, msg: String) -> void:
	if not cond:
		push_error("ASSERT FAILED: " + msg)
		_failures += 1


func _assert_near(a: float, b: float, eps: float, msg: String) -> void:
	if absf(a - b) > eps:
		push_error("ASSERT NEAR FAILED: %s (got %.4f, expected %.4f)" % [msg, a, b])
		_failures += 1


func _on_chunk_biomes_signal(cx: int, cy: int, biomes: PackedInt32Array) -> void:
	_biome_signal_calls.append({
		"cx": cx,
		"cy": cy,
		"size": biomes.size(),
		"first": biomes[0] if biomes.size() > 0 else -1,
	})


func _get_tile_view(wv: WorldView, coord: Vector2i) -> LayeredObjectView:
	var raw: Variant = wv._tile_nodes.get(coord, null)
	if raw is LayeredObjectView:
		return raw
	return null


func _get_entity_view(wv: WorldView, eid: int) -> EntityView:
	var raw: Variant = wv._entity_nodes.get(eid, null)
	if raw is EntityView:
		return raw
	return null


func _test_item_6_7_8_9_10_11_12_15c_16_world_view(loader: AssetBundleLoader, anim_loader: AnimationBundleLoader) -> void:
	var wv: WorldView = WorldViewScript.new()
	var am: AudioManager = AudioManagerScript.new()
	root.add_child(wv)
	root.add_child(am)
	am.set_muted(false)
	var dummy_wav: AudioStreamWAV = AudioStreamWAV.new()
	for sid: int in [301, 302, 303, 310, 311, 401, 402]:
		am._stream_cache[sid] = dummy_wav
	wv.asset_loader = loader
	wv.anim_loader = anim_loader
	wv.audio_manager = am
	wv.local_entity_id = 10

	_biome_signal_calls.clear()
	wv.chunk_biomes_updated.connect(_on_chunk_biomes_signal)

	# Item 12: Multi-packet initial chunk sync (>16 tiles pkt0, >16 tiles pkt1, 2-tile tail pkt2)
	var bgrid: PackedByteArray = PackedByteArray()
	bgrid.resize(1024)
	bgrid.fill(2)
	var pkt0_tiles: Array = []
	for i: int in range(18):
		pkt0_tiles.append({"x": i, "y": 0, "object_id": 200, "floor_id": 0})
	var pkt1_tiles: Array = []
	for i: int in range(18, 36):
		pkt1_tiles.append({"x": i % 32, "y": 1, "object_id": 200, "floor_id": 0})
	var pkt2_tail: Array = [
		{"x": 2, "y": 2, "object_id": 200, "floor_id": 0},
		{"x": 3, "y": 2, "object_id": 200, "floor_id": 0},
	]
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "biome_grid": bgrid, "tiles": pkt0_tiles})
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": pkt1_tiles})
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": pkt2_tail})
	for _step: int in range(30):
		wv._process(0.016)
	_assert_true(am.play_count == 0, "Item 12: multi-packet initial chunk sync must not trigger creation_sound (got %d)" % am.play_count)

	# Item 16: chunk_biomes_updated signal & get_loaded_chunk_biomes() shallow copy
	_assert_true(_biome_signal_calls.size() == 1, "Item 16: chunk_biomes_updated signal must fire once on biome_grid receipt")
	if _biome_signal_calls.size() == 1:
		var c0: Dictionary = _biome_signal_calls[0]
		_assert_true(int(c0.get("cx", -1)) == 0 and int(c0.get("cy", -1)) == 0 and int(c0.get("size", 0)) == 1024 and int(c0.get("first", -1)) == 2, "Item 16: chunk_biomes_updated payload must match")
	var biomes_copy: Dictionary = wv.get_loaded_chunk_biomes()
	_assert_true(biomes_copy.has(Vector2i(0, 0)), "Item 16: get_loaded_chunk_biomes must contain Vector2i(0,0)")
	biomes_copy[Vector2i(99, 99)] = PackedInt32Array()
	_assert_true(not wv.get_loaded_chunk_biomes().has(Vector2i(99, 99)), "Item 16: get_loaded_chunk_biomes must return a shallow copy")

	wv.set_hover_highlight_enabled(false)
	_assert_true(not wv.is_hover_highlight_enabled(), "Item 16: set_hover_highlight_enabled(false) must disable hover highlight")
	wv.set_hover_highlight_enabled(true)
	_assert_true(wv.is_hover_highlight_enabled(), "Item 16: set_hover_highlight_enabled(true) must enable hover highlight")

	# Live incremental tile creation MUST trigger creation_sound (Item 12)
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 5, "y": 5, "object_id": 200, "floor_id": 0}]})
	_assert_true(am.play_count == 1, "Item 12: live incremental tile creation must trigger creation_sound (got %d)" % am.play_count)

	# Item 6: draw_behind_player object sinks z_index to -1
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 6, "y": 5, "object_id": 206, "floor_id": 0}]})
	var arch_view: LayeredObjectView = _get_tile_view(wv, Vector2i(6, 5))
	_assert_true(arch_view != null and arch_view.z_index == -1, "Item 6: draw_behind_player tile must set z_index = -1")

	# Item 9a: Reused tile node clears residual scale.x = -1
	if arch_view != null:
		arch_view.set_facing_flipped(true)
		_assert_near(arch_view.scale.x, -1.0, 0.01, "Item 9: setup flip")
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 6, "y": 5, "object_id": 200, "floor_id": 0}]})
	var reused_view: LayeredObjectView = _get_tile_view(wv, Vector2i(6, 5))
	_assert_true(reused_view != null and reused_view.scale.x > 0.0, "Item 9: reused tile node must clear residual scale.x = -1")

	# Item 9b: Container changing oid with identical contained_ids rebuilds slot layout
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 7, "y": 5, "object_id": 203, "contained_ids": [205]}]})
	var c_view: LayeredObjectView = _get_tile_view(wv, Vector2i(7, 5))
	var slot_pos_a: Vector2 = c_view.get_slot_view(0).position if (c_view != null and c_view.get_slot_view(0) != null) else Vector2.ZERO
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 7, "y": 5, "object_id": 204, "contained_ids": [205]}]})
	var slot_pos_b: Vector2 = c_view.get_slot_view(0).position if (c_view != null and c_view.get_slot_view(0) != null) else Vector2.ZERO
	_assert_true(slot_pos_a.distance_to(slot_pos_b) > 5.0, "Item 9: container oid change must rebuild contained slot positions")

	# Item 10: Chained multi-animal moves in the same batch: (10,10)->(11,10) and (11,10)->(12,10)
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [
		{"x": 10, "y": 10, "object_id": 207},
		{"x": 11, "y": 10, "object_id": 207},
	]})
	var wolf_a: LayeredObjectView = _get_tile_view(wv, Vector2i(10, 10))
	var wolf_b: LayeredObjectView = _get_tile_view(wv, Vector2i(11, 10))
	_assert_true(wolf_a != null and wolf_b != null and wolf_a != wolf_b, "Item 10: both initial wolves must exist")
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [
		{"x": 10, "y": 10, "object_id": 0},
		{"x": 11, "y": 10, "object_id": 207, "from_x": 10, "from_y": 10, "move_duration_ms": 400},
		{"x": 12, "y": 10, "object_id": 207, "from_x": 11, "from_y": 10, "move_duration_ms": 400},
	]})
	var moved_a: LayeredObjectView = _get_tile_view(wv, Vector2i(11, 10))
	var moved_b: LayeredObjectView = _get_tile_view(wv, Vector2i(12, 10))
	_assert_true(moved_a == wolf_a, "Item 10: wolf A must move intact from (10,10) to (11,10)")
	_assert_true(moved_b == wolf_b, "Item 10: wolf B must move intact from (11,10) to (12,10) without being overwritten")

	# Item 11: Consecutive animal move preserves continuous ANIM_MOVING phase
	wv._process(0.15)
	var anim_rec_before_v: Variant = wv._animated_tile_keys.get(Vector2i(12, 10), {})
	var anim_rec_before: Dictionary = anim_rec_before_v if anim_rec_before_v is Dictionary else {}
	var phase_before: float = float(anim_rec_before.get("time", -1.0))
	_assert_true(phase_before >= 0.14, "Item 11: moving wolf animation time must advance (got %.3f)" % phase_before)
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [
		{"x": 12, "y": 10, "object_id": 0},
		{"x": 13, "y": 10, "object_id": 207, "from_x": 12, "from_y": 10, "move_duration_ms": 400},
	]})
	var anim_rec_after_v: Variant = wv._animated_tile_keys.get(Vector2i(13, 10), {})
	var anim_rec_after: Dictionary = anim_rec_after_v if anim_rec_after_v is Dictionary else {}
	var phase_after: float = float(anim_rec_after.get("time", -1.0))
	_assert_near(phase_after, phase_before, 0.02, "Item 11: chained animal step must preserve animation phase instead of resetting")

	# Item 7 & Item 8: Carrier + carried baby, plus birth / other-player eat / death SFX
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 10, "object_id": 100, "x": 4, "y": 4, "age": 25.0, "held_object_id": 200},
			{"entity_id": 12, "object_id": 100, "x": 5, "y": 4, "age": 20.0, "held_object_id": 200},
		],
		"removed_ids": [],
	})
	var plays_before_birth: int = am.play_count
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 11, "object_id": 100, "x": 4, "y": 4, "age": 0.2, "carried_by_entity_id": 10},
		],
		"removed_ids": [],
	})
	_assert_true(am.play_count > plays_before_birth, "Item 8: newborn entity spawn (age < 1.0) must trigger birth SFX")

	# Move carrier 10 to (6, 4) while carrying baby 11
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 10, "object_id": 100, "x": 6, "y": 4, "age": 25.0, "held_object_id": 0},
			{"entity_id": 11, "object_id": 100, "x": 6, "y": 4, "age": 0.3, "carried_by_entity_id": 10},
		],
		"removed_ids": [],
	})
	wv._process(0.05)
	var carrier_view: EntityView = _get_entity_view(wv, 10)
	var baby_view: EntityView = _get_entity_view(wv, 11)
	_assert_true(carrier_view != null and baby_view != null, "Item 7: carrier and baby views must exist")
	if carrier_view != null and baby_view != null:
		var expected_baby_body_world: Vector2 = carrier_view.position + Vector2(0.0, 0.5) + carrier_view.get_carry_anchor_local()
		var actual_baby_body_world: Vector2 = baby_view.position + baby_view.body_view.position
		_assert_near(actual_baby_body_world.x, expected_baby_body_world.x, 0.5, "Item 7: carried baby must snap to carrier hold anchor X with zero lag")
		_assert_near(actual_baby_body_world.y, expected_baby_body_world.y, 0.5, "Item 7: carried baby must snap to carrier hold anchor Y with zero lag")
		_assert_true(baby_view._last_anim_type != LayeredAnimator.ANIM_MOVING, "Item 7: carried baby must not play walking animation")

	# Item 8: Other player (12) eats food (held_object_id 200 -> 0 with food_value > 0)
	var plays_before_eat: int = am.play_count
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 12, "object_id": 100, "x": 5, "y": 4, "age": 20.1, "held_object_id": 0},
		],
		"removed_ids": [],
	})
	_assert_true(am.play_count > plays_before_eat, "Item 8: other player eating food must trigger eating SFX")

	# Item 8: Entity death (removed_ids)
	var plays_before_death: int = am.play_count
	wv.apply_entity_delta({"entities": [], "removed_ids": [12]})
	_assert_true(am.play_count > plays_before_death, "Item 8: entity removal/death must trigger death SFX")

	# Item 8: Animation frame sound trigger via LayeredAnimator.collect_triggered_sounds
	var trig: Array[String] = LayeredAnimator.collect_triggered_sounds(
		anim_loader.get_animation(100, LayeredAnimator.ANIM_MOVING), 0.0, 0.55, 25.0
	)
	_assert_true(trig.size() == 1 and trig[0] == "401:0.8", "Item 8: periodic animation sound must trigger at cycle boundary")
	var oneshot: Array[String] = LayeredAnimator.collect_triggered_sounds(
		anim_loader.get_animation(203, LayeredAnimator.ANIM_GROUND), 0.05, 0.15, -1.0
	)
	_assert_true(oneshot.size() == 1 and oneshot[0] == "402:1.0", "Item 8: one-shot animation sound must trigger at repeat_phase")

	# Item 15c: Paused camera is NOT yanked back on snap/teleport
	wv.toggle_camera_pause()
	var paused_cam_pos: Vector2 = wv._camera.position
	wv.apply_entity_delta({
		"entities": [{"entity_id": 10, "object_id": 100, "x": 50, "y": 50, "age": 25.0}],
		"removed_ids": [],
	})
	wv._process(0.1)
	_assert_near(wv._camera.position.x, paused_cam_pos.x, 0.1, "Item 15c: paused camera must not snap to teleported player")

	# Item 15c: VOG pan unloads far chunks
	wv.set_vog_state({"enabled": true, "center_x": 0, "center_y": 0})
	_assert_true(wv.get_loaded_chunk_biomes().has(Vector2i(0, 0)), "Item 15c: chunk (0,0) loaded before VOG pan")
	wv.pan_vog(Vector2i(1, 0), 16.0)
	_assert_true(not wv.get_loaded_chunk_biomes().has(Vector2i(0, 0)), "Item 15c: VOG roaming must unload far chunk (0,0)")

	wv.queue_free()
	am.queue_free()


func _init() -> void:
	call_deferred("_run")


func _run() -> void:
	var loader: AssetBundleLoader = Helper.make_mock_loader()
	var anim_loader: AnimationBundleLoader = Helper.make_mock_anim_loader()

	_test_item_6_7_8_9_10_11_12_15c_16_world_view(loader, anim_loader)

	if _failures == 0:
		print("RENDER_AUDIO_AUDIT_WORLD_OK")
		quit(0)
	else:
		push_error("RENDER_AUDIO_AUDIT_WORLD_FAILED count=%d" % _failures)
		quit(1)
