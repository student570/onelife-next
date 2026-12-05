"""R2 Track E: Godot 4.3 headless verification tests for client fixes #1-#12."""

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


def test_p0_null_safety_and_p2_ui_fixes(tmp_path: Path) -> None:
    """Verify P0 #1 (DeathModal), P0 #2 (safe_int/float), P2 #10, #11, #12."""
    gd_script = """extends SceneTree

func _fail(msg: String) -> void:
	printerr("ASSERT_FAIL: " + msg)
	quit(1)

func _initialize() -> void:
	# #2: HudStatsBinder.safe_int_val / safe_float_val
	if HudStatsBinder.safe_int_val(null, 7) != 7:
		_fail("safe_int_val(null, 7) != 7")
	if HudStatsBinder.safe_int_val({}, 9) != 9:
		_fail("safe_int_val({}, 9) != 9")
	if absf(HudStatsBinder.safe_float_val(null, 1.5) - 1.5) > 0.001:
		_fail("safe_float_val(null, 1.5) != 1.5")

	# #1: DeathModal.show_death with null fields and "<null>"
	var dm: DeathModal = DeathModal.new()
	root.add_child(dm)
	dm.show_death({
		"character_name": null,
		"age_years": null,
		"death_reason": null,
		"soul_id": null,
		"lineage_eve_id": null,
		"yum_bonus": null,
		"active_bond_count": null,
	})
	var s1: String = dm.get_summary_text()
	var ok_s1: bool = (
		s1.contains("姓名: 无名者")
		and s1.contains("享年: 0 岁")
		and s1.contains("死因: 未知原因")
	)
	if not ok_s1 or s1.contains("<null>"):
		_fail("DeathModal null summary mismatch: " + s1)
	dm.show_death({"character_name": "<null>", "age_years": 25, "lineage_eve_id": null})
	if not dm.get_summary_text().contains("姓名: 无名者"):
		_fail("DeathModal <null> name not normalized")

	# #2: ChatPanel, SocialPanel, MainItemHelpers null fields
	var cp: ChatPanel = ChatPanel.new()
	root.add_child(cp)
	if cp.is_message_blocked({"speaker_entity_id": null, "speaker_name": "alice"}):
		_fail("ChatPanel unexpectedly blocked normal msg with null speaker_entity_id")
	var sp: SocialPanel = SocialPanel.new()
	root.add_child(sp)
	sp.show_invite({
		"from_entity_id": null,
		"from_label": "Bob",
		"bond_type": "lover",
		"expires_in_sec": null,
	})
	if not sp.is_invite_banner_visible():
		_fail("SocialPanel invite banner should be visible with null expires_in_sec")
	if MainItemHelpers.has_any_worn_clothing({"clothing_ids": [null, 0, null]}):
		_fail("has_any_worn_clothing should be false for [null, 0, null]")
	if not MainItemHelpers.has_any_worn_clothing({"clothing_ids": [null, 100]}):
		_fail("has_any_worn_clothing should be true for [null, 100]")

	# #2, #10 & #12: EquipmentBar null fields + worn-transition fallback & tooltip
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var defs: Dictionary = {
		100: {"id": 100, "base_name": "Plain Hat", "clothing": "h"},
		101: {"id": 101, "base_name": "Pouch Shoe", "clothing": "s2"},
		102: {"id": 102, "base_name": "Empty Shoe", "clothing": "s2"},
		103: {"id": 103, "base_name": "Backpack", "clothing": "p", "num_slots": 4},
		200: {"id": 200, "base_name": "Stone"},
	}
	for k: Variant in defs.keys():
		loader.base_objects[k] = defs[k]
		loader._resolved_cache[k] = defs[k]
	loader.transitions = [[0, 101, 200, 102]]
	if not MainItemHelpers.has_worn_transition(loader, 0, 101):
		_fail("Fix #10: has_worn_transition failed transitions fallback")
	if MainItemHelpers.has_worn_transition(loader, 0, 100):
		_fail("Fix #10: unexpected worn transition for plain hat")

	var eb: EquipmentBar = EquipmentBar.new()
	eb.asset_loader = loader
	root.add_child(eb)
	eb.update_from_entity({
		"held_object_id": null,
		"held_player_id": null,
		"mounted_object_id": null,
		"clothing_ids": [100, null, 0, null, 101, 103],
		"clothing_contained": [[null], [], [], [], [], [null, 200]],
		"held_contained_ids": [null, 200],
		"held_contained_sub_ids": [[null]],
		"mounted_contained_ids": [null],
	})
	var tip_plain: String = eb._cloth_panels[0].tooltip_text
	var tip_tx: String = eb._cloth_panels[4].tooltip_text
	var tip_cont: String = eb._cloth_panels[5].tooltip_text
	if not tip_plain.contains("[点击脱下]") or tip_plain.contains("右键存取"):
		_fail("Fix #12 plain tooltip wrong: " + tip_plain)
	if not tip_tx.contains("[左键交互/右键脱下]"):
		_fail("Fix #12 worn-tx tooltip wrong: " + tip_tx)
	if not tip_cont.contains("[左键脱下/右键存取]"):
		_fail("Fix #12 container tooltip wrong: " + tip_cont)

	# #2: WorldViewEntities, EntityViewSync, MainPathfinding null fields
	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	wv.local_entity_id = 1
	root.add_child(wv)
	WorldViewEntities.apply_entity_delta(wv, {
		"entities": [
			{
				"entity_id": 1,
				"x": 0.0,
				"y": 0.0,
				"age": null,
				"speed_mult": null,
				"facing": null,
				"object_id": null,
				"held_object_id": null,
				"mounted_object_id": null,
				"carried_by_entity_id": null,
				"leader_entity_id": null,
				"name": null,
				"clothing_ids": [null, 100, null, null, null, null],
			},
			{
				"entity_id": 2,
				"x": null,
				"y": null,
				"age": null,
				"speed_mult": null,
				"facing": null,
				"object_id": null,
				"held_object_id": null,
				"mounted_object_id": null,
				"carried_by_entity_id": null,
				"leader_entity_id": null,
				"name": null,
				"clothing_ids": [null, null],
			},
		],
		"removed_ids": [null, 999],
	})
	var main_stub: OneLifeMain = OneLifeMain.new()
	main_stub.world_view = wv
	var interval: float = MainPathfinding.effective_move_step_interval(main_stub)
	if interval <= 0.0:
		_fail("effective_move_step_interval returned invalid value")

	# #11: HudPanel.set_soul_awaken with soul_id: null
	var hud: HudPanel = HudPanel.new()
	root.add_child(hud)
	hud._local_entity_id = 1
	hud.set_soul_awaken({"entity_id": 1, "soul_id": null})
	if hud._soul_id != "":
		_fail("Fix #11: expected empty _soul_id, got " + hud._soul_id)
	hud.set_soul_awaken({"entity_id": 1, "soul_id": "SOUL-42"})
	if hud._soul_id != "SOUL-42":
		_fail("Fix #11: expected SOUL-42, got " + hud._soul_id)

	main_stub.free()
	wv.queue_free()
	hud.queue_free()
	dm.queue_free()
	cp.queue_free()
	sp.queue_free()
	eb.queue_free()
	print("OK_P0_AND_UI")
	quit(0)
"""
    proc = _run_godot_script(tmp_path, "test_p0_null_ui.gd", gd_script)
    assert "OK_P0_AND_UI" in proc.stdout


