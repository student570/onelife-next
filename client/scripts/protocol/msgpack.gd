@tool
class_name MsgPack
extends RefCounted
## Pure GDScript MessagePack encoder/decoder (zero external plugins).
## Supports nil, bool, int64/uint64, float32/float64, str, bin, array, map, and ext/fixext.
## Thread-safety: all decode/encode functions are stateless static methods with zero shared
## mutable static state; each decode() allocates an isolated _Reader and StreamPeerBuffer,
## making concurrent WorkerThreadPool decoding of distinct PackedByteArrays race-free.

const DEFAULT_MAX_DEPTH: int = 32
const DEFAULT_MAX_NODES: int = 2000000
const MAX_U32_LEN: int = 0xFFFFFFFF


class DecodeResult:
	extends RefCounted
	var ok: bool = false
	var value: Variant = null
	var error: String = ""

	static func success(val: Variant) -> DecodeResult:
		var r: DecodeResult = DecodeResult.new()
		r.ok = true
		r.value = val
		return r

	static func failure(msg: String) -> DecodeResult:
		var r: DecodeResult = DecodeResult.new()
		r.ok = false
		r.error = msg
		return r


class EncodeResult:
	extends RefCounted
	var ok: bool = false
	var bytes: PackedByteArray = PackedByteArray()
	var error: String = ""

	static func success(data: PackedByteArray) -> EncodeResult:
		var r: EncodeResult = EncodeResult.new()
		r.ok = true
		r.bytes = data
		return r

	static func failure(msg: String) -> EncodeResult:
		var r: EncodeResult = EncodeResult.new()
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


static func decode(
	buf: PackedByteArray,
	max_depth: int = DEFAULT_MAX_DEPTH,
	max_nodes: int = DEFAULT_MAX_NODES,
) -> DecodeResult:
	if buf.is_empty():
		return DecodeResult.failure("empty_buffer")
	var reader: _Reader = _Reader.new(buf, max_depth, max_nodes)
	var res: DecodeResult = _decode_value(reader, 0)
	if not res.ok:
		return res
	if reader.remaining() != 0:
		return DecodeResult.failure("trailing_bytes:%d" % reader.remaining())
	return res


static func _decode_value(r: _Reader, depth: int) -> DecodeResult:
	if depth > r.max_depth:
		return DecodeResult.failure("max_depth_exceeded")
	r.node_count += 1
	if r.node_count > r.max_nodes:
		return DecodeResult.failure("max_nodes_exceeded")
	if r.remaining() < 1:
		return DecodeResult.failure("unexpected_eof")
	var tag: int = r.read_u8()

	if tag <= 0x7F:
		return DecodeResult.success(tag)
	if tag >= 0xE0:
		return DecodeResult.success(tag - 256)
	if tag >= 0xA0 and tag <= 0xBF:
		return _read_str(r, tag & 0x1F)
	if tag >= 0x90 and tag <= 0x9F:
		return _read_array(r, tag & 0x0F, depth + 1)
	if tag >= 0x80 and tag <= 0x8F:
		return _read_map(r, tag & 0x0F, depth + 1)

	match tag:
		0xC0:
			return DecodeResult.success(null)
		0xC2:
			return DecodeResult.success(false)
		0xC3:
			return DecodeResult.success(true)
		0xC4:
			if r.remaining() < 1:
				return DecodeResult.failure("eof_bin8_len")
			return _read_bin(r, r.read_u8())
		0xC5:
			if r.remaining() < 2:
				return DecodeResult.failure("eof_bin16_len")
			return _read_bin(r, r.read_u16())
		0xC6:
			if r.remaining() < 4:
				return DecodeResult.failure("eof_bin32_len")
			return _read_bin(r, r.read_u32())
		0xC7:
			if r.remaining() < 1:
				return DecodeResult.failure("eof_ext8_len")
			return _read_ext(r, r.read_u8())
		0xC8:
			if r.remaining() < 2:
				return DecodeResult.failure("eof_ext16_len")
			return _read_ext(r, r.read_u16())
		0xC9:
			if r.remaining() < 4:
				return DecodeResult.failure("eof_ext32_len")
			return _read_ext(r, r.read_u32())
		0xCA:
			if r.remaining() < 4:
				return DecodeResult.failure("eof_f32")
			var fv32: float = r.read_f32()
			if is_nan(fv32) or is_inf(fv32):
				return DecodeResult.failure("non_finite_float")
			return DecodeResult.success(fv32)
		0xCB:
			if r.remaining() < 8:
				return DecodeResult.failure("eof_f64")
			var fv64: float = r.read_f64()
			if is_nan(fv64) or is_inf(fv64):
				return DecodeResult.failure("non_finite_float")
			return DecodeResult.success(fv64)
		0xCC:
			if r.remaining() < 1:
				return DecodeResult.failure("eof_u8")
			return DecodeResult.success(r.read_u8())
		0xCD:
			if r.remaining() < 2:
				return DecodeResult.failure("eof_u16")
			return DecodeResult.success(r.read_u16())
		0xCE:
			if r.remaining() < 4:
				return DecodeResult.failure("eof_u32")
			return DecodeResult.success(r.read_u32())
		0xCF:
			if r.remaining() < 8:
				return DecodeResult.failure("eof_u64")
			if (r.data[r.pos] & 0x80) != 0:
				return DecodeResult.failure("uint64_overflow")
			return DecodeResult.success(r.read_u64())
		0xD0:
			if r.remaining() < 1:
				return DecodeResult.failure("eof_s8")
			return DecodeResult.success(r.read_s8())
		0xD1:
			if r.remaining() < 2:
				return DecodeResult.failure("eof_s16")
			return DecodeResult.success(r.read_s16())
		0xD2:
			if r.remaining() < 4:
				return DecodeResult.failure("eof_s32")
			return DecodeResult.success(r.read_s32())
		0xD3:
			if r.remaining() < 8:
				return DecodeResult.failure("eof_s64")
			return DecodeResult.success(r.read_s64())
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
			if r.remaining() < 1:
				return DecodeResult.failure("eof_str8_len")
			return _read_str(r, r.read_u8())
		0xDA:
			if r.remaining() < 2:
				return DecodeResult.failure("eof_str16_len")
			return _read_str(r, r.read_u16())
		0xDB:
			if r.remaining() < 4:
				return DecodeResult.failure("eof_str32_len")
			return _read_str(r, r.read_u32())
		0xDC:
			if r.remaining() < 2:
				return DecodeResult.failure("eof_arr16_len")
			return _read_array(r, r.read_u16(), depth + 1)
		0xDD:
			if r.remaining() < 4:
				return DecodeResult.failure("eof_arr32_len")
			return _read_array(r, r.read_u32(), depth + 1)
		0xDE:
			if r.remaining() < 2:
				return DecodeResult.failure("eof_map16_len")
			return _read_map(r, r.read_u16(), depth + 1)
		0xDF:
			if r.remaining() < 4:
				return DecodeResult.failure("eof_map32_len")
			return _read_map(r, r.read_u32(), depth + 1)
		_:
			return DecodeResult.failure("unsupported_tag:0x%02X" % tag)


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


