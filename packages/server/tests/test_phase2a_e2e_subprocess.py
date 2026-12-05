"""Phase 2A E2E subprocess tests: Graceful Shutdown (SIGTERM) + SIGKILL WAL Crash Recovery."""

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
    PROTOCOL_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    AdminCommand,
    CategoryDef,
    ServerObjectDef,
    ServerWorldBundle,
)
from onelife_server.bot import HeadlessBot
from onelife_server.world.chunk_grid import ChunkSnapshot


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _write_minimal_world(tmp_path: Path) -> Path:
    """Build a self-contained minimal ServerWorldBundle in tmp_path."""

    def obj(oid: int, name: str, *, permanent: bool = False) -> ServerObjectDef:
        return ServerObjectDef(
            id=oid,
            raw_description=name,
            base_name=name,
            biomes=(0,),
            permanent=permanent,
            min_pickup_age=3,
            max_pickup_age=-1,
            containable=not permanent,
            contain_size=1.0,
            vert_slot_rot=0.0,
            held_in_hand=not permanent,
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
        data_version=441,
        source_commit="e2e-self-contained",
        objects={
            31: obj(31, "Wild Gooseberry"),
            33: obj(33, "Stone"),
            34: obj(34, "Sharp Stone"),
            143: obj(143, "Berry Bush", permanent=True),
        },
        categories={1: CategoryDef(1, False, False, (31,), (0.0,))},
        transitions=(),
        ground_heat={},
    )
    world_path = tmp_path / "server_world.msgpack"
    world_path.write_bytes(msgspec.msgpack.encode(bundle))
    return world_path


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
    *,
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
    )


async def _move_pickup_and_drop(ws_port: int, identifier: str, key: str = "k_obs") -> None:
    bot = HeadlessBot("127.0.0.1", ws_port)
    await bot.connect()
    auth, welcome = await bot.login(identifier, data_version=441, key=key)
    assert auth.ok is True
    assert welcome is not None
    assert welcome.protocol_version == PROTOCOL_VERSION
    assert welcome.data_version == 441
    assert bot.known_tiles[(2, 0)].object_id == 31

    await bot.move(2, 0)
    await bot.pickup(2, 0)
    await bot.move(5, 5)
    await bot.drop(5, 5)

    deadline = anyio.current_time() + 3.0
    while anyio.current_time() < deadline:
        with anyio.move_on_after(0.25):
            await bot.recv_msg(timeout_sec=0.25)
        t_drop = bot.known_tiles.get((5, 5))
        if t_drop is not None and t_drop.object_id == 31:
            break
    assert bot.known_tiles[(2, 0)].object_id == 0
    assert bot.known_tiles[(5, 5)].object_id == 31
    await bot.close()


