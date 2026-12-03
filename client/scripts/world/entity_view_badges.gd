class_name EntityViewBadges
extends RefCounted
## Emote & leader badge views, emote visual metadata, and overhead label layout for EntityView.

const EMOTE_ALIASES: Dictionary = {
	"angry": "mad",
	"smile": "happy",
	"cry": "sad",
	"frown": "sad",
	"surprised": "shock",
	"sick": "ill",
	"heart": "love",
	"shy": "blush",
}

const EMOTE_VISUALS: Dictionary = {
	"happy": {
		"label": "开心",
		"bg": Color(0.98, 0.82, 0.24, 0.95),
		"border": Color(1.0, 0.95, 0.66, 1.0),
		"text": Color(0.20, 0.12, 0.02, 1.0),
		"accent": Color(0.24, 0.14, 0.02, 1.0),
		"motion": "bounce",
	},
	"joy": {
		"label": "喜悦",
		"bg": Color(1.0, 0.72, 0.22, 0.95),
		"border": Color(1.0, 0.93, 0.58, 1.0),
		"text": Color(0.22, 0.10, 0.02, 1.0),
		"accent": Color(0.26, 0.12, 0.02, 1.0),
		"motion": "bounce",
	},
	"love": {
		"label": "喜爱",
		"bg": Color(0.94, 0.34, 0.52, 0.95),
		"border": Color(1.0, 0.78, 0.86, 1.0),
		"text": Color(1.0, 0.96, 0.98, 1.0),
		"accent": Color(1.0, 0.92, 0.95, 1.0),
		"motion": "bounce",
	},
	"mad": {
		"label": "生气",
		"bg": Color(0.86, 0.22, 0.20, 0.95),
		"border": Color(1.0, 0.68, 0.58, 1.0),
		"text": Color(1.0, 0.95, 0.92, 1.0),
		"accent": Color(1.0, 0.88, 0.40, 1.0),
		"motion": "shake",
	},
	"shock": {
		"label": "惊讶",
		"bg": Color(0.94, 0.56, 0.16, 0.95),
		"border": Color(1.0, 0.86, 0.56, 1.0),
		"text": Color(1.0, 0.98, 0.92, 1.0),
		"accent": Color(1.0, 0.96, 0.78, 1.0),
		"motion": "shake",
	},
	"sad": {
		"label": "伤心",
		"bg": Color(0.28, 0.50, 0.82, 0.95),
		"border": Color(0.72, 0.86, 1.0, 1.0),
		"text": Color(0.96, 0.98, 1.0, 1.0),
		"accent": Color(0.74, 0.92, 1.0, 1.0),
		"motion": "float",
	},
	"ill": {
		"label": "生病",
		"bg": Color(0.36, 0.66, 0.38, 0.95),
		"border": Color(0.78, 0.94, 0.76, 1.0),
		"text": Color(0.96, 1.0, 0.96, 1.0),
		"accent": Color(0.92, 1.0, 0.74, 1.0),
		"motion": "sway",
	},
	"wink": {
		"label": "眨眼",
		"bg": Color(0.58, 0.40, 0.86, 0.95),
		"border": Color(0.88, 0.78, 1.0, 1.0),
		"text": Color(0.98, 0.96, 1.0, 1.0),
		"accent": Color(1.0, 0.92, 0.56, 1.0),
		"motion": "float",
	},
	"blush": {
		"label": "害羞",
		"bg": Color(0.95, 0.54, 0.64, 0.95),
		"border": Color(1.0, 0.84, 0.88, 1.0),
		"text": Color(1.0, 0.96, 0.98, 1.0),
		"accent": Color(1.0, 0.86, 0.90, 1.0),
		"motion": "float",
	},
}


