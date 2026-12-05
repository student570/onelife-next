@tool
class_name AssetIconImageOps
extends RefCounted
## Low-level CPU image compositing, tinting, rotation, additive blending, and fitting helpers for icons.


static func extract_layer_color(layer: Dictionary) -> Color:
	if layer.has("color"):
		var cv: Variant = layer["color"]
		if cv is Color:
			var c_val: Color = cv
			return c_val
		if cv is Array:
			var arr: Array = cv
			if arr.size() >= 3:
				var ca: float = float(arr[3]) if arr.size() >= 4 else 1.0
				return Color(float(arr[0]), float(arr[1]), float(arr[2]), ca)
	return Color(
		float(layer.get("r", 1.0)),
		float(layer.get("g", 1.0)),
		float(layer.get("b", 1.0)),
		float(layer.get("a", 1.0)),
	)


static func tint_image_inplace(img: Image, tint: Color) -> void:
	if tint.is_equal_approx(Color.WHITE):
		return
	if img.is_compressed():
		var _dec_err: Error = img.decompress()
	if img.has_mipmaps():
		img.clear_mipmaps()
	var w: int = img.get_width()
	var h: int = img.get_height()
	if img.get_format() == Image.FORMAT_RGBA8:
		var data: PackedByteArray = img.get_data()
		var n: int = data.size()
		var tr: float = tint.r
		var tg: float = tint.g
		var tb: float = tint.b
		var ta: float = tint.a
		var scale_a: bool = ta < 0.9999
		var idx: int = 0
		while idx < n:
			var a: int = data[idx + 3]
			if a > 0:
				data[idx] = clampi(int(float(data[idx]) * tr + 0.5), 0, 255)
				data[idx + 1] = clampi(int(float(data[idx + 1]) * tg + 0.5), 0, 255)
				data[idx + 2] = clampi(int(float(data[idx + 2]) * tb + 0.5), 0, 255)
				if scale_a:
					data[idx + 3] = clampi(int(float(a) * ta + 0.5), 0, 255)
			idx += 4
		img.set_data(w, h, false, Image.FORMAT_RGBA8, data)
		return
	for py: int in range(h):
		for px: int in range(w):
			var c: Color = img.get_pixel(px, py)
			if c.a > 0.0:
				img.set_pixel(px, py, Color(c.r * tint.r, c.g * tint.g, c.b * tint.b, c.a * tint.a))


static func is_icon_layer_age_filtered(layer: Dictionary, render_age: float = 20.0) -> bool:
	var age_start: float = float(layer.get("age_start", -1.0))
	var age_end: float = float(layer.get("age_end", -1.0))
	if age_start < 0.0 and age_end < 0.0:
		return false
	if age_start >= 0.0 and render_age < age_start:
		return true
	if age_end >= 0.0 and age_end < 60.0 and render_age >= age_end:
		return true
	return false


static func sample_pixel_clamped(img: Image, x: int, y: int, w: int, h: int) -> Color:
	if x < 0 or x >= w or y < 0 or y >= h:
		return Color(0.0, 0.0, 0.0, 0.0)
	return img.get_pixel(x, y)


