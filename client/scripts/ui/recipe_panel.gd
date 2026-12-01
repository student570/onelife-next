class_name RecipePanel
extends PanelContainer
## In-game recipe/tech-tree lookup panel ([T] toggle) powered by ClientCatalogBundle.transitions.

const UiThemeScript = preload("res://scripts/ui/ui_theme.gd")

var asset_loader: AssetBundleLoader = null
var _search_edit: LineEdit = null
var _list_box: VBoxContainer = null
var _recipe_log: RichTextLabel = null


func _init() -> void:
	anchor_left = 0.5
	anchor_right = 0.5
	anchor_top = 0.5
	anchor_bottom = 0.5
	offset_left = -280.0
	offset_right = 280.0
	offset_top = -180.0
	offset_bottom = 180.0
	visible = false
	add_theme_stylebox_override("panel", UiThemeScript.make_panel_style())

	var vbox: VBoxContainer = VBoxContainer.new()
	add_child(vbox)

	var hdr: HBoxContainer = HBoxContainer.new()
	vbox.add_child(hdr)
	var title: Label = UiThemeScript.make_label("合成配方查询 [T]", UiThemeScript.COLOR_AMBER, 16)
	title.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	hdr.add_child(title)
	var close_btn: Button = UiThemeScript.make_button("X")
	close_btn.pressed.connect(func() -> void: toggle_panel())
	hdr.add_child(close_btn)

	var srow: HBoxContainer = HBoxContainer.new()
	vbox.add_child(srow)
	_search_edit = LineEdit.new()
	_search_edit.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_search_edit.placeholder_text = "输入物品名称或 ID 搜索..."
	_search_edit.text_submitted.connect(func(_t: String) -> void: _refresh_search())
	srow.add_child(_search_edit)
	var sbtn: Button = UiThemeScript.make_button("搜索")
	sbtn.pressed.connect(_refresh_search)
	srow.add_child(sbtn)

	var split: HBoxContainer = HBoxContainer.new()
	split.size_flags_vertical = Control.SIZE_EXPAND_FILL
	vbox.add_child(split)

	var sc_left: ScrollContainer = ScrollContainer.new()
	sc_left.custom_minimum_size = Vector2(200.0, 0.0)
	split.add_child(sc_left)
	_list_box = VBoxContainer.new()
	sc_left.add_child(_list_box)

	_recipe_log = RichTextLabel.new()
	_recipe_log.bbcode_enabled = false
	_recipe_log.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	_recipe_log.size_flags_vertical = Control.SIZE_EXPAND_FILL
	split.add_child(_recipe_log)


func toggle_panel() -> void:
	visible = not visible
	if visible:
		_refresh_search()
		if _search_edit != null:
			_search_edit.grab_focus()
	elif _search_edit != null:
		_search_edit.release_focus()


func _refresh_search() -> void:
	for ch: Node in _list_box.get_children():
		_list_box.remove_child(ch)
		ch.queue_free()
	if asset_loader == null or not asset_loader.loaded:
		_recipe_log.text = "资产包未加载"
		return
	var ids: Array[int] = asset_loader.search_objects(_search_edit.text, 25)
	for oid: int in ids:
		var lbl: String = "%s (#%d)" % [asset_loader.get_object_display_name(oid), oid]
		var btn: Button = UiThemeScript.make_button(lbl)
		btn.alignment = HORIZONTAL_ALIGNMENT_LEFT
		btn.pressed.connect(func() -> void: _show_recipes(oid))
		_list_box.add_child(btn)


func _show_recipes(oid: int) -> void:
	_recipe_log.clear()
	if asset_loader == null:
		return
	var recipes: Array[Dictionary] = asset_loader.get_recipes_for(oid, 20)
	if recipes.is_empty():
		_recipe_log.add_text("暂无相关合成配方")
		return
	for r: Dictionary in recipes:
		var a: String = _fmt_id(int(r.get("actor", 0)))
		var t: String = _fmt_id(int(r.get("target", 0)))
		var na: String = _fmt_id(int(r.get("new_actor", 0)))
		var nt: String = _fmt_id(int(r.get("new_target", 0)))
		_recipe_log.add_text("%s + %s -> %s + %s\n" % [a, t, na, nt])


func _fmt_id(oid: int) -> String:
	if oid == -1:
		return "时间/自动"
	if oid <= 0:
		return "空"
	return asset_loader.get_object_display_name(oid) if asset_loader != null else "#%d" % oid
