@tool
class_name MsgPackDecoder
extends RefCounted
## Pure GDScript MessagePack decoder helper (stateless static methods, thread-safe).
## Each decode_raw() allocates an isolated _Reader with zero per-node result allocations.

const DEFAULT_MAX_DEPTH: int = 32
const DEFAULT_MAX_NODES: int = 2000000
const HIGH_BIT_MASK_64: int = -9187201950435737472


class _Res:
	extends RefCounted
	var ok: bool = false
	var value: Variant = null
	var error: String = ""

	static func success(val: Variant) -> _Res:
		var r: _Res = _Res.new()
		r.ok = true
		r.value = val
		return r

	static func failure(msg: String) -> _Res:
		var r: _Res = _Res.new()
		r.ok = false
		r.error = msg
		return r


class _Reader:
	extends RefCounted
	var data: PackedByteArray
	var pos: int = 0
	var size: int = 0
	var max_depth: int = DEFAULT_MAX_DEPTH
	var max_nodes: int = DEFAULT_MAX_NODES
	var node_count: int = 0
	var has_error: bool = false
	var error_msg: String = ""
	var _f4: PackedByteArray = PackedByteArray()
	var _f8: PackedByteArray = PackedByteArray()

	func _init(buf: PackedByteArray, p_max_depth: int = DEFAULT_MAX_DEPTH, p_max_nodes: int = DEFAULT_MAX_NODES) -> void:
		data = buf
		size = buf.size()
		max_depth = p_max_depth
		max_nodes = p_max_nodes
		var _e4: int = _f4.resize(4)
		var _e8: int = _f8.resize(8)

	func fail_null(msg: String) -> Variant:
		if not has_error:
			has_error = true
			error_msg = msg
		return null

	func remaining() -> int:
		return size - pos

	func read_u8() -> int:
		var b: int = data[pos]
		pos += 1
		return b

	func read_u16() -> int:
		var p: int = pos
		pos = p + 2
		return (data[p] << 8) | data[p + 1]

	func read_u32() -> int:
		var p: int = pos
		pos = p + 4
		return (data[p] << 24) | (data[p + 1] << 16) | (data[p + 2] << 8) | data[p + 3]

	func read_u64() -> int:
		var p: int = pos
		pos = p + 8
		return (data[p] << 56) | (data[p + 1] << 48) | (data[p + 2] << 40) | (data[p + 3] << 32) \
			| (data[p + 4] << 24) | (data[p + 5] << 16) | (data[p + 6] << 8) | data[p + 7]

	func read_s8() -> int:
		var b: int = data[pos]
		pos += 1
		return b - 256 if b >= 128 else b

	func read_s16() -> int:
		var p: int = pos
		var v: int = (data[p] << 8) | data[p + 1]
		pos = p + 2
		return v - 65536 if v >= 32768 else v

	func read_s32() -> int:
		var p: int = pos
		var v: int = (data[p] << 24) | (data[p + 1] << 16) | (data[p + 2] << 8) | data[p + 3]
		pos = p + 4
		return v - 4294967296 if v >= 2147483648 else v

	func read_s64() -> int:
		var p: int = pos
		var hi: int = data[p]
		var lo: int = ((hi & 0x7F) << 56) | (data[p + 1] << 48) | (data[p + 2] << 40) | (data[p + 3] << 32) \
			| (data[p + 4] << 24) | (data[p + 5] << 16) | (data[p + 6] << 8) | data[p + 7]
		pos = p + 8
		if (hi & 0x80) != 0:
			return lo | (-9223372036854775807 - 1)
		return lo

	func read_f32() -> float:
		var p: int = pos
		_f4[3] = data[p]
		_f4[2] = data[p + 1]
		_f4[1] = data[p + 2]
		_f4[0] = data[p + 3]
		pos = p + 4
		return _f4.decode_float(0)

	func read_f64() -> float:
		var p: int = pos
		_f8[7] = data[p]
		_f8[6] = data[p + 1]
		_f8[5] = data[p + 2]
		_f8[4] = data[p + 3]
		_f8[3] = data[p + 4]
		_f8[2] = data[p + 5]
		_f8[1] = data[p + 6]
		_f8[0] = data[p + 7]
		pos = p + 8
		return _f8.decode_double(0)

	func read_bytes(n: int) -> PackedByteArray:
		var slice: PackedByteArray = data.slice(pos, pos + n)
		pos += n
		return slice


static func decode_raw(
	buf: PackedByteArray,
	max_depth: int = DEFAULT_MAX_DEPTH,
	max_nodes: int = DEFAULT_MAX_NODES,
) -> _Res:
	if buf.is_empty():
		return _Res.failure("empty_buffer")
	var reader: _Reader = _Reader.new(buf, max_depth, max_nodes)
	var val: Variant = _decode_value(reader, 0)
	if reader.has_error:
		return _Res.failure(reader.error_msg)
	var rem: int = reader.size - reader.pos
	if rem != 0:
		return _Res.failure("trailing_bytes:%d" % rem)
	return _Res.success(val)


