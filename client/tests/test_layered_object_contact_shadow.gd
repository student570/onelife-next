extends SceneTree
## Regression test for LayeredObjectView dual-layer procedural ground contact shadows.
## Run: /home/spark/.local/bin/godot --headless --path client --script res://tests/test_layered_object_contact_shadow.gd

var _done: bool = false
var _failures: int = 0


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	_run_all()
	if _failures > 0:
		printerr("FAILED: %d assertion(s) failed in test_layered_object_contact_shadow.gd" % _failures)
		quit(1)
	else:
		print("PASS: test_layered_object_contact_shadow.gd (all 7 dimensions passed)")
		quit(0)
	return true


func _assert(cond: bool, msg: String) -> void:
	if not cond:
		push_error("ASSERT FAILED: " + msg)
		_failures += 1


func _make_tex(w: int, h: int) -> ImageTexture:
	var img: Image = Image.create(w, h, false, Image.FORMAT_RGBA8)
	img.fill(Color(0.8, 0.7, 0.6, 1.0))
	return ImageTexture.create_from_image(img)


func _build_mock_loader() -> AssetBundleLoader:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.loaded = true
	var specs: Dictionary = {
		10: {"w": 24, "h": 24, "mul": false, "tag": "Berry"},
		11: {"w": 128, "h": 120, "mul": false, "tag": "Kiln"},
		12: {"w": 44, "h": 96, "mul": false, "tag": "TreeTrunk"},
		13: {"w": 220, "h": 160, "mul": false, "tag": "TreeCanopy"},
		14: {"w": 96, "h": 96, "mul": false, "tag": "BasketBack"},
		15: {"w": 96, "h": 96, "mul": false, "tag": "BasketFront"},
		16: {"w": 128, "h": 128, "mul": false, "tag": "PineFloor"},
		17: {"w": 96, "h": 48, "mul": true, "tag": "BuiltInShadow"},
		18: {"w": 64, "h": 112, "mul": false, "tag": "PersonBody"},
		19: {"w": 140, "h": 96, "mul": false, "tag": "HorseMount"},
		20: {"w": 48, "h": 48, "mul": false, "tag": "Tunic"},
	}
	for sid_v: Variant in specs.keys():
		var sid: int = int(sid_v)
		var sp_d: Dictionary = specs[sid_v]
		loader.sprites[sid] = {
			"sprite_id": sid,
			"tag": str(sp_d["tag"]),
			"multiplicative_blend": bool(sp_d["mul"]),
			"center_anchor_x": 0.0,
			"center_anchor_y": 0.0,
		}
		loader._sprite_cache[sid] = _make_tex(int(sp_d["w"]), int(sp_d["h"]))

	# 101: Small berry
	loader.base_objects[101] = {
		"object_id": 101,
		"base_name": "Gooseberry",
		"tags": {"base_name": "Gooseberry"},
		"layers": [{"sprite_id": 10, "x": 0.0, "y": 4.0, "parent": -1}],
	}
	# 102: Wide kiln
	loader.base_objects[102] = {
		"object_id": 102,
		"base_name": "Adobe Kiln",
		"tags": {"base_name": "Adobe Kiln"},
		"layers": [{"sprite_id": 11, "x": 0.0, "y": 40.0, "parent": -1}],
	}
	# 103: Tall tree (narrow trunk at bottom + wide canopy high up)
	loader.base_objects[103] = {
		"object_id": 103,
		"base_name": "Maple Tree",
		"tags": {"base_name": "Maple Tree"},
		"layers": [
			{"sprite_id": 12, "x": 0.0, "y": 32.0, "parent": -1},
			{"sprite_id": 13, "x": 0.0, "y": 140.0, "parent": -1},
		],
	}
	# 104: Container with behind_slots=true
	loader.base_objects[104] = {
		"object_id": 104,
		"base_name": "Basket",
		"tags": {"base_name": "Basket"},
		"slots": [{"x": 0.0, "y": 10.0, "parent_layer": -1, "vertical": false}],
		"layers": [
			{"sprite_id": 14, "x": 0.0, "y": 24.0, "parent": -1, "behind_slots": true},
			{"sprite_id": 15, "x": 0.0, "y": 24.0, "parent": -1, "behind_slots": false},
		],
	}
	# 201: Floor (tags.floor = true)
	loader.base_objects[201] = {
		"object_id": 201,
		"tags": {"floor": true, "base_name": "Pine Floor"},
		"layers": [{"sprite_id": 16, "x": 0.0, "y": 0.0, "parent": -1}],
	}
	# 202: Floor hugging (top-level floor_hugging = true)
	loader.base_objects[202] = {
		"object_id": 202,
		"floor_hugging": true,
		"tags": {},
		"layers": [{"sprite_id": 16, "x": 0.0, "y": 0.0, "parent": -1}],
	}
	# 203: Road (road_parent_id >= 0)
	loader.base_objects[203] = {
		"object_id": 203,
		"tags": {"road_parent_id": 500, "base_name": "Stone Road"},
		"layers": [{"sprite_id": 16, "x": 0.0, "y": 0.0, "parent": -1}],
	}
	# 204: Object with built-in multiplicative_blend shadow layer
	loader.base_objects[204] = {
		"object_id": 204,
		"tags": {"base_name": "Shaded Rock"},
		"layers": [
			{"sprite_id": 17, "x": 0.0, "y": 0.0, "parent": -1},
			{"sprite_id": 11, "x": 0.0, "y": 30.0, "parent": -1},
		],
	}
	# 301: Person (without built-in mul shadow)
	loader.base_objects[301] = {
		"object_id": 301,
		"tags": {"is_person": true, "base_name": "Person"},
		"layers": [{"sprite_id": 18, "x": 0.0, "y": 42.0, "parent": -1}],
	}
	# 302: Horse mount
	loader.base_objects[302] = {
		"object_id": 302,
		"tags": {"rideable": true, "base_name": "Horse"},
		"layers": [{"sprite_id": 19, "x": 0.0, "y": 36.0, "parent": -1}],
	}
	# 303: Tunic clothing
	loader.base_objects[303] = {
		"object_id": 303,
		"clothing": "t",
		"tags": {"base_name": "Rabbit Fur Tunic"},
		"layers": [{"sprite_id": 20, "x": 0.0, "y": 12.0, "parent": -1}],
	}
	return loader


