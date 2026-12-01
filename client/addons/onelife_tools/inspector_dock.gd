@tool
class_name OneLifeInspectorDock
extends VBoxContainer
## Read-only asset/animation inspector. Never loads server_world.msgpack.

const AssetAuditScript = preload("res://addons/onelife_tools/asset_audit.gd")
const AnimationBundleLoaderScript = preload("res://scripts/assets/animation_bundle_loader.gd")
const LayeredObjectViewScript = preload("res://scripts/world/layered_object_view.gd")
const LayeredAnimatorScript = preload("res://scripts/world/layered_animator.gd")

const DEFAULT_CATALOG: String = "res://assets/client_catalog.msgpack"
const DEFAULT_ANIMS: String = "res://assets/client_animations.msgpack"
const DEFAULT_ROOT: String = "res://assets"
const MAX_RESULTS: int = 200
const MAX_LOG_LINES: int = 400
const AGES: Array[float] = [5.0, 20.0, 55.0]

var loader: AssetBundleLoader = null
var anim_loader: AnimationBundleLoaderScript = null
var assets_root: String = DEFAULT_ROOT
var catalog_path: String = DEFAULT_CATALOG
var anim_path: String = DEFAULT_ANIMS
var preview_view: LayeredObjectViewScript = null
var selected_id: int = 0
var preview_age: float = 20.0
var preview_worn: bool = false
var preview_held: bool = false
var anim_type: int = -1
var anim_paused: bool = false
var anim_elapsed: float = 0.0
var last_audit: Dictionary = {}

var _search_edit: LineEdit = null
var _results: ItemList = null
var _info: RichTextLabel = null
var _report: RichTextLabel = null
var _preview_host: Control = null
var _result_ids: Array[int] = []
var _worn_check: CheckBox = null
var _held_check: CheckBox = null


func _init() -> void:
	name = "OneLife"
	custom_minimum_size = Vector2(260.0, 400.0)


func _ready() -> void:
	_build_ui()
	if loader == null:
		reload()


func _build_ui() -> void:
	_search_edit = LineEdit.new()
	_search_edit.placeholder_text = "ID / 中文名 / base_name"
	_search_edit.text_changed.connect(_on_search_changed)
	add_child(_search_edit)

	_results = ItemList.new()
	_results.custom_minimum_size = Vector2(0.0, 100.0)
	_results.item_selected.connect(_on_result_selected)
	add_child(_results)

	_preview_host = Control.new()
	_preview_host.custom_minimum_size = Vector2(0.0, 140.0)
	_preview_host.clip_contents = true
	add_child(_preview_host)
	preview_view = LayeredObjectViewScript.new()
	preview_view.position = Vector2(130.0, 100.0)
	_preview_host.add_child(preview_view)

	var age_row: HBoxContainer = HBoxContainer.new()
	add_child(age_row)
	for a: float in AGES:
		var ab: Button = Button.new()
		ab.text = "age %d" % int(a)
		ab.pressed.connect(set_preview_age.bind(a))
		age_row.add_child(ab)
	_worn_check = CheckBox.new()
	_worn_check.text = "worn"
	_worn_check.toggled.connect(set_preview_worn)
	age_row.add_child(_worn_check)
	_held_check = CheckBox.new()
	_held_check.text = "held"
	_held_check.toggled.connect(set_preview_held)
	age_row.add_child(_held_check)

	var anim_row: HBoxContainer = HBoxContainer.new()
	add_child(anim_row)
	var names: Array[String] = ["GROUND", "MOVING", "HELD"]
	var types: Array[int] = [LayeredAnimatorScript.ANIM_GROUND, LayeredAnimatorScript.ANIM_MOVING, LayeredAnimatorScript.ANIM_HELD]
	for i: int in range(names.size()):
		var b: Button = Button.new()
		b.text = names[i]
		b.pressed.connect(play_anim.bind(types[i]))
		anim_row.add_child(b)
	var pause_btn: Button = Button.new()
	pause_btn.text = "Pause"
	pause_btn.pressed.connect(toggle_pause)
	anim_row.add_child(pause_btn)
	var reset_btn: Button = Button.new()
	reset_btn.text = "Reset"
	reset_btn.pressed.connect(reset_anim)
	anim_row.add_child(reset_btn)

	_info = _make_log(120.0)
	add_child(_info)

	var tool_row: HBoxContainer = HBoxContainer.new()
	add_child(tool_row)
	var reload_btn: Button = Button.new()
	reload_btn.text = "Reload"
	reload_btn.pressed.connect(reload)
	tool_row.add_child(reload_btn)
	var audit_btn: Button = Button.new()
	audit_btn.text = "Audit"
	audit_btn.pressed.connect(run_audit)
	tool_row.add_child(audit_btn)

	_report = _make_log(160.0)
	add_child(_report)


