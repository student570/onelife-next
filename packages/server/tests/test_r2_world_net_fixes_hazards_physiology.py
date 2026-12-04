"""Tests for Round 2 world/net fixes 06-11 (hazards, indoors, predator, thermal, fever)."""

from __future__ import annotations

import random
from pathlib import Path

from onelife_schema import (
    PlayerStatsUpdate,
    SayChat,
    decode_server_msg,
)
from onelife_server.core.step_kernel import (
    AuditEventDelta,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops import AdvancedWorldState
from onelife_server.world.animal_motion import (
    MAX_CHASE_PATH_STEPS,
    AnimalMotionManager,
    plan_animal_path,
)
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.tick_engine import TickEngine

from packages.server.tests.test_r2_world_net_fixes_helpers import (
    bundle as _bundle,
)
from packages.server.tests.test_r2_world_net_fixes_helpers import (
    obj as _obj,
)
from packages.server.tests.test_r2_world_net_fixes_helpers import (
    rule as _rule,
)


# ---------------------------------------------------------------------------
# Fixes #6 & #7: _is_wall_at uses blocks_walking; indoors BFS seal rules
# ---------------------------------------------------------------------------
def test_r2_fix06_07_wall_bite_blocking_and_indoors_door_seal() -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        100: _obj(
            100, "Pine Wall", permanent=True, blocks_walking=True, wall_layer=True, r_value=0.8
        ),
        114: _obj(114, "Closed Pine Door", permanent=True, blocks_walking=True, r_value=0.0),
        115: _obj(
            115,
            "Open Pine Door",
            permanent=True,
            blocks_walking=False,
            wall_layer=True,
            r_value=0.8,
        ),
        418: _obj(418, "Wolf", permanent=True, deadly_distance=2),
    }
    grid = ChunkGrid()
    ents = EntityTable()
    p = ents.spawn_player(1, "p1", x=0, y=0)
    adv = AdvancedWorldState()

    # Closed door (blocks_walking=True, wall_layer=False) blocks wolf bite at (2, 0)
    grid.set_tile(1, 0, TileState(object_id=114))
    grid.set_tile(2, 0, TileState(object_id=418))
    assert adv.check_deadly_hazards(ents, grid, objs, 10_000) == []

    # Open door (blocks_walking=False, wall_layer=True) does NOT block wolf bite
    grid.set_tile(1, 0, TileState(object_id=115))
    assert adv.check_deadly_hazards(ents, grid, objs, 10_000) == [p]

    # Fix #7: Indoors BFS — closed door (r_value=0.0, blocks_walking=True) seals cleanly
    room = ChunkGrid()
    for x in range(0, 5):
        room.set_tile(x, 0, TileState(object_id=100))
        room.set_tile(x, 4, TileState(object_id=100))
    for y in range(0, 5):
        room.set_tile(0, y, TileState(object_id=100))
        room.set_tile(4, y, TileState(object_id=100))
    room.set_tile(2, 0, TileState(object_id=114))
    is_in, avg_r = compute_indoors_status(room, objs, 2, 2)
    assert is_in is True
    assert avg_r >= 0.75

    # Open door (blocks_walking=False, wall_layer=True) breaks the seal!
    room.set_tile(2, 0, TileState(object_id=115))
    is_in_open, _ = compute_indoors_status(room, objs, 2, 2)
    assert is_in_open is False


