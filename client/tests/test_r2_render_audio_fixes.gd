extends SceneTree
## Round 2 render & audio fixes verification suite (12 items).
## Run: godot --headless --path client -s res://tests/test_r2_render_audio_fixes.gd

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


func _make_png_bytes(w: int, h: int, col: Color) -> PackedByteArray:
	var img: Image = Image.create(w, h, false, Image.FORMAT_RGBA8)
	img.fill(col)
	return img.save_png_to_buffer()


func _write_bytes(path: String, data: PackedByteArray) -> void:
	var f: FileAccess = FileAccess.open(path, FileAccess.WRITE)
	if f != null:
		f.store_buffer(data)
		f.close()


func _make_minimal_wav(sample_rate: int = 8000, frames: int = 64) -> PackedByteArray:
	var data_size: int = frames * 2
	var buf: PackedByteArray = PackedByteArray()
	var _r: int = buf.resize(44 + data_size)
	var riff: PackedByteArray = "RIFF".to_ascii_buffer()
	var wave: PackedByteArray = "WAVE".to_ascii_buffer()
	var fmt: PackedByteArray = "fmt ".to_ascii_buffer()
	var dat: PackedByteArray = "data".to_ascii_buffer()
	for i: int in range(4):
		buf[i] = riff[i]
		buf[8 + i] = wave[i]
		buf[12 + i] = fmt[i]
		buf[36 + i] = dat[i]
	buf.encode_u32(4, 36 + data_size)
	buf.encode_u32(16, 16)
	buf.encode_u16(20, 1)
	buf.encode_u16(22, 1)
	buf.encode_u32(24, sample_rate)
	buf.encode_u32(28, sample_rate * 2)
	buf.encode_u16(32, 2)
	buf.encode_u16(34, 16)
	buf.encode_u32(40, data_size)
	return buf


func _make_test_assets_dir() -> String:
	var base: String = "user://r2_render_audio_test_%d" % Time.get_ticks_usec()
	var _d1: Error = DirAccess.make_dir_recursive_absolute(base.path_join("sprites"))
	var _d2: Error = DirAccess.make_dir_recursive_absolute(base.path_join("audio/music"))
	var _d3: Error = DirAccess.make_dir_recursive_absolute(base.path_join("ground"))
	_write_bytes(base.path_join("sprites/atlas_0.png"), _make_png_bytes(128, 128, Color(0.8, 0.7, 0.6, 1.0)))
	_write_bytes(base.path_join("sprites/hd_sprite.png"), _make_png_bytes(64, 64, Color(0.3, 0.6, 0.9, 1.0)))
	_write_bytes(base.path_join("ground/g0.png"), _make_png_bytes(256, 256, Color(0.2, 0.7, 0.2, 1.0)))
	var wav: PackedByteArray = _make_minimal_wav()
	for i: int in range(5):
		_write_bytes(base.path_join("audio/music/track_%d.wav" % i), wav)
	return base


