class_name CompassBiomeStore
extends RefCounted
## Biome chunk storage and ingestion helpers for CompassWidget.


static func store_chunk_bytes(widget: CompassWidget, ck: Vector2i, packed: PackedByteArray) -> bool:
	if packed.size() != CompassWidget.BIOME_CHUNK_BYTES:
		return false
	if widget._biome_chunks.has(ck):
		var prev_v: Variant = widget._biome_chunks[ck]
		if prev_v is PackedByteArray:
			var prev_bytes: PackedByteArray = prev_v
			if prev_bytes == packed:
				return false
		widget._biome_chunks[ck] = packed.duplicate()
		if widget._minimap_canvas != null:
			widget._minimap_canvas.mark_terrain_dirty()
		return true
	while widget._biome_chunks.size() >= CompassWidget.MAX_BIOME_CHUNKS and not widget._biome_chunk_order.is_empty():
		var oldest_ck: Vector2i = widget._biome_chunk_order.pop_front()
		var _er: bool = widget._biome_chunks.erase(oldest_ck)
	widget._biome_chunk_order.append(ck)
	widget._biome_chunks[ck] = packed.duplicate()
	if widget._minimap_canvas != null:
		widget._minimap_canvas.mark_terrain_dirty()
	return true


static func set_tile_biome(widget: CompassWidget, tile: Vector2i, biome_id: int) -> void:
	var ck: Vector2i = Vector2i(
		floori(float(tile.x) / float(CompassWidget.BIOME_CHUNK_SIZE)),
		floori(float(tile.y) / float(CompassWidget.BIOME_CHUNK_SIZE)),
	)
	var lx: int = posmod(tile.x, CompassWidget.BIOME_CHUNK_SIZE)
	var ly: int = posmod(tile.y, CompassWidget.BIOME_CHUNK_SIZE)
	var bval: int = clampi(biome_id, 0, CompassWidget.BIOME_EMPTY_BYTE - 1)
	var packed: PackedByteArray
	if widget._biome_chunks.has(ck) and widget._biome_chunks[ck] is PackedByteArray:
		packed = widget._biome_chunks[ck]
		var idx: int = ly * CompassWidget.BIOME_CHUNK_SIZE + lx
		if int(packed[idx]) == bval:
			return
		packed[idx] = bval
		widget._biome_chunks[ck] = packed
	else:
		packed = PackedByteArray()
		var _rsz: int = packed.resize(CompassWidget.BIOME_CHUNK_BYTES)
		packed.fill(CompassWidget.BIOME_EMPTY_BYTE)
		packed[ly * CompassWidget.BIOME_CHUNK_SIZE + lx] = bval
		while widget._biome_chunks.size() >= CompassWidget.MAX_BIOME_CHUNKS and not widget._biome_chunk_order.is_empty():
			var oldest_ck: Vector2i = widget._biome_chunk_order.pop_front()
			var _er: bool = widget._biome_chunks.erase(oldest_ck)
		widget._biome_chunk_order.append(ck)
		widget._biome_chunks[ck] = packed
	if widget._minimap_canvas != null:
		widget._minimap_canvas.mark_terrain_dirty()


