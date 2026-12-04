"""Wave 2 Track E: Godot 4.3 headless verification tests for client fixes 1-8."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
CLIENT_DIR = REPO_ROOT / "client"


def _find_godot() -> str:
    godot_bin = shutil.which("godot") or "/home/spark/.local/bin/godot"
    if not Path(godot_bin).exists():
        pytest.skip("godot binary not found")
    return godot_bin


def _run_godot_script(tmp_path: Path, name: str, body: str) -> subprocess.CompletedProcess[str]:
    godot_bin = _find_godot()
    script_path = tmp_path / name
    script_path.write_text(body, encoding="utf-8")
    proc = subprocess.run(
        [godot_bin, "--headless", "--path", str(CLIENT_DIR), "--script", str(script_path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    combined = f"{proc.stdout}\n{proc.stderr}"
    assert proc.returncode == 0, f"Godot script failed ({proc.returncode}):\n{combined}"
    assert "SCRIPT ERROR:" not in combined, f"Unexpected SCRIPT ERROR:\n{combined}"
    assert "ASSERT_FAIL" not in combined, f"Assertion failed:\n{combined}"
    return proc


def test_fixes_1_2_3_4_7_item_helpers_and_click_actions(tmp_path: Path) -> None:
    """Verify fixes 1, 2, 3, 4, and 7 via Godot headless execution."""
    gd_script = """extends SceneTree

class MockWS extends WSClient:
	var sent_actions: Array[Dictionary] = []
	var sent_chats: Array[String] = []

	func send_tile_action(action: String, x: int, y: int, slot: int = -1) -> bool:
		sent_actions.append({"action": action, "x": x, "y": y, "slot": slot})
		return true

	func send_say_chat(text: String) -> bool:
		sent_chats.append(text)
		return true

func _fail(msg: String) -> void:
	printerr("ASSERT_FAIL: " + msg)
	quit(1)

