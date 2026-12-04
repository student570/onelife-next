class_name GroundRendererShader
extends RefCounted
## Shader source, biome grid normalization, uniform binding, and fallback sprite helpers for GroundRenderer.

const CHUNK_SIZE: int = 32
const QUAD_SIZE: int = 16
const TILE_SIZE: float = 48.0
const BIOME_GRID_BYTES: int = CHUNK_SIZE * CHUNK_SIZE
const BIOME_COUNT: int = 7

const GROUND_SHADER_CODE: String = """
shader_type canvas_item;

uniform sampler2D ground_0 : repeat_enable, filter_linear_mipmap;
uniform sampler2D ground_1 : repeat_enable, filter_linear_mipmap;
uniform sampler2D ground_2 : repeat_enable, filter_linear_mipmap;
uniform sampler2D ground_3 : repeat_enable, filter_linear_mipmap;
uniform sampler2D ground_4 : repeat_enable, filter_linear_mipmap;
uniform sampler2D ground_5 : repeat_enable, filter_linear_mipmap;
uniform sampler2D ground_6 : repeat_enable, filter_linear_mipmap;
uniform vec2 chunk_origin = vec2(0.0, 0.0);
uniform vec4 repeat_a = vec4(4.0, 4.0, 4.0, 4.0);
uniform vec4 repeat_b = vec4(4.0, 4.0, 4.0, 4.0);

float hash21(vec2 p) {
	p = fract(p * vec2(123.34, 456.21));
	p += dot(p, p + 45.32);
	return fract(p.x * p.y);
}

float value_noise(vec2 p) {
	vec2 i = floor(p);
	vec2 f = fract(p);
	vec2 u = f * f * (3.0 - 2.0 * f);
	float a = hash21(i);
	float b = hash21(i + vec2(1.0, 0.0));
	float c = hash21(i + vec2(0.0, 1.0));
	float d = hash21(i + vec2(1.0, 1.0));
	return mix(mix(a, b, u.x), mix(c, d, u.x), u.y);
}

vec4 sample_biome(int bid, vec2 wtile) {
	vec2 base_uv = vec2(wtile.x, -wtile.y);
	if (bid == 0) {
		return texture(ground_0, base_uv / repeat_a.x);
	} else if (bid == 1) {
		return texture(ground_1, base_uv / repeat_a.y);
	} else if (bid == 2) {
		return texture(ground_2, base_uv / repeat_a.z);
	} else if (bid == 3) {
		return texture(ground_3, base_uv / repeat_a.w);
	} else if (bid == 4) {
		return texture(ground_4, base_uv / repeat_b.x);
	} else if (bid == 5) {
		return texture(ground_5, base_uv / repeat_b.y);
	} else {
		return texture(ground_6, base_uv / repeat_b.z);
	}
}

void fragment() {
	vec2 grid_pos = UV * 32.0;
	vec2 world_tile = vec2(chunk_origin.x + grid_pos.x, chunk_origin.y + (32.0 - grid_pos.y));
	float nx = value_noise(world_tile * 1.15) - 0.5;
	float ny = value_noise(world_tile * 1.15 + vec2(19.7, 37.3)) - 0.5;
	// 34x34 halo texture: interior chunk [0..32] maps to texels [1..33].
	vec2 p = clamp(grid_pos + vec2(nx, ny) * 0.45 + vec2(0.5), vec2(0.0), vec2(32.999));
	vec2 base = floor(p);
	vec2 f = fract(p);
	vec2 w = f * f * (3.0 - 2.0 * f);

	vec2 uv00 = (base + vec2(0.5, 0.5)) / 34.0;
	vec2 uv10 = (base + vec2(1.5, 0.5)) / 34.0;
	vec2 uv01 = (base + vec2(0.5, 1.5)) / 34.0;
	vec2 uv11 = (base + vec2(1.5, 1.5)) / 34.0;

	int b00 = int(floor(texture(TEXTURE, uv00).r * 255.0 + 0.5));
	int b10 = int(floor(texture(TEXTURE, uv10).r * 255.0 + 0.5));
	int b01 = int(floor(texture(TEXTURE, uv01).r * 255.0 + 0.5));
	int b11 = int(floor(texture(TEXTURE, uv11).r * 255.0 + 0.5));

	if (b00 == b10 && b00 == b01 && b00 == b11) {
		COLOR = sample_biome(b00, world_tile);
	} else {
		vec4 c00 = sample_biome(b00, world_tile);
		vec4 c10 = (b10 == b00) ? c00 : sample_biome(b10, world_tile);
		vec4 c01 = (b01 == b00) ? c00 : sample_biome(b01, world_tile);
		vec4 c11 = (b11 == b00) ? c00 : sample_biome(b11, world_tile);
		COLOR = mix(mix(c00, c10, w.x), mix(c01, c11, w.x), w.y);
	}
}
"""


