"""Regression tests for Issues 3 and 6 (ro conn reuse, chunk throttling, chat commands)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    AdminResponse,
    ChatEvent,
    ChunkDeltaBatch,
    DeathSummary,
    EntityDeltaBatch,
    RoleLevel,
    SayChat,
    ServerWorldBundle,
    SocialUpdate,
    decode_server_msg,
)
from onelife_server.config import ServerConfig
from onelife_server.core.movement import is_tile_blocked
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops import GridTileView
from onelife_server.world.broadcaster import MAX_NEW_CHUNKS_PER_TICK, build_tick_broadcast
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import EntityTable
from onelife_server.world.tick_engine import TickEngine

from packages.server.tests.test_six_issues_fixes_helpers import (
    make_obj as _obj,
)


def test_issue3_ro_conn_reuse_chunk_throttling_and_speed_mult(tmp_path: Path) -> None:
    cfg = ServerConfig(server_world_path=tmp_path / "w.msgpack", db_path=tmp_path / "w.sqlite")
    assert cfg.outbound_queue_size == 256

    # 1. Persistent RO connection reused across load_chunk_on_demand calls & cleanly closed
    db = tmp_path / "ro_test.sqlite"
    worker = PersistenceWorker(db, flush_interval_sec=0.05)
    worker.start()
    try:
        g = ChunkGrid()
        g.set_tile(1, 1, TileState(object_id=10))
        worker.enqueue_chunk_snapshot((0, 0), g.encode_chunk((0, 0)))
        worker.shutdown_and_flush()
    except Exception:
        worker.shutdown_and_flush()
        raise

    worker2 = PersistenceWorker(db, flush_interval_sec=0.5, eager_load_chunks=False)
    worker2.start()
    try:
        raw1 = worker2.load_chunk_on_demand((0, 0))
        conn1 = worker2._ro_conn  # pyright: ignore[reportPrivateUsage]
        raw2 = worker2.load_chunk_on_demand((0, 0))
        conn2 = worker2._ro_conn  # pyright: ignore[reportPrivateUsage]
        assert raw1 is not None and raw2 == raw1
        assert conn1 is not None and conn1 is conn2
    finally:
        stats = worker2.shutdown_and_flush()
    assert stats.clean_shutdown is True
    assert worker2._ro_conn is None  # pyright: ignore[reportPrivateUsage]

    # 2. Broadcaster throttles newly_entered chunks to MAX_NEW_CHUNKS_PER_TICK (2) sorted by dist
    grid = ChunkGrid()
    for cy in range(-1, 2):
        for cx in range(-1, 2):
            grid.ensure_chunk((cx, cy), mark_dirty=False)
    ents = EntityTable()
    p = ents.spawn_player(1, "runner", x=5, y=5)
    p.aoi_chunks = set()  # simulate 9 unreceived AOI chunks
    out1 = build_tick_broadcast(
        tick_number=1,
        grid=grid,
        entities=ents,
        entity_dirty=True,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
    )
    batches1 = [
        m
        for raw in out1.per_session_packets.get(1, ())
        if isinstance((m := decode_server_msg(raw)), ChunkDeltaBatch)
    ]
    assert len(batches1) == MAX_NEW_CHUNKS_PER_TICK == 2
    assert batches1[0].chunk_x == 0 and batches1[0].chunk_y == 0
    assert len(p.aoi_chunks) == 2

    # Subsequent ticks drain the remaining 7 chunks cleanly
    total_received = len(batches1)
    for tick in range(2, 7):
        out_n = build_tick_broadcast(
            tick_number=tick,
            grid=grid,
            entities=ents,
            entity_dirty=False,
            removed_ids=(),
            changed_tiles_by_chunk={},
            per_session={},
        )
        total_received += sum(
            1
            for raw in out_n.per_session_packets.get(1, ())
            if isinstance(decode_server_msg(raw), ChunkDeltaBatch)
        )
    assert total_received == 9
    assert len(p.aoi_chunks) == 9

    # 3. EntityDelta carries effective speed_mult (e.g., floor boost + elder age)
    road_floor = _obj(500, "Stone Road", floor=True, speed_mult=1.5)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="issue3-speed",
        objects={19: _obj(19, "Person"), 500: road_floor, 87: _obj(87, "Grave", death_marker=True)},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    w3 = PersistenceWorker(tmp_path / "speed.sqlite", flush_interval_sec=5.0)
    p3 = w3.start()
    try:
        eng = TickEngine(
            world_bundle=bundle, persistence=w3, persisted_chunks=p3, clock_fn=lambda: 100.0
        )
        pl, _ = eng.spawn_player_session(1, "speedster")
        pl.age = 20.0
        eng.grid.set_tile(pl.x, pl.y, TileState(object_id=0, floor_id=500))
        b = eng.step_once()
        ent_pkts = [
            m
            for raw in b.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), EntityDeltaBatch)
        ]
        assert any(
            abs(d.speed_mult - 1.5) < 1e-3
            for pkt in ent_pkts
            for d in pkt.entities
            if d.entity_id == pl.entity_id
        )
    finally:
        w3.shutdown_and_flush()


def test_issue6_chat_commands_die_help_unknown_aliases_and_social_echo(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Person"),
        87: _obj(87, "Grave", death_marker=True),
        88: _obj(88, "Sign", writable=True),
        31: _obj(31, "Berry", food_value=4),
    }
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="issue6-test",
        objects=objs,
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    db = tmp_path / "issue6.sqlite"
    worker = PersistenceWorker(db, flush_interval_sec=0.05)
    persisted = worker.start()
    clk = [200.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "alice", role=RoleLevel.PLAYER, soul_id="SOUL_A")
        p2, _ = eng.spawn_player_session(2, "bob", role=RoleLevel.ADMIN, soul_id="SOUL_B")
        p1.age = 20.0
        p2.age = 20.0
        p1.x, p1.y = 0, 0
        p2.x, p2.y = 1, 0

        # 1. Multi-space I AM naming
        eng.enqueue_command(1, SayChat(text="I   AM   ALICE"))
        eng.enqueue_command(2, SayChat(text="I   AM   BOB"))
        eng.step_once()
        assert p1.character_name == "ALICE"
        assert p2.character_name == "BOB"

        # 2. Normal player /help vs Admin /help + unknown slash command (no permission denied)
        eng.enqueue_command(1, SayChat(text="/help"))
        eng.enqueue_command(2, SayChat(text="/help"))
        eng.enqueue_command(1, SayChat(text="/foobar"))
        b_help = eng.step_once()
        p1_msgs = [decode_server_msg(r) for r in b_help.per_session_packets.get(1, ())]
        p2_msgs = [decode_server_msg(r) for r in b_help.per_session_packets.get(2, ())]
        assert any(isinstance(m, ChatEvent) and "/die" in m.text for m in p1_msgs)
        assert not any(isinstance(m, AdminResponse) for m in p1_msgs)
        assert any(isinstance(m, ChatEvent) and "未知命令: /foobar" in m.text for m in p1_msgs)
        assert any(isinstance(m, ChatEvent) and "/give" in m.text for m in p2_msgs)

        # 3. Missing-arg /write, /lead, /exile, bare CURSE, CURSE <name>, /follow, /give
        eng.enqueue_command(1, SayChat(text="/write"))
        eng.enqueue_command(1, SayChat(text="/lead"))
        eng.enqueue_command(1, SayChat(text="/exile"))
        eng.enqueue_command(1, SayChat(text="CURSE"))
        eng.enqueue_command(1, SayChat(text="/follow BOB"))
        eng.enqueue_command(1, SayChat(text="CURSE BOB"))
        eng.enqueue_command(2, SayChat(text="/give 31"))
        b_cmds = eng.step_once()
        p1_cmd_texts = [
            m.text
            for r in b_cmds.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(r)), ChatEvent) and m.is_system
        ]
        assert any("用法: /write" in t for t in p1_cmd_texts)
        assert any("用法: /lead" in t for t in p1_cmd_texts)
        assert any("用法: /exile" in t for t in p1_cmd_texts)
        assert any("用法: CURSE" in t for t in p1_cmd_texts)
        assert p1.leader_entity_id == p2.entity_id
        assert p2.curse_score == 1
        assert eng.grid.get_tile(p2.x + 1, p2.y).object_id == 31

        # 4. /rel, /accept, /unrel emit both SocialUpdate AND ChatEvent(is_system=True)
        eng.enqueue_command(1, SayChat(text="/invite bro BOB"))
        eng.step_once()
        eng.enqueue_command(2, SayChat(text="/accept"))
        b_acc = eng.step_once()
        p2_acc = [decode_server_msg(r) for r in b_acc.per_session_packets.get(2, ())]
        assert any(isinstance(m, SocialUpdate) for m in p2_acc)
        assert any(isinstance(m, ChatEvent) and m.is_system and "结缘" in m.text for m in p2_acc)

        eng.enqueue_command(1, SayChat(text="/rel"))
        b_rel = eng.step_once()
        p1_rel = [decode_server_msg(r) for r in b_rel.per_session_packets.get(1, ())]
        assert any(isinstance(m, SocialUpdate) for m in p1_rel)
        assert any(isinstance(m, ChatEvent) and m.is_system and "BOB" in m.text for m in p1_rel)

        eng.enqueue_command(1, SayChat(text="/unrel BOB"))
        b_unrel = eng.step_once()
        p1_unrel = [decode_server_msg(r) for r in b_unrel.per_session_packets.get(1, ())]
        assert any(isinstance(m, SocialUpdate) for m in p1_unrel)
        assert any(isinstance(m, ChatEvent) and m.is_system and "解除" in m.text for m in p1_unrel)

        # 5. /die triggers suicide settlement (grave, drop, DeathSummary, disconnect)
        p1.held_object_id = 31
        eng.enqueue_command(1, SayChat(text="/die"))
        b_die = eng.step_once()
        assert 1 in b_die.disconnect_session_ids
        assert eng.entities.get_by_session(1) is None
        p1_die = [decode_server_msg(r) for r in b_die.per_session_packets.get(1, ())]
        summaries = [m for m in p1_die if isinstance(m, DeathSummary)]
        assert len(summaries) == 1
        assert summaries[0].death_reason == "suicide"
        # Grave placed near (0, 0) and held berry dropped
        nearby_oids = {
            eng.grid.get_tile(x, y).object_id for x in range(-2, 3) for y in range(-2, 3)
        }
        assert 87 in nearby_oids
        assert 31 in nearby_oids
        assert not is_tile_blocked(p2.x, p2.y, GridTileView(eng.grid), bundle.objects)
    finally:
        worker.shutdown_and_flush()

    # Verify life_history recorded suicide event in SQLite
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT event_type FROM append_events WHERE event_type = 'life_history'"
        ).fetchall()
        assert len(rows) >= 1
    finally:
        conn.close()