func _initialize() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var defs: Dictionary = {
		100: {"id": 100, "base_name": "Hat", "clothing": "h"},
		200: {
			"id": 200, "base_name": "Berry", "food_value": 5,
			"containable": true, "contain_size": 1.0,
		},
		300: {
			"id": 300, "base_name": "Stone",
			"containable": true, "contain_size": 1.0,
		},
		493: {"id": 493, "base_name": "Sharp Stone Variant"},
		7001: {
			"id": 7001,
			"base_name": "Wide Loom",
			"side_access": true,
			"left_blocking_radius": 2,
			"right_blocking_radius": 1,
			"use_distance": 1,
			"tags": {"permanent": true, "side_access": true},
		},
		9001: {"id": 9001, "base_name": "Pouch Shoe", "clothing": "s2"},
		9002: {"id": 9002, "base_name": "Empty Shoe", "clothing": "s2"},
		9003: {"id": 9003, "base_name": "Backpack Full", "clothing": "p"},
		9004: {"id": 9004, "base_name": "Backpack Empty", "clothing": "p"},
	}
	for k: Variant in defs.keys():
		loader.base_objects[k] = defs[k]
		loader._resolved_cache[k] = defs[k]
	var r9001: Array[Dictionary] = [
		{"actor": 0, "target": 9001, "new_actor": 300, "new_target": 9002},
		{"actor": 151, "target": 9001, "new_actor": 0, "new_target": 9002},
	]
	var r9003: Array[Dictionary] = [
		{"actor": 0, "target": 9003, "new_actor": 300, "new_target": 9004},
	]
	loader._recipes_by_oid[9001] = r9001
	loader._recipes_by_oid[9003] = r9003

	# Fix 1: has_worn_transition with held_id=0 and held_id=493
	if not MainItemHelpers.has_worn_transition(loader, 0, 9001):
		_fail("Fix 1: expected has_worn_transition(0, 9001) == true")
	if not MainItemHelpers.has_worn_transition(loader, 493, 9001):
		_fail("Fix 1: expected has_worn_transition(493, 9001) == true")
	if MainItemHelpers.has_worn_transition(loader, 200, 9001):
		_fail("Fix 1: expected has_worn_transition(200, 9001) == false")

	# Fix 2: find_worn_transition_slot_index reads 6-element clothing_ids
	var idx_s2: int = MainItemHelpers.find_worn_transition_slot_index(
		loader, {"clothing_ids": [0, 0, 0, 0, 9001, 0]}, 0
	)
	if idx_s2 != 4:
		_fail("Fix 2: expected s2 slot idx 4, got %d" % idx_s2)
	var idx_p: int = MainItemHelpers.find_worn_transition_slot_index(
		loader, {"clothing_ids": [null, 0, 0, 0, 0, 9003]}, 0
	)
	if idx_p != 5:
		_fail("Fix 2: expected p slot idx 5, got %d" % idx_p)

	# Fix 4: get_max_interact_distance accounts for wide side_access radius
	var max_d: int = MainItemHelpers.get_max_interact_distance(loader, 0, 7001)
	if max_d != 3:
		_fail("Fix 4: expected max interact dist 3, got %d" % max_d)

	# Fix 7: count_non_empty_slots
	if MainItemHelpers.count_non_empty_slots([0, 200, null, 0, 300]) != 2:
		_fail("Fix 7: count_non_empty_slots expected 2")
	if MainItemHelpers.count_non_empty_slots([0, 0, null]) != 0:
		_fail("Fix 7: count_non_empty_slots expected 0")

	# Click actions for Fix 3, 4, 7
	var main: OneLifeMain = OneLifeMain.new()
	var wv: WorldView = WorldView.new()
	var ws: MockWS = MockWS.new()
	main.asset_loader = loader
	wv.asset_loader = loader
	main.world_view = wv
	main.ws_client = ws
	root.add_child(wv)
	root.add_child(ws)
	root.add_child(main)

	wv.local_entity_id = 1
	wv._entities[1] = {
		"entity_id": 1,
		"x": 0.0,
		"y": 0.0,
		"age": 20.0,
		"held_object_id": 0,
		"held_player_id": 0,
		"clothing_ids": [100, 0, 0, 0, 0, 0],
	}
	wv._entities[2] = {
		"entity_id": 2,
		"x": 0.0,
		"y": 0.0,
		"age": 1.0,
		"carried_by_entity_id": 0,
	}

	# Fix 3a: empty-handed left click on own tile with baby -> pickup
	MainClickActions.handle_left_click(main, Vector2i(0, 0), Vector2i(0, 0))
	if ws.sent_actions.size() != 1 or str(ws.sent_actions[0]["action"]) != "pickup":
		_fail("Fix 3a: expected pickup for baby, got %s" % [ws.sent_actions])

	# Fix 3b: holding food left click on own tile with baby -> feed
	ws.sent_actions.clear()
	wv._entities[1]["held_object_id"] = 200
	MainClickActions.handle_left_click(main, Vector2i(0, 0), Vector2i(0, 0))
	if ws.sent_actions.size() != 1 or str(ws.sent_actions[0]["action"]) != "feed":
		_fail("Fix 3b: expected feed for baby, got %s" % [ws.sent_actions])

	# Fix 4b/4c: wide side_access object at dist 3 triggers left & right click
	ws.sent_actions.clear()
	wv._entities[1]["held_object_id"] = 300
	wv._tiles[Vector2i(3, 0)] = {"x": 3, "y": 0, "object_id": 7001}
	MainClickActions.handle_left_click(main, Vector2i(0, 0), Vector2i(3, 0))
	if ws.sent_actions.size() != 1 or str(ws.sent_actions[0]["action"]) != "use":
		_fail("Fix 4b: expected use at dist 3, got %s" % [ws.sent_actions])

	ws.sent_actions.clear()
	MainClickActions.handle_right_click(main, Vector2i(0, 0), Vector2i(3, 0))
	if ws.sent_actions.size() != 1 or str(ws.sent_actions[0]["action"]) != "swap":
		_fail("Fix 4c: expected swap at dist 3, got %s" % [ws.sent_actions])

	# Fix 7b/7c: carrying baby must not send pickup on ground object
	ws.sent_actions.clear()
	wv._entities[1]["held_object_id"] = 0
	wv._entities[1]["held_player_id"] = 2
	wv._tiles[Vector2i(1, 0)] = {"x": 1, "y": 0, "object_id": 300}
	MainClickActions.handle_left_click(main, Vector2i(0, 0), Vector2i(1, 0))
	if not ws.sent_actions.is_empty():
		_fail("Fix 7b: carrying baby sent pickup: %s" % [ws.sent_actions])
	main._pending_use = {
		"tile": Vector2i(1, 0), "oid": 300,
		"action": "pickup", "kind": "left_click",
	}
	var did_exec: bool = MainClickActions.try_execute_pending_use(main)
	if did_exec or not main._pending_use.is_empty():
		_fail("Fix 7c: pending pickup should be cleared when carrying baby")

	print("ALL_OK_PART1")
	quit(0)
