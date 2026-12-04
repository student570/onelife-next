"""R4 Track E: Static & Godot 4.3 headless tests for all 9 client UX & survival fixes."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
CLIENT_DIR = REPO_ROOT / "client"
SCRIPTS_DIR = CLIENT_DIR / "scripts"
_WALRUS_RE = re.compile(r":=")
_GD_STR_RE = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')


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


def test_gdscript_static_constraints() -> None:
    """Verify zero `:=` in client/scripts/**/*.gd and all core .gd files <= 400 lines."""
    for gd_file in sorted(SCRIPTS_DIR.rglob("*.gd")):
        lines = gd_file.read_text(encoding="utf-8").splitlines()
        rel = gd_file.relative_to(REPO_ROOT).as_posix()
        assert len(lines) <= 400, f"{rel} has {len(lines)} lines (> 400)"
        for idx, raw_line in enumerate(lines, start=1):
            code = _GD_STR_RE.sub('""', raw_line).split("#", 1)[0]
            assert not _WALRUS_RE.search(code), f"Forbidden `:=` at {rel}:{idx}: {raw_line}"


def test_r4_fixes_1_2_3_5_8_click_and_item_logic(tmp_path: Path) -> None:
    """Verify Fixes 1, 2, 3, 5, 8 in Godot headless runtime."""
    gd_script = """extends SceneTree

class FakeWS extends WSClient:
	var sent: Array[Dictionary] = []
	func is_connected_ready() -> bool:
		return true
	func send_tile_action(action: String, x: int, y: int, slot_index: int = -1) -> bool:
		sent.append({"action": action, "x": x, "y": y, "slot": slot_index})
		return true

func _fail(msg: String) -> void:
	printerr("ASSERT_FAIL: " + msg)
	quit(1)

