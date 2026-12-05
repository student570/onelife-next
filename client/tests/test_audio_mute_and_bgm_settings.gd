extends SceneTree
## Regression tests for Requirement #4: total mute, BGM toggle, volume=0, fade/track-switch silence,
## user://settings.cfg persistence & cold boot, and HUD + SettingsPage synchronization.
## Run: godot --headless --path client -s res://tests/test_audio_mute_and_bgm_settings.gd

const MainScript: GDScript = preload("res://scripts/main.gd")

var _failures: Array[String] = []


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("FAIL: " + msg)


func _assert_near(a: float, b: float, eps: float, msg: String) -> void:
	if absf(a - b) > eps:
		var detail: String = "%s (got %.4f, expected %.4f)" % [msg, a, b]
		_failures.append(detail)
		push_error("FAIL: " + detail)


static func _make_wav_bytes() -> PackedByteArray:
	var sr: int = 8000
	var n_samples: int = 800
	var data_size: int = n_samples * 2
	var buf: PackedByteArray = PackedByteArray()
	var _r: int = buf.resize(44 + data_size)
	var hdr: PackedByteArray = "RIFF".to_ascii_buffer()
	for i: int in range(4):
		buf[i] = hdr[i]
	buf.encode_u32(4, 36 + data_size)
	var wave: PackedByteArray = "WAVEfmt ".to_ascii_buffer()
	for i: int in range(8):
		buf[8 + i] = wave[i]
	buf.encode_u32(16, 16)
	buf.encode_u16(20, 1)
	buf.encode_u16(22, 1)
	buf.encode_u32(24, sr)
	buf.encode_u32(28, sr * 2)
	buf.encode_u16(32, 2)
	buf.encode_u16(34, 16)
	var dtag: PackedByteArray = "data".to_ascii_buffer()
	for i: int in range(4):
		buf[36 + i] = dtag[i]
	buf.encode_u32(40, data_size)
	return buf


func _write_temp_wav(path: String) -> void:
	var f: FileAccess = FileAccess.open(path, FileAccess.WRITE)
	_assert(f != null, "must create temp wav: " + path)
	if f != null:
		f.store_buffer(_make_wav_bytes())
		f.close()


func _master_bus_muted() -> bool:
	var idx: int = AudioServer.get_bus_index("Master")
	if idx < 0 and AudioServer.bus_count > 0:
		idx = 0
	return idx >= 0 and AudioServer.is_bus_mute(idx)


