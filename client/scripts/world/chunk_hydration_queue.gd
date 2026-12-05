@tool
class_name ChunkHydrationQueue
extends RefCounted
## Deduplicated per-tile hydration queue for time-budgeted chunk instantiation.
## Supports O(1) cursor-based popping, near-priority lanes, capacity capping, and chunk-indexed culling.

const MAX_QUEUE_CAPACITY: int = 16384
const COMPACT_THRESHOLD: int = 1024

var _jobs: Dictionary = {}
var _near_order: Array[Vector2i] = []
var _near_head: int = 0
var _far_order: Array[Vector2i] = []
var _far_head: int = 0
var _overflow_chunks: Dictionary = {}
var _evicted_far_coords: Array[Vector2i] = []


func enqueue(
	coord: Vector2i,
	oid: int,
	biome_id: int = 0,
	has_biome: bool = false,
	is_hydrated: bool = false,
	floor_id: int = 0,
	priority_near: bool = false,
) -> bool:
	var existed: bool = _jobs.has(coord)
	var effective_near: bool = priority_near
	if not existed:
		if _jobs.size() >= MAX_QUEUE_CAPACITY:
			if priority_near:
				if not _evict_one_far():
					return false
			else:
				return false
		if priority_near:
			_near_order.append(coord)
		else:
			_far_order.append(coord)
	else:
		var prev_job: Dictionary = _jobs[coord]
		var prev_near: bool = bool(prev_job.get("priority_near", false))
		effective_near = prev_near or priority_near
		if priority_near and not prev_near:
			_near_order.append(coord)

	_jobs[coord] = {
		"coord": coord,
		"oid": oid,
		"biome_id": biome_id,
		"has_biome": has_biome,
		"is_hydrated": is_hydrated,
		"floor_id": floor_id,
		"priority_near": effective_near,
	}
	_maybe_compact_tombstones()
	return true


func _evict_one_far() -> bool:
	while _far_head < _far_order.size():
		var coord: Vector2i = _far_order[_far_head]
		_far_head += 1
		if _jobs.has(coord):
			var j: Dictionary = _jobs[coord]
			if not bool(j.get("priority_near", false)):
				var _er: bool = _jobs.erase(coord)
				_evicted_far_coords.append(coord)
				_maybe_compact_far()
				return true
	_maybe_compact_far()
	return false


func mark_overflow_chunk(chunk_key: Vector2i) -> void:
	_overflow_chunks[chunk_key] = true


func erase_overflow_chunk(chunk_key: Vector2i) -> void:
	var _eo: bool = _overflow_chunks.erase(chunk_key)


func is_overflow_chunk(chunk_key: Vector2i) -> bool:
	return _overflow_chunks.has(chunk_key)


func has_overflow_chunks() -> bool:
	return not _overflow_chunks.is_empty()


func get_overflow_chunk_keys() -> Array[Vector2i]:
	var out: Array[Vector2i] = []
	for ck_v: Variant in _overflow_chunks.keys():
		var ck: Vector2i = ck_v
		out.append(ck)
	return out


func drain_evicted_coords() -> Array[Vector2i]:
	if _evicted_far_coords.is_empty():
		return []
	var out: Array[Vector2i] = _evicted_far_coords.duplicate()
	_evicted_far_coords.clear()
	return out


func has_coord(coord: Vector2i) -> bool:
	return _jobs.has(coord)


func remaining_capacity() -> int:
	return maxi(0, MAX_QUEUE_CAPACITY - _jobs.size())


func remove_coord(coord: Vector2i) -> void:
	var _er: bool = _jobs.erase(coord)
	_maybe_compact_tombstones()


