extends RefCounted
## Shared mock loader and fixture builders for Module E render & audio audit tests.

const AssetLoaderScript: GDScript = preload("res://scripts/assets/asset_bundle_loader.gd")
const AnimLoaderScript: GDScript = preload("res://scripts/assets/animation_bundle_loader.gd")


static func make_dummy_texture(color: Color = Color(1.0, 1.0, 1.0, 1.0)) -> ImageTexture:
	var img: Image = Image.create(8, 8, false, Image.FORMAT_RGBA8)
	img.fill(color)
	return ImageTexture.create_from_image(img)


static func make_mock_loader() -> AssetBundleLoader:
	var loader: AssetBundleLoader = AssetLoaderScript.new()
	loader.loaded = true
	var tex: ImageTexture = make_dummy_texture()
	for sid: int in [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20]:
		loader.sprites[sid] = {"sprite_id": sid, "tag": "sp_%d" % sid}
		loader._sprite_cache[sid] = tex
	loader.sprites[1] = {"sprite_id": 1, "tag": "Body"}
	loader.sprites[2] = {"sprite_id": 2, "tag": "Head"}
	loader.sprites[3] = {"sprite_id": 3, "tag": "BackFoot"}
	loader.sprites[4] = {"sprite_id": 4, "tag": "FrontFoot"}
	loader.sprites[5] = {"sprite_id": 5, "tag": "BackHand"}
	loader.sprites[6] = {"sprite_id": 6, "tag": "FrontHand"}
	loader.sprites[7] = {"sprite_id": 7, "tag": "LegRight"}

	# 100: Person with body, head, back_foot, front_foot, back_hand, front_hand, legright, and elderly layer
	# Person has its own held_offset_x=99, held_offset_y=-99 to prove held item reads ITS OWN offset
	loader.base_objects[100] = {
		"object_id": 100,
		"name": "TestPerson",
		"held_offset_x": 99.0,
		"held_offset_y": -99.0,
		"creation_sound": "310:1.0",
		"decay_sound": "311:1.0",
		"tags": {"person": true},
		"layers": [
			{"sprite_id": 1, "x": 0.0, "y": 10.0, "parent": -1, "age_start": -1.0, "age_end": -1.0},
			{"sprite_id": 2, "x": 0.0, "y": 40.0, "parent": 0, "age_start": -1.0, "age_end": -1.0},
			{"sprite_id": 3, "x": -12.0, "y": -20.0, "parent": 0, "age_start": -1.0, "age_end": -1.0},
			{"sprite_id": 4, "x": 12.0, "y": -22.0, "parent": 0, "age_start": -1.0, "age_end": -1.0},
			{"sprite_id": 5, "x": -18.0, "y": 12.0, "parent": 0, "age_start": -1.0, "age_end": -1.0},
			{"sprite_id": 6, "x": 20.0, "y": 14.0, "parent": 0, "age_start": -1.0, "age_end": -1.0},
			{"sprite_id": 7, "x": 30.0, "y": -5.0, "parent": 0, "age_start": -1.0, "age_end": -1.0},
			{"sprite_id": 2, "x": 0.0, "y": 42.0, "parent": 0, "age_start": 40.0, "age_end": 60.0},
		],
		"slots": [],
	}

	# 200: Held item with its own held_offset_x=16, held_offset_y=8
	loader.base_objects[200] = {
		"object_id": 200,
		"name": "SharpStone",
		"held_offset_x": 16.0,
		"held_offset_y": 8.0,
		"creation_sound": "301:1.0",
		"eating_sound": "302:1.0",
		"food_value": 5,
		"tags": {},
		"layers": [
			{"sprite_id": 8, "x": 0.0, "y": 0.0, "parent": -1},
		],
		"slots": [],
	}

	# 201: Shoe clothing
	loader.base_objects[201] = {
		"object_id": 201,
		"name": "LeatherShoe",
		"tags": {"clothing": "s"},
		"layers": [
			{"sprite_id": 9, "x": 0.0, "y": 0.0, "parent": -1},
		],
		"slots": [],
	}

	# 202: Horse mount
	loader.base_objects[202] = {
		"object_id": 202,
		"name": "Horse",
		"tags": {"rideable": true},
		"layers": [
			{"sprite_id": 10, "x": 0.0, "y": 24.0, "parent": -1},
		],
		"slots": [],
	}

	# 203: Container A with behind_slots, front layer, and 2 slots (1 vertical, 1 horizontal)
	loader.base_objects[203] = {
		"object_id": 203,
		"name": "BasketA",
		"creation_sound": "301:1.0",
		"tags": {"num_slots": 2, "vert_slot_rot": 0.25},
		"layers": [
			{"sprite_id": 11, "x": 0.0, "y": 0.0, "parent": -1, "behind_slots": true},
			{"sprite_id": 12, "x": 0.0, "y": 4.0, "parent": -1, "behind_slots": false},
		],
		"slots": [
			{"x": -10.0, "y": 6.0, "vertical": true, "parent_layer": 0},
			{"x": 10.0, "y": 6.0, "vertical": false, "parent_layer": -1},
		],
	}

	# 204: Container B with different slot layout (for oid change test)
	loader.base_objects[204] = {
		"object_id": 204,
		"name": "CartB",
		"tags": {"num_slots": 2},
		"layers": [
			{"sprite_id": 13, "x": 0.0, "y": 0.0, "parent": -1, "behind_slots": true},
		],
		"slots": [
			{"x": 40.0, "y": 20.0, "vertical": false, "parent_layer": -1},
			{"x": 50.0, "y": 20.0, "vertical": false, "parent_layer": -1},
		],
	}

	# 205: Item with invis_contained layers (0=always, 1=hide when contained, 2=only when contained)
	loader.base_objects[205] = {
		"object_id": 205,
		"name": "BerryStack",
		"tags": {"vert_slot_rot": 0.25},
		"layers": [
			{"sprite_id": 14, "x": 0.0, "y": 0.0, "parent": -1, "invis_contained": 0},
			{"sprite_id": 15, "x": 0.0, "y": 2.0, "parent": -1, "invis_contained": 1},
			{"sprite_id": 16, "x": 0.0, "y": 4.0, "parent": -1, "invis_contained": 2},
		],
		"slots": [],
	}

	# 206: Archway with draw_behind_player=true and per-layer behind_player=true
	loader.base_objects[206] = {
		"object_id": 206,
		"name": "StoneArch",
		"tags": {"draw_behind_player": true},
		"layers": [
			{"sprite_id": 17, "x": 0.0, "y": 0.0, "parent": -1, "behind_player": true},
		],
		"slots": [],
	}

	# 207: Animal (Wolf) for chained move & continuous animation phase tests
	loader.base_objects[207] = {
		"object_id": 207,
		"name": "Wolf",
		"creation_sound": "303:1.0",
		"tags": {},
		"layers": [
			{"sprite_id": 18, "x": 0.0, "y": 0.0, "parent": -1},
		],
		"slots": [],
	}

	# 208: Item with only per-layer behind_player=true
	loader.base_objects[208] = {
		"object_id": 208,
		"name": "FencePost",
		"tags": {"draw_behind_player": false},
		"layers": [
			{"sprite_id": 19, "x": 0.0, "y": 0.0, "parent": -1, "behind_player": true},
			{"sprite_id": 20, "x": 0.0, "y": 8.0, "parent": -1, "behind_player": false},
		],
		"slots": [],
	}

	return loader


