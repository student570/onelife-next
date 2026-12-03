class_name ClientSettings
extends RefCounted
## Persistent user://settings.cfg matching OneLife/minorGems SettingsManager keys.

const SETTINGS_PATH: String = "user://settings.cfg"
const SECTION: String = "settings"

const DEFAULTS: Dictionary = {
	"fullscreen": 0,
	"borderless": 0,
	"countingOnVsync": -1,
	"targetFrameRate": -1,
	"musicLoudness": 1.0,
	"soundEffectsLoudness": 1.0,
	"musicOff": 0,
	"soundEffectsOff": 0,
	"cursorMode": 0,
	"emulatedCursorScale": 1.0,
	"eKeyForRightClick": 0,
	"tutorialEnabled": 1,
	"tutorialDone": 0,
	"hideGameUI": 0,
	"noChat": 0,
	"showMouseOverHighlights": 1,
	"allowSavingSpeech": 1,
	"vogModeOn": 0,
	"showFps": 0,
	"showPing": 0,
	"showNet": 0,
	"updateManifestUrl": "",
}

static var _values: Dictionary = {}
static var _loaded: bool = false
static var _auto_target_fps: int = 60


static func _to_int_safe(raw: Variant, fallback: int) -> int:
	match typeof(raw):
		TYPE_INT:
			var iv: int = raw
			return iv
		TYPE_FLOAT:
			var fv: float = raw
			if is_nan(fv) or is_inf(fv):
				return fallback
			return int(fv)
		TYPE_BOOL:
			var bv: bool = raw
			return 1 if bv else 0
		TYPE_STRING:
			var sv: String = String(raw).strip_edges()
			if sv.is_valid_int():
				return int(sv)
			if sv.is_valid_float():
				var parsed: float = float(sv)
				return fallback if (is_nan(parsed) or is_inf(parsed)) else int(parsed)
			return fallback
		_:
			return fallback


static func _to_float_safe(raw: Variant, fallback: float) -> float:
	match typeof(raw):
		TYPE_FLOAT:
			var fv: float = raw
			return fallback if (is_nan(fv) or is_inf(fv)) else fv
		TYPE_INT:
			var iv: int = raw
			return float(iv)
		TYPE_BOOL:
			var bv: bool = raw
			return 1.0 if bv else 0.0
		TYPE_STRING:
			var sv: String = String(raw).strip_edges()
			if sv.is_valid_float():
				var parsed: float = float(sv)
				return fallback if (is_nan(parsed) or is_inf(parsed)) else parsed
			return fallback
		_:
			return fallback


static func _sanitize_value(key: String, raw: Variant) -> Variant:
	match key:
		"fullscreen", "borderless", "musicOff", "soundEffectsOff", "eKeyForRightClick", \
		"tutorialEnabled", "tutorialDone", "hideGameUI", "noChat", "showMouseOverHighlights", \
		"allowSavingSpeech", "vogModeOn", "showFps", "showPing", "showNet":
			var def_b: int = int(DEFAULTS[key])
			return 1 if _to_int_safe(raw, def_b) != 0 else 0
		"countingOnVsync":
			return clampi(_to_int_safe(raw, int(DEFAULTS[key])), -1, 2)
		"targetFrameRate":
			var fps: int = _to_int_safe(raw, int(DEFAULTS[key]))
			if fps <= 0:
				return -1
			return clampi(fps, 30, 240)
		"cursorMode":
			return clampi(_to_int_safe(raw, int(DEFAULTS[key])), 0, 2)
		"updateManifestUrl":
			if typeof(raw) != TYPE_STRING:
				return str(DEFAULTS[key])
			var url_s: String = String(raw).strip_edges()
			return url_s
		"musicLoudness", "soundEffectsLoudness":
			var lv: float = _to_float_safe(raw, float(DEFAULTS[key]))
			return clampf(lv, 0.0, 1.0)
		"emulatedCursorScale":
			var sv: float = _to_float_safe(raw, float(DEFAULTS[key]))
			return clampf(sv, 0.5, 4.0)
		_:
			return raw