class EmoteBadgeView extends Node2D:
	var emote_key: String = ""
	var bg_color: Color = Color(0.98, 0.82, 0.24, 0.95)
	var border_color: Color = Color(1.0, 0.95, 0.66, 1.0)
	var accent_color: Color = Color(0.24, 0.14, 0.02, 1.0)
	var label: Label = null
	var _pill_style: StyleBoxFlat = null

	func _init(world_font: Font) -> void:
		name = "EmoteBadge"
		z_index = 22
		visible = false
		_pill_style = StyleBoxFlat.new()
		_pill_style.corner_radius_top_left = 12
		_pill_style.corner_radius_top_right = 12
		_pill_style.corner_radius_bottom_left = 12
		_pill_style.corner_radius_bottom_right = 12
		_pill_style.border_width_left = 2
		_pill_style.border_width_right = 2
		_pill_style.border_width_top = 2
		_pill_style.border_width_bottom = 2
		_pill_style.shadow_color = Color(0.0, 0.0, 0.0, 0.35)
		_pill_style.shadow_size = 3
		_pill_style.shadow_offset = Vector2(0.0, 2.0)

		label = Label.new()
		label.name = "EmoteLabel"
		label.position = Vector2(-10.0, -29.0)
		label.custom_minimum_size = Vector2(52.0, 24.0)
		label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		label.mouse_filter = Control.MOUSE_FILTER_IGNORE
		label.add_theme_font_override("font", world_font)
		label.add_theme_font_size_override("font_size", 12)
		label.add_theme_constant_override("outline_size", 2)
		label.add_theme_color_override("font_outline_color", Color(0.0, 0.0, 0.0, 0.45))
		add_child(label)

	func apply_emote(key: String, meta: Dictionary) -> void:
		emote_key = key
		bg_color = meta.get("bg", Color(0.98, 0.82, 0.24, 0.95))
		border_color = meta.get("border", Color(1.0, 0.95, 0.66, 1.0))
		accent_color = meta.get("accent", Color(0.24, 0.14, 0.02, 1.0))
		var text_col: Color = meta.get("text", Color(0.20, 0.12, 0.02, 1.0))
		_pill_style.bg_color = bg_color
		_pill_style.border_color = border_color
		if label != null:
			label.text = str(meta.get("label", key))
			label.add_theme_color_override("font_color", text_col)
		queue_redraw()

	func _draw() -> void:
		if _pill_style != null:
			_pill_style.draw(get_canvas_item(), Rect2(-44.0, -30.0, 88.0, 26.0))
		var tail: PackedVector2Array = PackedVector2Array([
			Vector2(-5.0, -5.0), Vector2(5.0, -5.0), Vector2(0.0, 1.0),
		])
		draw_polygon(tail, PackedColorArray([bg_color, bg_color, bg_color]))
		draw_line(Vector2(-5.0, -5.0), Vector2(0.0, 1.0), border_color, 1.6, true)
		draw_line(Vector2(5.0, -5.0), Vector2(0.0, 1.0), border_color, 1.6, true)
		_draw_emote_icon(Vector2(-24.0, -17.0))

	func _draw_emote_icon(c: Vector2) -> void:
		if emote_key == "happy":
			draw_arc(c, 7.5, 0.0, TAU, 24, accent_color, 1.6, true)
			draw_circle(c + Vector2(-2.6, -2.0), 1.2, accent_color)
			draw_circle(c + Vector2(2.6, -2.0), 1.2, accent_color)
			draw_arc(c + Vector2(0.0, 0.4), 4.0, 0.25, PI - 0.25, 12, accent_color, 1.6, true)
		elif emote_key == "joy":
			draw_arc(c, 7.5, 0.0, TAU, 24, accent_color, 1.6, true)
			draw_arc(c + Vector2(-2.8, -1.2), 2.0, PI + 0.25, TAU - 0.25, 8, accent_color, 1.5, true)
			draw_arc(c + Vector2(2.8, -1.2), 2.0, PI + 0.25, TAU - 0.25, 8, accent_color, 1.5, true)
			draw_arc(c + Vector2(0.0, 0.5), 4.4, 0.15, PI - 0.15, 12, accent_color, 1.8, true)
		elif emote_key == "love":
			draw_circle(c + Vector2(-3.2, -1.8), 3.6, accent_color)
			draw_circle(c + Vector2(3.2, -1.8), 3.6, accent_color)
			var heart_pts: PackedVector2Array = PackedVector2Array([
				c + Vector2(-6.5, -0.5), c + Vector2(6.5, -0.5), c + Vector2(0.0, 6.8),
			])
			draw_polygon(heart_pts, PackedColorArray([accent_color, accent_color, accent_color]))
		elif emote_key == "mad":
			draw_arc(c + Vector2(-3.6, -3.6), 3.0, 0.1, (PI * 0.5) - 0.1, 8, accent_color, 1.8, true)
			draw_arc(c + Vector2(3.6, -3.6), 3.0, (PI * 0.5) + 0.1, PI - 0.1, 8, accent_color, 1.8, true)
			draw_arc(c + Vector2(3.6, 3.6), 3.0, PI + 0.1, PI + (PI * 0.5) - 0.1, 8, accent_color, 1.8, true)
			draw_arc(c + Vector2(-3.6, 3.6), 3.0, PI + (PI * 0.5) + 0.1, TAU - 0.1, 8, accent_color, 1.8, true)
		elif emote_key == "shock":
			draw_line(c + Vector2(0.0, -6.5), c + Vector2(0.0, 1.6), accent_color, 2.6, true)
			draw_circle(c + Vector2(0.0, 5.2), 1.6, accent_color)
		elif emote_key == "sad":
			var drop_pts: PackedVector2Array = PackedVector2Array([
				c + Vector2(0.0, -7.2), c + Vector2(4.8, 1.2), c + Vector2(-4.8, 1.2),
			])
			draw_polygon(drop_pts, PackedColorArray([accent_color, accent_color, accent_color]))
			draw_circle(c + Vector2(0.0, 2.0), 4.8, accent_color)
		elif emote_key == "ill":
			draw_arc(c, 7.5, 0.0, TAU, 24, accent_color, 1.5, true)
			draw_line(c + Vector2(-4.0, -3.2), c + Vector2(-1.4, -0.6), accent_color, 1.5, true)
			draw_line(c + Vector2(-1.4, -3.2), c + Vector2(-4.0, -0.6), accent_color, 1.5, true)
			draw_line(c + Vector2(1.4, -3.2), c + Vector2(4.0, -0.6), accent_color, 1.5, true)
			draw_line(c + Vector2(4.0, -3.2), c + Vector2(1.4, -0.6), accent_color, 1.5, true)
			draw_line(c + Vector2(-3.5, 3.0), c + Vector2(-1.2, 1.8), accent_color, 1.4, true)
			draw_line(c + Vector2(-1.2, 1.8), c + Vector2(1.2, 3.2), accent_color, 1.4, true)
			draw_line(c + Vector2(1.2, 3.2), c + Vector2(3.5, 2.0), accent_color, 1.4, true)
		elif emote_key == "wink":
			draw_arc(c, 7.5, 0.0, TAU, 24, accent_color, 1.6, true)
			draw_circle(c + Vector2(-2.6, -2.0), 1.2, accent_color)
			draw_line(c + Vector2(1.4, -2.0), c + Vector2(4.2, -2.0), accent_color, 1.6, true)
			draw_arc(c + Vector2(0.0, 0.5), 4.0, 0.25, PI - 0.25, 12, accent_color, 1.6, true)
		elif emote_key == "blush":
			draw_arc(c, 7.5, 0.0, TAU, 24, accent_color, 1.6, true)
			draw_circle(c + Vector2(-2.6, -2.2), 1.1, accent_color)
			draw_circle(c + Vector2(2.6, -2.2), 1.1, accent_color)
			draw_circle(c + Vector2(-4.4, 0.6), 1.7, Color(1.0, 0.36, 0.48, 0.9))
			draw_circle(c + Vector2(4.4, 0.6), 1.7, Color(1.0, 0.36, 0.48, 0.9))
			draw_arc(c + Vector2(0.0, 1.0), 3.0, 0.35, PI - 0.35, 10, accent_color, 1.4, true)
		else:
			draw_circle(c, 4.5, accent_color)


