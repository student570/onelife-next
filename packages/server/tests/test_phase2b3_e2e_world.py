"""Phase 2B-3 E2E World Test: Lazy Biome Gen, Clothing, Container TimeStretch, Cold Restart."""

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
    ChunkDeltaBatch,
    EntityDeltaBatch,
    PlayerStatsUpdate,
    ServerObjectDef,
    ServerWorldBundle,
    TransitionRule,
)
from onelife_server.bot import HeadlessBot
from onelife_server.world.chunk_grid import ChunkSnapshot


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _obj(oid: int, name: str, **kw: object) -> ServerObjectDef:
    base = ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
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
    return msgspec.structs.replace(base, **kw)  # type: ignore[arg-type]


def _write_bundle(tmp_path: Path) -> Path:
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="e2e-2b3",
        objects={
            10: _obj(10, "Basket", num_slots=2, slot_size=1.0, slot_time_stretch=0.5),
            20: _obj(20, "Berry", food_value=4, contain_size=1.0),
            21: _obj(21, "Rotten Berry", contain_size=1.0),
            30: _obj(30, "Hat", clothing="h", r_value=0.5),
            100: _obj(100, "Pine", biomes=(0, 1), map_chance=1.0, permanent=True),
        },
        categories={},
        transitions=(
            TransitionRule(
                actor=-1,
                target=20,
                new_actor=0,
                new_target=21,
                auto_decay_seconds=3,
                epoch_auto_decay=0,
                actor_min_use_fraction=0.0,
                target_min_use_fraction=0.0,
                reverse_use_actor=False,
                reverse_use_target=False,
                no_use_actor=False,
                no_use_target=False,
                last_use_actor=False,
                last_use_target=False,
                move=0,
                desired_move_dist=0,
            ),
        ),
        ground_heat={0: 0.0, 1: -0.5},
    )
    path = tmp_path / "world_2b3.msgpack"
    path.write_bytes(msgspec.msgpack.encode(bundle))
    return path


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
        "--seconds-per-year",
        "60.0",
        "--base-hunger-interval-sec",
        "30.0",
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


