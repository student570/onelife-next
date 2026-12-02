extends SceneTree
## Headless verification for Phase 3B-2.5:
## - process_frame_time() start_pause + pause folding, rot_center + rigid-body orbit + hidden bone chain, fade_min/max=0
## - Dual clothing="s" -> s/s2 routing, body-part anchor sync, invis_holding filter, real v441 6-slot + OGG decode
## - WorldView _hydrated_chunks sound-storm prevention, play_sound_spec(":", "-1:0,100:0.5"), WAV PCM/8-bit/negative cache

const LayeredObjectViewScript := preload("res://scripts/world/layered_object_view.gd")
const EntityViewScript := preload("res://scripts/world/entity_view.gd")
const AnimationBundleLoaderScript := preload("res://scripts/assets/animation_bundle_loader.gd")
const LayeredAnimatorScript := preload("res://scripts/world/layered_animator.gd")
const AudioManagerScript := preload("res://scripts/audio/audio_manager.gd")

var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	var ok: bool = _run_tests()
	quit(0 if ok else 1)
	return true


func _run_tests() -> bool:
	var args: PackedStringArray = OS.get_cmdline_user_args()
	var cat_path: String = ""
	var anim_path: String = ""
	var assets_root: String = ""
	var real_root: String = ""
	for i: int in range(args.size()):
		if args[i] == "--catalog" and i + 1 < args.size():
			cat_path = args[i + 1]
		elif args[i] == "--animations" and i + 1 < args.size():
			anim_path = args[i + 1]
		elif args[i] == "--assets-root" and i + 1 < args.size():
			assets_root = args[i + 1]
		elif args[i] == "--real-root" and i + 1 < args.size():
			real_root = args[i + 1]

	var loader: AssetBundleLoader = AssetBundleLoader.new()
	if not bool(loader.load_catalog(cat_path, assets_root).get("ok", false)):
		push_error("load_catalog failed")
		return false
	var anim_loader: AnimationBundleLoaderScript = AnimationBundleLoaderScript.new()
	if not bool(anim_loader.load_animations(anim_path).get("ok", false)):
		push_error("load_animations failed")
		return false

	# 1. process_frame_time() dual boundary & explicit fade=0
	var ft_cont: float = LayeredAnimatorScript.process_frame_time(1.5, 0.5, 0.0, 0.0)
	if absf(ft_cont - 1.0) > 0.001:
		push_error("start_pause with dur=0,pause=0 froze: %f" % ft_cont)
		return false
	var ft_fold: float = LayeredAnimatorScript.process_frame_time(3.5, 0.5, 1.0, 1.0)
	if absf(ft_fold - 2.0) > 0.001:
		push_error("periodic pause folding mismatch: %f" % ft_fold)
		return false
	var zero_fade_res: Dictionary = LayeredAnimatorScript.eval_track(
		[0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
		0.5
	)
	if absf(float(zero_fade_res.get("fade", 1.0))) > 0.001:
		push_error("Explicit fade_min=0,fade_max=0 should evaluate to 0.0")
		return false

	# 2. Age-bracket debounce
	var lv: LayeredObjectViewScript = LayeredObjectViewScript.new()
	root.add_child(lv)
	lv.set_object(1004, loader, false, 15.0)
	var sp_mid: Sprite2D = lv.get_layer_sprite_by_source_index(1)
	sp_mid.position.x += 5.0
	lv.set_object(1004, loader, false, 16.5)
	if absf(sp_mid.position.x - 5.0) > 0.01:
		push_error("Continuous age inside same bracket rebuilt LayeredObjectView")
		return false

	# 3. rot_center + rigid-body orbit + hidden middle parent bone preservation
	lv.set_object(1006, loader)
	var anim_1006: Dictionary = anim_loader.get_animation(1006, LayeredAnimatorScript.ANIM_MOVING, loader)
	LayeredAnimatorScript.apply(lv, anim_1006, 0.25)
	var orbit_sp: Sprite2D = lv.get_layer_sprite_by_source_index(2)
	if orbit_sp == null or orbit_sp.position.distance_to(Vector2(6.0, 6.0)) > 0.05:
		push_error("Rigid-body orbit with rot_center & hidden parent failed: " + str(orbit_sp.position if orbit_sp else Vector2.ZERO))
		return false
	LayeredAnimatorScript.stop_and_reset(lv)
	if orbit_sp.position.distance_to(Vector2(12.0, 0.0)) > 0.01:
		push_error("stop_and_reset did not restore orbit rest pose")
		return false

	# 4. Dual clothing="s" -> s/s2 routing + invis_holding
	var ev: EntityViewScript = EntityViewScript.new()
	root.add_child(ev)
	ev.update_from_delta({
		"object_id": 1004,
		"age": 20.0,
		"facing": -1,
		"held_object_id": 1007,
		"clothing_ids": [301, 302, 303, 304, 305, 306],
	}, loader)
	for code: String in EntityViewScript.SLOT_DRAW_ORDER:
		var slot_v: LayeredObjectViewScript = ev.clothing_views[code]
		if not slot_v.visible:
			push_error("Clothing slot %s should be visible" % code)
			return false
	if ev.held_view.get_layer_sprite_by_source_index(0) != null or ev.held_view.get_layer_sprite_by_source_index(1) == null:
		push_error("invis_holding=true layer should be hidden when held")
		return false

	# 5. Audio edge cases & WorldView sound-storm prevention
	var audio: AudioManagerScript = AudioManagerScript.new()
	root.add_child(audio)
	audio.configure(assets_root, loader.sounds)
	if audio.play_sound_spec(":"):
		push_error("play_sound_spec(':') should return false safely")
		return false
	if not audio.play_sound_spec("-1:0.0,100:0.5"):
		push_error("play_sound_spec('-1:0.0,100:0.5') should play 100")
		return false
	if audio.load_sound_stream(101) != null or audio.load_sound_stream(102) != null:
		push_error("Non-PCM or 24-bit WAV should return null")
		return false
	var wav8: AudioStream = audio.load_sound_stream(103)
	if not (wav8 is AudioStreamWAV) or (wav8 as AudioStreamWAV).data[0] != 0:
		push_error("8-bit WAV should convert unsigned 0x80 to signed 0x00")
		return false
	var _missing_snd: AudioStream = audio.load_sound_stream(99999)
	if not audio._stream_cache.has(99999):
		push_error("Missing sound should populate negative cache")
		return false

	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	wv.audio_manager = audio
	root.add_child(wv)
	audio.play_count = 0
	audio._last_played_ms.clear()
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 1, "y": 1, "object_id": 307}]})
	if audio.play_count != 0:
		push_error("Initial chunk hydration must not trigger creation_sound storm")
		return false
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 2, "y": 1, "object_id": 307}]})
	if audio.play_count != 1:
		push_error("Incremental chunk update should play creation_sound once, got %d" % audio.play_count)
		return false

	# 6. Real dist/assets/v441 6-slot clothing + animation + OGG decode
	if real_root != "":
		var r_loader: AssetBundleLoader = AssetBundleLoader.new()
		if not bool(r_loader.load_catalog(real_root.path_join("client_catalog.msgpack"), real_root).get("ok", false)):
			push_error("Real catalog load failed")
			return false
		var r_anim: AnimationBundleLoaderScript = AnimationBundleLoaderScript.new()
		if not bool(r_anim.load_animations(real_root.path_join("client_animations.msgpack")).get("ok", false)):
			push_error("Real animations load failed")
			return false
		var r_ev: EntityViewScript = EntityViewScript.new()
		root.add_child(r_ev)
		r_ev.update_from_delta({
			"object_id": 19,
			"age": 20.0,
			"facing": 1,
			"x": 1.0,
			"y": 0.0,
			"clothing_ids": [199, 201, 128, 203, 203, 198],
		}, r_loader)
		for code: String in EntityViewScript.SLOT_DRAW_ORDER:
			var r_slot_v: LayeredObjectViewScript = r_ev.clothing_views[code]
			if not r_slot_v.visible:
				push_error("Real v441 slot %s not visible" % code)
				return false
		var r_hat: LayeredObjectViewScript = r_ev.clothing_views["h"]
		var r_shoe: LayeredObjectViewScript = r_ev.clothing_views["s"]
		if r_hat.position.y >= r_shoe.position.y:
			push_error("Real hat should sit above shoe: hat=%s shoe=%s" % [str(r_hat.position), str(r_shoe.position)])
			return false
		r_ev.step_animation(0.2, r_loader, r_anim)
		var r_audio: AudioManagerScript = AudioManagerScript.new()
		root.add_child(r_audio)
		r_audio.configure(real_root, r_loader.sounds)
		if not (r_audio.load_sound_stream(1940) is AudioStreamOggVorbis):
			r_audio.free()
			r_ev.free()
			push_error("Real OGG sound 1940 failed to decode as AudioStreamOggVorbis")
			return false
		r_audio.free()
		r_ev.free()

	wv.free()
	audio.free()
	ev.free()
	lv.free()
	print("PHASE3B2_ANIM_CLOTHING_AUDIO_OK")
	return true