static func _decode_value(r: _Reader, depth: int) -> Variant:
	if depth > r.max_depth:
		return r.fail_null("max_depth_exceeded")
	r.node_count += 1
	if r.node_count > r.max_nodes:
		return r.fail_null("max_nodes_exceeded")
	var p: int = r.pos
	if p >= r.size:
		return r.fail_null("unexpected_eof")
	var tag: int = r.data[p]
	r.pos = p + 1
	if tag <= 0x7F:
		return tag
	if tag >= 0xE0:
		return tag - 256
	if tag >= 0xA0 and tag <= 0xBF:
		return _read_str(r, tag & 0x1F)
	if tag >= 0x90 and tag <= 0x9F:
		return _read_array(r, tag & 0x0F, depth + 1)
	if tag >= 0x80 and tag <= 0x8F:
		return _read_map(r, tag & 0x0F, depth + 1)
	if tag == 0xCB:
		if r.size - r.pos < 8:
			return r.fail_null("eof_f64")
		var fv64: float = r.read_f64()
		return r.fail_null("non_finite_float") if (is_nan(fv64) or is_inf(fv64)) else fv64
	if tag == 0xC0:
		return null
	if tag == 0xC2:
		return false
	if tag == 0xC3:
		return true
	return _decode_tagged(r, tag, depth)


static func _decode_tagged(r: _Reader, tag: int, depth: int) -> Variant:
	var rem: int = r.size - r.pos
	match tag:
		0xC4:
			return _read_bin(r, r.read_u8()) if rem >= 1 else r.fail_null("eof_bin8_len")
		0xC5:
			return _read_bin(r, r.read_u16()) if rem >= 2 else r.fail_null("eof_bin16_len")
		0xC6:
			return _read_bin(r, r.read_u32()) if rem >= 4 else r.fail_null("eof_bin32_len")
		0xC7:
			return _read_ext(r, r.read_u8()) if rem >= 1 else r.fail_null("eof_ext8_len")
		0xC8:
			return _read_ext(r, r.read_u16()) if rem >= 2 else r.fail_null("eof_ext16_len")
		0xC9:
			return _read_ext(r, r.read_u32()) if rem >= 4 else r.fail_null("eof_ext32_len")
		0xCA:
			if rem < 4:
				return r.fail_null("eof_f32")
			var fv32: float = r.read_f32()
			return r.fail_null("non_finite_float") if (is_nan(fv32) or is_inf(fv32)) else fv32
		0xCC:
			return r.read_u8() if rem >= 1 else r.fail_null("eof_u8")
		0xCD:
			return r.read_u16() if rem >= 2 else r.fail_null("eof_u16")
		0xCE:
			return r.read_u32() if rem >= 4 else r.fail_null("eof_u32")
		0xCF:
			if rem < 8:
				return r.fail_null("eof_u64")
			if (r.data[r.pos] & 0x80) != 0:
				return r.fail_null("uint64_overflow")
			return r.read_u64()
		0xD0:
			return r.read_s8() if rem >= 1 else r.fail_null("eof_s8")
		0xD1:
			return r.read_s16() if rem >= 2 else r.fail_null("eof_s16")
		0xD2:
			return r.read_s32() if rem >= 4 else r.fail_null("eof_s32")
		0xD3:
			return r.read_s64() if rem >= 8 else r.fail_null("eof_s64")
		0xD4:
			return _read_ext(r, 1)
		0xD5:
			return _read_ext(r, 2)
		0xD6:
			return _read_ext(r, 4)
		0xD7:
			return _read_ext(r, 8)
		0xD8:
			return _read_ext(r, 16)
		0xD9:
			return _read_str(r, r.read_u8()) if rem >= 1 else r.fail_null("eof_str8_len")
		0xDA:
			return _read_str(r, r.read_u16()) if rem >= 2 else r.fail_null("eof_str16_len")
		0xDB:
			return _read_str(r, r.read_u32()) if rem >= 4 else r.fail_null("eof_str32_len")
		0xDC:
			return _read_array(r, r.read_u16(), depth + 1) if rem >= 2 else r.fail_null("eof_arr16_len")
		0xDD:
			return _read_array(r, r.read_u32(), depth + 1) if rem >= 4 else r.fail_null("eof_arr32_len")
		0xDE:
			return _read_map(r, r.read_u16(), depth + 1) if rem >= 2 else r.fail_null("eof_map16_len")
		0xDF:
			return _read_map(r, r.read_u32(), depth + 1) if rem >= 4 else r.fail_null("eof_map32_len")
		_:
			return r.fail_null("unsupported_tag:0x%02X" % tag)


