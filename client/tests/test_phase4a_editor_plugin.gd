extends SceneTree
## Headless verification for Phase 4A: 3B-3.5 wrap-ups + OneLife Tools EditorPlugin dock/audit.

const DockScript := preload("res://addons/onelife_tools/inspector_dock.gd")
const AuditScript := preload("res://addons/onelife_tools/asset_audit.gd")
const AnimLoaderScript := preload("res://scripts/assets/animation_bundle_loader.gd")

var _catalog: String = ""
var _bad_catalog: String = ""
var _anims: String = ""
var _root: String = ""
var _done: bool = false


class RecWS:
	extends WSClient
	var sent: Array = []

	func send_say_chat(text: String) -> bool:
		sent.append(["say", text])
		return true

	func send_admin_cmd(raw_command: String) -> bool:
		sent.append(["admin", raw_command])
		return true


func _init() -> void:
	var args: PackedStringArray = OS.get_cmdline_user_args()
	for i: int in range(args.size() - 1):
		match args[i]:
			"--catalog":
				_catalog = args[i + 1]
			"--bad-catalog":
				_bad_catalog = args[i + 1]
			"--animations":
				_anims = args[i + 1]
			"--assets-root":
				_root = args[i + 1]


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	var ok: bool = _test_wrapups() and _test_plugin_files() and _test_dock() and _test_audit() and _test_lifecycle()
	if ok:
		print("PHASE4A_PLUGIN_OK")
	quit(0 if ok else 1)
	return true


func _fail(msg: String) -> bool:
	push_error(msg)
	return false


func _test_wrapups() -> bool:
	var packed: PackedScene = load("res://scenes/main.tscn")
	var main_node: Node = packed.instantiate()
	root.add_child(main_node)
	var hud: HudPanel = main_node.get("hud")
	var rec: RecWS = RecWS.new()
	main_node.set("ws_client", rec)
	main_node.set("_is_admin", true)
	var _r: Variant = null
	for t: String in ["/invite lover bob", "/rel", "/soul", "/INVITE x", "/accept"]:
		_r = main_node.call("_on_chat_submitted", t)
	for t: String in ["/vog", "/who"]:
		_r = main_node.call("_on_chat_submitted", t)
	_r = main_node.call("_on_chat_submitted", "hello")
	var expect: Array = [
		["say", "/invite lover bob"], ["say", "/rel"], ["say", "/soul"], ["say", "/INVITE x"], ["say", "/accept"],
		["admin", "/vog"], ["admin", "/who"], ["say", "hello"],
	]
	if rec.sent != expect:
		return _fail("admin chat routing mismatch: " + str(rec.sent))
	rec.sent.clear()
	main_node.set("_is_admin", false)
	_r = main_node.call("_on_chat_submitted", "/vog")
	if rec.sent != [["say", "/vog"]]:
		return _fail("non-admin slash must be SayChat: " + str(rec.sent))

	hud.set_welcome({"player_entity_id": 1, "role": "admin"})
	if not hud._social_btn.visible or not hud._admin_btn.visible:
		return _fail("top buttons should be visible after welcome")
	hud.show_death_modal({"age_years": 3, "death_reason": "x"})
	if hud._social_btn.visible or hud._admin_btn.visible:
		return _fail("death modal must hide social/admin buttons")
	hud.set_auth_soul_id("SOUL_A")
	if hud._soul_id != "SOUL_A":
		return _fail("soul id not set")
	hud.set_auth_soul_id(null)
	if hud._soul_id != "":
		return _fail("soul id not cleared on null")
	hud.set_auth_soul_id("SOUL_B")
	hud.set_auth_soul_id("")
	if hud._soul_id != "":
		return _fail("soul id not cleared on empty")
	rec.free()
	main_node.free()
	return true


func _test_plugin_files() -> bool:
	var cfg: ConfigFile = ConfigFile.new()
	if cfg.load("res://addons/onelife_tools/plugin.cfg") != OK:
		return _fail("plugin.cfg missing")
	for k: String in ["name", "description", "author", "version", "script"]:
		if str(cfg.get_value("plugin", k, "")) == "":
			return _fail("plugin.cfg missing field " + k)
	var script: Script = load("res://addons/onelife_tools/" + str(cfg.get_value("plugin", "script", "")))
	if script == null or not (script is GDScript):
		return _fail("plugin.gd failed to load")
	var gd: GDScript = script
	if not gd.can_instantiate():
		return _fail("plugin.gd cannot instantiate (syntax/type error)")
	return true


func _make_dock() -> DockScript:
	var dock: DockScript = DockScript.new()
	root.add_child(dock)
	var _rel_res: Dictionary = dock.reload(_catalog, _anims, _root)
	return dock


