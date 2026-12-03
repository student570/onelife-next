@tool
class_name MsgPackDecoder
extends RefCounted
## Pure GDScript MessagePack decoder helper (stateless static methods, thread-safe).
## Each decode_raw() allocates an isolated _Reader and StreamPeerBuffer.

const DEFAULT_MAX_DEPTH: int = 32
const DEFAULT_MAX_NODES: int = 2000000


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
	var _spb: StreamPeerBuffer = null
	var _spb_buf: PackedByteArray = PackedByteArray()

	func _init(buf: PackedByteArray, p_max_depth: int = DEFAULT_MAX_DEPTH, p_max_nodes: int = DEFAULT_MAX_NODES) -> void:
		data = buf
		size = buf.size()
		max_depth = p_max_depth
		max_nodes = p_max_nodes

	func _ensure_spb() -> StreamPeerBuffer:
		if _spb == null:
			_spb = StreamPeerBuffer.new()
			_spb.big_endian = true
			_spb_buf.resize(8)
		return _spb

	func remaining() -> int:
		return size - pos

	func read_u8() -> int:
		var b: int = data[pos]
		pos += 1
		return b

	func read_u16() -> int:
		var v: int = (data[pos] << 8) | data[pos + 1]
		pos += 2
		return v

	func read_u32() -> int:
		var v: int = (data[pos] << 24) | (data[pos + 1] << 16) | (data[pos + 2] << 8) | data[pos + 3]
		pos += 4
		return v

	func read_u64() -> int:
		var v: int = (data[pos] << 56) | (data[pos + 1] << 48) | (data[pos + 2] << 40) | (data[pos + 3] << 32) \
			| (data[pos + 4] << 24) | (data[pos + 5] << 16) | (data[pos + 6] << 8) | data[pos + 7]
		pos += 8
		return v

	func read_s8() -> int:
		var b: int = data[pos]
		pos += 1
		return b - 256 if b >= 128 else b

	func read_s16() -> int:
		var v: int = (data[pos] << 8) | data[pos + 1]
		pos += 2
		return v - 65536 if v >= 32768 else v

	func read_s32() -> int:
		var v: int = (data[pos] << 24) | (data[pos + 1] << 16) | (data[pos + 2] << 8) | data[pos + 3]
		pos += 4
		return v - 4294967296 if v >= 2147483648 else v

	func read_s64() -> int:
		var hi: int = data[pos]
		var lo: int = ((hi & 0x7F) << 56) | (data[pos + 1] << 48) | (data[pos + 2] << 40) | (data[pos + 3] << 32) \
			| (data[pos + 4] << 24) | (data[pos + 5] << 16) | (data[pos + 6] << 8) | data[pos + 7]
		pos += 8
		if (hi & 0x80) != 0:
			return lo | (-9223372036854775807 - 1)
		return lo

	func read_f32() -> float:
		var spb: StreamPeerBuffer = _ensure_spb()
		_spb_buf[0] = data[pos]
		_spb_buf[1] = data[pos + 1]
		_spb_buf[2] = data[pos + 2]
		_spb_buf[3] = data[pos + 3]
		pos += 4
		spb.data_array = _spb_buf
		spb.seek(0)
		return spb.get_float()

	func read_f64() -> float:
		var spb: StreamPeerBuffer = _ensure_spb()
		_spb_buf[0] = data[pos]
		_spb_buf[1] = data[pos + 1]
		_spb_buf[2] = data[pos + 2]
		_spb_buf[3] = data[pos + 3]
		_spb_buf[4] = data[pos + 4]
		_spb_buf[5] = data[pos + 5]
		_spb_buf[6] = data[pos + 6]
		_spb_buf[7] = data[pos + 7]
		pos += 8
		spb.data_array = _spb_buf
		spb.seek(0)
		return spb.get_double()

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
	var res: _Res = _decode_value(reader, 0)
	if not res.ok:
		return res
	if reader.remaining() != 0:
		return _Res.failure("trailing_bytes:%d" % reader.remaining())
	return res


static func _decode_value(r: _Reader, depth: int) -> _Res:
	if depth > r.max_depth:
		return _Res.failure("max_depth_exceeded")
	r.node_count += 1
	if r.node_count > r.max_nodes:
		return _Res.failure("max_nodes_exceeded")
	if r.remaining() < 1:
		return _Res.failure("unexpected_eof")
	var tag: int = r.read_u8()
	if tag <= 0x7F:
		return _Res.success(tag)
	if tag >= 0xE0:
		return _Res.success(tag - 256)
	if tag >= 0xA0 and tag <= 0xBF:
		return _read_str(r, tag & 0x1F)
	if tag >= 0x90 and tag <= 0x9F:
		return _read_array(r, tag & 0x0F, depth + 1)
	if tag >= 0x80 and tag <= 0x8F:
		return _read_map(r, tag & 0x0F, depth + 1)
	return _decode_tagged(r, tag, depth)