def test_real_subprocess_vertical_slice_sigterm_and_cold_restart(tmp_path: Path) -> None:
    """Graceful Shutdown (SIGTERM) + Cold Restart state recovery."""
    world_path = _write_minimal_world(tmp_path)
    db_path = tmp_path / "onelife_e2e.sqlite"
    ws_port_1 = _free_tcp_port()
    admin_port_1 = _free_tcp_port()

    acc_tsv_1 = tmp_path / f"acc_{ws_port_1}.tsv"
    acc_tsv_1.write_text(
        "bot_alice@test.local\tk_obs\tplayer\tactive\t0\t\t\n",
        encoding="utf-8",
    )
    proc_1 = _spawn_server(world_path, db_path, ws_port_1, admin_port_1, accounts_tsv=acc_tsv_1)
    try:
        health = _wait_for_health("127.0.0.1", admin_port_1)
        assert health["status"] == "ok"

        anyio.run(_move_pickup_and_drop, ws_port_1, "bot_alice@test.local")

        os.kill(proc_1.pid, signal.SIGTERM)
        ret_1 = proc_1.wait(timeout=10.0)
        assert ret_1 == 0, f"stderr: {proc_1.stderr.read() if proc_1.stderr else ''}"
    finally:
        if proc_1.poll() is None:
            proc_1.kill()
            proc_1.wait(timeout=5.0)

    wal_path = Path(f"{db_path}-wal")
    assert not wal_path.exists() or wal_path.stat().st_size == 0

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        events = conn.execute("SELECT event_type FROM append_events ORDER BY seq").fetchall()
        ev_types = [row[0] for row in events]
        assert "tile_pickup" in ev_types
        assert "tile_drop" in ev_types
    finally:
        conn.close()

    ws_port_2 = _free_tcp_port()
    admin_port_2 = _free_tcp_port()
    obs_tsv = tmp_path / f"obs_{ws_port_2}.tsv"
    obs_tsv.write_text(
        "bot_bob@test.local\tk_obs\tadmin\tactive\t0\t\t\nbot_crash_b@test.local\tk_obs\tadmin\tactive\t0\t\t\n",
        encoding="utf-8",
    )
    proc_2 = _spawn_server(world_path, db_path, ws_port_2, admin_port_2, accounts_tsv=obs_tsv)
    try:
        _wait_for_health("127.0.0.1", admin_port_2)

        async def _bot_session_2() -> None:
            bot = HeadlessBot("127.0.0.1", ws_port_2)
            await bot.connect()
            auth, welcome = await bot.login("bot_bob@test.local", data_version=441, key="k_obs")
            assert auth.ok is True and welcome is not None
            if (5, 5) not in bot.known_tiles:
                await bot.send_msg(AdminCommand(raw_command="/tp 0 0"))
                deadline_sync = time.monotonic() + 3.0
                while time.monotonic() < deadline_sync and (5, 5) not in bot.known_tiles:
                    with anyio.move_on_after(0.25):
                        await bot.recv_msg(timeout_sec=0.5)
            t_old = bot.known_tiles.get((2, 0))
            assert t_old is None or t_old.object_id == 0
            assert bot.known_tiles[(5, 5)].object_id == 31
            await bot.close()

        anyio.run(_bot_session_2)

        os.kill(proc_2.pid, signal.SIGTERM)
        ret_2 = proc_2.wait(timeout=10.0)
        assert ret_2 == 0
    finally:
        if proc_2.poll() is None:
            proc_2.kill()
            proc_2.wait(timeout=5.0)


