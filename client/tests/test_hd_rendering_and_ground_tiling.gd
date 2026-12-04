extends SceneTree
## Headless verification for Section 4: 2x HD rendering, ground tiling decoupling,
## fallback sprite parity, mipmap generation/filtering, and atlas VRAM stats.

var _passed: int = 0
var _failed: int = 0


func _init() -> void:
	_run_all()
	if _failed > 0:
		push_error("HD_RENDERING_TESTS_FAILED (%d passed, %d failed)" % [_passed, _failed])
		quit(1)
		return
	print("HD_RENDERING_AND_GROUND_TILING_OK (%d/%d)" % [_passed, _passed])
	quit(0)


func _assert_true(cond: bool, msg: String) -> void:
	if cond:
		_passed += 1
	else:
		_failed += 1
		push_error("ASSERT FAILED: " + msg)


func _assert_approx(a: float, b: float, eps: float, msg: String) -> void:
	_assert_true(absf(a - b) <= eps, "%s (got %.4f, expected %.4f)" % [msg, a, b])


func _write_png(path: String, w: int, h: int, col: Color) -> void:
	var img: Image = Image.create(w, h, false, Image.FORMAT_RGBA8)
	img.fill(col)
	var err: Error = img.save_png(path)
	_assert_true(err == OK, "save_png must succeed for %s" % path)


func _make_tmp_dir(tag: String) -> String:
	var dir_path: String = "user://test_hd_render_%s_%d" % [tag, Time.get_ticks_usec()]
	var _mk: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(dir_path))
	var _mk_g: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(dir_path.path_join("ground")))
	var _mk_a: Error = DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(dir_path.path_join("atlases")))
	return ProjectSettings.globalize_path(dir_path)


func _make_loader(assets_root: String) -> AssetBundleLoader:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader._assets_root = assets_root
	loader.loaded = true
	loader.catalog_generation = 1
	return loader


func _run_all() -> void:
	_test_item1_ground_tiling_decoupled()
	_test_item1_manifest_tile_span_override()
	_test_item2_fallback_sprite_tiling()
	_test_item3_mipmap_generation_and_filtering()
	_test_item4_lazy_loading_and_vram_stats()


func _test_item1_ground_tiling_decoupled() -> void:
	AssetTextureStore.clear_manifest_cache()
	var tmp: String = _make_tmp_dir("tiling")
	_write_png(tmp.path_join("ground/g512.png"), 512, 512, Color(0.2, 0.6, 0.2, 1.0))
	_write_png(tmp.path_join("ground/g1024.png"), 1024, 1024, Color(0.3, 0.7, 0.3, 1.0))
	_write_png(tmp.path_join("ground/g256.png"), 256, 256, Color(0.4, 0.5, 0.2, 1.0))
	_write_png(tmp.path_join("ground/g128.png"), 128, 128, Color(0.5, 0.5, 0.5, 1.0))

	var loader: AssetBundleLoader = _make_loader(tmp)
	loader.ground_textures = {
		0: "ground/g512.png",
		1: "ground/g1024.png",
		2: "ground/g256.png",
		3: "ground/g128.png",
		4: "ground/g1024.png",
		5: "ground/g512.png",
		# biome 6 intentionally missing -> 32x32 fallback placeholder
	}

	var holder: Node2D = Node2D.new()
	root.add_child(holder)
	var gr: GroundRenderer = GroundRenderer.new()
	gr.configure(holder)
	var grid: PackedByteArray = PackedByteArray()
	var _rz: int = grid.resize(GroundRenderer.BIOME_GRID_BYTES)
	grid.fill(1)
	var _upd: bool = gr.update_chunk(Vector2i(0, 0), grid, [], loader)
	var _fl: int = gr.flush_dirty_halos(loader)

	_assert_approx(gr._repeat_a.x, 4.0, 0.001, "512x512 ground must tile across 4.0 tiles")
	_assert_approx(gr._repeat_a.y, 4.0, 0.001, "1024x1024 2x HD ground must tile across 4.0 tiles (not 8.0)")
	_assert_approx(gr._repeat_a.z, 4.0, 0.001, "256x256 ground must tile across 4.0 tiles")
	_assert_approx(gr._repeat_a.w, 1.0, 0.001, "128x128 small placeholder must keep 1.0 tile span")
	_assert_approx(gr._repeat_b.x, 4.0, 0.001, "biome 4 1024x1024 ground must tile across 4.0 tiles")
	_assert_approx(gr._repeat_b.y, 4.0, 0.001, "biome 5 512x512 ground must tile across 4.0 tiles")
	_assert_approx(gr._repeat_b.z, 1.0, 0.001, "missing biome 6 32x32 fallback must keep 1.0 tile span")

	gr.clear()
	holder.queue_free()