static func make_mock_anim_loader() -> AnimationBundleLoader:
	var al: AnimationBundleLoader = AnimLoaderScript.new()
	al.loaded = true
	var empty_track: Array = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]
	var hand_track: Array = [32.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]
	var person_tracks: Array = [
		empty_track, empty_track, empty_track, empty_track, empty_track,
		hand_track, empty_track, empty_track,
	]
	al._by_obj_type["100:2"] = [{
		"object_id": 100,
		"anim_type": 2,
		"sprite_tracks": person_tracks,
		"slot_tracks": [],
		"sounds": [
			{"sound_spec": "401:0.8", "repeat_per_sec": 2.0, "repeat_phase": 0.0, "age_start": -1.0, "age_end": -1.0, "footstep": true},
		],
	}]
	var slot_shift: Array = [20.0, 10.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]
	al._by_obj_type["203:0"] = [{
		"object_id": 203,
		"anim_type": 0,
		"sprite_tracks": [empty_track, empty_track],
		"slot_tracks": [slot_shift, empty_track],
		"sounds": [
			{"sound_spec": "402:1.0", "repeat_per_sec": 0.0, "repeat_phase": 0.1, "age_start": -1.0, "age_end": -1.0, "footstep": false},
		],
	}]
	al._by_obj_type["207:2"] = [{
		"object_id": 207,
		"anim_type": 2,
		"sprite_tracks": [hand_track],
		"slot_tracks": [],
		"sounds": [],
	}]
	al._by_obj_type["207:0"] = [{
		"object_id": 207,
		"anim_type": 0,
		"sprite_tracks": [empty_track],
		"slot_tracks": [],
		"sounds": [],
	}]
	return al


static func make_pcm_wav_bytes() -> PackedByteArray:
	var sample_rate: int = 8000
	var num_samples: int = 800
	var data_size: int = num_samples * 2
	var buf: PackedByteArray = PackedByteArray()
	buf.resize(44 + data_size)
	buf[0] = 82; buf[1] = 73; buf[2] = 70; buf[3] = 70
	buf.encode_u32(4, 36 + data_size)
	buf[8] = 87; buf[9] = 65; buf[10] = 86; buf[11] = 69
	buf[12] = 102; buf[13] = 109; buf[14] = 116; buf[15] = 32
	buf.encode_u32(16, 16)
	buf.encode_u16(20, 1)
	buf.encode_u16(22, 1)
	buf.encode_u32(24, sample_rate)
	buf.encode_u32(28, sample_rate * 2)
	buf.encode_u16(32, 2)
	buf.encode_u16(34, 16)
	buf[36] = 100; buf[37] = 97; buf[38] = 116; buf[39] = 97
	buf.encode_u32(40, data_size)
	for i: int in range(num_samples):
		var s: int = int(sin(float(i) * 0.2) * 4000.0)
		buf.encode_s16(44 + i * 2, s)
	return buf
