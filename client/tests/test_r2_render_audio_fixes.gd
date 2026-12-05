extends SceneTree
## Round 2 render & audio fixes verification suite (Items 1-6: sprites, audio, entities).
## Run: godot --headless --path client -s res://tests/test_r2_render_audio_fixes.gd

const Helper = preload("res://tests/_helper_r2_render_audio.gd")

var _failures: Array[String] = []


func _assert_true(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)
		push_error("FAIL: " + msg)


func _assert_near(a: float, b: float, eps: float, msg: String) -> void:
	if absf(a - b) > eps:
		var detail: String = "%s (got %.4f, expected %.4f)" % [msg, a, b]
		_failures.append(detail)
		push_error("FAIL: " + detail)


func _test_item_1_atlas_scale(loader: AssetBundleLoader) -> void:
	_assert_near(loader.get_sprite_scale(10), 2.0, 0.001, "Item 1: atlas_entries.scale=2.0 must take priority over hd_scale=1.5")
	_assert_near(loader.get_sprite_scale(11), 2.0, 0.001, "Item 1: atlas_entries.scale<=0 must fall back to sprites.hd_scale=2.0")
	_assert_near(loader.get_sprite_scale(14), 1.0, 0.001, "Item 1: negative hd_scale must fall back to 1.0")
	_assert_near(loader.get_sprite_scale(9999), 1.0, 0.001, "Item 1: unknown sprite_id must return 1.0")

	var lv: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv)
	lv.set_object(101, loader)
	var sp0: Sprite2D = lv.get_layer_sprite_by_source_index(0)
	_assert_true(sp0 != null, "Item 1: HD sprite layer 0 must exist")
	if sp0 != null:
		var expected_scale: float = LayeredObjectView.LAYER_SCALE / 2.0
		_assert_near(sp0.scale.x, expected_scale, 0.0001, "Item 1: sp.scale.x must equal LAYER_SCALE / sprite_scale")
		_assert_near(sp0.scale.y, expected_scale, 0.0001, "Item 1: sp.scale.y must equal LAYER_SCALE / sprite_scale")
		_assert_near(sp0.offset.x, -6.0 * 2.0, 0.001, "Item 1: sp.offset.x must be multiplied by sprite_scale")
		_assert_near(sp0.offset.y, 4.0 * 2.0, 0.001, "Item 1: sp.offset.y must be multiplied by sprite_scale")
		var rest0: Dictionary = lv.get_layer_rest_pose(0)
		var rsc: Vector2 = rest0.get("scale", Vector2.ZERO)
		_assert_near(rsc.x, expected_scale, 0.0001, "Item 1: _rest_poses[0].scale must equal eff_scale")
	lv.queue_free()


func _test_item_2_music_and_bgm_lru(assets_dir: String, loader: AssetBundleLoader) -> void:
	var gen_before: int = loader.catalog_generation
	_assert_true(gen_before >= 1, "Item 2: catalog_generation must increment on load_catalog")
	var paths: Array[String] = loader.get_music_paths()
	_assert_true(paths.size() == 3, "Item 2: get_music_paths must return 3 sorted paths, got %d" % paths.size())
	if paths.size() == 3:
		_assert_true(paths[0] == "audio/music/track_0.wav", "Item 2: music paths must be sorted (0)")
		_assert_true(paths[1] == "audio/music/track_1.wav", "Item 2: music paths must be sorted (1)")
		_assert_true(paths[2] == "audio/music/track_2.wav", "Item 2: music paths must be sorted (2)")
	loader.clear_runtime_texture_caches()
	_assert_true(loader.catalog_generation > gen_before, "Item 2: clear_runtime_texture_caches must increment catalog_generation")

	var am: AudioManager = AudioManager.new()
	root.add_child(am)
	ClientSettings.set_value("musicOff", 0, false)
	ClientSettings.set_value("musicLoudness", 0.8, false)
	am.configure(assets_dir, {}, [
		"audio/music/track_0.wav",
		"audio/music/track_1.wav",
		"audio/music/track_2.wav",
		"audio/music/track_3.wav",
		"audio/music/track_4.wav",
	])
	# configure() auto-starts track_0 via sync_from_settings -> disk_load_count == 1
	var loads_after_start: int = am.bgm_disk_load_count
	_assert_true(loads_after_start == 1, "Item 2: initial BGM should load from disk once, got %d" % loads_after_start)
	_assert_true(am.play_bgm("audio/music/track_1.wav", 0.0), "Item 2: play track_1")
	_assert_true(am.bgm_disk_load_count == 2, "Item 2: track_1 should load from disk")
	_assert_true(am.play_bgm("audio/music/track_0.wav", 0.0), "Item 2: replay cached track_0")
	_assert_true(am.bgm_disk_load_count == 2, "Item 2: cached track_0 must not hit disk again")
	_assert_true(am.play_bgm("audio/music/track_2.wav", 0.0), "Item 2: play track_2")
	_assert_true(am.play_bgm("audio/music/track_3.wav", 0.0), "Item 2: play track_3")
	_assert_true(am.get_bgm_cache_size() == 4, "Item 2: BGM cache must hold 4 tracks")
	# Now track_1 is LRU (order: track_1, track_0, track_2, track_3). Playing track_4 evicts track_1.
	_assert_true(am.play_bgm("audio/music/track_4.wav", 0.0), "Item 2: play track_4")
	_assert_true(am.get_bgm_cache_size() == 4, "Item 2: BGM cache must cap at MAX_BGM_STREAM_CACHE=4")
	var loads_before_evicted: int = am.bgm_disk_load_count
	_assert_true(am.play_bgm("audio/music/track_1.wav", 0.0), "Item 2: replay evicted track_1")
	_assert_true(am.bgm_disk_load_count == loads_before_evicted + 1, "Item 2: evicted track_1 must reload from disk")
	am.queue_free()