func _test_item1_manifest_tile_span_override() -> void:
	AssetTextureStore.clear_manifest_cache()
	var tmp_scalar: String = _make_tmp_dir("manifest_scalar")
	_write_png(tmp_scalar.path_join("ground/g1024.png"), 1024, 1024, Color(0.2, 0.5, 0.2, 1.0))
	var f1: FileAccess = FileAccess.open(tmp_scalar.path_join("manifest.json"), FileAccess.WRITE)
	f1.store_string('{"tile_span": 6.0}')
	f1.close()

	var loader1: AssetBundleLoader = _make_loader(tmp_scalar)
	loader1.ground_textures = {0: "ground/g1024.png"}
	var tex1: Texture2D = loader1.get_ground_texture(0)
	_assert_approx(
		AssetTextureStore.get_ground_tile_span(loader1, 0, tex1),
		6.0,
		0.001,
		"manifest.json scalar tile_span must override default 4.0"
	)

	var tmp_map: String = _make_tmp_dir("manifest_map")
	_write_png(tmp_map.path_join("ground/g1024.png"), 1024, 1024, Color(0.2, 0.5, 0.2, 1.0))
	var f2: FileAccess = FileAccess.open(tmp_map.path_join("manifest.json"), FileAccess.WRITE)
	f2.store_string('{"ground": {"tile_span": {"0": 8.0, "1": 2.0}}}')
	f2.close()

	var loader2: AssetBundleLoader = _make_loader(tmp_map)
	loader2.ground_textures = {
		0: "ground/g1024.png",
		1: "ground/g1024.png",
		2: {"path": "ground/g1024.png", "tile_span": 5.0},
	}
	var tex2: Texture2D = loader2.get_ground_texture(0)
	_assert_approx(AssetTextureStore.get_ground_tile_span(loader2, 0, tex2), 8.0, 0.001, "per-biome manifest tile_span[0] = 8.0")
	_assert_approx(AssetTextureStore.get_ground_tile_span(loader2, 1, tex2), 2.0, 0.001, "per-biome manifest tile_span[1] = 2.0")
	_assert_approx(AssetTextureStore.get_ground_tile_span(loader2, 2, tex2), 5.0, 0.001, "inline ground_textures dict tile_span = 5.0")