def test_phase2b3_e2e_biome_clothing_container_and_cold_restart(tmp_path: Path) -> None:
    """E2E: lazy biome chunk gen, wear clothing, put decaying berry in container, restart, decay."""
    world_path = _write_bundle(tmp_path)
    db_path = tmp_path / "world_2b3.sqlite"

    # Seed starter items at chunk (0, 0): Basket(10), Berry(20), Hat(30)
    from onelife_server.persistence.sqlite_writer import PersistenceWorker
    from onelife_server.world.chunk_grid import ChunkGrid, TileState

    seed_grid = ChunkGrid()
    seed_grid.set_tile(1, 0, TileState(object_id=10))
    seed_grid.set_tile(2, 0, TileState(object_id=20))
    seed_grid.set_tile(3, 0, TileState(object_id=30))
    w = PersistenceWorker(db_path, flush_interval_sec=0.1)
    w.start()
    w.enqueue_chunk_snapshot((0, 0), seed_grid.encode_chunk((0, 0)))
    w.shutdown_and_flush()

    ws_port = _free_tcp_port()
    admin_port = _free_tcp_port()
    acc_tsv1 = tmp_path / "acc_world1.tsv"
    acc_tsv1.write_text("eve2b3@test.local\tk_obs\tplayer\tactive\t0\t\t\n", encoding="utf-8")
    proc1 = _spawn_server(world_path, db_path, ws_port, admin_port, accounts_tsv=acc_tsv1)

    async def _phase1() -> int:
        bot = HeadlessBot("127.0.0.1", ws_port)
        await bot.connect()
        try:
            _, welcome = await bot.login("eve2b3@test.local", key="k_obs")
            assert welcome is not None
            # Move to (32, 0) to trigger lazy generation of chunk (2, 0), then come back
            await bot.move(32, 0)
            saw_lazy_pine = any(
                x >= 16 and td.object_id == 100 for (x, _), td in bot.known_tiles.items()
            )
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not saw_lazy_pine:
                pkt = await bot.recv_msg(timeout_sec=1.0)
                if isinstance(pkt, ChunkDeltaBatch):
                    for d in pkt.tiles:
                        if d.x >= 16 and d.object_id == 100:
                            saw_lazy_pine = True
            assert saw_lazy_pine

            # Return to starter area: pickup Hat(30) at (3, 0) and wear it
            await bot.move(3, 0)
            await anyio.sleep(0.1)
            await bot.pickup(3, 0)
            await anyio.sleep(0.1)
            await bot.wear()
            saw_clothing = False
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and not saw_clothing:
                pkt = await bot.recv_msg(timeout_sec=1.0)
                if isinstance(pkt, EntityDeltaBatch):
                    for d in pkt.entities:
                        if d.entity_id == welcome.player_entity_id and 30 in d.clothing_ids:
                            saw_clothing = True
            assert saw_clothing

            # Pickup Berry(20) at (2, 0) and put into Basket(10) at (1, 0)
            await bot.move(2, 0)
            await anyio.sleep(0.1)
            await bot.pickup(2, 0)
            await anyio.sleep(0.1)
            await bot.move(1, 0)
            await anyio.sleep(0.1)
            put_ts_ms = int(time.time() * 1000)
            await bot.put(1, 0)
            await anyio.sleep(0.15)
            return put_ts_ms
        finally:
            await bot.close()

    try:
        _wait_for_health("127.0.0.1", admin_port)
        put_ts_ms = anyio.run(_phase1)
    finally:
        _stop_server(proc1)

    # Verify modified chunk (0, 0) persisted while unmodified natural chunk (1, 0) stays clean
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row0 = conn.execute("SELECT payload FROM chunks WHERE cx=0 AND cy=0").fetchone()
        row1 = conn.execute("SELECT payload FROM chunks WHERE cx=1 AND cy=0").fetchone()
        assert row0 is not None and row1 is None
        snap0 = msgspec.msgpack.decode(row0[0], type=ChunkSnapshot)
        tile_map = {(t[0], t[1]): t for t in snap0.tiles}
        assert (1, 0) in tile_map
        _, _, oid, contained, _, _, _, c_etas, _ = tile_map[(1, 0)]
        assert oid == 10
        assert contained == (20,)
        assert len(c_etas) == 1
        assert c_etas[0] - put_ts_ms >= 4_500
    finally:
        conn.close()

    # Cold Restart: wait for contained Berry(20) to decay to Rotten Berry(21) on schedule!
    ws_port2 = _free_tcp_port()
    admin_port2 = _free_tcp_port()
    obs_tsv = tmp_path / "obs_world.tsv"
    obs_tsv.write_text("ada2b3@test.local\tk_obs\tadmin\tactive\t0\t\t\n", encoding="utf-8")
    proc2 = _spawn_server(world_path, db_path, ws_port2, admin_port2, accounts_tsv=obs_tsv)

    async def _phase2() -> None:
        bot = HeadlessBot("127.0.0.1", ws_port2)
        await bot.connect()
        try:
            _, welcome = await bot.login("ada2b3@test.local", key="k_obs")
            assert welcome is not None
            if (1, 0) not in bot.known_tiles:
                await bot.send_msg(AdminCommand(raw_command="/tp 1 0"))
                deadline_sync = time.monotonic() + 3.0
                while time.monotonic() < deadline_sync and (1, 0) not in bot.known_tiles:
                    with anyio.move_on_after(0.25):
                        await bot.recv_msg(timeout_sec=0.5)
            tile_1_0 = bot.known_tiles.get((1, 0))
            decayed_in_basket = tile_1_0 is not None and tile_1_0.contained_ids == (21,)
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline and not decayed_in_basket:
                pkt = await bot.recv_msg(timeout_sec=7.5)
                if isinstance(pkt, ChunkDeltaBatch):
                    for d in pkt.tiles:
                        if (d.x, d.y) == (1, 0) and d.contained_ids == (21,):
                            decayed_in_basket = True
                elif isinstance(pkt, PlayerStatsUpdate):
                    pass
            assert decayed_in_basket
        finally:
            await bot.close()

    try:
        _wait_for_health("127.0.0.1", admin_port2)
        anyio.run(_phase2)
    finally:
        _stop_server(proc2)
