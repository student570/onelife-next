extends SceneTree

## Regression test for held item vertical alignment & OneLifeData7 ArmFront/ArmBack/ChildArm/BabyArm hand anchors.
## Run: godot --headless --path client -s tests/test_held_item_position_fix.gd

const AssetLoaderScript: GDScript = preload("res://scripts/assets/asset_bundle_loader.gd")
const AnimLoaderScript: GDScript = preload("res://scripts/assets/animation_bundle_loader.gd")
const EntityViewScript: GDScript = preload("res://scripts/world/entity_view.gd")

var _failures: int = 0


func _assert_true(cond: bool, msg: String) -> void:
	if not cond:
		push_error("ASSERT FAILED: " + msg)
		_failures += 1


func _assert_near(a: float, b: float, eps: float, msg: String) -> void:
	if absf(a - b) > eps:
		push_error("ASSERT NEAR FAILED: %s (got %.4f, expected %.4f)" % [msg, a, b])
		_failures += 1


func _make_dummy_texture() -> ImageTexture:
	var img: Image = Image.create(8, 8, false, Image.FORMAT_RGBA8)
	img.fill(Color(1.0, 1.0, 1.0, 1.0))
	return ImageTexture.create_from_image(img)


func _make_real_onelife_loader() -> AssetBundleLoader:
	var loader: AssetBundleLoader = AssetLoaderScript.new()
	loader.loaded = true
	var tex: ImageTexture = _make_dummy_texture()
	var sprite_defs: Dictionary = {
		53: "BodyWhite",
		54: "HeadWhite",
		65: "ArmFront",
		66: "ArmFront",
		67: "ArmFront",
		68: "ArmBack",
		69: "ArmBack",
		70: "ArmBack",
		71: "PersonShadowA",
		75: "BabyArm",
		76: "BabyArm",
		77: "ChildArm",
		78: "ChildArm",
		79: "ChildArm",
		145: "SharpRock",
		156: "Gooseberry",
		262: "Hatchet",
		418: "YewBow",
		515: "ClayBowl",
		525: "ClayBowl",
		549: "ReedBasket",
		550: "ReedBasket",
		833: "Shovel",
		900: "Horse",
	}
	for sid_v: Variant in sprite_defs.keys():
		var sid: int = int(sid_v)
		loader.sprites[sid] = {"sprite_id": sid, "tag": str(sprite_defs[sid_v])}
		loader._sprite_cache[sid] = tex

	# Real OneLifeData7 Female009 D (id=1007) arm/body/head coordinates across all age brackets
	loader.base_objects[1007] = {
		"object_id": 1007,
		"name": "Female009 D",
		"held_offset_x": 17.0,
		"held_offset_y": -12.0,
		"body_indices": [8],
		"head_indices": [19],
		"tags": {"is_person": true},
		"layers": [
			{"sprite_id": 71, "x": 6.0, "y": 0.0, "parent": -1, "age_start": -1.0, "age_end": -1.0},
			# ArmBack (age 10..999): indices 1..3 (3 = leaf hand at y=68)
			{"sprite_id": 68, "x": 7.0, "y": 110.0, "parent": 8, "age_start": 10.0, "age_end": 999.0},
			{"sprite_id": 69, "x": 7.0, "y": 88.0, "parent": 1, "age_start": 10.0, "age_end": 999.0},
			{"sprite_id": 70, "x": 8.0, "y": 68.0, "parent": 2, "age_start": 10.0, "age_end": 999.0},
			# ChildArm back (age 3..10): indices 4..5 (5 = leaf at y=75)
			{"sprite_id": 77, "x": 8.0, "y": 98.0, "parent": 8, "age_start": 3.0, "age_end": 10.0},
			{"sprite_id": 79, "x": 8.0, "y": 75.0, "parent": 4, "age_start": 3.0, "age_end": 10.0},
			# BabyArm back (age 0..3): indices 6..7 (6 = leaf at y=77, placed before parent 7 like real data)
			{"sprite_id": 76, "x": 6.0, "y": 77.0, "parent": 7, "age_start": 0.0, "age_end": 3.0},
			{"sprite_id": 75, "x": 7.0, "y": 88.0, "parent": 8, "age_start": 0.0, "age_end": 3.0},
			# BodyWhite: index 8
			{"sprite_id": 53, "x": 0.0, "y": 55.0, "parent": -1, "age_start": -1.0, "age_end": -1.0},
			# ArmFront adult (age 10..45): indices 9..11 (11 = leaf hand at y=68)
			{"sprite_id": 65, "x": -5.0, "y": 109.0, "parent": 8, "age_start": 10.0, "age_end": 45.0},
			{"sprite_id": 66, "x": -5.0, "y": 87.0, "parent": 9, "age_start": 10.0, "age_end": 45.0},
			{"sprite_id": 67, "x": -4.0, "y": 68.0, "parent": 10, "age_start": 10.0, "age_end": 45.0},
			# ArmFront elder (age 45..999): indices 12..14 (13 = leaf hand at y=68, before forearm 14!)
			{"sprite_id": 65, "x": -5.0, "y": 109.0, "parent": 8, "age_start": 45.0, "age_end": 999.0},
			{"sprite_id": 67, "x": -4.0, "y": 68.0, "parent": 14, "age_start": 45.0, "age_end": 999.0},
			{"sprite_id": 66, "x": -5.0, "y": 87.0, "parent": 12, "age_start": 45.0, "age_end": 999.0},
			# BabyArm front (age 0..3): indices 15..16 (16 = leaf at y=75)
			{"sprite_id": 75, "x": -5.0, "y": 86.0, "parent": 8, "age_start": 0.0, "age_end": 3.0},
			{"sprite_id": 76, "x": -6.0, "y": 75.0, "parent": 15, "age_start": 0.0, "age_end": 3.0},
			# ChildArm front (age 3..10): indices 17..18 (18 = leaf at y=74)
			{"sprite_id": 77, "x": -5.0, "y": 97.0, "parent": 8, "age_start": 3.0, "age_end": 10.0},
			{"sprite_id": 79, "x": -5.0, "y": 74.0, "parent": 17, "age_start": 3.0, "age_end": 10.0},
			# HeadWhite: index 19
			{"sprite_id": 54, "x": 1.0, "y": 122.0, "parent": 8, "age_start": -1.0, "age_end": -1.0},
		],
		"slots": [],
	}

	# Person without arm layers (fallback test)
	loader.base_objects[1099] = {
		"object_id": 1099,
		"name": "ArmlessPerson",
		"body_indices": [0],
		"tags": {"is_person": true},
		"layers": [
			{"sprite_id": 53, "x": 0.0, "y": 55.0, "parent": -1, "age_start": -1.0, "age_end": -1.0},
		],
		"slots": [],
	}

	# Real OneLifeData7 held items
	loader.base_objects[31] = {
		"object_id": 31, "name": "Gooseberry",
		"held_offset_x": 4.0, "held_offset_y": -7.0,
		"tags": {"held_in_hand": true},
		"layers": [{"sprite_id": 156, "x": 0.0, "y": -38.0, "parent": -1}],
		"slots": [],
	}
	loader.base_objects[71] = {
		"object_id": 71, "name": "Stone Hatchet",
		"held_offset_x": 1.0, "held_offset_y": -4.0,
		"tags": {"held_in_hand": true},
		"layers": [{"sprite_id": 262, "x": -2.0, "y": -44.0, "parent": -1}],
		"slots": [],
	}
	loader.base_objects[151] = {
		"object_id": 151, "name": "Yew Bow",
		"held_offset_x": -3.0, "held_offset_y": -4.0,
		"tags": {"held_in_hand": true},
		"layers": [{"sprite_id": 418, "x": 2.0, "y": -20.0, "parent": -1}],
		"slots": [],
	}
	loader.base_objects[235] = {
		"object_id": 235, "name": "Clay Bowl",
		"held_offset_x": 14.0, "held_offset_y": 18.0,
		"tags": {"held_in_hand": false},
		"layers": [
			{"sprite_id": 525, "x": 0.0, "y": -25.0, "parent": -1},
			{"sprite_id": 515, "x": 0.0, "y": -33.0, "parent": -1},
		],
		"slots": [],
	}
	loader.base_objects[292] = {
		"object_id": 292, "name": "Basket",
		"held_offset_x": 18.0, "held_offset_y": 19.0,
		"tags": {"held_in_hand": false},
		"layers": [
			{"sprite_id": 550, "x": 0.0, "y": -22.0, "parent": -1},
			{"sprite_id": 549, "x": -1.0, "y": -33.0, "parent": -1},
		],
		"slots": [{"x": 0.0, "y": -26.0, "parent": -1}],
	}
	loader.base_objects[999] = {
		"object_id": 999, "name": "ZeroOffsetItem",
		"held_offset_x": 0.0, "held_offset_y": 0.0,
		"tags": {"held_in_hand": false},
		"layers": [{"sprite_id": 145, "x": 0.0, "y": 0.0, "parent": -1}],
		"slots": [],
	}
	loader.base_objects[900] = {
		"object_id": 900, "name": "Horse",
		"cached_height": 140,
		"tags": {"rideable": true},
		"layers": [{"sprite_id": 900, "x": 0.0, "y": 24.0, "parent": -1}],
		"slots": [],
	}
	return loader