func _is_shadow_visible(lv: LayeredObjectView) -> bool:
	var cs: Node2D = lv.get_node_or_null("ContactShadow") as Node2D
	return cs != null and cs.visible


func _run_all() -> void:
	var loader: AssetBundleLoader = _build_mock_loader()
	_test_1_ground_dual_layer_and_texture(loader)
	_test_2_non_ground_and_entity_states(loader)
	_test_3_floor_road_and_mul_exclusions(loader)
	_test_4_facing_flip_light_consistency(loader)
	_test_5_footprint_proportional_scaling(loader)
	_test_6_pool_reset_reuse_and_clear(loader)
	_test_7_stress_4000_ground_builds(loader)


func _test_1_ground_dual_layer_and_texture(loader: AssetBundleLoader) -> void:
	var lv: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv)
	lv.set_object(104, loader)
	var contained_ids: Array[int] = [101]
	lv.set_contained_items(contained_ids, loader)

	var cs: Node2D = lv.get_node_or_null("ContactShadow") as Node2D
	_assert(cs != null and cs.visible, "Dim1: ground container must mount visible ContactShadow")
	if cs == null:
		lv.queue_free()
		return
	_assert(cs.z_index < 0, "Dim1: ContactShadow z_index must be < 0, got %d" % cs.z_index)
	_assert(lv.get_child(0) == cs, "Dim1: ContactShadow must remain at child index 0 even with behind_slots & Contained")

	var ao: Sprite2D = cs.get_node_or_null("ContactAO") as Sprite2D
	var soft: Sprite2D = cs.get_node_or_null("SoftShadow") as Sprite2D
	_assert(ao != null and ao.visible, "Dim1: ContactAO must exist and be visible")
	_assert(soft != null and soft.visible, "Dim1: SoftShadow must exist and be visible")
	if ao == null or soft == null:
		lv.queue_free()
		return

	_assert(ao.modulate.a >= 0.35 and ao.modulate.a <= 0.42, "Dim1: ContactAO opacity in [0.35, 0.42], got %.3f" % ao.modulate.a)
	_assert(soft.modulate.a >= 0.16 and soft.modulate.a <= 0.22, "Dim1: SoftShadow opacity in [0.16, 0.22], got %.3f" % soft.modulate.a)
	_assert(ao.modulate.r == 1.0 and ao.modulate.g == 1.0 and ao.modulate.b == 1.0, "Dim1: ContactAO modulate.rgb must be white for BLEND_MODE_MUL")
	_assert(soft.modulate.r == 1.0 and soft.modulate.g == 1.0 and soft.modulate.b == 1.0, "Dim1: SoftShadow modulate.rgb must be white for BLEND_MODE_MUL")
	_assert(soft.position.x > 0.0 and soft.position.y > 0.0, "Dim1: SoftShadow must offset down-right, got %s" % str(soft.position))

	var mul_mat: CanvasItemMaterial = LayeredObjectView._get_mul_material()
	_assert(ao.material == mul_mat and soft.material == mul_mat, "Dim1: ContactAO and SoftShadow must reuse _get_mul_material()")
	_assert(ao.texture != null and ao.texture == soft.texture, "Dim1: ContactAO and SoftShadow must share single shadow texture")

	var img: Image = ao.texture.get_image()
	var corner: Color = img.get_pixel(0, 0)
	var edge: Color = img.get_pixel(img.get_width() - 1, img.get_height() - 1)
	var center: Color = img.get_pixel(img.get_width() / 2, img.get_height() / 2)
	_assert(corner.r >= 0.999 and corner.g >= 0.999 and corner.b >= 0.999, "Dim1: texture corner must be pure white (no black box in MUL)")
	_assert(edge.r >= 0.999 and edge.g >= 0.999 and edge.b >= 0.999, "Dim1: texture edge must be pure white (no black box in MUL)")
	var single_dark: float = 1.0 - center.r
	var stacked_dark: float = 1.0 - center.r * center.r
	_assert(single_dark >= 0.16 and single_dark <= 0.22, "Dim1: SoftShadow MUL darkening must be in [0.16, 0.22], got %.3f" % single_dark)
	_assert(stacked_dark >= 0.35 and stacked_dark <= 0.42, "Dim1: ContactAO+SoftShadow MUL darkening must be in [0.35, 0.42], got %.3f" % stacked_dark)

	var slot_view: LayeredObjectView = lv.get_slot_view(0) as LayeredObjectView
	_assert(slot_view != null and not _is_shadow_visible(slot_view), "Dim2: contained child item must NOT show contact shadow")
	lv.queue_free()


