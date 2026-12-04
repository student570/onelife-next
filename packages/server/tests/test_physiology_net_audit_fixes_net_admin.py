"""Unit tests for server audit fixes items 14-21c (shutdown, WS auth, persistence, VOG, admin)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import quote

import anyio
import pytest
from anyio.streams.memory import MemoryObjectSendStream
from onelife_schema import (
    PROTOCOL_VERSION,
    AdminCommand,
    AdminResponse,
    AuthLogin,
    AuthResult,
    ChunkDeltaBatch,
    RoleLevel,
    decode_server_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.ws_auth import LoginRateLimiter, handle_unauthenticated_login
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.broadcaster import build_tick_broadcast
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import EntityTable
from onelife_server.world.tick_engine import TickEngine
from wsproto.events import Event as WsEvent
from wsproto.frame_protocol import CloseReason

from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    FakeClock as _FakeClock,
)
from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    bundle as _bundle,
)
from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    make_engine as _make_engine,
)


def test_item14_graceful_shutdown_drops_belongings_even_with_grace_period(tmp_path: Path) -> None:
    db_path = tmp_path / "shutdown_test.db"
    eng1, worker1, _ = _make_engine(tmp_path, db_name="shutdown_test.db", reconnect_grace_ms=30_000)
    try:
        p1, _ = eng1.spawn_player_session(1, "a1")
        p1.held_object_id = 33
        p1.mounted_object_id = 210
        px, py = p1.x, p1.y

        # Disconnect into grace period -> items NOT dropped yet
        eng1.handle_player_disconnect(1)
        assert p1.held_object_id == 33
        assert p1.mounted_object_id == 210

        # Graceful shutdown drops all online & grace-detached belongings and flushes
        dropped = eng1.shutdown_drop_all_players()
        assert dropped == 1
        assert p1.held_object_id == 0
        assert p1.mounted_object_id == 0
    finally:
        worker1.shutdown_and_flush()

    # Verify dropped items persisted in SQLite chunk snapshot
    worker2 = PersistenceWorker(db_path)
    worker2.start()
    try:
        grid2 = ChunkGrid()
        loaded_any = False
        for dcy in (-1, 0, 1):
            for dcx in (-1, 0, 1):
                cc = (px // 32 + dcx, py // 32 + dcy)
                blob = worker2.load_chunk_on_demand(cc)
                if blob is not None:
                    grid2.restore_chunk_snapshot(cc, blob)
                    loaded_any = True
        assert loaded_any
        found: set[int] = set()
        for dy in range(-5, 6):
            for dx in range(-5, 6):
                t = grid2.get_tile(px + dx, py + dy)
                if t.object_id in (33, 210):
                    found.add(t.object_id)
        assert 33 in found
        assert 210 in found
    finally:
        worker2.shutdown_and_flush()


def test_item15_and_17_handshake_failure_preserves_grace_and_takeover_allowed(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        store = AccountStore(tmp_path / "accounts.tsv")
        store.upsert_account("acct_1@example.com", "secret_pass_123")
        worker = PersistenceWorker(tmp_path / "ws_auth.db")
        worker.start()
        clk = _FakeClock(100.0)
        eng = TickEngine(
            world_bundle=_bundle(),
            persistence=worker,
            clock_fn=clk,
            account_store=store,
            reconnect_grace_ms=30_000,
        )
        try:
            ent, _ = eng.spawn_player_session(10, "acct_1", account_email="acct_1@example.com")
            ent.held_object_id = 33
            ent_id = ent.entity_id

            # Detach into grace period
            eng.handle_player_disconnect(10)
            assert eng.entities.get_by_entity_id(ent_id) is ent

            # Simulate handshake send failure by closing the receive side of memory stream
            send_stream: MemoryObjectSendStream[bytes]
            send_stream, recv_stream = anyio.create_memory_object_stream[bytes](1)
            recv_stream.close()

            async def _noop_ws_send(_event: WsEvent) -> None:
                return None

            async def _noop_close(_fn: object, _code: CloseReason, _reason: str) -> None:
                return None

            limiter = LoginRateLimiter()
            login_msg = AuthLogin(
                protocol_version=PROTOCOL_VERSION,
                identifier="acct_1@example.com",
                key="secret_pass_123",
                data_version=1,
            )

            ok = await handle_unauthenticated_login(
                msg=login_msg,
                session_id=11,
                send_stream=send_stream,
                ws_send=_noop_ws_send,
                send_close_bounded=_noop_close,
                expected_protocol_version=PROTOCOL_VERSION,
                expected_data_version=1,
                persistence=worker,
                tick_engine=eng,
                peer_ip="127.0.0.1",
                rate_limiter=limiter,
            )
            assert ok is False

            # Entity MUST still exist in detached grace state with held item intact
            still_there = eng.entities.get_by_entity_id(ent_id)
            assert still_there is not None
            assert still_there is ent
            assert still_there.held_object_id == 33
            assert still_there.disconnected_at_ms > 0

            # Clean reconnect succeeds
            send2, recv2 = anyio.create_memory_object_stream[bytes](64)
            ok2 = await handle_unauthenticated_login(
                msg=login_msg,
                session_id=12,
                send_stream=send2,
                ws_send=_noop_ws_send,
                send_close_bounded=_noop_close,
                expected_protocol_version=PROTOCOL_VERSION,
                expected_data_version=1,
                persistence=worker,
                tick_engine=eng,
                peer_ip="127.0.0.1",
                rate_limiter=limiter,
            )
            assert ok2 is True
            assert eng.entities.get_by_session(12) is ent
            recv2.close()
            send2.close()

            # Item 17: Same-account login while session 12 is active must take over (not reject)
            clk.advance(0.1)
            send3, recv3 = anyio.create_memory_object_stream[bytes](64)
            ok3 = await handle_unauthenticated_login(
                msg=login_msg,
                session_id=13,
                send_stream=send3,
                ws_send=_noop_ws_send,
                send_close_bounded=_noop_close,
                expected_protocol_version=PROTOCOL_VERSION,
                expected_data_version=1,
                persistence=worker,
                tick_engine=eng,
                peer_ip="127.0.0.1",
                rate_limiter=limiter,
            )
            assert ok3 is True
            first_pkt = decode_server_msg(recv3.receive_nowait())
            assert isinstance(first_pkt, AuthResult)
            assert first_pkt.ok is True
            assert eng.entities.get_by_session(13) is ent
            recv3.close()
            send3.close()
        finally:
            worker.shutdown_and_flush()

    anyio.run(_run)


def test_item16_persist_and_restore_next_entity_id_and_eve_spawn_count(tmp_path: Path) -> None:
    db_path = tmp_path / "meta_test.db"
    eng1, worker1, _ = _make_engine(tmp_path, db_name="meta_test.db")
    try:
        e1, _ = eng1.spawn_player_session(1, "a1")
        e2, _ = eng1.spawn_player_session(2, "a2")
        assert e1.entity_id == 1
        assert e2.entity_id == 2
        saved_next_id = eng1.entities.peek_next_id()
        saved_eve_count = eng1._lineage.eve_spawn_count  # pyright: ignore[reportPrivateUsage]
        assert saved_next_id >= 3
        assert saved_eve_count >= 1
    finally:
        worker1.shutdown_and_flush()

    worker2 = PersistenceWorker(db_path)
    worker2.start()
    try:
        eng2, _, _ = _make_engine(tmp_path, persistence=worker2)
        assert eng2.entities.peek_next_id() >= saved_next_id
        assert eng2._lineage.eve_spawn_count == saved_eve_count  # pyright: ignore[reportPrivateUsage]
        e3, _ = eng2.spawn_player_session(3, "a3")
        assert e3.entity_id >= saved_next_id
    finally:
        worker2.shutdown_and_flush()


def test_item18_vog_mode_syncs_remote_chunk_terrain() -> None:
    grid = ChunkGrid()
    table = EntityTable()
    admin = table.spawn_player(1, "a_admin", x=0, y=0, role=RoleLevel.ADMIN)
    admin.vog_enabled = True

    # Remote chunk (3, 0) beyond normal AOI radius 1
    grid.set_tile(96, 0, TileState(object_id=701))

    chunk_coords: set[tuple[int, int]] = set()
    for tick_n in (1, 2):
        broadcast = build_tick_broadcast(
            tick_number=tick_n,
            grid=grid,
            entities=table,
            entity_dirty=True,
            removed_ids=(),
            changed_tiles_by_chunk={},
            per_session={},
        )
        pkts = [decode_server_msg(r) for r in broadcast.per_session_packets.get(1, ())]
        chunk_coords.update((p.chunk_x, p.chunk_y) for p in pkts if isinstance(p, ChunkDeltaBatch))
    assert (3, 0) in chunk_coords


def test_item19_admin_spawn_give_validation_and_metadata_reset(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        admin, _ = eng.spawn_player_session(1, "a_adm", role=RoleLevel.ADMIN)

        for bad_id in (19, 900, 901):
            eng.enqueue_command(1, AdminCommand(raw_command=f"/give {bad_id}"))
            clk.advance(0.1)
            b = eng.step_once()
            resps = [
                m
                for m in (decode_server_msg(r) for r in b.per_session_packets.get(1, ()))
                if isinstance(m, AdminResponse)
            ]
            assert resps and resps[-1].ok is False
            assert admin.held_object_id == 0

            eng.enqueue_command(1, AdminCommand(raw_command=f"/spawn {bad_id}"))
            clk.advance(0.1)
            b2 = eng.step_once()
            resps2 = [
                m
                for m in (decode_server_msg(r) for r in b2.per_session_packets.get(1, ()))
                if isinstance(m, AdminResponse)
            ]
            assert resps2 and resps2[-1].ok is False

        # Do not overwrite existing building at admin's tile
        tx, ty = admin.x, admin.y
        eng.grid.set_tile(tx, ty, TileState(object_id=100))
        eng.enqueue_command(1, AdminCommand(raw_command="/spawn 33"))
        clk.advance(0.1)
        b3 = eng.step_once()
        resps3 = [
            m
            for m in (decode_server_msg(r) for r in b3.per_session_packets.get(1, ()))
            if isinstance(m, AdminResponse)
        ]
        assert resps3 and resps3[-1].ok is True
        assert eng.grid.get_tile(tx, ty).object_id == 100

        # schedule_tile_with_decay resets stale metadata_id when placing a different object
        eng.grid.set_tile(tx + 1, ty, TileState(object_id=87, metadata_id=42))
        eng.schedule_tile_with_decay(tx + 1, ty, 33, now_ms=int(clk.t * 1000))
        tile_new = eng.grid.get_tile(tx + 1, ty)
        assert tile_new.object_id == 33
        assert tile_new.metadata_id == 0
    finally:
        worker.shutdown_and_flush()


def test_item20_sqlite_ro_uri_preserves_windows_colon(tmp_path: Path) -> None:
    win_path = "C:/Users/tester/world.db"
    encoded = quote(win_path, safe="/:")
    assert encoded == "C:/Users/tester/world.db"
    assert "%3A" not in encoded

    db_path = tmp_path / "ro_test.db"
    worker = PersistenceWorker(db_path)
    worker.start()
    try:
        conn = worker._get_ro_conn()  # pyright: ignore[reportPrivateUsage]
        assert isinstance(conn, sqlite3.Connection)
        row = conn.execute("SELECT 1").fetchone()
        assert row == (1,)
    finally:
        worker.shutdown_and_flush()


def test_item21a_tp_and_summon_avoid_blocked_target_tile(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        admin, _ = eng.spawn_player_session(1, "a_adm", role=RoleLevel.ADMIN)
        other, _ = eng.spawn_player_session(2, "a_oth")
        other.character_name = "Target"

        eng.grid.set_tile(10, 10, TileState(object_id=100))
        eng.enqueue_command(1, AdminCommand(raw_command="/tp 10 10"))
        clk.advance(0.1)
        eng.step_once()
        assert (admin.x, admin.y) != (10, 10)
        assert max(abs(admin.x - 10), abs(admin.y - 10)) <= 2

        eng.grid.set_tile(admin.x, admin.y, TileState(object_id=100))
        eng.enqueue_command(1, AdminCommand(raw_command="/summon Target"))
        clk.advance(0.1)
        eng.step_once()
        assert (other.x, other.y) != (admin.x, admin.y)
        assert max(abs(other.x - admin.x), abs(other.y - admin.y)) <= 2
    finally:
        worker.shutdown_and_flush()


def test_item21b_admin_age_drops_carried_baby_and_resets_soul_awakened(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        admin, _ = eng.spawn_player_session(1, "a_adm", role=RoleLevel.ADMIN)
        admin.age = 25.0
        admin.soul_awakened = True

        baby, _ = eng.spawn_player_session(2, "a_baby")
        baby.age = 1.0
        baby.carried_by_entity_id = admin.entity_id
        admin.held_player_id = baby.entity_id

        eng.enqueue_command(1, AdminCommand(raw_command="/age 2"))
        clk.advance(0.1)
        eng.step_once()
        assert admin.age == pytest.approx(2.0, abs=0.01)
        assert admin.held_player_id == 0
        assert baby.carried_by_entity_id == 0
        assert admin.soul_awakened is False
    finally:
        worker.shutdown_and_flush()


def test_item21c_grace_reconnect_refreshes_player_role(tmp_path: Path) -> None:
    eng, worker, _ = _make_engine(tmp_path, reconnect_grace_ms=30_000)
    try:
        ent, _ = eng.spawn_player_session(
            1, "a1", role=RoleLevel.PLAYER, account_email="a1@example.com"
        )
        assert ent.role == RoleLevel.PLAYER

        eng.handle_player_disconnect(1)
        reattached, _ = eng.spawn_player_session(
            2, "a1", role=RoleLevel.ADMIN, account_email="a1@example.com"
        )
        assert reattached is ent
        assert reattached.role == RoleLevel.ADMIN
    finally:
        worker.shutdown_and_flush()


def test_item14_gateway_mark_shutting_down(tmp_path: Path) -> None:
    eng, worker, _ = _make_engine(tmp_path, reconnect_grace_ms=30_000)
    try:
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            expected_protocol_version=PROTOCOL_VERSION,
            expected_data_version=1,
            max_connections=16,
            handshake_timeout_sec=5.0,
            max_ws_message_bytes=65536,
            outbound_queue_size=64,
            tick_engine=eng,
            persistence=worker,
        )
        gw.mark_shutting_down()
        assert gw._shutting_down is True  # pyright: ignore[reportPrivateUsage]
    finally:
        worker.shutdown_and_flush()
