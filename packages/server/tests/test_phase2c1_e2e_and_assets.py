"""Phase 2C-1.5 E2E HeadlessBot test & OneLifeData7/OneLife baseline verification."""

from __future__ import annotations

import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import anyio
import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    AdminCommand,
    AdminResponse,
    ChatEvent,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
    SocialUpdate,
)
from onelife_server.bot import HeadlessBot

DATA7_DIR = Path(__file__).resolve().parents[3] / "OneLifeData7"
ONELIFE_DIR = Path(__file__).resolve().parents[4] / "OneLife"


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _write_bundle(tmp_path: Path) -> Path:
    stone = ServerObjectDef(
        id=33,
        raw_description="Stone",
        base_name="Stone",
        biomes=(0,),
        permanent=False,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=True,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=True,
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
        slot_size=0.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=False,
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
    )
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="e2e-2c1",
        objects={33: stone},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    p = tmp_path / "world_2c1.msgpack"
    p.write_bytes(msgspec.msgpack.encode(bundle))
    return p


def _wait_for_health(host: str, port: int, timeout_sec: float = 10.0) -> dict[str, object]:
    import urllib.request

    deadline = time.monotonic() + timeout_sec
    url = f"http://{host}:{port}/health"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=0.5) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))  # type: ignore[no-any-return]
        except Exception:
            time.sleep(0.1)
    raise TimeoutError(f"Server did not become healthy at {url}")


def _spawn_server(
    world_path: Path,
    db_path: Path,
    ws_port: int,
    admin_port: int,
    accounts_tsv: Path | None = None,
) -> subprocess.Popen[str]:
    cmd = [
        sys.executable,
        "-m",
        "onelife_server.cli",
        "--world",
        str(world_path),
        "--db",
        str(db_path),
        "--ws-host",
        "127.0.0.1",
        "--ws-port",
        str(ws_port),
        "--admin-host",
        "127.0.0.1",
        "--admin-port",
        str(admin_port),
        "--tick-hz",
        "20",
    ]
    if accounts_tsv is not None:
        cmd.extend(["--accounts-tsv", str(accounts_tsv)])
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )


def _stop_server(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=8.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3.0)


def test_phase2c1_e2e_chat_social_and_admin_rejection(tmp_path: Path) -> None:
    """Subprocess E2E: 2 HeadlessBots test SAY, I AM <18 block, /invite+/accept, and admin block."""
    world_path = _write_bundle(tmp_path)
    db_path = tmp_path / "world_2c1.sqlite"
    ws_port = _free_tcp_port()
    admin_port = _free_tcp_port()
    acc_tsv = tmp_path / "acc_2c1.tsv"
    acc_tsv.write_text(
        "eve_bot@test.local\tk_obs\tplayer\tactive\t0\t\t\n"
        "ada_bot@test.local\tk_obs\tplayer\tactive\t0\t\t\n",
        encoding="utf-8",
    )
    proc = _spawn_server(world_path, db_path, ws_port, admin_port, accounts_tsv=acc_tsv)

    async def _run() -> None:
        bot1 = HeadlessBot("127.0.0.1", ws_port)
        bot2 = HeadlessBot("127.0.0.1", ws_port)
        await bot1.connect()
        await bot2.connect()
        try:
            _, w1 = await bot1.login("eve_bot@test.local", key="k_obs")
            await bot2.login("ada_bot@test.local", key="k_obs")
            assert w1 is not None

            # Non-admin /tp rejected
            await bot1.send_msg(AdminCommand(raw_command="/tp 10 10"))
            saw_denied = False
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not saw_denied:
                pkt = await bot1.recv_msg(timeout_sec=1.5)
                if isinstance(pkt, AdminResponse) and not pkt.ok:
                    saw_denied = True
            assert saw_denied

            # Eve spawns unnamed (no email/identifier leak into EntityDelta.name)
            assert bot1.entities[w1.player_entity_id].name == ""

            # SAY broadcast & non-Eve child (bot2) I AM blocked under 18 with system message
            await bot1.send_msg(SayChat(text="你好世界"))
            await bot2.send_msg(SayChat(text="I AM TESTER"))
            saw_say = False
            saw_iam_block = False
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not (saw_say and saw_iam_block):
                pkt2 = await bot2.recv_msg(timeout_sec=1.5)
                if isinstance(pkt2, ChatEvent) and pkt2.text == "你好世界":
                    saw_say = True
                if isinstance(pkt2, ChatEvent) and pkt2.is_system and "18" in pkt2.text:
                    saw_iam_block = True
            assert saw_say and saw_iam_block

            # Social invite + accept
            await bot1.send_msg(SocialCommand(op="invite", bond_type="bestie", target=""))
            await anyio.sleep(0.1)
            await bot2.send_msg(SocialCommand(op="accept"))
            saw_bond = False
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not saw_bond:
                pkt = await bot2.recv_msg(timeout_sec=1.5)
                if isinstance(pkt, SocialUpdate) and len(pkt.bonds) == 1:
                    saw_bond = True
            assert saw_bond
        finally:
            await bot1.close()
            await bot2.close()

    try:
        _wait_for_health("127.0.0.1", admin_port)
        anyio.run(_run)
    finally:
        _stop_server(proc)

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT event_type FROM append_events").fetchall()
        ev_types = {r[0] for r in rows}
        assert {"player_birth", "admin_denied", "relation_history"}.issubset(ev_types)
    finally:
        conn.close()


def test_real_002_md_and_onelifedata7_baseline_assets() -> None:
    """Verify real OneLifeData7 & OneLife baseline files when sibling repos exist."""
    if not DATA7_DIR.is_dir():
        return
    assert (DATA7_DIR / "objects" / "198.txt").is_file()
    assert (DATA7_DIR / "objects" / "770.txt").is_file()
    if ONELIFE_DIR.is_dir():
        assert (ONELIFE_DIR / "server" / "server.cpp").is_file()
        assert (ONELIFE_DIR / "gameSource" / "game.cpp").is_file()
