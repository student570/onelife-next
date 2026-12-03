class_name LoginBackdrop
extends Control
## Dusk camp atmospheric backdrop for the login screen.
## Supports 3-tier background loading (R2 overlay -> built-in res://resources/login_bg.png -> procedural gradient)
## with CanvasItem._draw() dynamic campfire flames, sparks, and atmosphere rendered above the backdrop textures.

const EMBER_COUNT: int = 24
const TREE_COUNT: int = 18
const OVERLAY_BG_REL_PATH: String = "ui/panels/login_bg.png"
const BUILTIN_BG_RES_PATH: String = "res://resources/login_bg.png"

var asset_loader: AssetBundleLoader = null
var _sky_rect: TextureRect = null
var _ground_overlay: TextureRect = null
var _bg_image_rect: TextureRect = null
var _embers: Array[Dictionary] = []
var _time: float = 0.0
var _is_headless: bool = false


func _init() -> void:
	set_anchors_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	_is_headless = DisplayServer.get_name() == "headless"

	_sky_rect = TextureRect.new()
	_sky_rect.set_anchors_preset(Control.PRESET_FULL_RECT)
	_sky_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_sky_rect.stretch_mode = TextureRect.STRETCH_SCALE
	_sky_rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_sky_rect.show_behind_parent = true
	_sky_rect.texture = _build_sky_gradient()
	add_child(_sky_rect)

	_ground_overlay = TextureRect.new()
	_ground_overlay.set_anchors_preset(Control.PRESET_FULL_RECT)
	_ground_overlay.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_ground_overlay.stretch_mode = TextureRect.STRETCH_TILE
	_ground_overlay.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_ground_overlay.show_behind_parent = true
	_ground_overlay.modulate = Color(0.55, 0.42, 0.30, 0.22)
	_ground_overlay.visible = false
	add_child(_ground_overlay)

	_bg_image_rect = TextureRect.new()
	_bg_image_rect.set_anchors_preset(Control.PRESET_FULL_RECT)
	_bg_image_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_bg_image_rect.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_COVERED
	_bg_image_rect.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_bg_image_rect.show_behind_parent = true
	_bg_image_rect.visible = false
	add_child(_bg_image_rect)

	_init_embers()
	_refresh_bg_image()


func _ready() -> void:
	set_process(not _is_headless and visible)
	refresh_ground_overlay()


func set_asset_loader(loader: AssetBundleLoader) -> void:
	asset_loader = loader
	refresh_ground_overlay()


func refresh_ground_overlay() -> void:
	_refresh_bg_image()
	var has_bg_image: bool = _bg_image_rect != null and _bg_image_rect.visible and _bg_image_rect.texture != null
	if _sky_rect != null:
		_sky_rect.visible = not has_bg_image
	if _ground_overlay == null:
		return
	if has_bg_image or asset_loader == null or not asset_loader.loaded:
		_ground_overlay.texture = null
		_ground_overlay.visible = false
		return
	var tex: Texture2D = asset_loader.get_ground_texture(0)
	if tex == null and not asset_loader.ground_textures.is_empty():
		var first_key: Variant = asset_loader.ground_textures.keys()[0]
		tex = asset_loader.get_ground_texture(int(first_key))
	if tex != null:
		_ground_overlay.texture = tex
		_ground_overlay.visible = true
	else:
		_ground_overlay.texture = null
		_ground_overlay.visible = false


func _refresh_bg_image() -> void:
	if _bg_image_rect == null:
		return
	var tex: Texture2D = _resolve_bg_texture()
	_bg_image_rect.texture = tex
	_bg_image_rect.visible = tex != null
	if _sky_rect != null:
		_sky_rect.visible = tex == null


func _resolve_bg_texture() -> Texture2D:
	var assets_root: String = "res://assets"
	if asset_loader != null and asset_loader.get_assets_root() != "":
		assets_root = asset_loader.get_assets_root()

	# Tier 1: R2 hot-update overlay or assets_root override
	var overlay_path: String = UpdateManager.resolve_asset_path(OVERLAY_BG_REL_PATH, assets_root)
	var tex: Texture2D = _load_texture_from_path(overlay_path)
	if tex != null:
		return tex

	# Tier 2: Built-in res://resources/login_bg.png (stable in both dev and PCK export)
	if ResourceLoader.exists(BUILTIN_BG_RES_PATH):
		var builtin_tex: Texture2D = ResourceLoader.load(BUILTIN_BG_RES_PATH) as Texture2D
		if builtin_tex != null:
			return builtin_tex

	# Tier 3: Fallback to procedural dusk camp gradient + ground overlay
	return null


