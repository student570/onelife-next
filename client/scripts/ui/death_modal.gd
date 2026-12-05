class_name DeathModal
extends PanelContainer
## Centered death memorial modal displaying all DeathSummary fields in a clean grid card.

const REASON_LABELS: Dictionary = {
	"starvation": "饥饿而死",
	"old_age": "寿终正寝",
	"murder": "遭人杀害",
	"bleeding": "失血过多",
	"hypothermia": "严寒冻死",
	"hyperthermia": "酷热中暑",
	"suicide": "自我了断",
	"unknown": "未知原因",
	"admin_kill": "管理员处决",
	"animal_attack": "遭野兽袭击",
	"apocalypse": "末日降临",
}

const REASON_EPITAPHS: Dictionary = {
	"old_age": {
		"subtitle": "圆满走过一生，薪火已交予后人",
		"tip": "你安详度过了完整的一生，家族与技艺因你而延续。",
	},
	"starvation": {
		"subtitle": "饥肠辘辘，倒在了奔波的路上",
		"tip": "复盘提示：饱食降至 3 格时尽早觅食，尝试不同食物积累 YUM 加成。",
	},
	"bleeding": {
		"subtitle": "伤重失血，未能撑到救治",
		"tip": "复盘提示：流血时请尽快使用绷带或无菌羊毛垫（蛇咬需抗蛇毒道具）或输入 /bandage。",
	},
	"hypothermia": {
		"subtitle": "寒风刺骨，体温耗尽",
		"tip": "复盘提示：远离极寒雪原、穿戴保暖衣物并靠近火堆或室内墙体。",
	},
	"hyperthermia": {
		"subtitle": "烈日灼心，暑热难耐",
		"tip": "复盘提示：脱下厚重衣物、远离沙漠与炉火，回到温带或阴凉处降温。",
	},
	"murder": {
		"subtitle": "厄运突至，命丧他人之手",
		"tip": "复盘提示：警惕陌生武装人员，必要时远离冲突或使用 /curse 标记恶意玩家。",
	},
	"animal_attack": {
		"subtitle": "荒野凶险，遭遇猛兽袭击",
		"tip": "复盘提示：经过沼泽、荒原或雪地时留意野兽出没，携带武器与绷带更安全。",
	},
	"suicide": {
		"subtitle": "你选择提前合上了这一章",
		"tip": "下一世随时可以重新出发，祝你开启更精彩的人生。",
	},
	"apocalypse": {
		"subtitle": "天地倾覆，纪元在此终结",
		"tip": "旧纪元已落幕，新的文明将在废墟之上重生。",
	},
	"admin_kill": {
		"subtitle": "命运被世界法则提前画上句点",
		"tip": "复盘提示：如有疑问可向服务器管理员反馈。",
	},
	"unknown": {
		"subtitle": "薪火相传，生生不息",
		"tip": "每一次告别都是下一段旅程的起点。",
	},
}

signal return_to_login_requested
signal rejoin_world_requested

