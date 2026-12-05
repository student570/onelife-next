"""Phase 2C-2 E2E integration: game server subprocess + WebPortalServer + HeadlessBot."""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import anyio
import h11
import msgspec
from onelife_portal.server import WebPortalServer
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    DeathSummary,
    RoleLevel,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
    SocialUpdate,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.bot import HeadlessBot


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
        source_commit="e2e-2c2",
        objects={33: stone},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    p = tmp_path / "world_2c2.msgpack"
    p.write_bytes(msgspec.msgpack.encode(bundle))
    return p


def _wait_for_health(host: str, port: int, timeout_sec: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_sec
    url = f"http://{host}:{port}/health"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=0.5) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.1)
    raise TimeoutError(f"Server did not become healthy at {url}")


async def _http_req(
    port: int,
    method: str,
    path: str,
    *,
    json_body: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict[str, object]]:
    body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    hdrs: list[tuple[bytes, bytes]] = [
        (b"host", f"127.0.0.1:{port}".encode("ascii")),
        (b"connection", b"close"),
    ]
    for k, v in (headers or {}).items():
        hdrs.append((k.encode("latin-1"), v.encode("latin-1")))
    if json_body is not None:
        hdrs.append((b"content-type", b"application/json"))
        hdrs.append((b"content-length", str(len(body)).encode("ascii")))

    conn = h11.Connection(h11.CLIENT)
    wire = conn.send(
        h11.Request(method=method.encode("ascii"), target=path.encode("ascii"), headers=hdrs)
    )
    if body:
        wire += conn.send(h11.Data(data=body))
    wire += conn.send(h11.EndOfMessage())

    stream = await anyio.connect_tcp("127.0.0.1", port)
    status = 0
    resp_hdrs: dict[str, str] = {}
    resp_body = bytearray()
    async with stream:
        await stream.send(wire)
        while True:
            ev = conn.next_event()
            if ev is h11.NEED_DATA:
                data = await stream.receive(4096)
                if not data:
                    break
                conn.receive_data(data)
                continue
            if isinstance(ev, h11.Response):
                status = ev.status_code
                resp_hdrs = {
                    k.decode("latin-1").lower(): v.decode("latin-1") for k, v in ev.headers
                }
            elif isinstance(ev, h11.Data):
                resp_body.extend(ev.data)
            elif isinstance(ev, h11.EndOfMessage):
                break
    raw_dec: object = json.loads(resp_body.decode("utf-8")) if resp_body else {}
    if isinstance(raw_dec, dict):
        from typing import cast

        out: dict[str, object] = {str(k): v for k, v in cast(dict[object, object], raw_dec).items()}
        return status, resp_hdrs, out
    return status, resp_hdrs, {}


