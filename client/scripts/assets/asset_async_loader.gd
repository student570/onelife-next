@tool
class_name AssetAsyncLoader
extends RefCounted
## Threaded WorkerThreadPool task orchestration for AssetBundleLoader.


class TaskSlot:
	extends RefCounted
	var task_id: int = -1
	var kind: String = ""
	var path: String = ""
	var assets_root: String = ""
	var bundle_id: int = 0
	var stage: String = "queued"
	var progress: float = 0.0
	var last_emitted_stage: String = ""
	var done: bool = false
	var payload: Dictionary = {}
	var mutex: Mutex = Mutex.new()


static func worker_decode_catalog(slot: TaskSlot) -> void:
	var payload: Dictionary = AssetCatalogParser.decode_catalog_payload(slot.path, slot)
	slot.mutex.lock()
	slot.payload = payload
	slot.stage = "decoded" if bool(payload.get("ok", false)) else "failed"
	slot.progress = 0.95
	slot.done = true
	slot.mutex.unlock()


static func worker_decode_animations(slot: TaskSlot) -> void:
	slot.mutex.lock()
	slot.stage = "decoding"
	slot.progress = 0.25
	slot.mutex.unlock()
	var payload: Dictionary = AnimationBundleLoader.decode_animations_payload(slot.path)
	slot.mutex.lock()
	slot.payload = payload
	slot.stage = "decoded" if bool(payload.get("ok", false)) else "failed"
	slot.progress = 0.95
	slot.done = true
	slot.mutex.unlock()


static func should_use_threaded(force_threaded: bool) -> bool:
	return force_threaded or DisplayServer.get_name() != "headless"


static func enqueue_catalog_task(
	loader: AssetBundleLoader,
	async_tasks: Array[TaskSlot],
	catalog_path: String,
	assets_root: String,
	bundle_id: int,
) -> int:
	var slot: TaskSlot = TaskSlot.new()
	slot.kind = "catalog"
	slot.path = catalog_path
	slot.assets_root = assets_root
	slot.bundle_id = bundle_id
	slot.stage = "queued"
	slot.progress = 0.0
	slot.last_emitted_stage = "queued"
	loader.catalog_load_progress.emit("queued", 0.0)
	var task_id: int = WorkerThreadPool.add_task(
		AssetAsyncLoader.worker_decode_catalog.bind(slot), false, "AssetBundleLoader.catalog"
	)
	if task_id < 0:
		var fallback_res: Dictionary = loader.load_catalog(catalog_path, assets_root)
		loader.catalog_load_progress.emit("completed" if bool(fallback_res.get("ok", false)) else "failed", 1.0)
		loader.catalog_load_completed.emit(fallback_res)
		loader._record_bundle_part(bundle_id, "catalog", fallback_res)
		return -1
	slot.task_id = task_id
	async_tasks.append(slot)
	return task_id


static func enqueue_animations_task(
	loader: AssetBundleLoader,
	async_tasks: Array[TaskSlot],
	anim_path: String,
	bundle_id: int,
) -> int:
	loader.animations_bundle_path = anim_path
	var slot: TaskSlot = TaskSlot.new()
	slot.kind = "animations"
	slot.path = anim_path
	slot.bundle_id = bundle_id
	slot.stage = "queued"
	slot.progress = 0.0
	var task_id: int = WorkerThreadPool.add_task(
		AssetAsyncLoader.worker_decode_animations.bind(slot), false, "AssetBundleLoader.animations"
	)
	if task_id < 0:
		var fallback_res: Dictionary = loader.load_animations(anim_path)
		loader.animations_load_completed.emit(fallback_res)
		loader._record_bundle_part(bundle_id, "animations", fallback_res)
		return -1
	slot.task_id = task_id
	async_tasks.append(slot)
	return task_id


static func record_bundle_part(
	loader: AssetBundleLoader,
	active_bundles: Dictionary,
	bundle_id: int,
	kind: String,
	result: Dictionary,
) -> void:
	if bundle_id <= 0 or not active_bundles.has(bundle_id):
		return
	var bstate: Dictionary = AssetCatalogParser.to_dict(active_bundles[bundle_id])
	if kind == "catalog":
		bstate["catalog_done"] = true
		bstate["catalog_result"] = result
	elif kind == "animations":
		bstate["anim_done"] = true
		bstate["anim_result"] = result
	active_bundles[bundle_id] = bstate
	if bool(bstate.get("catalog_done", false)) and bool(bstate.get("anim_done", false)):
		var _erased: bool = active_bundles.erase(bundle_id)
		var cat_r: Dictionary = AssetCatalogParser.to_dict(bstate.get("catalog_result", {}))
		var anim_r: Dictionary = AssetCatalogParser.to_dict(bstate.get("anim_result", {}))
		loader.bundle_load_completed.emit({
			"ok": bool(cat_r.get("ok", false)) and bool(anim_r.get("ok", false)),
			"catalog": cat_r,
			"animations": anim_r,
		})


static func commit_completed_slot(loader: AssetBundleLoader, slot: TaskSlot) -> void:
	slot.mutex.lock()
	var payload: Dictionary = slot.payload
	slot.payload = {}
	slot.mutex.unlock()
	if slot.kind == "catalog":
		var res: Dictionary = loader._apply_decoded_catalog(payload, slot.assets_root)
		loader.catalog_load_progress.emit("completed" if bool(res.get("ok", false)) else "failed", 1.0)
		loader.catalog_load_completed.emit(res)
		loader._record_bundle_part(slot.bundle_id, "catalog", res)
	elif slot.kind == "animations":
		var res_a: Dictionary = loader._ensure_animation_loader().apply_decoded_animations(payload)
		loader.animations_load_completed.emit(res_a)
		loader._record_bundle_part(slot.bundle_id, "animations", res_a)


static func poll_tasks(loader: AssetBundleLoader, async_tasks: Array[TaskSlot]) -> Array[TaskSlot]:
	if async_tasks.is_empty():
		return async_tasks
	var remaining: Array[TaskSlot] = []
	var completed: Array[TaskSlot] = []
	for slot: TaskSlot in async_tasks:
		if slot.task_id >= 0 and WorkerThreadPool.is_task_completed(slot.task_id):
			var _wait_err: Error = WorkerThreadPool.wait_for_task_completion(slot.task_id)
			slot.task_id = -1
			completed.append(slot)
		else:
			if slot.kind == "catalog":
				slot.mutex.lock()
				var cur_stage: String = slot.stage
				var cur_prog: float = slot.progress
				slot.mutex.unlock()
				if cur_stage != slot.last_emitted_stage:
					slot.last_emitted_stage = cur_stage
					loader.catalog_load_progress.emit(cur_stage, cur_prog)
			remaining.append(slot)
	for done_slot: TaskSlot in completed:
		commit_completed_slot(loader, done_slot)
	return remaining


static func wait_all(loader: AssetBundleLoader, async_tasks: Array[TaskSlot]) -> void:
	while not async_tasks.is_empty():
		var pending: Array[TaskSlot] = async_tasks.duplicate()
		async_tasks.clear()
		for slot: TaskSlot in pending:
			if slot.task_id >= 0:
				var _wait_err: Error = WorkerThreadPool.wait_for_task_completion(slot.task_id)
				slot.task_id = -1
			commit_completed_slot(loader, slot)
