class_name CompassWidget
extends PanelContainer
## Bottom-right graphical amber-gold homing compass with clickable explored-area minimap popup.

const MAX_EXPLORED_TILES: int = 800
const MAX_BIOME_TILES: int = 16384
const DEFAULT_CHUNK_SIZE: int = 16
const BIOME_COLORS: Dictionary = {
	0: Color(0.38, 0.58, 0.30, 0.90),  # Grassland
	1: Color(0.28, 0.44, 0.36, 0.90),  # Swamp
	2: Color(0.74, 0.65, 0.32, 0.90),  # Yellow Prairie
	3: Color(0.36, 0.32, 0.30, 0.90),  # Badlands
	4: Color(0.74, 0.82, 0.88, 0.90),  # Tundra / Snow
	5: Color(0.84, 0.72, 0.46, 0.90),  # Desert
	6: Color(0.18, 0.48, 0.26, 0.90),  # Jungle
	7: Color(0.22, 0.46, 0.72, 0.90),  # Water / Ocean
}

signal minimap_toggled(is_open: bool)

var _dial: _CompassDial = null
var _coord_lbl: Label = null
var _dist_lbl: Label = null
var _minimap_popup: PanelContainer = null
var _minimap_canvas: _MinimapCanvas = null

var _has_home: bool = false
var _home_x: int = 0
var _home_y: int = 0
var _player_tile: Vector2i = Vector2i.ZERO
var _explored_tiles: Dictionary = {}
var _biome_tiles: Dictionary = {}


class _CompassDial:
	extends Control

	var has_home: bool = false
	var angle_rad: float = -PI * 0.5
	var is_near: bool = false

	func _init() -> void:
		custom_minimum_size = Vector2(48.0, 48.0)
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		var c: Vector2 = size * 0.5
		var r: float = minf(c.x, c.y) - 2.0
		if r <= 4.0:
			return
		# Dial background & amber bezel
		draw_circle(c, r, Color(0.11, 0.08, 0.06, 0.96))
		draw_arc(c, r, 0.0, TAU, 36, UiTheme.COLOR_AMBER, 2.0, true)
		draw_arc(c, r - 4.0, 0.0, TAU, 28, Color(0.55, 0.40, 0.22, 0.45), 1.0, true)

		# Cardinal ticks (N/E/S/W)
		for ti: int in range(4):
			var a: float = float(ti) * PI * 0.5 - PI * 0.5
			var p1: Vector2 = c + Vector2(cos(a), sin(a)) * (r - 5.0)
			var p2: Vector2 = c + Vector2(cos(a), sin(a)) * (r - 1.5)
			var col: Color = UiTheme.COLOR_GOLD if ti == 0 else UiTheme.COLOR_MUTED
			draw_line(p1, p2, col, 1.5, true)

		if not has_home:
			draw_circle(c, 3.0, UiTheme.COLOR_MUTED)
			return

		if is_near:
			draw_circle(c, 5.0, UiTheme.COLOR_MINT)
			draw_arc(c, 9.0, 0.0, TAU, 20, UiTheme.COLOR_GOLD, 1.5, true)
			return

		# Rotating needle pointing toward home
		var tip: Vector2 = c + Vector2(cos(angle_rad), sin(angle_rad)) * (r - 6.0)
		var tail: Vector2 = c - Vector2(cos(angle_rad), sin(angle_rad)) * (r * 0.35)
		var side: Vector2 = Vector2(-sin(angle_rad), cos(angle_rad)) * 4.0
		var head_poly: PackedVector2Array = PackedVector2Array([tip, c + side, c - side])
		draw_colored_polygon(head_poly, UiTheme.COLOR_GOLD)
		draw_line(c, tail, UiTheme.COLOR_CRIMSON, 2.0, true)
		draw_circle(c, 2.5, UiTheme.COLOR_CREAM)