static func _load_texture_from_path(path: String) -> Texture2D:
	if path == "":
		return null
	if path.begins_with("res://") and ResourceLoader.exists(path):
		var res_tex: Texture2D = ResourceLoader.load(path) as Texture2D
		if res_tex != null:
			return res_tex
	if not FileAccess.file_exists(path):
		return null
	var bytes: PackedByteArray = FileAccess.get_file_as_bytes(path)
	if bytes.is_empty():
		return null
	var img: Image = Image.new()
	if img.load_png_from_buffer(bytes) != OK:
		return null
	return ImageTexture.create_from_image(img)


func set_backdrop_active(active: bool) -> void:
	visible = active
	set_process(not _is_headless and active)
	if active and not _is_headless:
		queue_redraw()


func _build_sky_gradient() -> GradientTexture2D:
	var grad: Gradient = Gradient.new()
	grad.offsets = PackedFloat32Array([0.0, 0.40, 0.70, 1.0])
	grad.colors = PackedColorArray([
		Color(0.085, 0.072, 0.115, 1.0),
		Color(0.220, 0.135, 0.120, 1.0),
		Color(0.460, 0.255, 0.130, 1.0),
		Color(0.135, 0.092, 0.068, 1.0),
	])
	var tex: GradientTexture2D = GradientTexture2D.new()
	tex.gradient = grad
	tex.width = 32
	tex.height = 256
	tex.fill_from = Vector2(0.5, 0.0)
	tex.fill_to = Vector2(0.5, 1.0)
	return tex


func _init_embers() -> void:
	_embers.clear()
	for i: int in range(EMBER_COUNT):
		var seed_f: float = float(i + 1) * 1.6180339
		var fx: float = fmod(seed_f * 0.37, 1.0)
		var fy: float = fmod(seed_f * 0.73, 1.0)
		_embers.append({
			"nx": 0.35 + fx * 0.30,
			"ny": 0.45 + fy * 0.48,
			"speed": 0.045 + fmod(seed_f * 0.19, 0.055),
			"drift": (fmod(seed_f * 0.53, 1.0) - 0.5) * 0.04,
			"size": 1.6 + fmod(seed_f * 0.29, 2.2),
			"phase": seed_f * 6.28318,
		})


func _process(delta: float) -> void:
	if _is_headless or not visible:
		return
	_time += delta
	for e: Dictionary in _embers:
		var ny: float = float(e["ny"]) - float(e["speed"]) * delta
		var nx: float = float(e["nx"]) + sin(_time * 1.4 + float(e["phase"])) * float(e["drift"]) * delta
		if ny < 0.22:
			ny = 0.90
			nx = 0.42 + fmod(absf(sin(_time + float(e["phase"]))), 0.16)
		e["ny"] = ny
		e["nx"] = clampf(nx, 0.15, 0.85)
	queue_redraw()