static func _read_str(r: _Reader, n: int) -> DecodeResult:
	if n == 0:
		return DecodeResult.success("")
	if n < 0 or r.remaining() < n:
		return DecodeResult.failure("eof_str_body")
	var raw: PackedByteArray = r.read_bytes(n)
	if raw.has(0):
		return DecodeResult.failure("embedded_nul_in_str")
	if not _is_valid_utf8(raw):
		return DecodeResult.failure("invalid_utf8")
	return DecodeResult.success(raw.get_string_from_utf8())


static func _read_bin(r: _Reader, n: int) -> DecodeResult:
	if n == 0:
		return DecodeResult.success(PackedByteArray())
	if n < 0 or r.remaining() < n:
		return DecodeResult.failure("eof_bin_body")
	return DecodeResult.success(r.read_bytes(n))


static func _read_ext(r: _Reader, n: int) -> DecodeResult:
	if n < 0 or r.remaining() < n + 1:
		return DecodeResult.failure("eof_ext_body")
	var ext_type: int = r.read_s8()
	var ext_data: PackedByteArray = r.read_bytes(n) if n > 0 else PackedByteArray()
	return DecodeResult.success({"ext_type": ext_type, "data": ext_data})


static func _read_array(r: _Reader, count: int, depth: int) -> DecodeResult:
	if count < 0 or count > 1000000:
		return DecodeResult.failure("invalid_array_len")
	if count > r.remaining():
		return DecodeResult.failure("array_exceeds_remaining")
	if count > r.max_nodes - r.node_count:
		return DecodeResult.failure("max_nodes_exceeded")
	var arr: Array = []
	var _rsz_err: int = arr.resize(count)
	for i: int in range(count):
		var item_res: DecodeResult = _decode_value(r, depth)
		if not item_res.ok:
			return item_res
		arr[i] = item_res.value
	return DecodeResult.success(arr)


static func _read_map(r: _Reader, count: int, depth: int) -> DecodeResult:
	if count < 0 or count > 1000000:
		return DecodeResult.failure("invalid_map_len")
	if count * 2 > r.remaining():
		return DecodeResult.failure("map_exceeds_remaining")
	if count * 2 > r.max_nodes - r.node_count:
		return DecodeResult.failure("max_nodes_exceeded")
	var dict: Dictionary = {}
	for _i: int in range(count):
		var k_res: DecodeResult = _decode_value(r, depth)
		if not k_res.ok:
			return k_res
		var v_res: DecodeResult = _decode_value(r, depth)
		if not v_res.ok:
			return v_res
		dict[k_res.value] = v_res.value
	return DecodeResult.success(dict)