def test_p1_interact_distance_walkability_and_pathfinding(tmp_path: Path) -> None:
    """Verify P1 #3 (interact distance), P1 #6 (walkability), P2 #9 (side-access)."""
    gd_script = """extends SceneTree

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
		10: {"id": 10, "base_name": "Bow", "use_distance": 1, "deadly_distance": 6},
		20: {
			"id": 20, "base_name": "Wide Crate", "use_distance": 4,
			"side_access": false, "left_blocking_radius": 2, "right_blocking_radius": 2,
			"num_slots": 4, "slot_size": 2.0,
		},
		21: {
			"id": 21, "base_name": "Side Loom", "use_distance": 1,
			"side_access": true, "left_blocking_radius": 2, "right_blocking_radius": 1,
		},
		30: {
			"id": 30, "base_name": "TopWall",
			"blocks_walking": true, "right_blocking_radius": 2,
		},
		31: {
			"id": 31, "base_name": "TopOverride",
			"blocks_walking": false, "tags": {"blocks_walking": true},
		},
		32: {
			"id": 32, "base_name": "TagWall",
			"tags": {"blocks_walking": true, "left_blocking_radius": 1},
		},
	}
	for k: Variant in defs.keys():
		loader.base_objects[k] = defs[k]
		loader._resolved_cache[k] = defs[k]

	# #3: get_max_interact_distance distinguishes allow_use_range (capped at 3) and side_access
	var d_use: int = MainItemHelpers.get_max_interact_distance(loader, 10, 20, true)
	var d_rc: int = MainItemHelpers.get_max_interact_distance(loader, 10, 20, false)
	var d_side: int = MainItemHelpers.get_max_interact_distance(loader, 10, 21, false)
	if d_use != 3:
		_fail("Fix #3: expected d_use=3, got %d" % d_use)
	if d_rc != 1:
		_fail("Fix #3: expected d_rc=1, got %d" % d_rc)
	if d_side != 3:
		_fail("Fix #3: expected d_side=3 (1+2), got %d" % d_side)

	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	wv.local_entity_id = 1
	root.add_child(wv)
	wv._entities[1] = {"entity_id": 1, "x": 0.0, "y": 0.0, "held_object_id": 10}
	wv._tiles[Vector2i(4, 0)] = {"x": 4, "y": 0, "object_id": 20}
	wv._tiles[Vector2i(3, 0)] = {"x": 3, "y": 0, "object_id": 20}

	var main_stub: OneLifeMain = OneLifeMain.new()
	var ws: MockWS = MockWS.new()
	main_stub.asset_loader = loader
	main_stub.world_view = wv
	main_stub.ws_client = ws
	MainClickActions.handle_right_click(main_stub, Vector2i(0, 0), Vector2i(4, 0))
	if not ws.sent_actions.is_empty():
		_fail("Fix #3: right-click at dist 4 should not fire immediately with bow range")
	if str(main_stub._pending_use.get("kind", "")) != "right_click":
		_fail("Fix #3: expected pending right_click")
	MainClickActions.handle_left_click(main_stub, Vector2i(0, 0), Vector2i(4, 0))
	if not ws.sent_actions.is_empty():
		_fail("Fix #3: left-click use at dist 4 with bow should walk closer, not fire immediately")
	MainClickActions.handle_left_click(main_stub, Vector2i(0, 0), Vector2i(3, 0))
	if ws.sent_actions.size() != 1 or str(ws.sent_actions[0]["action"]) != "use":
		_fail("Fix #3: left-click use at dist 3 with bow should send use")

	# #6: is_tile_walkable reads top-level before tags
	wv._tiles.clear()
	wv._tiles[Vector2i(10, 0)] = {"x": 10, "y": 0, "object_id": 30}
	wv._tiles[Vector2i(20, 0)] = {"x": 20, "y": 0, "object_id": 31}
	wv._tiles[Vector2i(30, 0)] = {"x": 30, "y": 0, "object_id": 32}
	if wv.is_tile_walkable(Vector2i(10, 0)) or wv.is_tile_walkable(Vector2i(12, 0)):
		_fail("Fix #6: top-level blocks_walking + right_blocking_radius failed")
	if not wv.is_tile_walkable(Vector2i(20, 0)):
		_fail("Fix #6: top-level blocks_walking=false should override tags")
	if wv.is_tile_walkable(Vector2i(30, 0)) or wv.is_tile_walkable(Vector2i(29, 0)):
		_fail("Fix #6: tags fallback should block (30,0) and (29,0)")

	# #9: find_side_access_goal falls back to reachable opposite side
	wv._tiles.clear()
	var loom: Dictionary = {
		"id": 21, "side_access": true,
		"left_blocking_radius": 0, "right_blocking_radius": 0,
	}
	wv._tiles[Vector2i(5, 5)] = {"x": 5, "y": 5, "object_id": 21}
	# Seal left side (4,5) in a 1-tile pocket so (4,5) is walkable but unreachable
	for wall_c: Vector2i in [
		Vector2i(3, 4), Vector2i(3, 5), Vector2i(3, 6),
		Vector2i(4, 4), Vector2i(4, 6), Vector2i(5, 4), Vector2i(5, 6),
	]:
		wv._tiles[wall_c] = {"x": wall_c.x, "y": wall_c.y, "object_id": 30}
	var goal: Vector2i = MainPathfinding.find_side_access_goal(
		main_stub, Vector2i(2, 5), Vector2i(5, 5), loom
	)
	if goal != Vector2i(6, 5):
		_fail("Fix #9: expected fallback to right side (6,5), got %s" % str(goal))

	ws.free()
	main_stub.free()
	wv.queue_free()
	print("OK_P1_DIST_WALK_PATH")
	quit(0)
"""
    proc = _run_godot_script(tmp_path, "test_p1_dist_walk.gd", gd_script)
    assert "OK_P1_DIST_WALK_PATH" in proc.stdout