static func _decode_tagged(r: _Reader, tag: int, depth: int) -> _Res:
	match tag:
		0xC0:
			return _Res.success(null)
		0xC2:
			return _Res.success(false)
		0xC3:
			return _Res.success(true)
		0xC4:
			return _read_bin(r, r.read_u8()) if r.remaining() >= 1 else _Res.failure("eof_bin8_len")
		0xC5:
			return _read_bin(r, r.read_u16()) if r.remaining() >= 2 else _Res.failure("eof_bin16_len")
		0xC6:
			return _read_bin(r, r.read_u32()) if r.remaining() >= 4 else _Res.failure("eof_bin32_len")
		0xC7:
			return _read_ext(r, r.read_u8()) if r.remaining() >= 1 else _Res.failure("eof_ext8_len")
		0xC8:
			return _read_ext(r, r.read_u16()) if r.remaining() >= 2 else _Res.failure("eof_ext16_len")
		0xC9:
			return _read_ext(r, r.read_u32()) if r.remaining() >= 4 else _Res.failure("eof_ext32_len")
		0xCA:
			if r.remaining() < 4:
				return _Res.failure("eof_f32")
			var fv32: float = r.read_f32()
			return _Res.failure("non_finite_float") if (is_nan(fv32) or is_inf(fv32)) else _Res.success(fv32)
		0xCB:
			if r.remaining() < 8:
				return _Res.failure("eof_f64")
			var fv64: float = r.read_f64()
			return _Res.failure("non_finite_float") if (is_nan(fv64) or is_inf(fv64)) else _Res.success(fv64)
		0xCC:
			return _Res.success(r.read_u8()) if r.remaining() >= 1 else _Res.failure("eof_u8")
		0xCD:
			return _Res.success(r.read_u16()) if r.remaining() >= 2 else _Res.failure("eof_u16")
		0xCE:
			return _Res.success(r.read_u32()) if r.remaining() >= 4 else _Res.failure("eof_u32")
		0xCF:
			if r.remaining() < 8:
				return _Res.failure("eof_u64")
			if (r.data[r.pos] & 0x80) != 0:
				return _Res.failure("uint64_overflow")
			return _Res.success(r.read_u64())
		0xD0:
			return _Res.success(r.read_s8()) if r.remaining() >= 1 else _Res.failure("eof_s8")
		0xD1:
			return _Res.success(r.read_s16()) if r.remaining() >= 2 else _Res.failure("eof_s16")
		0xD2:
			return _Res.success(r.read_s32()) if r.remaining() >= 4 else _Res.failure("eof_s32")
		0xD3:
			return _Res.success(r.read_s64()) if r.remaining() >= 8 else _Res.failure("eof_s64")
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
			return _read_str(r, r.read_u8()) if r.remaining() >= 1 else _Res.failure("eof_str8_len")
		0xDA:
			return _read_str(r, r.read_u16()) if r.remaining() >= 2 else _Res.failure("eof_str16_len")
		0xDB:
			return _read_str(r, r.read_u32()) if r.remaining() >= 4 else _Res.failure("eof_str32_len")
		0xDC:
			return _read_array(r, r.read_u16(), depth + 1) if r.remaining() >= 2 else _Res.failure("eof_arr16_len")
		0xDD:
			return _read_array(r, r.read_u32(), depth + 1) if r.remaining() >= 4 else _Res.failure("eof_arr32_len")
		0xDE:
			return _read_map(r, r.read_u16(), depth + 1) if r.remaining() >= 2 else _Res.failure("eof_map16_len")
		0xDF:
			return _read_map(r, r.read_u32(), depth + 1) if r.remaining() >= 4 else _Res.failure("eof_map32_len")
		_:
			return _Res.failure("unsupported_tag:0x%02X" % tag)


static func _is_valid_utf8(raw: PackedByteArray) -> bool:
	var ln: int = raw.size()
	var i: int = 0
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


static func _read_str(r: _Reader, n: int) -> _Res:
	if n == 0:
		return _Res.success("")
	if n < 0 or r.remaining() < n:
		return _Res.failure("eof_str_body")
	var raw: PackedByteArray = r.read_bytes(n)
	if raw.has(0):
		return _Res.failure("embedded_nul_in_str")
	if not _is_valid_utf8(raw):
		return _Res.failure("invalid_utf8")
	return _Res.success(raw.get_string_from_utf8())


static func _read_bin(r: _Reader, n: int) -> _Res:
	if n == 0:
		return _Res.success(PackedByteArray())
	if n < 0 or r.remaining() < n:
		return _Res.failure("eof_bin_body")
	return _Res.success(r.read_bytes(n))


static func _read_ext(r: _Reader, n: int) -> _Res:
	if n < 0 or r.remaining() < n + 1:
		return _Res.failure("eof_ext_body")
	var ext_type: int = r.read_s8()
	var ext_data: PackedByteArray = r.read_bytes(n) if n > 0 else PackedByteArray()
	return _Res.success({"ext_type": ext_type, "data": ext_data})


static func _read_array(r: _Reader, count: int, depth: int) -> _Res:
	if count < 0 or count > 1000000:
		return _Res.failure("invalid_array_len")
	if count > r.remaining():
		return _Res.failure("array_exceeds_remaining")
	if count > r.max_nodes - r.node_count:
		return _Res.failure("max_nodes_exceeded")
	var arr: Array = []
	var _rsz_err: int = arr.resize(count)
	for i: int in range(count):
		var item_res: _Res = _decode_value(r, depth)
		if not item_res.ok:
			return item_res
		arr[i] = item_res.value
	return _Res.success(arr)


static func _read_map(r: _Reader, count: int, depth: int) -> _Res:
	if count < 0 or count > 1000000:
		return _Res.failure("invalid_map_len")
	if count * 2 > r.remaining():
		return _Res.failure("map_exceeds_remaining")
	if count * 2 > r.max_nodes - r.node_count:
		return _Res.failure("max_nodes_exceeded")
	var dict: Dictionary = {}
	for _i: int in range(count):
		var k_res: _Res = _decode_value(r, depth)
		if not k_res.ok:
			return k_res
		var v_res: _Res = _decode_value(r, depth)
		if not v_res.ok:
			return v_res
		dict[k_res.value] = v_res.value
	return _Res.success(dict)