var _title_lbl: Label = null
var _subtitle_lbl: Label = null
var _tip_lbl: Label = null
var _grid: GridContainer = null
var _field_vals: Dictionary = {}
var _summary_text: String = ""
var _copy_btn: Button = null
var _rejoin_btn: Button = null
var _confirm_btn: Button = null
var _confirming: bool = false


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	grow_horizontal = Control.GROW_DIRECTION_BOTH
	grow_vertical = Control.GROW_DIRECTION_BOTH
	offset_left = -270.0
	offset_right = 270.0
	offset_top = -195.0
	offset_bottom = 195.0
	custom_minimum_size = Vector2(520.0, 380.0)
	z_index = 50
	visible = false
	theme = UiTheme.get_theme()
	add_theme_stylebox_override(
		"panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT, UiTheme.COLOR_GOLD, 3, 10, 14)
	)

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 8)
	add_child(vbox)

	_title_lbl = UiTheme.make_label("此生已尽 · 人生纪念卡", UiTheme.COLOR_GOLD, 21)
	_title_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(_title_lbl)

	_subtitle_lbl = UiTheme.make_label("薪火相传，生生不息", UiTheme.COLOR_MUTED, 13)
	_subtitle_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_subtitle_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	vbox.add_child(_subtitle_lbl)

	var card: PanelContainer = PanelContainer.new()
	card.size_flags_vertical = Control.SIZE_EXPAND_FILL
	card.add_theme_stylebox_override(
		"panel", UiTheme.make_panel_style(UiTheme.COLOR_WALNUT_DEEP, Color(0.65, 0.48, 0.24, 0.72), 1, 6)
	)
	vbox.add_child(card)

	_grid = GridContainer.new()
	_grid.columns = 2
	_grid.add_theme_constant_override("h_separation", 16)
	_grid.add_theme_constant_override("v_separation", 6)
	card.add_child(_grid)

	var fields: Array[String] = ["姓名", "享年", "死因", "灵魂 ID", "家族始祖", "美食加成", "生前羁绊数"]
	for fname: String in fields:
		var k_lbl: Label = UiTheme.make_label(fname + ":", UiTheme.COLOR_AMBER, 13)
		k_lbl.custom_minimum_size = Vector2(110.0, 0.0)
		_grid.add_child(k_lbl)
		var v_lbl: Label = UiTheme.make_label("-", UiTheme.COLOR_CREAM, 14)
		v_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		v_lbl.clip_text = true
		v_lbl.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		_grid.add_child(v_lbl)
		_field_vals[fname] = v_lbl

	_tip_lbl = UiTheme.make_label("", UiTheme.COLOR_MUTED, 12)
	_tip_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	_tip_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	vbox.add_child(_tip_lbl)

	var btn_row: HBoxContainer = HBoxContainer.new()
	btn_row.add_theme_constant_override("separation", 8)
	vbox.add_child(btn_row)

	_copy_btn = UiTheme.make_button("复制纪念卡")
	_copy_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_copy_btn.custom_minimum_size = Vector2(0.0, 34.0)
	var _ce: int = _copy_btn.pressed.connect(_on_copy_pressed)
	btn_row.add_child(_copy_btn)

	_rejoin_btn = UiTheme.make_button("重新进入世界")
	_rejoin_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_rejoin_btn.custom_minimum_size = Vector2(0.0, 34.0)
	_ce = _rejoin_btn.pressed.connect(_on_rejoin_pressed)
	btn_row.add_child(_rejoin_btn)

	_confirm_btn = UiTheme.make_button("返回登录")
	_confirm_btn.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_confirm_btn.custom_minimum_size = Vector2(0.0, 34.0)
	_ce = _confirm_btn.pressed.connect(_on_confirm_pressed)
	btn_row.add_child(_confirm_btn)


func _set_field(key: String, val: String, col: Color = UiTheme.COLOR_CREAM) -> void:
	if _field_vals.has(key):
		var raw: Variant = _field_vals[key]
		if raw is Label:
			var lbl: Label = raw
			lbl.text = val
			lbl.add_theme_color_override("font_color", col)


