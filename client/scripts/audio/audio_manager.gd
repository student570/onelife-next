class_name AudioManager
extends Node
## Runtime audio manager with WAV/OGG loading, SFX pooling, LRU cache, master mute (AudioServer +
## player state double-guard), and BGM playback pipeline with looping and fade-in/fade-out.

const POOL_SIZE: int = 8
const THROTTLE_MS: int = 60
const MAX_STREAM_CACHE: int = 128
const MAX_BGM_STREAM_CACHE: int = 4
const MAX_THROTTLE_TRACKED: int = 256
const DEFAULT_BGM_FADE_SEC: float = 0.6
const SILENT_DB: float = -80.0

var muted: bool = false
var play_count: int = 0
var _assets_root: String = ""
var _sounds: Dictionary = {}
var _stream_cache: Dictionary = {}
var _stream_lru_order: Array[int] = []
var _bgm_stream_cache: Dictionary = {}
var _bgm_stream_lru_order: Array[String] = []
var bgm_disk_load_count: int = 0
var _last_played_ms: Dictionary = {}
var _pool: Array[AudioStreamPlayer] = []
var _bgm_player: AudioStreamPlayer = null

var _music_tracks: Array[String] = []
var _music_track_index: int = 0
var _music_off: bool = false
var _music_volume: float = 1.0
var _sfx_volume: float = 1.0
var _bgm_active: bool = false
var _bgm_paused_by_mute: bool = false
var _bgm_explicitly_stopped: bool = false
var _bgm_current_track: String = ""
var _bgm_current_gain: float = 0.0
var _bgm_fade_from: float = 0.0
var _bgm_fade_to: float = 0.0
var _bgm_fade_elapsed: float = 0.0
var _bgm_fade_duration: float = 0.0
var _bgm_stop_after_fade: bool = false

func _ready() -> void:
	_ensure_pool()
	sync_from_settings()

func _process(delta: float) -> void:
	if _bgm_fade_duration <= 0.0:
		return
	_bgm_fade_elapsed += delta
	var t: float = clampf(_bgm_fade_elapsed / _bgm_fade_duration, 0.0, 1.0)
	_bgm_current_gain = lerpf(_bgm_fade_from, _bgm_fade_to, t)
	_apply_bgm_gain(_bgm_current_gain)
	if t >= 1.0:
		_bgm_fade_duration = 0.0
		if _bgm_stop_after_fade:
			_bgm_stop_after_fade = false
			_bgm_active = false
			_bgm_paused_by_mute = false
			if is_instance_valid(_bgm_player):
				_bgm_player.stop()
				_bgm_player.stream_paused = false

func _ensure_pool() -> void:
	if _pool.is_empty():
		for i: int in range(POOL_SIZE):
			var p: AudioStreamPlayer = AudioStreamPlayer.new()
			p.name = "Sfx_%d" % i
			add_child(p)
			_pool.append(p)
	if _bgm_player == null:
		_bgm_player = AudioStreamPlayer.new()
		_bgm_player.name = "Bgm"
		_bgm_player.volume_db = SILENT_DB
		var _ce: int = _bgm_player.finished.connect(_on_bgm_finished)
		add_child(_bgm_player)

func configure(assets_root: String, sounds_table: Dictionary, music_list: Array = []) -> void:
	_ensure_pool()
	for p: AudioStreamPlayer in _pool:
		if is_instance_valid(p):
			p.stop()
			p.stream = null
	if is_instance_valid(_bgm_player):
		_bgm_player.stop()
		_bgm_player.stream_paused = false
		_bgm_player.stream = null
		_bgm_player.volume_db = SILENT_DB
	_assets_root = assets_root
	_sounds = sounds_table
	_stream_cache.clear()
	_stream_lru_order.clear()
	_bgm_stream_cache.clear()
	_bgm_stream_lru_order.clear()
	bgm_disk_load_count = 0
	_last_played_ms.clear()
	play_count = 0
	_bgm_active = false
	_bgm_paused_by_mute = false
	_bgm_explicitly_stopped = false
	_bgm_current_track = ""
	_bgm_current_gain = 0.0
	_bgm_fade_duration = 0.0
	_bgm_stop_after_fade = false
	if not music_list.is_empty():
		set_music_tracks(music_list)
	else:
		_music_tracks = AudioStreamLoader.discover_music_tracks(_assets_root)
		_music_track_index = 0
	sync_from_settings()