"""
    proc = _run_godot_script(tmp_path, "test_part1.gd", gd_script)
    assert "ALL_OK_PART1" in proc.stdout


def test_fixes_5_6_hydration_moving_and_overflow(tmp_path: Path) -> None:
    """Verify fixes 5 and 6 (unhydrated moving tile detach + queue overflow recovery)."""
    gd_script = """extends SceneTree

func _fail(msg: String) -> void:
	printerr("ASSERT_FAIL: " + msg)
	quit(1)

func _initialize() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var d500: Dictionary = {"id": 500, "base_name": "Wolf", "creation_sound": "1:1.0"}
	var d501: Dictionary = {"id": 501, "base_name": "Tree"}
	loader.base_objects[500] = d500
	loader._resolved_cache[500] = d500
	loader.base_objects[501] = d501
	loader._resolved_cache[501] = d501
	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	root.add_child(wv)

	# Fix 5: unhydrated source tile moving cleans queue & _tiles and returns prev_oid
	var from_c: Vector2i = Vector2i(1, 0)
	var to_c: Vector2i = Vector2i(2, 0)
	wv._tiles[from_c] = {"x": 1, "y": 0, "object_id": 500}
	wv._register_chunk_coord(wv._chunk_tile_coords, from_c)
	var enq_ok: bool = wv._hydration_queue.enqueue(from_c, 500, 0, false, false, 0, false)
	if not enq_ok:
		_fail("Fix 5: initial enqueue failed")
	if wv._tile_nodes.has(from_c):
		_fail("Fix 5: pre-condition failed, from_c should be unhydrated")

	var detached: Dictionary = WorldViewTiles.detach_moving_source(wv, from_c, to_c)
	if int(detached.get("prev_oid", 0)) != 500:
		_fail("Fix 5: expected detached prev_oid == 500, got %s" % [detached])
	if wv._hydration_queue.has_coord(from_c):
		_fail("Fix 5: from_c still in hydration queue after detach")
	if wv._tiles.has(from_c):
		_fail("Fix 5: from_c still in _tiles after detach")

	WorldViewChunks.process_hydration_budget(wv)
	if wv._tile_nodes.has(from_c):
		_fail("Fix 5: ghost node spawned at from_c")

	# Fix 6: queue capacity returns false and WorldViewChunks recovers overflow chunks
	wv.clear_world()
	wv.local_entity_id = 1
	wv._entities[1] = {"entity_id": 1, "x": 0.0, "y": 0.0}

	var filled: int = 0
	var gx: int = 0
	var gy: int = 0
	while filled < ChunkHydrationQueue.MAX_QUEUE_CAPACITY:
		var c: Vector2i = Vector2i(gx, gy)
		if not wv._hydration_queue.enqueue(c, 501, 0, false, false, 0, false):
			_fail("Fix 6: unexpected enqueue failure at %d" % filled)
		filled += 1
		gx += 1
		if gx >= 32:
			gx = 0
			gy += 1

	var ov_ret: bool = wv._hydration_queue.enqueue(
		Vector2i(40, 0), 501, 0, false, false, 0, false
	)
	if ov_ret:
		_fail("Fix 6: expected enqueue to return false at capacity")

	var chunk_tiles: Array = []
	for ti: int in range(20):
		chunk_tiles.append({"x": 32 + ti, "y": 0, "object_id": 501})
	WorldViewChunks.apply_chunk_delta(
		wv, {"chunk_x": 1, "chunk_y": 0, "tiles": chunk_tiles}
	)
	if not wv._hydration_queue.is_overflow_chunk(Vector2i(1, 0)):
		_fail("Fix 6: expected chunk (1, 0) to be marked as overflow")

	var _drained: Array[Dictionary] = wv._hydration_queue.pop_batch(30)
	WorldViewChunks.process_hydration_budget(wv)
	if wv._hydration_queue.is_overflow_chunk(Vector2i(1, 0)):
		_fail("Fix 6: expected chunk (1, 0) overflow flag cleared after refill")
	var found_any: bool = false
	for ti: int in range(20):
		var c_chk: Vector2i = Vector2i(32 + ti, 0)
		if wv._hydration_queue.has_coord(c_chk) or wv._tile_nodes.has(c_chk):
			found_any = true
			break
	if not found_any:
		_fail("Fix 6: expected overflow chunk tiles to be re-enqueued or hydrated")

	print("ALL_OK_PART2")
	quit(0)