def test_crash_recovery_sigkill_wal_replay(tmp_path: Path) -> None:
    """Real SIGKILL Crash Recovery:

    1. Start subprocess A, move/pickup/drop via HeadlessBot.
    2. Poll via independent read-only SQLite connection until chunk + append_events are committed
       AND -wal file exists with non-zero uncheckpointed bytes.
    3. Send real SIGKILL to subprocess A (no graceful shutdown).
    4. Cold-start subprocess B on same DB and verify 100% WAL replay recovery of Chunk + Events.
    """
    world_path = _write_minimal_world(tmp_path)
    db_path = tmp_path / "onelife_sigkill.sqlite"
    wal_path = Path(f"{db_path}-wal")
    ws_port_1 = _free_tcp_port()
    admin_port_1 = _free_tcp_port()

    acc_tsv_c1 = tmp_path / f"acc_crash_{ws_port_1}.tsv"
    acc_tsv_c1.write_text(
        "bot_crash_a@test.local\tk_obs\tplayer\tactive\t0\t\t\n",
        encoding="utf-8",
    )
    proc_1 = _spawn_server(world_path, db_path, ws_port_1, admin_port_1, accounts_tsv=acc_tsv_c1)
    wal_size_before_kill = 0
    try:
        _wait_for_health("127.0.0.1", admin_port_1)
        anyio.run(_move_pickup_and_drop, ws_port_1, "bot_crash_a@test.local")

        # Wait until writer thread commits both Chunk and AppendEvents into non-empty -wal
        deadline = time.monotonic() + 5.0
        committed_in_wal = False
        while time.monotonic() < deadline:
            if wal_path.exists() and wal_path.stat().st_size > 0:
                ro_conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                try:
                    ev_rows = ro_conn.execute(
                        "SELECT event_type FROM append_events ORDER BY seq"
                    ).fetchall()
                    ev_types = [r[0] for r in ev_rows]
                    chunk_row = ro_conn.execute(
                        "SELECT payload FROM chunks WHERE cx=0 AND cy=0"
                    ).fetchone()
                    if (
                        "tile_pickup" in ev_types
                        and "tile_drop" in ev_types
                        and chunk_row is not None
                    ):
                        # Verify chunk snapshot actually contains (5, 5) -> 31
                        snap = msgspec.msgpack.decode(bytes(chunk_row[0]), type=ChunkSnapshot)
                        if any(t[0] == 5 and t[1] == 5 and t[2] == 31 for t in snap.tiles):
                            wal_size_before_kill = wal_path.stat().st_size
                            committed_in_wal = True
                            break
                finally:
                    ro_conn.close()
            time.sleep(0.05)

        assert committed_in_wal is True
        assert wal_size_before_kill > 0
        print(f"[SIGKILL-E2E] pre-kill -wal bytes={wal_size_before_kill}")

        # Abrupt SIGKILL (no graceful shutdown or wal_checkpoint(TRUNCATE))
        os.kill(proc_1.pid, signal.SIGKILL)
        proc_1.wait(timeout=5.0)
        assert wal_path.exists() and wal_path.stat().st_size > 0
    finally:
        if proc_1.poll() is None:
            proc_1.kill()
            proc_1.wait(timeout=5.0)

    # Cold-start subprocess B against the uncheckpointed WAL database
    ws_port_2 = _free_tcp_port()
    admin_port_2 = _free_tcp_port()
    obs_tsv = tmp_path / f"obs_{ws_port_2}.tsv"
    obs_tsv.write_text(
        "bot_bob@test.local\tk_obs\tadmin\tactive\t0\t\t\nbot_crash_b@test.local\tk_obs\tadmin\tactive\t0\t\t\n",
        encoding="utf-8",
    )
    proc_2 = _spawn_server(world_path, db_path, ws_port_2, admin_port_2, accounts_tsv=obs_tsv)
    try:
        _wait_for_health("127.0.0.1", admin_port_2)

        async def _verify_recovered_state() -> None:
            bot = HeadlessBot("127.0.0.1", ws_port_2)
            await bot.connect()
            auth, welcome = await bot.login("bot_crash_b@test.local", data_version=441, key="k_obs")
            assert auth.ok is True and welcome is not None
            if (5, 5) not in bot.known_tiles:
                await bot.send_msg(AdminCommand(raw_command="/tp 0 0"))
                deadline_sync = time.monotonic() + 3.0
                while time.monotonic() < deadline_sync and (5, 5) not in bot.known_tiles:
                    with anyio.move_on_after(0.25):
                        await bot.recv_msg(timeout_sec=0.5)
            t_old = bot.known_tiles.get((2, 0))
            assert t_old is None or t_old.object_id == 0
            assert bot.known_tiles[(5, 5)].object_id == 31
            await bot.close()

        anyio.run(_verify_recovered_state)

        ro_conn2 = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            ev_rows2 = ro_conn2.execute(
                "SELECT event_type FROM append_events ORDER BY seq"
            ).fetchall()
            ev_types2 = [r[0] for r in ev_rows2]
            assert "tile_pickup" in ev_types2
            assert "tile_drop" in ev_types2
        finally:
            ro_conn2.close()

        os.kill(proc_2.pid, signal.SIGTERM)
        ret_2 = proc_2.wait(timeout=10.0)
        assert ret_2 == 0
    finally:
        if proc_2.poll() is None:
            proc_2.kill()
            proc_2.wait(timeout=5.0)
