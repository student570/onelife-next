@tool
class_name OneLifeInspectorDock
extends VBoxContainer
## Read-only asset/animation inspector. Never loads server_world.msgpack.

const DEFAULT_CATALOG: String = "res://assets/client_catalog.msgpack"
const DEFAULT_ANIMS: String = "res://assets/client_animations.msgpack"
const DEFAULT_ROOT: String = "res://assets"
const MAX_RESULTS: int = 200
const MAX_LOG_LINES: int = 400
const SEARCH_DEBOUNCE_SEC: float = 0.15
const AGES: Array[float] = [5.0, 20.0, 55.0]

var loader: AssetBundleLoader = null
var anim_loader: AnimationBundleLoader = null
var assets_root: String = DEFAULT_ROOT
var catalog_path: String = DEFAULT_CATALOG
var anim_path: String = DEFAULT_ANIMS
var preview_view: LayeredObjectView = null
var selected_id: int = 0
var preview_age: float = 20.0
var preview_worn: bool = false
var preview_held: bool = false
var anim_type: int = -1
var anim_paused: bool = false
var anim_elapsed: float = 0.0
var last_audit: Dictionary = {}

var _search_edit: LineEdit = null
var _search_timer: Timer = null
var _pending_search_text: String = ""
var _results: ItemList = null
var _info: RichTextLabel = null
var _report: RichTextLabel = null
var _preview_host: Control = null
var _result_ids: Array[int] = []
var _worn_check: CheckBox = null
var _held_check: CheckBox = null
var _initial_reload_done: bool = false

func _init() -> void:
	name = "OneLife"
	custom_minimum_size = Vector2(260.0, 400.0)

func _ready() -> void:
	set_process(false)
	_build_ui()
	if loader == null:
		call_deferred("_initial_reload")

func _initial_reload() -> void:
	if not _initial_reload_done and loader == null:
		var _res: Dictionary = reload()

func _build_ui() -> void:
	OneLifeInspectorDockUi.build_ui(self)

func _center_preview() -> void:
	if preview_view == null or _preview_host == null:
		return
	var sz: Vector2 = _preview_host.size
	if sz.x > 0.0 and sz.y > 0.0:
		preview_view.position = Vector2(sz.x * 0.5, sz.y * 0.72)
	else:
		preview_view.position = Vector2(130.0, 100.0)

func _make_log(min_h: float) -> RichTextLabel:
	return OneLifeInspectorDockUi.make_log(min_h)

func cleanup() -> void:
	_initial_reload_done = true
	set_process(false)
	if _search_timer != null:
		_search_timer.stop()
	selected_id = 0
	anim_type = -1
	anim_paused = false
	anim_elapsed = 0.0
	_pending_search_text = ""
	last_audit.clear()
	_result_ids.clear()
	if preview_view != null and is_instance_valid(preview_view):
		preview_view.set_object(0, null, true)
	if _results != null and is_instance_valid(_results):
		_results.clear()
	if _info != null and is_instance_valid(_info):
		_info.clear()
	if _report != null and is_instance_valid(_report):
		_report.clear()
	loader = null
	anim_loader = null

func reload(
	new_catalog: String = "", new_anims: String = "", new_root: String = ""
) -> Dictionary:
	_initial_reload_done = true
	if new_catalog != "":
		catalog_path = new_catalog
	if new_anims != "":
		anim_path = new_anims
	if new_root != "":
		assets_root = new_root
	loader = AssetBundleLoader.new()
	anim_loader = AnimationBundleLoader.new()
	var load_errors: Array[String] = []
	var res: Dictionary = loader.load_catalog(catalog_path, assets_root)
	if not bool(res.get("ok", false)):
		var cat_err: String = str(res.get("error", "unknown"))
		var cat_msg: String = "catalog load failed: " + cat_err
		push_warning("OneLifeInspectorDock: " + cat_msg)
		load_errors.append("  ! " + cat_msg)
	if FileAccess.file_exists(anim_path):
		var anim_res: Dictionary = anim_loader.load_animations(anim_path)
		if not bool(anim_res.get("ok", false)):
			var anim_err: String = str(anim_res.get("error", "unknown"))
			var anim_msg: String = "animations load failed: " + anim_err
			push_warning("OneLifeInspectorDock: " + anim_msg)
			load_errors.append("  ! " + anim_msg)
	selected_id = 0
	anim_type = -1
	anim_paused = false
	anim_elapsed = 0.0
	set_process(false)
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
		if not load_errors.is_empty():
			_write_log(_report, load_errors)
	return res