func _build_catalog_and_load(assets_dir: String) -> AssetBundleLoader:
	var cat: Dictionary = {
		"schema_version": GeneratedProtocol.ASSET_SCHEMA_VERSION,
		"data_version": 2026,
		"atlas_pages": ["sprites/atlas_0.png"],
		"atlas_entries": {
			10: {"atlas_index": 0, "x": 0, "y": 0, "width": 64, "height": 64, "scale": 2.0},
			11: {"atlas_index": 0, "x": 64, "y": 0, "width": 32, "height": 32, "scale": 0.0},
			12: {"atlas_index": 0, "x": 0, "y": 64, "width": 32, "height": 32, "scale": 1.0},
			13: {"atlas_index": 0, "x": 32, "y": 64, "width": 32, "height": 32, "scale": 1.0},
		},
		"sprites": {
			10: {"path": "sprites/hd_sprite.png", "center_anchor_x": 6.0, "center_anchor_y": -4.0, "hd_scale": 1.5},
			11: {"path": "sprites/hd_sprite.png", "center_anchor_x": 4.0, "center_anchor_y": 2.0, "hd_scale": 2.0},
			12: {"path": "sprites/hd_sprite.png", "center_anchor_x": 0.0, "center_anchor_y": 0.0, "no_flip": true, "tag": "head"},
			13: {"path": "sprites/hd_sprite.png", "center_anchor_x": 0.0, "center_anchor_y": 0.0, "no_flip": false, "tag": "body"},
			14: {"path": "sprites/hd_sprite.png", "center_anchor_x": 0.0, "center_anchor_y": 0.0, "hd_scale": -2.0},
		},
		"ground_textures": {
			0: "ground/g0.png",
		},
		"music": {
			"z_theme": "audio/music/track_2.wav",
			"a_theme": "audio/music/track_0.wav",
			"b_theme": "audio/music/track_1.wav",
		},
		"base_objects": {
			100: {
				"id": 100,
				"base_name": "Adult Person",
				"head_indices": [0],
				"body_indices": [1],
				"front_foot_indices": [1],
				"back_foot_indices": [1],
				"layers": [
					{"sprite_id": 12, "x": 0.0, "y": 40.0, "parent": -1},
					{"sprite_id": 13, "x": 0.0, "y": 10.0, "parent": -1},
				],
			},
			101: {
				"id": 101,
				"base_name": "HD Atlas Object",
				"layers": [
					{"sprite_id": 10, "x": 0.0, "y": 0.0, "parent": -1},
					{"sprite_id": 11, "x": 10.0, "y": 0.0, "parent": -1},
				],
			},
			102: {
				"id": 102,
				"base_name": "NoFlip Sign",
				"tags": {"no_flip": true},
				"layers": [
					{"sprite_id": 13, "x": 0.0, "y": 0.0, "parent": -1},
				],
			},
			103: {
				"id": 103,
				"base_name": "Mixed Flip Object",
				"layers": [
					{"sprite_id": 12, "x": 0.0, "y": 0.0, "parent": -1},
					{"sprite_id": 13, "x": 0.0, "y": 0.0, "parent": -1},
				],
			},
			201: {
				"id": 201,
				"base_name": "Shoe",
				"clothing": "s",
				"layers": [
					{"sprite_id": 13, "x": 0.0, "y": 0.0, "parent": -1},
				],
			},
			301: {
				"id": 301,
				"base_name": "Apple",
				"layers": [
					{"sprite_id": 13, "x": 0.0, "y": 0.0, "parent": -1},
				],
			},
			310: {
				"id": 310,
				"base_name": "Basket",
				"slots": [
					{"x": -20.0, "y": 0.0, "parent_layer": -1},
					{"x": 20.0, "y": 0.0, "parent_layer": -1},
				],
				"layers": [
					{"sprite_id": 13, "x": 0.0, "y": 0.0, "parent": -1},
				],
			},
			320: {
				"id": 320,
				"base_name": "Cart",
				"slots": [
					{"x": -40.0, "y": 10.0, "parent_layer": -1},
					{"x": 40.0, "y": 10.0, "parent_layer": -1},
				],
				"layers": [
					{"sprite_id": 13, "x": 0.0, "y": 0.0, "parent": -1},
				],
			},
			330: {
				"id": 330,
				"base_name": "MultiLayer Pool Object",
				"layers": [
					{"sprite_id": 13, "x": 0.0, "y": 0.0, "parent": -1},
					{"sprite_id": 13, "x": 1.0, "y": 0.0, "parent": -1},
					{"sprite_id": 13, "x": 2.0, "y": 0.0, "parent": -1},
					{"sprite_id": 13, "x": 3.0, "y": 0.0, "parent": -1},
					{"sprite_id": 13, "x": 4.0, "y": 0.0, "parent": -1},
					{"sprite_id": 13, "x": 5.0, "y": 0.0, "parent": -1},
				],
			},
		},
		"dummy_overrides": {
			401: {"parent_id": 301, "base_name": "Apple#use1", "is_use_dummy": true, "is_variable_hidden": false},
			402: {"parent_id": 301, "base_name": "Visible Apple Variant", "is_use_dummy": false, "is_variable_hidden": false},
			403: {"parent_id": 301, "base_name": "Apple#use2", "dummy_kind": "use", "is_variable_hidden": false},
		},
		"sounds": {},
		"i18n": {"objects_chinese": {}},
		"transitions": [],
	}
	var cat_path: String = assets_dir.path_join("client_catalog.msgpack")
	var enc: MsgPack.EncodeResult = MsgPack.encode(cat)
	_assert_true(enc.ok, "Catalog msgpack encode must succeed")
	_write_bytes(cat_path, enc.bytes)
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var res: Dictionary = loader.load_catalog(cat_path, assets_dir)
	_assert_true(bool(res.get("ok", false)), "Catalog load must succeed: %s" % str(res))
	return loader