func update_catalog_audio(assets_root: String, sounds_table: Dictionary, music_list: Array = []) -> void:
	_ensure_pool()
	var prev_root: String = _assets_root
	_assets_root = assets_root if assets_root != "" else _assets_root
	_sounds = sounds_table
	_stream_cache.clear()
	_stream_lru_order.clear()
	var new_tracks: Array[String] = AudioStreamLoader.normalize_music_tracks(music_list) if not music_list.is_empty() else AudioStreamLoader.discover_music_tracks(_assets_root)
	var keep_bgm: bool = false
	var keep_idx: int = -1
	if _bgm_active and _bgm_current_track != "":
		keep_idx = new_tracks.find(_bgm_current_track)
		if keep_idx >= 0:
			keep_bgm = AudioStreamLoader.resolve_bgm_path(_bgm_current_track, prev_root) == AudioStreamLoader.resolve_bgm_path(_bgm_current_track, _assets_root)
	if keep_bgm:
		_music_tracks = new_tracks
		_music_track_index = keep_idx
		if is_instance_valid(_bgm_player) and _bgm_player.stream != null:
			AudioStreamLoader.apply_stream_loop(_bgm_player.stream, _music_tracks.size() <= 1)
		_apply_master_bus_mute()
		_sync_bgm_playback(false)
		return
	if prev_root != _assets_root:
		_bgm_stream_cache.clear()
		_bgm_stream_lru_order.clear()
	if _bgm_active:
		_stop_bgm_internal(0.0, false)
		_bgm_current_track = ""
	_music_tracks = new_tracks
	_music_track_index = 0
	sync_from_settings()

func set_music_tracks(tracks: Array) -> void:
	_music_tracks = AudioStreamLoader.normalize_music_tracks(tracks)
	_music_track_index = 0
func get_music_tracks() -> Array[String]:
	return _music_tracks.duplicate()
func _is_bgm_silenced() -> bool:
	return muted or _music_off or _music_volume <= 0.001
func is_bgm_playing() -> bool:
	return _bgm_active and not _is_bgm_silenced() and not _bgm_paused_by_mute
func get_current_bgm_track() -> String:
	return _bgm_current_track
func get_bgm_cache_size() -> int:
	return _bgm_stream_cache.size()
func is_headless() -> bool:
	return DisplayServer.get_name() == "headless"

func _apply_master_bus_mute() -> void:
	var bus_idx: int = AudioServer.get_bus_index("Master")
	if bus_idx < 0 and AudioServer.bus_count > 0:
		bus_idx = 0
	if bus_idx >= 0:
		AudioServer.set_bus_mute(bus_idx, muted)

func _apply_bgm_gain(gain: float) -> void:
	if not is_instance_valid(_bgm_player):
		return
	var effective: float = 0.0 if _is_bgm_silenced() else clampf(gain, 0.0, 1.0)
	_bgm_player.volume_db = SILENT_DB if effective <= 0.001 else linear_to_db(effective)

func _start_bgm_fade(target_gain: float, fade_sec: float, stop_on_end: bool = false) -> void:
	_bgm_stop_after_fade = stop_on_end
	if fade_sec <= 0.001:
		_bgm_fade_duration = 0.0
		_bgm_current_gain = clampf(target_gain, 0.0, 1.0)
		_apply_bgm_gain(_bgm_current_gain)
		if stop_on_end:
			_bgm_stop_after_fade = false
			_bgm_active = false
			_bgm_paused_by_mute = false
			if is_instance_valid(_bgm_player):
				_bgm_player.stop()
				_bgm_player.stream_paused = false
		return
	_bgm_fade_from = _bgm_current_gain
	_bgm_fade_to = clampf(target_gain, 0.0, 1.0)
	_bgm_fade_elapsed = 0.0
	_bgm_fade_duration = fade_sec

func _get_or_load_bgm_stream(full_path: String, enable_loop: bool) -> AudioStream:
	if full_path == "":
		return null
	if _bgm_stream_cache.has(full_path):
		AudioStreamLoader.touch_string_lru(_bgm_stream_lru_order, full_path)
		var cached: Variant = _bgm_stream_cache[full_path]
		if cached is AudioStream:
			var cs: AudioStream = cached
			AudioStreamLoader.apply_stream_loop(cs, enable_loop)
			return cs
		return null
	var stream: AudioStream = AudioStreamLoader.load_audio_stream_from_path(full_path, enable_loop)
	if stream != null:
		bgm_disk_load_count += 1
		AudioStreamLoader.put_string_lru(_bgm_stream_cache, _bgm_stream_lru_order, full_path, stream, MAX_BGM_STREAM_CACHE)
	return stream