func _chinese_name(oid: int) -> String:
	if loader == null:
		return ""
	if loader.i18n_objects_chinese.has(oid):
		return str(loader.i18n_objects_chinese[oid])
	var ks: String = str(oid)
	if loader.i18n_objects_chinese.has(ks):
		return str(loader.i18n_objects_chinese[ks])
	return ""

func _base_name(oid: int) -> String:
	if loader == null:
		return ""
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
	var seen_ids: Dictionary = {}
	for k: Variant in loader.base_objects.keys():
		var oid1: int = int(k)
		if not seen_ids.has(oid1):
			seen_ids[oid1] = true
			ids.append(oid1)
	for k2: Variant in loader.dummy_overrides.keys():
		var oid2: int = int(k2)
		if not seen_ids.has(oid2):
			seen_ids[oid2] = true
			ids.append(oid2)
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
	_pending_search_text = text
	if _search_timer != null and _search_timer.is_inside_tree():
		_search_timer.start(SEARCH_DEBOUNCE_SEC)
	else:
		_apply_search_filter()

func _apply_search_filter() -> void:
	if _results == null:
		return
	_result_ids = search(_pending_search_text)
	_results.clear()
	if loader == null:
		return
	for oid: int in _result_ids:
		var _item_idx: int = _results.add_item("%d  %s" % [oid, loader.get_object_display_name(oid)])

func _on_result_selected(index: int) -> void:
	if index >= 0 and index < _result_ids.size():
		select_object(_result_ids[index])

func select_object(oid: int) -> void:
	selected_id = oid
	anim_type = -1
	anim_paused = false
	anim_elapsed = 0.0
	set_process(false)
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
	if selected_id <= 0 or anim_loader == null or loader == null:
		set_process(false)
		return false
	if not anim_loader.has_animation(selected_id, a_type, loader):
		anim_type = -1
		set_process(false)
		return false
	anim_type = a_type
	anim_paused = false
	anim_elapsed = 0.0
	set_process(true)
	return true

func toggle_pause() -> void:
	anim_paused = not anim_paused
	set_process(anim_type >= 0 and not anim_paused)

func reset_anim() -> void:
	anim_elapsed = 0.0
	if preview_view != null:
		preview_view.reset_to_rest_poses()
	set_process(anim_type >= 0 and not anim_paused)

func _process(delta: float) -> void:
	if anim_type < 0 or anim_paused or preview_view == null:
		return
	step_anim(delta)

func step_anim(delta: float) -> void:
	if anim_type < 0 or selected_id <= 0 or anim_loader == null or preview_view == null or loader == null:
		return
	anim_elapsed += delta
	var def: Dictionary = anim_loader.get_animation(selected_id, anim_type, loader)
	LayeredAnimator.apply(preview_view, def, anim_elapsed)

func get_info_lines() -> Array[String]:
	return OneLifeInspectorDockUi.build_info_lines(self)

func _show_info() -> void:
	_write_log(_info, get_info_lines())

func _write_log(rt: RichTextLabel, lines: Array[String]) -> void:
	OneLifeInspectorDockUi.write_log(rt, lines, MAX_LOG_LINES)

func run_audit() -> Dictionary:
	last_audit = AssetAudit.run(loader, anim_loader, assets_root)
	_write_log(_report, AssetAudit.format_report(last_audit))
	return last_audit

func get_audit_error_count() -> int:
	var errs_v: Variant = last_audit.get("errors", [])
	if errs_v is Array:
		var errs_arr: Array = errs_v
		return errs_arr.size()
	return 0

func get_report_text() -> String:
	return _report.get_parsed_text() if _report != null else ""