func _make_anim_loader() -> AnimationBundleLoader:
	var al: AnimationBundleLoader = AnimLoaderScript.new()
	al.loaded = true
	var empty_track: Array = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]
	var tracks: Array = []
	for _i: int in range(20):
		tracks.append(empty_track.duplicate())
	# ArmFront forearm (idx 10) shifts forward +16px and tilts by -0.05 turns; leaf hand (idx 11) orbits with it
	var forearm_track: Array = empty_track.duplicate()
	forearm_track[0] = 16.0
	forearm_track[12] = -0.05
	tracks[10] = forearm_track
	al._by_obj_type["1007:2"] = [{
		"object_id": 1007,
		"anim_type": LayeredAnimator.ANIM_MOVING,
		"sprite_tracks": tracks,
		"slot_tracks": [],
		"sounds": [],
		"force_zero_start": false,
	}]
	return al


func _get_visual_sprite_y(ev: EntityView) -> float:
	var sp: Sprite2D = ev.held_view.get_layer_sprite(0)
	if sp == null:
		return ev.held_view.position.y
	var world_offset: Vector2 = sp.position.rotated(ev.held_view.rotation)
	return ev.held_view.position.y + world_offset.y


func _test_arm_anchors_across_ages(loader: AssetBundleLoader) -> void:
	var ev: EntityView = EntityViewScript.new()
	root.add_child(ev)

	ev.update_from_delta({"entity_id": 1, "object_id": 1007, "age": 25.0, "facing": 1, "held_object_id": 31}, loader)
	_assert_true(int(ev._anchor_indices.get("hand_front", -1)) == 11, "Adult hand_front must map to ArmFront leaf idx 11")
	_assert_true(int(ev._anchor_indices.get("hand_back", -1)) == 3, "Adult hand_back must map to ArmBack leaf idx 3")

	ev.update_from_delta({"entity_id": 1, "object_id": 1007, "age": 50.0, "facing": 1, "held_object_id": 31}, loader)
	_assert_true(int(ev._anchor_indices.get("hand_front", -1)) == 13, "Elder hand_front must map to ArmFront leaf idx 13 (even when declared before forearm)")

	ev.update_from_delta({"entity_id": 1, "object_id": 1007, "age": 5.0, "facing": 1, "held_object_id": 31}, loader)
	_assert_true(int(ev._anchor_indices.get("hand_front", -1)) == 18, "Child hand_front must map to ChildArm front leaf idx 18")
	_assert_true(int(ev._anchor_indices.get("hand_back", -1)) == 5, "Child hand_back must map to ChildArm back leaf idx 5")
	_assert_true(_get_visual_sprite_y(ev) < -12.0, "Child held Gooseberry visual Y must stay at child hand height, got %.2f" % _get_visual_sprite_y(ev))

	ev.update_from_delta({"entity_id": 1, "object_id": 1007, "age": 1.0, "facing": 1, "held_object_id": 31}, loader)
	_assert_true(int(ev._anchor_indices.get("hand_front", -1)) == 16, "Baby hand_front must map to BabyArm front leaf idx 16")
	_assert_true(int(ev._anchor_indices.get("hand_back", -1)) == 6, "Baby hand_back must map to BabyArm back leaf idx 6")
	_assert_true(_get_visual_sprite_y(ev) < -10.0, "Baby held Gooseberry visual Y must stay at baby hand height, got %.2f" % _get_visual_sprite_y(ev))

	ev.queue_free()


