extends SceneTree
## Dedicated tests for Problem 1 client performance, UI responsiveness, and input continuity fixes (UI & Renderers).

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
	_test_compass_widget_chunks_cache_and_input()
	_test_equipment_bar_signature_cache_and_style_reuse()
	_test_hud_stats_binder_no_duplicate_lineage_refresh()
	_test_status_vignette_quantized_and_throttled()
	_test_ground_renderer_frame_budget()
	_test_layered_object_view_facing_cache()

	if _failures > 0:
		print("PROBLEM1_CLIENT_FIXES_FAILED: %d failure(s), %d passed" % [_failures, _passed])
		quit(1)
	else:
		print("PROBLEM1_CLIENT_FIXES_OK (%d/%d)" % [_passed, _passed])
		quit(0)


func _test_compass_widget_chunks_cache_and_input() -> void:
	var cw: CompassWidget = CompassWidget.new()
	root.add_child(cw)

	# 1. Incremental update_chunk_biome with PackedByteArray(1024)
	var chunk0: PackedByteArray = PackedByteArray()
	var _r0: int = chunk0.resize(1024)
	chunk0.fill(2)
	cw.update_chunk_biome(0, 0, chunk0)
	_assert_true(cw.get_biome_chunk_count() == 1, "CompassWidget: update_chunk_biome stores 1 chunk")
	_assert_true(cw.get_biome_tile_count() == 1024, "CompassWidget: 1 full chunk reports 1024 biome tiles")

	# 2. Legacy update_biome_chunks compatibility
	var legacy_arr: PackedInt32Array = PackedInt32Array()
	var _r1: int = legacy_arr.resize(1024)
	for i: int in range(1024):
		legacy_arr[i] = 3
	cw.update_biome_chunks({Vector2i(1, 0): legacy_arr})
	_assert_true(cw.get_biome_chunk_count() == 2, "CompassWidget: update_biome_chunks compatibility adds chunk")
	_assert_true(cw.get_biome_tile_count() == 2048, "CompassWidget: 2 full chunks report 2048 biome tiles")

	# 3. FIFO eviction cap at 64 chunks
	for cx: int in range(2, 70):
		var packed: PackedByteArray = PackedByteArray()
		var _rc: int = packed.resize(1024)
		packed.fill(cx % 7)
		cw.update_chunk_biome(cx, 0, packed)
	_assert_true(
		cw.get_biome_chunk_count() == CompassWidget.MAX_BIOME_CHUNKS,
		"CompassWidget: FIFO eviction must cap chunks at %d, got %d" % [CompassWidget.MAX_BIOME_CHUNKS, cw.get_biome_chunk_count()]
	)
	_assert_true(not cw._biome_chunks.has(Vector2i(0, 0)), "CompassWidget: oldest chunk (0,0) evicted by FIFO")
	_assert_true(cw._biome_chunks.has(Vector2i(69, 0)), "CompassWidget: newest chunk (69,0) retained")

	# 4. _MinimapCanvas Image + ImageTexture caching: rebuilds on dirty/cross-chunk, not intra-chunk
	var canvas: Control = cw._minimap_canvas
	_assert_true(canvas != null, "CompassWidget: _minimap_canvas created")
	if canvas != null:
		cw.set_player_tile(Vector2i(69 * 32 + 5, 5))
		canvas.call("_ensure_terrain_texture")
		var tex_v: Variant = canvas.get("_terrain_tex")
		_assert_true(tex_v is ImageTexture, "CompassWidget: _MinimapCanvas uses ImageTexture cache")
		var c1: int = int(canvas.get("terrain_rebuild_count"))
		_assert_true(c1 >= 1, "CompassWidget: initial terrain texture built")

		# Move within same chunk -> no texture rebuild
		cw.set_player_tile(Vector2i(69 * 32 + 6, 5))
		canvas.call("_ensure_terrain_texture")
		var c2: int = int(canvas.get("terrain_rebuild_count"))
		_assert_true(c2 == c1, "CompassWidget: intra-chunk movement must not rebuild minimap texture")

		# Cross chunk boundary -> rebuilds texture
		cw.set_player_tile(Vector2i(68 * 32 + 10, 5))
		canvas.call("_ensure_terrain_texture")
		var c3: int = int(canvas.get("terrain_rebuild_count"))
		_assert_true(c3 == c2 + 1, "CompassWidget: crossing chunk boundary rebuilds minimap texture")

	# 5. Left click toggles minimap and calls accept_event()
	var was_open: bool = cw.is_minimap_open()
	var ev: InputEventMouseButton = InputEventMouseButton.new()
	ev.button_index = MOUSE_BUTTON_LEFT
	ev.pressed = true
	cw._on_gui_input(ev)
	_assert_true(cw.is_minimap_open() != was_open, "CompassWidget: left click toggles minimap open state")
	_assert_true(cw.get_viewport().is_input_handled(), "CompassWidget: _on_gui_input must call accept_event() on left click")

	cw.queue_free()


