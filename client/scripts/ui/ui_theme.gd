class_name UiTheme
extends RefCounted
## Shared 003.md walnut + warm amber gold + parchment cream UI theme helpers.

const COLOR_WALNUT: Color = Color(0.137, 0.102, 0.078, 0.92)
const COLOR_WALNUT_SOFT: Color = Color(0.137, 0.102, 0.078, 0.78)
const COLOR_AMBER: Color = Color(0.851, 0.608, 0.220, 1.0)
const COLOR_CREAM: Color = Color(0.945, 0.902, 0.824, 1.0)
const COLOR_GOLD: Color = Color(1.0, 0.843, 0.350, 1.0)
const COLOR_CRIMSON: Color = Color(0.920, 0.320, 0.280, 1.0)
const COLOR_MINT: Color = Color(0.520, 0.860, 0.560, 1.0)


static func make_panel_style(
	bg: Color = COLOR_WALNUT,
	border: Color = COLOR_AMBER,
	border_width: int = 2,
	radius: int = 6,
) -> StyleBoxFlat:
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
	lbl.add_theme_font_size_override("font_size", font_size)
	return lbl


static func make_button(txt: String) -> Button:
	var btn: Button = Button.new()
	btn.text = txt
	btn.focus_mode = Control.FOCUS_NONE
	btn.add_theme_color_override("font_color", COLOR_CREAM)
	return btn
