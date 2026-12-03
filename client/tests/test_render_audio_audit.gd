extends SceneTree

## Comprehensive headless audit test for Module E (Items 1-16).
## Run: godot --headless --path client -s tests/test_render_audio_audit.gd

const AssetLoaderScript: GDScript = preload("res://scripts/assets/asset_bundle_loader.gd")
const AnimLoaderScript: GDScript = preload("res://scripts/assets/animation_bundle_loader.gd")
const LayeredObjectViewScript: GDScript = preload("res://scripts/world/layered_object_view.gd")
const EntityViewScript: GDScript = preload("res://scripts/world/entity_view.gd")
const GroundRendererScript: GDScript = preload("res://scripts/world/ground_renderer.gd")
const WorldViewScript: GDScript = preload("res://scripts/world/world_view.gd")
const AudioManagerScript: GDScript = preload("res://scripts/audio/audio_manager.gd")

var _failures: int = 0
var _biome_signal_calls: Array = []


func _assert_true(cond: bool, msg: String) -> void:
	if not cond:
		push_error("ASSERT FAILED: " + msg)
		_failures += 1


func _assert_near(a: float, b: float, eps: float, msg: String) -> void:
	if absf(a - b) > eps:
		push_error("ASSERT NEAR FAILED: %s (got %.4f, expected %.4f)" % [msg, a, b])
		_failures += 1


func _make_dummy_texture(color: Color = Color(1.0, 1.0, 1.0, 1.0)) -> ImageTexture:
	var img: Image = Image.create(8, 8, false, Image.FORMAT_RGBA8)
	img.fill(color)
	return ImageTexture.create_from_image(img)


func _make_mock_loader() -> AssetBundleLoader:
	var loader: AssetBundleLoader = AssetLoaderScript.new()
	loader.loaded = true
	var tex: ImageTexture = _make_dummy_texture()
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


func _make_mock_anim_loader() -> AnimationBundleLoader:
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


func _make_pcm_wav_bytes() -> PackedByteArray:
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


func _on_chunk_biomes_signal(cx: int, cy: int, biomes: PackedInt32Array) -> void:
	_biome_signal_calls.append({
		"cx": cx,
		"cy": cy,
		"size": biomes.size(),
		"first": biomes[0] if biomes.size() > 0 else -1,
	})


func _get_tile_view(wv: WorldView, coord: Vector2i) -> LayeredObjectView:
	var raw: Variant = wv._tile_nodes.get(coord, null)
	if raw is LayeredObjectView:
		return raw
	return null


func _get_entity_view(wv: WorldView, eid: int) -> EntityView:
	var raw: Variant = wv._entity_nodes.get(eid, null)
	if raw is EntityView:
		return raw
	return null