func _test_item_3_skip_use_dummy(loader: AssetBundleLoader) -> void:
	var results: Array[int] = loader.search_objects("Apple", 50)
	_assert_true(results.has(301), "Item 3: base Apple (301) must be in search index")
	_assert_true(results.has(402), "Item 3: non-use-dummy variant (402) must be in search index")
	_assert_true(not results.has(401), "Item 3: is_use_dummy variant (401) must be excluded from search index")
	_assert_true(not results.has(403), "Item 3: dummy_kind=use variant (403) must be excluded from search index")


func _test_item_4_sync_carried_pose_flips(loader: AssetBundleLoader) -> void:
	var carrier: EntityView = EntityView.new()
	var baby: EntityView = EntityView.new()
	root.add_child(carrier)
	root.add_child(baby)
	carrier.update_from_delta({"entity_id": 1, "object_id": 100, "age": 25.0, "facing": -1}, loader)
	baby.update_from_delta({
		"entity_id": 2,
		"object_id": 100,
		"age": 1.0,
		"facing": 1,
		"carried_by_entity_id": 1,
		"held_object_id": 301,
		"clothing_ids": [0, 0, 0, 201, 0, 0],
	}, loader)
	baby.sync_carried_pose(carrier)
	_assert_true(baby.body_view.scale.x < 0.0, "Item 4: carried baby body_view must flip with carrier")
	_assert_true(baby.held_view.get_global_transform().x.x < 0.0, "Item 4: carried baby held_view must flip with carrier")
	var shoe_view: LayeredObjectView = baby.clothing_views["s"]
	_assert_true(shoe_view.visible and shoe_view.get_global_transform().x.x < 0.0, "Item 4: carried baby visible clothing_views must flip with carrier")

	carrier.update_from_delta({"entity_id": 1, "object_id": 100, "age": 25.0, "facing": 1}, loader)
	baby.sync_carried_pose(carrier)
	_assert_true(baby.held_view.get_global_transform().x.x > 0.0, "Item 4: carried baby held_view must unflip when carrier faces right")
	_assert_true(shoe_view.get_global_transform().x.x > 0.0, "Item 4: carried baby clothing_views must unflip when carrier faces right")
	carrier.queue_free()
	baby.queue_free()


func _test_item_5_no_flip(loader: AssetBundleLoader) -> void:
	# Object-level tags.no_flip
	var sign_view: LayeredObjectView = LayeredObjectView.new()
	root.add_child(sign_view)
	sign_view.set_facing_flipped(true)
	sign_view.set_object(102, loader)
	_assert_true(sign_view.scale.x > 0.0, "Item 5: tags.no_flip object must stay unflipped even when set_facing_flipped(true) precedes set_object")
	sign_view.set_facing_flipped(true)
	_assert_true(sign_view.scale.x > 0.0, "Item 5: tags.no_flip object must refuse set_facing_flipped(true)")

	# Layer-level smeta.no_flip
	var mixed_view: LayeredObjectView = LayeredObjectView.new()
	root.add_child(mixed_view)
	mixed_view.set_object(103, loader)
	mixed_view.set_facing_flipped(true)
	_assert_true(mixed_view.scale.x < 0.0, "Item 5: normal parent object must flip horizontally")
	var sp_no_flip: Sprite2D = mixed_view.get_layer_sprite_by_source_index(0)
	var sp_normal: Sprite2D = mixed_view.get_layer_sprite_by_source_index(1)
	_assert_true(sp_no_flip != null and sp_no_flip.scale.x < 0.0, "Item 5: smeta.no_flip child layer must counter-flip when parent is flipped")
	_assert_true(sp_normal != null and sp_normal.scale.x > 0.0, "Item 5: normal child layer must stay positive scale.x")
	mixed_view.reset_to_rest_poses()
	_assert_true(sp_no_flip.scale.x < 0.0, "Item 5: reset_to_rest_poses must preserve smeta.no_flip counter-flip")
	mixed_view.set_facing_flipped(false)
	_assert_true(sp_no_flip.scale.x > 0.0, "Item 5: unflipping parent must restore smeta.no_flip child scale.x > 0")
	sign_view.queue_free()
	mixed_view.queue_free()


