class_name SurvivalAlertController
extends RefCounted
## Detects false -> true transitions of bleeding, fever, and dying with throttled audio alerts.

const ALERT_THROTTLE_MS: int = 3000
const SAMPLE_RATE: int = 22050

var _prev_bleeding: bool = false
var _prev_fever: bool = false
var _prev_dying: bool = false
var _last_alert_ms: Dictionary = {}
var alert_trigger_count: int = 0
var last_triggered_kind: String = ""
var _tone_cache: Dictionary = {}


func reset() -> void:
	_prev_bleeding = false
	_prev_fever = false
	_prev_dying = false
	_last_alert_ms.clear()
	last_triggered_kind = ""


func check_and_trigger(
	audio_manager: AudioManager,
	is_bleeding: bool,
	is_fever: bool,
	is_dying: bool,
	now_ms: int = -1,
) -> String:
	var ts_ms: int = now_ms if now_ms >= 0 else Time.get_ticks_msec()
	var triggered: String = ""
	if is_dying and not _prev_dying:
		if _try_fire_alert(audio_manager, "dying", ts_ms):
			triggered = "dying"
	if is_bleeding and not _prev_bleeding:
		if _try_fire_alert(audio_manager, "bleeding", ts_ms) and triggered == "":
			triggered = "bleeding"
	if is_fever and not _prev_fever:
		if _try_fire_alert(audio_manager, "fever", ts_ms) and triggered == "":
			triggered = "fever"
	_prev_bleeding = is_bleeding
	_prev_fever = is_fever
	_prev_dying = is_dying
	return triggered


func _try_fire_alert(audio_manager: AudioManager, kind: String, ts_ms: int) -> bool:
	if _last_alert_ms.has(kind):
		var prev_ms: int = int(_last_alert_ms[kind])
		if ts_ms - prev_ms < ALERT_THROTTLE_MS:
			return false
	_last_alert_ms[kind] = ts_ms
	last_triggered_kind = kind
	alert_trigger_count += 1
	_play_alert_sound(audio_manager, kind)
	return true


func _play_alert_sound(audio_manager: AudioManager, kind: String) -> void:
	if audio_manager == null or not is_instance_valid(audio_manager):
		return
	var cfg_muted: bool = ClientSettings.get_int("soundEffectsOff", 0) == 1
	var master_vol: float = clampf(ClientSettings.get_float("soundEffectsLoudness", 1.0), 0.0, 1.0)
	if cfg_muted or audio_manager.muted or master_vol <= 0.001:
		return
	audio_manager.play_count += 1
	if audio_manager.is_headless():
		return
	audio_manager._ensure_pool()
	var player: AudioStreamPlayer = AudioStreamLoader.pick_player(audio_manager._pool)
	if player == null:
		return
	player.stream = _get_or_build_tone(kind)
	player.volume_db = linear_to_db(clampf(0.55 * master_vol, 0.001, 1.0))
	player.play()


func _get_or_build_tone(kind: String) -> AudioStreamWAV:
	if _tone_cache.has(kind):
		var cached: Variant = _tone_cache[kind]
		if cached is AudioStreamWAV:
			var cached_wav: AudioStreamWAV = cached
			return cached_wav
	var freq: float = 520.0
	var dur_sec: float = 0.22
	if kind == "dying":
		freq = 740.0
		dur_sec = 0.30
	elif kind == "bleeding":
		freq = 620.0
		dur_sec = 0.24
	var wav: AudioStreamWAV = _build_beep_wav(freq, dur_sec)
	_tone_cache[kind] = wav
	return wav


static func _build_beep_wav(freq_hz: float, dur_sec: float) -> AudioStreamWAV:
	var n_samples: int = maxi(1, int(float(SAMPLE_RATE) * dur_sec))
	var pcm: PackedByteArray = PackedByteArray()
	var _rsz: int = pcm.resize(n_samples * 2)
	for i: int in range(n_samples):
		var t: float = float(i) / float(SAMPLE_RATE)
		var env: float = minf(1.0, float(i) / 300.0) * minf(1.0, float(n_samples - i) / 600.0)
		var sample_f: float = sin(TAU * freq_hz * t) * 0.45 * env
		var sample_i: int = clampi(int(round(sample_f * 32767.0)), -32768, 32767)
		pcm[i * 2] = sample_i & 0xFF
		pcm[i * 2 + 1] = (sample_i >> 8) & 0xFF
	var wav: AudioStreamWAV = AudioStreamWAV.new()
	wav.format = AudioStreamWAV.FORMAT_16_BITS
	wav.mix_rate = SAMPLE_RATE
	wav.stereo = false
	wav.data = pcm
	return wav