class _MinimapCanvas:
	extends Control

	var explored: Dictionary = {}
	var biome_tiles: Dictionary = {}
	var player_tile: Vector2i = Vector2i.ZERO
	var has_home: bool = false
	var home_tile: Vector2i = Vector2i.ZERO

	func _init() -> void:
		custom_minimum_size = Vector2(220.0, 180.0)
		mouse_filter = Control.MOUSE_FILTER_IGNORE

	func _draw() -> void:
		var rect: Rect2 = Rect2(Vector2.ZERO, size)
		draw_rect(rect, Color(0.08, 0.06, 0.045, 0.96), true)
		draw_rect(rect, UiTheme.COLOR_AMBER, false, 1.5)
		var center: Vector2 = size * 0.5
		var scale_px: float = 3.5

		# Grid crosshair
		draw_line(Vector2(center.x, 4.0), Vector2(center.x, size.y - 4.0), Color(0.35, 0.25, 0.16, 0.35), 1.0)
		draw_line(Vector2(4.0, center.y), Vector2(size.x - 4.0, center.y), Color(0.35, 0.25, 0.16, 0.35), 1.0)

		# Biome-colored explored terrain tiles relative to player
		for bv: Variant in biome_tiles.keys():
			if bv is Vector2i:
				var bt: Vector2i = bv
				var bdx: float = float(bt.x - player_tile.x) * scale_px
				var bdy: float = -float(bt.y - player_tile.y) * scale_px
				var bp: Vector2 = center + Vector2(bdx, bdy)
				if rect.has_point(bp):
					var bid: int = int(biome_tiles[bv])
					var bcol: Color = CompassWidget.get_biome_color(bid)
					draw_rect(Rect2(bp - Vector2(1.75, 1.75), Vector2(3.5, 3.5)), bcol, true)

		# Player footprint trail relative to player
		for tv: Variant in explored.keys():
			if tv is Vector2i:
				var t: Vector2i = tv
				var dx: float = float(t.x - player_tile.x) * scale_px
				var dy: float = -float(t.y - player_tile.y) * scale_px
				var p: Vector2 = center + Vector2(dx, dy)
				if rect.has_point(p):
					var trail_col: Color = Color(0.95, 0.85, 0.62, 0.55) if not biome_tiles.is_empty() else Color(0.62, 0.48, 0.30, 0.72)
					draw_rect(Rect2(p - Vector2(1.2, 1.2), Vector2(2.4, 2.4)), trail_col, true)

		# Home marker
		if has_home:
			var hdx: float = float(home_tile.x - player_tile.x) * scale_px
			var hdy: float = -float(home_tile.y - player_tile.y) * scale_px
			var hp: Vector2 = center + Vector2(
				clampf(hdx, -center.x + 8.0, center.x - 8.0),
				clampf(hdy, -center.y + 8.0, center.y - 8.0),
			)
			draw_circle(hp, 4.5, UiTheme.COLOR_GOLD)

		# Player marker at center
		draw_circle(center, 4.0, UiTheme.COLOR_MINT)


func _init() -> void:
	set_anchors_preset(Control.PRESET_BOTTOM_RIGHT)
	offset_left = -196.0
	offset_right = -12.0
	offset_top = -172.0
	offset_bottom = -110.0
	theme = UiTheme.get_theme()
	tooltip_text = "点击展开/收起已探索区域小地图"
	add_theme_stylebox_override(
		"panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT_SOFT, UiTheme.COLOR_AMBER, 1, 8, 6)
	)
	var _ce: int = gui_input.connect(_on_gui_input)

	var row: HBoxContainer = HBoxContainer.new()
	row.add_theme_constant_override("separation", 8)
	row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(row)

	_dial = _CompassDial.new()
	row.add_child(_dial)

	var info_v: VBoxContainer = VBoxContainer.new()
	info_v.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	info_v.alignment = BoxContainer.ALIGNMENT_CENTER
	info_v.add_theme_constant_override("separation", 2)
	info_v.mouse_filter = Control.MOUSE_FILTER_IGNORE
	row.add_child(info_v)

	_coord_lbl = UiTheme.make_label("坐标: (0, 0)", UiTheme.COLOR_CREAM, 12)
	_coord_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	info_v.add_child(_coord_lbl)

	_dist_lbl = UiTheme.make_label("无归巢 · 点此开图", UiTheme.COLOR_AMBER, 11)
	_dist_lbl.clip_text = true
	_dist_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_dist_lbl.mouse_filter = Control.MOUSE_FILTER_IGNORE
	info_v.add_child(_dist_lbl)

	# Minimap popup anchored above compass
	_minimap_popup = PanelContainer.new()
	_minimap_popup.visible = false
	_minimap_popup.z_index = 15
	_minimap_popup.top_level = true
	_minimap_popup.set_anchors_preset(Control.PRESET_BOTTOM_RIGHT)
	_minimap_popup.offset_left = -256.0
	_minimap_popup.offset_right = -12.0
	_minimap_popup.offset_top = -404.0
	_minimap_popup.offset_bottom = -178.0
	_minimap_popup.add_theme_stylebox_override(
		"panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT, UiTheme.COLOR_GOLD, 2, 8, 10)
	)
	add_child(_minimap_popup)

	var mv: VBoxContainer = VBoxContainer.new()
	mv.add_theme_constant_override("separation", 4)
	_minimap_popup.add_child(mv)

	var mhdr: HBoxContainer = HBoxContainer.new()
	mv.add_child(mhdr)
	var mtitle: Label = UiTheme.make_label("已探索区域小地图", UiTheme.COLOR_GOLD, 13)
	mtitle.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	mhdr.add_child(mtitle)
	var mclose: Button = UiTheme.make_button("X")
	_ce = mclose.pressed.connect(close_minimap)
	mhdr.add_child(mclose)

	_minimap_canvas = _MinimapCanvas.new()
	mv.add_child(_minimap_canvas)

	var legend: Label = UiTheme.make_label("绿点=自身  金点=归巢  色块=生态地形", UiTheme.COLOR_MUTED, 11)
	legend.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	mv.add_child(legend)