static func encode(val: Variant) -> EncodeResult:
	var spb: StreamPeerBuffer = StreamPeerBuffer.new()
	spb.big_endian = true
	var err: String = _encode_value(spb, val, 0)
	if err != "":
		return EncodeResult.failure(err)
	return EncodeResult.success(spb.data_array)


static func _encode_value(spb: StreamPeerBuffer, val: Variant, depth: int) -> String:
	if depth > DEFAULT_MAX_DEPTH:
		return "max_depth_exceeded"
	match typeof(val):
		TYPE_NIL:
			spb.put_u8(0xC0)
		TYPE_BOOL:
			var bval: bool = val
			spb.put_u8(0xC3 if bval else 0xC2)
		TYPE_INT:
			var n: int = val
			if n >= 0:
				if n <= 0x7F:
					spb.put_u8(n)
				elif n <= 0xFF:
					spb.put_u8(0xCC)
					spb.put_u8(n)
				elif n <= 0xFFFF:
					spb.put_u8(0xCD)
					spb.put_u16(n)
				elif n <= MAX_U32_LEN:
					spb.put_u8(0xCE)
					spb.put_u32(n)
				else:
					spb.put_u8(0xCF)
					spb.put_u64(n)
			else:
				if n >= -32:
					spb.put_u8(n & 0xFF)
				elif n >= -128:
					spb.put_u8(0xD0)
					spb.put_8(n)
				elif n >= -32768:
					spb.put_u8(0xD1)
					spb.put_16(n)
				elif n >= -2147483648:
					spb.put_u8(0xD2)
					spb.put_32(n)
				else:
					spb.put_u8(0xD3)
					spb.put_64(n)
		TYPE_FLOAT:
			var fval: float = val
			if is_nan(fval) or is_inf(fval):
				return "non_finite_float"
			spb.put_u8(0xCB)
			spb.put_double(fval)
		TYPE_STRING, TYPE_STRING_NAME:
			var sval: String = String(val)
			var raw: PackedByteArray = sval.to_utf8_buffer()
			var ln: int = raw.size()
			if ln > MAX_U32_LEN:
				return "str32_len_overflow"
			if ln <= 31:
				spb.put_u8(0xA0 | ln)
			elif ln <= 0xFF:
				spb.put_u8(0xD9)
				spb.put_u8(ln)
			elif ln <= 0xFFFF:
				spb.put_u8(0xDA)
				spb.put_u16(ln)
			else:
				spb.put_u8(0xDB)
				spb.put_u32(ln)
			var put_err: Error = spb.put_data(raw)
			if put_err != OK:
				return "put_str_failed:%d" % put_err
		TYPE_PACKED_BYTE_ARRAY:
			var bin: PackedByteArray = val
			var bln: int = bin.size()
			if bln > MAX_U32_LEN:
				return "bin32_len_overflow"
			if bln <= 0xFF:
				spb.put_u8(0xC4)
				spb.put_u8(bln)
			elif bln <= 0xFFFF:
				spb.put_u8(0xC5)
				spb.put_u16(bln)
			else:
				spb.put_u8(0xC6)
				spb.put_u32(bln)
			var put_berr: Error = spb.put_data(bin)
			if put_berr != OK:
				return "put_bin_failed:%d" % put_berr
		TYPE_ARRAY:
			var arr: Array = val
			var aln: int = arr.size()
			if aln > MAX_U32_LEN:
				return "arr32_len_overflow"
			if aln <= 15:
				spb.put_u8(0x90 | aln)
			elif aln <= 0xFFFF:
				spb.put_u8(0xDC)
				spb.put_u16(aln)
			else:
				spb.put_u8(0xDD)
				spb.put_u32(aln)
			for item: Variant in arr:
				var e: String = _encode_value(spb, item, depth + 1)
				if e != "":
					return e
		TYPE_DICTIONARY:
			var dict: Dictionary = val
			var dln: int = dict.size()
			if dln > MAX_U32_LEN:
				return "map32_len_overflow"
			if dln <= 15:
				spb.put_u8(0x80 | dln)
			elif dln <= 0xFFFF:
				spb.put_u8(0xDE)
				spb.put_u16(dln)
			else:
				spb.put_u8(0xDF)
				spb.put_u32(dln)
			for k: Variant in dict.keys():
				var ke: String = _encode_value(spb, k, depth + 1)
				if ke != "":
					return ke
				var ve: String = _encode_value(spb, dict[k], depth + 1)
				if ve != "":
					return ve
		_:
			return "unsupported_variant_type:%d" % typeof(val)
	return ""
