class_name AudioManager
extends Node
## Lightweight runtime audio manager loading WAV/OGG via FileAccess with pooling, mute, throttle,
## LRU cache, negative cache, and a full BGM playback pipeline with looping and fade-in/fade-out.
## Degrades safely in headless mode or when audio files are missing.

const POOL_SIZE: int = 8
const THROTTLE_MS: int = 60
const MAX_STREAM_CACHE: int = 128
const MAX_BGM_STREAM_CACHE: int = 4
const MAX_THROTTLE_TRACKED: int = 256
const DEFAULT_BGM_FADE_SEC: float = 0.6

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
var _bgm_active: bool = false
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
			if is_instance_valid(_bgm_player):
				_bgm_player.stop()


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
		_bgm_player.stream = null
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
	_bgm_current_track = ""
	_bgm_fade_duration = 0.0
	_bgm_stop_after_fade = false
	if not music_list.is_empty():
		set_music_tracks(music_list)
	else:
		_discover_music_tracks()
	sync_from_settings()


func set_music_tracks(tracks: Array) -> void:
	_music_tracks.clear()
	_music_track_index = 0
	for item_v: Variant in tracks:
		var path_str: String = ""
		if item_v is Dictionary:
			var item_d: Dictionary = item_v
			path_str = str(item_d.get("rel_path", item_d.get("path", ""))).strip_edges()
		else:
			path_str = str(item_v).strip_edges()
		if path_str != "":
			_music_tracks.append(path_str)


func get_music_tracks() -> Array[String]:
	return _music_tracks.duplicate()


func is_bgm_playing() -> bool:
	return _bgm_active


func get_current_bgm_track() -> String:
	return _bgm_current_track


func _discover_music_tracks() -> void:
	_music_tracks.clear()
	_music_track_index = 0
	var candidate_dirs: Array[String] = []
	if _assets_root != "":
		candidate_dirs.append(_assets_root.path_join("audio/music"))
	candidate_dirs.append("res://assets/audio/music")
	candidate_dirs.append("user://assets/audio/music")
	var seen: Dictionary = {}
	for dir_path: String in candidate_dirs:
		if seen.has(dir_path):
			continue
		seen[dir_path] = true
		var dir: DirAccess = DirAccess.open(dir_path)
		if dir == null:
			continue
		var found: Array[String] = []
		var _lb: Error = dir.list_dir_begin()
		var fname: String = dir.get_next()
		while fname != "":
			if not dir.current_is_dir():
				var lower: String = fname.to_lower()
				if lower.ends_with(".ogg") or lower.ends_with(".wav"):
					found.append(dir_path.path_join(fname))
			fname = dir.get_next()
		dir.list_dir_end()
		found.sort()
		for p: String in found:
			_music_tracks.append(p)
		if not _music_tracks.is_empty():
			break


func _resolve_bgm_path(track_path: String) -> String:
	var trimmed: String = track_path.strip_edges()
	if trimmed == "":
		return ""
	if trimmed.begins_with("res://") or trimmed.begins_with("user://") or trimmed.is_absolute_path():
		return trimmed
	if _assets_root != "" and _is_safe_rel_path(trimmed):
		return UpdateManager.resolve_asset_path(trimmed, _assets_root)
	return ""


func _load_audio_stream_from_path(full_path: String, enable_loop: bool = false) -> AudioStream:
	if full_path == "" or not FileAccess.file_exists(full_path):
		return null
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(full_path)
	if raw.is_empty():
		return null
	var lower: String = full_path.to_lower()
	if lower.ends_with(".ogg"):
		var ogg: AudioStreamOggVorbis = AudioStreamOggVorbis.load_from_buffer(raw)
		if ogg != null and enable_loop:
			ogg.loop = true
		return ogg
	var wav: AudioStreamWAV = _decode_wav_buffer(raw)
	if wav != null and enable_loop:
		wav.loop_mode = AudioStreamWAV.LOOP_FORWARD
		var sample_count: int = wav.data.size()
		if wav.format == AudioStreamWAV.FORMAT_16_BITS:
			sample_count = sample_count >> 1
		if wav.stereo:
			sample_count = sample_count >> 1
		wav.loop_begin = 0
		wav.loop_end = maxi(0, sample_count)
	return wav