func _test_total_mute_fade_switch_and_alerts(wav_a: String, wav_b: String, sfx_dir: String) -> void:
	ClientSettings.set_value("soundEffectsOff", 0, false)
	ClientSettings.set_value("soundEffectsLoudness", 0.9, false)
	ClientSettings.set_value("musicOff", 0, false)
	ClientSettings.set_value("musicLoudness", 0.75, false)

	var am: AudioManager = AudioManager.new()
	root.add_child(am)
	var sounds: Dictionary = {101: {"rel_path": "sfx_101.wav", "format": "wav"}}
	am.configure(sfx_dir, sounds, [wav_a, wav_b])
	_assert(am.is_bgm_playing(), "T1: BGM should auto-start when unmuted")
	_assert(not _master_bus_muted(), "T1: Master bus must not be muted initially")

	# Start a fresh fade-in, then immediately toggle total mute mid-fade
	_assert(am.play_bgm(wav_a, 1.0), "T1: play_bgm fade-in should start")
	am._process(0.2)
	am.set_muted(true)
	_assert(am.muted, "T1: muted flag must be true")
	_assert(_master_bus_muted(), "T1: Master bus must be muted when set_muted(true)")
	_assert(not am.is_bgm_playing(), "T1: is_bgm_playing must be false when muted")
	_assert(am._bgm_paused_by_mute, "T1: BGM must be marked paused by mute")
	_assert(am._bgm_player.volume_db <= -79.9, "T1: BGM volume_db must drop to -80 dB on mute")

	# Advance fade timer past completion -> BGM must stay silent & paused
	am._process(0.5)
	am._process(0.6)
	_assert(am._bgm_player.volume_db <= -79.9, "T1: fade _process must never raise BGM volume_db while muted")
	_assert(am._bgm_paused_by_mute, "T1: BGM must stay paused during fade _process while muted")

	# Track switches and _on_bgm_finished while muted must not produce sound
	_assert(not am.play_bgm(wav_b, 0.2), "T1: play_bgm must refuse to play while muted")
	_assert(not am.start_bgm_playlist(0.2), "T1: start_bgm_playlist must refuse while muted")
	am._on_bgm_finished()
	_assert(am._bgm_player.volume_db <= -79.9, "T1: track switch while muted must keep -80 dB")

	# SFX and survival alerts while muted must not play
	var before_cnt: int = am.play_count
	_assert(not am.play_sound(101, 1.0), "T1: play_sound must return false while muted")
	_assert(not am.play_sound_spec("101:1.0", 1.0), "T1: play_sound_spec must return false while muted")
	_assert(not am.play_sound_spec_at("101:1.0", Vector2i(1, 0), Vector2i(0, 0)), "T1: play_sound_spec_at must return false while muted")
	var alerts: SurvivalAlertController = SurvivalAlertController.new()
	var _trig: String = alerts.check_and_trigger(am, true, false, false, 10000)
	_assert(am.play_count == before_cnt, "T1: muted SFX and survival alerts must not increment play_count")

	# Changing music volume while muted must NOT unmute or raise volume_db
	am.set_music_volume(0.5)
	_assert(am._bgm_player.volume_db <= -79.9 and am._bgm_paused_by_mute, "T1: set_music_volume while muted must stay silent")

	# Unmute -> Master bus unmuted, BGM restored to 0.5, SFX & alerts work again
	am.set_muted(false)
	_assert(not _master_bus_muted(), "T1: Master bus must unmute on set_muted(false)")
	_assert(am.is_bgm_playing(), "T1: BGM must resume on set_muted(false)")
	_assert(not am._bgm_paused_by_mute and not am._bgm_player.stream_paused, "T1: BGM player must unpause on set_muted(false)")
	_assert_near(am._bgm_player.volume_db, linear_to_db(0.5), 0.1, "T1: BGM must restore to user music volume 0.5")
	_assert(am.play_sound(101, 1.0), "T1: SFX must play again after unmute")
	var cnt_after_sfx: int = am.play_count
	var _trig2: String = alerts.check_and_trigger(am, false, true, false, 20000)
	_assert(am.play_count == cnt_after_sfx + 1, "T1: survival alert must play after unmute")

	am.stop_bgm(0.0)
	am.queue_free()


func _test_music_off_and_zero_volume(wav_a: String, wav_b: String, sfx_dir: String) -> void:
	ClientSettings.set_value("soundEffectsOff", 0, false)
	ClientSettings.set_value("soundEffectsLoudness", 0.8, false)
	ClientSettings.set_value("musicOff", 0, false)
	ClientSettings.set_value("musicLoudness", 0.8, false)

	var am: AudioManager = AudioManager.new()
	root.add_child(am)
	var sounds: Dictionary = {101: {"rel_path": "sfx_101.wav", "format": "wav"}}
	am.configure(sfx_dir, sounds, [wav_a, wav_b])
	_assert(am.is_bgm_playing(), "T2: BGM starts normally")

	# musicOff=true -> BGM stops immediately, track switch blocked, SFX still works
	am.set_music_off(true)
	_assert(not am.is_bgm_playing(), "T2: set_music_off(true) must stop BGM immediately")
	_assert(am._bgm_player.volume_db <= -79.9, "T2: set_music_off(true) must set BGM to -80 dB")
	_assert(not am.play_bgm(wav_b, 0.0), "T2: play_bgm must fail when musicOff=true")
	am._on_bgm_finished()
	_assert(not am.is_bgm_playing(), "T2: _on_bgm_finished must not play when musicOff=true")
	_assert(am.play_sound(101, 1.0), "T2: SFX must still work when only musicOff=true")

	# Re-enable musicOff=false -> BGM resumes
	am.set_music_off(false)
	_assert(am.is_bgm_playing(), "T2: set_music_off(false) must resume BGM")

	# musicLoudness=0.0 -> BGM stops immediately & track switch blocked
	am.set_music_volume(0.0)
	_assert(not am.is_bgm_playing(), "T2: set_music_volume(0.0) must stop BGM immediately")
	_assert(am._bgm_player.volume_db <= -79.9, "T2: set_music_volume(0.0) must set BGM to -80 dB")
	_assert(not am.play_bgm(wav_b, 0.2), "T2: play_bgm must fail when music volume is 0")

	# Mute + musicOff=true, then unmute -> BGM must stay off!
	am.set_music_volume(0.7)
	am.set_muted(true)
	am.set_music_off(true)
	am.set_muted(false)
	_assert(not _master_bus_muted(), "T2: Master bus must unmute")
	_assert(not am.is_bgm_playing(), "T2: unmuting while musicOff=true must keep BGM off")

	# SFX volume 0 -> SFX & alerts blocked, BGM still plays
	am.set_music_off(false)
	am.set_sfx_volume(0.0)
	_assert(not am.play_sound(101, 1.0), "T2: play_sound must fail when sfx volume is 0")
	_assert(am.is_bgm_playing(), "T2: BGM must still play when only sfx volume is 0")

	am.stop_bgm(0.0)
	am.queue_free()


