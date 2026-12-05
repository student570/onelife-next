"""Phase 3B-3 Godot 4 Headless UI Panels, Protocol & Live Admin/Social/Chat E2E Tests."""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    AdminCommand,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CLIENT_DIR = REPO_ROOT / "client"


def _find_godot() -> str:
    found = shutil.which("godot") or shutil.which("godot4")
    if found:
        return found
    local_bin = Path.home() / ".local" / "bin" / "godot"
    assert local_bin.is_file(), "Godot 4 binary not found"
    return str(local_bin)


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _godot_no_auto_assets_env() -> dict[str, str]:
    env = os.environ.copy()
    env["ONELIFE_ASSETS_DIR"] = "none"
    return env


def test_godot_phase3b3_ui_panels() -> None:
    godot = _find_godot()
    proc = subprocess.run(
        [
            godot,
            "--headless",
            "--path",
            str(CLIENT_DIR),
            "--script",
            "res://tests/test_phase3b3_ui_panels.gd",
        ],
        capture_output=True,
        text=True,
        env=_godot_no_auto_assets_env(),
        timeout=30,
    )
    assert proc.returncode == 0, f"Godot Phase 3B-3 UI test failed:\n{proc.stdout}\n{proc.stderr}"
    assert "PHASE3B3_UI_PANELS_OK" in proc.stdout


def test_godot_phase3b3_live_chat_social_admin_e2e(tmp_path: Path) -> None:
    godot = _find_godot()
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="test3b3",
        objects={
            19: ServerObjectDef(
                id=19,
                raw_description="Female001",
                base_name="Female001",
                biomes=(0,),
                permanent=False,
                min_pickup_age=3,
                max_pickup_age=-1,
                containable=False,
                contain_size=1.0,
                vert_slot_rot=0.0,
                held_in_hand=False,
                rideable=False,
                blocks_walking=False,
                left_blocking_radius=0,
                right_blocking_radius=0,
                map_chance=0.0,
                heat_value=0,
                r_value=0.0,
                food_value=0,
                speed_mult=1.0,
                clothing="n",
                deadly_distance=0,
                use_distance=1,
                num_slots=0,
                slot_size=1.0,
                slot_time_stretch=0.0,
                slots_locked=False,
                num_uses=1,
                use_chance=0.0,
                is_person=True,
                race=0,
                person_no_spawn=False,
                male=False,
                death_marker=False,
                home_marker=False,
                floor=False,
                floor_hugging=False,
                wall_layer=False,
                apocalypse_trigger=False,
                monument_step=False,
                monument_done=False,
                monument_call=False,
                become_use_target=-1,
                var_is_numeral=False,
                use_var_serial_numbers=False,
            ),
        },
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    bundle_path = tmp_path / "server_world.msgpack"
    bundle_path.write_bytes(msgspec.msgpack.encode(bundle))
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "accounts.tsv").write_text(
        "admin@test.local\tADMIN_KEY_123\tadmin\tactive\t0\t\tSOUL_ADMIN_1\n",
        encoding="utf-8",
    )

    ws_port = _free_tcp_port()
    health_port = _free_tcp_port()
    accounts_tsv = data_dir / "accounts.tsv"
    db_path = data_dir / "world.sqlite"
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "onelife_server.cli",
            "--world",
            str(bundle_path),
            "--db",
            str(db_path),
            "--ws-host",
            "127.0.0.1",
            "--ws-port",
            str(ws_port),
            "--admin-host",
            "127.0.0.1",
            "--admin-port",
            str(health_port),
            "--accounts-tsv",
            str(accounts_tsv),
            "--data-version",
            "441",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        ready = False
        for _ in range(50):
            if proc.poll() is not None:
                out, err = proc.communicate(timeout=2)
                raise AssertionError(f"Server exited early ({proc.returncode}):\n{out}\n{err}")
            try:
                url = f"http://127.0.0.1:{health_port}/health"
                with urllib.request.urlopen(url, timeout=0.2) as r:
                    if r.status == 200:
                        ready = True
                        break
            except Exception:
                time.sleep(0.1)
        assert ready, "Server /health did not become ready"

        gd = subprocess.run(
            [
                godot,
                "--headless",
                "--path",
                str(CLIENT_DIR),
                "--script",
                "res://tests/test_phase3b3_ui_panels.gd",
                "--",
                "--port",
                str(ws_port),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert gd.returncode == 0, f"Godot Phase 3B-3 live E2E failed:\n{gd.stdout}\n{gd.stderr}"
        assert "PHASE3B3_LIVE_E2E_OK" in gd.stdout

        # Also verify Python schema round-trip compatibility for new outbound types
        say_dec = msgspec.msgpack.decode(msgspec.msgpack.encode(SayChat(text="hi")), type=SayChat)
        assert isinstance(say_dec, SayChat)
        assert isinstance(
            msgspec.msgpack.decode(
                msgspec.msgpack.encode(SocialCommand(op="invite", bond_type="lover", target="a")),
                type=SocialCommand,
            ),
            SocialCommand,
        )
        adm_dec = msgspec.msgpack.decode(
            msgspec.msgpack.encode(AdminCommand(raw_command="/vog")),
            type=AdminCommand,
        )
        assert isinstance(adm_dec, AdminCommand)
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5)