func _on_gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		var mb: InputEventMouseButton = event as InputEventMouseButton
		if mb.pressed and mb.button_index == MOUSE_BUTTON_LEFT:
			toggle_minimap()


func set_home(has_home: bool, hx: int, hy: int) -> void:
	_has_home = has_home
	_home_x = hx if has_home else 0
	_home_y = hy if has_home else 0
	_refresh_visuals()


func set_player_tile(tile: Vector2i) -> void:
	_player_tile = tile
	if not _explored_tiles.has(tile):
		if _explored_tiles.size() >= MAX_EXPLORED_TILES:
			var oldest: Variant = _explored_tiles.keys()[0]
			var _erased: bool = _explored_tiles.erase(oldest)
		_explored_tiles[tile] = true
	_refresh_visuals()


func _refresh_visuals() -> void:
	if _coord_lbl != null:
		_coord_lbl.text = "坐标: (%d, %d)" % [_player_tile.x, _player_tile.y]
	var dx: int = _home_x - _player_tile.x
	var dy: int = _home_y - _player_tile.y
	var dist_h: int = maxi(absi(dx), absi(dy))
	if _dial != null:
		_dial.has_home = _has_home
		_dial.is_near = _has_home and dist_h < 3
		if _has_home and (dx != 0 or dy != 0):
			_dial.angle_rad = atan2(-float(dy), float(dx))
		_dial.queue_redraw()
	if _dist_lbl != null:
		if not _has_home:
			_dist_lbl.text = "无归巢 · 点此开图"
		elif dist_h < 3:
			_dist_lbl.text = "已在家附近 [%d格]" % dist_h
		else:
			_dist_lbl.text = "距家 %d 格 (%d,%d)" % [dist_h, _home_x, _home_y]
	if _minimap_canvas != null:
		_minimap_canvas.explored = _explored_tiles
		_minimap_canvas.biome_tiles = _biome_tiles
		_minimap_canvas.player_tile = _player_tile
		_minimap_canvas.has_home = _has_home
		_minimap_canvas.home_tile = Vector2i(_home_x, _home_y)
		if _minimap_popup != null and _minimap_popup.visible:
			_minimap_canvas.queue_redraw()


func toggle_minimap() -> void:
	if _minimap_popup == null:
		return
	_minimap_popup.visible = not _minimap_popup.visible
	if _minimap_popup.visible and _minimap_canvas != null:
		_minimap_canvas.queue_redraw()
	minimap_toggled.emit(_minimap_popup.visible)


func close_minimap() -> void:
	if _minimap_popup != null and _minimap_popup.visible:
		_minimap_popup.visible = false
		minimap_toggled.emit(false)


func is_minimap_open() -> bool:
	return _minimap_popup != null and _minimap_popup.visible


func get_explored_count() -> int:
	return _explored_tiles.size()


