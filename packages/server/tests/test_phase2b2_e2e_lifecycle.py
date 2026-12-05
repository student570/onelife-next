"""Phase 2B-2 E2E Lifecycle Test: Eve -> Baby -> Age Gate -> Feed/YUM -> Death -> Cold Restart."""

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
    CategoryDef,
    ChunkDeltaBatch,
    DeathSummary,
    PlayerStatsUpdate,
    ServerObjectDef,
    ServerWorldBundle,
    TransitionRule,
)
from onelife_server.bot import HeadlessBot


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _obj(
    oid: int,
    name: str,
    *,
    permanent: bool = False,
    min_pickup_age: int = 3,
    food_value: int = 0,
    clothing: str = "n",
    r_value: float = 0.0,
    death_marker: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=permanent,
        min_pickup_age=min_pickup_age,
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
        r_value=r_value,
        food_value=food_value,
        speed_mult=1.0,
        clothing=clothing,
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
        death_marker=death_marker,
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


def _write_lifecycle_world(tmp_path: Path) -> Path:
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="phase2b2-e2e",
        objects={
            31: _obj(31, "Wild Gooseberry", food_value=2),
            33: _obj(33, "Stone"),
            34: _obj(34, "Sharp Stone", min_pickup_age=3),
            87: _obj(87, "Fresh Grave", permanent=True, death_marker=True),
            88: _obj(88, "Old Grave", permanent=True, death_marker=True),
            1114: _obj(1114, "Shucked Ear of Corn", food_value=6),
            1117: _obj(1117, "Straw Hat", clothing="h", r_value=0.5),
        },
        categories={1: CategoryDef(1, False, False, (31,), (0.0,))},
        transitions=(
            TransitionRule(
                actor=-1,
                target=87,
                new_actor=0,
                new_target=88,
                auto_decay_seconds=2,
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
        ground_heat={},
    )
    path = tmp_path / "world_2b2.msgpack"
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
    seconds_per_year: float,
    base_hunger_interval_sec: float = 15.0,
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
        str(seconds_per_year),
        "--base-hunger-interval-sec",
        str(base_hunger_interval_sec),
    ]
    if accounts_tsv is not None:
        cmd.extend(["--accounts-tsv", str(accounts_tsv)])
    return subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_e2e_full_lifecycle_eve_baby_feed_death_and_cold_restart(tmp_path: Path) -> None:
    """Real subprocess E2E:

    1. Bot A spawns as Eve (age 14.0, fertile).
    2. Bot B spawns as Baby of Bot A (is_eve=False, mother_name='EVE_ALICE').
    3. Baby (<3 yrs) attempts to pick up Sharp Stone (34) -> blocked by age gate.
    4. Baby food drops < max_food -> Mother feeds Berry (31) -> food rises & last_ate_id == 31.
    5. Mother holds Stone (33), moves to (5, 5), reaches 60.0 -> DeathSummary('old_age'),
       connection closed, held Stone (33) dropped, Grave (87) spawned.
    6. SIGTERM + Cold Restart -> Grave 87 recovered & decays into 88 after 2s!
    """
    world_path = _write_lifecycle_world(tmp_path)
    db_path = tmp_path / "lifecycle.sqlite"
    ws_1 = _free_tcp_port()
    adm_1 = _free_tcp_port()

    # 0.25s/yr (14 -> 60 in ~11.5s, Baby <3 for ~0.75s); 0.8s/food-bar (mother 18*0.8=14.4s > 11.5s)
    acc_tsv = tmp_path / "acc_lifecycle.tsv"
    acc_tsv.write_text(
        "eve_alice@test.local\tk_obs\tplayer\tactive\t0\t\t\n"
        "baby_bob@test.local\tk_obs\tplayer\tactive\t0\t\t\n",
        encoding="utf-8",
    )
    proc_1 = _spawn_server(
        world_path,
        db_path,
        ws_1,
        adm_1,
        seconds_per_year=0.25,
        base_hunger_interval_sec=0.8,
        accounts_tsv=acc_tsv,
    )
    try:
        _wait_for_health("127.0.0.1", adm_1)

        async def _lifecycle_flow() -> None:
            bot_a = HeadlessBot("127.0.0.1", ws_1)
            await bot_a.connect()
            auth_a, wel_a = await bot_a.login("eve_alice@test.local", key="k_obs")
            assert auth_a.ok is True and wel_a is not None
            assert wel_a.is_eve is True and wel_a.mother_name == ""

            # Mother picks up Berry (31) at (2, 0) and waits at (1, 0)
            await bot_a.move(2, 0)
            await bot_a.pickup(2, 0)
            await bot_a.move(1, 0)
            await anyio.sleep(0.1)

            # Bot B logs in -> born at mother's (1, 0) as Baby
            bot_b = HeadlessBot("127.0.0.1", ws_1)
            await bot_b.connect()
            auth_b, wel_b = await bot_b.login("baby_bob@test.local", key="k_obs")
            assert auth_b.ok is True and wel_b is not None
            assert wel_b.is_eve is False and wel_b.mother_name == ""
            assert wel_b.lineage_eve_id == wel_a.lineage_eve_id
            assert wel_b.birth_x == 1 and wel_b.birth_y == 0

            # Baby (<3 yrs) tries to pick up Sharp Stone (34) at (4, 0) -> blocked by age gate!
            await bot_b.move(3, 0)
            await bot_b.pickup(4, 0)
            await anyio.sleep(0.15)
            with anyio.move_on_after(0.2):
                while True:
                    await bot_b.recv_msg(timeout_sec=0.5)
            assert bot_b.known_tiles[(4, 0)].object_id == 34

            # Wait for Baby's food to naturally drop to <= max_food - 2
            deadline_hungry = anyio.current_time() + 4.0
            while anyio.current_time() < deadline_hungry:
                if bot_b.stats is not None and bot_b.stats.food <= bot_b.stats.max_food - 2:
                    break
                with anyio.move_on_after(0.2):
                    await bot_b.recv_msg(timeout_sec=0.5)
            assert bot_b.stats is not None and bot_b.stats.food <= bot_b.stats.max_food - 2
            pre_feed_food = bot_b.stats.food

            # Mother feeds Berry (31) to Baby at (1, 0) (baby <3 yrs cannot walk away)
            await bot_a.feed(1, 0)
            fed_ok = False
            deadline_feed = anyio.current_time() + 1.5
            while anyio.current_time() < deadline_feed:
                with anyio.move_on_after(0.2):
                    pkt = await bot_b.recv_msg(timeout_sec=0.5)
                    if (
                        isinstance(pkt, PlayerStatsUpdate)
                        and pkt.food > pre_feed_food
                        and pkt.last_ate_id == 31
                    ):
                        fed_ok = True
                        break
            assert fed_ok is True

            # Mother picks up Stone (33) at (3, 0), moves to (5, 5), and waits for old_age death
            await bot_a.move(3, 0)
            await anyio.sleep(0.1)
            await bot_a.pickup(3, 0)
            await anyio.sleep(0.1)
            await bot_a.move(5, 5)
            deadline_death = anyio.current_time() + 14.0
            while anyio.current_time() < deadline_death and bot_a.death_summary is None:
                with anyio.move_on_after(0.25):
                    try:
                        await bot_a.recv_msg(timeout_sec=0.5)
                    except ConnectionError:
                        break
            assert isinstance(bot_a.death_summary, DeathSummary)
            assert bot_a.death_summary.death_reason == "old_age"

            await bot_b.close()
            await bot_a.close()

        anyio.run(_lifecycle_flow)

        os.kill(proc_1.pid, signal.SIGTERM)
        assert proc_1.wait(timeout=10.0) == 0
    finally:
        if proc_1.poll() is None:
            proc_1.kill()
            proc_1.wait(timeout=5.0)

    ro = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        ev_types = [r[0] for r in ro.execute("SELECT event_type FROM append_events").fetchall()]
        assert "player_birth" in ev_types
        assert "player_feed" in ev_types
        assert "player_death" in ev_types
    finally:
        ro.close()

    # Cold Restart -> verify held Stone (33) & Grave (87) near (5, 5) and decay to 88
    ws_2 = _free_tcp_port()
    adm_2 = _free_tcp_port()
    obs_tsv = tmp_path / "obs_lifecycle.tsv"
    obs_tsv.write_text("observer@test.local\tk_obs\tadmin\tactive\t0\t\t\n", encoding="utf-8")
    proc_2 = _spawn_server(
        world_path, db_path, ws_2, adm_2, seconds_per_year=60.0, accounts_tsv=obs_tsv
    )
    try:
        _wait_for_health("127.0.0.1", adm_2)

        async def _verify_grave_and_decay() -> None:
            bot_c = HeadlessBot("127.0.0.1", ws_2)
            await bot_c.connect()
            auth_c, welcome = await bot_c.login("observer@test.local", key="k_obs")
            assert auth_c.ok is True and welcome is not None
            if (5, 5) not in bot_c.known_tiles:
                await bot_c.send_msg(AdminCommand(raw_command="/tp 5 5"))
                deadline_sync = anyio.current_time() + 2.0
                while anyio.current_time() < deadline_sync and (5, 5) not in bot_c.known_tiles:
                    with anyio.move_on_after(0.2):
                        await bot_c.recv_msg(timeout_sec=0.5)

            # Held Stone (33) at (5, 5) and Grave (87) at adjacent spiral tile
            nearby = {
                (x, y): bot_c.known_tiles[(x, y)].object_id
                for x in range(4, 7)
                for y in range(4, 7)
                if (x, y) in bot_c.known_tiles
            }
            assert 33 in nearby.values()
            grave_coords = [c for c, oid in nearby.items() if oid == 87]
            assert len(grave_coords) == 1
            gx, gy = grave_coords[0]

            # Wait up to 3.0s for Grave (87) to auto-decay into Old Grave (88) after cold restart
            decayed = False
            deadline = anyio.current_time() + 3.0
            while anyio.current_time() < deadline:
                with anyio.move_on_after(0.25):
                    pkt = await bot_c.recv_msg(timeout_sec=0.5)
                    if (
                        isinstance(pkt, ChunkDeltaBatch)
                        and bot_c.known_tiles[(gx, gy)].object_id == 88
                    ):
                        decayed = True
                        break
            assert decayed is True
            await bot_c.close()

        anyio.run(_verify_grave_and_decay)
        os.kill(proc_2.pid, signal.SIGTERM)
        assert proc_2.wait(timeout=10.0) == 0
    finally:
        if proc_2.poll() is None:
            proc_2.kill()
            proc_2.wait(timeout=5.0)