func play_bgm(track_path: String, fade_sec: float = DEFAULT_BGM_FADE_SEC) -> bool:
	_ensure_pool()
	if _is_bgm_silenced():
		_apply_bgm_gain(0.0)
		if muted and is_instance_valid(_bgm_player):
			_bgm_paused_by_mute = true
			if _bgm_player.playing:
				_bgm_player.stream_paused = true
		return false
	var full_path: String = AudioStreamLoader.resolve_bgm_path(track_path, _assets_root)
	var stream: AudioStream = _get_or_load_bgm_stream(full_path, _music_tracks.size() <= 1)
	if stream == null:
		return false
	_bgm_current_track = track_path
	_bgm_active = true
	_bgm_paused_by_mute = false
	_bgm_explicitly_stopped = false
	if is_instance_valid(_bgm_player):
		_bgm_player.stream_paused = false
		_bgm_player.stream = stream
		_bgm_current_gain = 0.0 if fade_sec > 0.001 else _music_volume
		_apply_bgm_gain(_bgm_current_gain)
		if not is_headless():
			_bgm_player.play()
	_start_bgm_fade(_music_volume, fade_sec, false)
	return true

func _stop_bgm_internal(fade_sec: float, mark_explicit: bool) -> void:
	if mark_explicit:
		_bgm_explicitly_stopped = true
	if not _bgm_active and (not is_instance_valid(_bgm_player) or not _bgm_player.playing):
		_bgm_active = false
		_bgm_paused_by_mute = false
		_bgm_fade_duration = 0.0
		_bgm_stop_after_fade = false
		_bgm_current_gain = 0.0
		_apply_bgm_gain(0.0)
		if is_instance_valid(_bgm_player):
			_bgm_player.stream_paused = false
		return
	_start_bgm_fade(0.0, fade_sec, true)
func stop_bgm(fade_sec: float = DEFAULT_BGM_FADE_SEC) -> void:
	_stop_bgm_internal(fade_sec, true)

func start_bgm_playlist(fade_sec: float = DEFAULT_BGM_FADE_SEC) -> bool:
	if _is_bgm_silenced() or _music_tracks.is_empty():
		return false
	var count: int = _music_tracks.size()
	for attempt: int in range(count):
		var idx: int = (_music_track_index + attempt) % count
		if play_bgm(_music_tracks[idx], fade_sec):
			_music_track_index = idx
			return true
	return false

func _on_bgm_finished() -> void:
	if _bgm_stop_after_fade or _bgm_explicitly_stopped or not _bgm_active or _is_bgm_silenced() or _music_tracks.is_empty():
		return
	_music_track_index = (_music_track_index + 1) % _music_tracks.size()
	var _ok: bool = start_bgm_playlist(0.25)

func _apply_sfx_mute_state() -> void:
	if muted or _sfx_volume <= 0.001:
		for p: AudioStreamPlayer in _pool:
			if is_instance_valid(p):
				p.stop()
				p.volume_db = SILENT_DB

func _sync_bgm_playback(allow_volume_fade: bool) -> void:
	if not is_instance_valid(_bgm_player):
		return
	if _music_off or _music_volume <= 0.001:
		_stop_bgm_internal(0.0, false)
		return
	if muted:
		_bgm_paused_by_mute = true
		if not _bgm_stop_after_fade and _bgm_fade_duration > 0.0:
			_bgm_fade_to = _music_volume
		if _bgm_player.playing:
			_bgm_player.stream_paused = true
		_bgm_player.volume_db = SILENT_DB
		return
	_bgm_paused_by_mute = false
	_bgm_player.stream_paused = false
	if not _bgm_active:
		if not _music_tracks.is_empty() and not _bgm_explicitly_stopped:
			var _started: bool = start_bgm_playlist(DEFAULT_BGM_FADE_SEC)
		else:
			_bgm_current_gain = _music_volume
			_apply_bgm_gain(_music_volume)
	elif not _bgm_stop_after_fade:
		if not is_headless() and not _bgm_player.playing and _bgm_player.stream != null:
			_bgm_player.play()
		if allow_volume_fade:
			_start_bgm_fade(_music_volume, 0.15, false)
		else:
			if _bgm_fade_duration <= 0.0:
				_bgm_current_gain = _music_volume
			_apply_bgm_gain(_bgm_current_gain)
	else:
		_apply_bgm_gain(_bgm_current_gain)

func set_muted(value: bool, persist: bool = true) -> void:
	muted = value
	ClientSettings.set_value("soundEffectsOff", 1 if value else 0, persist)
	_apply_master_bus_mute()
	_apply_sfx_mute_state()
	_sync_bgm_playback(false)