func _test_item2_fallback_sprite_tiling() -> void:
	AssetTextureStore.clear_manifest_cache()
	var tmp: String = _make_tmp_dir("fallback")
	_write_png(tmp.path_join("ground/g512.png"), 512, 512, Color(0.1, 0.4, 0.1, 1.0))
	_write_png(tmp.path_join("ground/g1024.png"), 1024, 1024, Color(0.2, 0.6, 0.2, 1.0))
	_write_png(tmp.path_join("ground/g64.png"), 64, 64, Color(0.4, 0.4, 0.4, 1.0))

	var loader: AssetBundleLoader = _make_loader(tmp)
	loader.ground_textures = {
		0: "ground/g512.png",
		1: "ground/g1024.png",
		2: "ground/g64.png",
		3: {"path": "ground/g1024.png", "tile_span": 8.0},
	}

	var sp: Sprite2D = Sprite2D.new()
	root.add_child(sp)
	var chunk_world_px: float = GroundRendererShader.TILE_SIZE * float(GroundRendererShader.CHUNK_SIZE)

	# 512x512 -> px_x = 128, region = 4096, scale = 48/128 = 0.375
	var g0: PackedByteArray = PackedByteArray([0])
	GroundRendererShader.apply_fallback_sprite(sp, g0, loader)
	_assert_approx(sp.region_rect.size.x, 4096.0, 0.01, "fallback 512x512 region_rect.w = 128*32 = 4096")
	_assert_approx(sp.scale.x, 48.0 / 128.0, 0.0001, "fallback 512x512 scale.x = 48/128")
	_assert_approx(sp.region_rect.size.x * sp.scale.x, chunk_world_px, 0.01, "fallback 512x512 covers exact 32-tile chunk")
	_assert_true(sp.texture_filter == CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS, "fallback sprite enables LINEAR_WITH_MIPMAPS")

	# 1024x1024 -> px_x = 256, region = 8192, scale = 48/256 = 0.1875 (8 repeats / 32 tiles = 4 tiles per repeat)
	var g1: PackedByteArray = PackedByteArray([1])
	GroundRendererShader.apply_fallback_sprite(sp, g1, loader)
	_assert_approx(sp.region_rect.size.x, 8192.0, 0.01, "fallback 1024x1024 region_rect.w = 256*32 = 8192")
	_assert_approx(sp.region_rect.size.y, 8192.0, 0.01, "fallback 1024x1024 region_rect.h = 256*32 = 8192")
	_assert_approx(sp.scale.x, 48.0 / 256.0, 0.0001, "fallback 1024x1024 scale.x = 48/256 (not doubled)")
	_assert_approx(sp.scale.y, 48.0 / 256.0, 0.0001, "fallback 1024x1024 scale.y = 48/256 (not doubled)")
	_assert_approx(sp.region_rect.size.x * sp.scale.x, chunk_world_px, 0.01, "fallback 1024x1024 covers exact 32-tile chunk")

	# 64x64 small placeholder -> px_x = 64, region = 2048, scale = 48/64 = 0.75
	var g2: PackedByteArray = PackedByteArray([2])
	GroundRendererShader.apply_fallback_sprite(sp, g2, loader)
	_assert_approx(sp.region_rect.size.x, 2048.0, 0.01, "fallback 64x64 placeholder region_rect.w = 64*32 = 2048")
	_assert_approx(sp.scale.x, 48.0 / 64.0, 0.0001, "fallback 64x64 placeholder scale.x = 48/64")

	# Manifest/inline tile_span = 8.0 on 1024x1024 -> px_x = 128
	var g3: PackedByteArray = PackedByteArray([3])
	GroundRendererShader.apply_fallback_sprite(sp, g3, loader)
	_assert_approx(sp.region_rect.size.x, 4096.0, 0.01, "fallback tile_span=8 override on 1024x1024 gives px_x=128")
	_assert_approx(sp.scale.x, 48.0 / 128.0, 0.0001, "fallback tile_span=8 override scale.x = 48/128")

	sp.queue_free()


func _test_item3_mipmap_generation_and_filtering() -> void:
	var tmp: String = _make_tmp_dir("mipmaps")
	_write_png(tmp.path_join("ground/hd.png"), 1024, 1024, Color(0.3, 0.5, 0.7, 1.0))
	_write_png(tmp.path_join("atlases/page_0.png"), 512, 512, Color(0.8, 0.2, 0.2, 1.0))
	_write_png(tmp.path_join("atlases/tiny_1x1.png"), 1, 1, Color(1.0, 1.0, 1.0, 1.0))

	# 1. PNG textures have mipmaps generated cleanly
	var hd_tex: Texture2D = AssetTextureStore.load_png_texture(tmp, "ground/hd.png")
	_assert_true(hd_tex is ImageTexture, "1024x1024 ground loads as ImageTexture")
	if hd_tex is ImageTexture:
		var hd_img: Image = (hd_tex as ImageTexture).get_image()
		_assert_true(hd_img != null and hd_img.has_mipmaps(), "1024x1024 ground ImageTexture must have mipmaps")

	var atlas_tex: Texture2D = AssetTextureStore.load_png_texture(tmp, "atlases/page_0.png")
	_assert_true(atlas_tex is ImageTexture, "512x512 atlas page loads as ImageTexture")
	if atlas_tex is ImageTexture:
		var atlas_img: Image = (atlas_tex as ImageTexture).get_image()
		_assert_true(atlas_img != null and atlas_img.has_mipmaps(), "512x512 atlas ImageTexture must have mipmaps")

	# Edge cases: 1x1, null, empty Image must not error
	var tiny_tex: Texture2D = AssetTextureStore.load_png_texture(tmp, "atlases/tiny_1x1.png")
	_assert_true(tiny_tex != null and tiny_tex.get_size() == Vector2(1.0, 1.0), "1x1 PNG loads safely without mipmap error")
	_assert_true(AssetTextureStore.create_mipmapped_image_texture(null) == null, "null Image returns null safely")
	_assert_true(AssetTextureStore.create_mipmapped_image_texture(Image.new()) == null, "empty Image returns null safely")

	# 2. Ground shader samplers use filter_linear_mipmap
	for bi: int in range(GroundRendererShader.BIOME_COUNT):
		var decl: String = "uniform sampler2D ground_%d : repeat_enable, filter_linear_mipmap;" % bi
		_assert_true(
			GroundRendererShader.GROUND_SHADER_CODE.find(decl) != -1,
			"ground shader must declare filter_linear_mipmap for ground_%d" % bi
		)
	_assert_true(
		GroundRendererShader.GROUND_SHADER_CODE.find("filter_linear;") == -1,
		"ground shader must not leave non-mipmapped filter_linear samplers"
	)

	# 3. LayeredObjectView & LayeredObjectSlots set TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	var lv: LayeredObjectView = LayeredObjectView.new()
	root.add_child(lv)
	var lsp: Sprite2D = lv._acquire_layer_sprite(0)
	_assert_true(
		lsp.texture_filter == CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS,
		"LayeredObjectView layer sprite must enable LINEAR_WITH_MIPMAPS"
	)
	var loader: AssetBundleLoader = _make_loader(tmp)
	var fb_sp: Sprite2D = LayeredObjectSlots.apply_fallback_sprite(lv, null, 42, loader)
	_assert_true(
		fb_sp != null and fb_sp.texture_filter == CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS,
		"LayeredObjectSlots fallback sprite must enable LINEAR_WITH_MIPMAPS"
	)
	lv.queue_free()


