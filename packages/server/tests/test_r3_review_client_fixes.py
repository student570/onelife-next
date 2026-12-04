"""R3 Track E: Godot 4.3 headless verification tests for client fixes P1-1..P2-2."""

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


def test_p1_1_chunk_hydration_queue_preserves_overflow_and_evicted(tmp_path: Path) -> None:
    """Verify P1-1: emptying _jobs uses _reset_job_orders and preserves overflow/evicted state."""
    gd_script = """extends SceneTree

func _fail(msg: String) -> void:
	printerr("ASSERT_FAIL: " + msg)
	quit(1)

func _initialize() -> void:
	var q: ChunkHydrationQueue = ChunkHydrationQueue.new()
	var ov: Vector2i = Vector2i(5, 5)

	# 1) remove_coord
	q.mark_overflow_chunk(ov)
	var _e1: bool = q.enqueue(Vector2i(0, 0), 10)
	q.remove_coord(Vector2i(0, 0))
	if q.pending_count() != 0 or not q.is_overflow_chunk(ov):
		_fail("remove_coord wiped _overflow_chunks")

	# 2) pop_one
	var _e2: bool = q.enqueue(Vector2i(1, 0), 10, 0, false, false, 0, true)
	var j2: Dictionary = q.pop_one()
	if j2.is_empty() or not q.is_overflow_chunk(ov):
		_fail("pop_one(near) wiped _overflow_chunks")
	var _e3: bool = q.enqueue(Vector2i(2, 0), 10, 0, false, false, 0, false)
	var j3: Dictionary = q.pop_one()
	if j3.is_empty() or not q.is_overflow_chunk(ov):
		_fail("pop_one(far) wiped _overflow_chunks")

	# 3) pop_batch
	var _e4: bool = q.enqueue(Vector2i(3, 0), 10)
	var batch: Array[Dictionary] = q.pop_batch(4)
	if batch.size() != 1 or not q.is_overflow_chunk(ov):
		_fail("pop_batch wiped _overflow_chunks")

	# 4) purge_chunk
	var _e5: bool = q.enqueue(Vector2i(4, 0), 10)
	q.purge_chunk(Vector2i(0, 0), 32)
	if q.pending_count() != 0 or not q.is_overflow_chunk(ov):
		_fail("purge_chunk wiped unrelated _overflow_chunks")

	# 5) purge_chunks_set
	var _e6: bool = q.enqueue(Vector2i(32, 0), 10)
	q.purge_chunks_set({Vector2i(1, 0): true}, 32)
	if q.pending_count() != 0 or not q.is_overflow_chunk(ov):
		_fail("purge_chunks_set wiped unrelated _overflow_chunks")

	# 6) evicted far coords survive _jobs becoming empty via pop_batch
	q.clear()
	if q.is_overflow_chunk(ov):
		_fail("clear() should reset _overflow_chunks")
	var cap: int = ChunkHydrationQueue.MAX_QUEUE_CAPACITY
	for i: int in range(cap):
		var _ef: bool = q.enqueue(Vector2i(100 + i, 0), 10, 0, false, false, 0, false)
	var _en: bool = q.enqueue(Vector2i(0, 1), 10, 0, false, false, 0, true)
	q.mark_overflow_chunk(ov)
	var drained_jobs: Array[Dictionary] = q.pop_batch(cap + 10)
	if drained_jobs.size() != cap or q.pending_count() != 0:
		_fail("expected full drain of queue")
	if not q.is_overflow_chunk(ov):
		_fail("full pop_batch wiped _overflow_chunks")
	var evicted: Array[Vector2i] = q.drain_evicted_coords()
	if evicted.size() != 1 or evicted[0] != Vector2i(100, 0):
		_fail("full pop_batch wiped _evicted_far_coords")

	# 7) clear() still clears evicted far coords
	for i: int in range(cap):
		var _ef2: bool = q.enqueue(Vector2i(200 + i, 0), 10, 0, false, false, 0, false)
	var _en2: bool = q.enqueue(Vector2i(0, 2), 10, 0, false, false, 0, true)
	q.clear()
	if not q.drain_evicted_coords().is_empty():
		_fail("clear() should reset _evicted_far_coords")

	print("OK_P1_1_QUEUE")
	quit(0)
"""
    proc = _run_godot_script(tmp_path, "test_p1_1_queue.gd", gd_script)
    assert "OK_P1_1_QUEUE" in proc.stdout


