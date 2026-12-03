class_name GroundRenderer
extends RefCounted
## Per-chunk (32x32) ground renderer using a single Sprite2D + GL Compatibility fragment shader.
## Uses a 34x34 R8 index texture (32x32 interior + 1-tile neighbor halo) to eliminate 32-tile seams.
## Consumes ChunkDeltaBatch.biome_grid (1024-byte R8) or expands legacy biome_quads (4 quadrants).

const CHUNK_SIZE: int = 32
const HALO_SIZE: int = CHUNK_SIZE + 2
const QUAD_SIZE: int = 16
const TILE_SIZE: float = 48.0
const BIOME_GRID_BYTES: int = CHUNK_SIZE * CHUNK_SIZE
const BIOME_COUNT: int = 7
const MAX_HALO_REBUILDS_PER_FRAME: int = 2
const GROUND_SHADER_CODE: String = GroundRendererShader.GROUND_SHADER_CODE

var _ground_layer: Node2D = null
var _shader: Shader = null
var _shader_ready: bool = false
var _ground_textures: Array[Texture2D] = []
var _repeat_a: Vector4 = Vector4(4.0, 4.0, 4.0, 4.0)
var _repeat_b: Vector4 = Vector4(4.0, 4.0, 4.0, 4.0)
var _cached_loader_id: int = 0
var _cached_loader_gen: int = -1
var _cached_loader_was_loaded: bool = false
var _last_loader: AssetBundleLoader = null
var halo_upload_count: int = 0

var _chunk_sprites: Dictionary = {}
var _chunk_textures: Dictionary = {}
var _chunk_grids: Dictionary = {}
var _dirty_halos: Dictionary = {}
var _halo_scratch_buf: PackedByteArray = PackedByteArray()
var _halo_scratch_img: Image = null
var _processed_dirty_keys_buf: Array[Vector2i] = []


func configure(ground_layer: Node2D) -> void:
	_ground_layer = ground_layer
	if _shader == null:
		_shader = Shader.new()
		_shader.code = GROUND_SHADER_CODE
		_shader_ready = _shader != null and _shader.code != ""


func is_shader_enabled() -> bool:
	return _shader_ready and _shader != null


func get_chunk_count() -> int:
	return _chunk_sprites.size()


func get_dirty_halo_count() -> int:
	return _dirty_halos.size()


func has_chunk(chunk_key: Vector2i) -> bool:
	return _chunk_sprites.has(chunk_key)


func get_chunk_biome_at(chunk_key: Vector2i, lx: int, ly: int) -> int:
	if lx < 0 or lx >= CHUNK_SIZE or ly < 0 or ly >= CHUNK_SIZE:
		return -1
	if not _chunk_grids.has(chunk_key):
		return -1
	var grid_v: Variant = _chunk_grids[chunk_key]
	if grid_v is PackedByteArray:
		var grid: PackedByteArray = grid_v
		var idx: int = ly * CHUNK_SIZE + lx
		if idx >= 0 and idx < grid.size():
			return int(grid[idx])
	return -1


func get_halo_biome_at(chunk_key: Vector2i, hx: int, hy: int) -> int:
	## Inspect the 34x34 halo texture pixel at (hx, hy) in image coordinates (0..33).
	if hx < 0 or hx >= HALO_SIZE or hy < 0 or hy >= HALO_SIZE:
		return -1
	if _dirty_halos.has(chunk_key):
		var _flushed: int = flush_dirty_halos(_last_loader)
	if not _chunk_grids.has(chunk_key):
		return -1
	var grid_v: Variant = _chunk_grids[chunk_key]
	if grid_v is PackedByteArray:
		var grid: PackedByteArray = grid_v
		var ly: int = CHUNK_SIZE - hy
		var lx: int = hx - 1
		if lx >= 0 and lx < CHUNK_SIZE and ly >= 0 and ly < CHUNK_SIZE:
			return int(grid[ly * CHUNK_SIZE + lx])
		var clamped_lx: int = clampi(lx, 0, CHUNK_SIZE - 1)
		var clamped_ly: int = clampi(ly, 0, CHUNK_SIZE - 1)
		var fallback_b: int = int(grid[clamped_ly * CHUNK_SIZE + clamped_lx])
		return _sample_world_biome_or_fallback(chunk_key, lx, ly, fallback_b)
	return -1