def test_p1_chunks_overflow_audio_and_force_sound(tmp_path: Path) -> None:
    """Verify P1 #4/#5 (_refill_overflow_chunks), P1 #7 (BGM fade), P2 #8 (force sound)."""
    gd_script = """extends SceneTree

class SpyAudio extends AudioManager:
	var specs: Array[String] = []
	func play_sound_spec_at(spec: String, _s: Vector2i, _l: Vector2i, _m: float = 14.0) -> bool:
		specs.append(spec)
		return true

func _fail(msg: String) -> void:
	printerr("ASSERT_FAIL: " + msg)
	quit(1)

func _initialize() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	var defs: Dictionary = {
		50: {
			"id": 50, "base_name": "Bell",
			"creation_sound": "1:1.0", "creation_sound_force": true,
		},
		501: {"id": 501, "base_name": "Wood Floor"},
		502: {"id": 502, "base_name": "Stone Floor"},
		600: {"id": 600, "base_name": "Basket", "num_slots": 4, "slots": [{}, {}, {}, {}]},
		700: {"id": 700, "base_name": "Apple"},
		701: {"id": 701, "base_name": "Carrot"},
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

	# #8: creation_sound_force allowed on sync_apply, blocked on async hydration
	WorldViewTiles.refresh_tile_visual(wv, Vector2i(1, 0), 50, false, false)
	if not spy.specs.is_empty():
		_fail("Fix #8: async hydration should not play creation_sound_force")
	WorldViewTiles.refresh_tile_visual(wv, Vector2i(2, 0), 50, false, true)
	if spy.specs.size() != 1:
		_fail("Fix #8: sync_apply should play creation_sound_force")

	# #5: _refill_overflow_chunks detects floor removal, change, and container change
	var c_rem: Vector2i = Vector2i(0, 1)
	var c_chg: Vector2i = Vector2i(0, 2)
	var c_cnt: Vector2i = Vector2i(0, 3)
	WorldViewTiles.refresh_floor_visual(wv, c_rem, 501)
	WorldViewTiles.refresh_floor_visual(wv, c_chg, 501)
	wv._tiles[c_cnt] = {"x": 0, "y": 3, "object_id": 600, "contained_ids": [700]}
	WorldViewTiles.refresh_tile_visual(wv, c_cnt, 600, false, false)

	wv._tiles[c_rem] = {"x": 0, "y": 1, "object_id": 0, "floor_id": 0}
	wv._tiles[c_chg] = {"x": 0, "y": 2, "object_id": 0, "floor_id": 502}
	wv._tiles[c_cnt] = {"x": 0, "y": 3, "object_id": 600, "contained_ids": [701]}
	wv._register_chunk_coord(wv._chunk_tile_coords, c_rem)
	wv._register_chunk_coord(wv._chunk_tile_coords, c_chg)
	wv._register_chunk_coord(wv._chunk_tile_coords, c_cnt)
	wv._hydration_queue.mark_overflow_chunk(Vector2i(0, 0))
	WorldViewChunks._refill_overflow_chunks(wv)
	if not wv._hydration_queue.has_coord(c_rem):
		_fail("Fix #5: floor removal was not enqueued by _refill_overflow_chunks")
	if not wv._hydration_queue.has_coord(c_chg):
		_fail("Fix #5: floor change was not enqueued by _refill_overflow_chunks")
	if not wv._hydration_queue.has_coord(c_cnt):
		_fail("Fix #5: container content change was not enqueued")

	# #4: _refill_overflow_chunks drains evicted far coords and re-marks their chunk
	wv._hydration_queue.clear()
	var cap: int = ChunkHydrationQueue.MAX_QUEUE_CAPACITY
	var far_first: Vector2i = Vector2i(64, 0)
	wv._tiles[far_first] = {"x": 64, "y": 0, "object_id": 700}
	wv._register_chunk_coord(wv._chunk_tile_coords, far_first)
	var _ef0: bool = wv._hydration_queue.enqueue(far_first, 700, 0, false, false, 0, false)
	for i: int in range(1, cap - 1):
		var fc: Vector2i = Vector2i(1000 + i, 0)
		var _ef: bool = wv._hydration_queue.enqueue(fc, 700, 0, false, false, 0, false)
	var near1: Vector2i = Vector2i(1, 1)
	var near2: Vector2i = Vector2i(2, 1)
	wv._tiles[near1] = {"x": 1, "y": 1, "object_id": 701}
	wv._tiles[near2] = {"x": 2, "y": 1, "object_id": 701}
	wv._register_chunk_coord(wv._chunk_tile_coords, near1)
	wv._register_chunk_coord(wv._chunk_tile_coords, near2)
	wv._hydration_queue.mark_overflow_chunk(Vector2i(0, 0))
	WorldViewChunks._refill_overflow_chunks(wv)
	var far_ck: Vector2i = ChunkHydrationQueue.tile_to_chunk(far_first, WorldView.CHUNK_SIZE)
	var ok_ev: bool = (
		wv._hydration_queue.is_overflow_chunk(far_ck)
		and wv._chunk_syncing_chunks.has(far_ck)
	)
	if not ok_ev:
		_fail("Fix #4: evicted far chunk was not re-marked in overflow & syncing chunks")

	# #7: AudioManager._on_bgm_finished ignored during fade-out or explicit stop
	var am: AudioManager = AudioManager.new()
	root.add_child(am)
	am._music_tracks = ["a.ogg", "b.ogg"]
	am._music_track_index = 0
	am._music_off = false
	am._music_volume = 1.0
	am._bgm_active = true
	am._bgm_stop_after_fade = true
	am._on_bgm_finished()
	if am._music_track_index != 0:
		_fail("Fix #7: _on_bgm_finished advanced track during fade-out")
	am._bgm_stop_after_fade = false
	am._bgm_explicitly_stopped = true
	am._on_bgm_finished()
	if am._music_track_index != 0:
		_fail("Fix #7: _on_bgm_finished advanced track after explicit stop")

	am.queue_free()
	wv.queue_free()
	spy.queue_free()
	print("OK_P1_CHUNKS_AUDIO")
	quit(0)
"""
    proc = _run_godot_script(tmp_path, "test_p1_chunks_audio.gd", gd_script)
    assert "OK_P1_CHUNKS_AUDIO" in proc.stdout