func _test_cold_start_persistence(wav_a: String) -> void:
	ClientSettings.set_value("soundEffectsOff", 1, false)
	ClientSettings.set_value("soundEffectsLoudness", 0.85, false)
	ClientSettings.set_value("musicOff", 0, false)
	ClientSettings.set_value("musicLoudness", 0.6, false)
	var err: Error = ClientSettings.save()
	_assert(err == OK, "T3: ClientSettings.save() must succeed")

	ClientSettings._loaded = false
	ClientSettings.ensure_loaded()
	var am: AudioManager = AudioManager.new()
	root.add_child(am)
	am.configure("", {}, [wav_a])
	_assert(am.muted and _master_bus_muted(), "T3: cold start with soundEffectsOff=1 must mute AudioManager & Master bus")
	_assert(not am.is_bgm_playing(), "T3: cold start while muted must NOT auto-start BGM")
	_assert(am._bgm_player.volume_db <= -79.9, "T3: cold start while muted must keep BGM at -80 dB")

	am.set_muted(false)
	_assert(not _master_bus_muted(), "T3: unmute after muted cold start must unmute Master bus")
	_assert(am.is_bgm_playing(), "T3: unmute after muted cold start must start BGM playlist")
	am._process(1.0)
	_assert_near(am._bgm_player.volume_db, linear_to_db(0.6), 0.15, "T3: BGM must fade in to persisted 0.6 volume")

	am.stop_bgm(0.0)
	am.queue_free()


func _test_hud_and_settings_page_integration(wav_a: String) -> void:
	ClientSettings.set_value("soundEffectsOff", 0, false)
	ClientSettings.set_value("soundEffectsLoudness", 1.0, false)
	ClientSettings.set_value("musicOff", 0, false)
	ClientSettings.set_value("musicLoudness", 0.8, true)

	var m: OneLifeMain = MainScript.new()
	root.add_child(m)
	m.audio_manager.configure("", {}, [wav_a])
	_assert(m.audio_manager.is_bgm_playing(), "T4: main BGM should be playing initially")

	# 1. HUD quick-mute button mutes BGM + Master bus + persists
	m.hud._on_mute_pressed()
	_assert(m.hud._muted and m.audio_manager.muted and _master_bus_muted(), "T4: HUD mute button must mute AudioManager & Master bus")
	_assert(not m.audio_manager.is_bgm_playing(), "T4: HUD mute button must silence BGM immediately")
	_assert(ClientSettings.get_int("soundEffectsOff", 0) == 1, "T4: HUD mute button must persist soundEffectsOff=1")

	# 2. SettingsPage opens reflecting muted=true; live-toggling _mute_check unmutes immediately; discarding reverts!
	m.hud.open_settings_modal()
	var sp: SettingsPage = m.hud.settings_page
	_assert(sp._mute_check.button_pressed, "T4: SettingsPage must reflect HUD mute=true")
	sp._mute_check.button_pressed = false
	_assert(not m.audio_manager.muted and not _master_bus_muted(), "T4: toggling _mute_check in SettingsPage must take effect immediately")
	_assert(m.audio_manager.is_bgm_playing(), "T4: live unmute in SettingsPage must resume BGM immediately")
	_assert(not m.hud._muted, "T4: live unmute in SettingsPage must sync HUD mute button")

	# Discard unsaved changes -> must revert back to muted=true!
	sp.close_panel(true)
	_assert(m.audio_manager.muted and _master_bus_muted(), "T4: discarding SettingsPage must revert live mute toggle")
	_assert(not m.audio_manager.is_bgm_playing(), "T4: discarding SettingsPage must re-silence BGM")
	_assert(m.hud._muted, "T4: discarding SettingsPage must revert HUD mute button")

	# 3. Open again, unmute + set music volume 0.4 + Save -> persists & applies
	m.hud.open_settings_modal()
	sp._mute_check.button_pressed = false
	sp._music_slider.value = 0.4
	sp._on_save_pressed()
	_assert(not m.audio_manager.muted and not _master_bus_muted(), "T4: saving unmute must keep Master bus unmuted")
	_assert(m.audio_manager.is_bgm_playing(), "T4: saving unmute must play BGM")
	ClientSettings._loaded = false
	_assert(ClientSettings.get_int("soundEffectsOff", 1) == 0, "T4: saved unmute must persist to settings.cfg")
	_assert_near(ClientSettings.get_float("musicLoudness", 0.0), 0.4, 0.01, "T4: saved musicLoudness=0.4 must persist")

	# 4. Live preview of music slider + mute toggle + sfx=0 then Discard must NOT pollute disk settings.cfg
	m.hud.open_settings_modal()
	sp._music_slider.value = 0.2
	sp._sfx_slider.value = 0.0
	_assert(m.audio_manager._sfx_volume <= 0.001, "T4: dragging sfx_slider to 0 must immediately update AudioManager._sfx_volume")
	sp._mute_check.button_pressed = true
	_assert(m.audio_manager.muted and _master_bus_muted(), "T4: live mute preview must mute immediately")
	sp.close_panel(true)
	_assert(not m.audio_manager.muted and m.audio_manager.is_bgm_playing(), "T4: discarding preview must restore unmuted BGM")
	_assert_near(m.audio_manager._sfx_volume, 1.0, 0.01, "T4: discarding sfx_slider=0 must restore _sfx_volume=1.0")
	ClientSettings._loaded = false
	_assert(ClientSettings.get_int("soundEffectsOff", 1) == 0, "T4: mute preview must NOT persist soundEffectsOff=1 to disk")
	_assert_near(ClientSettings.get_float("musicLoudness", 0.0), 0.4, 0.01, "T4: mute preview must NOT flush unsaved musicLoudness=0.2 to disk")

	# 5. Mid-fade mute + volume change while muted + early unmute must fade to new volume (0.3), not stale target
	m.audio_manager.set_music_volume(0.9)
	_assert(m.audio_manager.play_bgm(wav_a, 1.0), "T4: start 1.0s BGM fade-in")
	m.audio_manager._process(0.2)
	m.audio_manager.set_muted(true, false)
	m.audio_manager.set_music_volume(0.3)
	m.audio_manager.set_muted(false, false)
	m.audio_manager._process(1.0)
	_assert_near(m.audio_manager._bgm_player.volume_db, linear_to_db(0.3), 0.12, "T4: unmute mid-fade must converge to updated 0.3 volume")

	m.audio_manager.stop_bgm(0.0)
	m.free()