func _test_2_non_ground_and_entity_states(loader: AssetBundleLoader) -> void:
	var lv: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv)
	lv.set_object(102, loader, false, -1.0, true, false, false)
	_assert(not _is_shadow_visible(lv), "Dim2: is_worn=true must hide contact shadow")
	lv.set_object(102, loader, false, -1.0, false, true, false)
	_assert(not _is_shadow_visible(lv), "Dim2: is_held=true must hide contact shadow")
	lv.set_object(102, loader, false, -1.0, false, false, true)
	_assert(not _is_shadow_visible(lv), "Dim2: is_contained=true must hide contact shadow")
	lv.queue_free()

	var ev: EntityView = EntityView.new()
	root.add_child(ev)
	ev.update_from_delta({
		"object_id": 301,
		"age": 20.0,
		"held_object_id": 101,
		"clothing_ids": [0, 303, 0, 0, 0, 0],
		"carried_by_entity_id": 0,
		"mounted_object_id": 0,
	}, loader)
	_assert(_is_shadow_visible(ev.body_view), "Dim2: standing person body_view should show contact shadow")
	_assert(not _is_shadow_visible(ev.held_view), "Dim2: EntityView held_view must hide contact shadow")
	var tunic_v: LayeredObjectView = ev.clothing_views["t"]
	_assert(not _is_shadow_visible(tunic_v), "Dim2: EntityView worn clothing must hide contact shadow")

	# Carried baby: body_view shadow must be suppressed
	ev.update_from_delta({
		"object_id": 301,
		"age": 1.0,
		"carried_by_entity_id": 99,
		"mounted_object_id": 0,
	}, loader)
	_assert(not _is_shadow_visible(ev.body_view), "Dim2: carried baby body_view must suppress contact shadow")

	# Put down on ground: shadow restores
	ev.update_from_delta({
		"object_id": 301,
		"age": 1.0,
		"carried_by_entity_id": 0,
		"mounted_object_id": 0,
	}, loader)
	_assert(_is_shadow_visible(ev.body_view), "Dim2: uncarried baby on ground must restore contact shadow")

	# Mounted rider: rider body_view suppresses shadow while mount_view shows ground shadow
	ev.update_from_delta({
		"object_id": 301,
		"age": 20.0,
		"carried_by_entity_id": 0,
		"mounted_object_id": 302,
	}, loader)
	_assert(not _is_shadow_visible(ev.body_view), "Dim2: mounted rider body_view must suppress contact shadow")
	_assert(_is_shadow_visible(ev.mount_view), "Dim2: ground mount_view must show contact shadow")
	ev.queue_free()