func _build_anim_loader(assets_dir: String) -> AnimationBundleLoader:
	var track_zero: Array = []
	var _r: int = track_zero.resize(23)
	for i: int in range(23):
		track_zero[i] = 0.0
	track_zero[20] = 1.0
	track_zero[21] = 1.0
	var track_move: Array = track_zero.duplicate()
	track_move[0] = 16.0
	var anim_bundle: Dictionary = {
		"schema_version": AnimationBundleLoader.EXPECTED_SCHEMA_VERSION,
		"track_schema_version": AnimationBundleLoader.EXPECTED_TRACK_SCHEMA_VERSION,
		"track_field_order": Array(AnimationBundleLoader.EXPECTED_TRACK_FIELD_ORDER),
		"animations": [
			{
				"object_id": 100,
				"anim_type": 0,
				"sprite_tracks": [track_move, track_zero],
			},
		],
	}
	var anim_path: String = assets_dir.path_join("client_animations.msgpack")
	var aenc: MsgPack.EncodeResult = MsgPack.encode(anim_bundle)
	_assert_true(aenc.ok, "Anim msgpack encode must succeed")
	_write_bytes(anim_path, aenc.bytes)
	var al: AnimationBundleLoader = AnimationBundleLoader.new()
	var res: Dictionary = al.load_animations(anim_path)
	_assert_true(bool(res.get("ok", false)), "Anim bundle load must succeed")
	return al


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
	_assert_true(baby.held_view.scale.x < 0.0, "Item 4: carried baby held_view must flip with carrier")
	var shoe_view: LayeredObjectView = baby.clothing_views["s"]
	_assert_true(shoe_view.visible and shoe_view.scale.x < 0.0, "Item 4: carried baby visible clothing_views must flip with carrier")

	carrier.update_from_delta({"entity_id": 1, "object_id": 100, "age": 25.0, "facing": 1}, loader)
	baby.sync_carried_pose(carrier)
	_assert_true(baby.held_view.scale.x > 0.0, "Item 4: carried baby held_view must unflip when carrier faces right")
	_assert_true(shoe_view.scale.x > 0.0, "Item 4: carried baby clothing_views must unflip when carrier faces right")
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
	_assert_true(ev._emote_label.text == "[happy]", "Item 6: emote label must display emote text")
	ev.step_animation(1.6, loader, null, true)
	_assert_true(not ev.is_emote_visible(), "Item 6: emote label must hide after duration")
	_assert_true(ev.is_chat_bubble_visible(), "Item 6: chat bubble must still remain visible after emote expires")

	# Fever visual indicator
	ev.update_from_delta({"entity_id": 10, "object_id": 100, "age": 14.0, "fever": true, "bleeding": false}, loader)
	_assert_true(ev.is_fever_active(), "Item 6: is_fever_active() must be true when fever=true")
	_assert_true(ev.body_view.modulate.r >= 0.99 and ev.body_view.modulate.g < 0.85 and ev.body_view.modulate.b < 0.85, "Item 6: fever must apply subtle reddish tint")
	ev.update_from_delta({"entity_id": 10, "object_id": 100, "age": 14.0, "fever": false, "bleeding": false}, loader)
	_assert_true(not ev.is_fever_active() and ev.body_view.modulate == Color.WHITE, "Item 6: clearing fever must restore Color.WHITE")
	ev.queue_free()