def test_phase2c2_e2e_activate_bind_play_die_query_and_ban(tmp_path: Path) -> None:
    world_path = _write_bundle(tmp_path)
    db_path = tmp_path / "e2e_2c2.sqlite"
    tsv_path = tmp_path / "accounts.tsv"
    seed_store = AccountStore(tsv_path=tsv_path)
    seed_store.upsert_account("admin@test.local", "ADMINPASS", role=RoleLevel.ADMIN, soul_id="管理")
    seed_store.upsert_account("bob@test.local", "BOBPASS", role=RoleLevel.PLAYER, soul_id=None)

    ws_port = _free_tcp_port()
    admin_port = _free_tcp_port()
    admin_token = "e2e-internal-token"  # noqa: S105
    proc = subprocess.Popen(
        [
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
            "--admin-token",
            admin_token,
            "--tick-hz",
            "20",
            "--seconds-per-year",
            "0.15",
            "--base-hunger-interval-sec",
            "20.0",
            "--accounts-tsv",
            str(tsv_path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    try:
        _wait_for_health("127.0.0.1", admin_port)

        async def _flow() -> None:
            portal = WebPortalServer(
                host="127.0.0.1",
                port=0,
                db_path=db_path,
                admin_port=admin_port,
                admin_token=admin_token,
                activation_tokens={"act-alice": "alice@test.local"},
            )
            async with anyio.create_task_group() as tg:
                portal_port = int(await tg.start(portal.serve))

                # 1. Activate alice@test.local with soulId=爱丽丝
                s, _, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/activate",
                    json_body={"token": "act-alice", "soulId": "爱丽丝", "key": "ALICEPASS"},
                )
                assert s == 200

                # 2. Bob logs into portal and binds 鲍勃
                s, hdrs, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/portal/login",
                    json_body={"identifier": "bob@test.local", "key": "BOBPASS"},
                )
                assert s == 200
                bob_cookie = hdrs["set-cookie"].split(";", 1)[0]
                s, _, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/portal/bind-soul",
                    headers={"cookie": bob_cookie},
                    json_body={"soulId": "鲍勃"},
                )
                assert s == 200

                # 3. Both HeadlessBots connect, bond as lover, and age to old_age death
                bot_a = HeadlessBot("127.0.0.1", ws_port)
                bot_b = HeadlessBot("127.0.0.1", ws_port)
                await bot_a.connect()
                await bot_b.connect()
                auth_a, wel_a = await bot_a.login("alice@test.local", key="ALICEPASS")
                auth_b, wel_b = await bot_b.login("bob@test.local", key="BOBPASS")
                assert auth_a.ok and wel_a is not None
                assert auth_b.ok and wel_b is not None

                await bot_a.send_msg(
                    SocialCommand(
                        op="invite", target=str(wel_b.player_entity_id), bond_type="bestie"
                    )
                )
                await anyio.sleep(0.15)
                await bot_b.send_msg(SocialCommand(op="accept"))

                bonded = False
                deadline_bond = anyio.current_time() + 2.0
                while anyio.current_time() < deadline_bond and not bonded:
                    with anyio.move_on_after(0.2):
                        pkt = await bot_a.recv_msg(timeout_sec=0.5)
                        if isinstance(pkt, SocialUpdate) and len(pkt.bonds) == 1:
                            bonded = True
                assert bonded is True

                # Wait for 爱丽丝's old_age death (~7s at 0.15s/year)
                deadline_death = anyio.current_time() + 12.0
                while anyio.current_time() < deadline_death and bot_a.death_summary is None:
                    with anyio.move_on_after(0.25):
                        try:
                            await bot_a.recv_msg(timeout_sec=0.5)
                        except ConnectionError:
                            break
                assert isinstance(bot_a.death_summary, DeathSummary)
                await bot_b.close()
                await bot_a.close()

                # Wait for SQLite writer flush (0.2s interval)
                await anyio.sleep(0.45)

                # 4. Query leaderboards and history from WebPortal
                s, _, lb = await _http_req(portal_port, "GET", "/api/portal/leaderboards?limit=10")
                assert s == 200
                longevity_souls = [x["soulId"] for x in lb["longevity"]]  # type: ignore[index]
                assert "爱丽丝" in longevity_souls
                bond_souls = [x["soulId"] for x in lb["bonds"]]  # type: ignore[index]
                assert "爱丽丝" in bond_souls and "鲍勃" in bond_souls

                s, _, hist = await _http_req(
                    portal_port,
                    "GET",
                    "/api/portal/history?soulId=%E7%88%B1%E4%B8%BD%E4%B8%9D&page=1&pageSize=10",
                    headers={"cookie": bob_cookie},
                )
                assert s == 200 and hist["total"] >= 1  # type: ignore[operator]

                # 5. Admin logs in and bans 爱丽丝 -> subsequent bot login rejected
                s, hdrs, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/admin/login",
                    json_body={"identifier": "admin@test.local", "key": "ADMINPASS"},
                )
                assert s == 200
                admin_cookie = hdrs["set-cookie"].split(";", 1)[0]
                s, _, _ = await _http_req(
                    portal_port,
                    "POST",
                    "/api/accounts/status",
                    headers={"cookie": admin_cookie},
                    json_body={"identifier": "爱丽丝", "status": "banned"},
                )
                assert s == 200

                bot_banned = HeadlessBot("127.0.0.1", ws_port)
                await bot_banned.connect()
                ban_auth, _ = await bot_banned.login("alice@test.local", key="ALICEPASS")
                assert ban_auth.ok is False and ban_auth.error_code == "auth_failed"
                await bot_banned.close()

                tg.cancel_scope.cancel()

        anyio.run(_flow)

        os.kill(proc.pid, signal.SIGTERM)
        assert proc.wait(timeout=10.0) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
