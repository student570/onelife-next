@tool
class_name MsgPack
extends RefCounted
## Pure GDScript MessagePack encoder/decoder (zero external plugins).
## Supports nil, bool, int64/uint64, float32/float64, str, bin, array, map, and ext/fixext.
## Thread-safety: all decode/encode functions are stateless static methods with zero shared
## mutable static state; each decode() allocates an isolated reader and StreamPeerBuffer,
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


static func decode(
	buf: PackedByteArray,
	max_depth: int = DEFAULT_MAX_DEPTH,
	max_nodes: int = DEFAULT_MAX_NODES,
) -> DecodeResult:
	var raw: MsgPackDecoder._Res = MsgPackDecoder.decode_raw(buf, max_depth, max_nodes)
	if raw.ok:
		return DecodeResult.success(raw.value)
	return DecodeResult.failure(raw.error)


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
