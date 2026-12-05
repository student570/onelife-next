"""Regression tests for OHOL audit fixes: animal AI, cross-end stats, entity delta, and CR batch."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    SayChat,
    ServerWorldBundle,
    TileAction,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import TileState
from onelife_server.world.tick_engine import TickEngine

from packages.server.tests.test_ohol_audit_fixes_helpers import (
    make_obj as _obj,
)
from packages.server.tests.test_ohol_audit_fixes_helpers import (
    make_rule as _rule,
)


def test_animal_ai_bleeding_heal_curse_persistence_and_reconnect(tmp_path: Path) -> None:
    """Pitfalls #2, #6, #7, #8: Animal AI, bleeding/heal, FORGIVE fix, persistence & reconnect."""
    wolf = _obj(77, "Wolf", deadly_distance=1, permanent=True)
    bandage = _obj(88, "Bandage")
    sign = _obj(89, "Signpost", writable=True)
    rock = _obj(90, "Rock", writable=False)
    grave = _obj(87, "Grave", death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="adv-test",
        objects={77: wolf, 88: bandage, 89: sign, 90: rock, 87: grave},
        categories={},
        transitions=(_rule(-1, 77, 0, 77, auto_decay_seconds=1, move=6, desired_move_dist=1),),
        ground_heat={0: 0.0},
    )
    db = tmp_path / "adv.sqlite"
    worker = PersistenceWorker(db, flush_interval_sec=0.05)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
            reconnect_grace_ms=30_000,
        )
        p1, _ = eng.spawn_player_session(1, "alice", soul_id="SOUL_A")
        p2, _ = eng.spawn_player_session(2, "bob", soul_id="SOUL_B")
        p3, _ = eng.spawn_player_session(3, "charlie", soul_id="SOUL_C")
        p1.character_name, p2.character_name, p3.character_name = "ALICE", "BOB", "CHARLIE"

        # 1. FORGIVE exploit blocked: p3 cannot forgive p1's curse on p2
        eng.enqueue_command(1, SayChat(text="CURSE YOU BOB"))
        eng.enqueue_command(3, SayChat(text="FORGIVE BOB"))
        eng.step_once()
        assert p2.curse_score == 1

        # 2. Writable check & metadata persistence
        eng.grid.set_tile(p1.x, p1.y, TileState(object_id=90))
        eng.enqueue_command(1, SayChat(text="/write BLOCKED"))
        eng.step_once()
        assert eng.grid.get_tile(p1.x, p1.y).metadata_id == 0

        eng.grid.set_tile(p1.x, p1.y, TileState(object_id=89))
        eng.enqueue_command(1, SayChat(text="/write TOWN HALL"))
        eng.enqueue_command(1, SayChat(text="/happy"))
        eng.step_once()
        assert p1.emote == "happy"
        assert eng._advanced.read_metadata(eng.grid, p1.x, p1.y) == "TOWN HALL"  # pyright: ignore[reportPrivateUsage]

        # 3. Animal AI moves wolf to orthogonal neighbor (0, 1) + triggers bleeding + /heal cures it
        p1.hazard_immune_until_ms = 0
        eng.schedule_tile_with_decay(-1, 1, 77, now_ms=100_000)
        clk[0] = 102.0
        eng.step_once()
        assert eng.grid.get_tile(0, 1).object_id == 77
        assert p1.bleeding_until_ms > 102_000
        p1.held_object_id = 88
        eng.enqueue_command(1, SayChat(text="/heal"))
        eng.step_once()
        assert p1.bleeding_until_ms == 0
        assert p1.held_object_id == 0  # bandage consumed by /heal
        p1.held_object_id = 88  # re-equip item to verify reconnect preservation

        # 4. Reconnect grace recovers entity; timeout drops held item safely
        eng.handle_player_disconnect(1)
        assert p1.session_id == 0
        restored, _ = eng.spawn_player_session(10, "alice", soul_id="SOUL_A")
        assert restored.entity_id == p1.entity_id and restored.held_object_id == 88

        eng.handle_player_disconnect(10)
        clk[0] = 140.0
        eng.step_once()
        assert eng.entities.get_by_entity_id(p1.entity_id) is None
        found_dropped = any(
            eng.grid.get_tile(x, y).object_id == 88 for x in range(-2, 3) for y in range(-2, 3)
        )
        assert found_dropped
    finally:
        worker.shutdown_and_flush()

    # 5. Cold restart restores metadata_texts and soul_curses
    worker2 = PersistenceWorker(db, flush_interval_sec=5.0)
    worker2.start()
    try:
        metas, curses = worker2.load_advanced_state()
        assert "TOWN HALL" in metas.values()
        assert ("soul_b", "soul_a") in curses
    finally:
        worker2.shutdown_and_flush()