func get_compass_angle() -> float:
	return _dial.angle_rad if _dial != null else 0.0


static func get_biome_color(biome_id: int) -> Color:
	if BIOME_COLORS.has(biome_id):
		return BIOME_COLORS[biome_id]
	return Color(0.54, 0.45, 0.34, 0.85)


func set_tile_biome(tile: Vector2i, biome_id: int) -> void:
	if not _biome_tiles.has(tile) and _biome_tiles.size() >= MAX_BIOME_TILES:
		var oldest: Variant = _biome_tiles.keys()[0]
		var _er: bool = _biome_tiles.erase(oldest)
	_biome_tiles[tile] = biome_id


func update_biome_chunks(chunks_data: Variant) -> void:
	if not (chunks_data is Dictionary):
		return
	var cd: Dictionary = chunks_data
	var updated: bool = false
	for key_v: Variant in cd.keys():
		if not (key_v is Vector2i):
			continue
		var kvec: Vector2i = key_v
		var val_v: Variant = cd[key_v]
		if typeof(val_v) == TYPE_INT or typeof(val_v) == TYPE_FLOAT:
			set_tile_biome(kvec, int(val_v))
			updated = true
		elif val_v is PackedInt32Array:
			var p_arr: PackedInt32Array = val_v
			_apply_chunk_biome_packed(kvec, p_arr)
			updated = true
		elif val_v is Array:
			var a_arr: Array = val_v
			_apply_chunk_biome_array(kvec, a_arr)
			updated = true
		elif val_v is Dictionary:
			var sub: Dictionary = val_v
			var raw_b: Variant = sub.get("biomes", [])
			var csize_d: int = int(sub.get("chunk_size", DEFAULT_CHUNK_SIZE))
			if csize_d <= 0:
				csize_d = DEFAULT_CHUNK_SIZE
			if raw_b is PackedInt32Array:
				var pb_arr: PackedInt32Array = raw_b
				_apply_chunk_biome_packed(kvec, pb_arr, csize_d)
				updated = true
			elif raw_b is Array:
				var ab_arr: Array = raw_b
				_apply_chunk_biome_array(kvec, ab_arr, csize_d)
				updated = true
	if updated:
		_refresh_visuals()


func _apply_chunk_biome_packed(cc: Vector2i, arr: PackedInt32Array, explicit_size: int = 0) -> void:
	var arr_len: int = arr.size()
	if arr_len <= 0:
		return
	var csize: int = explicit_size if explicit_size > 0 else DEFAULT_CHUNK_SIZE
	if explicit_size <= 0:
		var side: int = roundi(sqrt(float(arr_len)))
		if side * side == arr_len and side > 0:
			csize = side
	for idx: int in range(arr_len):
		var lx: int = idx % csize
		var ly: int = idx / csize
		set_tile_biome(Vector2i(cc.x * csize + lx, cc.y * csize + ly), arr[idx])


func _apply_chunk_biome_array(cc: Vector2i, arr: Array, explicit_size: int = 0) -> void:
	var arr_len: int = arr.size()
	if arr_len <= 0:
		return
	var csize: int = explicit_size if explicit_size > 0 else DEFAULT_CHUNK_SIZE
	if explicit_size <= 0:
		var side: int = roundi(sqrt(float(arr_len)))
		if side * side == arr_len and side > 0:
			csize = side
	for idx: int in range(arr_len):
		var lx: int = idx % csize
		var ly: int = idx / csize
		set_tile_biome(Vector2i(cc.x * csize + lx, cc.y * csize + ly), int(arr[idx]))


func get_biome_tile_count() -> int:
	return _biome_tiles.size()


func adapt_to_viewport(vp_size: Vector2) -> void:
	if vp_size.y <= 0.0 or _minimap_popup == null:
		return
	var max_h: float = clampf(vp_size.y - 494.0, 150.0, 226.0)
	_minimap_popup.offset_bottom = -178.0
	_minimap_popup.offset_top = _minimap_popup.offset_bottom - max_h


func reset() -> void:
	_has_home = false
	_home_x = 0
	_home_y = 0
	_player_tile = Vector2i.ZERO
	_explored_tiles.clear()
	_biome_tiles.clear()
	close_minimap()
	_refresh_visuals()