static func rotate_image(src: Image, rot_rad: float) -> Image:
	if src.is_compressed():
		var _dec_err: Error = src.decompress()
	if src.has_mipmaps():
		src.clear_mipmaps()
	var norm: float = fposmod(rot_rad, TAU)
	if norm < 0.001 or absf(norm - TAU) < 0.001:
		return src
	if absf(norm - PI * 0.5) < 0.001:
		src.rotate_90(CLOCKWISE)
		return src
	if absf(norm - PI) < 0.001:
		src.rotate_180()
		return src
	if absf(norm - PI * 1.5) < 0.001:
		src.rotate_90(COUNTERCLOCKWISE)
		return src

	var sw: int = src.get_width()
	var sh: int = src.get_height()
	var cos_r: float = cos(rot_rad)
	var sin_r: float = sin(rot_rad)
	var abs_c: float = absf(cos_r)
	var abs_s: float = absf(sin_r)
	var dw: int = maxi(1, ceili(float(sw) * abs_c + float(sh) * abs_s))
	var dh: int = maxi(1, ceili(float(sw) * abs_s + float(sh) * abs_c))
	var scx: float = float(sw) * 0.5
	var scy: float = float(sh) * 0.5
	var dcx: float = float(dw) * 0.5
	var dcy: float = float(dh) * 0.5
	var src_rgba: Image = src
	if src_rgba.has_mipmaps() or src_rgba.get_format() != Image.FORMAT_RGBA8:
		var dup_v: Variant = src_rgba.duplicate()
		if dup_v is Image:
			src_rgba = dup_v
			if src_rgba.has_mipmaps():
				src_rgba.clear_mipmaps()
			if src_rgba.get_format() != Image.FORMAT_RGBA8:
				src_rgba.convert(Image.FORMAT_RGBA8)
	var src_data: PackedByteArray = src_rgba.get_data()
	var out_data: PackedByteArray = PackedByteArray()
	out_data.resize(dw * dh * 4)
	var row_stride: int = sw * 4
	for dy: int in range(dh):
		var fy: float = (float(dy) + 0.5) - dcy
		var base_sx: float = fy * sin_r + scx - 0.5
		var base_sy: float = fy * cos_r + scy - 0.5
		var dst_row: int = dy * dw * 4
		for dx: int in range(dw):
			var fx: float = (float(dx) + 0.5) - dcx
			var sx: float = fx * cos_r + base_sx
			var sy: float = -fx * sin_r + base_sy
			var x0: int = floori(sx)
			var y0: int = floori(sy)
			if x0 + 1 < 0 or x0 >= sw or y0 + 1 < 0 or y0 >= sh:
				continue
			var tx: float = sx - float(x0)
			var ty: float = sy - float(y0)
			var w00: float = (1.0 - tx) * (1.0 - ty)
			var w10: float = tx * (1.0 - ty)
			var w01: float = (1.0 - tx) * ty
			var w11: float = tx * ty
			var out_a: float = 0.0
			var acc_r: float = 0.0
			var acc_g: float = 0.0
			var acc_b: float = 0.0
			if y0 >= 0 and y0 < sh:
				var r0: int = y0 * row_stride
				if x0 >= 0 and x0 < sw:
					var i00: int = r0 + x0 * 4
					var a00: float = float(src_data[i00 + 3])
					if a00 > 0.0:
						var fa00: float = a00 * w00
						out_a += fa00
						acc_r += float(src_data[i00]) * fa00
						acc_g += float(src_data[i00 + 1]) * fa00
						acc_b += float(src_data[i00 + 2]) * fa00
				var x1: int = x0 + 1
				if x1 >= 0 and x1 < sw:
					var i10: int = r0 + x1 * 4
					var a10: float = float(src_data[i10 + 3])
					if a10 > 0.0:
						var fa10: float = a10 * w10
						out_a += fa10
						acc_r += float(src_data[i10]) * fa10
						acc_g += float(src_data[i10 + 1]) * fa10
						acc_b += float(src_data[i10 + 2]) * fa10
			var y1: int = y0 + 1
			if y1 >= 0 and y1 < sh:
				var r1: int = y1 * row_stride
				if x0 >= 0 and x0 < sw:
					var i01: int = r1 + x0 * 4
					var a01: float = float(src_data[i01 + 3])
					if a01 > 0.0:
						var fa01: float = a01 * w01
						out_a += fa01
						acc_r += float(src_data[i01]) * fa01
						acc_g += float(src_data[i01 + 1]) * fa01
						acc_b += float(src_data[i01 + 2]) * fa01
				var x1b: int = x0 + 1
				if x1b >= 0 and x1b < sw:
					var i11: int = r1 + x1b * 4
					var a11: float = float(src_data[i11 + 3])
					if a11 > 0.0:
						var fa11: float = a11 * w11
						out_a += fa11
						acc_r += float(src_data[i11]) * fa11
						acc_g += float(src_data[i11 + 1]) * fa11
						acc_b += float(src_data[i11 + 2]) * fa11
			if out_a <= 0.0255:
				continue
			var oi: int = dst_row + dx * 4
			out_data[oi] = clampi(int(acc_r / out_a + 0.5), 0, 255)
			out_data[oi + 1] = clampi(int(acc_g / out_a + 0.5), 0, 255)
			out_data[oi + 2] = clampi(int(acc_b / out_a + 0.5), 0, 255)
			out_data[oi + 3] = clampi(int(out_a + 0.5), 0, 255)
	return Image.create_from_data(dw, dh, false, Image.FORMAT_RGBA8, out_data)


