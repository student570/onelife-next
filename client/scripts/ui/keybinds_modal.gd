class_name KeybindsModal
extends PanelContainer
## Grouped keyboard shortcuts and common chat commands reference modal ([H] toggle).

signal panel_toggled(is_open: bool)

const SHORTCUT_GROUPS: Array[Dictionary] = [
	{
		"title": "基础移动与交互",
		"items": [
			["W / A / S / D 或 方向键", "角色移动"],
			["左键点击地面 / 物体", "自动寻路移动 / 拾取或使用物体"],
			["右键点击容器 / 坐骑", "存取容器物品 / 骑乘或下马"],
			["鼠标滚轮", "镜头缩放"],
			["E / Q / C / M", "拾取 / 放下 / 交换 / 骑乘与下马"],
			["F", "食用手持食物（手持非食物时使用脚下或前方物体）"],
			["Space", "镜头暂停跟随 / 恢复跟随"],
			["装备栏手持槽（左键）", "点击手持槽直接查询当前物品配方"],
			["装备栏衣物槽（左/右键）", "穿戴/脱下衣物，背包类衣物支持右键存取"],
			["容器子槽 / +N 翻页", "点击容器或载具子槽取出物品，点击 +N 翻页浏览"],
		],
	},
	{
		"title": "界面与功能面板",
		"items": [
			["T / Shift+T", "打开或关闭配方图鉴 / Shift+T 快速查悬停物配方"],
			["R", "打开 / 关闭 社交羁绊面板"],
			["H", "打开 / 关闭 快捷键与命令速查"],
			["点击右下罗盘", "展开 / 收起 区域小地图"],
			["Tab / Shift+Tab", "切换下一条 / 上一条新手提示"],
			["Enter / 右上角【聊天】", "弹出聊天框并聚焦输入（点击【聊天】或按 ESC 收起）"],
			["/（聊天内按 Tab）", "预填 / 指令前缀；输入斜杠命令时按 Tab 自动补全"],
			["ESC 设置菜单", "含音频画质、E 键模拟右键开关与重玩新手教程入口"],
			["F1 / V（管理员）", "打开管理员控制台 / 切换 VOG 上帝视角"],
		],
	},
	{
		"title": "角色、生存与社交指令",
		"items": [
			["/help", "查看服务器完整指令帮助"],
			["I AM <名>", "夏娃 14 岁 / 满 18 岁觉醒灵魂均可自命名"],
			["/name <名>", "角色自命名指令（与 I AM <名> 等价）"],
			["YOU ARE <名>", "母亲为怀中或身旁子女取名"],
			["/curse <名>  /  CURSE YOU <名>", "诅咒附近玩家"],
			["/forgive <名>", "宽恕已诅咒玩家（亦支持 FORGIVE <名>）"],
			["/home", "查看家园坐标、距当前位置距离与方位"],
			["/prop <info|trust|untrust|release>  /trust <名>  /untrust <名>", "查看/管理领地与信任名单，或放弃领地"],
			["/kin  /fam", "查看当前家族成员 / 查看家族始祖与出生提示"],
			["/read  /write <内容>", "阅读铭文或纸条 / 在可书写物体上刻字留言"],
			["/bandage  /heal <名>", "使用绷带或药膏包扎/治疗自己或附近玩家"],
			["/follow <名>  /lead <名>", "跟随指定玩家或认其为领袖"],
			["/unfol  /exile <名>", "取消跟随 / 驱逐家族追随者"],
			["/order <号令>", "向附近玩家与追随者广播 [号令] 指令消息"],
			["/invite <lover|bestie|bro|family> [名]  /accept  /decline", "邀请结缘 / 接受邀请 / 拒绝邀请"],
			["/rel  /unrel <名>", "查看社交羁绊列表 / 解除社交关系"],
			["/find  /soul", "定位羁绊好友方位 / 查看当前灵魂信息"],
			["/die", "主动自我了断当前人生"],
		],
	},
	{
		"title": "表情与客户端实用指令",
		"items": [
			["/happy /sad /mad /angry /ill /joy", "发送角色表情（支持 /smile /cry 等别名）"],
			["/shock /love /wink /blush", "发送角色表情（其余表情）"],
			["/fps  /ping  /net", "切换帧率 / 延迟 / 网络状态显示"],
			["/nochat  /yeschat", "屏蔽或恢复普通玩家聊天"],
			["/hideui", "切换隐藏 / 显示游戏 HUD 界面"],
			["/blacklist <名>", "将玩家加入或移出本地聊天黑名单"],
			["/disconnect", "手动断开连接并返回登录界面"],
		],
	},
]

