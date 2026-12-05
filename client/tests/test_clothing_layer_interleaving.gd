extends SceneTree
## Regression test for anatomical clothing & held-item layer interleaving across character archetypes and ages.

const Helper = preload("res://tests/_helper_r2_render_audio.gd")

var _failures: Array[String] = []


func _assert_true(cond: bool, msg: String) -> void:
	if not cond:
		_failures.append(msg)


func _build_character_def(oid: int, body_idx: int, arm_start: int, head_idx: int, has_back_hair_before_body: bool) -> Dictionary:
	var layers: Array = []
	var total: int = head_idx + 3
	for i: int in range(total):
		var sid: int = 10
		var py: float = 40.0
		var invis_h: bool = false
		if has_back_hair_before_body and i == 0:
			sid = 11
			py = 120.0
		elif i == 2:
			sid = 12  # front foot
			py = 5.0
		elif i == 3:
			sid = 13  # back foot
			py = 5.0
		elif i == body_idx:
			sid = 53  # BodyWhite
			py = 55.0
		elif i == arm_start:
			sid = 65  # ArmFront upper
			py = 109.0
		elif i == arm_start + 1:
			sid = 66  # ArmFront forearm
			py = 87.0
		elif i == arm_start + 2:
			sid = 67  # ArmFront hand
			py = 65.0
			invis_h = true
		elif i == head_idx:
			sid = 54  # HeadWhite
			py = 122.0
		elif i == head_idx + 1:
			sid = 14  # Eyes/Mouth
			py = 135.0
		elif i == head_idx + 2:
			sid = 15  # FrontHair
			py = 145.0
		layers.append({
			"sprite_id": sid,
			"x": 0.0,
			"y": py,
			"rot": 0.0,
			"h_flip": false,
			"r": 1.0,
			"g": 1.0,
			"b": 1.0,
			"age_start": -1.0,
			"age_end": -1.0,
			"parent": -1,
			"invis_holding": invis_h,
			"invis_worn": 0,
			"behind_slots": false,
			"behind_player": false,
			"additive_blend": false,
		})
	return {
		"id": oid,
		"name": "Char_%d" % oid,
		"person": 3,
		"clothing": "n",
		"clothing_offset_x": 0.0,
		"clothing_offset_y": 0.0,
		"held_offset_x": 0.0,
		"held_offset_y": 0.0,
		"head_indices": [head_idx],
		"body_indices": [body_idx],
		"front_foot_indices": [2],
		"back_foot_indices": [3],
		"layers": layers,
		"slots": [],
		"tags": {},
	}


func _build_cloth_def(oid: int, code: String, oy: float) -> Dictionary:
	return {
		"id": oid,
		"name": "Cloth_%s_%d" % [code, oid],
		"clothing": code,
		"clothing_offset_x": 0.0,
		"clothing_offset_y": oy,
		"held_offset_x": 0.0,
		"held_offset_y": 0.0,
		"layers": [{
			"sprite_id": 20,
			"x": 0.0,
			"y": 0.0,
			"rot": 0.0,
			"h_flip": false,
			"r": 1.0,
			"g": 1.0,
			"b": 1.0,
			"age_start": -1.0,
			"age_end": -1.0,
			"parent": -1,
			"invis_holding": false,
			"invis_worn": 0,
			"behind_slots": false,
			"behind_player": false,
			"additive_blend": false,
		}],
		"slots": [],
		"tags": {},
	}


func _make_loader(assets_dir: String) -> AssetBundleLoader:
	var sprites_dir: String = assets_dir.path_join("sprites")
	DirAccess.make_dir_recursive_absolute(sprites_dir)
	var sprite_ids: Array[int] = [10, 11, 12, 13, 14, 15, 20, 53, 54, 65, 66, 67]
	var sprites_meta: Dictionary = {}
	for sid: int in sprite_ids:
		Helper.write_bytes(sprites_dir.path_join("%d.png" % sid), Helper.make_png_bytes(16, 16, Color(0.8, 0.5, 0.3, 1.0)))
		var tag_name: String = "Part"
		if sid == 53:
			tag_name = "BodyWhite"
		elif sid == 54:
			tag_name = "HeadWhite"
		elif sid in [65, 66, 67]:
			tag_name = "ArmFront"
		sprites_meta[sid] = {
			"path": "sprites/%d.png" % sid,
			"tag": tag_name,
			"center_anchor_x": 0.0,
			"center_anchor_y": 0.0,
			"multiplicative_blend": false,
			"hd_scale": 1.0,
		}

	var objects_dict: Dictionary = {
		# Standard Female (like #1009 Female011 C)
		1009: _build_character_def(1009, 6, 9, 13, false),
		# BackHair before body (like #1007 Female009 D)
		1007: _build_character_def(1007, 8, 12, 17, true),
		# Male with back hair between body and head (like #3078 Male019 A)
		3078: _build_character_def(3078, 6, 10, 18, false),
		# Clothing items (h, t, b, s, s2, p) + held item
		501: _build_cloth_def(501, "h", 62.0),
		502: _build_cloth_def(502, "t", 62.0),
		503: _build_cloth_def(503, "b", 12.0),
		504: _build_cloth_def(504, "s", 40.0),
		505: _build_cloth_def(505, "p", 72.0),
		506: _build_cloth_def(506, "n", 0.0),
	}

	var atlas_entries: Dictionary = {}
	for sid: int in sprite_ids:
		atlas_entries[sid] = {"atlas_index": 0, "x": 0, "y": 0, "width": 16, "height": 16, "scale": 1.0}
	var catalog: Dictionary = {
		"schema_version": GeneratedProtocol.ASSET_SCHEMA_VERSION,
		"data_version": 2026,
		"atlas_pages": ["sprites/atlas_0.png"],
		"atlas_entries": atlas_entries,
		"sprites": sprites_meta,
		"base_objects": objects_dict,
		"sounds": {},
	}
	var cat_path: String = assets_dir.path_join("client_catalog.msgpack")
	var f: FileAccess = FileAccess.open(cat_path, FileAccess.WRITE)
	var enc: MsgPack.EncodeResult = MsgPack.encode(catalog)
	f.store_buffer(enc.bytes)
	f.close()

	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var res: Dictionary = loader.load_catalog(cat_path, assets_dir)
	_assert_true(bool(res.get("ok", false)), "Catalog failed to load: %s" % str(res))
	return loader


