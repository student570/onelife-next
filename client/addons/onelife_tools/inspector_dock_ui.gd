@tool
class_name OneLifeInspectorDockUi
extends RefCounted
## UI builder and info/log formatting helper for OneLifeInspectorDock.


static func build_ui(dock: OneLifeInspectorDock) -> void:
	dock._search_timer = Timer.new()
	dock._search_timer.one_shot = true
	dock._search_timer.wait_time = OneLifeInspectorDock.SEARCH_DEBOUNCE_SEC
	var _ce: int = dock._search_timer.timeout.connect(dock._apply_search_filter)
	dock.add_child(dock._search_timer)

	dock._search_edit = LineEdit.new()
	dock._search_edit.placeholder_text = "ID / 中文名 / base_name"
	_ce = dock._search_edit.text_changed.connect(dock._on_search_changed)
	dock.add_child(dock._search_edit)

	dock._results = ItemList.new()
	dock._results.custom_minimum_size = Vector2(0.0, 100.0)
	_ce = dock._results.item_selected.connect(dock._on_result_selected)
	dock.add_child(dock._results)

	dock._preview_host = Control.new()
	dock._preview_host.custom_minimum_size = Vector2(0.0, 140.0)
	dock._preview_host.clip_contents = true
	_ce = dock._preview_host.resized.connect(dock._center_preview)
	dock.add_child(dock._preview_host)
	dock.preview_view = LayeredObjectView.new()
	dock.preview_view.position = Vector2(130.0, 100.0)
	dock._preview_host.add_child(dock.preview_view)
	dock._center_preview()

	var age_row: HFlowContainer = HFlowContainer.new()
	dock.add_child(age_row)
	for a: float in OneLifeInspectorDock.AGES:
		var ab: Button = Button.new()
		ab.text = "age %d" % int(a)
		_ce = ab.pressed.connect(dock.set_preview_age.bind(a))
		age_row.add_child(ab)
	dock._worn_check = CheckBox.new()
	dock._worn_check.text = "worn"
	_ce = dock._worn_check.toggled.connect(dock.set_preview_worn)
	age_row.add_child(dock._worn_check)
	dock._held_check = CheckBox.new()
	dock._held_check.text = "held"
	_ce = dock._held_check.toggled.connect(dock.set_preview_held)
	age_row.add_child(dock._held_check)

	var anim_row: HFlowContainer = HFlowContainer.new()
	dock.add_child(anim_row)
	var names: Array[String] = ["GROUND", "MOVING", "HELD"]
	var types: Array[int] = [LayeredAnimator.ANIM_GROUND, LayeredAnimator.ANIM_MOVING, LayeredAnimator.ANIM_HELD]
	for i: int in range(names.size()):
		var b: Button = Button.new()
		b.text = names[i]
		_ce = b.pressed.connect(dock.play_anim.bind(types[i]))
		anim_row.add_child(b)
	var pause_btn: Button = Button.new()
	pause_btn.text = "Pause"
	_ce = pause_btn.pressed.connect(dock.toggle_pause)
	anim_row.add_child(pause_btn)
	var reset_btn: Button = Button.new()
	reset_btn.text = "Reset"
	_ce = reset_btn.pressed.connect(dock.reset_anim)
	anim_row.add_child(reset_btn)

	dock._info = make_log(120.0)
	dock.add_child(dock._info)

	var tool_row: HBoxContainer = HBoxContainer.new()
	dock.add_child(tool_row)
	var reload_btn: Button = Button.new()
	reload_btn.text = "Reload"
	_ce = reload_btn.pressed.connect(dock.reload)
	tool_row.add_child(reload_btn)
	var audit_btn: Button = Button.new()
	audit_btn.text = "Audit"
	_ce = audit_btn.pressed.connect(dock.run_audit)
	tool_row.add_child(audit_btn)

	dock._report = make_log(160.0)
	dock.add_child(dock._report)


static func make_log(min_h: float) -> RichTextLabel:
	var rt: RichTextLabel = RichTextLabel.new()
	rt.bbcode_enabled = false
	rt.selection_enabled = true
	rt.scroll_following = false
	rt.custom_minimum_size = Vector2(0.0, min_h)
	return rt


static func build_info_lines(dock: OneLifeInspectorDock) -> Array[String]:
	var lines: Array[String] = []
	if dock.loader == null or dock.selected_id <= 0:
		return lines
	var oid: int = dock.selected_id
	var d: Dictionary = dock.loader.resolve_object(oid)
	lines.append("id: %d" % oid)
	lines.append("name: %s" % dock.loader.get_object_display_name(oid))
	lines.append("zh: %s" % dock._chinese_name(oid))
	lines.append("base_name: %s" % dock._base_name(oid))
	var chain: Array[String] = []
	var cur: int = oid
	var guard: int = 0
	while (dock.loader.dummy_overrides.has(cur) or dock.loader.dummy_overrides.has(str(cur))) and guard <= AssetAudit.MAX_DEPTH:
		var ov_v: Variant = dock.loader.dummy_overrides[cur] if dock.loader.dummy_overrides.has(cur) else dock.loader.dummy_overrides[str(cur)]
		var ov: Dictionary = ov_v if ov_v is Dictionary else {}
		cur = int(ov.get("parent_id", 0))
		chain.append(str(cur))
		guard += 1
	lines.append("parents: %s" % (" -> ".join(chain) if not chain.is_empty() else "(base)"))
	var layers_v: Variant = d.get("layers", [])
	var layer_count: int = 0
	if layers_v is Array:
		var layers_arr: Array = layers_v
		layer_count = layers_arr.size()
	lines.append("layers: %d" % layer_count)
	lines.append("active_layers: %d" % (dock.preview_view.get_active_layer_count() if dock.preview_view != null else 0))
	lines.append("clothing: %s" % str(d.get("clothing", "")))
	lines.append("creation_sound: %s" % str(d.get("creation_sound", "")))
	var anims: Array[String] = []
	var type_names: Dictionary = {
		LayeredAnimator.ANIM_GROUND: "GROUND",
		LayeredAnimator.ANIM_MOVING: "MOVING",
		LayeredAnimator.ANIM_HELD: "HELD",
	}
	for t_v: Variant in type_names.keys():
		var t: int = int(t_v)
		if dock.anim_loader != null and dock.anim_loader.has_animation(oid, t, dock.loader):
			anims.append(str(type_names[t_v]))
	lines.append("animations: %s" % (", ".join(anims) if not anims.is_empty() else "(none)"))
	return lines


static func write_log(rt: RichTextLabel, lines: Array[String], max_lines: int) -> void:
	if rt == null:
		return
	rt.clear()
	var n: int = mini(lines.size(), max_lines)
	for i: int in range(n):
		var is_err: bool = lines[i].begins_with("  !")
		var col: Color = Color(1.0, 0.5, 0.4) if is_err else Color(0.9, 0.9, 0.85)
		for seg: String in lines[i].split("\n"):
			rt.push_color(col)
			rt.add_text(seg)
			rt.pop()
			rt.newline()