func _test_item_6_age_emote_fever(loader: AssetBundleLoader) -> void:
	var ev: EntityView = EntityView.new()
	root.add_child(ev)
	# Age scale curve 0 -> 14
	ev.update_from_delta({"entity_id": 10, "object_id": 100, "age": 0.0, "name": "Baby"}, loader)
	_assert_near(ev.body_view.scale.y, 0.55, 0.01, "Item 6: newborn (age 0) body scale must be ~0.55x")
	var baby_label_y: float = ev._name_label.position.y
	ev.update_from_delta({"entity_id": 10, "object_id": 100, "age": 7.0, "name": "Child"}, loader)
	_assert_true(ev.body_view.scale.y > 0.70 and ev.body_view.scale.y < 0.85, "Item 6: age 7 body scale must be mid-curve")
	ev.update_from_delta({"entity_id": 10, "object_id": 100, "age": 14.0, "name": "Adult"}, loader)
	_assert_near(ev.body_view.scale.y, 1.0, 0.001, "Item 6: age 14 body scale must reach 1.0x")
	var adult_label_y: float = ev._name_label.position.y
	_assert_true(baby_label_y > adult_label_y, "Item 6: baby name label must sit lower than adult name label (less negative Y)")

	# Separate emote label from chat bubble
	ev.show_chat_bubble("Hello everyone", false, 4.0)
	ev.update_from_delta({"entity_id": 10, "object_id": 100, "age": 14.0, "emote": "happy"}, loader)
	_assert_true(ev.is_chat_bubble_visible(), "Item 6: chat bubble must remain visible when emote triggers")
	_assert_true(ev.is_emote_visible(), "Item 6: separate emote label must be visible")
	_assert_true(ev._bubble_label.text == "Hello everyone", "Item 6: emote must not overwrite chat bubble text")
	_assert_true(ev._emote_label.text != "", "Item 6: emote label must display emote text")
	ev.step_animation(1.6, loader, null, true)
	_assert_true(ev.is_emote_visible(), "Item 6: emote must persist while server emote is active")
	ev.update_from_delta({"entity_id": 10, "object_id": 100, "age": 14.0, "emote": ""}, loader)
	_assert_true(not ev.is_emote_visible(), "Item 6: emote must hide immediately when server clears emote")
	_assert_true(ev.is_chat_bubble_visible(), "Item 6: chat bubble must still remain visible after emote expires")

	# Fever visual indicator
	ev.update_from_delta({"entity_id": 10, "object_id": 100, "age": 14.0, "fever": true, "bleeding": false}, loader)
	_assert_true(ev.is_fever_active(), "Item 6: is_fever_active() must be true when fever=true")
	_assert_true(ev.body_view.modulate.r >= 0.99 and ev.body_view.modulate.g < 0.85 and ev.body_view.modulate.b < 0.85, "Item 6: fever must apply subtle reddish tint")
	ev.update_from_delta({"entity_id": 10, "object_id": 100, "age": 14.0, "fever": false, "bleeding": false}, loader)
	_assert_true(not ev.is_fever_active() and ev.body_view.modulate == Color.WHITE, "Item 6: clearing fever must restore Color.WHITE")
	ev.queue_free()


func _initialize() -> void:
	var assets_dir: String = Helper.make_test_assets_dir("r2_p1")
	var loader: AssetBundleLoader = Helper.build_catalog_and_load(assets_dir, _failures)

	_test_item_1_atlas_scale(loader)
	_test_item_2_music_and_bgm_lru(assets_dir, loader)
	_test_item_3_skip_use_dummy(loader)
	_test_item_4_sync_carried_pose_flips(loader)
	_test_item_5_no_flip(loader)
	_test_item_6_age_emote_fever(loader)

	LayeredObjectView.clear_shared_materials()
	if _failures.is_empty():
		print("R2_RENDER_AUDIO_FIXES_OK")
		quit(0)
	else:
		print("R2_RENDER_AUDIO_FIXES_FAILED: %d failure(s)" % _failures.size())
		quit(1)
