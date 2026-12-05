extends SceneTree
## Headless verification for Phase 3B-1.5:
## - SpriteMeta center_anchor_x/y + multiplicative/additive CanvasItemMaterial + pool reset
## - 12+ layer z_index == 0, 1:1 source index + Rest Pose cache, age_start/age_end filtering
## - Real ChunkDeltaBatch biome_quads/biome_grid GroundRenderer 1-sprite-per-chunk tiling, null-loader guard, facing scale preservation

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
	var assets_root: String = ""
	var chunk_batch_path: String = ""
	for i: int in range(args.size()):
		if args[i] == "--catalog" and i + 1 < args.size():
			cat_path = args[i + 1]
		elif args[i] == "--assets-root" and i + 1 < args.size():
			assets_root = args[i + 1]
		elif args[i] == "--chunk-batch" and i + 1 < args.size():
			chunk_batch_path = args[i + 1]

	if cat_path == "":
		printerr("Usage: godot --headless --path client --script res://tests/test_phase3b1_rendering.gd -- --catalog <path> --assets-root <dir> --chunk-batch <path>")
		printerr("Hint: run via pytest wrapper: env -u PYTHONPATH uv run --no-sync pytest -v tests/golden/test_godot_phase3b1_rendering.py")
		return false

	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var res: Dictionary = loader.load_catalog(cat_path, assets_root)
	if not bool(res.get("ok", false)):
		push_error("load_catalog failed: " + str(res))
		return false

	# 1. Public get_sprite_texture(), get_sprite_meta(), and zero-size AtlasEntry guard
	if not (loader.get_sprite_texture(10) is AtlasTexture):
		push_error("get_sprite_texture(10) expected AtlasTexture")
		return false
	if loader.get_sprite_texture(13) != null:
		push_error("Zero-size AtlasEntry 13 should return null")
		return false
	if loader.get_sprite_meta(10).get("multiplicative_blend", false) != true:
		push_error("get_sprite_meta(10) missing multiplicative_blend")
		return false

	# 2. Null loader must not poison object_id cache
	var lv: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv)
	lv.set_object(1001, null)
	lv.set_object(1001, loader)
	if lv.get_active_layer_count() != 3:
		push_error("Null-loader recovery failed, active=%d" % lv.get_active_layer_count())
		return false

	# 3. Anchor offsets & blend modes (10: anchor=(3,-4), h_flip=true, mul; 11: anchor=(2,5), h_flip=false, add)
	var l0: Sprite2D = lv.get_layer_sprite_by_source_index(0)
	var l1: Sprite2D = lv.get_layer_sprite_by_source_index(1)
	if l0 == null or l0.offset.distance_to(Vector2(3.0, 4.0)) > 0.01:
		push_error("Layer 0 anchor offset mismatch: " + str(l0.offset if l0 else Vector2.ZERO))
		return false
	if not (l0.material is CanvasItemMaterial) or (l0.material as CanvasItemMaterial).blend_mode != CanvasItemMaterial.BLEND_MODE_MUL:
		push_error("Layer 0 expected BLEND_MODE_MUL")
		return false
	if l1 == null or l1.offset.distance_to(Vector2(-2.0, -5.0)) > 0.01:
		push_error("Layer 1 anchor offset mismatch: " + str(l1.offset if l1 else Vector2.ZERO))
		return false
	if not (l1.material is CanvasItemMaterial) or (l1.material as CanvasItemMaterial).blend_mode != CanvasItemMaterial.BLEND_MODE_ADD:
		push_error("Layer 1 expected BLEND_MODE_ADD")
		return false

	# 4. Pool reuse resets offset & material cleanly on normal object 1003
	lv.set_object(1003, loader)
	var l1003: Sprite2D = lv.get_layer_sprite_by_source_index(0)
	if l1003 == null or l1003.offset != Vector2.ZERO or l1003.material != null:
		push_error("Pool reuse did not reset offset/material")
		return false

	# 5. Dummy 2001 hides source index 0, preserves source index 1 & rest pose
	lv.set_object(2001, loader)
	if lv.get_layer_sprite_by_source_index(0) != null or lv.get_layer_sprite_by_source_index(1) == null:
		push_error("Dummy 2001 source index mapping mismatch")
		return false
	var rp1: Dictionary = lv.get_layer_rest_pose(1)
	if not rp1.has("position") or not rp1.has("rotation") or not rp1.has("modulate") or not rp1.has("scale"):
		push_error("Rest pose missing keys")
		return false

	# 6. 12-layer object z_index == 0 + unmapped fallback + facing scale preservation
	lv.set_object(1002, loader)
	if lv.get_active_layer_count() != 12:
		push_error("Expected 12 active layers for 1002")
		return false
	for idx: int in range(12):
		if lv.get_layer_sprite(idx).z_index != 0:
			push_error("Layer z_index must remain 0")
			return false
	lv.set_object(9999, loader)
	if lv.get_active_layer_count() != 0 or lv._fallback_sprite == null or not lv._fallback_sprite.visible:
		push_error("Fallback sprite not visible for 9999")
		return false
	lv.scale = Vector2(0.6, 0.6)
	lv.set_facing_flipped(true)
	if absf(lv.scale.x + 0.6) > 0.001:
		push_error("set_facing_flipped overwrote scale magnitude: " + str(lv.scale))
		return false

	# 7. Age-filtered person object 1004
	lv.set_object(1004, loader, false, 5.0)
	if lv.get_layer_sprite_by_source_index(0) == null or lv.get_layer_sprite_by_source_index(1) != null:
		push_error("Age 5.0 should only show layer 0")
		return false
	lv.set_object(1004, loader, false, 25.0)
	if lv.get_layer_sprite_by_source_index(0) != null or lv.get_layer_sprite_by_source_index(1) == null:
		push_error("Age 25.0 should only show layer 1")
		return false

	# 8. Real server ChunkDeltaBatch GroundRenderer 1-sprite-per-chunk + clear_world()
	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	root.add_child(wv)
	var batch_bytes: PackedByteArray = FileAccess.get_file_as_bytes(chunk_batch_path)
	var dec: MsgPack.DecodeResult = MsgPack.decode(batch_bytes)
	if not dec.ok or not (dec.value is Dictionary):
		push_error("Failed to decode chunk_batch")
		return false
	var chunk_dict: Dictionary = dec.value
	wv.apply_chunk_delta(chunk_dict)
	if wv._ground_renderer.get_chunk_count() != 1:
		push_error("Expected 1 ground chunk sprite, got %d" % wv._ground_renderer.get_chunk_count())
		return false
	wv.clear_world()
	if wv._ground_renderer.get_chunk_count() != 0 or wv._camera.position != Vector2.ZERO:
		push_error("clear_world() did not reset ground chunks/camera")
		return false

	wv.free()
	lv.free()
	print("PHASE3B1_RENDERING_OK")
	return true