func set_sfx_volume(vol: float) -> void:
	_sfx_volume = clampf(vol, 0.0, 1.0)
	ClientSettings.set_value("soundEffectsLoudness", _sfx_volume, false)
	_apply_sfx_mute_state()
func set_music_off(off: bool) -> void:
	_music_off = off
	if not off:
		_bgm_explicitly_stopped = false
	ClientSettings.set_value("musicOff", 1 if off else 0, false)
	sync_from_settings()
func set_music_volume(vol: float) -> void:
	_music_volume = clampf(vol, 0.0, 1.0)
	ClientSettings.set_value("musicLoudness", _music_volume, false)
	sync_from_settings()
func sync_from_settings() -> void:
	muted = ClientSettings.get_int("soundEffectsOff", 0) == 1
	_sfx_volume = clampf(ClientSettings.get_float("soundEffectsLoudness", 1.0), 0.0, 1.0)
	_music_off = ClientSettings.get_int("musicOff", 0) == 1
	_music_volume = clampf(ClientSettings.get_float("musicLoudness", 1.0), 0.0, 1.0)
	_apply_master_bus_mute()
	_apply_sfx_mute_state()
	_sync_bgm_playback(true)

func play_sound(sound_id: int, volume: float = 1.0) -> bool:
	var cfg_muted: bool = ClientSettings.get_int("soundEffectsOff", 0) == 1
	if cfg_muted != muted:
		muted = cfg_muted
		_apply_master_bus_mute()
	var master_vol: float = clampf(ClientSettings.get_float("soundEffectsLoudness", 1.0), 0.0, 1.0)
	_sfx_volume = master_vol
	if muted or master_vol <= 0.001 or volume <= 0.001 or (volume * master_vol) <= 0.001 or sound_id <= 0:
		return false
	var now: int = Time.get_ticks_msec()
	if _last_played_ms.has(sound_id) and now - int(_last_played_ms[sound_id]) < THROTTLE_MS:
		return false
	var stream: AudioStream = load_sound_stream(sound_id)
	if stream == null:
		return false
	_last_played_ms[sound_id] = now
	if _last_played_ms.size() > MAX_THROTTLE_TRACKED:
		AudioStreamLoader.prune_throttle_table(_last_played_ms, now, THROTTLE_MS)
	play_count += 1
	if is_headless():
		return true
	_ensure_pool()
	var player: AudioStreamPlayer = AudioStreamLoader.pick_player(_pool)
	player.stream = stream
	player.volume_db = linear_to_db(clampf(volume * master_vol, 0.001, 1.0))
	player.play()
	return true
func play_sound_spec(spec: String, volume_scale: float = 1.0) -> bool:
	if volume_scale <= 0.01:
		return false
	var candidates: Array[Dictionary] = AudioStreamLoader.parse_sound_spec(spec)
	if candidates.is_empty():
		return false
	var chosen: Dictionary = candidates[0] if candidates.size() == 1 else candidates[randi() % candidates.size()]
	return play_sound(int(chosen["id"]), clampf(float(chosen["vol"]) * volume_scale, 0.001, 1.0))
func play_sound_spec_at(spec: String, source_tile: Vector2i, listener_tile: Vector2i, max_hear_tiles: float = 14.0) -> bool:
	var dist: float = Vector2(source_tile - listener_tile).length()
	if dist >= max_hear_tiles:
		return false
	var atten: float = clampf(1.0 - (dist / maxf(1.0, max_hear_tiles)), 0.05, 1.0)
	return play_sound_spec(spec, atten * atten)

func load_sound_stream(sound_id: int) -> AudioStream:
	if _stream_cache.has(sound_id):
		AudioStreamLoader.touch_int_lru(_stream_lru_order, sound_id)
		var cached: Variant = _stream_cache[sound_id]
		if cached is AudioStream:
			var cs: AudioStream = cached
			return cs
		return null
	var stream: AudioStream = AudioStreamLoader.load_sfx_stream(_assets_root, _sounds, sound_id)
	AudioStreamLoader.put_int_lru(_stream_cache, _stream_lru_order, sound_id, stream, MAX_STREAM_CACHE)
	return stream

static func _is_safe_rel_path(rel_path: String) -> bool:
	return AudioStreamLoader.is_safe_rel_path(rel_path)
func _decode_wav_buffer(raw: PackedByteArray) -> AudioStreamWAV:
	return AudioStreamLoader.decode_wav_buffer(raw)