static func blend_additive_rect(dst: Image, src: Image, dx: int, dy: int) -> void:
	if dst.has_mipmaps():
		dst.clear_mipmaps()
	if src.has_mipmaps():
		src.clear_mipmaps()
	var dst_w: int = dst.get_width()
	var dst_h: int = dst.get_height()
	var src_w: int = src.get_width()
	var src_h: int = src.get_height()
	if dst.get_format() == Image.FORMAT_RGBA8 and src.get_format() == Image.FORMAT_RGBA8:
		var sx_start: int = maxi(0, -dx)
		var sy_start: int = maxi(0, -dy)
		var sx_end: int = mini(src_w, dst_w - dx)
		var sy_end: int = mini(src_h, dst_h - dy)
		if sx_start >= sx_end or sy_start >= sy_end:
			return
		var dst_data: PackedByteArray = dst.get_data()
		var src_data: PackedByteArray = src.get_data()
		for sy: int in range(sy_start, sy_end):
			var src_row: int = sy * src_w * 4
			var dst_row: int = (dy + sy) * dst_w * 4
			for sx: int in range(sx_start, sx_end):
				var si: int = src_row + sx * 4
				var sa: int = src_data[si + 3]
				if sa <= 0:
					continue
				var di: int = dst_row + (dx + sx) * 4
				var da: int = dst_data[di + 3]
				var na: int = mini(255, da + sa)
				if na <= 0:
					continue
				var inv_na: float = 1.0 / float(na)
				var da_f: float = float(da)
				var sa_f: float = float(sa)
				dst_data[di] = mini(255, int((float(dst_data[di]) * da_f + float(src_data[si]) * sa_f) * inv_na + 0.5))
				dst_data[di + 1] = mini(255, int((float(dst_data[di + 1]) * da_f + float(src_data[si + 1]) * sa_f) * inv_na + 0.5))
				dst_data[di + 2] = mini(255, int((float(dst_data[di + 2]) * da_f + float(src_data[si + 2]) * sa_f) * inv_na + 0.5))
				dst_data[di + 3] = na
		dst.set_data(dst_w, dst_h, false, Image.FORMAT_RGBA8, dst_data)
		return
	for sy: int in range(src_h):
		var ty: int = dy + sy
		if ty < 0 or ty >= dst_h:
			continue
		for sx: int in range(src_w):
			var tx: int = dx + sx
			if tx < 0 or tx >= dst_w:
				continue
			var sc: Color = src.get_pixel(sx, sy)
			if sc.a <= 0.0:
				continue
			var dc: Color = dst.get_pixel(tx, ty)
			var na_f: float = minf(1.0, dc.a + sc.a)
			if na_f <= 0.0:
				continue
			var nr: float = minf(1.0, (dc.r * dc.a + sc.r * sc.a) / na_f)
			var ng: float = minf(1.0, (dc.g * dc.a + sc.g * sc.a) / na_f)
			var nb: float = minf(1.0, (dc.b * dc.a + sc.b * sc.a) / na_f)
			dst.set_pixel(tx, ty, Color(nr, ng, nb, na_f))


static func crop_and_fit_icon_image(src_img: Image, icon_size: int) -> ImageTexture:
	var work: Image = src_img
	if work.is_compressed() or work.has_mipmaps() or work.get_format() != Image.FORMAT_RGBA8:
		var dup_v: Variant = work.duplicate()
		if dup_v is Image:
			work = dup_v
			if work.is_compressed():
				var _dec_err: Error = work.decompress()
			if work.has_mipmaps():
				work.clear_mipmaps()
			if work.get_format() != Image.FORMAT_RGBA8:
				work.convert(Image.FORMAT_RGBA8)
	var used: Rect2i = work.get_used_rect()
	var cropped: Image = work
	if used.size.x > 0 and used.size.y > 0:
		cropped = work.get_region(used)
	else:
		var dup_v2: Variant = work.duplicate()
		if dup_v2 is Image:
			cropped = dup_v2
	var cw: int = cropped.get_width()
	var ch: int = cropped.get_height()
	if cw <= 0 or ch <= 0:
		var blank: Image = Image.create(icon_size, icon_size, false, Image.FORMAT_RGBA8)
		return ImageTexture.create_from_image(blank)
	var fit_scale: float = float(icon_size) / float(maxi(cw, ch))
	var dst_w: int = clampi(roundi(float(cw) * fit_scale), 1, icon_size)
	var dst_h: int = clampi(roundi(float(ch) * fit_scale), 1, icon_size)
	if dst_w != cw or dst_h != ch:
		cropped.resize(dst_w, dst_h, Image.INTERPOLATE_BILINEAR)
	var out_img: Image = Image.create(icon_size, icon_size, false, Image.FORMAT_RGBA8)
	var pad_x: int = int((icon_size - dst_w) / 2)
	var pad_y: int = int((icon_size - dst_h) / 2)
	out_img.blend_rect(cropped, Rect2i(0, 0, dst_w, dst_h), Vector2i(pad_x, pad_y))
	return ImageTexture.create_from_image(out_img)