func _test_item_1_3_15a_entity_held_clothing_mount(loader: AssetBundleLoader, anim_loader: AnimationBundleLoader) -> void:
	var ev: EntityView = EntityViewScript.new()
	root.add_child(ev)
	ev.update_from_delta({
		"entity_id": 1,
		"object_id": 100,
		"held_object_id": 200,
		"age": 25.0,
		"clothing_ids": [0, 0, 201, 201, 0, 0],
		"mounted_object_id": 202,
	}, loader)

	# Item 1: Held item reads its own held_offset (16, 8) anchored to FrontHand (layer 5 at 20, 14)
	var rest_held_pos: Vector2 = ev.held_view.position
	var expected_hand_x: float = 20.0 * EntityView.LAYER_SCALE
	var expected_item_off_x: float = 16.0 * EntityView.LAYER_SCALE
	_assert_near(rest_held_pos.x, expected_hand_x + expected_item_off_x, 0.5, "Item 1: held item X must use item's own held_offset + hand bone")
	_assert_true(absf(rest_held_pos.x - (99.0 * EntityView.LAYER_SCALE)) > 5.0, "Item 1: held item must not use person's held_offset")

	# Step moving animation (layer 5 shifts +32 * LAYER_SCALE in X): held item must follow hand bone
	ev.set_anim_override(LayeredAnimator.ANIM_MOVING)
	ev.step_animation(0.1, loader, anim_loader, false)
	ev.set_anim_override(-1)
	var anim_held_pos: Vector2 = ev.held_view.position
	_assert_near(anim_held_pos.x - rest_held_pos.x, 32.0 * EntityView.LAYER_SCALE, 0.5, "Item 1: held item must follow animated hand bone")

	# Item 3: Clothing shoes anchor to FrontFoot (layer 3) and BackFoot (layer 2), NOT LegRight (layer 6)
	var front_shoe_idx: int = int(ev._anchor_indices.get("s", -1))
	var back_shoe_idx: int = int(ev._anchor_indices.get("s2", -1))
	_assert_true(front_shoe_idx == 3, "Item 3: front shoe anchor must map to FrontFoot index 3, got %d" % front_shoe_idx)
	_assert_true(back_shoe_idx == 2, "Item 3: back shoe anchor must map to BackFoot index 2, got %d" % back_shoe_idx)

	# Item 3: Mount offset lifts body_view.position.y above 0 (negative Y in Godot)
	_assert_true(ev.body_view.position.y < -5.0, "Item 3: mounted rider body_view.position.y must be lifted (got %.2f)" % ev.body_view.position.y)

	# Dismount resets body_view.position.y to 0; hold container 203 with item 205
	ev.update_from_delta({
		"entity_id": 1,
		"object_id": 100,
		"held_object_id": 203,
		"held_contained_ids": [205],
		"age": 25.0,
		"mounted_object_id": 0,
	}, loader)
	_assert_near(ev.body_view.position.y, 0.0, 0.01, "Item 3: dismounted rider body_view.position.y must reset to 0")

	# Item 15a: Held container vertical slot applies vert_slot_rot (0.25 turns = PI/2)
	var hc_node: Node = ev.held_view.get_node_or_null("HeldContained")
	_assert_true(hc_node != null and hc_node.get_child_count() == 1, "Item 15a: held container must have 1 contained child")
	if hc_node != null and hc_node.get_child_count() == 1:
		var slot_child: Node2D = hc_node.get_child(0) as Node2D
		_assert_near(slot_child.rotation, 0.25 * TAU, 0.01, "Item 15a: vertical held container slot must apply vert_slot_rot")

	ev.queue_free()


func _test_item_2_6_15b_layered_object_view(loader: AssetBundleLoader, anim_loader: AnimationBundleLoader) -> void:
	# Item 2a: invis_contained filtering
	var item_ground: LayeredObjectView = LayeredObjectViewScript.new()
	item_ground.set_object(205, loader, false, -1.0, false, false, false)
	_assert_true(item_ground.get_active_layer_count() == 2, "Item 2: ground item should show invis_contained 0 & 1 (2 layers), got %d" % item_ground.get_active_layer_count())

	var item_cont: LayeredObjectView = LayeredObjectViewScript.new()
	item_cont.set_object(205, loader, false, -1.0, false, false, true)
	_assert_true(item_cont.get_active_layer_count() == 2, "Item 2: contained item should show invis_contained 0 & 2 (2 layers), got %d" % item_cont.get_active_layer_count())
	_assert_true(item_cont.get_layer_sprite_by_source_index(1) == null, "Item 2: invis_contained==1 layer must be hidden when contained")
	_assert_true(item_cont.get_layer_sprite_by_source_index(2) != null, "Item 2: invis_contained==2 layer must be visible when contained")
	item_ground.queue_free()
	item_cont.queue_free()

	# Item 2b: behind_slots draw order + slot_tracks animation following
	var container: LayeredObjectView = LayeredObjectViewScript.new()
	root.add_child(container)
	container.set_object(203, loader)
	container.set_contained_items([205], loader)
	var sp_behind: Sprite2D = container.get_layer_sprite_by_source_index(0)
	var sp_front: Sprite2D = container.get_layer_sprite_by_source_index(1)
	var cont_node: Node = container.get_node_or_null("Contained")
	_assert_true(sp_behind != null and sp_front != null and cont_node != null, "Item 2: container layers and Contained node must exist")
	if sp_behind != null and sp_front != null and cont_node != null:
		_assert_true(sp_behind.get_index() < cont_node.get_index(), "Item 2: behind_slots=true layer must render before Contained")
		_assert_true(cont_node.get_index() < sp_front.get_index(), "Item 2: behind_slots=false layer must render after Contained")

	var sv: Node2D = container.get_slot_view(0)
	_assert_true(sv != null, "Item 2: container slot 0 view must exist")
	var rest_slot_pos: Vector2 = sv.position if sv != null else Vector2.ZERO
	var anim_def: Dictionary = anim_loader.get_animation(203, LayeredAnimator.ANIM_GROUND)
	LayeredAnimator.apply(container, anim_def, 0.2)
	if sv != null:
		_assert_near(sv.position.x - rest_slot_pos.x, 20.0 * LayeredObjectView.LAYER_SCALE, 0.5, "Item 2: slot_tracks must shift slot X")
		_assert_near(sv.position.y - rest_slot_pos.y, -10.0 * LayeredObjectView.LAYER_SCALE, 0.5, "Item 2: slot_tracks must shift slot Y")
	container.queue_free()

	# Item 6: per-layer behind_player z_index = -1
	var fence: LayeredObjectView = LayeredObjectViewScript.new()
	fence.set_object(208, loader)
	var bp_sp: Sprite2D = fence.get_layer_sprite_by_source_index(0)
	var fg_sp: Sprite2D = fence.get_layer_sprite_by_source_index(1)
	_assert_true(bp_sp != null and bp_sp.z_index == -1, "Item 6: behind_player layer must sink z_index to -1")
	_assert_true(fg_sp != null and fg_sp.z_index == 0, "Item 6: normal layer must keep z_index == 0")
	fence.queue_free()

	# Item 15b: Age > 60 characters must NOT go invisible
	var elder: LayeredObjectView = LayeredObjectViewScript.new()
	elder.set_object(100, loader, false, 68.0, false, false)
	_assert_true(elder.get_layer_sprite_by_source_index(7) != null, "Item 15b: age=68 character must still render age_end=60 elderly layer")
	elder.queue_free()


