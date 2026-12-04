"""Round 5 Track F regression tests: Godot 4.3 client rendering, pathfinding, UI & WS guards."""

from __future__ import annotations

from pathlib import Path

CLIENT_SCRIPTS = Path(__file__).resolve().parents[3] / "client" / "scripts"


def _read(rel: str) -> str:
    return (CLIENT_SCRIPTS / rel).read_text(encoding="utf-8")


def test_r5_f1_f4_flying_walkability_and_bresenham_wall_between() -> None:
    txt = _read("world/world_view_queries.gd")
    assert "static func is_local_player_flying(wv: WorldView) -> bool:" in txt
    assert 'bool(tags.get("can_fly", false))' in txt
    assert '.contains("+fly")' in txt
    assert "if is_local_player_flying(wv):" in txt
    # Bresenham stepping parity with server movement.py
    assert "var err: int = dx - dy" in txt
    assert "var e2: int = 2 * err" in txt


def test_r5_f2_wall_between_guards_in_clicks_and_f_key() -> None:
    clicks = _read("main_click_actions.gd")
    assert clicks.count("WorldViewQueries.has_wall_between(") >= 8
    helpers = _read("main_item_helpers.gd")
    assert helpers.count("WorldViewQueries.has_wall_between(") >= 4


def test_r5_f3_floor_hugging_not_forced_to_z_minus_one() -> None:
    txt = _read("world/world_view_tiles.gd")
    assert "view.z_index = -1 if is_draw_behind else 0" in txt
    assert "is_floor_hugging or is_draw_behind" not in txt


def test_r5_f5_f12_ws_client_state_guard_and_close_timeout_reason() -> None:
    txt = _read("net/ws_client.gd")
    assert (
        'if _state != State.READY and not (_state == State.CLOSING and _local_close_reason == ""):'
        in txt
    )
    assert (
        txt.count(
            "var fallback_reason: String = _local_close_reason "
            'if _local_close_reason != "" else "close_timeout"'
        )
        == 2
    )
    assert 'disconnected.emit("1006:close_timeout")' not in txt


def test_r5_f6_f7_hud_curse_clip_and_social_panel_invite_guard() -> None:
    hud = _read("ui/hud_corners.gd")
    assert 'hud._curse_lbl = make_clip_label("状态: 正常", UiTheme.COLOR_MINT, 12)' in hud
    soc = _read("ui/social_panel.gd")
    assert (
        'or (_awaiting_invite_ack and (status_msg == "结缘成功" or status_msg == "已拒绝邀约"))'
        in soc
    )


def test_r5_f8_f9_f10_f11_safe_int_and_net_handlers() -> None:
    eq = _read("main_equipment_actions.gd")
    assert "int(ed.get(" not in eq
    assert 'HudStatsBinder.safe_int(ed, "mounted_object_id", 0)' in eq
    inp = _read("main_input_controller.gd")
    assert 'HudStatsBinder.safe_int(ed, "held_object_id", 0)' in inp
    assert 'HudStatsBinder.safe_int(ed_m, "mounted_object_id", 0)' in inp
    nh = _read("main_net_handlers.gd")
    assert 'HudStatsBinder.safe_str(msg, "error_code", "unknown")' in nh
    assert 'HudStatsBinder.safe_str(msg, "message", "").strip_edges()' in nh
    assert "main.hud._is_bleeding" in nh and "main.hud._is_fever" in nh
    assert 'main.hud.set_status("正在重新进入世界...")' in nh
    assert nh.count("if not main._was_in_game") >= 3


def test_r5_gdscript_strict_typing_and_loc_budget() -> None:
    for gd in sorted(CLIENT_SCRIPTS.rglob("*.gd")):
        text = gd.read_text(encoding="utf-8")
        lines = text.splitlines()
        assert len(lines) <= 400, f"{gd.relative_to(CLIENT_SCRIPTS)} has {len(lines)} lines (> 400)"
        assert ":=" not in text, f"Found forbidden ':=' in {gd.relative_to(CLIENT_SCRIPTS)}"
