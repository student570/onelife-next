class_name AudioManager
extends Node
## Lightweight runtime audio manager loading WAV/OGG via FileAccess with pooling, mute, throttle, and negative cache.
## Degrades safely in headless mode or when audio files are missing.

const SettingsScript = preload("res://scripts/settings.gd")
const POOL_SIZE: int = 8
const THROTTLE_MS: int = 60

var muted: bool = false
var play_count: int = 0
var _assets_root: String = ""
var _sounds: Dictionary = {}
var _stream_cache: Dictionary = {}
var _last_played_ms: Dictionary = {}
var _pool: Array[AudioStreamPlayer] = []
var _next_player: int = 0


func _ready() -> void:
	_ensure_pool()


func _ensure_pool() -> void:
	if not _pool.is_empty():
		return
	for i: int in range(POOL_SIZE):
		var p: AudioStreamPlayer = AudioStreamPlayer.new()
		p.name = "Sfx_%d" % i
		add_child(p)
		_pool.append(p)


func configure(assets_root: String, sounds_table: Dictionary) -> void:
	_assets_root = assets_root
	_sounds = sounds_table
	_stream_cache.clear()
	_last_played_ms.clear()
	play_count = 0


func set_muted(value: bool) -> void:
	muted = value
	if muted:
		for p: AudioStreamPlayer in _pool:
			p.stop()


func is_headless() -> bool:
	return DisplayServer.get_name() == "headless"


func play_sound(sound_id: int, volume: float = 1.0) -> bool:
	var cfg_muted: bool = SettingsScript.get_int("soundEffectsOff", 0) == 1
	var master_vol: float = clampf(SettingsScript.get_float("soundEffectsLoudness", 1.0), 0.0, 1.0)
	if muted or cfg_muted or master_vol <= 0.001 or sound_id <= 0:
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
	play_count += 1
	if is_headless():
		return true
	_ensure_pool()
	var player: AudioStreamPlayer = _pool[_next_player]
	_next_player = (_next_player + 1) % _pool.size()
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
		if play_sound(sid, clampf(vol * volume_scale, 0.001, 1.0)):
			return true
	return false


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


func load_sound_stream(sound_id: int) -> AudioStream:
	if _stream_cache.has(sound_id):
		var cached: Variant = _stream_cache[sound_id]
		if cached is AudioStream:
			var cs: AudioStream = cached
			return cs
		return null

	var meta: Dictionary = _get_sound_meta(sound_id)
	var rel_path: String = str(meta.get("rel_path", ""))
	if _assets_root == "" or rel_path == "":
		_stream_cache[sound_id] = null
		return null
	var full_path: String = _assets_root.path_join(rel_path)
	if not FileAccess.file_exists(full_path):
		_stream_cache[sound_id] = null
		return null
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(full_path)
	if raw.is_empty():
		_stream_cache[sound_id] = null
		return null

	var fmt: String = str(meta.get("format", "")).to_lower()
	var stream: AudioStream = null
	if fmt == "ogg" or rel_path.to_lower().ends_with(".ogg"):
		stream = AudioStreamOggVorbis.load_from_buffer(raw)
	else:
		stream = _decode_wav_buffer(raw)
	_stream_cache[sound_id] = stream
	return stream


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
		if pos + chunk_size > raw.size():
			break
		if chunk_id == "fmt " and chunk_size >= 16:
			audio_format = raw.decode_u16(pos)
			channels = raw.decode_u16(pos + 2)
			sample_rate = raw.decode_u32(pos + 4)
			bits_per_sample = raw.decode_u16(pos + 14)
			has_fmt = true
		elif chunk_id == "data":
			pcm_data = raw.slice(pos, pos + chunk_size)
		pos += chunk_size + (chunk_size & 1)
	if not has_fmt or audio_format != 1 or channels < 1 or channels > 2 or sample_rate <= 0:
		return null
	if bits_per_sample != 8 and bits_per_sample != 16:
		return null
	if pcm_data.is_empty():
		return null
	if bits_per_sample == 8:
		for i: int in range(pcm_data.size()):
			pcm_data[i] = pcm_data[i] ^ 0x80
	var wav: AudioStreamWAV = AudioStreamWAV.new()
	wav.format = AudioStreamWAV.FORMAT_8_BITS if bits_per_sample == 8 else AudioStreamWAV.FORMAT_16_BITS
	wav.stereo = channels == 2
	wav.mix_rate = sample_rate
	wav.data = pcm_data
	return wav