class LeaderBadgeView extends Node2D:
	var mode: String = ""
	var target_leader_id: int = 0
	var label: Label = null
	var _pill_style: StyleBoxFlat = null

	func _init(world_font: Font) -> void:
		name = "LeaderBadge"
		z_index = 21
		visible = false
		_pill_style = StyleBoxFlat.new()
		_pill_style.corner_radius_top_left = 9
		_pill_style.corner_radius_top_right = 9
		_pill_style.corner_radius_bottom_left = 9
		_pill_style.corner_radius_bottom_right = 9
		_pill_style.border_width_left = 1
		_pill_style.border_width_right = 1
		_pill_style.border_width_top = 1
		_pill_style.border_width_bottom = 1

		label = Label.new()
		label.name = "LeaderBadgeLabel"
		label.position = Vector2(-14.0, -19.0)
		label.custom_minimum_size = Vector2(56.0, 18.0)
		label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
		label.mouse_filter = Control.MOUSE_FILTER_IGNORE
		label.add_theme_font_override("font", world_font)
		label.add_theme_font_size_override("font_size", 10)
		label.add_theme_constant_override("outline_size", 2)
		label.add_theme_color_override("font_outline_color", Color(0.0, 0.0, 0.0, 0.65))
		add_child(label)

	func apply_state(new_mode: String, lid: int) -> void:
		mode = new_mode
		target_leader_id = lid
		if mode == "leader":
			_pill_style.bg_color = Color(0.32, 0.22, 0.04, 0.90)
			_pill_style.border_color = Color(1.0, 0.84, 0.28, 1.0)
			label.text = "领袖"
			label.add_theme_color_override("font_color", Color(1.0, 0.92, 0.56, 1.0))
			visible = true
		elif mode == "follower":
			_pill_style.bg_color = Color(0.10, 0.22, 0.36, 0.88)
			_pill_style.border_color = Color(0.56, 0.82, 1.0, 0.95)
			label.text = "追随 #%d" % lid
			label.add_theme_color_override("font_color", Color(0.86, 0.95, 1.0, 1.0))
			visible = true
		else:
			label.text = ""
			visible = false
		queue_redraw()

	func _draw() -> void:
		if not visible or _pill_style == null:
			return
		_pill_style.draw(get_canvas_item(), Rect2(-42.0, -20.0, 84.0, 19.0))
		var ic: Vector2 = Vector2(-27.0, -10.5)
		if mode == "leader":
			var gold: Color = Color(1.0, 0.84, 0.24, 1.0)
			var crown_pts: PackedVector2Array = PackedVector2Array([
				ic + Vector2(-6.5, 4.0), ic + Vector2(-7.5, -3.5), ic + Vector2(-3.2, 0.2),
				ic + Vector2(0.0, -5.0), ic + Vector2(3.2, 0.2), ic + Vector2(7.5, -3.5),
				ic + Vector2(6.5, 4.0),
			])
			var cols: PackedColorArray = PackedColorArray()
			for _i: int in range(crown_pts.size()):
				cols.append(gold)
			draw_polygon(crown_pts, cols)
		elif mode == "follower":
			var flag_col: Color = Color(0.68, 0.90, 1.0, 1.0)
			draw_line(ic + Vector2(-3.5, 5.0), ic + Vector2(-3.5, -5.0), flag_col, 1.6, true)
			var pennant: PackedVector2Array = PackedVector2Array([
				ic + Vector2(-3.0, -5.0), ic + Vector2(5.5, -2.0), ic + Vector2(-3.0, 1.2),
			])
			draw_polygon(pennant, PackedColorArray([flag_col, flag_col, flag_col]))