func _test_real_held_items_and_flip_mount_anim(loader: AssetBundleLoader, anim_loader: AnimationBundleLoader) -> void:
	var ev: EntityView = EntityViewScript.new()
	root.add_child(ev)

	var item_ids: Array[int] = [31, 71, 151, 235, 292, 999]
	for iid: int in item_ids:
		ev.update_from_delta({"entity_id": 2, "object_id": 1007, "age": 25.0, "facing": 1, "held_object_id": iid}, loader)
		var pos_right: Vector2 = ev.held_view.position
		var vis_y: float = _get_visual_sprite_y(ev)
		_assert_true(pos_right.y < -20.0, "Item %d held_view.position.y must be above waist/hand (< -20), got %.2f" % [iid, pos_right.y])
		_assert_true(vis_y < -15.0 and vis_y > -42.0, "Item %d visual sprite Y must be near hand height (-42..-15), got %.2f" % [iid, vis_y])

		ev.update_from_delta({"entity_id": 2, "object_id": 1007, "age": 25.0, "facing": -1, "held_object_id": iid}, loader)
		var pos_left: Vector2 = ev.held_view.position
		_assert_near(pos_left.x, -pos_right.x, 0.01, "Item %d facing flip must mirror X symmetrically" % iid)
		_assert_near(pos_left.y, pos_right.y, 0.01, "Item %d facing flip must preserve Y" % iid)

	# Mounted state lifts held item along with rider body
	ev.update_from_delta({"entity_id": 2, "object_id": 1007, "age": 25.0, "facing": 1, "held_object_id": 31, "mounted_object_id": 0}, loader)
	var unmounted_y: float = ev.held_view.position.y
	ev.update_from_delta({"entity_id": 2, "object_id": 1007, "age": 25.0, "facing": 1, "held_object_id": 31, "mounted_object_id": 900}, loader)
	var mounted_y: float = ev.held_view.position.y
	_assert_near(mounted_y - unmounted_y, ev.body_view.position.y, 0.01, "Mounted held item Y must lift by mount_offset_y")
	_assert_true(mounted_y < unmounted_y - 10.0, "Mounted held item must be lifted above unmounted hand")

	# Moving animation tracks animated ArmFront hand bone without dropping below feet
	ev.update_from_delta({"entity_id": 2, "object_id": 1007, "age": 25.0, "facing": 1, "held_object_id": 71, "mounted_object_id": 0}, loader)
	var rest_pos: Vector2 = ev.held_view.position
	ev.set_anim_override(LayeredAnimator.ANIM_MOVING)
	ev.step_animation(0.1, loader, anim_loader, false)
	ev.set_anim_override(-1)
	var anim_pos: Vector2 = ev.held_view.position
	var anim_vis_y: float = _get_visual_sprite_y(ev)
	_assert_true(anim_pos.distance_to(rest_pos) > 2.0, "Animated ArmFront must move held item")
	_assert_true(anim_vis_y < -15.0, "Animated held Stone Hatchet visual Y must remain at hand height, got %.2f" % anim_vis_y)

	ev.queue_free()