func get_chunk_biome_bytes(chunk_key: Vector2i) -> PackedByteArray:
	if not _chunk_grids.has(chunk_key):
		return PackedByteArray()
	var grid_v: Variant = _chunk_grids[chunk_key]
	if grid_v is PackedByteArray:
		var grid: PackedByteArray = grid_v
		return grid.duplicate()
	return PackedByteArray()


func get_chunk_biomes_int_array(chunk_key: Vector2i) -> PackedInt32Array:
	var out: PackedInt32Array = PackedInt32Array()
	if not _chunk_grids.has(chunk_key):
		return out
	var grid_v: Variant = _chunk_grids[chunk_key]
	if grid_v is PackedByteArray:
		var grid: PackedByteArray = grid_v
		var _r: int = out.resize(grid.size())
		for i: int in range(grid.size()):
			out[i] = int(grid[i])
	return out


func update_chunk(
	chunk_key: Vector2i,
	biome_grid_raw: Variant,
	biome_quads: Array,
	loader: AssetBundleLoader,
) -> bool:
	if _ground_layer == null or not is_instance_valid(_ground_layer):
		return false
	var grid: PackedByteArray = _resolve_biome_grid(biome_grid_raw, biome_quads)
	if grid.size() != BIOME_GRID_BYTES:
		return false
	_ensure_ground_textures(loader)

	var prev_v: Variant = _chunk_grids.get(chunk_key, null)
	if prev_v is PackedByteArray and _chunk_sprites.has(chunk_key):
		var prev_grid: PackedByteArray = prev_v
		var sp_v: Variant = _chunk_sprites[chunk_key]
		if prev_grid == grid and sp_v is Sprite2D and is_instance_valid(sp_v):
			return false

	_last_loader = loader
	_chunk_grids[chunk_key] = grid
	var _sp_ensured: Sprite2D = _ensure_chunk_sprite(chunk_key)
	_mark_chunk_and_neighbors_dirty(chunk_key)
	return true


func _ensure_chunk_sprite(chunk_key: Vector2i) -> Sprite2D:
	if _chunk_sprites.has(chunk_key):
		var ex_v: Variant = _chunk_sprites[chunk_key]
		if ex_v is Sprite2D:
			var existing: Sprite2D = ex_v
			if is_instance_valid(existing):
				return existing
	var sp: Sprite2D = Sprite2D.new()
	var base_x: int = chunk_key.x * CHUNK_SIZE
	var base_y: int = chunk_key.y * CHUNK_SIZE
	var half_chunk: float = float(CHUNK_SIZE - 1) * 0.5
	sp.position = Vector2(float(base_x) + half_chunk, -(float(base_y) + half_chunk)) * TILE_SIZE
	sp.z_index = -2
	sp.centered = true
	sp.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
	_ground_layer.add_child(sp)
	_chunk_sprites[chunk_key] = sp
	return sp


func _mark_chunk_and_neighbors_dirty(center_key: Vector2i) -> void:
	for dy: int in range(-1, 2):
		for dx: int in range(-1, 2):
			var nkey: Vector2i = Vector2i(center_key.x + dx, center_key.y + dy)
			if _chunk_grids.has(nkey):
				_dirty_halos[nkey] = true


func _mark_neighbors_dirty(center_key: Vector2i) -> void:
	for dy: int in range(-1, 2):
		for dx: int in range(-1, 2):
			if dx == 0 and dy == 0:
				continue
			var nkey: Vector2i = Vector2i(center_key.x + dx, center_key.y + dy)
			if _chunk_grids.has(nkey):
				_dirty_halos[nkey] = true


func _rebuild_dirty_chunks(
	loader: AssetBundleLoader = null,
	max_chunks: int = MAX_HALO_REBUILDS_PER_FRAME,
) -> int:
	return flush_dirty_halos(loader, max_chunks)


