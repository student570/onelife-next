extends SceneTree
## Headless regression tests for Problem 2 fixes (Part 1: Icon composition, blending, LRU & UiTheme).

const Helper = preload("res://tests/_helper_recipe_and_icon.gd")

var _failures: Array[String] = []
var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_test_multilayer_icon_composition()
	_test_icon_rotation_filters_and_blending()
	_test_ui_theme_inplace_font_refresh()
	_test_wave2_additive_alpha_lru_and_fallback_crop()
	if _failures.is_empty():
		print("RECIPE_AND_ICON_FIXES_OK")
		quit(0)
	else:
		for msg: String in _failures:
			printerr("FAIL: " + msg)
		quit(1)
	return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("ASSERT FAILED: " + msg)


func _test_multilayer_icon_composition() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true

	# Sprite 10: black multiplicative shadow (must be skipped!)
	loader._sprite_cache[10] = Helper.make_solid_tex(32, 32, Color(0.0, 0.0, 0.0, 1.0))
	loader.sprites[10] = {"multiplicative_blend": true}

	# Sprite 11: hidden skip_drawing layer (bright green, must be skipped!)
	loader._sprite_cache[11] = Helper.make_solid_tex(32, 32, Color(0.0, 1.0, 0.0, 1.0))

	# Sprite 12: wide 32x8 white bar, tinted red -> tests aspect ratio + color tint
	loader._sprite_cache[12] = Helper.make_solid_tex(32, 8, Color(1.0, 1.0, 1.0, 1.0))

	# Sprite 13: left-half blue 16x16, with h_flip=true -> should appear on right half!
	loader._sprite_cache[13] = Helper.make_left_half_tex(16, 16, Color(0.0, 0.0, 1.0, 1.0))

	# Object 100: shadow + skipped + wide red bar
	loader.base_objects[100] = {
		"id": 100,
		"base_name": "WideBar",
		"layers": [
			{"sprite_id": 10, "x": 0.0, "y": 0.0},
			{"sprite_id": 11, "x": 0.0, "y": 0.0, "skip_drawing": true},
			{"sprite_id": 12, "x": 0.0, "y": 0.0, "r": 1.0, "g": 0.0, "b": 0.0},
		],
	}

	var icon100: Texture2D = loader.get_object_icon(100, 32)
	_assert(icon100 != null, "get_object_icon must return a Texture2D")
	var img100: Image = icon100.get_image()
	_assert(img100.get_width() == 36 and img100.get_height() == 36, "icon must use unified 36x36 base size")
	# Top and bottom edges must be transparent (aspect ratio 32x8 preserved & centered!)
	_assert(img100.get_pixel(18, 2).a < 0.05, "wide icon top margin must remain transparent")
	_assert(img100.get_pixel(18, 33).a < 0.05, "wide icon bottom margin must remain transparent")
	# Center pixel must be red (shadow black and skipped green were ignored)
	var center_px: Color = img100.get_pixel(18, 18)
	_assert(center_px.a > 0.9 and center_px.r > 0.8 and center_px.g < 0.1, "center pixel must be red tinted layer")

	# Object 101: h_flip test + layer-level multiplicative_blend skip
	loader.base_objects[101] = {
		"id": 101,
		"base_name": "FlippedHalf",
		"layers": [
			{"sprite_id": 12, "x": 0.0, "y": 0.0, "multiplicative_blend": true},
			{"sprite_id": 13, "x": 0.0, "y": 0.0, "h_flip": true},
		],
	}
	var icon101: Texture2D = loader.get_object_icon(101, 16)
	var img101: Image = icon101.get_image()
	_assert(img101.get_width() == 36 and img101.get_height() == 36, "icon101 must use unified 36x36 base size")
	# Since cropped to used rect (8x16) and centered in 36x36, center x=18 should be blue and outer x=2 transparent
	_assert(img101.get_pixel(18, 18).b > 0.8 and img101.get_pixel(18, 18).a > 0.9, "flipped sprite must preserve blue tint")
	_assert(img101.get_pixel(2, 18).a < 0.05, "tall sprite left margin must stay transparent")

	# Object 102: no usable layers -> safe fallback cropped/scaled to target 36x36
	loader.base_objects[102] = {"id": 102, "base_name": "EmptyLayers", "layers": []}
	var icon102: Texture2D = loader.get_object_icon(102, 32)
	_assert(icon102 != null and icon102.get_width() == 36 and icon102.get_height() == 36, "empty layers fallback must be scaled to 36x36")

	# Cache hit returns identical instance
	_assert(loader.get_object_icon(100, 32) == icon100, "get_object_icon must return cached texture on repeat call")


