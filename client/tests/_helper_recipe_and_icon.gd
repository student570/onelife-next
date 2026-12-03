extends RefCounted
## Shared texture and UI tree helpers for recipe and icon regression tests.


static func make_solid_tex(w: int, h: int, col: Color) -> ImageTexture:
	var img: Image = Image.create(w, h, false, Image.FORMAT_RGBA8)
	img.fill(col)
	return ImageTexture.create_from_image(img)


static func make_left_half_tex(w: int, h: int, left_col: Color) -> ImageTexture:
	var img: Image = Image.create(w, h, false, Image.FORMAT_RGBA8)
	for py: int in range(h):
		for px: int in range(int(w / 2)):
			img.set_pixel(px, py, left_col)
	return ImageTexture.create_from_image(img)


static func find_first_vbox(node: Node) -> VBoxContainer:
	for ch: Node in node.get_children():
		if ch is VBoxContainer:
			return ch as VBoxContainer
		var found: VBoxContainer = find_first_vbox(ch)
		if found != null:
			return found
	return null


static func has_label_with_text(node: Node, needle: String) -> bool:
	if node is Label and (node as Label).text == needle:
		return true
	for ch: Node in node.get_children():
		if has_label_with_text(ch, needle):
			return true
	return false
