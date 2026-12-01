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
}

static var _values: Dictionary = {}
static var _loaded: bool = false


static func ensure_loaded() -> void:
	if _loaded:
		return
	_values = DEFAULTS.duplicate()
	var cfg: ConfigFile = ConfigFile.new()
	if cfg.load(SETTINGS_PATH) == OK:
		for k: Variant in DEFAULTS.keys():
			var ks: String = str(k)
			if cfg.has_section_key(SECTION, ks):
				_values[ks] = cfg.get_value(SECTION, ks, DEFAULTS[ks])
	_loaded = true


static func get_int(key: String, default_val: int = 0) -> int:
	ensure_loaded()
	return int(_values.get(key, default_val))


static func get_float(key: String, default_val: float = 0.0) -> float:
	ensure_loaded()
	return float(_values.get(key, default_val))


static func set_value(key: String, val: Variant, save_now: bool = true) -> void:
	ensure_loaded()
	_values[key] = val
	if save_now:
		save()


static func save() -> void:
	ensure_loaded()
	var cfg: ConfigFile = ConfigFile.new()
	for k: Variant in _values.keys():
		var ks: String = str(k)
		cfg.set_value(SECTION, ks, _values[ks])
	cfg.save(SETTINGS_PATH)


static func apply_runtime() -> void:
	ensure_loaded()
	var fs: int = get_int("fullscreen", 0)
	var bl: int = get_int("borderless", 0)
	if fs == 1:
		DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_FULLSCREEN)
	else:
		DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_WINDOWED)
		DisplayServer.window_set_flag(DisplayServer.WINDOW_FLAG_BORDERLESS, bl == 1)
	var fps_cap: int = get_int("targetFrameRate", -1)
	if fps_cap > 0:
		Engine.max_fps = fps_cap
	else:
		Engine.max_fps = 0