func _initialize() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.base_objects = {
		10: {"id": 10, "base_name": "Stone", "containable": true, "contain_size": 1.0},
		20: {
			"id": 20, "base_name": "Berry", "food_value": 4,
			"containable": true, "contain_size": 1.0,
		},
		30: {
			"id": 30, "base_name": "Hat", "clothing": "h",
			"containable": true, "contain_size": 1.0,
		},
		40: {
			"id": 40, "base_name": "Horse Cart", "rideable": true,
			"speed_mult": 1.5, "num_slots": 2, "slot_size": 1.0,
		},
		50: {
			"id": 50, "base_name": "Backpack", "clothing": "p",
			"num_slots": 4, "slot_size": 1.0,
		},
		51: {"id": 51, "base_name": "Pouch", "clothing": "t", "num_slots": 0},
		52: {"id": 52, "base_name": "Pouch Empty", "clothing": "t", "num_slots": 0},
		60: {"id": 60, "base_name": "Clay Bowl", "containable": true, "contain_size": 1.0},
		70: {"id": 70, "base_name": "Stone Wall", "wall_layer": true, "blocks_walking": true},
		1373: {"id": 1373, "base_name": "Antivenom Cup", "num_uses": 3},
		9001: {"id": 9001, "base_name": "Sealed Antivenom Vial"},
		9002: {"id": 9002, "base_name": "Open Antivenom Vial"},
	}
	loader.dummy_overrides = {
		13730: {"parent_id": 1373, "dummy_kind": "use", "dummy_index": 1},
	}
	loader.transitions = [
		[20, 60, 0, 60],
		[0, 50, 10, 50],
		[0, 51, 10, 52],
	]
	loader.loaded = true

	# Fix 2: HEAL_ITEM_IDS + antivenom + sealed exclusion + use_dummy_parent
	for req_id: int in [1373, 1374, 1386, 3068, 3605, 5860, 5861, 5862, 5863]:
		if not OneLifeMain.HEAL_ITEM_IDS.has(req_id):
			_fail("Missing HEAL_ITEM_IDS entry: %d" % req_id)
	if not MainItemHelpers.is_healing_item(loader.resolve_object(9002)):
		_fail("Open Antivenom Vial should be healing item")
	if MainItemHelpers.is_healing_item(loader.resolve_object(9001)):
		_fail("Sealed Antivenom Vial should be excluded")
	if not MainItemHelpers.is_healing_item(loader.resolve_object(13730)):
		_fail("Use-dummy antivenom (13730 -> parent 1373) should be healing item")

	var main: OneLifeMain = OneLifeMain.new()
	var wv: WorldView = WorldView.new()
	var ws: FakeWS = FakeWS.new()
	var hud: HudPanel = HudPanel.new()
	wv.asset_loader = loader
	wv.local_entity_id = 1
	hud.asset_loader = loader
	root.add_child(wv)
	root.add_child(ws)
	root.add_child(hud)
	hud._ready()
	main.asset_loader = loader
	main.world_view = wv
	main.ws_client = ws
	main._force_input_ready = true

	# Fix 1: Right-click self tile while mounted with containable item -> put
	wv._entities[1] = {
		"entity_id": 1, "x": 5, "y": 5, "held_object_id": 10,
		"mounted_object_id": 40, "mounted_contained_ids": [],
	}
	wv._tiles[Vector2i(5, 5)] = {"object_id": 0}
	MainClickActions.handle_right_click(main, Vector2i(5, 5), Vector2i(5, 5))
	if ws.sent.is_empty() or str(ws.sent[0]["action"]) != "put":
		_fail("Expected put on right-click self tile while mounted")
	ws.sent.clear()

	# Fix 1b: Mount full -> right-click self tile falls back to drop
	wv._entities[1]["mounted_contained_ids"] = [10, 10]
	MainClickActions.handle_right_click(main, Vector2i(5, 5), Vector2i(5, 5))
	if ws.sent.is_empty() or str(ws.sent[0]["action"]) != "drop":
		_fail("Expected drop when mount container is full")
	ws.sent.clear()

	# Fix 1c: Click mount badge -> put when holding containable, dismount when empty-handed
	wv._entities[1]["mounted_contained_ids"] = []
	MainClickActions.on_equipment_mount_badge_clicked(main, 40, MOUSE_BUTTON_LEFT)
	if ws.sent.is_empty() or str(ws.sent[0]["action"]) != "put":
		_fail("Expected put when clicking mount badge with containable item")
	ws.sent.clear()
	wv._entities[1]["held_object_id"] = 0
	MainClickActions.on_equipment_mount_badge_clicked(main, 40, MOUSE_BUTTON_LEFT)
	if ws.sent.is_empty() or str(ws.sent[0]["action"]) != "dismount":
		_fail("Expected dismount when clicking mount badge empty-handed")
	ws.sent.clear()

	# Fix 1d & 5d: EquipmentBar tooltips
	hud.equipment_bar.asset_loader = loader
	hud.equipment_bar.update_from_entity({
		"held_object_id": 0, "mounted_object_id": 40, "mounted_contained_ids": [],
		"clothing_ids": [0, 51, 0, 0, 0, 50],
		"clothing_contained": [[], [], [], [], [], []],
	})
	var mtip: String = hud.equipment_bar._mount_panel.tooltip_text
	if not mtip.contains("手持物品点击装箱"):
		_fail("Mount tooltip missing container load hint: " + mtip)
	var btip: String = hud.equipment_bar._cloth_panels[5].tooltip_text
	if not btip.contains("左键脱下/右键存取"):
		_fail("Wearable container tooltip mismatch: " + btip)
	var ptip: String = hud.equipment_bar._cloth_panels[1].tooltip_text
	if not ptip.contains("左键交互/右键脱下"):
		_fail("Worn transition tooltip mismatch: " + ptip)

	# Fix 3: Left-click self tile prefers eat/wear unless valid transition with ground_oid
	wv._entities[1] = {
		"entity_id": 1, "x": 5, "y": 5, "held_object_id": 20, "mounted_object_id": 0,
	}
	wv._tiles[Vector2i(5, 5)] = {"object_id": 10}
	MainClickActions.handle_left_click(main, Vector2i(5, 5), Vector2i(5, 5))
	if ws.sent.is_empty() or str(ws.sent[0]["action"]) != "eat":
		_fail("Expected eat when holding food over unrelated ground object")
	ws.sent.clear()
	wv._entities[1]["held_object_id"] = 30
	MainClickActions.handle_left_click(main, Vector2i(5, 5), Vector2i(5, 5))
	if ws.sent.is_empty() or str(ws.sent[0]["action"]) != "wear":
		_fail("Expected wear when holding clothing over unrelated ground object")
	ws.sent.clear()
	wv._entities[1]["held_object_id"] = 20
	wv._tiles[Vector2i(5, 5)] = {"object_id": 60}
	MainClickActions.handle_left_click(main, Vector2i(5, 5), Vector2i(5, 5))
	if ws.sent.is_empty() or str(ws.sent[0]["action"]) != "use":
		_fail("Expected use when holding food with valid transition on ground object")
	ws.sent.clear()

	# Fix 5: Container+worn_tx -> left unwear, right take_worn; non-container worn_tx reversed
	wv._entities[1]["held_object_id"] = 0
	MainClickActions.on_equipment_clothing_slot_clicked(main, 5, 50, MOUSE_BUTTON_LEFT)
	MainClickActions.on_equipment_clothing_slot_clicked(main, 5, 50, MOUSE_BUTTON_RIGHT)
	MainClickActions.on_equipment_clothing_slot_clicked(main, 1, 51, MOUSE_BUTTON_LEFT)
	MainClickActions.on_equipment_clothing_slot_clicked(main, 1, 51, MOUSE_BUTTON_RIGHT)
	var f5_ok: bool = (
		ws.sent.size() == 4
		and ws.sent[0]["action"] == "unwear"
		and ws.sent[1]["action"] == "take_worn"
		and ws.sent[2]["action"] == "take_worn"
		and ws.sent[3]["action"] == "unwear"
	)
	if not f5_ok:
		_fail("Fix 5 clothing actions mismatch: " + str(ws.sent))
	ws.sent.clear()

	# Fix 8: Equipment held container take filters tiles separated by walls
	wv._entities[1] = {"entity_id": 1, "x": 10, "y": 10, "held_object_id": 50}
	wv._tiles.clear()
	wv._tiles[Vector2i(10, 10)] = {"object_id": 10}
	wv._tiles[Vector2i(11, 10)] = {"object_id": 70}
	wv._tiles[Vector2i(10, 11)] = {"object_id": 70}
	wv._tiles[Vector2i(9, 10)] = {"object_id": 70}
	wv._tiles[Vector2i(10, 9)] = {"object_id": 70}
	wv._tiles[Vector2i(11, 11)] = {"object_id": 0}
	wv._tiles[Vector2i(11, 9)] = {"object_id": 0}
	wv._tiles[Vector2i(9, 11)] = {"object_id": 0}
	wv._tiles[Vector2i(9, 9)] = {"object_id": 0}
	MainClickActions.on_equipment_contained_slot_clicked(main, 0, 10, MOUSE_BUTTON_LEFT)
	if not ws.sent.is_empty():
		_fail("Expected wall-blocked diagonal tiles to be filtered out")
	wv._tiles[Vector2i(11, 10)] = {"object_id": 10}
	MainClickActions.on_equipment_contained_slot_clicked(main, 0, 10, MOUSE_BUTTON_LEFT)
	var f8_ok: bool = (
		not ws.sent.is_empty()
		and str(ws.sent[0]["action"]) == "take"
		and int(ws.sent[0]["x"]) == 11
		and int(ws.sent[0]["y"]) == 11
	)
	if not f8_ok:
		_fail("Expected take to unblocked diagonal (11,11), got: " + str(ws.sent))

	main.free()
	print("OK_R4_FIXES_1_2_3_5_8")
	quit(0)