static func ensure_loaded() -> void:
	if _loaded:
		return
	_values = DEFAULTS.duplicate()
	var cfg: ConfigFile = ConfigFile.new()
	var load_err: Error = cfg.load(SETTINGS_PATH)
	if load_err == OK:
		for k: Variant in DEFAULTS.keys():
			var ks: String = str(k)
			if cfg.has_section_key(SECTION, ks):
				var raw_val: Variant = cfg.get_value(SECTION, ks, DEFAULTS[ks])
				_values[ks] = _sanitize_value(ks, raw_val)
	elif FileAccess.file_exists(SETTINGS_PATH):
		var bak_path: String = SETTINGS_PATH + ".corrupt.bak"
		push_warning("ClientSettings: corrupted settings file %s (err=%d); backing up to %s" % [SETTINGS_PATH, load_err, bak_path])
		var abs_src: String = ProjectSettings.globalize_path(SETTINGS_PATH)
		var abs_bak: String = ProjectSettings.globalize_path(bak_path)
		if FileAccess.file_exists(bak_path):
			var _rm_old: Error = DirAccess.remove_absolute(abs_bak)
		var _mv_err: Error = DirAccess.rename_absolute(abs_src, abs_bak)
	_loaded = true


static func get_int(key: String, default_val: int = 0) -> int:
	ensure_loaded()
	return _to_int_safe(_values.get(key, default_val), default_val)


static func get_string(key: String, default_val: String = "") -> String:
	ensure_loaded()
	var raw: Variant = _values.get(key, default_val)
	if typeof(raw) != TYPE_STRING:
		return default_val
	return String(raw).strip_edges()


static func get_float(key: String, default_val: float = 0.0) -> float:
	ensure_loaded()
	return _to_float_safe(_values.get(key, default_val), default_val)


static func set_value(key: String, val: Variant, save_now: bool = true) -> void:
	ensure_loaded()
	_values[key] = _sanitize_value(key, val)
	if save_now:
		var err: Error = save()
		if err != OK:
			push_warning("ClientSettings: failed to save settings (%d)" % err)


static func save() -> Error:
	ensure_loaded()
	var cfg: ConfigFile = ConfigFile.new()
	for k: Variant in _values.keys():
		var ks: String = str(k)
		cfg.set_value(SECTION, ks, _values[ks])
	var tmp_path: String = SETTINGS_PATH + ".tmp"
	var write_err: Error = cfg.save(tmp_path)
	if write_err != OK:
		return write_err
	var abs_tmp: String = ProjectSettings.globalize_path(tmp_path)
	var abs_dst: String = ProjectSettings.globalize_path(SETTINGS_PATH)
	var rename_err: Error = DirAccess.rename_absolute(abs_tmp, abs_dst)
	if rename_err != OK:
		if FileAccess.file_exists(SETTINGS_PATH):
			var _rm_dst: Error = DirAccess.remove_absolute(abs_dst)
			rename_err = DirAccess.rename_absolute(abs_tmp, abs_dst)
		if rename_err != OK:
			var _rm_tmp: Error = DirAccess.remove_absolute(abs_tmp)
			return cfg.save(SETTINGS_PATH)
	return OK


static func apply_runtime(auto_target_fps: int = -1) -> void:
	ensure_loaded()
	if auto_target_fps > 0:
		_auto_target_fps = clampi(auto_target_fps, 30, 240)
	var is_headless: bool = DisplayServer.get_name() == "headless"
	if not is_headless:
		var fs: int = get_int("fullscreen", 0)
		var bl: int = get_int("borderless", 0)
		if fs == 1:
			DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_FULLSCREEN)
		else:
			DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_WINDOWED)
			DisplayServer.window_set_flag(DisplayServer.WINDOW_FLAG_BORDERLESS, bl == 1)
		var vsync_cfg: int = get_int("countingOnVsync", -1)
		if vsync_cfg == 0:
			DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_DISABLED)
		elif vsync_cfg == 2:
			DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_ADAPTIVE)
		else:
			DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_ENABLED)
	var fps_cap: int = get_int("targetFrameRate", -1)
	if fps_cap > 0:
		Engine.max_fps = clampi(fps_cap, 30, 240)
	else:
		Engine.max_fps = _auto_target_fps