def test_cross_end_stats_entity_delta_animal_cross_chunk_and_use_move(tmp_path: Path) -> None:
    """Verify QA round-2: home/bleed/emote deltas, cross-chunk animal AI, use-move & lazy DB."""
    from onelife_schema import ChunkDeltaBatch, PlayerStatsUpdate, decode_server_msg

    home_obj = _obj(487, "Home Marker", home_marker=True)
    wolf = _obj(77, "Wolf", deadly_distance=1, permanent=True)
    spear = _obj(60, "Spear")
    target_boar = _obj(61, "Boar")
    grave = _obj(87, "Grave", death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="qa-round2",
        objects={487: home_obj, 77: wolf, 60: spear, 61: target_boar, 87: grave},
        categories={},
        transitions=(
            _rule(-1, 77, 0, 77, auto_decay_seconds=1, move=6, desired_move_dist=2),
            _rule(60, 61, 0, 61, move=6, desired_move_dist=2),
        ),
        ground_heat={0: 0.0},
    )
    db = tmp_path / "qa2.sqlite"
    worker = PersistenceWorker(db, flush_interval_sec=0.05)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
            reconnect_grace_ms=0,
        )
        p1, _ = eng.spawn_player_session(1, "hunter")
        p1.held_object_id = 487
        eng.enqueue_command(1, TileAction(seq=1, action="drop", x=1, y=0))
        eng.enqueue_command(1, SayChat(text="/happy"))
        out1 = eng.step_once()
        # Home marker synced in PlayerStatsUpdate & emote synced in EntityDelta
        stats_msgs = [
            m
            for raw in out1.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), PlayerStatsUpdate)
        ]
        assert any(m.has_home and m.home_x == 1 and m.home_y == 0 for m in stats_msgs)
        assert p1.to_delta().emote == "happy"

        # Interactive `use` with move=6 pushes boar 2 tiles east (clear path at y=1)
        p1.held_object_id = 60
        eng.grid.set_tile(1, 1, TileState(object_id=61))
        eng.enqueue_command(1, TileAction(seq=2, action="use", x=1, y=1))
        eng.step_once()
        for _ in range(40):
            if eng.grid.get_tile(3, 1).object_id == 61:
                break
            clk[0] += 0.25
            eng.step_once()
        assert eng.grid.get_tile(1, 1).object_id == 0
        assert eng.grid.get_tile(3, 1).object_id == 61

        # Animal at x=63 does NOT lazily generate unloaded chunk (2, 0),
        # but crosses cleanly once chunk (2, 0) is loaded
        assert not eng.grid.has_chunk((2, 0))
        eng.schedule_tile_with_decay(63, 0, 77, now_ms=100_000)
        clk[0] = 102.0
        eng.step_once()
        assert not eng.grid.has_chunk((2, 0))
        eng.grid.set_tile(64, 1, TileState(object_id=60))
        eng.grid.set_tile(64, 1, TileState(object_id=0))
        eng.schedule_tile_with_decay(63, 0, 77, now_ms=102_000)
        clk[0] = 104.0
        eng.step_once()
        assert eng.grid.get_tile(64, 0).object_id == 77
        clk[0] = 104.3
        eng.step_once()
        assert eng.grid.get_tile(65, 0).object_id == 77

        # Zero-grace disconnect broadcasts dropped item to remaining players on next tick
        p2, _ = eng.spawn_player_session(2, "watcher")
        p1.held_object_id = 60
        eng.handle_player_disconnect(1)
        out_drop = eng.step_once()
        p2_batches = [
            m
            for raw in out_drop.per_session_packets.get(2, ())
            if isinstance((m := decode_server_msg(raw)), ChunkDeltaBatch)
        ]
        assert any(t.object_id == 60 for b in p2_batches for t in b.tiles)
        assert p2.entity_id > 0
    finally:
        worker.shutdown_and_flush()

    # Verify eager_load_chunks=False only preloads origin 3x3, and distant chunks load on demand
    worker_lazy = PersistenceWorker(db, flush_interval_sec=5.0, eager_load_chunks=False)
    preloaded = worker_lazy.start()
    try:
        assert (0, 0) in preloaded
        assert (2, 0) not in preloaded
        raw_2_0 = worker_lazy.load_chunk_on_demand((2, 0))
        assert raw_2_0 is not None
    finally:
        worker_lazy.shutdown_and_flush()


