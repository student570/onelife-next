@tool
class_name ChunkHydrationQueue
extends RefCounted
## Deduplicated per-tile hydration queue for time-budgeted chunk instantiation.

var _jobs: Dictionary = {}
var _order: Array[Vector2i] = []


func enqueue(
	coord: Vector2i,
	oid: int,
	biome_id: int,
	has_biome: bool,
	is_hydrated: bool,
) -> void:
	if not _jobs.has(coord):
		_order.append(coord)
	_jobs[coord] = {
		"coord": coord,
		"oid": oid,
		"biome_id": biome_id,
		"has_biome": has_biome,
		"is_hydrated": is_hydrated,
	}


func remove_coord(coord: Vector2i) -> void:
	_jobs.erase(coord)


func pop_batch(max_count: int) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	while not _order.is_empty() and out.size() < max_count:
		var coord: Vector2i = _order.pop_front()
		if _jobs.has(coord):
			var job: Dictionary = _jobs[coord]
			_jobs.erase(coord)
			out.append(job)
	return out


func purge_chunk(chunk_key: Vector2i, chunk_size: int) -> void:
	if _jobs.is_empty():
		return
	var to_remove: Array[Vector2i] = []
	for coord_v: Variant in _jobs.keys():
		var coord: Vector2i = coord_v
		var cx: int = floori(float(coord.x) / float(chunk_size))
		var cy: int = floori(float(coord.y) / float(chunk_size))
		if cx == chunk_key.x and cy == chunk_key.y:
			to_remove.append(coord)
	for c: Vector2i in to_remove:
		_jobs.erase(c)


func clear() -> void:
	_jobs.clear()
	_order.clear()


func pending_count() -> int:
	return _jobs.size()


static func tile_to_chunk(tile: Vector2i, chunk_size: int) -> Vector2i:
	return Vector2i(floori(float(tile.x) / float(chunk_size)), floori(float(tile.y) / float(chunk_size)))


func cull_far_chunks(
	center_chunk: Vector2i,
	cull_radius: int,
	chunk_size: int,
	hydrated_chunks: Dictionary,
	quad_biomes: Dictionary,
	quad_nodes: Dictionary,
	tile_nodes: Dictionary,
	tiles: Dictionary,
	ground_nodes: Dictionary,
	ground_biomes: Dictionary,
	floor_nodes: Dictionary = {},
) -> void:
	var to_unload: Array[Vector2i] = []
	for ck_v: Variant in hydrated_chunks.keys():
		var ck: Vector2i = ck_v
		var dist: int = maxi(absi(ck.x - center_chunk.x), absi(ck.y - center_chunk.y))
		if dist > cull_radius:
			to_unload.append(ck)
	for ck: Vector2i in to_unload:
		purge_chunk(ck, chunk_size)
		hydrated_chunks.erase(ck)
		for qi: int in range(4):
			var qk: Vector2i = Vector2i(ck.x * 2 + (qi % 2), ck.y * 2 + int(qi / 2))
			quad_biomes.erase(qk)
			if quad_nodes.has(qk):
				var qn_v: Variant = quad_nodes[qk]
				if qn_v is Node:
					var qn: Node = qn_v
					qn.queue_free()
				quad_nodes.erase(qk)
		_erase_chunk_coords(tile_nodes, ck, chunk_size, true)
		_erase_chunk_coords(tiles, ck, chunk_size, false)
		_erase_chunk_coords(ground_nodes, ck, chunk_size, true)
		_erase_chunk_coords(ground_biomes, ck, chunk_size, false)
		if not floor_nodes.is_empty():
			_erase_chunk_coords(floor_nodes, ck, chunk_size, true)


static func _erase_chunk_coords(
	store: Dictionary, chunk_key: Vector2i, chunk_size: int, free_nodes: bool
) -> void:
	var keys_to_erase: Array[Vector2i] = []
	for c_v: Variant in store.keys():
		var c: Vector2i = c_v
		if tile_to_chunk(c, chunk_size) == chunk_key:
			keys_to_erase.append(c)
	for c: Vector2i in keys_to_erase:
		if free_nodes:
			var n_v: Variant = store[c]
			if n_v is Node:
				var n: Node = n_v
				n.queue_free()
		store.erase(c)