func _test_equipment_bar_signature_cache_and_style_reuse() -> void:
	var bar: EquipmentBar = EquipmentBar.new()
	root.add_child(bar)

	var ed1: Dictionary = {
		"held_object_id": 301,
		"clothing_ids": [101, 102, 0, 0, 0, 0],
		"contained_ids": [201, 202],
		"mounted_object_id": 0,
		"mount_contained_ids": [],
		"held_player_id": 0,
	}
	bar.update_from_entity(ed1)
	var r1: int = bar.rebuild_count
	_assert_true(r1 == 1, "EquipmentBar: first update builds once")
	var style_before: StyleBoxFlat = bar._style_slot_active
	_assert_true(style_before != null, "EquipmentBar: caches reusable StyleBoxFlat")

	# Identical state -> early return, no rebuild
	var ed1_copy: Dictionary = {
		"held_object_id": 301,
		"clothing_ids": [101, 102, 0, 0, 0, 0],
		"contained_ids": [201, 202],
		"mounted_object_id": 0,
		"mount_contained_ids": [],
		"held_player_id": 0,
	}
	bar.update_from_entity(ed1_copy)
	_assert_true(bar.rebuild_count == r1, "EquipmentBar: identical state must skip rebuild")

	# Changed held_object_id -> rebuilds and reuses same StyleBoxFlat instance
	var ed2: Dictionary = ed1.duplicate(true)
	ed2["held_object_id"] = 302
	bar.update_from_entity(ed2)
	_assert_true(bar.rebuild_count == r1 + 1, "EquipmentBar: changed held_object_id triggers rebuild")
	_assert_true(bar._style_slot_active == style_before, "EquipmentBar: reuses cached StyleBoxFlat instance")

	bar.queue_free()


func _test_hud_stats_binder_no_duplicate_lineage_refresh() -> void:
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud._char_name = "Alice"
	hud._lineage_label.text = "INITIAL"

	# Same name -> should NOT overwrite _lineage_label.text
	HudStatsBinder.apply_local_entity_info(hud, {"name": "Alice", "age": 20.5})
	_assert_true(
		hud._lineage_label.text == "INITIAL",
		"HudStatsBinder: unchanged name must not trigger duplicate refresh_lineage"
	)

	# New name -> updates _char_name and refreshes lineage
	HudStatsBinder.apply_local_entity_info(hud, {"name": "Bob", "age": 21.0})
	_assert_true(
		hud._char_name == "Bob" and hud._lineage_label.text != "INITIAL",
		"HudStatsBinder: changed name refreshes lineage label"
	)

	hud.queue_free()