static func update_biome_chunks(widget: CompassWidget, chunks_data: Variant) -> bool:
	if not (chunks_data is Dictionary):
		return false
	var cd: Dictionary = chunks_data
	var updated: bool = false
	for key_v: Variant in cd.keys():
		if not (key_v is Vector2i):
			continue
		var kvec: Vector2i = key_v
		var val_v: Variant = cd[key_v]
		if typeof(val_v) == TYPE_INT or typeof(val_v) == TYPE_FLOAT:
			set_tile_biome(widget, kvec, int(val_v))
			updated = true
		elif val_v is PackedByteArray:
			var pb: PackedByteArray = val_v
			if store_chunk_bytes(widget, kvec, pb):
				updated = true
		elif val_v is PackedInt32Array:
			var p_arr: PackedInt32Array = val_v
			if apply_chunk_biome_packed(widget, kvec, p_arr):
				updated = true
		elif val_v is Array:
			var a_arr: Array = val_v
			if apply_chunk_biome_array(widget, kvec, a_arr):
				updated = true
		elif val_v is Dictionary:
			var sub: Dictionary = val_v
			var raw_b: Variant = sub.get("biomes", [])
			var csize_d: int = int(sub.get("chunk_size", CompassWidget.DEFAULT_CHUNK_SIZE))
			if csize_d <= 0:
				csize_d = CompassWidget.DEFAULT_CHUNK_SIZE
			if raw_b is PackedByteArray:
				var pbd: PackedByteArray = raw_b
				if csize_d == CompassWidget.BIOME_CHUNK_SIZE and pbd.size() == CompassWidget.BIOME_CHUNK_BYTES:
					if store_chunk_bytes(widget, kvec, pbd):
						updated = true
			elif raw_b is PackedInt32Array:
				var pb_arr: PackedInt32Array = raw_b
				if apply_chunk_biome_packed(widget, kvec, pb_arr, csize_d):
					updated = true
			elif raw_b is Array:
				var ab_arr: Array = raw_b
				if apply_chunk_biome_array(widget, kvec, ab_arr, csize_d):
					updated = true
	return updated


static func apply_chunk_biome_packed(
	widget: CompassWidget, cc: Vector2i, arr: PackedInt32Array, explicit_size: int = 0
) -> bool:
	var arr_len: int = arr.size()
	if arr_len <= 0:
		return false
	var csize: int = explicit_size if explicit_size > 0 else CompassWidget.DEFAULT_CHUNK_SIZE
	if explicit_size <= 0:
		var side: int = roundi(sqrt(float(arr_len)))
		if side * side == arr_len and side > 0:
			csize = side
	if csize == CompassWidget.BIOME_CHUNK_SIZE and arr_len == CompassWidget.BIOME_CHUNK_BYTES:
		var packed: PackedByteArray = PackedByteArray()
		var _rsz: int = packed.resize(CompassWidget.BIOME_CHUNK_BYTES)
		for idx: int in range(CompassWidget.BIOME_CHUNK_BYTES):
			packed[idx] = clampi(arr[idx], 0, CompassWidget.BIOME_EMPTY_BYTE - 1)
		return store_chunk_bytes(widget, cc, packed)
	for idx: int in range(arr_len):
		var lx: int = idx % csize
		var ly: int = idx / csize
		set_tile_biome(widget, Vector2i(cc.x * csize + lx, cc.y * csize + ly), arr[idx])
	return true


static func apply_chunk_biome_array(
	widget: CompassWidget, cc: Vector2i, arr: Array, explicit_size: int = 0
) -> bool:
	var arr_len: int = arr.size()
	if arr_len <= 0:
		return false
	var csize: int = explicit_size if explicit_size > 0 else CompassWidget.DEFAULT_CHUNK_SIZE
	if explicit_size <= 0:
		var side: int = roundi(sqrt(float(arr_len)))
		if side * side == arr_len and side > 0:
			csize = side
	if csize == CompassWidget.BIOME_CHUNK_SIZE and arr_len == CompassWidget.BIOME_CHUNK_BYTES:
		var packed: PackedByteArray = PackedByteArray()
		var _rsz: int = packed.resize(CompassWidget.BIOME_CHUNK_BYTES)
		for idx: int in range(CompassWidget.BIOME_CHUNK_BYTES):
			packed[idx] = clampi(int(arr[idx]), 0, CompassWidget.BIOME_EMPTY_BYTE - 1)
		return store_chunk_bytes(widget, cc, packed)
	for idx: int in range(arr_len):
		var lx: int = idx % csize
		var ly: int = idx / csize
		set_tile_biome(widget, Vector2i(cc.x * csize + lx, cc.y * csize + ly), int(arr[idx]))
	return true


static func get_biome_tile_count(widget: CompassWidget) -> int:
	var total: int = 0
	for raw_v: Variant in widget._biome_chunks.values():
		if raw_v is PackedByteArray:
			var packed: PackedByteArray = raw_v
			for i: int in range(packed.size()):
				if int(packed[i]) != CompassWidget.BIOME_EMPTY_BYTE:
					total += 1
	return total