func _test_item_4_13_audio_manager() -> void:
	var am: AudioManager = AudioManagerScript.new()
	root.add_child(am)
	var wav_path: String = "user://test_audit_bgm.wav"
	var f: FileAccess = FileAccess.open(wav_path, FileAccess.WRITE)
	_assert_true(f != null, "Item 4: must be able to create temp WAV file")
	if f != null:
		f.store_buffer(_make_pcm_wav_bytes())
		f.close()

	am.configure("", {}, [wav_path])
	am.set_music_volume(1.0)
	_assert_true(am.get_music_tracks().size() == 1, "Item 4: music tracks list must be populated")

	var started: bool = am.start_bgm_playlist(0.2)
	_assert_true(started, "Item 4: start_bgm_playlist must load and start WAV track")
	_assert_true(am.is_bgm_playing(), "Item 4: BGM player must be playing")
	_assert_true(am.get_current_bgm_track() == wav_path, "Item 4: current BGM track must match")

	am._process(0.25)
	_assert_near(am._bgm_current_gain, 1.0, 0.05, "Item 4: BGM fade-in should reach 1.0")

	am.set_music_volume(0.5)
	_assert_near(am._music_volume, 0.5, 0.01, "Item 4: set_music_volume must update _music_volume")
	am.set_music_off(true)
	_assert_true(am._music_off, "Item 4: set_music_off(true) must set _music_off")
	am._process(1.0)
	_assert_true(not am.is_bgm_playing(), "Item 4: BGM must stop after fade-out when music_off=true")

	am.set_music_off(false)
	_assert_true(am.is_bgm_playing(), "Item 4: set_music_off(false) must resume BGM playlist")

	# Item 13: Sync HUD quick-mute with Settings soundEffectsOff
	am.set_muted(true)
	_assert_true(am.muted, "Item 13: set_muted(true) must mute")
	_assert_true(ClientSettings.get_int("soundEffectsOff", 0) == 1, "Item 13: set_muted(true) must sync soundEffectsOff=1")

	ClientSettings.set_value("soundEffectsOff", 0)
	am.sync_from_settings()
	_assert_true(not am.muted, "Item 13: sync_from_settings() with soundEffectsOff=0 must unmute after HUD mute")

	am.stop_bgm(0.0)
	am.queue_free()
	DirAccess.remove_absolute(ProjectSettings.globalize_path(wav_path))