func flush_dirty_halos(loader: AssetBundleLoader = null, max_chunks: int = -1) -> int:
	if _dirty_halos.is_empty():
		return 0
	var use_loader: AssetBundleLoader = loader if loader != null else _last_loader
	_ensure_ground_textures(use_loader)
	var uploaded: int = 0
	_processed_dirty_keys_buf.clear()
	var dirty_keys: Array = _dirty_halos.keys()
	for ck_v: Variant in dirty_keys:
		if max_chunks > 0 and uploaded >= max_chunks:
			break
		if ck_v is Vector2i:
			var ck: Vector2i = ck_v
			_processed_dirty_keys_buf.append(ck)
			if _chunk_grids.has(ck):
				_upload_chunk_halo_texture(ck, use_loader)
				uploaded += 1
	if max_chunks <= 0:
		_dirty_halos.clear()
	else:
		for pk: Vector2i in _processed_dirty_keys_buf:
			var _ep: bool = _dirty_halos.erase(pk)
	return uploaded


func _upload_chunk_halo_texture(chunk_key: Vector2i, loader: AssetBundleLoader) -> void:
	if not _chunk_grids.has(chunk_key):
		return
	var grid_v: Variant = _chunk_grids[chunk_key]
	if not (grid_v is PackedByteArray):
		return
	var grid: PackedByteArray = grid_v
	var halo_bytes: PackedByteArray = _build_halo_r8_bytes(chunk_key, grid)
	if _halo_scratch_img == null:
		_halo_scratch_img = Image.create_from_data(HALO_SIZE, HALO_SIZE, false, Image.FORMAT_R8, halo_bytes)
	else:
		_halo_scratch_img.set_data(HALO_SIZE, HALO_SIZE, false, Image.FORMAT_R8, halo_bytes)
	var idx_tex: ImageTexture = null
	if _chunk_textures.has(chunk_key) and _chunk_textures[chunk_key] is ImageTexture:
		idx_tex = _chunk_textures[chunk_key]
		idx_tex.update(_halo_scratch_img)
	else:
		idx_tex = ImageTexture.create_from_image(_halo_scratch_img)
		_chunk_textures[chunk_key] = idx_tex
	halo_upload_count += 1

	var sp: Sprite2D = _ensure_chunk_sprite(chunk_key)
	if _shader_ready and _shader != null and _ground_textures.size() == BIOME_COUNT:
		sp.texture = idx_tex
		sp.region_enabled = false
		var halo_scale: float = TILE_SIZE * float(CHUNK_SIZE) / float(HALO_SIZE)
		sp.scale = Vector2(halo_scale, halo_scale)
		var mat: ShaderMaterial = null
		if sp.material is ShaderMaterial:
			mat = sp.material as ShaderMaterial
		else:
			mat = ShaderMaterial.new()
			mat.shader = _shader
			sp.material = mat
		_apply_shader_uniforms(mat, chunk_key)
	else:
		_apply_fallback_sprite(sp, grid, loader)


func _sample_world_biome_or_fallback(chunk_key: Vector2i, lx: int, ly: int, fallback: int) -> int:
	var ncx: int = chunk_key.x
	var ncy: int = chunk_key.y
	var nlx: int = lx
	var nly: int = ly
	if nlx < 0:
		ncx -= 1
		nlx += CHUNK_SIZE
	elif nlx >= CHUNK_SIZE:
		ncx += 1
		nlx -= CHUNK_SIZE
	if nly < 0:
		ncy -= 1
		nly += CHUNK_SIZE
	elif nly >= CHUNK_SIZE:
		ncy += 1
		nly -= CHUNK_SIZE
	var b: int = get_chunk_biome_at(Vector2i(ncx, ncy), nlx, nly)
	return b if b >= 0 else fallback


func _build_halo_r8_bytes(chunk_key: Vector2i, grid: PackedByteArray) -> PackedByteArray:
	if _halo_scratch_buf.size() != HALO_SIZE * HALO_SIZE:
		var _r: int = _halo_scratch_buf.resize(HALO_SIZE * HALO_SIZE)
	for hy: int in range(HALO_SIZE):
		var ly: int = CHUNK_SIZE - hy
		var clamped_ly: int = clampi(ly, 0, CHUNK_SIZE - 1)
		var dst_row: int = hy * HALO_SIZE
		for hx: int in range(HALO_SIZE):
			var lx: int = hx - 1
			if lx >= 0 and lx < CHUNK_SIZE and ly >= 0 and ly < CHUNK_SIZE:
				_halo_scratch_buf[dst_row + hx] = grid[ly * CHUNK_SIZE + lx]
			else:
				var clamped_lx: int = clampi(lx, 0, CHUNK_SIZE - 1)
				var fallback_b: int = int(grid[clamped_ly * CHUNK_SIZE + clamped_lx])
				_halo_scratch_buf[dst_row + hx] = _sample_world_biome_or_fallback(chunk_key, lx, ly, fallback_b)
	return _halo_scratch_buf


