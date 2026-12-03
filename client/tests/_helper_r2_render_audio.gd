extends RefCounted
## Shared fixture builders for Round 2 render & audio fixes test suites.


static func make_png_bytes(w: int, h: int, col: Color) -> PackedByteArray:
	var img: Image = Image.create(w, h, false, Image.FORMAT_RGBA8)
	img.fill(col)
	return img.save_png_to_buffer()


static func write_bytes(path: String, data: PackedByteArray) -> void:
	var f: FileAccess = FileAccess.open(path, FileAccess.WRITE)
	if f != null:
		f.store_buffer(data)
		f.close()


static func make_minimal_wav(sample_rate: int = 8000, frames: int = 64) -> PackedByteArray:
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


static func make_test_assets_dir(tag: String = "r2") -> String:
	var base: String = "user://%s_render_audio_test_%d" % [tag, Time.get_ticks_usec()]
	var _d1: Error = DirAccess.make_dir_recursive_absolute(base.path_join("sprites"))
	var _d2: Error = DirAccess.make_dir_recursive_absolute(base.path_join("audio/music"))
	var _d3: Error = DirAccess.make_dir_recursive_absolute(base.path_join("ground"))
	write_bytes(base.path_join("sprites/atlas_0.png"), make_png_bytes(128, 128, Color(0.8, 0.7, 0.6, 1.0)))
	write_bytes(base.path_join("sprites/hd_sprite.png"), make_png_bytes(64, 64, Color(0.3, 0.6, 0.9, 1.0)))
	write_bytes(base.path_join("ground/g0.png"), make_png_bytes(256, 256, Color(0.2, 0.7, 0.2, 1.0)))
	var wav: PackedByteArray = make_minimal_wav()
	for i: int in range(5):
		write_bytes(base.path_join("audio/music/track_%d.wav" % i), wav)
	return base


static func build_catalog_and_load(assets_dir: String, failures: Array[String]) -> AssetBundleLoader:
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
	if not enc.ok:
		failures.append("Catalog msgpack encode must succeed")
		push_error("FAIL: Catalog msgpack encode must succeed")
	write_bytes(cat_path, enc.bytes)
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var res: Dictionary = loader.load_catalog(cat_path, assets_dir)
	if not bool(res.get("ok", false)):
		var msg: String = "Catalog load must succeed: %s" % str(res)
		failures.append(msg)
		push_error("FAIL: " + msg)
	return loader


static func build_anim_loader(assets_dir: String, failures: Array[String]) -> AnimationBundleLoader:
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
	if not aenc.ok:
		failures.append("Anim msgpack encode must succeed")
		push_error("FAIL: Anim msgpack encode must succeed")
	write_bytes(anim_path, aenc.bytes)
	var al: AnimationBundleLoader = AnimationBundleLoader.new()
	var res: Dictionary = al.load_animations(anim_path)
	if not bool(res.get("ok", false)):
		failures.append("Anim bundle load must succeed")
		push_error("FAIL: Anim bundle load must succeed")
	return al