func _test_item_7_containers_and_nested(loader: AssetBundleLoader) -> void:
	# Tile container with empty slot 0 + nested 2nd-level container
	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	root.add_child(wv)
	wv.apply_chunk_delta({
		"chunk_x": 0,
		"chunk_y": 0,
		"tiles": [{
			"x": 2,
			"y": 3,
			"object_id": 320,
			"contained_ids": [0, 310],
			"contained_sub_ids": [[], [0, 301]],
		}],
	})
	var cart_view: LayeredObjectView = wv._tile_nodes.get(Vector2i(2, 3), null)
	_assert_true(cart_view != null, "Item 7: cart tile view must exist")
	if cart_view != null:
		_assert_true(cart_view.get_slot_count() == 1, "Item 7: cart with [0, 310] must render 1 non-empty slot")
		var basket_view: LayeredObjectView = cart_view.get_slot_view(0) as LayeredObjectView
		_assert_true(basket_view != null, "Item 7: basket slot view must exist")
		if basket_view != null:
			# Cart slot 1 is at x=+40 * LAYER_SCALE (slot 0 is at x=-40 * LAYER_SCALE)
			_assert_near(basket_view.position.x, 40.0 * LayeredObjectView.LAYER_SCALE, 0.5, "Item 7: empty slot 0 must preserve slot 1 alignment")
			_assert_true(basket_view.get_slot_count() == 1, "Item 7: basket inside cart must render 2nd-level contained item")
			var apple_view: LayeredObjectView = basket_view.get_slot_view(0) as LayeredObjectView
			_assert_true(apple_view != null, "Item 7: 2nd-level apple view must exist")
			if apple_view != null:
				# Basket slot 1 is at x=+20 * LAYER_SCALE
				_assert_near(apple_view.position.x, 20.0 * LayeredObjectView.LAYER_SCALE, 0.5, "Item 7: 2nd-level empty slot 0 must preserve slot 1 alignment")

	# Held container on EntityView with empty slot 0 + nested sub_ids
	var ev: EntityView = EntityView.new()
	root.add_child(ev)
	ev.update_from_delta({
		"entity_id": 5,
		"object_id": 100,
		"age": 20.0,
		"held_object_id": 320,
		"held_contained_ids": [0, 310],
		"held_contained_sub_ids": [[], [301]],
	}, loader)
	var held_basket: LayeredObjectView = ev.held_view.get_slot_view(0) as LayeredObjectView
	_assert_true(held_basket != null, "Item 7: held container slot view must exist")
	if held_basket != null:
		_assert_near(held_basket.position.x, 40.0 * LayeredObjectView.LAYER_SCALE, 0.5, "Item 7: held container must preserve empty slot 0 alignment")
		_assert_true(held_basket.get_slot_count() == 1, "Item 7: held container must render 2nd-level held_contained_sub_ids")
	ev.queue_free()
	wv.queue_free()


func _test_item_8_hover_overlay() -> void:
	var wv: WorldView = WorldView.new()
	root.add_child(wv)
	wv._ensure_layers()
	var overlay: Node2D = wv.get_node_or_null("HoverOverlay") as Node2D
	_assert_true(overlay != null, "Item 8: WorldView must create HoverOverlay child Node2D")
	if overlay != null:
		_assert_true(overlay.z_index == -5, "Item 8: HoverOverlay z_index must be -5")
	_assert_true(not wv.has_method("_draw"), "Item 8: hover drawing must not live in Y-sorted WorldView._draw()")
	wv.queue_free()


func _test_item_9_ground_textures_and_clamp(assets_dir: String) -> void:
	var unloaded_loader: AssetBundleLoader = AssetBundleLoader.new()
	var gr: GroundRenderer = GroundRenderer.new()
	var holder: Node2D = Node2D.new()
	root.add_child(holder)
	gr.configure(holder)

	var oob_grid: PackedByteArray = PackedByteArray()
	var _r: int = oob_grid.resize(1024)
	oob_grid.fill(99)
	gr.update_chunk(Vector2i(0, 0), oob_grid, [], unloaded_loader)
	_assert_true(gr.get_chunk_biome_at(Vector2i(0, 0), 0, 0) == GroundRenderer.BIOME_COUNT - 1, "Item 9: PackedByteArray biome IDs must be clamped to BIOME_COUNT-1")
	var fb_tex: Texture2D = gr._ground_textures[0]

	# Now load real catalog on the SAME loader instance
	var cat_path: String = assets_dir.path_join("client_catalog.msgpack")
	var res: Dictionary = unloaded_loader.load_catalog(cat_path, assets_dir)
	_assert_true(bool(res.get("ok", false)), "Item 9: late catalog load must succeed")
	var arr_oob: Array = []
	var _r2: int = arr_oob.resize(1024)
	for i: int in range(1024):
		arr_oob[i] = 250
	gr.update_chunk(Vector2i(1, 0), arr_oob, [], unloaded_loader)
	_assert_true(gr.get_chunk_biome_at(Vector2i(1, 0), 0, 0) == GroundRenderer.BIOME_COUNT - 1, "Item 9: Array biome IDs must be clamped to BIOME_COUNT-1")
	var real_tex: Texture2D = gr._ground_textures[0]
	_assert_true(real_tex != fb_tex and real_tex.get_size().x == 256.0, "Item 9: GroundRenderer must reload real ground textures once loader.loaded & catalog_generation advance")

	gr.clear()
	holder.queue_free()