func _verify_character(loader: AssetBundleLoader, oid: int, body_idx: int, arm_start: int, head_idx: int) -> void:
	var ev: EntityView = EntityView.new()
	root.add_child(ev)
	for facing: int in [1, -1]:
		ev.update_from_delta({
			"entity_id": oid,
			"object_id": oid,
			"age": 25.0,
			"facing": facing,
			"held_object_id": 506,
			"clothing_ids": [501, 502, 503, 504, 504, 505],
		}, loader)

		var bv: LayeredObjectView = ev.body_view
		var front_foot_sp: Sprite2D = bv.get_layer_sprite_by_source_index(2)
		var back_foot_sp: Sprite2D = bv.get_layer_sprite_by_source_index(3)
		var body_sp: Sprite2D = bv.get_layer_sprite_by_source_index(body_idx)
		var arm_sp: Sprite2D = bv.get_layer_sprite_by_source_index(arm_start)
		var hand_sp: Sprite2D = bv.get_layer_sprite_by_source_index(arm_start + 2)
		var head_sp: Sprite2D = bv.get_layer_sprite_by_source_index(head_idx)
		var hair_sp: Sprite2D = bv.get_layer_sprite_by_source_index(head_idx + 2)

		var c_s: LayeredObjectView = ev.clothing_views["s"]
		var c_s2: LayeredObjectView = ev.clothing_views["s2"]
		var c_b: LayeredObjectView = ev.clothing_views["b"]
		var c_t: LayeredObjectView = ev.clothing_views["t"]
		var c_p: LayeredObjectView = ev.clothing_views["p"]
		var c_h: LayeredObjectView = ev.clothing_views["h"]
		var held: LayeredObjectView = ev.held_view

		var tag: String = "OID=%d facing=%d" % [oid, facing]
		_assert_true(c_t.get_parent() == bv and held.get_parent() == bv, "%s: clothing & held must be children of body_view" % tag)
		_assert_true(front_foot_sp.get_index() < c_s.get_index(), "%s: front shoe must draw after front foot" % tag)
		_assert_true(back_foot_sp.get_index() < c_s2.get_index(), "%s: back shoe must draw after back foot" % tag)
		_assert_true(body_sp.get_index() < c_b.get_index(), "%s: bottom must draw after body" % tag)
		_assert_true(c_b.get_index() < c_t.get_index(), "%s: tunic must draw after bottom" % tag)
		_assert_true(c_t.get_index() < c_p.get_index(), "%s: backpack/cloak must draw after tunic" % tag)
		_assert_true(c_p.get_index() < arm_sp.get_index(), "%s: front arm must draw IN FRONT OF bottom/tunic/backpack" % tag)
		_assert_true(c_t.get_index() < head_sp.get_index(), "%s: head/chin must draw IN FRONT OF tunic collar" % tag)
		_assert_true(hand_sp.get_index() < held.get_index() and held.get_index() < head_sp.get_index(), "%s: held item must draw after front hand and before head" % tag)
		_assert_true(hair_sp.get_index() < c_h.get_index(), "%s: hat must draw after head & front hair" % tag)
		_assert_true(bv.z_index == 0 and c_t.z_index == 0 and c_h.z_index == 0 and held.z_index == 0, "%s: z_index must remain 0 for Y-sort safety" % tag)

		# Verify effective global flip matches facing
		var want_neg: bool = facing < 0
		_assert_true((c_t.get_global_transform().x.x < 0.0) == want_neg, "%s: tunic global flip mismatch" % tag)
		_assert_true((held.get_global_transform().x.x < 0.0) == want_neg, "%s: held global flip mismatch" % tag)

		# Verify no redundant facing_sync_count churn on repeated position sync
		var sync_before: int = c_t.facing_sync_count
		ev._sync_clothing_positions(facing < 0)
		_assert_true(c_t.facing_sync_count == sync_before, "%s: repeated sync_clothing_positions must not churn facing_sync_count" % tag)
	ev.queue_free()


func _initialize() -> void:
	var assets_dir: String = Helper.make_test_assets_dir("clothing_interleave")
	var loader: AssetBundleLoader = _make_loader(assets_dir)
	_verify_character(loader, 1009, 6, 9, 13)
	_verify_character(loader, 1007, 8, 12, 17)
	_verify_character(loader, 3078, 6, 10, 18)

	if _failures.is_empty():
		print("CLOTHING_LAYER_INTERLEAVING_OK")
		quit(0)
	else:
		for msg: String in _failures:
			push_error(msg)
		quit(1)