static func normalize_emote_key(raw_emote: String) -> String:
	var cleaned: String = raw_emote.strip_edges().to_lower()
	if cleaned.begins_with("/"):
		cleaned = cleaned.substr(1)
	if cleaned == "":
		return ""
	if EMOTE_ALIASES.has(cleaned):
		return str(EMOTE_ALIASES[cleaned])
	return cleaned


static func update_emote_animation(
	emote_badge: Node2D,
	last_emote: String,
	emote_base_pos: Vector2,
	elapsed: float,
) -> void:
	if emote_badge == null or not emote_badge.visible:
		return
	var sc: float = 1.0
	if elapsed < 0.28:
		var t: float = clampf(elapsed / 0.28, 0.0, 1.0)
		sc = lerpf(0.55, 1.0, t) + sin(t * PI) * 0.24
	var meta: Dictionary = EMOTE_VISUALS.get(last_emote, {})
	var motion: String = str(meta.get("motion", "float"))
	var off: Vector2 = Vector2.ZERO
	if motion == "bounce":
		off.y = -absf(sin(elapsed * 5.2)) * 4.5
	elif motion == "shake":
		var amp: float = 4.0 if elapsed < 0.6 else 1.4
		off.x = sin(elapsed * 34.0) * amp
	elif motion == "sway":
		off.x = sin(elapsed * 3.5) * 2.5
		off.y = cos(elapsed * 3.5) * 1.5
	else:
		off.y = sin(elapsed * 2.8) * 2.2
	emote_badge.scale = Vector2(sc, sc)
	emote_badge.position = emote_base_pos + off


static func update_label_offsets(ev: EntityView, render_age: float, is_mounted: bool) -> void:
	var eff_age: float = ev._render_age if render_age < 0.0 else render_age
	var eff_mounted: bool = (ev._cached_mounted_id > 0) if render_age < 0.0 else is_mounted
	var age_sc: float = EntityView.compute_age_scale(eff_age)
	var base_y: float = -112.0 * age_sc
	if eff_mounted and ev._mount_offset_y == 0.0:
		base_y -= 22.0
	var name_y: float = base_y + ev.body_view.position.y
	if ev._name_label != null:
		ev._name_label.position = Vector2(-80.0, name_y)
	var cursor_y: float = name_y
	if ev._leader_badge != null:
		ev._leader_badge.position = Vector2(0.0, cursor_y - 4.0)
		if ev._leader_badge.visible:
			cursor_y -= 24.0
	if ev._bubble_label != null:
		var bubble_h: float = maxf(ev._bubble_label.size.y, ev._bubble_label.get_combined_minimum_size().y)
		bubble_h = maxf(bubble_h, 22.0)
		if ev._bubble_label.visible:
			ev._bubble_label.position = Vector2(-125.0, cursor_y - 8.0 - bubble_h)
			cursor_y -= (bubble_h + 10.0)
		else:
			ev._bubble_label.position = Vector2(-125.0, cursor_y - 30.0)
	ev._emote_base_pos = Vector2(0.0, cursor_y - 6.0)
	if ev._emote_badge != null:
		if ev._emote_badge.visible:
			update_emote_animation(ev._emote_badge, ev._last_emote, ev._emote_base_pos, ev._emote_anim_elapsed)
		else:
			ev._emote_badge.position = ev._emote_base_pos