func _apply_bgm_gain(gain: float) -> void:
	if not is_instance_valid(_bgm_player):
		return
	var clamped: float = clampf(gain, 0.0, 1.0)
	_bgm_player.volume_db = -80.0 if clamped <= 0.001 else linear_to_db(clamped)


func _start_bgm_fade(target_gain: float, fade_sec: float, stop_on_end: bool = false) -> void:
	_bgm_stop_after_fade = stop_on_end
	if fade_sec <= 0.001:
		_bgm_fade_duration = 0.0
		_bgm_current_gain = clampf(target_gain, 0.0, 1.0)
		_apply_bgm_gain(_bgm_current_gain)
		if stop_on_end:
			_bgm_stop_after_fade = false
			_bgm_active = false
			if is_instance_valid(_bgm_player):
				_bgm_player.stop()
		return
	_bgm_fade_from = _bgm_current_gain
	_bgm_fade_to = clampf(target_gain, 0.0, 1.0)
	_bgm_fade_elapsed = 0.0
	_bgm_fade_duration = fade_sec


func _apply_bgm_stream_loop(stream: AudioStream, enable_loop: bool) -> void:
	if stream is AudioStreamOggVorbis:
		var ogg: AudioStreamOggVorbis = stream
		ogg.loop = enable_loop
	elif stream is AudioStreamWAV:
		var wav: AudioStreamWAV = stream
		if enable_loop:
			wav.loop_mode = AudioStreamWAV.LOOP_FORWARD
			var sample_count: int = wav.data.size()
			if wav.format == AudioStreamWAV.FORMAT_16_BITS:
				sample_count = sample_count >> 1
			if wav.stereo:
				sample_count = sample_count >> 1
			wav.loop_begin = 0
			wav.loop_end = maxi(0, sample_count)
		else:
			wav.loop_mode = AudioStreamWAV.LOOP_DISABLED


func _touch_bgm_cache_key(full_path: String) -> void:
	var idx: int = _bgm_stream_lru_order.find(full_path)
	if idx >= 0:
		_bgm_stream_lru_order.remove_at(idx)
	_bgm_stream_lru_order.append(full_path)


func _put_bgm_stream_cache(full_path: String, stream: AudioStream) -> void:
	_bgm_stream_cache[full_path] = stream
	_touch_bgm_cache_key(full_path)
	while _bgm_stream_cache.size() > MAX_BGM_STREAM_CACHE and not _bgm_stream_lru_order.is_empty():
		var evict_path: String = _bgm_stream_lru_order.pop_front()
		if evict_path != full_path:
			var _er: bool = _bgm_stream_cache.erase(evict_path)


func _get_or_load_bgm_stream(full_path: String, enable_loop: bool) -> AudioStream:
	if full_path == "":
		return null
	if _bgm_stream_cache.has(full_path):
		_touch_bgm_cache_key(full_path)
		var cached: Variant = _bgm_stream_cache[full_path]
		if cached is AudioStream:
			var cs: AudioStream = cached
			_apply_bgm_stream_loop(cs, enable_loop)
			return cs
		return null
	var stream: AudioStream = _load_audio_stream_from_path(full_path, enable_loop)
	if stream != null:
		bgm_disk_load_count += 1
		_put_bgm_stream_cache(full_path, stream)
	return stream


func get_bgm_cache_size() -> int:
	return _bgm_stream_cache.size()