func remove_chunk(chunk_key: Vector2i) -> void:
	if _chunk_sprites.has(chunk_key):
		var sp_v: Variant = _chunk_sprites[chunk_key]
		if sp_v is Node:
			var sp_n: Node = sp_v
			if is_instance_valid(sp_n):
				sp_n.queue_free()
		var _es: bool = _chunk_sprites.erase(chunk_key)
	var _et: bool = _chunk_textures.erase(chunk_key)
	var _eg: bool = _chunk_grids.erase(chunk_key)
	var _ed: bool = _dirty_halos.erase(chunk_key)
	_mark_neighbors_dirty(chunk_key)


func cull_chunks(unload_set: Dictionary) -> void:
	for ck_v: Variant in unload_set:
		if ck_v is Vector2i:
			var ck: Vector2i = ck_v
			remove_chunk(ck)


func clear() -> void:
	for sp_v: Variant in _chunk_sprites.values():
		if sp_v is Node:
			var sp_n: Node = sp_v
			if is_instance_valid(sp_n):
				sp_n.queue_free()
	_chunk_sprites.clear()
	_chunk_textures.clear()
	_chunk_grids.clear()
	_dirty_halos.clear()
	_processed_dirty_keys_buf.clear()


func _resolve_biome_grid(biome_grid_raw: Variant, biome_quads: Array) -> PackedByteArray:
	return GroundRendererShader.resolve_biome_grid(biome_grid_raw, biome_quads)


static func expand_biome_quads(biome_quads: Array) -> PackedByteArray:
	return GroundRendererShader.expand_biome_quads(biome_quads)


func _ensure_ground_textures(loader: AssetBundleLoader) -> void:
	if loader == null:
		return
	var lid: int = loader.get_instance_id()
	var lgen: int = loader.catalog_generation
	var is_loaded: bool = loader.loaded
	if (
		is_loaded
		and _cached_loader_was_loaded
		and lid == _cached_loader_id
		and lgen == _cached_loader_gen
		and _ground_textures.size() == BIOME_COUNT
	):
		return
	_cached_loader_id = lid
	_cached_loader_gen = lgen
	_cached_loader_was_loaded = is_loaded
	_ground_textures.clear()
	var reps: Array[float] = []
	for bi: int in range(BIOME_COUNT):
		var tex: Texture2D = loader.get_ground_texture(bi)
		_ground_textures.append(tex)
		var rep: float = 4.0
		if tex != null:
			var sz: Vector2 = tex.get_size()
			rep = maxf(1.0, sz.x / 128.0) if sz.x >= 256.0 else 1.0
		reps.append(rep)
	_repeat_a = Vector4(reps[0], reps[1], reps[2], reps[3])
	_repeat_b = Vector4(reps[4], reps[5], reps[6], 4.0)
	if is_loaded and _ground_textures.size() == BIOME_COUNT:
		for ck_v: Variant in _chunk_sprites:
			var sp_v: Variant = _chunk_sprites[ck_v]
			if sp_v is Sprite2D and is_instance_valid(sp_v):
				var sp: Sprite2D = sp_v
				if sp.material is ShaderMaterial and ck_v is Vector2i:
					var mat: ShaderMaterial = sp.material as ShaderMaterial
					_apply_shader_uniforms(mat, ck_v)


func _apply_shader_uniforms(mat: ShaderMaterial, chunk_key: Vector2i) -> void:
	GroundRendererShader.apply_shader_uniforms(mat, chunk_key, _repeat_a, _repeat_b, _ground_textures)


func _apply_fallback_sprite(sp: Sprite2D, grid: PackedByteArray, loader: AssetBundleLoader) -> void:
	GroundRendererShader.apply_fallback_sprite(sp, grid, loader)