func _test_icon_rotation_filters_and_blending() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true

	loader._sprite_cache[20] = Helper.make_solid_tex(32, 8, Color(1.0, 0.0, 0.0, 1.0))
	loader._sprite_cache[21] = Helper.make_solid_tex(16, 16, Color(0.0, 1.0, 0.0, 1.0))
	loader._sprite_cache[22] = Helper.make_solid_tex(16, 16, Color(0.0, 0.0, 1.0, 1.0))
	loader._sprite_cache[23] = Helper.make_solid_tex(64, 16, Color(0.2, 0.2, 0.2, 1.0))
	loader.sprites[23] = {"multiplicative_blend": true}
	loader._sprite_cache[24] = Helper.make_solid_tex(16, 16, Color(0.5, 0.0, 0.0, 1.0))
	loader._sprite_cache[25] = Helper.make_solid_tex(16, 16, Color(0.0, 0.5, 0.0, 1.0))

	# P0-1: 90-degree rotation turns 32x8 horizontal bar into 8x32 vertical bar
	loader.base_objects[200] = {
		"id": 200,
		"base_name": "Rotated90Bar",
		"layers": [{"sprite_id": 20, "x": 0.0, "y": 0.0, "rot": 0.25}],
	}
	var icon200: Texture2D = loader.get_object_icon(200, 32)
	var img200: Image = icon200.get_image()
	_assert(img200.get_pixel(18, 2).a > 0.9 and img200.get_pixel(18, 2).r > 0.8, "90-deg rotated bar must be opaque at top center")
	_assert(img200.get_pixel(2, 18).a < 0.05 and img200.get_pixel(33, 18).a < 0.05, "90-deg rotated bar must be transparent at left/right margins")

	# P0-1: arbitrary 45-degree rotation (bilinear) produces valid 36x36 icon with rotated pixels
	loader.base_objects[201] = {
		"id": 201,
		"base_name": "Rotated45Bar",
		"layers": [{"sprite_id": 20, "x": 0.0, "y": 0.0, "rot": 0.125}],
	}
	var icon201: Texture2D = loader.get_object_icon(201, 32)
	var img201: Image = icon201.get_image()
	_assert(img201.get_width() == 36 and img201.get_height() == 36, "45-deg rotated icon must be 36x36")
	_assert(img201.get_pixel(18, 18).a > 0.9 and img201.get_pixel(18, 18).r > 0.8, "45-deg rotated icon center must be red")
	_assert(img201.get_pixel(2, 33).a < 0.05, "45-deg rotated icon off-diagonal corner must stay transparent")

	# P1-1: invis_worn == 2, invis_contained == 2, and age_start/age_end filtering (adult age 20.0)
	loader.base_objects[202] = {
		"id": 202,
		"base_name": "FilteredLayers",
		"layers": [
			{"sprite_id": 22, "x": 0.0, "y": 0.0},
			{"sprite_id": 21, "x": 0.0, "y": 0.0, "invis_worn": 2},
			{"sprite_id": 21, "x": 0.0, "y": 0.0, "invis_contained": 2},
			{"sprite_id": 21, "x": 0.0, "y": 0.0, "age_start": 40.0, "age_end": 60.0},
			{"sprite_id": 21, "x": 0.0, "y": 0.0, "age_start": 0.0, "age_end": 10.0},
		],
	}
	var img202: Image = loader.get_object_icon(202, 16).get_image()
	var c202: Color = img202.get_pixel(18, 18)
	_assert(c202.b > 0.8 and c202.g < 0.1, "invis_worn==2, invis_contained==2, and non-adult age layers must be skipped")

	# P2-1: pure multiplicative_blend object falls back to composited scaled 36x36
	loader.base_objects[203] = {
		"id": 203,
		"base_name": "PureShadowObj",
		"layers": [{"sprite_id": 23, "x": 0.0, "y": 0.0}],
	}
	var icon203: Texture2D = loader.get_object_icon(203, 32)
	var img203: Image = icon203.get_image()
	_assert(img203.get_width() == 36 and img203.get_height() == 36, "Pure multiplicative_blend icon must be scaled to 36x36")
	_assert(img203.get_pixel(18, 18).a > 0.9, "Pure multiplicative_blend icon center must be visible")
	_assert(img203.get_pixel(18, 2).a < 0.05, "Pure multiplicative_blend 64x16 icon must preserve aspect ratio with transparent top margin")

	# P2-2: additive_blend combines rgb additively instead of overwriting
	loader.base_objects[204] = {
		"id": 204,
		"base_name": "AdditiveGlow",
		"layers": [
			{"sprite_id": 24, "x": 0.0, "y": 0.0},
			{"sprite_id": 25, "x": 0.0, "y": 0.0, "additive_blend": true},
		],
	}
	var img204: Image = loader.get_object_icon(204, 16).get_image()
	var c204: Color = img204.get_pixel(18, 18)
	_assert(c204.r > 0.4 and c204.g > 0.4 and c204.b < 0.1, "additive_blend must add green onto red base, got %s" % str(c204))