func play_bgm(track_path: String, fade_sec: float = DEFAULT_BGM_FADE_SEC) -> bool:
	_ensure_pool()
	if _music_off or _music_volume <= 0.001:
		return false
	var full_path: String = _resolve_bgm_path(track_path)
	var loop_single: bool = _music_tracks.size() <= 1
	var stream: AudioStream = _get_or_load_bgm_stream(full_path, loop_single)
	if stream == null:
		return false
	_bgm_current_track = track_path
	_bgm_active = true
	if is_instance_valid(_bgm_player):
		_bgm_player.stream = stream
		if fade_sec > 0.001:
			_bgm_current_gain = 0.0
			_apply_bgm_gain(0.0)
		else:
			_bgm_current_gain = _music_volume
			_apply_bgm_gain(_music_volume)
		if not is_headless():
			_bgm_player.play()
	_start_bgm_fade(_music_volume, fade_sec, false)
	return true


func stop_bgm(fade_sec: float = DEFAULT_BGM_FADE_SEC) -> void:
	if not _bgm_active and (not is_instance_valid(_bgm_player) or not _bgm_player.playing):
		_bgm_active = false
		return
	_start_bgm_fade(0.0, fade_sec, true)


func start_bgm_playlist(fade_sec: float = DEFAULT_BGM_FADE_SEC) -> bool:
	if _music_off or _music_volume <= 0.001 or _music_tracks.is_empty():
		return false
	var count: int = _music_tracks.size()
	for attempt: int in range(count):
		var idx: int = (_music_track_index + attempt) % count
		if play_bgm(_music_tracks[idx], fade_sec):
			_music_track_index = idx
			return true
	return false


func _on_bgm_finished() -> void:
	if not _bgm_active or _music_off or _music_volume <= 0.001 or _music_tracks.is_empty():
		return
	_music_track_index = (_music_track_index + 1) % _music_tracks.size()
	var _ok: bool = start_bgm_playlist(0.25)


func set_muted(value: bool) -> void:
	muted = value
	ClientSettings.set_value("soundEffectsOff", 1 if value else 0, false)
	sync_from_settings()


func set_music_off(off: bool) -> void:
	_music_off = off
	ClientSettings.set_value("musicOff", 1 if off else 0, false)
	sync_from_settings()


func set_music_volume(vol: float) -> void:
	var clamped: float = clampf(vol, 0.0, 1.0)
	_music_volume = clamped
	ClientSettings.set_value("musicLoudness", clamped, false)
	sync_from_settings()


func sync_from_settings() -> void:
	var sfx_off: bool = ClientSettings.get_int("soundEffectsOff", 0) == 1
	var music_off: bool = ClientSettings.get_int("musicOff", 0) == 1
	var music_vol: float = clampf(ClientSettings.get_float("musicLoudness", 1.0), 0.0, 1.0)
	muted = sfx_off
	_music_off = music_off
	_music_volume = music_vol
	if muted:
		for p: AudioStreamPlayer in _pool:
			if is_instance_valid(p):
				p.stop()
	if is_instance_valid(_bgm_player):
		if _music_off or _music_volume <= 0.001:
			stop_bgm(0.0)
		else:
			if not _bgm_active:
				if not _music_tracks.is_empty():
					var _started: bool = start_bgm_playlist(DEFAULT_BGM_FADE_SEC)
				else:
					_bgm_current_gain = _music_volume
					_apply_bgm_gain(_music_volume)
			else:
				_start_bgm_fade(_music_volume, 0.15, false)


func is_headless() -> bool:
	return DisplayServer.get_name() == "headless"


func _pick_player() -> AudioStreamPlayer:
	_ensure_pool()
	var quietest: AudioStreamPlayer = _pool[0]
	for p: AudioStreamPlayer in _pool:
		if not p.playing:
			return p
		if p.volume_db < quietest.volume_db:
			quietest = p
	return quietest