def test_p1_2_and_p2_2_null_protocol_coercion_and_rendering(tmp_path: Path) -> None:
    """Verify P1-2 & P2-2: null protocol fields never trigger SCRIPT ERROR or '<null>' text."""
    gd_script = """extends SceneTree

func _fail(msg: String) -> void:
	printerr("ASSERT_FAIL: " + msg)
	quit(1)

func _initialize() -> void:
	# HudStatsBinder safe_bool_val / safe_bool / safe_str
	if HudStatsBinder.safe_bool_val(null, true) != true:
		_fail("safe_bool_val(null, true) != true")
	if HudStatsBinder.safe_bool_val({}, false) != false:
		_fail("safe_bool_val({}, false) != false")
	if HudStatsBinder.safe_bool_val("true", false) != true:
		_fail("safe_bool_val('true') != true")
	if HudStatsBinder.safe_bool_val("false", true) != false:
		_fail("safe_bool_val('false') != false")
	if HudStatsBinder.safe_bool({"flag": null}, "flag", false) != false:
		_fail("safe_bool(null) != false")
	if HudStatsBinder.safe_str({"name": null}, "name", "fb") != "fb":
		_fail("safe_str(null) != fb")
	if HudStatsBinder.safe_str({"name": "<null>"}, "name", "fb") != "fb":
		_fail("safe_str('<null>') != fb")

	# SocialPanel & SocialPanelBuilder
	var sp: SocialPanel = SocialPanel.new()
	root.add_child(sp)
	sp.show_invite({
		"from_entity_id": null,
		"from_label": null,
		"bond_type": null,
		"expires_in_sec": null,
	})
	if sp._invite_from != "player" or sp._invite_type != "lover":
		_fail("SocialPanel.show_invite null fallback mismatch")
	sp.update_social({
		"status_message": null,
		"invite_status": null,
		"clear_invite": null,
		"bonds": [{
			"partner_name": null,
			"partner_soul_id": null,
			"bond_type": null,
			"is_golden_couple": null,
			"partner_entity_id": null,
		}],
	})
	if sp._status_lbl.text.contains("<null>"):
		_fail("SocialPanel status_lbl rendered <null>")
	var bond_row: HBoxContainer = sp._bonds_box.get_child(0) as HBoxContainer
	var bond_lbl: Label = bond_row.get_child(0) as Label
	if bond_lbl.text.contains("<null>"):
		_fail("SocialPanelBuilder bond label rendered <null>: " + bond_lbl.text)

	# ChatPanel
	var cp: ChatPanel = ChatPanel.new()
	root.add_child(cp)
	var null_chat: Dictionary = {
		"is_system": null,
		"speaker_name": null,
		"speaker_entity_id": null,
		"text": null,
		"is_curse": null,
		"is_error": null,
	}
	if cp.is_message_blocked(null_chat):
		_fail("ChatPanel unexpectedly blocked null_chat")
	cp.append_chat(null_chat)
	if cp._log.get_parsed_text().contains("<null>"):
		_fail("ChatPanel log rendered <null>")

	# HudStatsBinder apply_welcome & apply_stats
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.base_objects[200] = {"id": 200, "base_name": "Stone"}
	loader._resolved_cache[200] = loader.base_objects[200]
	loader.base_objects[600] = {"id": 600, "base_name": "Basket", "num_slots": 2, "slots": [{}, {}]}
	loader._resolved_cache[600] = loader.base_objects[600]
	var hud: HudPanel = HudPanel.new()
	hud.asset_loader = loader
	root.add_child(hud)
	if hud.login_screen == null:
		hud._ready()
	HudStatsBinder.apply_welcome(hud, {
		"entity_id": 1,
		"is_eve": null,
		"mother_name": null,
		"lineage_eve_id": null,
		"has_home": null,
		"home_x": null,
		"home_y": null,
		"birth_x": null,
		"birth_y": null,
	})
	HudStatsBinder.apply_stats(hud, {
		"age": null,
		"food": null,
		"max_food": null,
		"temperature": null,
		"yum_bonus": null,
		"has_home": null,
		"dying": null,
		"bleeding": null,
		"fever": null,
	})
	if hud._has_home or hud._mother_name != "":
		_fail("HudStatsBinder null welcome/stats mismatch")

	# WorldView, WorldViewChunks, WorldViewTiles, WorldViewQueries, LayeredObjectSlots
	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	wv.local_entity_id = 1
	root.add_child(wv)
	wv._ensure_layers()
	wv._entities[1] = {"entity_id": 1, "x": null, "y": null, "speed_mult": null, "age": null}
	wv._entities[2] = {
		"entity_id": 2, "x": null, "y": null, "age": null, "carried_by_entity_id": null,
	}
	var step_iv: float = wv._compute_local_step_interval()
	if step_iv <= 0.0:
		_fail("WorldView._compute_local_step_interval failed on null speed_mult")
	if wv.get_local_tile_pos() != Vector2i.ZERO:
		_fail("WorldView.get_local_tile_pos failed on null coords")
	wv.set_vog_state({"enabled": null, "center_x": null, "center_y": null})
	wv.show_entity_chat_bubble({"speaker_entity_id": null, "text": null, "is_curse": null})
	WorldViewChunks.apply_chunk_delta(wv, {"chunk_x": null, "chunk_y": null, "tiles": []})
	WorldViewTiles.apply_tile_delta(wv, {
		"x": null, "y": null, "object_id": null, "floor_id": null, "move_duration_ms": null,
	})
	var _b_eid: int = WorldViewQueries.get_pickupable_baby_at_tile(wv, Vector2i.ZERO)
	var _o_eid: int = WorldViewQueries.get_other_entity_at_tile(wv, Vector2i.ZERO)
	var _hov: String = WorldViewQueries.get_hover_summary_for_tile(wv, Vector2i.ZERO)

	var slot_owner: Node2D = Node2D.new()
	root.add_child(slot_owner)
	var sv_out: Array[Node2D] = []
	var sp_out: Array[Dictionary] = []
	var _cn: Node2D = LayeredObjectSlots.build_contained_items(
		slot_owner, 600, [600], loader, "Contained", [[null, 200]], sv_out, sp_out
	)

	# OneLifeMain & MainClickActions
	var main_stub: OneLifeMain = OneLifeMain.new()
	main_stub.world_view = wv
	main_stub._on_vog_state({"enabled": null, "center_x": null, "center_y": null})
	main_stub._on_pong_received({"client_ts_ms": null})
	var rtile: Vector2i = MainClickActions.resolve_entity_tile(main_stub, 2, Vector2i(7, 8))
	if rtile != Vector2i(7, 8):
		_fail("MainClickActions.resolve_entity_tile null fallback mismatch: " + str(rtile))

	main_stub.free()
	slot_owner.queue_free()
	wv.queue_free()
	hud.queue_free()
	cp.queue_free()
	sp.queue_free()
	print("OK_P1_2_AND_P2_2_NULLS")
	quit(0)
"""
    proc = _run_godot_script(tmp_path, "test_p1_2_nulls.gd", gd_script)
    assert "OK_P1_2_AND_P2_2_NULLS" in proc.stdout