func _draw() -> void:
	if _is_headless:
		return
	var sz: Vector2 = size
	if sz.x <= 4.0 or sz.y <= 4.0:
		return

	var has_bg_image: bool = _bg_image_rect != null and _bg_image_rect.visible and _bg_image_rect.texture != null

	# Subtle warm dusk stars in upper sky (twinkle overlay)
	for si: int in range(18):
		var sx: float = fmod(float(si * 73 + 19), 97.0) / 97.0 * sz.x
		var sy: float = fmod(float(si * 41 + 11), 89.0) / 89.0 * (sz.y * 0.38)
		var tw: float = 0.25 + 0.25 * sin(_time * 1.2 + float(si))
		draw_circle(Vector2(sx, sy), 1.2, Color(0.98, 0.90, 0.75, tw))

	if not has_bg_image:
		# Far mountain ridge silhouette (procedural fallback)
		var far_pts: PackedVector2Array = PackedVector2Array([
			Vector2(0.0, sz.y),
			Vector2(0.0, sz.y * 0.68),
			Vector2(sz.x * 0.16, sz.y * 0.56),
			Vector2(sz.x * 0.34, sz.y * 0.63),
			Vector2(sz.x * 0.54, sz.y * 0.52),
			Vector2(sz.x * 0.74, sz.y * 0.61),
			Vector2(sz.x * 0.90, sz.y * 0.55),
			Vector2(sz.x, sz.y * 0.64),
			Vector2(sz.x, sz.y),
		])
		draw_colored_polygon(far_pts, Color(0.115, 0.078, 0.062, 0.88))

		# Near hill + pine forest silhouette (procedural fallback)
		var horizon_y: float = sz.y * 0.74
		var near_pts: PackedVector2Array = PackedVector2Array([
			Vector2(0.0, sz.y),
			Vector2(0.0, horizon_y),
			Vector2(sz.x * 0.28, sz.y * 0.71),
			Vector2(sz.x * 0.50, sz.y * 0.76),
			Vector2(sz.x * 0.76, sz.y * 0.70),
			Vector2(sz.x, sz.y * 0.75),
			Vector2(sz.x, sz.y),
		])
		var pine_col: Color = Color(0.072, 0.052, 0.042, 0.96)
		draw_colored_polygon(near_pts, pine_col)

		for ti: int in range(TREE_COUNT):
			var tx: float = (float(ti) + 0.35) / float(TREE_COUNT) * sz.x
			if absf(tx - sz.x * 0.5) < sz.x * 0.14:
				continue
			var th: float = 34.0 + fmod(float(ti * 29 + 7), 32.0)
			var tw_tree: float = 12.0 + fmod(float(ti * 13), 8.0)
			var base_y: float = horizon_y + sin(float(ti) * 0.7) * 10.0
			var tri: PackedVector2Array = PackedVector2Array([
				Vector2(tx, base_y - th),
				Vector2(tx - tw_tree, base_y + 6.0),
				Vector2(tx + tw_tree, base_y + 6.0),
			])
			draw_colored_polygon(tri, pine_col)

	# Campfire warm radial glow at bottom center
	var fire_pos: Vector2 = Vector2(sz.x * 0.5, sz.y * 0.86)
	var flicker: float = 1.0 + 0.06 * sin(_time * 6.5) + 0.04 * cos(_time * 11.3)
	draw_circle(fire_pos, 260.0 * flicker, Color(0.95, 0.50, 0.14, 0.07))
	draw_circle(fire_pos, 155.0 * flicker, Color(0.98, 0.58, 0.18, 0.11))
	draw_circle(fire_pos, 78.0 * flicker, Color(1.0, 0.72, 0.24, 0.18))

	# Campfire logs + stylized flames
	draw_line(fire_pos + Vector2(-24.0, 12.0), fire_pos + Vector2(22.0, 2.0), Color(0.24, 0.14, 0.08, 0.95), 5.0)
	draw_line(fire_pos + Vector2(-20.0, 2.0), fire_pos + Vector2(24.0, 12.0), Color(0.20, 0.11, 0.07, 0.95), 5.0)
	var flame_h: float = 28.0 * flicker
	var outer_flame: PackedVector2Array = PackedVector2Array([
		fire_pos + Vector2(-13.0, 6.0),
		fire_pos + Vector2(0.0, -flame_h),
		fire_pos + Vector2(13.0, 6.0),
	])
	var inner_flame: PackedVector2Array = PackedVector2Array([
		fire_pos + Vector2(-7.0, 6.0),
		fire_pos + Vector2(0.0, -flame_h * 0.62),
		fire_pos + Vector2(7.0, 6.0),
	])
	draw_colored_polygon(outer_flame, Color(0.96, 0.48, 0.12, 0.88))
	draw_colored_polygon(inner_flame, Color(1.0, 0.86, 0.38, 0.92))

	# Floating glowing embers
	for e: Dictionary in _embers:
		var pos: Vector2 = Vector2(float(e["nx"]) * sz.x, float(e["ny"]) * sz.y)
		var pulse: float = 0.45 + 0.45 * sin(_time * 3.0 + float(e["phase"]))
		var r: float = float(e["size"])
		draw_circle(pos, r, Color(1.0, 0.76, 0.30, pulse * 0.85))
