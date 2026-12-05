"""Phase 2A unit tests: TickEngine, Dual-Model Persistence, Admin loopback & WS guards."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import anyio
import h11
import msgspec
import pytest
import wsproto
import wsproto.events
from onelife_schema import (
    PROTOCOL_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    CategoryDef,
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
)
from onelife_server.bot import HeadlessBot
from onelife_server.config import ServerConfig, validate_loopback_host
from onelife_server.net.internal_admin import AdminStatusSnapshot, InternalAdminServer
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker
from onelife_server.world.chunk_grid import TileState
from onelife_server.world.tick_engine import TickEngine


def _make_test_world() -> ServerWorldBundle:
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

    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="unit",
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


def test_loopback_validation_rejects_public_bind() -> None:
    assert validate_loopback_host("127.0.0.1") == "127.0.0.1"
    assert validate_loopback_host("::1") == "::1"
    with pytest.raises(ValueError, match="loopback"):
        validate_loopback_host("0.0.0.0")  # noqa: S104
    with pytest.raises(ValueError, match="loopback"):
        ServerConfig(
            server_world_path=Path("w.msgpack"),
            db_path=Path("d.sqlite"),
            admin_host="0.0.0.0",  # noqa: S104
        )


def test_deterministic_tick_engine_move_pickup_drop(tmp_path: Path) -> None:
    db_path = tmp_path / "tick.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    persisted = worker.start()
    try:
        fake_clock = [1000.0]
        engine = TickEngine(
            world_bundle=_make_test_world(),
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: fake_clock[0],
        )
        engine.grid.set_tile(6, 0, TileState(object_id=143))  # permanent bush

        ent, _ = engine.spawn_player_session(1, "alice")
        assert ent.x == 0 and ent.y == 0

        # Cannot pick permanent object at (6, 0)
        engine.enqueue_command(1, PlayerMove(seq=1, target_x=5, target_y=0))
        engine.enqueue_command(1, TileAction(seq=2, action="pickup", x=6, y=0))
        engine.step_once()
        assert ent.x == 5 and ent.held_object_id == 0

        # Move to (2, 0), pick up Gooseberry (31), advance clock, move to (7, 7), drop it
        fake_clock[0] = 1001.0
        engine.enqueue_command(1, PlayerMove(seq=3, target_x=2, target_y=0))
        engine.enqueue_command(1, TileAction(seq=4, action="pickup", x=2, y=0))
        engine.step_once()
        fake_clock[0] = 1003.5
        engine.enqueue_command(1, PlayerMove(seq=5, target_x=5, target_y=4))
        engine.step_once()
        fake_clock[0] = 1005.0
        engine.enqueue_command(1, PlayerMove(seq=6, target_x=7, target_y=7))
        engine.enqueue_command(1, TileAction(seq=7, action="drop", x=7, y=7))
        bcast = engine.step_once()

        assert ent.x == 7 and ent.y == 7 and ent.held_object_id == 0
        assert engine.grid.get_tile(2, 0).object_id == 0
        assert engine.grid.get_tile(7, 7).object_id == 31
        assert 1 in bcast.per_session_packets
    finally:
        stats = worker.shutdown_and_flush()
        assert stats.clean_shutdown is True
        assert stats.events_written == 3  # player_birth + tile_pickup + tile_drop


def test_persistence_dual_model_coalescing_and_admission_control(tmp_path: Path) -> None:
    db_path = tmp_path / "dual.sqlite"
    worker = PersistenceWorker(
        db_path,
        append_capacity=5,
        append_high_watermark=3,
        flush_interval_sec=5.0,
    )
    worker.start()
    try:
        # 3 rapid updates to same chunk coalesce under Latest-State-Wins
        worker.enqueue_chunk_snapshot((0, 0), b"v1")
        worker.enqueue_chunk_snapshot((0, 0), b"v2")
        worker.enqueue_chunk_snapshot((0, 0), b"v3_latest")

        # Admission Control rejects at high watermark (3), never silently drops accepted events
        ev = AppendEvent(event_type="audit", ts_ms=1, payload=b"p")
        assert worker.try_enqueue_event(ev) is True
        assert worker.try_enqueue_event(ev) is True
        assert worker.try_enqueue_event(ev) is True
        assert worker.can_accept_event() is False
        assert worker.try_enqueue_event(ev) is False
    finally:
        stats = worker.shutdown_and_flush()

    assert stats.clean_shutdown is True
    assert stats.remaining_dirty_chunks == 0
    assert stats.remaining_append_events == 0
    assert stats.events_written == 3

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT payload FROM chunks WHERE cx=0 AND cy=0").fetchone()
        assert row is not None and bytes(row[0]) == b"v3_latest"
        cnt = conn.execute("SELECT COUNT(*) FROM append_events").fetchone()[0]
        assert cnt == 3
    finally:
        conn.close()


async def _http_get(
    host: str, port: int, path: str, headers: list[tuple[str, str]] | None = None
) -> tuple[int, dict[str, object]]:
    stream = await anyio.connect_tcp(host, port)
    conn = h11.Connection(h11.CLIENT)
    hdrs = [(b"host", f"{host}:{port}".encode("ascii"))]
    if headers:
        hdrs.extend((k.encode("ascii"), v.encode("ascii")) for k, v in headers)
    try:
        req = h11.Request(method=b"GET", target=path.encode("ascii"), headers=hdrs)
        await stream.send(conn.send(req) + conn.send(h11.EndOfMessage()))
        status = 0
        body = bytearray()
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
            elif isinstance(ev, h11.Data):
                body.extend(ev.data)
            elif isinstance(ev, h11.EndOfMessage):
                break
        return status, json.loads(body.decode("utf-8"))
    finally:
        await stream.aclose()


def test_internal_admin_auth_and_backpressure(tmp_path: Path) -> None:
    db_path = tmp_path / "admin.sqlite"

    async def _run() -> None:
        worker = PersistenceWorker(
            db_path,
            append_capacity=4,
            append_high_watermark=1,
            flush_interval_sec=5.0,
        )
        await anyio.to_thread.run_sync(worker.start)
        admin = InternalAdminServer(
            host="127.0.0.1",
            port=0,
            admin_token="secret-token",  # noqa: S106
            persistence=worker,
            status_provider=lambda: AdminStatusSnapshot(tick=12, connections=1),
        )
        blocker_conn: sqlite3.Connection | None = None
        try:
            async with anyio.create_task_group() as tg:
                port = int(await tg.start(admin.serve))

                st_h, body_h = await _http_get("127.0.0.1", port, "/health")
                assert st_h == 200 and body_h["tick"] == 12

                st_401, _ = await _http_get("127.0.0.1", port, "/internal/ping")
                assert st_401 == 401

                # Hold WAL write lock and seed 1 event so writer stalls in commit
                blocker_conn = sqlite3.connect(db_path)
                blocker_conn.execute("BEGIN IMMEDIATE;")
                assert worker.try_enqueue_event(AppendEvent("seed", 0, b"x")) is True
                await anyio.sleep(0.05)

                st_200, body_200 = await _http_get(
                    "127.0.0.1",
                    port,
                    "/internal/ping",
                    headers=[("X-Internal-Token", "secret-token")],
                )
                assert st_200 == 200 and body_200["ok"] is True

                # High watermark reached (1) while writer waits -> second call hits 503
                st_503, _ = await _http_get(
                    "127.0.0.1",
                    port,
                    "/internal/ping",
                    headers=[("X-Internal-Token", "secret-token")],
                )
                assert st_503 == 503

                blocker_conn.rollback()
                blocker_conn.close()
                blocker_conn = None
                tg.cancel_scope.cancel()
        finally:
            if blocker_conn is not None:
                blocker_conn.rollback()
                blocker_conn.close()
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_ws_gateway_fragment_64kib_version_and_cleanup(tmp_path: Path) -> None:
    async def _run() -> None:
        worker = PersistenceWorker(tmp_path / "ws.sqlite", flush_interval_sec=0.05)
        persisted = await anyio.to_thread.run_sync(worker.start)
        engine = TickEngine(
            world_bundle=_make_test_world(),
            persistence=worker,
            persisted_chunks=persisted,
        )
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            expected_protocol_version=PROTOCOL_VERSION,
            expected_data_version=437,
            max_connections=2,
            handshake_timeout_sec=2.0,
            max_ws_message_bytes=65536,
            outbound_queue_size=4,
            tick_engine=engine,
            persistence=worker,
        )
        try:
            async with anyio.create_task_group() as tg:
                port = int(await tg.start(gw.serve))

                # 1. Version mismatch rejected cleanly
                bot_bad = HeadlessBot("127.0.0.1", port)
                await bot_bad.connect()
                auth_bad, welcome_bad = await bot_bad.login("bob", protocol_version=999)
                assert auth_bad.ok is False and auth_bad.error_code == "version_mismatch"
                assert welcome_bad is None
                await bot_bad.close()

                # 2. Fragmented WebSocket message exceeding 64 KiB (32KiB + 32KiB + 1B) disconnected
                stream = await anyio.connect_tcp("127.0.0.1", port)
                ws = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
                await stream.send(
                    ws.send(wsproto.events.Request(host=f"127.0.0.1:{port}", target="/"))
                )
                ws.receive_data(await stream.receive(4096))
                _ = list(ws.events())
                await stream.send(
                    ws.send(wsproto.events.Message(data=b"A" * 32768, message_finished=False))
                )
                await stream.send(
                    ws.send(wsproto.events.Message(data=b"B" * 32769, message_finished=True))
                )
                closed_too_big = False
                with anyio.move_on_after(2.0):
                    while True:
                        raw = await stream.receive(4096)
                        if not raw:
                            closed_too_big = True
                            break
                        ws.receive_data(raw)
                        for ev in ws.events():
                            if isinstance(ev, wsproto.events.CloseConnection):
                                closed_too_big = ev.code == 1009  # MESSAGE_TOO_BIG
                                break
                        if closed_too_big:
                            break
                await stream.aclose()
                assert closed_too_big is True

                # 3. Normal login then disconnect thoroughly cleans session & AOI
                engine.account_store.upsert_account("alice@example.com", "alicekey")
                bot_ok = HeadlessBot("127.0.0.1", port)
                await bot_ok.connect()
                auth_ok, welcome_ok = await bot_ok.login("alice@example.com", key="alicekey")
                assert auth_ok.ok is True and welcome_ok is not None
                assert engine.entities.count() == 1
                await bot_ok.close()
                await anyio.sleep(0.05)
                assert engine.entities.count() == 0

                tg.cancel_scope.cancel()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_msgpack_decode_direct_to_struct_rejects_invalid_types() -> None:
    bad = msgspec.msgpack.encode(
        {"t": "player_move", "seq": "not_an_int", "target_x": 0, "target_y": 0}
    )
    with pytest.raises(msgspec.ValidationError):
        from onelife_schema import decode_client_msg

        decode_client_msg(bad)


def test_ws_gateway_slow_client_eviction(tmp_path: Path) -> None:
    from onelife_server.world.tick_engine import TickBroadcast

    async def _run() -> None:
        worker = PersistenceWorker(tmp_path / "slow.sqlite", flush_interval_sec=5.0)
        persisted = await anyio.to_thread.run_sync(worker.start)
        engine = TickEngine(
            world_bundle=_make_test_world(),
            persistence=worker,
            persisted_chunks=persisted,
        )
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            expected_protocol_version=PROTOCOL_VERSION,
            expected_data_version=437,
            max_connections=4,
            handshake_timeout_sec=2.0,
            max_ws_message_bytes=65536,
            outbound_queue_size=2,
            tick_engine=engine,
            persistence=worker,
        )
        try:
            async with anyio.create_task_group() as tg:
                port = int(await tg.start(gw.serve))
                engine.account_store.upsert_account("slow_bot@example.com", "slowkey")
                bot = HeadlessBot("127.0.0.1", port)
                await bot.connect()
                auth, _ = await bot.login("slow_bot@example.com", key="slowkey")
                assert auth.ok is True
                assert engine.entities.count() == 1

                # Flood outbound queue (>2) without bot reading -> slow client disconnected
                gw.dispatch_broadcast(
                    TickBroadcast(
                        per_session_packets={1: [b"1", b"2", b"3", b"4"]},
                        tick_number=1,
                    )
                )
                await anyio.sleep(0.05)
                assert engine.entities.count() == 0
                await bot.close()
                tg.cancel_scope.cancel()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)