func show_death(msg: Dictionary) -> void:
	_confirming = false
	if _confirm_btn != null:
		_confirm_btn.disabled = false
	if _rejoin_btn != null:
		_rejoin_btn.disabled = false
	if _copy_btn != null:
		_copy_btn.text = "复制纪念卡"
		_copy_btn.disabled = false
	var raw_cname: Variant = msg.get("character_name", "无名者")
	var cname: String = str(raw_cname).strip_edges() if raw_cname != null else ""
	if cname == "" or cname == "<null>":
		cname = "无名者"
	var age_yrs: int = HudStatsBinder.safe_int(msg, "age_years", 0)
	var raw_reason_v: Variant = msg.get("death_reason", "")
	var raw_reason: String = str(raw_reason_v).strip_edges() if raw_reason_v != null else ""
	if raw_reason == "" or raw_reason == "<null>":
		raw_reason = "unknown"
	var reason: String = str(REASON_LABELS.get(raw_reason, raw_reason))
	var epitaph_v: Variant = REASON_EPITAPHS.get(raw_reason, REASON_EPITAPHS["unknown"])
	var epitaph: Dictionary = epitaph_v if epitaph_v is Dictionary else {}
	var sub_txt: String = str(epitaph.get("subtitle", "薪火相传，生生不息"))
	var tip_txt: String = str(epitaph.get("tip", ""))
	if _subtitle_lbl != null:
		_subtitle_lbl.text = sub_txt
		_subtitle_lbl.add_theme_color_override("font_color", UiTheme.COLOR_MINT if raw_reason == "old_age" else UiTheme.COLOR_AMBER)
	if _tip_lbl != null:
		_tip_lbl.text = tip_txt
		_tip_lbl.visible = tip_txt != ""
	var soul_id: Variant = msg.get("soul_id", null)
	var soul_str: String = str(soul_id).strip_edges() if soul_id != null else ""
	var soul_txt: String = soul_str if (soul_str != "" and soul_str != "<null>") else "未觉醒"
	var eve_id: int = HudStatsBinder.safe_int(msg, "lineage_eve_id", 0)
	var eve_txt: String = "#%d" % eve_id if eve_id > 0 else "无（独立谱系）"
	var yum: int = HudStatsBinder.safe_int(msg, "yum_bonus", 0)
	var bonds: int = HudStatsBinder.safe_int(msg, "active_bond_count", 0)

	_set_field("姓名", cname, UiTheme.COLOR_GOLD)
	_set_field("享年", "%d 岁" % age_yrs)
	_set_field("死因", reason, UiTheme.COLOR_CRIMSON if raw_reason != "old_age" else UiTheme.COLOR_MINT)
	_set_field("灵魂 ID", soul_txt)
	_set_field("家族始祖", eve_txt)
	_set_field("美食加成", "+%d" % yum, UiTheme.COLOR_AMBER)
	_set_field("生前羁绊数", "%d" % bonds)

	_summary_text = (
		"姓名: %s\n享年: %d 岁\n死因: %s\n灵魂 ID: %s\n家族始祖: %s\n美食加成: %d\n生前羁绊数: %d"
		% [cname, age_yrs, reason, soul_txt, eve_txt, yum, bonds]
	)
	visible = true


func adapt_to_viewport(vp_size: Vector2) -> void:
	if vp_size.x <= 0.0 or vp_size.y <= 0.0:
		return
	var target_w: float = minf(540.0, maxf(1.0, vp_size.x - 32.0))
	var target_h: float = minf(400.0, maxf(1.0, vp_size.y - 32.0))
	custom_minimum_size = Vector2(target_w, target_h)
	offset_left = -target_w * 0.5
	offset_right = target_w * 0.5
	offset_top = -target_h * 0.5
	offset_bottom = target_h * 0.5


func reset() -> void:
	_confirming = false
	visible = false
	_summary_text = ""
	if _subtitle_lbl != null:
		_subtitle_lbl.text = "薪火相传，生生不息"
		_subtitle_lbl.add_theme_color_override("font_color", UiTheme.COLOR_MUTED)
	if _tip_lbl != null:
		_tip_lbl.text = ""
		_tip_lbl.visible = false
	for k: Variant in _field_vals.keys():
		_set_field(str(k), "-")
	if _copy_btn != null:
		_copy_btn.text = "复制纪念卡"
		_copy_btn.disabled = false
	if _confirm_btn != null:
		_confirm_btn.disabled = false
	if _rejoin_btn != null:
		_rejoin_btn.disabled = false


func is_modal_open() -> bool:
	return visible


func get_summary_text() -> String:
	return _summary_text


func _on_copy_pressed() -> void:
	if _summary_text == "":
		return
	DisplayServer.clipboard_set(_summary_text)
	if _copy_btn != null:
		_copy_btn.text = "已复制 ✓"


func _on_rejoin_pressed() -> void:
	if _confirming or not visible:
		return
	_confirming = true
	if _rejoin_btn != null:
		_rejoin_btn.disabled = true
	if _confirm_btn != null:
		_confirm_btn.disabled = true
	visible = false
	rejoin_world_requested.emit()


func _on_confirm_pressed() -> void:
	if _confirming or not visible:
		return
	_confirming = true
	if _confirm_btn != null:
		_confirm_btn.disabled = true
	if _rejoin_btn != null:
		_rejoin_btn.disabled = true
	visible = false
	return_to_login_requested.emit()