func pop_one() -> Dictionary:
	if _jobs.is_empty():
		return {}
	while _near_head < _near_order.size():
		var coord: Vector2i = _near_order[_near_head]
		_near_head += 1
		if _jobs.has(coord):
			var job: Dictionary = _jobs[coord]
			var _er: bool = _jobs.erase(coord)
			_maybe_compact_near()
			if _jobs.is_empty():
				_reset_job_orders()
			return job
	_maybe_compact_near()

	while _far_head < _far_order.size():
		var coord: Vector2i = _far_order[_far_head]
		_far_head += 1
		if _jobs.has(coord):
			var job: Dictionary = _jobs[coord]
			var _er: bool = _jobs.erase(coord)
			_maybe_compact_far()
			if _jobs.is_empty():
				_reset_job_orders()
			return job
	_maybe_compact_far()
	if _jobs.is_empty():
		_reset_job_orders()
	return {}


func pop_batch(max_count: int) -> Array[Dictionary]:
	var out: Array[Dictionary] = []
	if max_count <= 0 or _jobs.is_empty():
		return out
	while _near_head < _near_order.size() and out.size() < max_count:
		var coord: Vector2i = _near_order[_near_head]
		_near_head += 1
		if _jobs.has(coord):
			var job: Dictionary = _jobs[coord]
			var _er: bool = _jobs.erase(coord)
			out.append(job)
	_maybe_compact_near()

	while _far_head < _far_order.size() and out.size() < max_count:
		var coord: Vector2i = _far_order[_far_head]
		_far_head += 1
		if _jobs.has(coord):
			var job: Dictionary = _jobs[coord]
			var _er: bool = _jobs.erase(coord)
			out.append(job)
	_maybe_compact_far()
	if _jobs.is_empty():
		_reset_job_orders()
	return out


func _maybe_compact_near() -> void:
	if _near_head >= _near_order.size():
		_near_order.clear()
		_near_head = 0
	elif _near_head >= COMPACT_THRESHOLD and _near_head * 2 >= _near_order.size():
		_near_order = _near_order.slice(_near_head)
		_near_head = 0


func _maybe_compact_far() -> void:
	if _far_head >= _far_order.size():
		_far_order.clear()
		_far_head = 0
	elif _far_head >= COMPACT_THRESHOLD and _far_head * 2 >= _far_order.size():
		_far_order = _far_order.slice(_far_head)
		_far_head = 0


func purge_chunk(chunk_key: Vector2i, chunk_size: int) -> void:
	var _eov: bool = _overflow_chunks.erase(chunk_key)
	if _jobs.is_empty():
		return
	var to_remove: Array[Vector2i] = []
	for coord_v: Variant in _jobs.keys():
		var coord: Vector2i = coord_v
		if tile_to_chunk(coord, chunk_size) == chunk_key:
			to_remove.append(coord)
	for c: Vector2i in to_remove:
		var _er: bool = _jobs.erase(c)
	_maybe_compact_tombstones()


func purge_chunks_set(unload_set: Dictionary, chunk_size: int) -> void:
	if unload_set.is_empty():
		return
	for ck_v: Variant in unload_set.keys():
		var _eov: bool = _overflow_chunks.erase(ck_v)
	if _jobs.is_empty():
		return
	var to_remove: Array[Vector2i] = []
	for coord_v: Variant in _jobs.keys():
		var coord: Vector2i = coord_v
		if unload_set.has(tile_to_chunk(coord, chunk_size)):
			to_remove.append(coord)
	for c: Vector2i in to_remove:
		var _er: bool = _jobs.erase(c)
	if _jobs.is_empty():
		_reset_job_orders()
	else:
		_compact_live_orders()


func _maybe_compact_tombstones() -> void:
	if _jobs.is_empty():
		_reset_job_orders()
		return
	var total_orders: int = _near_order.size() + _far_order.size()
	if total_orders > maxi(COMPACT_THRESHOLD, _jobs.size() * 4):
		_compact_live_orders(true)