func _test_item_10_memory_and_leak_fixes(loader: AssetBundleLoader) -> void:
	# LayeredObjectView._trim_layer_pool(0) keeps at most 1
	var lv: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv)
	lv.set_object(330, loader)
	_assert_true(lv._layer_pool.size() == 6, "Item 10: setup 6 pooled layer sprites")
	lv.set_object(0, null)
	_assert_true(lv._layer_pool.size() <= 1, "Item 10: _trim_layer_pool(0) must cap idle pool at 1, got %d" % lv._layer_pool.size())
	lv.queue_free()

	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	root.add_child(wv)
	# Put a far tile & floor via apply_tile_delta (not in _hydrated_chunks or _loaded_chunk_biomes)
	wv.apply_tile_delta({"x": 320, "y": 0, "object_id": 301, "floor_id": 301}, true)
	var far_ck: Vector2i = ChunkHydrationQueue.tile_to_chunk(Vector2i(320, 0), WorldView.CHUNK_SIZE)
	_assert_true(wv._chunk_tile_coords.has(far_ck) and wv._chunk_floor_coords.has(far_ck), "Item 10: far tile/floor must register in chunk maps")
	wv._cull_far_chunks(Vector2i(0, 0))
	_assert_true(not wv._chunk_tile_coords.has(far_ck), "Item 10: _cull_far_chunks must cull chunks only in _chunk_tile_coords")
	_assert_true(not wv._chunk_floor_coords.has(far_ck), "Item 10: _cull_far_chunks must cull chunks only in _chunk_floor_coords")
	_assert_true(wv._pending_recycle_views.size() == 2, "Item 10: culled tile & floor views must be queued for recycle")
	for rv: LayeredObjectView in wv._pending_recycle_views:
		_assert_true(rv.get_parent() == null, "Item 10: views pushed to _pending_recycle_views must be detached from parent")

	# _detach_moving_source cleans _tiles[from_coord]
	wv.apply_tile_delta({"x": 4, "y": 4, "object_id": 301}, true)
	_assert_true(not wv.get_tile_data(Vector2i(4, 4)).is_empty(), "Item 10: source tile exists before move")
	wv.apply_tile_delta({"x": 5, "y": 4, "from_x": 4, "from_y": 4, "object_id": 301, "move_duration_ms": 200}, true)
	_assert_true(wv.get_tile_data(Vector2i(4, 4)).is_empty(), "Item 10: _detach_moving_source must erase _tiles[from_coord]")

	wv.clear_world()
	wv.queue_free()