func play_sound(sound_id: int, volume: float = 1.0) -> bool:
	var cfg_muted: bool = ClientSettings.get_int("soundEffectsOff", 0) == 1
	muted = cfg_muted
	var master_vol: float = clampf(ClientSettings.get_float("soundEffectsLoudness", 1.0), 0.0, 1.0)
	if muted or master_vol <= 0.001 or volume <= 0.001 or (volume * master_vol) <= 0.001 or sound_id <= 0:
		return false
	var now: int = Time.get_ticks_msec()
	if _last_played_ms.has(sound_id):
		var prev: int = int(_last_played_ms[sound_id])
		if now - prev < THROTTLE_MS:
			return false
	var stream: AudioStream = load_sound_stream(sound_id)
	if stream == null:
		return false
	_last_played_ms[sound_id] = now
	if _last_played_ms.size() > MAX_THROTTLE_TRACKED:
		_prune_throttle_table(now)
	play_count += 1
	if is_headless():
		return true
	var player: AudioStreamPlayer = _pick_player()
	player.stream = stream
	player.volume_db = linear_to_db(clampf(volume * master_vol, 0.001, 1.0))
	player.play()
	return true


func play_sound_spec(spec: String, volume_scale: float = 1.0) -> bool:
	var trimmed: String = spec.strip_edges()
	if trimmed == "" or volume_scale <= 0.01:
		return false
	var normalized: String = trimmed.replace(",", " ").replace("#", " ")
	var tokens: PackedStringArray = normalized.split(" ", false)
	var candidates: Array[Dictionary] = []
	for tok: String in tokens:
		var parts: PackedStringArray = tok.split(":", false)
		if parts.is_empty():
			continue
		var id_str: String = parts[0]
		if not id_str.is_valid_int():
			continue
		var sid: int = int(id_str)
		if sid <= 0:
			continue
		var vol: float = 1.0
		if parts.size() >= 2 and parts[1].is_valid_float():
			vol = float(parts[1])
		candidates.append({"id": sid, "vol": vol})
	if candidates.is_empty():
		return false
	var chosen: Dictionary = candidates[0] if candidates.size() == 1 else candidates[randi() % candidates.size()]
	var chosen_id: int = int(chosen["id"])
	var chosen_vol: float = float(chosen["vol"])
	return play_sound(chosen_id, clampf(chosen_vol * volume_scale, 0.001, 1.0))


func play_sound_spec_at(
	spec: String,
	source_tile: Vector2i,
	listener_tile: Vector2i,
	max_hear_tiles: float = 14.0,
) -> bool:
	var dist: float = Vector2(source_tile - listener_tile).length()
	if dist >= max_hear_tiles:
		return false
	var atten: float = clampf(1.0 - (dist / maxf(1.0, max_hear_tiles)), 0.05, 1.0)
	return play_sound_spec(spec, atten * atten)


func _prune_throttle_table(now_ms: int) -> void:
	var expired: Array[int] = []
	for sid_v: Variant in _last_played_ms.keys():
		var sid: int = int(sid_v)
		if now_ms - int(_last_played_ms[sid_v]) >= THROTTLE_MS:
			expired.append(sid)
	for sid: int in expired:
		var _er: bool = _last_played_ms.erase(sid)


func _touch_cache_key(sound_id: int) -> void:
	var idx: int = _stream_lru_order.find(sound_id)
	if idx >= 0:
		_stream_lru_order.remove_at(idx)
	_stream_lru_order.append(sound_id)


func _put_stream_cache(sound_id: int, stream: AudioStream) -> void:
	_stream_cache[sound_id] = stream
	_touch_cache_key(sound_id)
	while _stream_cache.size() > MAX_STREAM_CACHE and not _stream_lru_order.is_empty():
		var evict_id: int = _stream_lru_order.pop_front()
		if evict_id != sound_id:
			var _er: bool = _stream_cache.erase(evict_id)