func _test_item4_lazy_loading_and_vram_stats() -> void:
	var tmp: String = _make_tmp_dir("vram")
	_write_png(tmp.path_join("atlases/page_0.png"), 512, 512, Color(0.1, 0.2, 0.3, 1.0))
	_write_png(tmp.path_join("atlases/page_1.png"), 512, 512, Color(0.3, 0.2, 0.1, 1.0))
	_write_png(tmp.path_join("ground/g0.png"), 1024, 1024, Color(0.2, 0.7, 0.2, 1.0))

	var loader: AssetBundleLoader = _make_loader(tmp)
	loader.atlas_pages = ["atlases/page_0.png", "atlases/page_1.png"]
	loader.atlas_entries = {
		100: {"atlas_index": 0, "x": 0, "y": 0, "width": 64, "height": 64},
	}
	loader.ground_textures = {0: "ground/g0.png"}

	# Before any texture access: 0 pages loaded (verifies lazy loading)
	var stats0: Dictionary = AssetTextureStore.get_vram_stats(loader)
	_assert_true(int(stats0["atlas_pages_total"]) == 2, "VRAM stats reports 2 total atlas pages")
	_assert_true(int(stats0["atlas_pages_loaded"]) == 0, "atlas pages are lazily loaded (0 initially)")
	_assert_true(int(stats0["total_estimated_vram_bytes"]) == 0, "0 VRAM before texture access")

	# Trigger lazy load of page 0 + ground 0
	var stex: Texture2D = loader.get_sprite_texture(100)
	var gtex: Texture2D = loader.get_ground_texture(0)
	_assert_true(stex != null and gtex != null, "lazy sprite and ground texture load succeeded")

	var stats1: Dictionary = AssetTextureStore.get_vram_stats(loader)
	var expected_atlas: int = int((512 * 512 * 4 * 4) / 3)
	var expected_ground: int = int((1024 * 1024 * 4 * 4) / 3)
	_assert_true(int(stats1["atlas_pages_loaded"]) == 1, "only accessed atlas page 0 is loaded (page 1 stays unloaded)")
	_assert_true(int(stats1["ground_textures_loaded"]) == 1, "1 ground texture loaded")
	_assert_true(int(stats1["atlas_vram_bytes"]) == expected_atlas, "atlas VRAM estimate includes 4/3 mipmap chain")
	_assert_true(int(stats1["ground_vram_bytes"]) == expected_ground, "ground VRAM estimate includes 4/3 mipmap chain")
	_assert_true(
		int(stats1["total_estimated_vram_bytes"]) == expected_atlas + expected_ground,
		"total VRAM estimate equals atlas + ground bytes"
	)