func _test_item_5_ground_halo(loader: AssetBundleLoader) -> void:
	var gr: GroundRenderer = GroundRendererScript.new()
	var holder: Node2D = Node2D.new()
	root.add_child(holder)
	gr.configure(holder)

	var b0: PackedByteArray = PackedByteArray()
	b0.resize(1024)
	b0.fill(1)
	var b1: PackedByteArray = PackedByteArray()
	b1.resize(1024)
	b1.fill(4)

	gr.update_chunk(Vector2i(0, 0), b0, [], loader)
	_assert_true(gr.get_halo_biome_at(Vector2i(0, 0), 33, 5) == 1, "Item 5: unloaded neighbor halo should clamp to own edge biome 1")

	gr.update_chunk(Vector2i(1, 0), b1, [], loader)
	_assert_true(gr.get_halo_biome_at(Vector2i(0, 0), 33, 5) == 4, "Item 5: right halo pixel of chunk (0,0) must update to neighbor biome 4")
	_assert_true(gr.get_halo_biome_at(Vector2i(1, 0), 0, 5) == 1, "Item 5: left halo pixel of chunk (1,0) must read neighbor biome 1")
	_assert_true(GroundRenderer.GROUND_SHADER_CODE.find("34.0") != -1, "Item 5: ground shader must sample 34x34 halo texture")
	_assert_true(GroundRenderer.GROUND_SHADER_CODE.find("edge_fade") == -1, "Item 5: ground shader must not have hard edge_fade")

	gr.clear()
	holder.queue_free()


