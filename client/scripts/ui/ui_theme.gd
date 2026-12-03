class_name UiTheme
extends RefCounted
## Shared 003.md walnut + warm amber gold + parchment cream UI theme helpers.

const COLOR_WALNUT: Color = Color(0.137, 0.102, 0.078, 0.92)
const COLOR_WALNUT_SOFT: Color = Color(0.137, 0.102, 0.078, 0.78)
const COLOR_WALNUT_DEEP: Color = Color(0.095, 0.070, 0.052, 0.94)
const COLOR_WALNUT_BTN: Color = Color(0.200, 0.145, 0.105, 0.95)
const COLOR_WALNUT_HOVER: Color = Color(0.280, 0.205, 0.145, 0.98)
const COLOR_WALNUT_PRESSED: Color = Color(0.115, 0.082, 0.058, 0.98)
const COLOR_WALNUT_DISABLED: Color = Color(0.140, 0.110, 0.090, 0.60)
const COLOR_BORDER_DISABLED: Color = Color(0.450, 0.380, 0.300, 0.55)
const COLOR_AMBER: Color = Color(0.851, 0.608, 0.220, 1.0)
const COLOR_CREAM: Color = Color(0.945, 0.902, 0.824, 1.0)
const COLOR_GOLD: Color = Color(1.0, 0.843, 0.350, 1.0)
const COLOR_CRIMSON: Color = Color(0.920, 0.320, 0.280, 1.0)
const COLOR_MINT: Color = Color(0.520, 0.860, 0.560, 1.0)
const COLOR_MUTED: Color = Color(0.760, 0.700, 0.610, 1.0)
const COLOR_FROST: Color = Color(0.550, 0.820, 1.0, 1.0)
const COLOR_SHADOW: Color = Color(0.030, 0.020, 0.012, 0.85)
const COLOR_CARD_SHADOW: Color = Color(0.020, 0.012, 0.008, 0.58)

static var _font: Font = null
static var _wood_tex: Texture2D = null
static var _wood_tex_path: String = ""
static var _theme: Theme = null


static func _apply_font_to_theme(t: Theme, font: Font) -> void:
	if t == null or font == null:
		return
	t.default_font = font
	t.set_font("font", "Label", font)
	t.set_font("font", "Button", font)
	t.set_font("font", "LineEdit", font)
	t.set_font("normal_font", "RichTextLabel", font)
	t.set_font("bold_font", "RichTextLabel", font)
	t.set_font("italics_font", "RichTextLabel", font)
	t.set_font("mono_font", "RichTextLabel", font)
	t.set_font("font", "CheckButton", font)
	t.set_font("font", "OptionButton", font)
	t.set_font("font", "PopupMenu", font)


static func configure_assets_root(assets_root: String) -> void:
	if assets_root == "":
		return
	var loaded_font: Font = null
	var font_path: String = UpdateManager.resolve_asset_path("ui/fonts/NotoSansCJK-Regular.ttc", assets_root)
	if FileAccess.file_exists(font_path):
		var ff: FontFile = FontFile.new()
		if ff.load_dynamic_font(font_path) == OK:
			var fallbacks: Array[Font] = [_make_cjk_system_font()]
			ff.fallbacks = fallbacks
			loaded_font = ff
	if loaded_font != null:
		_font = loaded_font
	elif _font == null:
		_font = _make_cjk_system_font()
	_wood_tex = null
	_wood_tex_path = UpdateManager.resolve_asset_path("ui/panels/wood_frame.png", assets_root)
	if _theme != null:
		_apply_font_to_theme(_theme, _font)


static func clear_cached_resources() -> void:
	_font = null
	_wood_tex = null
	_wood_tex_path = ""
	_theme = null


static func _make_cjk_system_font() -> SystemFont:
	var sf: SystemFont = SystemFont.new()
	sf.font_names = PackedStringArray([
		"Noto Sans CJK SC",
		"WenQuanYi Micro Hei",
		"Microsoft YaHei",
		"PingFang SC",
		"Source Han Sans SC",
		"Droid Sans Fallback",
		"DejaVu Sans",
		"sans-serif",
		"Segoe UI Symbol",
		"Noto Sans Symbols 2",
	])
	return sf


static func get_font() -> Font:
	return _ensure_font()


static func _ensure_font() -> Font:
	if _font == null:
		_font = _make_cjk_system_font()
	return _font


static func _load_png_tex(path: String) -> Texture2D:
	if not FileAccess.file_exists(path):
		return null
	var bytes: PackedByteArray = FileAccess.get_file_as_bytes(path)
	if bytes.is_empty():
		return null
	var img: Image = Image.new()
	if img.load_png_from_buffer(bytes) != OK:
		return null
	return ImageTexture.create_from_image(img)


