class_name SpeechBubbleView
extends Node2D
## Rounded walnut speech bubble card with bottom triangle tail, auto-wrapping label, and dynamic duration.

const MAX_BUBBLE_WIDTH: float = 240.0
const MIN_BUBBLE_WIDTH: float = 52.0
const PAD_X: float = 10.0
const PAD_Y: float = 5.0
const TAIL_HEIGHT: float = 6.0
const BG_COLOR: Color = Color(0.16, 0.11, 0.08, 0.86)
const BORDER_COLOR: Color = Color(0.58, 0.44, 0.28, 0.92)
const CURSE_BORDER_COLOR: Color = Color(0.88, 0.30, 0.26, 0.95)
const NORMAL_TEXT_COLOR: Color = Color(1.0, 0.94, 0.78, 1.0)
const CURSE_TEXT_COLOR: Color = Color(0.95, 0.38, 0.34, 1.0)

var panel: PanelContainer = null
var label: Label = null
var _style: StyleBoxFlat = null
var _panel_rect: Rect2 = Rect2()
var _is_curse: bool = false
var _font: Font = null


static func compute_duration(text: String) -> float:
	return clampf(3.0 + float(text.length()) * 0.08, 3.5, 7.0)


func _init(world_font: Font) -> void:
	name = "SpeechBubble"
	z_index = 25
	visible = false
	_font = world_font

	_style = StyleBoxFlat.new()
	_style.bg_color = BG_COLOR
	_style.border_color = BORDER_COLOR
	_style.set_border_width_all(1)
	_style.set_corner_radius_all(8)
	_style.shadow_color = Color(0.0, 0.0, 0.0, 0.35)
	_style.shadow_size = 3
	_style.shadow_offset = Vector2(0.0, 2.0)

	panel = PanelContainer.new()
	panel.name = "BubbleCard"
	panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
	panel.add_theme_stylebox_override("panel", _style)
	add_child(panel)

	label = Label.new()
	label.name = "BubbleLabel"
	label.position = Vector2(-125.0, -148.0)
	label.custom_minimum_size = Vector2(MAX_BUBBLE_WIDTH, 22.0)
	label.size = Vector2(MAX_BUBBLE_WIDTH, 22.0)
	label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	label.vertical_alignment = VERTICAL_ALIGNMENT_BOTTOM
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	label.grow_vertical = Control.GROW_DIRECTION_BEGIN
	label.mouse_filter = Control.MOUSE_FILTER_IGNORE
	if world_font != null:
		label.add_theme_font_override("font", world_font)
	label.add_theme_font_size_override("font_size", 14)
	label.add_theme_constant_override("outline_size", 2)
	label.add_theme_color_override("font_outline_color", Color(0.0, 0.0, 0.0, 0.72))
	label.visible = false
	add_child(label)


func set_content(text: String, is_curse: bool = false) -> void:
	_is_curse = is_curse
	label.text = text.substr(0, 48) + "..." if text.length() > 48 else text
	label.add_theme_color_override("font_color", CURSE_TEXT_COLOR if is_curse else NORMAL_TEXT_COLOR)
	_style.border_color = CURSE_BORDER_COLOR if is_curse else BORDER_COLOR
	modulate.a = 1.0
	label.visible = true
	visible = true
	sync_card_layout()


func hide_bubble() -> void:
	visible = false
	label.visible = false
	modulate.a = 1.0


func set_fade_alpha(alpha: float) -> void:
	modulate.a = clampf(alpha, 0.0, 1.0)


func sync_card_layout() -> void:
	if label == null or panel == null:
		return
	var text_w: float = MAX_BUBBLE_WIDTH
	if _font != null and label.text != "":
		var measured: Vector2 = _font.get_string_size(label.text, HORIZONTAL_ALIGNMENT_LEFT, -1, 14)
		text_w = clampf(measured.x + 8.0, MIN_BUBBLE_WIDTH, MAX_BUBBLE_WIDTH)
	var label_h: float = maxf(label.size.y, maxf(label.get_combined_minimum_size().y, 22.0))
	var card_w: float = text_w + PAD_X * 2.0
	var card_h: float = label_h + PAD_Y * 2.0
	var center_x: float = label.position.x + MAX_BUBBLE_WIDTH * 0.5
	_panel_rect = Rect2(center_x - card_w * 0.5, label.position.y - PAD_Y, card_w, card_h)
	panel.position = _panel_rect.position
	panel.size = _panel_rect.size
	queue_redraw()


func _draw() -> void:
	if not visible or _panel_rect.size.x <= 0.0:
		return
	var cx: float = _panel_rect.position.x + _panel_rect.size.x * 0.5
	var by: float = _panel_rect.position.y + _panel_rect.size.y - 1.0
	var border_col: Color = CURSE_BORDER_COLOR if _is_curse else BORDER_COLOR
	var tail: PackedVector2Array = PackedVector2Array([
		Vector2(cx - 5.0, by),
		Vector2(cx + 5.0, by),
		Vector2(cx, by + TAIL_HEIGHT),
	])
	draw_polygon(tail, PackedColorArray([BG_COLOR, BG_COLOR, BG_COLOR]))
	draw_line(Vector2(cx - 5.0, by), Vector2(cx, by + TAIL_HEIGHT), border_col, 1.4, true)
	draw_line(Vector2(cx + 5.0, by), Vector2(cx, by + TAIL_HEIGHT), border_col, 1.4, true)