func _test_status_vignette_quantized_and_throttled() -> void:
	var vig: StatusVignette = StatusVignette.new()
	root.add_child(vig)

	# Normal state: no alerts, no redraw on repeated identical updates or _process
	vig.update_state(0.5, false, false, false)
	var base_redraws: int = vig.redraw_request_count
	vig.update_state(0.5, false, false, false)
	_assert_true(vig.redraw_request_count == base_redraws, "StatusVignette: identical state does not redraw")

	for _i: int in range(10):
		vig._process(0.05)
	_assert_true(vig.redraw_request_count == base_redraws, "StatusVignette: no alert state does not redraw in _process")

	# Crisis state: dying -> triggers redraw on state change, throttled to ~15Hz in _process
	vig.update_state(0.5, true, false, false)
	var crisis_start: int = vig.redraw_request_count
	_assert_true(crisis_start == base_redraws + 1, "StatusVignette: crisis transition queues redraw")

	# 10 frames * 0.016s = 0.16s -> at 15Hz (~0.066s interval), should redraw 2 times (not 10)
	for _j: int in range(10):
		vig._process(0.016)
	var pulse_redraws: int = vig.redraw_request_count - crisis_start
	_assert_true(
		pulse_redraws >= 1 and pulse_redraws <= 3,
		"StatusVignette: 15Hz throttle expected 1..3 redraws in 0.16s, got %d" % pulse_redraws
	)

	vig.queue_free()


func _test_ground_renderer_frame_budget() -> void:
	var gr: GroundRenderer = GroundRenderer.new()
	var holder: Node2D = Node2D.new()
	root.add_child(holder)
	gr.configure(holder)

	for cx: int in range(5):
		var grid: PackedByteArray = PackedByteArray()
		var _rg: int = grid.resize(1024)
		grid.fill(cx % 7)
		gr.update_chunk(Vector2i(cx, 0), grid, [], null)

	_assert_true(gr.get_dirty_halo_count() == 5, "GroundRenderer: 5 chunks marked dirty initially")
	var rebuilt1: int = gr._rebuild_dirty_chunks(null)
	_assert_true(rebuilt1 == 2, "GroundRenderer: _rebuild_dirty_chunks caps at 2 chunks/frame, got %d" % rebuilt1)
	_assert_true(gr.get_dirty_halo_count() == 3, "GroundRenderer: 3 dirty chunks remain after frame 1")
	var rebuilt2: int = gr._rebuild_dirty_chunks(null)
	_assert_true(rebuilt2 == 2 and gr.get_dirty_halo_count() == 1, "GroundRenderer: 1 dirty chunk remains after frame 2")
	var rebuilt3: int = gr._rebuild_dirty_chunks(null)
	_assert_true(rebuilt3 == 1 and gr.get_dirty_halo_count() == 0, "GroundRenderer: all dirty chunks flushed after frame 3")
	_assert_true(
		gr._halo_scratch_buf.size() == GroundRenderer.HALO_SIZE * GroundRenderer.HALO_SIZE,
		"GroundRenderer: reuses persistent HALO_SIZE*HALO_SIZE scratch buffer"
	)
	_assert_true(
		gr.get_halo_biome_at(Vector2i(0, 0), 33, 5) == 1,
		"GroundRenderer: right halo of (0,0) reflects neighbor (1,0) biome 1"
	)

	gr.clear()
	holder.queue_free()


func _test_layered_object_view_facing_cache() -> void:
	var lv: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv)

	var c0: int = lv.facing_sync_count
	lv.set_facing_flipped(true)
	var c1: int = lv.facing_sync_count
	_assert_true(c1 == c0 + 1, "LayeredObjectView: first set_facing_flipped(true) syncs once")

	lv.set_facing_flipped(true)
	_assert_true(lv.facing_sync_count == c1, "LayeredObjectView: repeated set_facing_flipped(true) short-circuits")

	lv.set_facing_flipped(false)
	_assert_true(lv.facing_sync_count == c1 + 1, "LayeredObjectView: changing flip back to false syncs again")

	lv.queue_free()
