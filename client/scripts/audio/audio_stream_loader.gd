class_name AudioStreamLoader
extends RefCounted
## Stateless audio decoding, WAV/OGG buffer loading, BGM discovery,
## sound-spec parsing, player selection, and LRU cache helpers for AudioManager.


static func is_safe_rel_path(rel_path: String) -> bool:
	if rel_path == "" or rel_path.is_absolute_path():
		return false
	if rel_path.contains("\\") or rel_path.contains(":") or rel_path.begins_with("/"):
		return false
	for seg: String in rel_path.split("/"):
		if seg == "..":
			return false
	return true


static func normalize_music_tracks(tracks: Array) -> Array[String]:
	var out: Array[String] = []
	for item_v: Variant in tracks:
		var path_str: String = ""
		if item_v is Dictionary:
			var item_d: Dictionary = item_v
			path_str = str(item_d.get("rel_path", item_d.get("path", ""))).strip_edges()
		else:
			path_str = str(item_v).strip_edges()
		if path_str != "":
			out.append(path_str)
	return out


static func discover_music_tracks(assets_root: String) -> Array[String]:
	var out: Array[String] = []
	var candidate_dirs: Array[String] = []
	if assets_root != "":
		candidate_dirs.append(assets_root.path_join("audio/music"))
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
			out.append(p)
		if not out.is_empty():
			break
	return out


static func resolve_bgm_path(track_path: String, assets_root: String) -> String:
	var trimmed: String = track_path.strip_edges()
	if trimmed == "":
		return ""
	if trimmed.begins_with("res://") or trimmed.begins_with("user://") or trimmed.is_absolute_path():
		return trimmed
	if assets_root != "" and is_safe_rel_path(trimmed):
		return UpdateManager.resolve_asset_path(trimmed, assets_root)
	return ""


static func apply_stream_loop(stream: AudioStream, enable_loop: bool) -> void:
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


static func load_audio_stream_from_path(full_path: String, enable_loop: bool = false) -> AudioStream:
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
	var wav: AudioStreamWAV = decode_wav_buffer(raw)
	if wav != null and enable_loop:
		apply_stream_loop(wav, true)
	return wav


static func get_sound_meta(sounds: Dictionary, sound_id: int) -> Dictionary:
	if sounds.has(sound_id):
		var v: Variant = sounds[sound_id]
		if v is Dictionary:
			var d: Dictionary = v
			return d
	var ks: String = str(sound_id)
	if sounds.has(ks):
		var v2: Variant = sounds[ks]
		if v2 is Dictionary:
			var d2: Dictionary = v2
			return d2
	return {}


static func load_sfx_stream(assets_root: String, sounds: Dictionary, sound_id: int) -> AudioStream:
	var meta: Dictionary = get_sound_meta(sounds, sound_id)
	var rel_path: String = str(meta.get("rel_path", ""))
	if assets_root == "" or not is_safe_rel_path(rel_path):
		return null
	var full_path: String = UpdateManager.resolve_asset_path(rel_path, assets_root)
	if not FileAccess.file_exists(full_path):
		return null
	var raw: PackedByteArray = FileAccess.get_file_as_bytes(full_path)
	if raw.is_empty():
		return null
	var fmt: String = str(meta.get("format", "")).to_lower()
	if fmt == "ogg" or rel_path.to_lower().ends_with(".ogg"):
		return AudioStreamOggVorbis.load_from_buffer(raw)
	return decode_wav_buffer(raw)


static func parse_sound_spec(spec: String) -> Array[Dictionary]:
	var candidates: Array[Dictionary] = []
	var trimmed: String = spec.strip_edges()
	if trimmed == "":
		return candidates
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
		candidates.append({"id": sid, "vol": vol})
	return candidates


static func pick_player(pool: Array[AudioStreamPlayer]) -> AudioStreamPlayer:
	var quietest: AudioStreamPlayer = pool[0]
	for p: AudioStreamPlayer in pool:
		if not p.playing:
			return p
		if p.volume_db < quietest.volume_db:
			quietest = p
	return quietest


static func prune_throttle_table(last_played_ms: Dictionary, now_ms: int, throttle_ms: int) -> void:
	var expired: Array[int] = []
	for sid_v: Variant in last_played_ms.keys():
		var sid: int = int(sid_v)
		if now_ms - int(last_played_ms[sid_v]) >= throttle_ms:
			expired.append(sid)
	for sid: int in expired:
		var _er: bool = last_played_ms.erase(sid)


static func touch_int_lru(lru_order: Array[int], sound_id: int) -> void:
	var idx: int = lru_order.find(sound_id)
	if idx >= 0:
		lru_order.remove_at(idx)
	lru_order.append(sound_id)


static func put_int_lru(cache: Dictionary, lru_order: Array[int], sound_id: int, stream: AudioStream, max_entries: int) -> void:
	cache[sound_id] = stream
	touch_int_lru(lru_order, sound_id)
	while cache.size() > max_entries and not lru_order.is_empty():
		var evict_id: int = lru_order.pop_front()
		if evict_id != sound_id:
			var _er: bool = cache.erase(evict_id)


static func touch_string_lru(lru_order: Array[String], key: String) -> void:
	var idx: int = lru_order.find(key)
	if idx >= 0:
		lru_order.remove_at(idx)
	lru_order.append(key)


static func put_string_lru(cache: Dictionary, lru_order: Array[String], key: String, stream: AudioStream, max_entries: int) -> void:
	cache[key] = stream
	touch_string_lru(lru_order, key)
	while cache.size() > max_entries and not lru_order.is_empty():
		var evict_key: String = lru_order.pop_front()
		if evict_key != key:
			var _er: bool = cache.erase(evict_key)


static func decode_wav_buffer(raw: PackedByteArray) -> AudioStreamWAV:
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
