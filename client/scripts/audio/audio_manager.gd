class_name AudioManager
extends Node
## Lightweight runtime audio manager loading WAV/OGG via FileAccess with pooling, mute, throttle, LRU cache, and negative cache.
## Degrades safely in headless mode or when audio files are missing.

const SettingsScript := preload("res://scripts/settings.gd")
const POOL_SIZE: int = 8
const THROTTLE_MS: int = 60
const MAX_STREAM_CACHE: int = 128
const MAX_THROTTLE_TRACKED: int = 256

var muted: bool = false
var play_count: int = 0
var _assets_root: String = ""
var _sounds: Dictionary = {}
var _stream_cache: Dictionary = {}
var _stream_lru_order: Array[int] = []
var _last_played_ms: Dictionary = {}
var _pool: Array[AudioStreamPlayer] = []
var _bgm_player: AudioStreamPlayer = null


func _ready() -> void:
	_ensure_pool()
	sync_from_settings()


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
		add_child(_bgm_player)


func configure(assets_root: String, sounds_table: Dictionary) -> void:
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
	_last_played_ms.clear()
	play_count = 0


func set_muted(value: bool) -> void:
	muted = value
	sync_from_settings()


func sync_from_settings() -> void:
	var sfx_off: bool = SettingsScript.get_int("soundEffectsOff", 0) == 1
	var music_off: bool = SettingsScript.get_int("musicOff", 0) == 1
	var music_vol: float = clampf(SettingsScript.get_float("musicLoudness", 1.0), 0.0, 1.0)
	if muted or sfx_off:
		for p: AudioStreamPlayer in _pool:
			if is_instance_valid(p):
				p.stop()
	if is_instance_valid(_bgm_player):
		if muted or music_off or music_vol <= 0.001:
			_bgm_player.stop()
		else:
			_bgm_player.volume_db = linear_to_db(music_vol)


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
	var cfg_muted: bool = SettingsScript.get_int("soundEffectsOff", 0) == 1
	var master_vol: float = clampf(SettingsScript.get_float("soundEffectsLoudness", 1.0), 0.0, 1.0)
	if muted or cfg_muted or master_vol <= 0.001 or volume <= 0.001 or (volume * master_vol) <= 0.001 or sound_id <= 0:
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
	var full_path: String = _assets_root.path_join(rel_path)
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