func load_sound_stream(sound_id: int) -> AudioStream:
	if _stream_cache.has(sound_id):
		_touch_cache_key(sound_id)
		var cached: Variant = _stream_cache[sound_id]
		if cached is AudioStream:
			var cs: AudioStream = cached
			return cs
		return null

	var meta: Dictionary = _get_sound_meta(sound_id)
	var rel_path: String = str(meta.get("rel_path", ""))
	if _assets_root == "" or not _is_safe_rel_path(rel_path):
		_put_stream_cache(sound_id, null)
		return null
	var full_path: String = UpdateManager.resolve_asset_path(rel_path, _assets_root)
	if not FileAccess.file_exists(full_path):
		_put_stream_cache(sound_id, null)
		return null
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(full_path)
	if raw.is_empty():
		_put_stream_cache(sound_id, null)
		return null

	var fmt: String = str(meta.get("format", "")).to_lower()
	var stream: AudioStream = null
	if fmt == "ogg" or rel_path.to_lower().ends_with(".ogg"):
		stream = AudioStreamOggVorbis.load_from_buffer(raw)
	else:
		stream = _decode_wav_buffer(raw)
	_put_stream_cache(sound_id, stream)
	return stream


static func _is_safe_rel_path(rel_path: String) -> bool:
	if rel_path == "" or rel_path.is_absolute_path():
		return false
	if rel_path.contains("\\") or rel_path.contains(":") or rel_path.begins_with("/"):
		return false
	for seg: String in rel_path.split("/"):
		if seg == "..":
			return false
	return true


func _get_sound_meta(sound_id: int) -> Dictionary:
	if _sounds.has(sound_id):
		var v: Variant = _sounds[sound_id]
		if v is Dictionary:
			var d: Dictionary = v
			return d
	var ks: String = str(sound_id)
	if _sounds.has(ks):
		var v2: Variant = _sounds[ks]
		if v2 is Dictionary:
			var d2: Dictionary = v2
			return d2
	return {}


func _decode_wav_buffer(raw: PackedByteArray) -> AudioStreamWAV:
	if raw.size() < 44:
		return null
	if raw.slice(0, 4).get_string_from_ascii() != "RIFF" or raw.slice(8, 12).get_string_from_ascii() != "WAVE":
		return null
	var audio_format: int = 0
	var channels: int = 0
	var sample_rate: int = 0
	var bits_per_sample: int = 0
	var has_fmt: bool = false
	var pcm_data: PackedByteArray = PackedByteArray()
	var pos: int = 12
	while pos + 8 <= raw.size():
		var chunk_id: String = raw.slice(pos, pos + 4).get_string_from_ascii()
		var chunk_size: int = raw.decode_u32(pos + 4)
		pos += 8
		var avail: int = raw.size() - pos
		if avail <= 0:
			break
		var actual_size: int = mini(chunk_size, avail)
		if chunk_id == "fmt " and actual_size >= 16:
			audio_format = raw.decode_u16(pos)
			channels = raw.decode_u16(pos + 2)
			sample_rate = raw.decode_u32(pos + 4)
			bits_per_sample = raw.decode_u16(pos + 14)
			has_fmt = true
		elif chunk_id == "data":
			pcm_data = raw.slice(pos, pos + actual_size)
		if actual_size < chunk_size:
			break
		pos += chunk_size + (chunk_size & 1)
	if not has_fmt:
		return null
	if audio_format != 1:
		push_warning("AudioManager: unsupported non-PCM WAV audio_format=%d" % audio_format)
		return null
	if channels < 1 or channels > 2:
		return null
	if sample_rate < 4000 or sample_rate > 192000:
		push_warning("AudioManager: invalid WAV sample_rate=%d" % sample_rate)
		return null
	if bits_per_sample != 8 and bits_per_sample != 16:
		return null
	var frame_bytes: int = channels * (bits_per_sample >> 3)
	var aligned_len: int = pcm_data.size() - (pcm_data.size() % frame_bytes)
	if aligned_len <= 0:
		return null
	if aligned_len < pcm_data.size():
		pcm_data = pcm_data.slice(0, aligned_len)
	if bits_per_sample == 8:
		for i: int in range(pcm_data.size()):
			pcm_data[i] = pcm_data[i] ^ 0x80
	var wav: AudioStreamWAV = AudioStreamWAV.new()
	wav.format = AudioStreamWAV.FORMAT_8_BITS if bits_per_sample == 8 else AudioStreamWAV.FORMAT_16_BITS
	wav.stereo = channels == 2
	wav.mix_rate = sample_rate
	wav.data = pcm_data
	return wav
