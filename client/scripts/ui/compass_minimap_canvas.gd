class_name CompassMinimapCanvas
extends Control
## Explored-area and cached biome terrain minimap canvas for CompassWidget.

const CACHE_SPAN_TILES: int = 128
const CACHE_HALF_TILES: int = 64
const SCALE_PX: float = 3.5

var explored: Dictionary = {}
var biome_chunks: Dictionary = {}
var player_tile: Vector2i = Vector2i.ZERO
var has_home: bool = false
var home_tile: Vector2i = Vector2i.ZERO

var _terrain_img: Image = null
var _terrain_tex: ImageTexture = null
var _terrain_dirty: bool = true
var _last_render_chunk: Vector2i = Vector2i(2147483647, 2147483647)
var _cache_origin_tile: Vector2i = Vector2i.ZERO
var terrain_rebuild_count: int = 0


func _init() -> void:
	custom_minimum_size = Vector2(220.0, 88.0)
	size_flags_vertical = Control.SIZE_EXPAND_FILL
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	clip_contents = true
	texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST


func mark_terrain_dirty() -> void:
	_terrain_dirty = true


func _tile_to_chunk(tile: Vector2i) -> Vector2i:
	return Vector2i(
		floori(float(tile.x) / float(CompassWidget.BIOME_CHUNK_SIZE)),
		floori(float(tile.y) / float(CompassWidget.BIOME_CHUNK_SIZE)),
	)


func _ensure_terrain_texture() -> void:
	var cur_chunk: Vector2i = _tile_to_chunk(player_tile)
	if not _terrain_dirty and _terrain_tex != null and cur_chunk == _last_render_chunk:
		return
	_last_render_chunk = cur_chunk
	_terrain_dirty = false
	var chunk_center_x: int = cur_chunk.x * CompassWidget.BIOME_CHUNK_SIZE + (CompassWidget.BIOME_CHUNK_SIZE >> 1)
	var chunk_center_y: int = cur_chunk.y * CompassWidget.BIOME_CHUNK_SIZE + (CompassWidget.BIOME_CHUNK_SIZE >> 1)
	_cache_origin_tile = Vector2i(chunk_center_x - CACHE_HALF_TILES, chunk_center_y - CACHE_HALF_TILES)
	if _terrain_img == null:
		_terrain_img = Image.create(CACHE_SPAN_TILES, CACHE_SPAN_TILES, false, Image.FORMAT_RGBA8)
	_terrain_img.fill(Color(0.0, 0.0, 0.0, 0.0))

	var min_wx: int = _cache_origin_tile.x
	var max_wx: int = min_wx + CACHE_SPAN_TILES - 1
	var min_wy: int = _cache_origin_tile.y
	var max_wy: int = min_wy + CACHE_SPAN_TILES - 1
	var min_cx: int = floori(float(min_wx) / float(CompassWidget.BIOME_CHUNK_SIZE))
	var max_cx: int = floori(float(max_wx) / float(CompassWidget.BIOME_CHUNK_SIZE))
	var min_cy: int = floori(float(min_wy) / float(CompassWidget.BIOME_CHUNK_SIZE))
	var max_cy: int = floori(float(max_wy) / float(CompassWidget.BIOME_CHUNK_SIZE))

	for cy: int in range(min_cy, max_cy + 1):
		for cx: int in range(min_cx, max_cx + 1):
			var ck: Vector2i = Vector2i(cx, cy)
			if not biome_chunks.has(ck):
				continue
			var raw_v: Variant = biome_chunks[ck]
			if not (raw_v is PackedByteArray):
				continue
			var packed: PackedByteArray = raw_v
			if packed.size() != CompassWidget.BIOME_CHUNK_BYTES:
				continue
			var base_wx: int = cx * CompassWidget.BIOME_CHUNK_SIZE
			var base_wy: int = cy * CompassWidget.BIOME_CHUNK_SIZE
			var lx_start: int = maxi(0, min_wx - base_wx)
			var lx_end: int = mini(CompassWidget.BIOME_CHUNK_SIZE - 1, max_wx - base_wx)
			var ly_start: int = maxi(0, min_wy - base_wy)
			var ly_end: int = mini(CompassWidget.BIOME_CHUNK_SIZE - 1, max_wy - base_wy)
			for ly: int in range(ly_start, ly_end + 1):
				var wy: int = base_wy + ly
				var py: int = (CACHE_SPAN_TILES - 1) - (wy - min_wy)
				var row_off: int = ly * CompassWidget.BIOME_CHUNK_SIZE
				for lx: int in range(lx_start, lx_end + 1):
					var bid: int = int(packed[row_off + lx])
					if bid == CompassWidget.BIOME_EMPTY_BYTE:
						continue
					var px: int = (base_wx + lx) - min_wx
					_terrain_img.set_pixel(px, py, CompassWidget.get_biome_color(bid))

	if _terrain_tex == null:
		_terrain_tex = ImageTexture.create_from_image(_terrain_img)
	else:
		_terrain_tex.update(_terrain_img)
	terrain_rebuild_count += 1