func _test_ui_theme_inplace_font_refresh() -> void:
	UiTheme.clear_cached_resources()
	var t1: Theme = UiTheme.get_theme()
	_assert(t1 != null and t1.default_font != null, "Initial theme must have default_font")
	var f0: Font = UiTheme.get_font()
	_assert(f0 is SystemFont, "Initial fallback font should be SystemFont")
	if f0 is SystemFont:
		var sf: SystemFont = f0
		var names: PackedStringArray = sf.font_names
		_assert(names.has("Noto Sans CJK SC"), "SystemFont must include Noto Sans CJK SC")
		_assert(names.has("WenQuanYi Micro Hei"), "SystemFont must include WenQuanYi Micro Hei")
		_assert(names.has("Microsoft YaHei"), "SystemFont must include Microsoft YaHei")
		_assert(names.has("PingFang SC"), "SystemFont must include PingFang SC")
		_assert(names.has("DejaVu Sans"), "SystemFont must include DejaVu Sans")
		_assert(names.has("Segoe UI Symbol"), "SystemFont must include Segoe UI Symbol")
		_assert(names.has("Noto Sans Symbols 2"), "SystemFont must include Noto Sans Symbols 2")

	# P0-2: Existing Label & Button inherit font from Theme (no hardcoded font override)
	var host: PanelContainer = PanelContainer.new()
	host.theme = t1
	var lbl: Label = UiTheme.make_label("热更新测试")
	var btn: Button = UiTheme.make_button("按钮测试")
	host.add_child(lbl)
	host.add_child(btn)
	root.add_child(host)
	_assert(not lbl.has_theme_font_override("font"), "UiTheme.make_label must not hardcode font override")
	_assert(not btn.has_theme_font_override("font"), "UiTheme.make_button must not hardcode font override")

	UiTheme.configure_assets_root("res://assets")
	var t2: Theme = UiTheme.get_theme()
	_assert(t1 == t2, "configure_assets_root must update existing _theme in place instead of nulling it")
	_assert(t2.default_font == UiTheme.get_font(), "In-place theme default_font must match updated UiTheme.get_font()")
	_assert(lbl.get_theme_font("font") == UiTheme.get_font(), "Existing Label must immediately inherit updated Theme font")
	_assert(btn.get_theme_font("font") == UiTheme.get_font(), "Existing Button must immediately inherit updated Theme font")
	host.free()


