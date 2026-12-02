class_name DeathModal
extends PanelContainer
## Centered death summary modal displaying all DeathSummary fields until dismissed.

const UiThemeScript := preload("res://scripts/ui/ui_theme.gd")
const REASON_LABELS: Dictionary = {
	"starvation": "饥饿而死",
	"old_age": "寿终正寝",
	"murder": "遭人杀害",
	"bleeding": "失血过多",
	"hypothermia": "严寒冻死",
	"hyperthermia": "酷热中暑",
	"suicide": "自行了断",
	"unknown": "未知原因",
	"admin_kill": "管理员处决",
	"animal_attack": "遭野兽袭击",
}

signal return_to_login_requested

var _title_lbl: Label = null
var _body_lbl: Label = null
var _confirm_btn: Button = null
var _confirming: bool = false


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	grow_horizontal = Control.GROW_DIRECTION_BOTH
	grow_vertical = Control.GROW_DIRECTION_BOTH
	offset_left = -250.0
	offset_right = 250.0
	offset_top = -145.0
	offset_bottom = 145.0
	custom_minimum_size = Vector2(500.0, 290.0)
	z_index = 50
	visible = false
	add_theme_stylebox_override("panel", UiThemeScript.make_panel_style(UiThemeScript.COLOR_WALNUT, UiThemeScript.COLOR_AMBER, 3, 8))

	var vbox: VBoxContainer = VBoxContainer.new()
	add_child(vbox)

	_title_lbl = UiThemeScript.make_label("此生已尽", UiThemeScript.COLOR_AMBER, 20)
	vbox.add_child(_title_lbl)

	_body_lbl = UiThemeScript.make_label("", UiThemeScript.COLOR_CREAM, 15)
	_body_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_body_lbl.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vbox.add_child(_body_lbl)

	_confirm_btn = UiThemeScript.make_button("确认 / 返回登录")
	var _ce: int = _confirm_btn.pressed.connect(_on_confirm_pressed)
	vbox.add_child(_confirm_btn)


func show_death(msg: Dictionary) -> void:
	_confirming = false
	if _confirm_btn != null:
		_confirm_btn.disabled = false
	var cname: String = str(msg.get("character_name", "无名者"))
	if cname == "":
		cname = "无名者"
	var age_yrs: int = int(msg.get("age_years", 0))
	var raw_reason: String = str(msg.get("death_reason", "unknown"))
	var reason: String = str(REASON_LABELS.get(raw_reason, raw_reason))
	var soul_id: Variant = msg.get("soul_id", null)
	var soul_txt: String = str(soul_id) if (soul_id != null and str(soul_id) != "") else "未觉醒"
	var eve_id: int = int(msg.get("lineage_eve_id", 0))
	var eve_txt: String = "#%d" % eve_id if eve_id > 0 else "无（独立谱系）"
	var yum: int = int(msg.get("yum_bonus", 0))
	var bonds: int = int(msg.get("active_bond_count", 0))
	_body_lbl.text = (
		"姓名: %s\n享年: %d 岁\n死因: %s\n灵魂 ID: %s\n家族始祖: %s\n美食加成: %d\n生前羁绊数: %d"
		% [cname, age_yrs, reason, soul_txt, eve_txt, yum, bonds]
	)
	visible = true


func reset() -> void:
	_confirming = false
	visible = false
	if _body_lbl != null:
		_body_lbl.text = ""
	if _confirm_btn != null:
		_confirm_btn.disabled = false


func is_modal_open() -> bool:
	return visible


func get_summary_text() -> String:
	return _body_lbl.text if _body_lbl != null else ""


func _on_confirm_pressed() -> void:
	if _confirming or not visible:
		return
	_confirming = true
	if _confirm_btn != null:
		_confirm_btn.disabled = true
	visible = false
	return_to_login_requested.emit()
