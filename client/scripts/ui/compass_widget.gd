class_name CompassWidget
extends PanelContainer
## Bottom-right graphical amber-gold homing compass with clickable explored-area minimap popup.

const MAX_EXPLORED_TILES: int = 800
const MAX_BIOME_CHUNKS: int = 64
const BIOME_CHUNK_SIZE: int = 32
const BIOME_CHUNK_BYTES: int = BIOME_CHUNK_SIZE * BIOME_CHUNK_SIZE
const BIOME_EMPTY_BYTE: int = 255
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
var _minimap_canvas: CompassMinimapCanvas = null

var _has_home: bool = false
var _home_x: int = 0
var _home_y: int = 0
var _player_tile: Vector2i = Vector2i.ZERO
var _explored_tiles: Dictionary = {}
var _biome_chunks: Dictionary = {}
var _biome_chunk_order: Array[Vector2i] = []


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


func _init() -> void:
	set_anchors_preset(Control.PRESET_BOTTOM_RIGHT)
	grow_horizontal = Control.GROW_DIRECTION_BEGIN
	offset_left = -204.0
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
	_minimap_popup.grow_horizontal = Control.GROW_DIRECTION_BEGIN
	_minimap_popup.grow_vertical = Control.GROW_DIRECTION_BEGIN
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
	mclose.focus_mode = Control.FOCUS_NONE
	_ce = mclose.pressed.connect(close_minimap)
	mhdr.add_child(mclose)

	_minimap_canvas = CompassMinimapCanvas.new()
	mv.add_child(_minimap_canvas)

	var legend: Label = UiTheme.make_label("绿点=自身  金点=归巢  色块=生态地形", UiTheme.COLOR_MUTED, 11)
	legend.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	mv.add_child(legend)


func _on_gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton:
		var mb: InputEventMouseButton = event as InputEventMouseButton
		if mb.pressed and mb.button_index == MOUSE_BUTTON_LEFT:
			toggle_minimap()
			accept_event()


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
		_minimap_canvas.biome_chunks = _biome_chunks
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


func _store_chunk_bytes(ck: Vector2i, packed: PackedByteArray) -> bool:
	return CompassBiomeStore.store_chunk_bytes(self, ck, packed)


func update_chunk_biome(cx: int, cy: int, packed: PackedByteArray) -> void:
	if _store_chunk_bytes(Vector2i(cx, cy), packed):
		_refresh_visuals()


func set_tile_biome(tile: Vector2i, biome_id: int) -> void:
	CompassBiomeStore.set_tile_biome(self, tile, biome_id)


func update_biome_chunks(chunks_data: Variant) -> void:
	if CompassBiomeStore.update_biome_chunks(self, chunks_data):
		_refresh_visuals()


func _apply_chunk_biome_packed(cc: Vector2i, arr: PackedInt32Array, explicit_size: int = 0) -> bool:
	return CompassBiomeStore.apply_chunk_biome_packed(self, cc, arr, explicit_size)


func _apply_chunk_biome_array(cc: Vector2i, arr: Array, explicit_size: int = 0) -> bool:
	return CompassBiomeStore.apply_chunk_biome_array(self, cc, arr, explicit_size)


func get_biome_chunk_count() -> int:
	return _biome_chunks.size()


func get_biome_tile_count() -> int:
	return CompassBiomeStore.get_biome_tile_count(self)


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
	_biome_chunks.clear()
	_biome_chunk_order.clear()
	if _minimap_canvas != null:
		_minimap_canvas.mark_terrain_dirty()
	close_minimap()
	_refresh_visuals()