static func _is_valid_utf8_from(raw: PackedByteArray, start_idx: int) -> bool:
	var ln: int = raw.size()
	var i: int = start_idx
	while i < ln:
		var b0: int = raw[i]
		if b0 <= 0x7F:
			i += 1
		elif b0 >= 0xC2 and b0 <= 0xDF:
			if i + 1 >= ln or (raw[i + 1] & 0xC0) != 0x80:
				return false
			i += 2
		elif b0 == 0xE0:
			if i + 2 >= ln or raw[i + 1] < 0xA0 or raw[i + 1] > 0xBF or (raw[i + 2] & 0xC0) != 0x80:
				return false
			i += 3
		elif (b0 >= 0xE1 and b0 <= 0xEC) or (b0 >= 0xEE and b0 <= 0xEF):
			if i + 2 >= ln or (raw[i + 1] & 0xC0) != 0x80 or (raw[i + 2] & 0xC0) != 0x80:
				return false
			i += 3
		elif b0 == 0xED:
			if i + 2 >= ln or raw[i + 1] < 0x80 or raw[i + 1] > 0x9F or (raw[i + 2] & 0xC0) != 0x80:
				return false
			i += 3
		elif b0 == 0xF0:
			if i + 3 >= ln or raw[i + 1] < 0x90 or raw[i + 1] > 0xBF or (raw[i + 2] & 0xC0) != 0x80 or (raw[i + 3] & 0xC0) != 0x80:
				return false
			i += 4
		elif b0 >= 0xF1 and b0 <= 0xF3:
			if i + 3 >= ln or (raw[i + 1] & 0xC0) != 0x80 or (raw[i + 2] & 0xC0) != 0x80 or (raw[i + 3] & 0xC0) != 0x80:
				return false
			i += 4
		elif b0 == 0xF4:
			if i + 3 >= ln or raw[i + 1] < 0x80 or raw[i + 1] > 0x8F or (raw[i + 2] & 0xC0) != 0x80 or (raw[i + 3] & 0xC0) != 0x80:
				return false
			i += 4
		else:
			return false
	return true


static func _read_str(r: _Reader, n: int) -> Variant:
	if n == 0:
		return ""
	if n < 0 or r.size - r.pos < n:
		return r.fail_null("eof_str_body")
	var raw: PackedByteArray = r.data.slice(r.pos, r.pos + n)
	r.pos += n
	if raw.has(0):
		return r.fail_null("embedded_nul_in_str")
	var i: int = 0
	while i + 8 <= n:
		if (raw.decode_u64(i) & HIGH_BIT_MASK_64) != 0:
			break
		i += 8
	if i + 8 > n:
		while i + 4 <= n:
			if (raw.decode_u32(i) & 0x80808080) != 0:
				break
			i += 4
		if i + 4 > n:
			while i < n and raw[i] <= 0x7F:
				i += 1
	if i == n:
		return raw.get_string_from_ascii()
	if not _is_valid_utf8_from(raw, i):
		return r.fail_null("invalid_utf8")
	return raw.get_string_from_utf8()


static func _read_bin(r: _Reader, n: int) -> Variant:
	if n == 0:
		return PackedByteArray()
	if n < 0 or r.size - r.pos < n:
		return r.fail_null("eof_bin_body")
	return r.read_bytes(n)


static func _read_ext(r: _Reader, n: int) -> Variant:
	if n < 0 or r.size - r.pos < n + 1:
		return r.fail_null("eof_ext_body")
	var ext_type: int = r.read_s8()
	var ext_data: PackedByteArray = r.read_bytes(n) if n > 0 else PackedByteArray()
	return {"ext_type": ext_type, "data": ext_data}


static func _read_array(r: _Reader, count: int, depth: int) -> Variant:
	if count < 0 or count > 1000000:
		return r.fail_null("invalid_array_len")
	if count > r.size - r.pos:
		return r.fail_null("array_exceeds_remaining")
	if count > r.max_nodes - r.node_count:
		return r.fail_null("max_nodes_exceeded")
	var arr: Array = []
	var _rsz_err: int = arr.resize(count)
	for i: int in range(count):
		var val: Variant = _decode_value(r, depth)
		if r.has_error:
			return null
		arr[i] = val
	return arr


static func _read_map(r: _Reader, count: int, depth: int) -> Variant:
	if count < 0 or count > 1000000:
		return r.fail_null("invalid_map_len")
	if count * 2 > r.size - r.pos:
		return r.fail_null("map_exceeds_remaining")
	if count * 2 > r.max_nodes - r.node_count:
		return r.fail_null("max_nodes_exceeded")
	var dict: Dictionary = {}
	for _i: int in range(count):
		var k: Variant = _decode_value(r, depth)
		if r.has_error:
			return null
		var v: Variant = _decode_value(r, depth)
		if r.has_error:
			return null
		dict[k] = v
	return dict