func _test_3_floor_road_and_mul_exclusions(loader: AssetBundleLoader) -> void:
	var lv: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv)
	lv.set_object(201, loader)
	_assert(not _is_shadow_visible(lv), "Dim3: floor=true must hide contact shadow")
	lv.set_object(202, loader)
	_assert(not _is_shadow_visible(lv), "Dim3: floor_hugging=true must hide contact shadow")
	lv.set_object(203, loader)
	_assert(not _is_shadow_visible(lv), "Dim3: road_parent_id>=0 must hide contact shadow")
	lv.set_object(204, loader)
	_assert(not _is_shadow_visible(lv), "Dim3: object with built-in multiplicative_blend layer must hide contact shadow")
	lv.queue_free()


func _test_4_facing_flip_light_consistency(loader: AssetBundleLoader) -> void:
	var lv: LayeredObjectView = LayeredObjectView.new()
	lv.position = Vector2(200.0, 300.0)
	root.add_child(lv)
	lv.set_object(102, loader)

	var cs: Node2D = lv.get_node("ContactShadow") as Node2D
	var ao: Sprite2D = cs.get_node("ContactAO") as Sprite2D
	var soft: Sprite2D = cs.get_node("SoftShadow") as Sprite2D
	var dx_unflipped: float = soft.global_position.x - ao.global_position.x
	var dy_unflipped: float = soft.global_position.y - ao.global_position.y
	_assert(dx_unflipped > 0.0 and dy_unflipped > 0.0, "Dim4: unflipped SoftShadow must be down-right in world space")

	lv.set_facing_flipped(true)
	_assert(lv.scale.x < 0.0 and cs.scale.x < 0.0, "Dim4: ContactShadow must counter-flip when parent scale.x < 0")
	var dx_flipped: float = soft.global_position.x - ao.global_position.x
	var dy_flipped: float = soft.global_position.y - ao.global_position.y
	_assert(dx_flipped > 0.0 and dy_flipped > 0.0, "Dim4: flipped SoftShadow must STILL be down-right in world space (got %.2f, %.2f)" % [dx_flipped, dy_flipped])
	_assert(absf(dx_flipped - dx_unflipped) < 0.01, "Dim4: world-space horizontal cast offset must stay invariant across flip")

	lv.set_facing_flipped(false)
	_assert(lv.scale.x > 0.0 and cs.scale.x > 0.0, "Dim4: unflipping must restore positive ContactShadow scale.x")
	lv.queue_free()