func _test_item_6_7_8_9_10_11_12_15c_16_world_view(loader: AssetBundleLoader, anim_loader: AnimationBundleLoader) -> void:
	var wv: WorldView = WorldViewScript.new()
	var am: AudioManager = AudioManagerScript.new()
	root.add_child(wv)
	root.add_child(am)
	am.set_muted(false)
	var dummy_wav: AudioStreamWAV = AudioStreamWAV.new()
	for sid: int in [301, 302, 303, 310, 311, 401, 402]:
		am._stream_cache[sid] = dummy_wav
	wv.asset_loader = loader
	wv.anim_loader = anim_loader
	wv.audio_manager = am
	wv.local_entity_id = 10

	_biome_signal_calls.clear()
	wv.chunk_biomes_updated.connect(_on_chunk_biomes_signal)

	# Item 12: Multi-packet initial chunk sync (>16 tiles pkt0, >16 tiles pkt1, 2-tile tail pkt2)
	var bgrid: PackedByteArray = PackedByteArray()
	bgrid.resize(1024)
	bgrid.fill(2)
	var pkt0_tiles: Array = []
	for i: int in range(18):
		pkt0_tiles.append({"x": i, "y": 0, "object_id": 200, "floor_id": 0})
	var pkt1_tiles: Array = []
	for i: int in range(18, 36):
		pkt1_tiles.append({"x": i % 32, "y": 1, "object_id": 200, "floor_id": 0})
	var pkt2_tail: Array = [
		{"x": 2, "y": 2, "object_id": 200, "floor_id": 0},
		{"x": 3, "y": 2, "object_id": 200, "floor_id": 0},
	]
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "biome_grid": bgrid, "tiles": pkt0_tiles})
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": pkt1_tiles})
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": pkt2_tail})
	for _step: int in range(30):
		wv._process(0.016)
	_assert_true(am.play_count == 0, "Item 12: multi-packet initial chunk sync must not trigger creation_sound (got %d)" % am.play_count)

	# Item 16: chunk_biomes_updated signal & get_loaded_chunk_biomes() shallow copy
	_assert_true(_biome_signal_calls.size() == 1, "Item 16: chunk_biomes_updated signal must fire once on biome_grid receipt")
	if _biome_signal_calls.size() == 1:
		var c0: Dictionary = _biome_signal_calls[0]
		_assert_true(int(c0.get("cx", -1)) == 0 and int(c0.get("cy", -1)) == 0 and int(c0.get("size", 0)) == 1024 and int(c0.get("first", -1)) == 2, "Item 16: chunk_biomes_updated payload must match")
	var biomes_copy: Dictionary = wv.get_loaded_chunk_biomes()
	_assert_true(biomes_copy.has(Vector2i(0, 0)), "Item 16: get_loaded_chunk_biomes must contain Vector2i(0,0)")
	biomes_copy[Vector2i(99, 99)] = PackedInt32Array()
	_assert_true(not wv.get_loaded_chunk_biomes().has(Vector2i(99, 99)), "Item 16: get_loaded_chunk_biomes must return a shallow copy")

	wv.set_hover_highlight_enabled(false)
	_assert_true(not wv.is_hover_highlight_enabled(), "Item 16: set_hover_highlight_enabled(false) must disable hover highlight")
	wv.set_hover_highlight_enabled(true)
	_assert_true(wv.is_hover_highlight_enabled(), "Item 16: set_hover_highlight_enabled(true) must enable hover highlight")

	# Live incremental tile creation MUST trigger creation_sound (Item 12)
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 5, "y": 5, "object_id": 200, "floor_id": 0}]})
	_assert_true(am.play_count == 1, "Item 12: live incremental tile creation must trigger creation_sound (got %d)" % am.play_count)

	# Item 6: draw_behind_player object sinks z_index to -1
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 6, "y": 5, "object_id": 206, "floor_id": 0}]})
	var arch_view: LayeredObjectView = _get_tile_view(wv, Vector2i(6, 5))
	_assert_true(arch_view != null and arch_view.z_index == -1, "Item 6: draw_behind_player tile must set z_index = -1")

	# Item 9a: Reused tile node clears residual scale.x = -1
	if arch_view != null:
		arch_view.set_facing_flipped(true)
		_assert_near(arch_view.scale.x, -1.0, 0.01, "Item 9: setup flip")
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 6, "y": 5, "object_id": 200, "floor_id": 0}]})
	var reused_view: LayeredObjectView = _get_tile_view(wv, Vector2i(6, 5))
	_assert_true(reused_view != null and reused_view.scale.x > 0.0, "Item 9: reused tile node must clear residual scale.x = -1")

	# Item 9b: Container changing oid with identical contained_ids rebuilds slot layout
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 7, "y": 5, "object_id": 203, "contained_ids": [205]}]})
	var c_view: LayeredObjectView = _get_tile_view(wv, Vector2i(7, 5))
	var slot_pos_a: Vector2 = c_view.get_slot_view(0).position if (c_view != null and c_view.get_slot_view(0) != null) else Vector2.ZERO
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [{"x": 7, "y": 5, "object_id": 204, "contained_ids": [205]}]})
	var slot_pos_b: Vector2 = c_view.get_slot_view(0).position if (c_view != null and c_view.get_slot_view(0) != null) else Vector2.ZERO
	_assert_true(slot_pos_a.distance_to(slot_pos_b) > 5.0, "Item 9: container oid change must rebuild contained slot positions")

	# Item 10: Chained multi-animal moves in the same batch: (10,10)->(11,10) and (11,10)->(12,10)
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [
		{"x": 10, "y": 10, "object_id": 207},
		{"x": 11, "y": 10, "object_id": 207},
	]})
	var wolf_a: LayeredObjectView = _get_tile_view(wv, Vector2i(10, 10))
	var wolf_b: LayeredObjectView = _get_tile_view(wv, Vector2i(11, 10))
	_assert_true(wolf_a != null and wolf_b != null and wolf_a != wolf_b, "Item 10: both initial wolves must exist")
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [
		{"x": 10, "y": 10, "object_id": 0},
		{"x": 11, "y": 10, "object_id": 207, "from_x": 10, "from_y": 10, "move_duration_ms": 400},
		{"x": 12, "y": 10, "object_id": 207, "from_x": 11, "from_y": 10, "move_duration_ms": 400},
	]})
	var moved_a: LayeredObjectView = _get_tile_view(wv, Vector2i(11, 10))
	var moved_b: LayeredObjectView = _get_tile_view(wv, Vector2i(12, 10))
	_assert_true(moved_a == wolf_a, "Item 10: wolf A must move intact from (10,10) to (11,10)")
	_assert_true(moved_b == wolf_b, "Item 10: wolf B must move intact from (11,10) to (12,10) without being overwritten")

	# Item 11: Consecutive animal move preserves continuous ANIM_MOVING phase
	wv._process(0.15)
	var anim_rec_before_v: Variant = wv._animated_tile_keys.get(Vector2i(12, 10), {})
	var anim_rec_before: Dictionary = anim_rec_before_v if anim_rec_before_v is Dictionary else {}
	var phase_before: float = float(anim_rec_before.get("time", -1.0))
	_assert_true(phase_before >= 0.14, "Item 11: moving wolf animation time must advance (got %.3f)" % phase_before)
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "tiles": [
		{"x": 12, "y": 10, "object_id": 0},
		{"x": 13, "y": 10, "object_id": 207, "from_x": 12, "from_y": 10, "move_duration_ms": 400},
	]})
	var anim_rec_after_v: Variant = wv._animated_tile_keys.get(Vector2i(13, 10), {})
	var anim_rec_after: Dictionary = anim_rec_after_v if anim_rec_after_v is Dictionary else {}
	var phase_after: float = float(anim_rec_after.get("time", -1.0))
	_assert_near(phase_after, phase_before, 0.02, "Item 11: chained animal step must preserve animation phase instead of resetting")

	# Item 7 & Item 8: Carrier + carried baby, plus birth / other-player eat / death SFX
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 10, "object_id": 100, "x": 4, "y": 4, "age": 25.0, "held_object_id": 200},
			{"entity_id": 12, "object_id": 100, "x": 5, "y": 4, "age": 20.0, "held_object_id": 200},
		],
		"removed_ids": [],
	})
	var plays_before_birth: int = am.play_count
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 11, "object_id": 100, "x": 4, "y": 4, "age": 0.2, "carried_by_entity_id": 10},
		],
		"removed_ids": [],
	})
	_assert_true(am.play_count > plays_before_birth, "Item 8: newborn entity spawn (age < 1.0) must trigger birth SFX")

	# Move carrier 10 to (6, 4) while carrying baby 11
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 10, "object_id": 100, "x": 6, "y": 4, "age": 25.0, "held_object_id": 0},
			{"entity_id": 11, "object_id": 100, "x": 6, "y": 4, "age": 0.3, "carried_by_entity_id": 10},
		],
		"removed_ids": [],
	})
	wv._process(0.05)
	var carrier_view: EntityView = _get_entity_view(wv, 10)
	var baby_view: EntityView = _get_entity_view(wv, 11)
	_assert_true(carrier_view != null and baby_view != null, "Item 7: carrier and baby views must exist")
	if carrier_view != null and baby_view != null:
		var expected_baby_body_world: Vector2 = carrier_view.position + Vector2(0.0, 0.5) + carrier_view.get_carry_anchor_local()
		var actual_baby_body_world: Vector2 = baby_view.position + baby_view.body_view.position
		_assert_near(actual_baby_body_world.x, expected_baby_body_world.x, 0.5, "Item 7: carried baby must snap to carrier hold anchor X with zero lag")
		_assert_near(actual_baby_body_world.y, expected_baby_body_world.y, 0.5, "Item 7: carried baby must snap to carrier hold anchor Y with zero lag")
		_assert_true(baby_view._last_anim_type != LayeredAnimator.ANIM_MOVING, "Item 7: carried baby must not play walking animation")

	# Item 8: Other player (12) eats food (held_object_id 200 -> 0 with food_value > 0)
	var plays_before_eat: int = am.play_count
	wv.apply_entity_delta({
		"entities": [
			{"entity_id": 12, "object_id": 100, "x": 5, "y": 4, "age": 20.1, "held_object_id": 0},
		],
		"removed_ids": [],
	})
	_assert_true(am.play_count > plays_before_eat, "Item 8: other player eating food must trigger eating SFX")

	# Item 8: Entity death (removed_ids)
	var plays_before_death: int = am.play_count
	wv.apply_entity_delta({"entities": [], "removed_ids": [12]})
	_assert_true(am.play_count > plays_before_death, "Item 8: entity removal/death must trigger death SFX")

	# Item 8: Animation frame sound trigger via LayeredAnimator.collect_triggered_sounds
	var trig: Array[String] = LayeredAnimator.collect_triggered_sounds(
		anim_loader.get_animation(100, LayeredAnimator.ANIM_MOVING), 0.0, 0.55, 25.0
	)
	_assert_true(trig.size() == 1 and trig[0] == "401:0.8", "Item 8: periodic animation sound must trigger at cycle boundary")
	var oneshot: Array[String] = LayeredAnimator.collect_triggered_sounds(
		anim_loader.get_animation(203, LayeredAnimator.ANIM_GROUND), 0.05, 0.15, -1.0
	)
	_assert_true(oneshot.size() == 1 and oneshot[0] == "402:1.0", "Item 8: one-shot animation sound must trigger at repeat_phase")

	# Item 15c: Paused camera is NOT yanked back on snap/teleport
	wv.toggle_camera_pause()
	var paused_cam_pos: Vector2 = wv._camera.position
	wv.apply_entity_delta({
		"entities": [{"entity_id": 10, "object_id": 100, "x": 50, "y": 50, "age": 25.0}],
		"removed_ids": [],
	})
	wv._process(0.1)
	_assert_near(wv._camera.position.x, paused_cam_pos.x, 0.1, "Item 15c: paused camera must not snap to teleported player")

	# Item 15c: VOG pan unloads far chunks
	wv.set_vog_state({"enabled": true, "center_x": 0, "center_y": 0})
	_assert_true(wv.get_loaded_chunk_biomes().has(Vector2i(0, 0)), "Item 15c: chunk (0,0) loaded before VOG pan")
	wv.pan_vog(Vector2i(1, 0), 16.0)
	_assert_true(not wv.get_loaded_chunk_biomes().has(Vector2i(0, 0)), "Item 15c: VOG roaming must unload far chunk (0,0)")

	wv.queue_free()
	am.queue_free()


