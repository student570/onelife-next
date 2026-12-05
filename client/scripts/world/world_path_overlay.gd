class_name WorldPathOverlay
extends Node2D
## Draws dotted click-to-move path nodes, goal rings, and a short 0.25s click ripple.

const TILE_SIZE: float = 48.0
const RIPPLE_DURATION_SEC: float = 0.25
const COLOR_DOT: Color = Color(1.0, 0.96, 0.82, 0.72)
const COLOR_DOT_OUTLINE: Color = Color(0.18, 0.12, 0.06, 0.55)
const COLOR_MOVE_GOAL: Color = Color(1.0, 0.95, 0.78, 0.92)
const COLOR_ACTION_OUTER: Color = Color(0.32, 0.88, 0.68, 0.92)
const COLOR_ACTION_INNER: Color = Color(1.0, 0.68, 0.24, 0.95)

var _path: Array[Vector2i] = []
var _has_pending_action: bool = false
var _ripple_tile: Vector2i = Vector2i.ZERO
var _ripple_elapsed: float = -1.0


func _init() -> void:
	name = "PathOverlay"
	z_index = -4
	set_process(false)


func _ready() -> void:
	if _ripple_elapsed < 0.0:
		set_process(false)


func set_path(path: Array[Vector2i], has_pending_action: bool = false) -> void:
	_path = path.duplicate()
	_has_pending_action = has_pending_action
	if not _path.is_empty():
		_ripple_tile = _path[_path.size() - 1]
		_ripple_elapsed = 0.0
		set_process(true)
	else:
		_ripple_elapsed = -1.0
		set_process(false)
	queue_redraw()


func advance_to_tile(tile: Vector2i) -> void:
	if _path.is_empty():
		return
	var idx: int = _path.find(tile)
	if idx < 0:
		return
	if idx >= _path.size() - 1:
		_path.clear()
		_has_pending_action = false
	else:
		_path = _path.slice(idx + 1)
	queue_redraw()


func clear_path() -> void:
	if _path.is_empty() and _ripple_elapsed < 0.0:
		return
	_path.clear()
	_has_pending_action = false
	_ripple_elapsed = -1.0
	set_process(false)
	queue_redraw()


func get_path_nodes() -> Array[Vector2i]:
	return _path.duplicate()


func has_active_path() -> bool:
	return not _path.is_empty()


func has_pending_action() -> bool:
	return _has_pending_action


func is_ripple_active() -> bool:
	return _ripple_elapsed >= 0.0 and _ripple_elapsed < RIPPLE_DURATION_SEC


func _process(delta: float) -> void:
	if _ripple_elapsed < 0.0:
		set_process(false)
		return
	_ripple_elapsed += delta
	if _ripple_elapsed >= RIPPLE_DURATION_SEC:
		_ripple_elapsed = -1.0
		set_process(false)
	queue_redraw()


func _tile_center(tile: Vector2i) -> Vector2:
	return Vector2(float(tile.x), -float(tile.y)) * TILE_SIZE


func _draw() -> void:
	var count: int = _path.size()
	if count > 0:
		for i: int in range(count - 1):
			var p: Vector2 = _tile_center(_path[i])
			draw_circle(p, 4.5, COLOR_DOT_OUTLINE)
			draw_circle(p, 3.0, COLOR_DOT)
		var goal_pos: Vector2 = _tile_center(_path[count - 1])
		if _has_pending_action:
			draw_arc(goal_pos, 15.0, 0.0, TAU, 24, COLOR_ACTION_OUTER, 2.2, true)
			draw_arc(goal_pos, 9.0, 0.0, TAU, 20, COLOR_ACTION_INNER, 2.0, true)
		else:
			draw_arc(goal_pos, 13.0, 0.0, TAU, 24, COLOR_MOVE_GOAL, 2.2, true)
			draw_circle(goal_pos, 3.2, COLOR_MOVE_GOAL)
	if _ripple_elapsed >= 0.0 and _ripple_elapsed < RIPPLE_DURATION_SEC:
		var t: float = clampf(_ripple_elapsed / RIPPLE_DURATION_SEC, 0.0, 1.0)
		var r: float = lerpf(8.0, 26.0, t)
		var base_c: Color = COLOR_ACTION_OUTER if _has_pending_action else COLOR_MOVE_GOAL
		draw_arc(_tile_center(_ripple_tile), r, 0.0, TAU, 24, Color(base_c.r, base_c.g, base_c.b, (1.0 - t) * 0.75), 1.8, true)