static func resolve_biome_grid(biome_grid_raw: Variant, biome_quads: Array) -> PackedByteArray:
	if biome_grid_raw is PackedByteArray:
		var raw_bytes: PackedByteArray = biome_grid_raw
		if raw_bytes.size() == BIOME_GRID_BYTES:
			var clamped: PackedByteArray = PackedByteArray()
			var _rc: int = clamped.resize(BIOME_GRID_BYTES)
			for i: int in range(BIOME_GRID_BYTES):
				clamped[i] = clampi(int(raw_bytes[i]), 0, BIOME_COUNT - 1)
			return clamped
	elif biome_grid_raw is Array:
		var raw_arr: Array = biome_grid_raw
		if raw_arr.size() == BIOME_GRID_BYTES:
			var converted: PackedByteArray = PackedByteArray()
			var _r0: int = converted.resize(BIOME_GRID_BYTES)
			for i: int in range(BIOME_GRID_BYTES):
				converted[i] = clampi(int(raw_arr[i]), 0, BIOME_COUNT - 1)
			return converted
	if biome_quads.size() >= 4:
		return expand_biome_quads(biome_quads)
	return PackedByteArray()


static func expand_biome_quads(biome_quads: Array) -> PackedByteArray:
	var out: PackedByteArray = PackedByteArray()
	var _r: int = out.resize(BIOME_GRID_BYTES)
	var q0: int = clampi(int(biome_quads[0]), 0, BIOME_COUNT - 1)
	var q1: int = clampi(int(biome_quads[1]), 0, BIOME_COUNT - 1)
	var q2: int = clampi(int(biome_quads[2]), 0, BIOME_COUNT - 1)
	var q3: int = clampi(int(biome_quads[3]), 0, BIOME_COUNT - 1)
	for ly: int in range(CHUNK_SIZE):
		var row_off: int = ly * CHUNK_SIZE
		var north: bool = ly >= QUAD_SIZE
		var left_b: int = q2 if north else q0
		var right_b: int = q3 if north else q1
		for lx: int in range(QUAD_SIZE):
			out[row_off + lx] = left_b
		for lx: int in range(QUAD_SIZE, CHUNK_SIZE):
			out[row_off + lx] = right_b
	return out


static func apply_shader_uniforms(
	mat: ShaderMaterial,
	chunk_key: Vector2i,
	repeat_a: Vector4,
	repeat_b: Vector4,
	ground_textures: Array[Texture2D],
) -> void:
	mat.set_shader_parameter("chunk_origin", Vector2(float(chunk_key.x * CHUNK_SIZE), float(chunk_key.y * CHUNK_SIZE)))
	mat.set_shader_parameter("repeat_a", repeat_a)
	mat.set_shader_parameter("repeat_b", repeat_b)
	for bi: int in range(BIOME_COUNT):
		mat.set_shader_parameter("ground_%d" % bi, ground_textures[bi])


static func apply_fallback_sprite(sp: Sprite2D, grid: PackedByteArray, loader: AssetBundleLoader) -> void:
	sp.material = null
	var primary_biome: int = int(grid[0]) if not grid.is_empty() else 0
	var tex: Texture2D = loader.get_ground_texture(primary_biome) if loader != null else null
	sp.texture = tex
	sp.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	if tex != null:
		var sz: Vector2 = tex.get_size()
		if sz.x > 0.0 and sz.y > 0.0:
			sp.texture_repeat = CanvasItem.TEXTURE_REPEAT_ENABLED
			sp.region_enabled = true
			var m_span: float = AssetTextureStore.get_manifest_ground_tile_span(loader, primary_biome)
			var span_x: float = m_span if m_span > 0.0 else (AssetTextureStore.DEFAULT_GROUND_TILE_SPAN if sz.x >= AssetTextureStore.MIN_TILED_GROUND_PX else 1.0)
			var span_y: float = m_span if m_span > 0.0 else (AssetTextureStore.DEFAULT_GROUND_TILE_SPAN if sz.y >= AssetTextureStore.MIN_TILED_GROUND_PX else 1.0)
			var px_x: float = sz.x / span_x
			var px_y: float = sz.y / span_y
			sp.region_rect = Rect2(0.0, 0.0, px_x * float(CHUNK_SIZE), px_y * float(CHUNK_SIZE))
			sp.scale = Vector2(TILE_SIZE / px_x, TILE_SIZE / px_y)