func _test_item_14_ws_client_chunk_defer() -> void:
	var small_pkt: Dictionary = {
		"type": "chunk_delta",
		"chunk_x": 0,
		"chunk_y": 0,
		"tiles": [{"x": 1, "y": 2, "object_id": 0}],
	}
	var small_enc: MsgPack.EncodeResult = MsgPack.encode(small_pkt)
	_assert_true(small_enc.ok, "Item 14: encode small chunk_delta")
	var small_raw: PackedByteArray = small_enc.bytes
	_assert_true(WSClient._is_raw_chunk_delta(small_raw), "Item 14: _is_raw_chunk_delta still identifies small chunk_delta")
	_assert_true(not WSClient._should_defer_chunk_packet(small_raw), "Item 14: small incremental chunk_delta must NOT be deferred")

	var big_tiles: Array = []
	for i: int in range(120):
		big_tiles.append({"x": i % 32, "y": i / 32, "object_id": 200, "floor_id": 1, "contained_ids": [1, 2]})
	var big_pkt: Dictionary = {"type": "chunk_delta", "chunk_x": 0, "chunk_y": 0, "tiles": big_tiles}
	var big_enc: MsgPack.EncodeResult = MsgPack.encode(big_pkt)
	_assert_true(big_enc.ok, "Item 14: encode large chunk_delta")
	var big_raw: PackedByteArray = big_enc.bytes
	_assert_true(big_raw.size() > WSClient.SMALL_CHUNK_DELTA_BYTES, "Item 14: large chunk_delta exceeds threshold")
	_assert_true(WSClient._should_defer_chunk_packet(big_raw), "Item 14: large bulk chunk_delta must be deferred")


func _init() -> void:
	call_deferred("_run")


func _run() -> void:
	var loader: AssetBundleLoader = _make_mock_loader()
	var anim_loader: AnimationBundleLoader = _make_mock_anim_loader()

	_test_item_1_3_15a_entity_held_clothing_mount(loader, anim_loader)
	_test_item_2_6_15b_layered_object_view(loader, anim_loader)
	_test_item_4_13_audio_manager()
	_test_item_5_ground_halo(loader)
	_test_item_6_7_8_9_10_11_12_15c_16_world_view(loader, anim_loader)
	_test_item_14_ws_client_chunk_defer()

	if _failures == 0:
		print("RENDER_AUDIO_AUDIT_OK")
		quit(0)
	else:
		push_error("RENDER_AUDIO_AUDIT_FAILED count=%d" % _failures)
		quit(1)
