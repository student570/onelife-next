extends SceneTree

## Comprehensive headless audit test for Module E (Part 1: Entity, LayeredObject, Audio, Ground, WSClient).
## Run: godot --headless --path client -s tests/test_render_audio_audit.gd

const Helper = preload("res://tests/_helper_render_audio_audit.gd")
const LayeredObjectViewScript: GDScript = preload("res://scripts/world/layered_object_view.gd")
const EntityViewScript: GDScript = preload("res://scripts/world/entity_view.gd")
const GroundRendererScript: GDScript = preload("res://scripts/world/ground_renderer.gd")
const AudioManagerScript: GDScript = preload("res://scripts/audio/audio_manager.gd")

var _failures: int = 0


func _assert_true(cond: bool, msg: String) -> void:
	if not cond:
		push_error("ASSERT FAILED: " + msg)
		_failures += 1


func _assert_near(a: float, b: float, eps: float, msg: String) -> void:
	if absf(a - b) > eps:
		push_error("ASSERT NEAR FAILED: %s (got %.4f, expected %.4f)" % [msg, a, b])
		_failures += 1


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
		f.store_buffer(Helper.make_pcm_wav_bytes())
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
	var loader: AssetBundleLoader = Helper.make_mock_loader()
	var anim_loader: AnimationBundleLoader = Helper.make_mock_anim_loader()

	_test_item_1_3_15a_entity_held_clothing_mount(loader, anim_loader)
	_test_item_2_6_15b_layered_object_view(loader, anim_loader)
	_test_item_4_13_audio_manager()
	_test_item_5_ground_halo(loader)
	_test_item_14_ws_client_chunk_defer()

	if _failures == 0:
		print("RENDER_AUDIO_AUDIT_OK")
		quit(0)
	else:
		push_error("RENDER_AUDIO_AUDIT_FAILED count=%d" % _failures)
		quit(1)