"""
    proc = _run_godot_script(tmp_path, "test_r4_part1.gd", gd_script)
    assert "OK_R4_FIXES_1_2_3_5_8" in proc.stdout


def test_r4_fixes_4_6_7_9_hover_hud_alerts_and_backpack(tmp_path: Path) -> None:
    """Verify Fixes 4, 6, 7, 9 in Godot headless runtime."""
    gd_script = """extends SceneTree

func _fail(msg: String) -> void:
	printerr("ASSERT_FAIL: " + msg)
	quit(1)

func _initialize() -> void:
	var loader: AssetBundleLoader = AssetBundleLoader.new()
	loader.base_objects = {
		10: {"id": 10, "base_name": "Apple"},
		11: {"id": 11, "base_name": "Basket", "num_slots": 2, "slots": [{}, {}]},
		12: {"id": 12, "base_name": "Berry"},
		13: {"id": 13, "base_name": "Stone"},
		14: {"id": 14, "base_name": "Carrot"},
		15: {"id": 15, "base_name": "Wood Floor", "floor": true},
		16: {"id": 16, "base_name": "Berry Bush", "num_uses": 6},
		19: {"id": 19, "base_name": "Human"},
		50: {
			"id": 50, "base_name": "Backpack", "clothing": "p", "num_slots": 2,
			"slots": [{"x": 0.0, "y": 0.0}, {"x": 8.0, "y": 0.0}],
		},
	}
	loader.dummy_overrides = {
		160: {"parent_id": 16, "dummy_kind": "use", "dummy_index": 2},
	}
	loader.loaded = true

	# Fix 4: Hover summary (under-feet, top-3 contained + sub_ids, remaining uses, floor name)
	var wv: WorldView = WorldView.new()
	wv.asset_loader = loader
	wv.local_entity_id = 1
	root.add_child(wv)
	wv._entities[1] = {"entity_id": 1, "name": "Alice", "age": 20.0, "x": 1, "y": 1}
	wv._tiles[Vector2i(1, 1)] = {"object_id": 160}
	var s_self: String = WorldViewQueries.get_hover_summary_for_tile(wv, Vector2i(1, 1))
	var s_self_ok: bool = (
		s_self.contains("Alice")
		and s_self.contains("脚下:")
		and s_self.contains("[剩 3/6 次]")
	)
	if not s_self_ok:
		_fail("Fix 4 self+under+uses mismatch: " + s_self)

	wv._tiles[Vector2i(2, 1)] = {
		"object_id": 11,
		"contained_ids": [10, 11, 13, 14],
		"contained_sub_ids": [[], [12], [], []],
	}
	var s_cont: String = WorldViewQueries.get_hover_summary_for_tile(wv, Vector2i(2, 1))
	var cont_ok: bool = (
		s_cont.contains("Apple")
		and s_cont.contains("Basket(Berry)")
		and s_cont.contains("Stone...")
		and not s_cont.contains("Carrot")
	)
	if not cont_ok:
		_fail("Fix 4 container preview mismatch: " + s_cont)

	wv._tiles[Vector2i(3, 1)] = {"object_id": 0, "floor_id": 15}
	var s_floor: String = WorldViewQueries.get_hover_summary_for_tile(wv, Vector2i(3, 1))
	if not s_floor.contains("Wood Floor") or not s_floor.contains("地板"):
		_fail("Fix 4 floor summary mismatch: " + s_floor)

	# Fix 6, 7, 9a/b: HUD yum_chain, max_value=100.0, condition texts, bleeding sync, curse
	var hud: HudPanel = HudPanel.new()
	hud.asset_loader = loader
	root.add_child(hud)
	hud._ready()
	if absf(hud._yum_bar.max_value - 100.0) > 0.01:
		_fail("Expected _yum_bar.max_value == 100.0")
	hud.update_stats({
		"age": 20.0, "food": 12, "max_food": 20, "temperature": 0.5,
		"yum_bonus": 45, "yum_chain": 6, "bleeding": true, "fever": true, "dying": false,
	})
	if absf(hud._yum_bar.value - 45.0) > 0.01:
		_fail("Expected _yum_bar.value == 45.0, got %f" % hud._yum_bar.value)
	if not hud._food_lbl.text.contains("YUM +45 (x6)"):
		_fail("Expected YUM +45 (x6) in food label: " + hud._food_lbl.text)
	var ctxt: String = hud._curse_lbl.text
	if not ctxt.contains("蛇咬用抗蛇毒道具") or not ctxt.contains("/bandage"):
		_fail("Fix 7 bleeding text mismatch: " + ctxt)
	if not ctxt.contains("体温升高且饥饿加快，注意避热进食等待自愈"):
		_fail("Fix 7 fever text mismatch: " + ctxt)

	hud.set_local_entity_info({
		"name": "Alice", "bleeding": true, "fever": false,
		"cursed": true, "clothing_ids": [0, 0, 0, 0, 0, 0],
	})
	var ctxt2: String = hud._curse_lbl.text
	var ctxt2_ok: bool = (
		hud._is_bleeding
		and ctxt2.contains("诅咒: C+ (被诅咒)")
		and ctxt2.contains("流血中")
	)
	if not ctxt2_ok:
		_fail("Fix 9 bleeding sync or unmasked curse failed: " + ctxt2)

	# Fix 7: SurvivalAlertController edge trigger + throttle
	var audio: AudioManager = AudioManager.new()
	root.add_child(audio)
	var alerts: SurvivalAlertController = SurvivalAlertController.new()
	if alerts.check_and_trigger(audio, true, false, false, 1000) != "bleeding":
		_fail("Expected bleeding alert on false->true")
	if alerts.check_and_trigger(audio, true, false, false, 2000) != "":
		_fail("Expected no repeat alert while staying bleeding")
	var _clr: String = alerts.check_and_trigger(audio, false, false, false, 2100)
	if alerts.check_and_trigger(audio, true, false, false, 2500) != "":
		_fail("Expected bleeding alert to be throttled within 3000ms")
	if alerts.check_and_trigger(audio, true, true, false, 2600) != "fever":
		_fail("Expected independent fever alert on false->true")
	var _clr2: String = alerts.check_and_trigger(audio, false, false, false, 4500)
	if alerts.check_and_trigger(audio, true, false, true, 5000) != "dying":
		_fail("Expected dying alert after throttle window")
	if audio.play_count < 3:
		_fail("Expected audio.play_count >= 3, got %d" % audio.play_count)

	# Fix 9c: EntityView renders clothing_contained for other players' backpacks
	var other_ev: EntityView = EntityView.new()
	other_ev.entity_id = 2
	root.add_child(other_ev)
	other_ev.update_from_delta({
		"entity_id": 2, "object_id": 19, "x": 4, "y": 4, "age": 20.0,
		"clothing_ids": [0, 0, 0, 0, 0, 50],
		"clothing_contained": [[], [], [], [], [], [10, 12]],
	}, loader)
	var pack_view: LayeredObjectView = other_ev.clothing_views["p"]
	if not pack_view.visible or pack_view._slot_views.size() < 2:
		_fail("Fix 9c expected backpack contained items, got %d" % pack_view._slot_views.size())

	print("OK_R4_FIXES_4_6_7_9")
	quit(0)
"""
    proc = _run_godot_script(tmp_path, "test_r4_part2.gd", gd_script)
    assert "OK_R4_FIXES_4_6_7_9" in proc.stdout