func _test_wave2_additive_alpha_lru_and_fallback_crop() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true

	# P2-5 (1): straight-alpha normalization in _blend_additive_rect on transparent dst
	var dst_img: Image = Image.create(4, 4, false, Image.FORMAT_RGBA8)
	var glow_img: Image = Image.create(4, 4, false, Image.FORMAT_RGBA8)
	glow_img.fill(Color(1.0, 0.8, 0.0, 0.5))
	AssetBundleLoader._blend_additive_rect(dst_img, glow_img, 0, 0)
	var px_glow: Color = dst_img.get_pixel(2, 2)
	_assert(absf(px_glow.a - 0.5) < 0.02, "Additive glow alpha on transparent dst must be 0.5, got %.3f" % px_glow.a)
	_assert(px_glow.r > 0.95 and px_glow.g > 0.75, "Straight-alpha additive glow on transparent dst must not darken RGB by alpha twice, got %s" % str(px_glow))

	# P2-5 (2): unified 36px base resolution cache across 20/22/24/28/36
	loader._sprite_cache[70] = Helper.make_solid_tex(32, 16, Color(0.8, 0.4, 0.2, 1.0))
	loader.base_objects[700] = {
		"id": 700,
		"base_name": "SharedIconObj",
		"layers": [{"sprite_id": 70, "x": 0.0, "y": 0.0}],
	}
	var t20: Texture2D = loader.get_object_icon(700, 20)
	var t22: Texture2D = loader.get_object_icon(700, 22)
	var t24: Texture2D = loader.get_object_icon(700, 24)
	var t28: Texture2D = loader.get_object_icon(700, 28)
	var t36: Texture2D = loader.get_object_icon(700, 36)
	_assert(t20 == t22 and t22 == t24 and t24 == t28 and t28 == t36, "20/22/24/28/36 requests must share one cached 36px Texture2D instance")
	_assert(loader._icon_cache.size() == 1, "5 icon sizes <= 36 must occupy only 1 cache entry, got %d" % loader._icon_cache.size())

	# P2-5 (3): LRU eviction policy
	var lru_loader: AssetBundleLoader = AssetBundleLoader.new()
	lru_loader.loaded = true
	var dummy_tex: ImageTexture = Helper.make_solid_tex(36, 36, Color(0.2, 0.5, 0.8, 1.0))
	for i: int in range(AssetBundleLoader.MAX_ICON_CACHE_ENTRIES):
		lru_loader._store_icon_cache("%d:36" % (1000 + i), dummy_tex)
	# Touch oldest key (1000) via get_object_icon -> moves 1000 to MRU tail, making 1001 the LRU head
	var hit_old: Texture2D = lru_loader.get_object_icon(1000, 24)
	_assert(hit_old == dummy_tex, "LRU touch must return cached texture")
	# Insert one new entry -> must evict 1001 (actual LRU), NOT 1000
	lru_loader._store_icon_cache("9999:36", dummy_tex)
	_assert(lru_loader._icon_cache.has("1000:36"), "Recently touched oldest key 1000 must survive LRU eviction")
	_assert(not lru_loader._icon_cache.has("1001:36"), "Untouched LRU key 1001 must be evicted")

	# P2-5 (4): empty drawn_layers fallback texture must crop & scale to 36x36 preserving aspect ratio
	var fb_wide: ImageTexture = Helper.make_solid_tex(64, 16, Color(0.9, 0.1, 0.6, 1.0))
	loader._texture_cache[701] = fb_wide
	loader.base_objects[701] = {"id": 701, "base_name": "FallbackWide", "layers": []}
	var icon701: Texture2D = loader.get_object_icon(701, 24)
	var img701: Image = icon701.get_image()
	_assert(img701.get_width() == 36 and img701.get_height() == 36, "Fallback icon must be cropped & scaled to 36x36")
	_assert(img701.get_pixel(18, 18).a > 0.9 and img701.get_pixel(18, 2).a < 0.05, "Fallback wide 64x16 icon must preserve aspect ratio")