func _draw() -> void:
	var rect: Rect2 = Rect2(Vector2.ZERO, size)
	draw_rect(rect, Color(0.08, 0.06, 0.045, 0.96), true)
	var center: Vector2 = size * 0.5

	# Cached terrain ImageTexture blitted via a single draw_texture_rect
	if not biome_chunks.is_empty():
		_ensure_terrain_texture()
		if _terrain_tex != null:
			var top_left_wx: float = float(_cache_origin_tile.x) - 0.5
			var top_left_wy: float = float(_cache_origin_tile.y + CACHE_SPAN_TILES - 1) + 0.5
			var dest_pos: Vector2 = center + Vector2(
				(top_left_wx - float(player_tile.x)) * SCALE_PX,
				-(top_left_wy - float(player_tile.y)) * SCALE_PX,
			)
			var dest_size: Vector2 = Vector2(float(CACHE_SPAN_TILES) * SCALE_PX, float(CACHE_SPAN_TILES) * SCALE_PX)
			draw_texture_rect(_terrain_tex, Rect2(dest_pos, dest_size), false)

	# Grid crosshair
	draw_line(Vector2(center.x, 4.0), Vector2(center.x, size.y - 4.0), Color(0.35, 0.25, 0.16, 0.35), 1.0)
	draw_line(Vector2(4.0, center.y), Vector2(size.x - 4.0, center.y), Color(0.35, 0.25, 0.16, 0.35), 1.0)

	# Player footprint trail relative to player
	var has_biomes: bool = not biome_chunks.is_empty()
	var trail_col: Color = Color(0.95, 0.85, 0.62, 0.55) if has_biomes else Color(0.62, 0.48, 0.30, 0.72)
	for tv: Variant in explored.keys():
		if tv is Vector2i:
			var t: Vector2i = tv
			var dx: float = float(t.x - player_tile.x) * SCALE_PX
			var dy: float = -float(t.y - player_tile.y) * SCALE_PX
			var p: Vector2 = center + Vector2(dx, dy)
			if rect.has_point(p):
				draw_rect(Rect2(p - Vector2(1.2, 1.2), Vector2(2.4, 2.4)), trail_col, true)

	# Home marker
	if has_home:
		var hdx: float = float(home_tile.x - player_tile.x) * SCALE_PX
		var hdy: float = -float(home_tile.y - player_tile.y) * SCALE_PX
		var hp: Vector2 = center + Vector2(
			clampf(hdx, -center.x + 8.0, center.x - 8.0),
			clampf(hdy, -center.y + 8.0, center.y - 8.0),
		)
		draw_circle(hp, 4.5, UiTheme.COLOR_GOLD)

	# Player marker at center
	draw_circle(center, 4.0, UiTheme.COLOR_MINT)
	draw_rect(rect, UiTheme.COLOR_AMBER, false, 1.5)