# ---------------------------------------------------------------------------
# Fix #8: Predator attack cancels animal_motion & ephemeral cooldown; chase <= 3
# ---------------------------------------------------------------------------
def test_r2_fix08_predator_cooldown_cancels_motion_and_chase_step_cap(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        418: _obj(418, "Wolf", permanent=True, deadly_distance=1),
        427: _obj(427, "Attacking Wolf", permanent=True, deadly_distance=0),
    }
    chase_rule = _rule(-1, 418, 0, 418, auto_decay_seconds=1, move=1, desired_move_dist=10)
    b = _bundle(
        objs,
        transitions=(
            chase_rule,
            _rule(-1, 427, 0, 418, auto_decay_seconds=2),
        ),
    )
    grid = ChunkGrid()
    grid.set_tile(0, 0, TileState(object_id=418))
    p = PlayerEntity(entity_id=1, identifier="p1", object_id=19, x=8, y=0, session_id=1)
    path = plan_animal_path(
        x=0,
        y=0,
        rule=chase_rule,
        players=[p],
        grid=grid,
        world_objects=objs,
        rng=random.Random(1),  # noqa: S311
    )
    assert 0 < len(path) <= MAX_CHASE_PATH_STEPS == 3

    worker = PersistenceWorker(tmp_path / "wolf.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=b, persistence=worker, persisted_chunks={}, clock_fn=lambda: clk[0]
        )
        victim, _ = eng.spawn_player_session(1, "victim")
        victim.hazard_immune_until_ms = 0
        victim.x, victim.y = 5, 5
        eng.grid.set_tile(6, 5, TileState(object_id=418))
        # Start an active animal motion at (6, 5)
        am: AnimalMotionManager = eng._animal_motion  # pyright: ignore[reportPrivateUsage]
        am.start_motion(
            x=6,
            y=5,
            object_id=418,
            path=[(7, 5), (8, 5)],
            now_ms=100_000,
            time_stretch=1.0,
            ephemeral=True,
            grid=eng.grid,
            timing_wheel=eng.timing_wheel,
            transition_index=eng._transition_index,  # pyright: ignore[reportPrivateUsage]
            world_bundle=b,
            epoch_seconds=60,
            changed_tiles_by_chunk={},
            decay_events=list[AuditEventDelta](),
        )
        assert len(am._tasks) > 0  # pyright: ignore[reportPrivateUsage]
        # Re-place wolf at (6, 5) with active motion keyed at (6, 5) so hazard bite cancels it
        eng.grid.set_tile(6, 5, TileState(object_id=418))
        if (6, 5) not in am._tasks:  # pyright: ignore[reportPrivateUsage]
            am._tasks[(6, 5)] = next(iter(am._tasks.values()))  # pyright: ignore[reportPrivateUsage]
        eng.step_once()
        assert victim.bleeding_until_ms > 100_000
        assert eng.grid.get_tile(6, 5).object_id == 427
        assert not am.has_task_at(6, 5)
        assert not eng.timing_wheel.has_persistent_timers_in_chunk((0, 0))
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix #9: Carried baby maternal thermostatic buffer (tundra & desert)
# ---------------------------------------------------------------------------
def test_r2_fix09_carried_baby_maternal_thermostatic_buffer(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        200: _obj(200, "Heavy Fur Coat", clothing="t", r_value=0.95),
        201: _obj(201, "Fur Hat", clothing="h", r_value=0.95),
    }
    b = _bundle(objs, ground_heat={4: -1.5, 5: 1.5})
    worker = PersistenceWorker(tmp_path / "temp.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=b, persistence=worker, persisted_chunks={}, clock_fn=lambda: clk[0]
        )
        mom, _ = eng.spawn_player_session(1, "mom")
        mom.age = 22.0
        mom.food = 18
        baby, _ = eng.spawn_player_session(2, "baby")
        baby.age = 0.5
        baby.food = 4
        baby.x, baby.y = mom.x, mom.y
        baby.carried_by_entity_id = mom.entity_id
        mom.held_player_id = baby.entity_id

        # 1. Naked Eve in arctic tundra (-1.5): baby stays warm near 0.5
        cx, cy = mom.x // 32, mom.y // 32
        eng.grid.set_chunk_biome_grid((cx, cy), bytes([4] * (32 * 32)))
        clk[0] += 1.0
        eng.step_once()
        assert 0.40 <= baby.temperature <= 0.55

        # 2. Fur-clad mother in hot desert (+1.5): baby does NOT overheat
        mom.clothing_slots["t"] = 200
        mom.clothing_slots["h"] = 201
        eng.grid.set_chunk_biome_grid((cx, cy), bytes([5] * (32 * 32)))
        baby.env_cache_ms = -1
        clk[0] += 1.0
        eng.step_once()
        assert 0.45 <= baby.temperature <= 0.60
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix #10: Authoritative protocol sync (6-slot clothing, fever, leader) & fever heal
# ---------------------------------------------------------------------------
def test_r2_fix10_protocol_sync_and_medical_clears_fever(tmp_path: Path) -> None:
    p = PlayerEntity(entity_id=7, identifier="p7", object_id=19, x=0, y=0, session_id=7)
    p.clothing_slots = {"t": 200, "p": 201}
    p.clothing_contained = {"p": [33, 40]}
    p.mounted_object_id = 50
    p.mounted_contained_ids = (60,)
    p.held_object_id = 51
    p.held_contained_ids = (61,)
    p.held_contained_sub_ids = ((70,),)
    p.fever_until_ms = 50_000
    p.leader_entity_id = 99

    d = p.to_delta(now_ms=10_000)
    assert d.clothing_ids == (0, 200, 0, 0, 0, 201)
    assert d.clothing_contained == ((), (), (), (), (), (33, 40))
    assert d.mounted_contained_ids == (60,)
    assert d.held_contained_sub_ids == ((70,),)
    assert d.fever is True
    assert d.leader_entity_id == 99
    assert p.to_delta(now_ms=60_000).fever is False

    # Medical item clears Yellow Fever & PlayerStatsUpdate emits fever=True/False
    objs = {
        19: _obj(19, "Eve", is_person=True),
        1378: _obj(1378, "Sterile Wool Pad"),
    }
    worker = PersistenceWorker(tmp_path / "fever.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "p1")
        p1.age = 20.0
        p1.food = 15
        p1.fever_until_ms = 135_000
        p1.emote = "ill"
        out1 = eng.step_once()
        stats1 = [
            m
            for raw in out1.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), PlayerStatsUpdate)
        ]
        assert any(s.fever is True for s in stats1)

        p1.held_object_id = 1378
        eng.enqueue_command(1, SayChat(text="/bandage"))
        clk[0] += 0.1
        eng.step_once()
        # Yellow Fever is self-healing in OneLifeData7; bandage is not consumed
        assert p1.fever_until_ms == 135_000
        assert p1.held_object_id == 1378
        clk[0] = 136.0
        out2 = eng.step_once()
        assert p1.fever_until_ms == 0
        assert p1.emote == ""
        stats2 = [
            m
            for raw in out2.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), PlayerStatsUpdate)
        ]
        assert any(s.fever is False for s in stats2)
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix #11: drop_player_belongings in grace expiry & kick passes world_objects
# ---------------------------------------------------------------------------
def test_r2_fix11_grace_expiry_and_kick_avoid_wide_blocking_tiles(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        33: _obj(33, "Berry"),
        102: _obj(
            102,
            "WideWall",
            permanent=True,
            blocks_walking=True,
            left_blocking_radius=1,
            right_blocking_radius=1,
        ),
    }
    worker = PersistenceWorker(tmp_path / "drop_wo.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: clk[0],
            reconnect_grace_ms=1_000,
        )
        p1, _ = eng.spawn_player_session(1, "p1", account_email="p1@example.com")
        p1.x, p1.y = 5, 5
        p1.held_object_id = 33
        # Wide wall at (6, 5) blocks (5, 5) via left_blocking_radius=1
        eng.grid.set_tile(6, 5, TileState(object_id=102))
        eng.handle_player_disconnect(1)
        clk[0] = 102.0
        eng.step_once()
        # Item must NOT be dropped onto blocked tile (5, 5)
        assert eng.grid.get_tile(5, 5).object_id == 0
    finally:
        worker.shutdown_and_flush()