func _make_log(min_h: float) -> RichTextLabel:
	var rt: RichTextLabel = RichTextLabel.new()
	rt.bbcode_enabled = false
	rt.scroll_following = false
	rt.custom_minimum_size = Vector2(0.0, min_h)
	return rt


func reload(
	new_catalog: String = "", new_anims: String = "", new_root: String = ""
) -> Dictionary:
	if new_catalog != "":
		catalog_path = new_catalog
	if new_anims != "":
		anim_path = new_anims
	if new_root != "":
		assets_root = new_root
	loader = AssetBundleLoader.new()
	anim_loader = AnimationBundleLoaderScript.new()
	var res: Dictionary = loader.load_catalog(catalog_path, assets_root)
	if FileAccess.file_exists(anim_path):
		anim_loader.load_animations(anim_path)
	selected_id = 0
	anim_type = -1
	anim_paused = false
	anim_elapsed = 0.0
	last_audit.clear()
	if preview_view != null:
		preview_view.set_object(0, loader, true)
	_result_ids.clear()
	if _results != null:
		_results.clear()
	if _info != null:
		_info.clear()
	if _report != null:
		_report.clear()
	return res


func _chinese_name(oid: int) -> String:
	if loader.i18n_objects_chinese.has(oid):
		return str(loader.i18n_objects_chinese[oid])
	var ks: String = str(oid)
	if loader.i18n_objects_chinese.has(ks):
		return str(loader.i18n_objects_chinese[ks])
	return ""


func _base_name(oid: int) -> String:
	var d: Dictionary = loader.resolve_object(oid)
	var bn: String = str(d.get("base_name", ""))
	if bn != "":
		return bn
	var tags_v: Variant = d.get("tags", {})
	if tags_v is Dictionary:
		var tags: Dictionary = tags_v
		return str(tags.get("base_name", ""))
	return ""


func search(query: String) -> Array[int]:
	var out: Array[int] = []
	if loader == null or not loader.loaded:
		return out
	var q: String = query.strip_edges().to_lower()
	if q == "":
		return out
	var ids: Array[int] = []
	for k: Variant in loader.base_objects.keys():
		ids.append(int(k))
	for k2: Variant in loader.dummy_overrides.keys():
		if not loader.base_objects.has(k2):
			ids.append(int(k2))
	ids.sort()
	var q_is_id: bool = q.is_valid_int()
	for oid: int in ids:
		var hit: bool = false
		if q_is_id and oid == int(q):
			hit = true
		elif _chinese_name(oid).to_lower().contains(q) or _base_name(oid).to_lower().contains(q):
			hit = true
		if hit:
			out.append(oid)
			if out.size() >= MAX_RESULTS:
				break
	return out


func _on_search_changed(text: String) -> void:
	_result_ids = search(text)
	_results.clear()
	for oid: int in _result_ids:
		_results.add_item("%d  %s" % [oid, loader.get_object_display_name(oid)])


func _on_result_selected(index: int) -> void:
	if index >= 0 and index < _result_ids.size():
		select_object(_result_ids[index])


func select_object(oid: int) -> void:
	selected_id = oid
	anim_type = -1
	anim_elapsed = 0.0
	_refresh_preview(true)
	_show_info()


func _refresh_preview(force: bool) -> void:
	if preview_view == null or loader == null:
		return
	preview_view.set_object(selected_id, loader, force, preview_age, preview_worn, preview_held)


func set_preview_age(age: float) -> void:
	preview_age = age
	_refresh_preview(false)
	_show_info()