func _test_5_footprint_proportional_scaling(loader: AssetBundleLoader) -> void:
	var lv_berry: LayeredObjectView = LayeredObjectView.new()
	var lv_kiln: LayeredObjectView = LayeredObjectView.new()
	var lv_tree: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv_berry)
	root.add_child(lv_kiln)
	root.add_child(lv_tree)
	lv_berry.set_object(101, loader)
	lv_kiln.set_object(102, loader)
	lv_tree.set_object(103, loader)

	var berry_ao_w: float = (lv_berry.get_node("ContactShadow/ContactAO") as Sprite2D).scale.x * float(LayeredObjectShadow.SHADOW_TEX_WIDTH)
	var kiln_ao_w: float = (lv_kiln.get_node("ContactShadow/ContactAO") as Sprite2D).scale.x * float(LayeredObjectShadow.SHADOW_TEX_WIDTH)
	var tree_ao_w: float = (lv_tree.get_node("ContactShadow/ContactAO") as Sprite2D).scale.x * float(LayeredObjectShadow.SHADOW_TEX_WIDTH)
	var tree_soft_w: float = (lv_tree.get_node("ContactShadow/SoftShadow") as Sprite2D).scale.x * float(LayeredObjectShadow.SHADOW_TEX_WIDTH)

	_assert(kiln_ao_w > berry_ao_w * 2.0, "Dim5: kiln ContactAO (%.2f) must be significantly wider than berry (%.2f)" % [kiln_ao_w, berry_ao_w])
	_assert(tree_ao_w < kiln_ao_w, "Dim5: tree trunk ContactAO (%.2f) must stay tight to trunk roots instead of canopy width (kiln=%.2f)" % [tree_ao_w, kiln_ao_w])
	_assert(tree_soft_w > tree_ao_w * 1.5, "Dim5: tree SoftShadow (%.2f) should reflect wider canopy cast over trunk ContactAO (%.2f)" % [tree_soft_w, tree_ao_w])

	lv_berry.queue_free()
	lv_kiln.queue_free()
	lv_tree.queue_free()


func _test_6_pool_reset_reuse_and_clear(loader: AssetBundleLoader) -> void:
	var lv: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv)
	lv.set_object(102, loader)
	var cs_before: Node2D = lv.get_node("ContactShadow") as Node2D
	var cs_id: int = cs_before.get_instance_id()
	var kiln_ao_scale_x: float = (cs_before.get_node("ContactAO") as Sprite2D).scale.x

	lv.set_object(0, null)
	_assert(not cs_before.visible, "Dim6: set_object(0, null) must hide ContactShadow")
	var ao_reset: Sprite2D = cs_before.get_node("ContactAO") as Sprite2D
	_assert(ao_reset.texture == null and ao_reset.material == null, "Dim6: reset must release texture/material refs on ContactAO")

	lv.set_object(101, loader)
	var cs_after: Node2D = lv.get_node("ContactShadow") as Node2D
	_assert(cs_after.get_instance_id() == cs_id, "Dim6: pool reuse must reuse existing ContactShadow node without recreating")
	_assert(cs_after.visible, "Dim6: ContactShadow must become visible again on new ground object")
	var berry_ao_scale_x: float = (cs_after.get_node("ContactAO") as Sprite2D).scale.x
	_assert(berry_ao_scale_x < kiln_ao_scale_x * 0.6, "Dim6: reused shadow must adopt new berry footprint without stale kiln scale")
	lv.queue_free()

	LayeredObjectView.clear_shared_materials()
	_assert(LayeredObjectShadow._shadow_tex == null, "Dim6: LayeredObjectView.clear_shared_materials() must clear _shadow_tex")


func _test_7_stress_4000_ground_builds(loader: AssetBundleLoader) -> void:
	var lv: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv)
	var t0: int = Time.get_ticks_usec()
	var shared_tex_id: int = 0
	for i: int in range(4000):
		var oid: int = 101 if (i % 3 == 0) else (102 if (i % 3 == 1) else 103)
		lv.set_object(oid, loader, true)
		var ao: Sprite2D = lv.get_node("ContactShadow/ContactAO") as Sprite2D
		if i == 0:
			shared_tex_id = ao.texture.get_instance_id()
		elif ao.texture.get_instance_id() != shared_tex_id:
			_assert(false, "Dim7: shadow texture must remain a single shared instance across all 4000 builds")
			break
	var elapsed_ms: float = float(Time.get_ticks_usec() - t0) / 1000.0
	_assert(shared_tex_id != 0, "Dim7: shared shadow texture must be created")
	_assert(elapsed_ms < 2500.0, "Dim7: 4000 ground object builds must stay lightweight, took %.1f ms" % elapsed_ms)
	print("INFO: 4000 ground builds with contact shadow completed in %.1f ms (shared_tex_id=%d)" % [elapsed_ms, shared_tex_id])
	lv.queue_free()