var _content_box: VBoxContainer = null


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	grow_horizontal = Control.GROW_DIRECTION_BOTH
	grow_vertical = Control.GROW_DIRECTION_BOTH
	offset_left = -310.0
	offset_right = 310.0
	offset_top = -230.0
	offset_bottom = 230.0
	custom_minimum_size = Vector2(560.0, 400.0)
	visible = false
	theme = UiTheme.get_theme()
	add_theme_stylebox_override(
		"panel", UiTheme.make_card_style(UiTheme.COLOR_WALNUT, UiTheme.COLOR_GOLD, 2, 10, 12)
	)

	var vbox: VBoxContainer = VBoxContainer.new()
	vbox.add_theme_constant_override("separation", 8)
	add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title_lbl: Label = UiTheme.make_label("快捷键与命令速查 [H]", UiTheme.COLOR_GOLD, 17)
	title_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title_lbl)

	var close_btn: Button = UiTheme.make_button("X")
	var _ce: int = close_btn.pressed.connect(func() -> void: set_panel_visible(false))
	hdr.add_child(close_btn)

	var scroll: ScrollContainer = ScrollContainer.new()
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	vbox.add_child(scroll)

	_content_box = VBoxContainer.new()
	_content_box.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_content_box.add_theme_constant_override("separation", 10)
	scroll.add_child(_content_box)

	for group: Dictionary in SHORTCUT_GROUPS:
		_add_group_card(str(group.get("title", "")), group.get("items", []))

	var foot_lbl: Label = UiTheme.make_label("按 [H] 或 [ESC] 关闭此帮助窗口", UiTheme.COLOR_MUTED, 11)
	foot_lbl.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	vbox.add_child(foot_lbl)


func _add_group_card(title: String, raw_items: Variant) -> void:
	var card: PanelContainer = PanelContainer.new()
	card.add_theme_stylebox_override(
		"panel", UiTheme.make_panel_style(UiTheme.COLOR_WALNUT_DEEP, Color(0.55, 0.40, 0.22, 0.65), 1, 6)
	)
	_content_box.add_child(card)

	var cv: VBoxContainer = VBoxContainer.new()
	cv.add_theme_constant_override("separation", 4)
	card.add_child(cv)

	cv.add_child(UiTheme.make_section_header(title))

	var items: Array = raw_items if raw_items is Array else []
	for pair_v: Variant in items:
		if not (pair_v is Array):
			continue
		var pair: Array = pair_v
		if pair.size() < 2:
			continue
		var row: HBoxContainer = HBoxContainer.new()
		row.add_theme_constant_override("separation", 10)
		cv.add_child(row)

		var k_lbl: Label = UiTheme.make_label(str(pair[0]), UiTheme.COLOR_AMBER, 12)
		k_lbl.custom_minimum_size = Vector2(180.0, 0.0)
		k_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		row.add_child(k_lbl)

		var d_lbl: Label = UiTheme.make_label(str(pair[1]), UiTheme.COLOR_CREAM, 12)
		d_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		d_lbl.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		row.add_child(d_lbl)


func adapt_to_viewport(vp_size: Vector2) -> void:
	if vp_size.x <= 0.0 or vp_size.y <= 0.0:
		return
	var target_w: float = minf(620.0, maxf(1.0, vp_size.x - 32.0))
	var target_h: float = minf(480.0, maxf(1.0, vp_size.y - 32.0))
	custom_minimum_size = Vector2(target_w, target_h)
	offset_left = -target_w * 0.5
	offset_right = target_w * 0.5
	offset_top = -target_h * 0.5
	offset_bottom = target_h * 0.5


func set_panel_visible(open: bool) -> void:
	var changed: bool = visible != open
	visible = open
	if changed:
		panel_toggled.emit(visible)


func toggle_panel() -> void:
	set_panel_visible(not visible)


func reset() -> void:
	set_panel_visible(false)


func get_group_count() -> int:
	return SHORTCUT_GROUPS.size()
