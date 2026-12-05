class_name StatusVignette
extends Control
## Full-screen non-blocking physiological crisis vignette + horizontal temperature gradient gauge component.

const TEMP_COLD_THRESHOLD: float = 0.25
const TEMP_HOT_THRESHOLD: float = 0.75
const TEMP_EXTREME_COLD: float = 0.12
const TEMP_EXTREME_HOT: float = 0.88
const PULSE_REDRAW_INTERVAL: float = 1.0 / 15.0

var _temperature: float = 0.5
var _is_dying: bool = false
var _is_bleeding: bool = false
var _is_fever: bool = false
var _is_hungry: bool = false
var _pulse_time: float = 0.0
var _pulse_redraw_accum: float = 0.0
var _last_state_key: String = ""
var _had_active_crisis: bool = false
var _is_headless: bool = false
var redraw_request_count: int = 0


class TempGauge:
	extends Control

	var temperature: float = 0.5
	var _grad_tex: GradientTexture2D = null

	func _init() -> void:
		custom_minimum_size = Vector2(180.0, 12.0)
		mouse_filter = Control.MOUSE_FILTER_IGNORE
		var g: Gradient = Gradient.new()
		g.offsets = PackedFloat32Array([0.0, 0.28, 0.50, 0.72, 1.0])
		g.colors = PackedColorArray([
			Color(0.32, 0.68, 1.0, 1.0),
			Color(0.55, 0.82, 0.96, 1.0),
			Color(0.54, 0.84, 0.56, 1.0),
			Color(0.95, 0.68, 0.24, 1.0),
			Color(0.96, 0.34, 0.22, 1.0),
		])
		_grad_tex = GradientTexture2D.new()
		_grad_tex.gradient = g
		_grad_tex.width = 128
		_grad_tex.height = 8
		_grad_tex.fill_from = Vector2(0.0, 0.5)
		_grad_tex.fill_to = Vector2(1.0, 0.5)

	func set_temperature(temp: float) -> void:
		var clamped: float = clampf(temp, 0.0, 1.0)
		if absf(clamped - temperature) < 0.005:
			return
		temperature = clamped
		queue_redraw()

	func _draw() -> void:
		var rect: Rect2 = Rect2(Vector2.ZERO, size)
		if rect.size.x <= 4.0 or rect.size.y <= 2.0:
			return
		if _grad_tex != null:
			draw_texture_rect(_grad_tex, rect, false)
		draw_rect(rect, Color(0.85, 0.61, 0.22, 0.80), false, 1.0)
		# Center ideal mark
		var mid_x: float = rect.size.x * 0.5
		draw_line(Vector2(mid_x, 0.0), Vector2(mid_x, rect.size.y), Color(0.12, 0.09, 0.06, 0.65), 1.0)
		# Current temperature needle
		var tx: float = clampf(temperature, 0.0, 1.0) * rect.size.x
		draw_rect(Rect2(Vector2(tx - 2.0, -1.0), Vector2(4.0, rect.size.y + 2.0)), UiTheme.COLOR_CREAM, true)
		draw_rect(Rect2(Vector2(tx - 2.0, -1.0), Vector2(4.0, rect.size.y + 2.0)), Color(0.10, 0.07, 0.05, 0.9), false, 1.0)


static func create_temp_gauge() -> TempGauge:
	return TempGauge.new()


func _init() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	z_index = 15
	_is_headless = DisplayServer.get_name() == "headless"


func _ready() -> void:
	set_process(not _is_headless and visible and _is_pulsing_active())


func _is_extreme_temp() -> bool:
	return _temperature < TEMP_EXTREME_COLD or _temperature > TEMP_EXTREME_HOT


func _is_pulsing_active() -> bool:
	return _is_dying or _is_bleeding or _is_fever or (_is_hungry and not _is_dying) or _is_extreme_temp()


func _quantized_state_key(temp: float, is_dying: bool, is_bleeding: bool, is_fever: bool, is_hungry: bool) -> String:
	var temp_q: int = -1
	if temp < TEMP_COLD_THRESHOLD or temp > TEMP_HOT_THRESHOLD:
		temp_q = roundi(temp * 50.0)
	return "%d:%d:%d:%d:%d" % [
		temp_q,
		1 if is_dying else 0,
		1 if is_bleeding else 0,
		1 if is_fever else 0,
		1 if is_hungry else 0,
	]


func _request_redraw() -> void:
	redraw_request_count += 1
	if not _is_headless:
		queue_redraw()


func update_state(
	temperature: float,
	is_dying: bool,
	is_bleeding: bool,
	is_fever: bool = false,
	is_hungry: bool = false,
) -> void:
	var clamped_t: float = clampf(temperature, 0.0, 1.0)
	_temperature = clamped_t
	_is_dying = is_dying
	_is_bleeding = is_bleeding
	_is_fever = is_fever
	_is_hungry = is_hungry
	var active: bool = is_crisis_active()
	var pulsing: bool = _is_pulsing_active()
	set_process(not _is_headless and visible and pulsing)
	if not pulsing:
		_pulse_redraw_accum = 0.0
	var state_key: String = _quantized_state_key(clamped_t, is_dying, is_bleeding, is_fever, is_hungry)
	if state_key == _last_state_key:
		return
	_last_state_key = state_key
	if active or _had_active_crisis:
		_had_active_crisis = active
		_request_redraw()


