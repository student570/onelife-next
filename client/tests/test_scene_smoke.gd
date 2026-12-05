extends SceneTree
## Headless smoke test for res://scenes/main.tscn, WorldView screen_to_tile round-trip, and clear_world().


var _done: bool = false


func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	var ok: bool = _run_smoke()
	quit(0 if ok else 1)
	return true


func _run_smoke() -> bool:
	OS.set_environment("ONELIFE_ASSETS_DIR", "none")
	var packed: PackedScene = load("res://scenes/main.tscn") as PackedScene
	if packed == null:
		push_error("Failed to load res://scenes/main.tscn")
		return false
	var inst: Node = packed.instantiate()
	if inst == null:
		push_error("Failed to instantiate main.tscn")
		return false
	root.add_child(inst)

	var wv_v: Variant = inst.get("world_view")
	if not (wv_v is WorldView):
		push_error("main.world_view not initialized")
		return false
	var wv: WorldView = wv_v
	if not (wv._ground_layer.z_index == -10 and wv._tile_layer.z_index == 0 and wv._entity_layer.z_index == 0):
		push_error("WorldView 3-layer z_index order invalid")
		return false
	if not wv._tile_layer.y_sort_enabled or not wv._entity_layer.y_sort_enabled:
		push_error("WorldView y_sort_enabled must be true on TileLayer/EntityLayer")
		return false

	# Verify WorldView.screen_to_tile matches -Y northward rendering convention
	wv.apply_chunk_delta({"chunk_x": 0, "chunk_y": 0, "biome_quads": [0, 1, 2, 3], "tiles": [{"x": 3, "y": 5, "object_id": 33}]})
	wv.apply_entity_delta({"entities": [{"entity_id": 7, "object_id": 19, "x": 3.0, "y": 5.0, "facing": -1, "held_object_id": 33}]})
	wv.local_entity_id = 7
	var world_pos: Vector2 = Vector2(3.0, -5.0) * WorldView.TILE_SIZE
	var screen_pos: Vector2 = wv.get_canvas_transform() * world_pos
	var back_tile: Vector2i = wv.screen_to_tile(screen_pos)
	if back_tile != Vector2i(3, 5):
		push_error("screen_to_tile mismatch: got " + str(back_tile))
		return false

	wv.clear_world()
	if wv.local_entity_id != 0 or wv.get_local_tile_pos() != Vector2i.ZERO or wv._ground_renderer.get_chunk_count() != 0:
		push_error("clear_world() did not reset state")
		return false

	# Verify DeathModal stays open across session_ended and returns to login on confirm
	var hud_v: Variant = inst.get("hud")
	if not (hud_v is HudPanel):
		push_error("main.hud not initialized")
		return false
	var hud: HudPanel = hud_v
	var _r: Variant = inst.call("_on_death_received", {"age_years": 60, "death_reason": "old_age", "character_name": "Eve", "lineage_eve_id": 1})
	_r = inst.call("_on_disconnected", "1000:session_ended")
	if not hud.death_modal.is_modal_open() or hud._login_box.visible:
		push_error("DeathModal should remain open and login box hidden on session_ended")
		return false
	var death_txt: String = hud.death_modal.get_summary_text()
	if not death_txt.contains("60") or (not death_txt.contains("old_age") and not death_txt.contains("寿终正寝")):
		push_error("DeathModal missing summary fields")
		return false
	_r = hud.death_modal.call("_on_confirm_pressed")
	if hud.death_modal.is_modal_open() or not hud._login_box.visible:
		push_error("Confirming DeathModal should return to login box")
		return false

	_r = inst.call("_on_disconnected", "1000:normal")
	if hud._status_label.text != "已断开: 1000:normal":
		push_error("Expected normal disconnect message after reset, got: " + hud._status_label.text)
		return false

	inst.free()
	print("MAIN_SCENE_SMOKE_OK")
	return true