func set_preview_worn(on: bool) -> void:
	preview_worn = on
	_refresh_preview(false)
	_show_info()


func set_preview_held(on: bool) -> void:
	preview_held = on
	_refresh_preview(false)
	_show_info()


func play_anim(a_type: int) -> bool:
	if selected_id <= 0 or anim_loader == null:
		return false
	if not anim_loader.has_animation(selected_id, a_type, loader):
		anim_type = -1
		return false
	anim_type = a_type
	anim_paused = false
	anim_elapsed = 0.0
	return true


func toggle_pause() -> void:
	anim_paused = not anim_paused


func reset_anim() -> void:
	anim_elapsed = 0.0
	if preview_view != null:
		preview_view.reset_to_rest_poses()


func _process(delta: float) -> void:
	if anim_type < 0 or anim_paused or preview_view == null:
		return
	step_anim(delta)


func step_anim(delta: float) -> void:
	if anim_type < 0 or selected_id <= 0:
		return
	anim_elapsed += delta
	var def: Dictionary = anim_loader.get_animation(selected_id, anim_type, loader)
	LayeredAnimatorScript.apply(preview_view, def, anim_elapsed)


func get_info_lines() -> Array[String]:
	var lines: Array[String] = []
	if loader == null or selected_id <= 0:
		return lines
	var oid: int = selected_id
	var d: Dictionary = loader.resolve_object(oid)
	lines.append("id: %d" % oid)
	lines.append("name: %s" % loader.get_object_display_name(oid))
	lines.append("zh: %s" % _chinese_name(oid))
	lines.append("base_name: %s" % _base_name(oid))
	var chain: Array[String] = []
	var cur: int = oid
	var guard: int = 0
	while loader.dummy_overrides.has(cur) and guard <= AssetAuditScript.MAX_DEPTH:
		var ov_v: Variant = loader.dummy_overrides[cur]
		var ov: Dictionary = ov_v if ov_v is Dictionary else {}
		cur = int(ov.get("parent_id", 0))
		chain.append(str(cur))
		guard += 1
	lines.append("parents: %s" % (" -> ".join(chain) if not chain.is_empty() else "(base)"))
	var layers_v: Variant = d.get("layers", [])
	var layer_count: int = (layers_v as Array).size() if layers_v is Array else 0
	lines.append("layers: %d" % layer_count)
	lines.append("active_layers: %d" % (preview_view.get_active_layer_count() if preview_view != null else 0))
	lines.append("clothing: %s" % str(d.get("clothing", "")))
	lines.append("creation_sound: %s" % str(d.get("creation_sound", "")))
	var anims: Array[String] = []
	var type_names: Dictionary = {
		LayeredAnimatorScript.ANIM_GROUND: "GROUND",
		LayeredAnimatorScript.ANIM_MOVING: "MOVING",
		LayeredAnimatorScript.ANIM_HELD: "HELD",
	}
	for t_v: Variant in type_names.keys():
		var t: int = int(t_v)
		if anim_loader != null and anim_loader.has_animation(oid, t, loader):
			anims.append(str(type_names[t_v]))
	lines.append("animations: %s" % (", ".join(anims) if not anims.is_empty() else "(none)"))
	return lines


func _show_info() -> void:
	_write_log(_info, get_info_lines())


func _write_log(rt: RichTextLabel, lines: Array[String]) -> void:
	if rt == null:
		return
	rt.clear()
	var n: int = mini(lines.size(), MAX_LOG_LINES)
	for i: int in range(n):
		var is_err: bool = lines[i].begins_with("  !")
		rt.push_color(Color(1.0, 0.5, 0.4) if is_err else Color(0.9, 0.9, 0.85))
		rt.add_text(lines[i] + "\n")
		rt.pop()


func run_audit() -> Dictionary:
	last_audit = AssetAuditScript.run(loader, anim_loader, assets_root)
	_write_log(_report, AssetAuditScript.format_report(last_audit))
	return last_audit


func get_audit_error_count() -> int:
	var errs_v: Variant = last_audit.get("errors", [])
	return (errs_v as Array).size() if errs_v is Array else 0


func get_report_text() -> String:
	return _report.get_parsed_text() if _report != null else ""