func _test_dock() -> bool:
	var dock: DockScript = _make_dock()
	if not dock.loader.loaded:
		return _fail("dock failed to load catalog")
	if dock.search("1004") != [1004]:
		return _fail("search by id failed: " + str(dock.search("1004")))
	if not dock.search("老人").has(1004):
		return _fail("search by chinese name failed")
	if dock.search("agedperson") != [1004]:
		return _fail("search by base_name failed")
	if dock.search("dummyhat") != [2001]:
		return _fail("search by dummy base_name failed: " + str(dock.search("dummyhat")))
	if not dock.search("nonexistent_zzz").is_empty():
		return _fail("unexpected search hit")
	dock.select_object(2001)
	var lines: String = "\n".join(dock.get_info_lines())
	if not lines.contains("parents: 301") or not lines.contains("clothing: h"):
		return _fail("dummy inheritance info wrong: " + lines)

	dock.set_preview_age(5.0)
	dock.select_object(1004)
	var gen0: int = dock.preview_view.rebuild_generation
	dock.set_preview_age(20.0)
	if dock.preview_view.rebuild_generation != gen0 + 1:
		return _fail("age change must rebuild")
	dock.set_preview_age(25.0)
	if dock.preview_view.rebuild_generation != gen0 + 1:
		return _fail("same bracket must not rebuild")

	dock.select_object(1010)
	if dock.preview_view.get_active_layer_count() != 2:
		return _fail("1010 should have 2 active layers unheld")
	var gen1: int = dock.preview_view.rebuild_generation
	dock.set_preview_held(true)
	if dock.preview_view.get_active_layer_count() != 1 or dock.preview_view.rebuild_generation != gen1 + 1:
		return _fail("held toggle must hide invis_holding layer and rebuild")
	if not dock._info.get_parsed_text().contains("active_layers: 1"):
		return _fail("info panel did not sync active_layers after held toggle")
	dock.set_preview_held(false)

	dock.select_object(1006)
	if dock.play_anim(0):
		return _fail("GROUND anim should not exist for 1006")
	if not dock.play_anim(2):
		return _fail("MOVING anim should exist for 1006")
	dock.step_anim(0.25)
	dock.toggle_pause()
	if not dock.anim_paused:
		return _fail("pause failed")
	dock.reset_anim()
	if dock.anim_elapsed != 0.0:
		return _fail("reset failed")
	dock.free()
	return true


func _test_audit() -> bool:
	var dock: DockScript = _make_dock()
	var _aud_res: Dictionary = dock.run_audit()
	if dock.get_audit_error_count() != 0:
		return _fail("good bundle should have 0 errors: " + str(dock.last_audit))
	var stats: Dictionary = dock.last_audit["stats"]
	if int(stats.get("schema_version", 0)) != GeneratedProtocol.ASSET_SCHEMA_VERSION:
		return _fail("audit schema_version wrong: " + str(stats))
	if int(stats["base_objects"]) < 5 or int(stats["dummy_overrides"]) != 1 or int(stats["animations"]) != 1:
		return _fail("audit stats wrong: " + str(stats))
	if not dock.get_report_text().contains("errors: 0"):
		return _fail("report text missing")
	dock.anim_paused = true
	var _bad_rel: Dictionary = dock.reload(_bad_catalog, _anims, _root)
	if dock.anim_paused or not dock.last_audit.is_empty() or dock.get_report_text() != "":
		return _fail("reload did not reset anim_paused / last_audit / report")
	var res: Dictionary = dock.run_audit()
	var errs: Array = res["errors"]
	var joined: String = "\n".join(PackedStringArray(errs))
	for needle: String in ["dummy_missing_parent:2002->9999", "dummy_cycle:2003", "dummy_cycle:2004", "atlas_page_missing:1:missing_page.png", "sprite_missing:1004:77", "sound_file_missing:100"]:
		if not joined.contains(needle):
			return _fail("audit missed " + needle + " in:\n" + joined)
	if errs.size() != 6:
		return _fail("bad bundle expected exactly 6 errors: " + joined)
	dock.free()
	return true


func _test_lifecycle() -> bool:
	var before: int = int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT))
	var before_objs: int = int(Performance.get_monitor(Performance.OBJECT_COUNT))
	for i: int in range(5):
		var dock: DockScript = _make_dock()
		dock.select_object(1004)
		var _life_aud: Dictionary = dock.run_audit()
		dock.free()
	var after: int = int(Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT))
	if after != before:
		return _fail("orphan nodes leaked: %d -> %d" % [before, after])
	var after_objs: int = int(Performance.get_monitor(Performance.OBJECT_COUNT))
	if after_objs - before_objs > 40:
		return _fail("object count grew: %d -> %d" % [before_objs, after_objs])
	return true