func _test_item_11_perf_halo_batch_and_entity_cull(loader: AssetBundleLoader, anim_loader: AnimationBundleLoader) -> void:
	# Batched Halo uploads + neighbor refresh on unload
	var gr: GroundRenderer = GroundRenderer.new()
	var holder: Node2D = Node2D.new()
	root.add_child(holder)
	gr.configure(holder)
	var b1: PackedByteArray = PackedByteArray()
	var _r1: int = b1.resize(1024)
	b1.fill(1)
	var b4: PackedByteArray = PackedByteArray()
	var _r4: int = b4.resize(1024)
	b4.fill(4)
	for cy: int in range(-1, 2):
		for cx: int in range(-1, 2):
			var g: PackedByteArray = b4 if (cx == 1 and cy == 0) else b1
			gr.update_chunk(Vector2i(cx, cy), g, [], loader)
	_assert_true(gr.halo_upload_count == 0, "Item 11: batching must defer halo GPU uploads until flush")
	var flushed: int = gr.flush_dirty_halos(loader)
	_assert_true(flushed == 9 and gr.halo_upload_count == 9, "Item 11: 9 chunks in 1 batch must upload exactly 9 times, got %d" % gr.halo_upload_count)
	_assert_true(gr.get_halo_biome_at(Vector2i(0, 0), 33, 5) == 4, "Item 11: right halo of (0,0) must reflect neighbor (1,0) biome 4")

	# Unload (1,0) -> (0,0)'s halo must revert to own biome 1
	gr.remove_chunk(Vector2i(1, 0))
	var flushed_unload: int = gr.flush_dirty_halos(loader)
	_assert_true(flushed_unload >= 1, "Item 11: unloading chunk must mark surviving neighbors dirty")
	_assert_true(gr.get_halo_biome_at(Vector2i(0, 0), 33, 5) == 1, "Item 11: surviving neighbor (0,0) halo must revert to own biome 1 after (1,0) unloads")
	gr.clear()
	holder.queue_free()

	# Remote entity skeletal animation distance culling in WorldView._process
	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	wv.anim_loader = anim_loader
	wv.local_entity_id = 1
	root.add_child(wv)
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 1, "object_id": 100, "x": 0.0, "y": 0.0, "age": 20.0},
			{"entity_id": 2, "object_id": 100, "x": 2.0, "y": 0.0, "age": 20.0},
			{"entity_id": 3, "object_id": 100, "x": 60.0, "y": 0.0, "age": 20.0},
		],
	})
	var near_ev: EntityView = wv._entity_nodes[2]
	var far_ev: EntityView = wv._entity_nodes[3]
	wv._process(0.1)
	_assert_true(near_ev._anim_time > 0.05, "Item 11: nearby remote entity must step skeletal animation")
	_assert_near(far_ev._anim_time, 0.0, 0.0001, "Item 11: far remote entity beyond ANIM_VISIBLE_RADIUS_TILES must skip skeletal animation")
	wv.queue_free()


func _test_item_12_fixed_6_slot_clothing(loader: AssetBundleLoader) -> void:
	var ev: EntityView = EntityView.new()
	root.add_child(ev)
	# Fixed 6-slot: index 4 == "s2" (back foot shoe only)
	ev.update_from_delta({
		"entity_id": 20,
		"object_id": 100,
		"age": 25.0,
		"clothing_ids": [0, 0, 0, 0, 201, 0],
	}, loader)
	var front_shoe: LayeredObjectView = ev.clothing_views["s"]
	var back_shoe: LayeredObjectView = ev.clothing_views["s2"]
	_assert_true(not front_shoe.visible, "Item 12: 6-slot [0,0,0,0,201,0] must NOT equip front shoe slot s")
	_assert_true(back_shoe.visible and back_shoe.object_id == 201, "Item 12: 6-slot [0,0,0,0,201,0] must equip back shoe slot s2")

	# Legacy non-6-length array fallback: [201] -> equips front shoe "s"
	ev.update_from_delta({
		"entity_id": 20,
		"object_id": 100,
		"age": 25.0,
		"clothing_ids": [201],
	}, loader)
	_assert_true(front_shoe.visible and front_shoe.object_id == 201, "Item 12: legacy non-6-length [201] must still map to front shoe slot s")
	_assert_true(not back_shoe.visible, "Item 12: legacy non-6-length [201] must clear back shoe slot s2")
	ev.queue_free()


func _initialize() -> void:
	var assets_dir: String = _make_test_assets_dir()
	var loader: AssetBundleLoader = _build_catalog_and_load(assets_dir)
	var anim_loader: AnimationBundleLoader = _build_anim_loader(assets_dir)

	_test_item_1_atlas_scale(loader)
	_test_item_2_music_and_bgm_lru(assets_dir, loader)
	_test_item_3_skip_use_dummy(loader)
	_test_item_4_sync_carried_pose_flips(loader)
	_test_item_5_no_flip(loader)
	_test_item_6_age_emote_fever(loader)
	_test_item_7_containers_and_nested(loader)
	_test_item_8_hover_overlay()
	_test_item_9_ground_textures_and_clamp(assets_dir)
	_test_item_10_memory_and_leak_fixes(loader)
	_test_item_11_perf_halo_batch_and_entity_cull(loader, anim_loader)
	_test_item_12_fixed_6_slot_clothing(loader)

	LayeredObjectView.clear_shared_materials()
	if _failures.is_empty():
		print("R2_RENDER_AUDIO_FIXES_OK")
		quit(0)
	else:
		print("R2_RENDER_AUDIO_FIXES_FAILED: %d failure(s)" % _failures.size())
		quit(1)
