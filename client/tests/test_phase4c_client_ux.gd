extends SceneTree
## Phase 4C headless tests: EntityView overhead label, Main focus/click queue, WorldView chunked hydration & culling.

const EntityViewScript := preload("res://scripts/world/entity_view.gd")
const WorldViewScript := preload("res://scripts/world/world_view.gd")
const MainScript := preload("res://scripts/main.gd")

var _failed: bool = false
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_entity_view_labels()
	_test_main_focus_and_click_queue()
	_test_world_view_chunked_hydration_and_culling()
	if _failed:
		quit(1)
		return true
	print("PHASE4C_CLIENT_UX_OK")
	quit(0)
	return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failed = true
		push_error("ASSERT FAILED: " + msg)


func _test_entity_view_labels() -> void:
	var ev: EntityViewScript = EntityViewScript.new()
	ev.entity_id = 7
	ev.update_from_delta({"entity_id": 7, "x": 0.0, "y": 0.0, "name": "", "cursed": false}, null)
	_assert(not ev._name_label.visible, "empty name must hide _name_label")
	_assert(ev._name_label.position.y == -112.0, "_name_label must sit above head at y=-112")
	_assert(ev._name_label.z_index == 20, "_name_label z_index must be 20")
	_assert(ev._bubble_label.position.y == -142.0, "_bubble_label must sit above name at y=-142")
	_assert(ev._bubble_label.grow_vertical == Control.GROW_DIRECTION_BEGIN, "_bubble_label must grow upward")

	ev.update_from_delta({"entity_id": 7, "x": 0.0, "y": 0.0, "name": "ALICE@EXAMPLE", "cursed": false}, null)
	_assert(ev._name_label.visible, "non-empty name must show _name_label")
	_assert(ev._name_label.text == "ALICE@EXAMPLE", "must not strip @ in client display")

	ev.update_from_delta({"entity_id": 7, "x": 0.0, "y": 0.0, "name": "", "cursed": true}, null)
	_assert(ev._name_label.visible and ev._name_label.text == "[诅咒]", "cursed unnamed must show [诅咒] only")
	ev.free()


func _test_main_focus_and_click_queue() -> void:
	var main_node: Node2D = MainScript.new()
	root.add_child(main_node)
	main_node.set("_force_input_ready", true)

	var wv: WorldViewScript = main_node.get("world_view")
	_assert(wv != null, "main_node.world_view must be initialized after _ready()")
	if wv != null:
		wv.local_entity_id = 1
		wv.apply_entity_delta({"entities": [{"entity_id": 1, "x": 0.0, "y": 0.0}]})

	# Focus isolation: focused LineEdit blocks gameplay movement input
	var le: LineEdit = LineEdit.new()
	root.add_child(le)
	le.grab_focus()
	_assert(bool(main_node.call("_has_text_focus")), "LineEdit focus must be detected")
	_assert(not bool(main_node.call("_can_accept_gameplay_input")), "text focus must block gameplay input")
	le.release_focus()
	le.free()

	# Click-to-move queue & abort on stuck
	var _r: Variant = main_node.call("_build_click_path", Vector2i(0, 0), Vector2i(3, 0))
	var q: Array = main_node.get("_click_path_queue")
	_assert(q.size() == 3, "click path from (0,0) to (3,0) must have 3 steps")
	_r = main_node.call("_clear_click_path")
	var q2: Array = main_node.get("_click_path_queue")
	_assert(q2.is_empty(), "clear_click_path must empty queue")

	# Device-adaptive FPS calculation
	_assert(int(main_node.call("_compute_target_fps", 144.0, "NVIDIA GeForce RTX 4070")) == 144, "hardware GPU must use native 144Hz")
	_assert(int(main_node.call("_compute_target_fps", 120.0, "llvmpipe (LLVM 21.1.8)")) == 60, "llvmpipe must cap at 60 FPS")
	_assert(int(main_node.call("_compute_target_fps", -1.0, "")) == 60, "headless/unknown refresh must fallback to 60")
	main_node.free()


func _test_world_view_chunked_hydration_and_culling() -> void:
	var wv: WorldViewScript = WorldViewScript.new()
	root.add_child(wv)
	wv.local_entity_id = 1

	# Small incremental update (<=16) applies synchronously
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 1, "y": 1, "object_id": 33}]})
	_assert(wv._hydration_queue.pending_count() == 0, "small delta must apply synchronously")
	_assert(wv._tile_nodes.has(Vector2i(1, 1)), "small delta tile node must exist immediately")

	# Large chunk (>16 tiles) queues into hydration queue & deduplicates by Vector2i
	var big_tiles: Array = []
	for i: int in range(40):
		big_tiles.append({"x": i % 32, "y": int(i / 32), "object_id": 33})
	big_tiles.append({"x": 0, "y": 0, "object_id": 34})
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": big_tiles})
	_assert(wv._hydration_queue.pending_count() == 40, "40 unique coords must be queued after dedup")

	wv._process(0.016)
	_assert(wv._hydration_queue.pending_count() == 8, "first frame must drain 32 jobs leaving 8")
	wv._process(0.016)
	_assert(wv._hydration_queue.pending_count() == 0, "second frame must drain remaining 8 jobs")

	# Culling chunk (0,0) when player moves to chunk (3,0) (Chebyshev dist 3 > 2)
	var far_tiles: Array = []
	for i: int in range(20):
		far_tiles.append({"x": 96 + i, "y": 0, "object_id": 33})
	wv.apply_chunk_delta({"chunk_x": 3, "chunk_y": 0, "tiles": far_tiles})
	wv.apply_entity_delta({"entities": [{"entity_id": 1, "x": 96.0, "y": 0.0}]})
	_assert(not wv._hydrated_chunks.has(Vector2i(0, 0)), "chunk (0,0) must be culled at dist 3")
	_assert(not wv._tile_nodes.has(Vector2i(1, 1)), "culled chunk tile nodes must be freed")

	# Returning to (0,0) re-hydrates when server re-pushes ChunkDeltaBatch
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 1, "y": 1, "object_id": 33}]})
	_assert(wv._hydrated_chunks.has(Vector2i(0, 0)), "returning to (0,0) must re-hydrate chunk")
	_assert(wv._tile_nodes.has(Vector2i(1, 1)), "returning to (0,0) must restore tile node")

	wv.clear_world()
	_assert(wv._hydration_queue.pending_count() == 0, "clear_world must leave 0 pending jobs")
	wv.free()