func is_crisis_active() -> bool:
	return (
		_is_dying
		or _is_bleeding
		or _is_fever
		or _is_hungry
		or _temperature < TEMP_COLD_THRESHOLD
		or _temperature > TEMP_HOT_THRESHOLD
	)


func get_crisis_kind() -> String:
	if _is_dying:
		return "dying"
	if _is_bleeding:
		return "bleeding"
	if _is_fever:
		return "fever"
	if _temperature < TEMP_COLD_THRESHOLD:
		return "cold"
	if _temperature > TEMP_HOT_THRESHOLD:
		return "hot"
	if _is_hungry:
		return "hungry"
	return "normal"


func get_active_crises() -> PackedStringArray:
	var active: PackedStringArray = []
	if _is_dying:
		active.append("dying")
	if _is_bleeding:
		active.append("bleeding")
	if _is_fever:
		active.append("fever")
	if _is_hungry and not _is_dying:
		active.append("hungry")
	if _temperature < TEMP_COLD_THRESHOLD:
		active.append("cold")
	elif _temperature > TEMP_HOT_THRESHOLD:
		active.append("hot")
	return active


func reset() -> void:
	var was_active: bool = _had_active_crisis or is_crisis_active()
	_temperature = 0.5
	_is_dying = false
	_is_bleeding = false
	_is_fever = false
	_is_hungry = false
	_pulse_time = 0.0
	_pulse_redraw_accum = 0.0
	_last_state_key = ""
	_had_active_crisis = false
	set_process(false)
	if was_active:
		_request_redraw()


func _process(delta: float) -> void:
	if not visible or not is_crisis_active():
		_pulse_redraw_accum = 0.0
		return
	if not _is_pulsing_active():
		return
	_pulse_time += delta
	_pulse_redraw_accum += delta
	if _pulse_redraw_accum >= PULSE_REDRAW_INTERVAL:
		_pulse_redraw_accum = fmod(_pulse_redraw_accum, PULSE_REDRAW_INTERVAL)
		_request_redraw()


func _draw() -> void:
	if _is_headless or not visible or not is_crisis_active():
		return
	var sz: Vector2 = size
	if sz.x <= 8.0 or sz.y <= 8.0:
		return

	var pulse: float = 0.72 + 0.28 * sin(_pulse_time * 5.2)
	if _is_dying or _is_bleeding:
		var base_a: float = (0.40 if (_is_dying and _is_bleeding) else (0.34 if _is_dying else 0.22)) * pulse
		_draw_edge_glow(sz, Color(0.88, 0.14, 0.12, base_a), 58.0)

	if _is_fever:
		var fever_a: float = 0.28 * pulse
		_draw_edge_glow(sz, Color(0.98, 0.76, 0.14, fever_a), 52.0)

	if _is_hungry and not _is_dying:
		var hungry_pulse: float = 0.65 + 0.35 * sin(_pulse_time * 2.4)
		_draw_edge_glow(sz, Color(0.72, 0.42, 0.10, 0.22 * hungry_pulse), 44.0)

	var extreme_pulse: float = 0.72 + 0.28 * sin(_pulse_time * 4.2)
	if _temperature < TEMP_COLD_THRESHOLD:
		var cold_strength: float = clampf((TEMP_COLD_THRESHOLD - _temperature) / TEMP_COLD_THRESHOLD, 0.15, 1.0)
		var cold_mul: float = extreme_pulse if _temperature < TEMP_EXTREME_COLD else 1.0
		_draw_edge_glow(sz, Color(0.42, 0.78, 1.0, 0.26 * cold_strength * cold_mul), 48.0)
	elif _temperature > TEMP_HOT_THRESHOLD:
		var hot_strength: float = clampf((_temperature - TEMP_HOT_THRESHOLD) / (1.0 - TEMP_HOT_THRESHOLD), 0.15, 1.0)
		var hot_mul: float = extreme_pulse if _temperature > TEMP_EXTREME_HOT else 1.0
		_draw_edge_glow(sz, Color(1.0, 0.42, 0.16, 0.26 * hot_strength * hot_mul), 48.0)


func _draw_edge_glow(sz: Vector2, color: Color, thickness: float) -> void:
	var steps: int = 4
	for i: int in range(steps):
		var frac: float = 1.0 - float(i) / float(steps)
		var band: float = thickness * frac
		var col: Color = Color(color.r, color.g, color.b, color.a * (0.42 / float(steps)) * (float(i) + 1.0))
		draw_rect(Rect2(0.0, 0.0, sz.x, band), col, true)
		draw_rect(Rect2(0.0, sz.y - band, sz.x, band), col, true)
		draw_rect(Rect2(0.0, band, band, maxf(0.0, sz.y - band * 2.0)), col, true)
		draw_rect(Rect2(sz.x - band, band, band, maxf(0.0, sz.y - band * 2.0)), col, true)