func _test_fallback_without_arm_layers(loader: AssetBundleLoader) -> void:
	var ev: EntityView = EntityViewScript.new()
	root.add_child(ev)

	ev.update_from_delta({"entity_id": 3, "object_id": 1099, "age": 25.0, "facing": 1, "held_object_id": 999}, loader)
	_assert_true(ev.held_view.position.y < -20.0, "Fallback default held item must be at hand height (< -20), got %.2f" % ev.held_view.position.y)

	ev.update_from_delta({"entity_id": 3, "object_id": 1099, "age": 25.0, "facing": 1, "held_object_id": 31}, loader)
	var vis_y: float = _get_visual_sprite_y(ev)
	_assert_true(vis_y < -15.0, "Fallback Gooseberry visual Y must stay at hand height (< -15), got %.2f" % vis_y)

	ev.queue_free()


func _test_carried_baby_contained_and_action_anims(loader: AssetBundleLoader, anim_loader: AnimationBundleLoader) -> void:
	var carrier: EntityView = EntityViewScript.new()
	var baby: EntityView = EntityViewScript.new()
	root.add_child(carrier)
	root.add_child(baby)

	# Mounted carrier holding baby with baby holding Gooseberry; flip must mirror symmetrically
	carrier.update_from_delta({"entity_id": 10, "object_id": 1007, "age": 25.0, "facing": 1, "mounted_object_id": 900}, loader)
	baby.update_from_delta({"entity_id": 11, "object_id": 1007, "age": 1.0, "facing": 1, "carried_by_entity_id": 10, "held_object_id": 31}, loader)
	baby.sync_carried_pose(carrier)
	var baby_held_r: Vector2 = baby.held_view.position
	_assert_true(baby_held_r.y < carrier.body_view.position.y - 10.0, "Carried baby held item must lift with mounted carrier")

	carrier.update_from_delta({"entity_id": 10, "object_id": 1007, "age": 25.0, "facing": -1, "mounted_object_id": 900}, loader)
	baby.sync_carried_pose(carrier)
	var baby_held_l: Vector2 = baby.held_view.position
	_assert_near(baby_held_l.x, -baby_held_r.x, 0.01, "Carried baby held item X must mirror symmetrically on carrier flip")
	_assert_near(baby_held_l.y, baby_held_r.y, 0.01, "Carried baby held item Y must stay stable on carrier flip")

	# Held container (Basket #292 containing Gooseberry #31) keeps HeldContained on flip without rebuilding held_view
	carrier.update_from_delta({"entity_id": 10, "object_id": 1007, "age": 25.0, "facing": 1, "mounted_object_id": 0, "held_object_id": 292, "held_contained_ids": [31]}, loader)
	var gen_before_flip: int = carrier.held_view.rebuild_generation
	_assert_true(carrier.held_view.get_slot_count() == 1, "Held Basket must render contained slot item")
	carrier.update_from_delta({"entity_id": 10, "object_id": 1007, "age": 25.0, "facing": -1, "mounted_object_id": 0, "held_object_id": 292, "held_contained_ids": [31]}, loader)
	_assert_true(carrier.held_view.rebuild_generation == gen_before_flip, "Pure facing flip must not rebuild held_view")
	_assert_true(carrier.held_view.scale.x < 0.0 and carrier.held_view.get_slot_count() == 1, "Held container & contained item must flip cleanly")

	# Action animations (eat & work) then return to idle must reset held position cleanly without jump
	for iid: int in [71, 235]:
		carrier.update_from_delta({"entity_id": 10, "object_id": 1007, "age": 25.0, "facing": 1, "held_object_id": iid}, loader)
		var idle_pos: Vector2 = carrier.held_view.position
		carrier.trigger_action_anim(LayeredAnimator.ANIM_EATING, 0.2)
		carrier.step_animation(0.1, loader, anim_loader, true)
		carrier.trigger_action_anim(4, 0.2)
		carrier.step_animation(0.1, loader, anim_loader, true)
		carrier.step_animation(0.25, loader, anim_loader, true)
		_assert_near(carrier.held_view.position.x, idle_pos.x, 0.05, "Item %d X must reset cleanly after action anims" % iid)
		_assert_near(carrier.held_view.position.y, idle_pos.y, 0.05, "Item %d Y must reset cleanly after action anims" % iid)

	baby.queue_free()
	carrier.queue_free()


func _initialize() -> void:
	var loader: AssetBundleLoader = _make_real_onelife_loader()
	var anim_loader: AnimationBundleLoader = _make_anim_loader()
	_test_arm_anchors_across_ages(loader)
	_test_real_held_items_and_flip_mount_anim(loader, anim_loader)
	_test_fallback_without_arm_layers(loader)
	_test_carried_baby_contained_and_action_anims(loader, anim_loader)
	if _failures > 0:
		push_error("HELD_ITEM_POSITION_FIX_FAILED (%d failures)" % _failures)
		quit(1)
	else:
		print("HELD_ITEM_POSITION_FIX_OK")
		quit(0)
