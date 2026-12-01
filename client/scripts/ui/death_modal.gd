class_name DeathModal
extends PanelContainer
## Centered death summary modal displaying all DeathSummary fields until dismissed.

const UiThemeScript = preload("res://scripts/ui/ui_theme.gd")
const REASON_LABELS: Dictionary = {
	"starvation": "饥饿而死",
	"old_age": "寿终正寝",
	"murder": "遭人杀害",
	"bleeding": "失血过多",
	"hypothermia": "严寒冻死",
	"hyperthermia": "酷热中暑",
	"suicide": "自行了断",
}

signal return_to_login_requested

var _backdrop: ColorRect = null
var _title_lbl: Label = null
var _body_lbl: Label = null


func _init() -> void:
	_backdrop = ColorRect.new()
	_backdrop.color = Color(0.0, 0.0, 0.0, 0.65)
	_backdrop.set_anchors_preset(Control.PRESET_FULL_RECT)
	_backdrop.mouse_filter = Control.MOUSE_FILTER_STOP
	_backdrop.visible = false
	_backdrop.z_index = -1
	add_child(_backdrop)

	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	offset_left = -250.0
	offset_right = 250.0
	offset_top = -145.0
	offset_bottom = 145.0
	visible = false
	add_theme_stylebox_override("panel", UiThemeScript.make_panel_style(UiThemeScript.COLOR_WALNUT, UiThemeScript.COLOR_AMBER, 3, 8))

	var vbox: VBoxContainer = VBoxContainer.new()
	add_child(vbox)

	_title_lbl = UiThemeScript.make_label("此生已尽", UiThemeScript.COLOR_AMBER, 20)
	vbox.add_child(_title_lbl)

	_body_lbl = UiThemeScript.make_label("", UiThemeScript.COLOR_CREAM, 15)
	_body_lbl.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vbox.add_child(_body_lbl)

	var btn: Button = UiThemeScript.make_button("确认 / 返回登录")
	btn.pressed.connect(_on_confirm_pressed)
	vbox.add_child(btn)


func show_death(msg: Dictionary) -> void:
	var cname: String = str(msg.get("character_name", "无名者"))
	if cname == "":
		cname = "无名者"
	var age_yrs: int = int(msg.get("age_years", 0))
	var raw_reason: String = str(msg.get("death_reason", "unknown"))
	var reason: String = str(REASON_LABELS.get(raw_reason, raw_reason))
	var soul_id: Variant = msg.get("soul_id", null)
	var soul_txt: String = str(soul_id) if (soul_id != null and str(soul_id) != "") else "未觉醒"
	var eve_id: int = int(msg.get("lineage_eve_id", 0))
	var yum: int = int(msg.get("yum_bonus", 0))
	var bonds: int = int(msg.get("active_bond_count", 0))
	_body_lbl.text = (
		"姓名: %s\n享年: %d 岁\n死因: %s\n灵魂 ID: %s\n家族始祖: #%d\n美食加成: %d\n生前羁绊数: %d"
		% [cname, age_yrs, reason, soul_txt, eve_id, yum, bonds]
	)
	if _backdrop != null:
		_backdrop.visible = true
	visible = true


func is_modal_open() -> bool:
	return visible


func get_summary_text() -> String:
	return _body_lbl.text if _body_lbl != null else ""


func _on_confirm_pressed() -> void:
	if _backdrop != null:
		_backdrop.visible = false
	visible = false
	return_to_login_requested.emit()
