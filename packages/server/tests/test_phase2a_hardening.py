"""Phase 2A.6 Hardening tests: WS isolation, auth deadline, WriterHealth & Runtime."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import anyio
import msgspec
import pytest
import wsproto
import wsproto.events
from onelife_schema import (
    PROTOCOL_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    AuthLogin,
    CategoryDef,
    ServerObjectDef,
    ServerWorldBundle,
)
from onelife_server.bot import HeadlessBot
from onelife_server.config import ServerConfig
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker, WriterHealth
from onelife_server.runtime import ServerRuntime
from onelife_server.world.tick_engine import TickEngine


def _make_world_bundle() -> ServerWorldBundle:
    obj31 = ServerObjectDef(
        id=31,
        raw_description="Wild Gooseberry",
        base_name="Wild Gooseberry",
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
        food_value=1,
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
        source_commit="hardening-test",
        objects={31: obj31},
        categories={1: CategoryDef(1, False, False, (31,), (0.0,))},
        transitions=(),
        ground_heat={},
    )


def test_ws_gateway_malformed_bytes_isolated_from_server(tmp_path: Path) -> None:
    """Malformed HTTP bytes and invalid unmasked WS frames must not crash WSGateway."""

    async def _run() -> None:
        worker = PersistenceWorker(tmp_path / "iso.sqlite", flush_interval_sec=0.05)
        persisted = await anyio.to_thread.run_sync(worker.start)
        engine = TickEngine(
            world_bundle=_make_world_bundle(),
            persistence=worker,
            persisted_chunks=persisted,
        )
        engine.account_store.upsert_account("healthy_bot@example.com", "botkey")
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            expected_protocol_version=PROTOCOL_VERSION,
            expected_data_version=437,
            max_connections=4,
            handshake_timeout_sec=1.0,
            max_ws_message_bytes=65536,
            outbound_queue_size=16,
            tick_engine=engine,
            persistence=worker,
        )
        try:
            async with anyio.create_task_group() as tg:
                port = int(await tg.start(gw.serve))

                # 1. Raw HTTP garbage bytes -> triggers RemoteProtocolError in upgrade
                s_http = await anyio.connect_tcp("127.0.0.1", port)
                await s_http.send(b"NOT_HTTP_GARBAGE\x00\xff\r\n\r\n")
                with anyio.move_on_after(1.0):
                    try:
                        while await s_http.receive(1024):
                            pass
                    except (anyio.EndOfStream, anyio.ClosedResourceError, OSError):
                        pass
                await s_http.aclose()

                # 2. Valid WS upgrade followed by unmasked binary frame (RFC 6455 violation)
                s_ws = await anyio.connect_tcp("127.0.0.1", port)
                ws = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
                await s_ws.send(
                    ws.send(wsproto.events.Request(host=f"127.0.0.1:{port}", target="/"))
                )
                ws.receive_data(await s_ws.receive(4096))
                _ = list(ws.events())
                await s_ws.send(b"\x82\x02hi")  # unmasked client frame -> RemoteProtocolError
                with anyio.move_on_after(1.0):
                    try:
                        while await s_ws.receive(1024):
                            pass
                    except (anyio.EndOfStream, anyio.ClosedResourceError, OSError):
                        pass
                await s_ws.aclose()

                # 3. Server remains healthy and accepts normal HeadlessBot
                bot = HeadlessBot("127.0.0.1", port)
                await bot.connect()
                auth, welcome = await bot.login("healthy_bot@example.com", key="botkey")
                assert auth.ok is True and welcome is not None
                assert engine.entities.count() == 1
                await bot.close()
                await anyio.sleep(0.05)
                assert engine.entities.count() == 0

                tg.cancel_scope.cancel()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_ws_gateway_unauthenticated_absolute_deadline_not_renewed_by_pings(
    tmp_path: Path,
) -> None:
    """Sending WS Pings or 1-byte fragments must NOT renew unauthenticated handshake deadline."""

    async def _run() -> None:
        worker = PersistenceWorker(tmp_path / "deadline.sqlite", flush_interval_sec=0.05)
        persisted = await anyio.to_thread.run_sync(worker.start)
        engine = TickEngine(
            world_bundle=_make_world_bundle(),
            persistence=worker,
            persisted_chunks=persisted,
        )
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            expected_protocol_version=PROTOCOL_VERSION,
            expected_data_version=437,
            max_connections=4,
            handshake_timeout_sec=0.3,
            max_ws_message_bytes=65536,
            outbound_queue_size=16,
            tick_engine=engine,
            persistence=worker,
        )
        try:
            async with anyio.create_task_group() as tg:
                port = int(await tg.start(gw.serve))

                stream = await anyio.connect_tcp("127.0.0.1", port)
                ws = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
                await stream.send(
                    ws.send(wsproto.events.Request(host=f"127.0.0.1:{port}", target="/"))
                )
                ws.receive_data(await stream.receive(4096))
                _ = list(ws.events())

                t0 = time.monotonic()
                disconnected = False
                # Send 1-byte fragment + periodic Ping frames; must still expire at ~0.3s
                await stream.send(
                    ws.send(wsproto.events.Message(data=b"\x81", message_finished=False))
                )
                while time.monotonic() - t0 < 1.2:
                    try:
                        await stream.send(ws.send(wsproto.events.Ping(payload=b"keepalive")))
                        with anyio.move_on_after(0.06):
                            raw = await stream.receive(4096)
                            if not raw:
                                disconnected = True
                                break
                            ws.receive_data(raw)
                            for ev in ws.events():
                                if isinstance(ev, wsproto.events.CloseConnection):
                                    disconnected = True
                                    break
                        if disconnected:
                            break
                    except (
                        anyio.EndOfStream,
                        anyio.ClosedResourceError,
                        anyio.BrokenResourceError,
                        OSError,
                    ):
                        disconnected = True
                        break
                    await anyio.sleep(0.05)

                elapsed = time.monotonic() - t0
                await stream.aclose()
                assert disconnected is True
                assert elapsed < 0.8, f"Auth deadline was renewed; took {elapsed:.2f}s"

                tg.cancel_scope.cancel()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_ws_gateway_duplicate_auth_login_rejected(tmp_path: Path) -> None:
    """Authenticated session sending a second AuthLogin must be disconnected."""

    async def _run() -> None:
        worker = PersistenceWorker(tmp_path / "dup_auth.sqlite", flush_interval_sec=0.05)
        persisted = await anyio.to_thread.run_sync(worker.start)
        engine = TickEngine(
            world_bundle=_make_world_bundle(),
            persistence=worker,
            persisted_chunks=persisted,
        )
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            expected_protocol_version=PROTOCOL_VERSION,
            expected_data_version=437,
            max_connections=4,
            handshake_timeout_sec=1.0,
            max_ws_message_bytes=65536,
            outbound_queue_size=16,
            tick_engine=engine,
            persistence=worker,
        )
        try:
            async with anyio.create_task_group() as tg:
                port = int(await tg.start(gw.serve))
                engine.account_store.upsert_account("alice@example.com", "alicekey")
                bot = HeadlessBot("127.0.0.1", port)
                await bot.connect()
                auth, _ = await bot.login("alice@example.com", key="alicekey")
                assert auth.ok is True
                assert engine.entities.count() == 1

                # Send duplicate AuthLogin
                await bot.send_msg(
                    AuthLogin(
                        protocol_version=PROTOCOL_VERSION,
                        data_version=437,
                        identifier="alice@example.com",
                        key="alicekey",
                    )
                )
                closed = False
                with anyio.move_on_after(1.0):
                    while True:
                        try:
                            _ = await bot.recv_msg(timeout_sec=0.5)
                        except ConnectionError as exc:
                            assert "1008" in str(exc) or "already_authenticated" in str(exc)
                            closed = True
                            break
                assert closed is True
                await anyio.sleep(0.05)
                assert engine.entities.count() == 0
                await bot.close()
                tg.cancel_scope.cancel()
        finally:
            await anyio.to_thread.run_sync(worker.shutdown_and_flush)

    anyio.run(_run)


def test_persistence_worker_failure_propagates_and_rejects_writes(tmp_path: Path) -> None:
    """Fatal writer errors must transition to FAILED, reject all writes, and raise on shutdown."""
    db_path = tmp_path / "fail.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.02)
    worker.start()

    # Force a genuine SQLite runtime failure by dropping the chunks table externally
    sabotage = sqlite3.connect(db_path)
    sabotage.execute("DROP TABLE chunks;")
    sabotage.commit()
    sabotage.close()

    worker.enqueue_chunk_snapshot((0, 0), b"trigger_error")

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and worker.health != WriterHealth.FAILED:
        time.sleep(0.02)

    assert worker.health == WriterHealth.FAILED
    assert worker.fatal_error is not None
    assert worker.can_accept_event() is False
    assert worker.try_enqueue_event(AppendEvent("ev", 1, b"x")) is False

    with pytest.raises(RuntimeError, match="FAILED"):
        worker.enqueue_chunk_snapshot((1, 1), b"rejected")

    with pytest.raises(RuntimeError, match="FAILED"):
        worker.enqueue_accepted_event(AppendEvent("ev", 1, b"x"))

    with pytest.raises(RuntimeError, match="PersistenceWorker failed"):
        worker.shutdown_and_flush()


def test_runtime_init_failure_shuts_down_writer_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If WSGateway init fails after PersistenceWorker.start(), writer thread must be stopped."""
    world_path = tmp_path / "world.msgpack"
    world_path.write_bytes(msgspec.msgpack.encode(_make_world_bundle()))
    cfg = ServerConfig(
        server_world_path=world_path,
        db_path=tmp_path / "rt_fail.sqlite",
        ws_port=0,
        admin_port=0,
    )
    runtime = ServerRuntime(cfg)

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("ws_init_boom")

    monkeypatch.setattr(WSGateway, "__init__", _boom)

    with pytest.raises(RuntimeError, match="ws_init_boom"):
        anyio.run(lambda: runtime.run(install_signal_handlers=False))

    assert runtime.persistence.health == WriterHealth.STOPPED
    assert runtime.persistence.is_alive is False


def test_persistence_worker_shutdown_busy_checkpoint_raises(tmp_path: Path) -> None:
    """An external active read transaction blocking WAL TRUNCATE must set busy!=0 and fail."""
    db_path = tmp_path / "busy_ckpt.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=0.05)
    worker.start()

    # Commit one batch so WAL exists, then hold a read snapshot on an external connection
    worker.enqueue_chunk_snapshot((0, 0), b"v1")
    time.sleep(0.1)

    reader = sqlite3.connect(db_path)
    reader.execute("BEGIN;")
    reader.execute("SELECT COUNT(*) FROM chunks;").fetchone()

    # Write another batch after reader's snapshot so TRUNCATE cannot reset/truncate WAL
    worker.enqueue_chunk_snapshot((1, 0), b"v2")
    try:
        with pytest.raises(RuntimeError, match=r"WAL truncate checkpoint incomplete|FAILED"):
            worker.shutdown_and_flush(timeout_sec=8.0)
        assert worker.get_stats().clean_shutdown is False
        assert worker.health == WriterHealth.FAILED
    finally:
        reader.rollback()
        reader.close()