static func _make_button_style(bg: Color, border: Color, border_width: int = 1) -> StyleBoxFlat:
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = bg
	sb.border_color = border
	sb.set_border_width_all(border_width)
	sb.set_corner_radius_all(5)
	sb.content_margin_left = 8.0
	sb.content_margin_right = 8.0
	sb.content_margin_top = 4.0
	sb.content_margin_bottom = 4.0
	return sb


static func make_progressbar_bg_style() -> StyleBoxFlat:
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = Color(0.085, 0.062, 0.045, 0.90)
	sb.border_color = Color(0.420, 0.310, 0.190, 0.75)
	sb.set_border_width_all(1)
	sb.set_corner_radius_all(3)
	return sb


static func make_progressbar_fill_style(fill_color: Color = COLOR_AMBER) -> StyleBoxFlat:
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = fill_color
	sb.set_corner_radius_all(3)
	return sb


static func make_slider_track_style(bg: Color = Color(0.10, 0.075, 0.055, 0.95)) -> StyleBoxFlat:
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = bg
	sb.border_color = Color(0.45, 0.33, 0.20, 0.80)
	sb.set_border_width_all(1)
	sb.set_corner_radius_all(3)
	sb.content_margin_top = 3.0
	sb.content_margin_bottom = 3.0
	return sb


static func make_card_style(
	bg: Color = COLOR_WALNUT,
	border: Color = COLOR_AMBER,
	border_width: int = 2,
	radius: int = 8,
	shadow_size: int = 10,
) -> StyleBoxFlat:
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = bg
	sb.border_color = border
	sb.set_border_width_all(border_width)
	sb.set_corner_radius_all(radius)
	sb.set_content_margin_all(10)
	sb.shadow_color = COLOR_CARD_SHADOW
	sb.shadow_size = shadow_size
	sb.shadow_offset = Vector2(0.0, 4.0)
	return sb


static func make_slot_style(active: bool = false, radius: int = 6) -> StyleBoxFlat:
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = Color(0.210, 0.150, 0.100, 0.94) if active else Color(0.115, 0.085, 0.062, 0.86)
	sb.border_color = COLOR_GOLD if active else Color(0.480, 0.355, 0.220, 0.72)
	sb.set_border_width_all(2 if active else 1)
	sb.set_corner_radius_all(radius)
	sb.set_content_margin_all(4)
	if active:
		sb.shadow_color = Color(0.851, 0.608, 0.220, 0.28)
		sb.shadow_size = 4
	return sb


static func get_theme() -> Theme:
	if _theme != null:
		return _theme
	var t: Theme = Theme.new()
	var font: Font = _ensure_font()
	t.default_font_size = 14
	_apply_font_to_theme(t, font)

	var btn_normal: StyleBoxFlat = _make_button_style(COLOR_WALNUT_BTN, COLOR_AMBER, 1)
	var btn_hover: StyleBoxFlat = _make_button_style(COLOR_WALNUT_HOVER, COLOR_GOLD, 1)
	var btn_pressed: StyleBoxFlat = _make_button_style(COLOR_WALNUT_PRESSED, COLOR_AMBER, 1)
	var btn_disabled: StyleBoxFlat = _make_button_style(COLOR_WALNUT_DISABLED, COLOR_BORDER_DISABLED, 1)

	t.set_color("font_color", "Label", COLOR_CREAM)
	t.set_color("font_shadow_color", "Label", COLOR_SHADOW)
	t.set_constant("shadow_offset_x", "Label", 1)
	t.set_constant("shadow_offset_y", "Label", 1)

	t.set_color("font_color", "Button", COLOR_CREAM)
	t.set_color("font_hover_color", "Button", COLOR_GOLD)
	t.set_color("font_pressed_color", "Button", COLOR_AMBER)
	t.set_color("font_disabled_color", "Button", COLOR_MUTED)
	t.set_stylebox("normal", "Button", btn_normal)
	t.set_stylebox("hover", "Button", btn_hover)
	t.set_stylebox("pressed", "Button", btn_pressed)
	t.set_stylebox("disabled", "Button", btn_disabled)

	var le_normal: StyleBoxFlat = _make_button_style(COLOR_WALNUT_DEEP, COLOR_AMBER, 1)
	var le_focus: StyleBoxFlat = _make_button_style(Color(0.125, 0.092, 0.068, 0.98), COLOR_GOLD, 2)
	t.set_color("font_color", "LineEdit", COLOR_CREAM)
	t.set_color("font_placeholder_color", "LineEdit", COLOR_MUTED)
	t.set_color("caret_color", "LineEdit", COLOR_GOLD)
	t.set_stylebox("normal", "LineEdit", le_normal)
	t.set_stylebox("focus", "LineEdit", le_focus)

	t.set_color("default_color", "RichTextLabel", COLOR_CREAM)

	t.set_color("font_color", "CheckButton", COLOR_CREAM)
	t.set_color("font_hover_color", "CheckButton", COLOR_GOLD)
	t.set_color("font_pressed_color", "CheckButton", COLOR_AMBER)
	t.set_color("font_disabled_color", "CheckButton", COLOR_MUTED)

	t.set_color("font_color", "OptionButton", COLOR_CREAM)
	t.set_color("font_hover_color", "OptionButton", COLOR_GOLD)
	t.set_color("font_pressed_color", "OptionButton", COLOR_AMBER)
	t.set_color("font_disabled_color", "OptionButton", COLOR_MUTED)
	t.set_stylebox("normal", "OptionButton", btn_normal)
	t.set_stylebox("hover", "OptionButton", btn_hover)
	t.set_stylebox("pressed", "OptionButton", btn_pressed)
	t.set_stylebox("disabled", "OptionButton", btn_disabled)

	t.set_color("font_color", "PopupMenu", COLOR_CREAM)
	t.set_color("font_hover_color", "PopupMenu", COLOR_GOLD)

	t.set_stylebox("background", "ProgressBar", make_progressbar_bg_style())
	t.set_stylebox("fill", "ProgressBar", make_progressbar_fill_style(COLOR_AMBER))

	t.set_stylebox("slider", "HSlider", make_slider_track_style())
	t.set_stylebox("grabber_area", "HSlider", make_slider_track_style(COLOR_AMBER))
	t.set_stylebox("grabber_area_highlight", "HSlider", make_slider_track_style(COLOR_GOLD))

	_theme = t
	return _theme