def test_cr_batch_fixes_immunity_mount_decay_craving_carry_and_lazy_reload(tmp_path: Path) -> None:
    """Verify CR-001..CR-009: immunity, mount decay, craving dedup, carry detach & chunk load."""
    wolf_far = _obj(78, "FarWolf", deadly_distance=3, permanent=True)
    bandage = _obj(88, "Bandage")
    cart = _obj(40, "Cart", rideable=True, num_slots=2, speed_mult=1.5)
    broken_cart = _obj(41, "BrokenCart", rideable=False, num_slots=0)
    pie_a = _obj(101, "PieA", food_value=4, yum_parent_id=100)
    pie_b = _obj(102, "PieB", food_value=4, yum_parent_id=100)
    apple = _obj(103, "Apple", food_value=4)
    pine_floor = _obj(3290, "PineFloor", floor=True)
    wall = _obj(50, "Wall", blocks_walking=True)
    grave = _obj(87, "Grave", death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="cr-fixes",
        objects={
            78: wolf_far,
            88: bandage,
            40: cart,
            41: broken_cart,
            101: pie_a,
            102: pie_b,
            103: apple,
            3290: pine_floor,
            50: wall,
            87: grave,
        },
        categories={},
        transitions=(_rule(-1, 40, 0, 41, auto_decay_seconds=5),),
        ground_heat={0: 0.0},
    )
    db = tmp_path / "cr.sqlite"
    worker = PersistenceWorker(db, flush_interval_sec=0.05)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "p1")
        p1.age = 20.0
        p1.food = 10

        # CR-004: floor cannot be dropped onto tile with existing wall
        eng.grid.set_tile(1, 0, TileState(object_id=50))
        p1.held_object_id = 3290
        eng.enqueue_command(1, TileAction(seq=1, action="drop", x=1, y=0))
        eng.step_once()
        assert eng.grid.get_tile(1, 0).floor_id == 0

        # CR-002: deadly_distance=3 triggers bleeding, and /heal grants 3s immunity
        eng.grid.set_tile(1, 0, TileState(object_id=0))
        p1.hazard_immune_until_ms = 0
        eng.grid.set_tile(3, 0, TileState(object_id=78))
        eng.step_once()
        assert p1.bleeding_until_ms > 100_000
        p1.held_object_id = 88
        eng.enqueue_command(1, SayChat(text="/heal"))
        eng.step_once()
        assert p1.bleeding_until_ms == 0
        clk[0] = 101.0
        eng.step_once()
        assert p1.bleeding_until_ms == 0  # still immune within 3s

        # CR-005: mounted vehicle decays in-place when mounted_decay_eta_ms expires
        eng.grid.set_tile(0, 1, TileState(object_id=40, decay_eta_ms=106_000))
        eng.enqueue_command(1, TileAction(seq=2, action="mount", x=0, y=1))
        eng.step_once()
        assert p1.mounted_object_id == 40
        clk[0] = 107.0
        eng.step_once()
        # Non-rideable decay result (41) auto-dismounts player and drops 41 on tile
        assert p1.mounted_object_id == 0
        assert eng.grid.get_tile(p1.x, p1.y).object_id == 41

        # CR-008: eating canonical yum_parent variant refreshes craving_id
        p1.craving_id = 100
        p1.held_object_id = 101
        p1.food = 4
        eng.enqueue_command(1, TileAction(seq=3, action="eat", x=0, y=0))
        eng.step_once()
        assert p1.craving_id != 100

        # CR-009: carrier disconnect releases baby so baby is never permanently stuck
        baby, _ = eng.spawn_player_session(2, "baby")
        p1.held_object_id = 0
        p1.held_player_id = baby.entity_id
        baby.carried_by_entity_id = p1.entity_id
        eng.remove_player_session(1)
        assert baby.carried_by_entity_id == 0

        # CR-007: unloaded chunk with player-built wall is reloaded from SQLite, not overwritten
        eng.grid.set_tile(100, 0, TileState(object_id=50))
        raw = eng.grid.unload_chunk((3, 0))
        assert raw is not None
        worker.enqueue_chunk_snapshot((3, 0), raw)
        assert not eng.grid.has_chunk((3, 0))
        eng._ensure_chunk_loaded((3, 0), 107_000)  # pyright: ignore[reportPrivateUsage]
        assert eng.grid.get_tile(100, 0).object_id == 50
    finally:
        worker.shutdown_and_flush()