"""
    proc = _run_godot_script(tmp_path, "test_part2.gd", gd_script)
    assert "ALL_OK_PART2" in proc.stdout


def test_fix_8_null_numeric_safety_and_single_death_rejoin_signal(tmp_path: Path) -> None:
    """Verify fix 8: null numeric fields in HUD/net handlers and single death_rejoin signal."""
    gd_script = """extends SceneTree

var rejoin_count: int = 0
var reconnect_count: int = 0
var _hud: HudPanel = null
var _main: OneLifeMain = null
var _done: bool = false

func _fail(msg: String) -> void:
	printerr("ASSERT_FAIL: " + msg)
	quit(1)

func _on_rejoin() -> void:
	rejoin_count += 1

func _on_reconnect() -> void:
	reconnect_count += 1

func _initialize() -> void:
	_hud = HudPanel.new()
	root.add_child(_hud)
	_main = OneLifeMain.new()
	_main.hud = _hud
	root.add_child(_main)

func _process(_delta: float) -> bool:
	if _done:
		return true
	_done = true
	var _c1: int = _hud.death_rejoin_requested.connect(_on_rejoin)
	var _c2: int = _hud.reconnect_requested.connect(_on_reconnect)

	_hud.set_welcome({
		"player_entity_id": null,
		"lineage_eve_id": null,
		"home_x": null,
		"home_y": null,
		"birth_x": null,
		"birth_y": null,
		"mother_name": null,
	})
	_hud.set_local_entity_info({
		"name": null,
		"held_player_id": null,
		"held_object_id": null,
	})
	_hud.update_stats({
		"age": null,
		"food": null,
		"max_food": null,
		"temperature": null,
		"yum_bonus": null,
		"has_home": true,
		"home_x": null,
		"home_y": null,
		"craving_id": null,
		"last_ate_id": null,
	})

	MainNetHandlers.on_stats_received(_main, {"food": null, "last_ate_id": null})
	MainNetHandlers.on_death_received(_main, {"age_years": null, "death_reason": null})

	_hud._on_death_rejoin_requested()
	if rejoin_count != 1:
		_fail("Fix 8: expected death_rejoin_requested count 1, got %d" % rejoin_count)
	if reconnect_count != 0:
		_fail("Fix 8: expected reconnect_requested count 0, got %d" % reconnect_count)

	print("ALL_OK_PART3")
	quit(0)
	return true
"""
    proc = _run_godot_script(tmp_path, "test_part3.gd", gd_script)
    assert "ALL_OK_PART3" in proc.stdout