def test_p1_3_async_force_sound_and_p2_1_blocked_side_access(tmp_path: Path) -> None:
    """Verify P1-3 (async hydration force sound) and P2-1 (blocked side_access pending_use)."""
    gd_script = """extends SceneTree

class SpyAudio extends AudioManager:
	var specs: Array[String] = []
	func play_sound_spec_at(spec: String, _s: Vector2i, _l: Vector2i, _m: float = 14.0) -> bool:
		specs.append(spec)
		return true

class MockWS extends WSClient:
	var sent_actions: Array[Dictionary] = []
	func send_tile_action(action: String, x: int, y: int, slot: int = -1) -> bool:
		sent_actions.append({"action": action, "x": x, "y": y, "slot": slot})
		return true

func _fail(msg: String) -> void:
	printerr("ASSERT_FAIL: " + msg)
	quit(1)

func _initialize() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var defs: Dictionary = {
		21: {
			"id": 21, "base_name": "Side Loom", "use_distance": 1, "blocks_walking": true,
			"side_access": true, "left_blocking_radius": 0, "right_blocking_radius": 0,
		},
		30: {"id": 30, "base_name": "Wall", "blocks_walking": true},
		80: {
			"id": 80, "base_name": "Bear Cave",
			"creation_sound": "99:1.0", "creation_sound_force": true,
		},
		81: {
			"id": 81, "base_name": "Quiet Rock",
			"creation_sound": "88:1.0", "creation_sound_force": false,
		},
	}
	for k: Variant in defs.keys():
		loader.base_objects[k] = defs[k]
		loader._resolved_cache[k] = defs[k]

	var wv: WorldView = WorldView.new()
	var spy: SpyAudio = SpyAudio.new()
	wv.asset_loader = loader
	wv.audio_manager = spy
	wv.local_entity_id = 1
	root.add_child(spy)
	root.add_child(wv)
	wv._ensure_layers()
	wv._entities[1] = {"entity_id": 1, "x": 0.0, "y": 0.0}

	# P1-3: >16 tiles chunk_delta uses async hydration and still plays creation_sound_force
	var tiles: Array = []
	for i: int in range(18):
		var oid: int = 80 if i == 0 else 81
		tiles.append({"x": i + 1, "y": 0, "object_id": oid, "floor_id": 0})
	WorldViewChunks.apply_chunk_delta(wv, {"chunk_x": 0, "chunk_y": 0, "tiles": tiles})
	if wv._hydration_queue.pending_count() <= 0:
		_fail("P1-3: expected >16 tile chunk_delta to enqueue async hydration")
	var guard: int = 0
	while wv._hydration_queue.pending_count() > 0 and guard < 64:
		WorldViewChunks.process_hydration_budget(wv)
		guard += 1
	if not ("99:1.0" in spy.specs):
		_fail("P1-3: async hydration swallowed creation_sound_force: " + str(spy.specs))
	if "88:1.0" in spy.specs:
		_fail("P1-3: non-force creation_sound should not play on initial hydration")

	# P2-1: clicking a side_access object with both sides blocked leaves _pending_use empty
	wv._tiles.clear()
	wv._tiles[Vector2i(5, 5)] = {"x": 5, "y": 5, "object_id": 21}
	wv._tiles[Vector2i(4, 5)] = {"x": 4, "y": 5, "object_id": 30}
	wv._tiles[Vector2i(6, 5)] = {"x": 6, "y": 5, "object_id": 30}
	wv._entities[1] = {"entity_id": 1, "x": 5.0, "y": 4.0, "held_object_id": 0}
	var main_stub: OneLifeMain = OneLifeMain.new()
	var ws: MockWS = MockWS.new()
	main_stub.asset_loader = loader
	main_stub.world_view = wv
	main_stub.ws_client = ws
	MainClickActions.handle_left_click(main_stub, Vector2i(5, 4), Vector2i(5, 5))
	if not main_stub._click_path_queue.is_empty():
		_fail("P2-1: expected empty click path when both sides are blocked")
	if not main_stub._pending_use.is_empty():
		_fail("P2-1: stale _pending_use left behind: " + str(main_stub._pending_use))

	# Control check: when right side is open, _pending_use IS recorded
	var _er: bool = wv._tiles.erase(Vector2i(6, 5))
	MainClickActions.handle_left_click(main_stub, Vector2i(5, 4), Vector2i(5, 5))
	if main_stub._pending_use.is_empty():
		_fail("P2-1 control: expected _pending_use when one side is reachable")

	ws.free()
	main_stub.free()
	wv.queue_free()
	spy.queue_free()
	print("OK_P1_3_AND_P2_1")
	quit(0)
"""
    proc = _run_godot_script(tmp_path, "test_p1_3_p2_1.gd", gd_script)
    assert "OK_P1_3_AND_P2_1" in proc.stdout