func _init() -> void:
	call_deferred("_run")


func _run() -> void:
	var orig_sfx_off: int = ClientSettings.get_int("soundEffectsOff", 0)
	var orig_sfx_vol: float = ClientSettings.get_float("soundEffectsLoudness", 1.0)
	var orig_music_off: int = ClientSettings.get_int("musicOff", 0)
	var orig_music_vol: float = ClientSettings.get_float("musicLoudness", 1.0)

	var tmp_dir: String = "user://test_audio_mute_req4"
	var _mk: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(tmp_dir))
	var wav_a: String = tmp_dir.path_join("bgm_a.wav")
	var wav_b: String = tmp_dir.path_join("bgm_b.wav")
	var sfx_wav: String = tmp_dir.path_join("sfx_101.wav")
	_write_temp_wav(wav_a)
	_write_temp_wav(wav_b)
	_write_temp_wav(sfx_wav)

	_test_total_mute_fade_switch_and_alerts(wav_a, wav_b, tmp_dir)
	_test_music_off_and_zero_volume(wav_a, wav_b, tmp_dir)
	_test_cold_start_persistence(wav_a)
	_test_hud_and_settings_page_integration(wav_a)

	var _r1: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(wav_a))
	var _r2: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(wav_b))
	var _r3: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(sfx_wav))
	var _r4: Error = DirAccess.remove_absolute(ProjectSettings.globalize_path(tmp_dir))
	ClientSettings.set_value("soundEffectsOff", orig_sfx_off, false)
	ClientSettings.set_value("soundEffectsLoudness", orig_sfx_vol, false)
	ClientSettings.set_value("musicOff", orig_music_off, false)
	ClientSettings.set_value("musicLoudness", orig_music_vol, true)
	var bus_idx: int = AudioServer.get_bus_index("Master")
	if bus_idx >= 0:
		AudioServer.set_bus_mute(bus_idx, orig_sfx_off == 1)

	if _failures.is_empty():
		print("PASS: test_audio_mute_and_bgm_settings")
		quit(0)
	else:
		print("FAIL: test_audio_mute_and_bgm_settings (%d failure(s))" % _failures.size())
		quit(1)