static func make_panel_style(
	bg: Color = COLOR_WALNUT,
	border: Color = COLOR_AMBER,
	border_width: int = 2,
	radius: int = 6,
	use_wood_texture: bool = false,
) -> StyleBox:
	if use_wood_texture:
		if _wood_tex == null and _wood_tex_path != "":
			_wood_tex = _load_png_tex(_wood_tex_path)
		if _wood_tex != null:
			var sbt: StyleBoxTexture = StyleBoxTexture.new()
			sbt.texture = _wood_tex
			sbt.texture_margin_left = 8.0
			sbt.texture_margin_top = 8.0
			sbt.texture_margin_right = 8.0
			sbt.texture_margin_bottom = 8.0
			sbt.content_margin_left = 8.0
			sbt.content_margin_top = 8.0
			sbt.content_margin_right = 8.0
			sbt.content_margin_bottom = 8.0
			sbt.modulate_color = bg
			return sbt
	var sb: StyleBoxFlat = StyleBoxFlat.new()
	sb.bg_color = bg
	sb.border_color = border
	sb.set_border_width_all(border_width)
	sb.set_corner_radius_all(radius)
	sb.set_content_margin_all(8)
	return sb


static func make_label(txt: String = "", color: Color = COLOR_CREAM, font_size: int = 14) -> Label:
	var lbl: Label = Label.new()
	lbl.text = txt
	lbl.add_theme_color_override("font_color", color)
	lbl.add_theme_color_override("font_shadow_color", COLOR_SHADOW)
	lbl.add_theme_constant_override("shadow_offset_x", 1)
	lbl.add_theme_constant_override("shadow_offset_y", 1)
	lbl.add_theme_font_size_override("font_size", font_size)
	return lbl


static func make_section_header(txt: String) -> Label:
	var lbl: Label = make_label(txt, COLOR_GOLD, 13)
	return lbl


static func make_button(txt: String, allow_focus: bool = false) -> Button:
	var btn: Button = Button.new()
	btn.text = txt
	btn.focus_mode = Control.FOCUS_ALL if allow_focus else Control.FOCUS_NONE
	btn.add_theme_color_override("font_color", COLOR_CREAM)
	btn.add_theme_color_override("font_hover_color", COLOR_GOLD)
	btn.add_theme_color_override("font_pressed_color", COLOR_AMBER)
	btn.add_theme_color_override("font_disabled_color", COLOR_MUTED)
	btn.add_theme_stylebox_override("normal", _make_button_style(COLOR_WALNUT_BTN, COLOR_AMBER, 1))
	btn.add_theme_stylebox_override("hover", _make_button_style(COLOR_WALNUT_HOVER, COLOR_GOLD, 1))
	btn.add_theme_stylebox_override("pressed", _make_button_style(COLOR_WALNUT_PRESSED, COLOR_AMBER, 1))
	btn.add_theme_stylebox_override("disabled", _make_button_style(COLOR_WALNUT_DISABLED, COLOR_BORDER_DISABLED, 1))
	return btn