func _compact_live_orders(force: bool = false) -> void:
	var threshold: int = maxi(COMPACT_THRESHOLD, _jobs.size() * 2)
	if force or _near_order.size() - _near_head > threshold:
		var live_near: Array[Vector2i] = []
		var seen_near: Dictionary = {}
		for i: int in range(_near_head, _near_order.size()):
			var c: Vector2i = _near_order[i]
			if _jobs.has(c) and not seen_near.has(c):
				seen_near[c] = true
				live_near.append(c)
		_near_order = live_near
		_near_head = 0
	if force or _far_order.size() - _far_head > threshold:
		var live_far: Array[Vector2i] = []
		var seen_far: Dictionary = {}
		for i: int in range(_far_head, _far_order.size()):
			var c: Vector2i = _far_order[i]
			if _jobs.has(c) and not seen_far.has(c):
				seen_far[c] = true
				live_far.append(c)
		_far_order = live_far
		_far_head = 0


func _reset_job_orders() -> void:
	_jobs.clear()
	_near_order.clear()
	_near_head = 0
	_far_order.clear()
	_far_head = 0


func clear() -> void:
	_reset_job_orders()
	_overflow_chunks.clear()
	_evicted_far_coords.clear()


func pending_count() -> int:
	return _jobs.size()


func collect_pending_chunks(chunk_size: int) -> Dictionary:
	var out: Dictionary = {}
	for coord_v: Variant in _jobs.keys():
		var coord: Vector2i = coord_v
		out[tile_to_chunk(coord, chunk_size)] = true
	return out


static func tile_to_chunk(tile: Vector2i, chunk_size: int) -> Vector2i:
	return Vector2i(floori(float(tile.x) / float(chunk_size)), floori(float(tile.y) / float(chunk_size)))


func collect_far_chunks(center_chunk: Vector2i, cull_radius: int, hydrated_chunks: Dictionary) -> Dictionary:
	var unload_set: Dictionary = {}
	for ck_v: Variant in hydrated_chunks.keys():
		var ck: Vector2i = ck_v
		var dist: int = maxi(absi(ck.x - center_chunk.x), absi(ck.y - center_chunk.y))
		if dist > cull_radius:
			unload_set[ck] = true
	return unload_set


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
	tile_contained_cache: Dictionary = {},
) -> void:
	var unload_set: Dictionary = collect_far_chunks(center_chunk, cull_radius, hydrated_chunks)
	if unload_set.is_empty():
		return

	purge_chunks_set(unload_set, chunk_size)
	for ck_v: Variant in unload_set.keys():
		var ck: Vector2i = ck_v
		var _eh: bool = hydrated_chunks.erase(ck)
		for qi: int in range(4):
			var qk: Vector2i = Vector2i(ck.x * 2 + (qi & 1), ck.y * 2 + (qi >> 1))
			var _eqb: bool = quad_biomes.erase(qk)
			if quad_nodes.has(qk):
				var qn_v: Variant = quad_nodes[qk]
				if qn_v is Node:
					var qn: Node = qn_v
					if is_instance_valid(qn):
						qn.queue_free()
				var _eqn: bool = quad_nodes.erase(qk)

	_erase_chunks_coords(tile_nodes, unload_set, chunk_size, true)
	_erase_chunks_coords(tiles, unload_set, chunk_size, false)
	_erase_chunks_coords(ground_nodes, unload_set, chunk_size, true)
	_erase_chunks_coords(ground_biomes, unload_set, chunk_size, false)
	if not floor_nodes.is_empty():
		_erase_chunks_coords(floor_nodes, unload_set, chunk_size, true)
	if not tile_contained_cache.is_empty():
		_erase_chunks_coords(tile_contained_cache, unload_set, chunk_size, false)


static func _erase_chunks_coords(
	store: Dictionary, unload_set: Dictionary, chunk_size: int, free_nodes: bool
) -> void:
	var keys_to_erase: Array[Vector2i] = []
	for c_v: Variant in store.keys():
		var c: Vector2i = c_v
		if unload_set.has(tile_to_chunk(c, chunk_size)):
			keys_to_erase.append(c)
	for c: Vector2i in keys_to_erase:
		if free_nodes:
			var n_v: Variant = store[c]
			if n_v is Node:
				var n: Node = n_v
				if is_instance_valid(n):
					n.queue_free()
		var _es: bool = store.erase(c)
