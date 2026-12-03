"""Wave-4B regression tests: baby immobility, animal audit spam, antivenom, mosquito, chunk sync."""

from __future__ import annotations

from pathlib import Path

import pytest
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.movement import compute_age_speed_mult, validate_player_move
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    PlayerSnapshot,
    SimInputCommand,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops_hazards import (
    ANTIVENOM_OBJECT_IDS,
    HEAL_OBJECT_IDS,
    check_deadly_hazards_impl,
    heal_bleeding_impl,
    is_antivenom_item,
    is_healing_item,
    try_heal_tile_action_impl,
)
from onelife_server.world.animal_motion import (
    AnimalMotionManager,
    is_domestic_or_persistent_animal,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.entities import EntityTable
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    obj as _obj,
)
from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    rule as _rule,
)


def _bundle(
    objs: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    full_objs = {19: _obj(19, "Person"), **objs}
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="wave4b-test",
        objects=full_objs,
        categories={},
        transitions=transitions,
        ground_heat={0: 0.0},
    )


# ---------------------------------------------------------------------------
# Defect 1: Babies (age < 3.0) cannot move autonomously
# ---------------------------------------------------------------------------


def test_defect1_baby_age_under_3_cannot_move_and_age_curve_preserved() -> None:
    assert compute_age_speed_mult(0.0) == 0.0
    assert compute_age_speed_mult(1.5) == 0.0
    assert compute_age_speed_mult(2.99) == 0.0
    assert compute_age_speed_mult(3.0) == pytest.approx(0.9)
    assert compute_age_speed_mult(14.0) == pytest.approx(1.0)
    assert compute_age_speed_mult(45.0) == pytest.approx(1.0)
    assert compute_age_speed_mult(60.0) == pytest.approx(0.75)

    mv_baby = validate_player_move(
        cur_x=0,
        cur_y=0,
        cur_facing=1,
        target_x=1,
        target_y=0,
        now_ms=1_000,
        age=2.5,
    )
    assert mv_baby.allowed is False

    baby = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0, age=1.2)
    toddler = PlayerSnapshot(entity_id=2, x=5, y=5, facing=1, held_object_id=0, age=3.0)
    mom = PlayerSnapshot(
        entity_id=3, x=10, y=10, facing=1, held_object_id=0, age=22.0, held_player_id=4
    )
    carried_baby = PlayerSnapshot(
        entity_id=4,
        x=10,
        y=10,
        facing=1,
        held_object_id=0,
        age=0.5,
        carried_by_entity_id=3,
    )

    deltas = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, PlayerMove(seq=1, target_x=1, target_y=0)),
            SimInputCommand(2, 2, PlayerMove(seq=1, target_x=6, target_y=5)),
            SimInputCommand(3, 3, PlayerMove(seq=1, target_x=11, target_y=10)),
        ),
        players={1: baby, 2: toddler, 3: mom, 4: carried_baby},
        tiles={},
        world_objects={19: _obj(19, "Person")},
        now_ms=5_000,
    )
    moved_ids = {m.entity_id for m in deltas.moves}
    assert 1 not in moved_ids
    assert 1 in deltas.rejected_move_eids
    assert 2 in moved_ids
    assert 3 in moved_ids and 4 in moved_ids


# ---------------------------------------------------------------------------
# Defect 2: Animal steps do not emit high-frequency animal_step AuditEventDelta
# ---------------------------------------------------------------------------


def test_defect2_animal_step_does_not_spam_audit_events() -> None:
    wolf = _obj(418, "Wolf", permanent=True, deadly_distance=1)
    b = _bundle({418: wolf})
    t_index = build_transition_index(b.transitions)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    grid.set_tile(2, 2, TileState(object_id=418), mark_dirty=False)
    wheel = DecayTimingWheel()
    mgr = AnimalMotionManager()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    audit_events: list[AuditEventDelta] = []

    mgr.start_motion(
        x=2,
        y=2,
        object_id=418,
        path=[(3, 2), (4, 2), (5, 2)],
        now_ms=1_000,
        time_stretch=1.0,
        ephemeral=True,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_index,
        world_bundle=b,
        epoch_seconds=3600,
        changed_tiles_by_chunk=changed,
        decay_events=audit_events,
    )
    mgr.step_all(
        now_ms=2_000,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_index,
        world_bundle=b,
        epoch_seconds=3600,
        changed_tiles_by_chunk=changed,
        decay_events=audit_events,
    )
    mgr.step_all(
        now_ms=3_000,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_index,
        world_bundle=b,
        epoch_seconds=3600,
        changed_tiles_by_chunk=changed,
        decay_events=audit_events,
    )
    assert grid.get_tile(5, 2).object_id == 418
    assert grid.get_tile(2, 2).object_id == 0
    assert audit_events == []


# ---------------------------------------------------------------------------
# Defect 3: Rattlesnake (764) bite healing with v437 Antivenom items
# ---------------------------------------------------------------------------


def test_defect3_rattlesnake_bite_healed_by_v437_antivenom_items() -> None:
    objs = {
        764: _obj(764, "Rattlesnake", permanent=True, deadly_distance=1),
        1373: _obj(1373, "Bowl of Antivenom Blood"),
        1374: _obj(1374, "Antivenom Knife"),
        3605: _obj(3605, "Antivenom Blood Bottle"),
        9900: _obj(9900, "Custom Antivenom Vial"),
        192: _obj(192, "Sterile Wool Pad"),
    }
    for aid in (1373, 1374, 3605):
        assert aid in ANTIVENOM_OBJECT_IDS
        assert aid in HEAL_OBJECT_IDS
        assert is_antivenom_item(objs[aid]) is True
        assert is_healing_item(objs[aid]) is True
    assert is_antivenom_item(objs[9900]) is True
    assert is_healing_item(objs[9900]) is True
    assert is_antivenom_item(objs[192]) is False
    assert is_healing_item(objs[192]) is True

    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    grid.set_tile(6, 5, TileState(object_id=764))
    entities = EntityTable()
    victim = entities.spawn_player(1, "victim", x=5, y=5, age=20.0, character_name="VICTIM")
    healer = entities.spawn_player(2, "healer", x=4, y=5, age=20.0, character_name="MEDIC")

    injured = check_deadly_hazards_impl(
        max_rad=1,
        entities=entities,
        grid=grid,
        world_objects=objs,
        now_ms=10_000,
    )
    assert injured == [victim]
    assert victim.bleed_lethal_at_ms > 10_000

    # Heal rattlesnake bite with Antivenom Knife (1374) via tile action
    healer.held_object_id = 1374
    per_session: dict[int, list[bytes]] = {}
    handled, ok = try_heal_tile_action_impl(
        healer,
        "use",
        victim.x,
        victim.y,
        entities,
        objs,
        now_ms=11_000,
        per_session=per_session,
    )
    assert handled is True and ok is True
    assert healer.held_object_id == 0
    assert victim.bleeding_until_ms == 0
    assert victim.bleed_lethal_at_ms == 0

    # Direct heal_bleeding_impl with Bottle (3605) returns antivenom message
    victim.bleeding_until_ms = 50_000
    victim.bleed_lethal_at_ms = 50_000
    healer.held_object_id = 3605
    ok2, msg2 = heal_bleeding_impl(healer, victim, objs, now_ms=12_000)
    assert ok2 is True and "抗蛇毒" in msg2 and healer.held_object_id == 0

    # Standard sterile wool pad (192) still heals wounds with bandage phrasing
    victim.bleeding_until_ms = 50_000
    victim.bleed_lethal_at_ms = 50_000
    healer.held_object_id = 192
    ok3, msg3 = heal_bleeding_impl(healer, victim, objs, now_ms=13_000)
    assert ok3 is True and "包扎止血" in msg3 and healer.held_object_id == 0


# ---------------------------------------------------------------------------
# Defect 4: Mosquito Swarm obeys deadly_distance=1 & bleeding does not block fever
# ---------------------------------------------------------------------------


def test_defect4_mosquito_obeys_deadly_distance_and_bleeding_does_not_block_fever() -> None:
    objs = {
        2156: _obj(2156, "Mosquito Swarm", permanent=True, deadly_distance=1),
        764: _obj(764, "Rattlesnake", permanent=True, deadly_distance=1),
    }
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0), mark_dirty=False)
    entities = EntityTable()
    p = entities.spawn_player(1, "p1", x=5, y=5, age=20.0)

    # Diagonal (6, 6) has dist^2 = 2 > 1^2 -> does not infect
    grid.set_tile(6, 6, TileState(object_id=2156))
    check_deadly_hazards_impl(
        max_rad=1, entities=entities, grid=grid, world_objects=objs, now_ms=10_000
    )
    assert p.fever_until_ms == 0

    # Orthogonal (6, 5) has dist^2 = 1 <= 1^2 -> infects even while player is ALREADY bleeding
    grid.set_tile(6, 6, TileState(object_id=0))
    grid.set_tile(6, 5, TileState(object_id=2156))
    p.bleeding_until_ms = 40_000
    p.bleed_lethal_at_ms = 40_000
    injured = check_deadly_hazards_impl(
        max_rad=1, entities=entities, grid=grid, world_objects=objs, now_ms=11_000
    )
    assert injured == [p]
    assert p.fever_until_ms > 11_000
    assert p.fever_object_id == 2155

    # Conversely, having yellow fever does not grant immunity to rattlesnake bleeding
    p.bleeding_until_ms = 0
    p.bleed_lethal_at_ms = 0
    grid.set_tile(6, 5, TileState(object_id=764))
    injured2 = check_deadly_hazards_impl(
        max_rad=1, entities=entities, grid=grid, world_objects=objs, now_ms=12_000
    )
    assert injured2 == [p]
    assert p.bleed_lethal_at_ms > 12_000


# ---------------------------------------------------------------------------
# Defect 5: Intra-chunk animal movement persists on cold eviction & shutdown
# ---------------------------------------------------------------------------


def test_defect5_domestic_sheep_and_wild_animal_persist_without_rollback(tmp_path: Path) -> None:
    sheep = _obj(575, "Domestic Sheep", permanent=True)
    wolf = _obj(418, "Wolf", permanent=True, deadly_distance=1)
    assert is_domestic_or_persistent_animal(sheep) is True
    assert is_domestic_or_persistent_animal(wolf) is False

    b = _bundle(
        {575: sheep, 418: wolf},
        transitions=(
            _rule(-1, 575, 0, 575, auto_decay_seconds=1, move=6, desired_move_dist=1),
            _rule(-1, 418, 0, 418, auto_decay_seconds=1, move=6, desired_move_dist=1),
        ),
    )

    # Part A: Domestic Sheep intra-chunk move marks chunk dirty -> persists on graceful shutdown
    db_a = tmp_path / "sheep_shutdown.sqlite"
    w1 = PersistenceWorker(db_a, flush_interval_sec=0.05)
    persisted1 = w1.start()
    clk1 = [100.0]
    try:
        eng1 = TickEngine(
            world_bundle=b,
            persistence=w1,
            persisted_chunks=persisted1,
            clock_fn=lambda: clk1[0],
        )
        eng1.grid.ensure_chunk((0, 0), mark_dirty=False)
        eng1.grid.set_tile(5, 5, TileState(object_id=575), mark_dirty=True)
        eng1._flush_dirty_chunks()  # pyright: ignore[reportPrivateUsage]
        eng1.schedule_tile_with_decay(5, 5, 575, now_ms=100_000, ephemeral_if_cyclic=True)
        eng1.grid.clear_dirty(((0, 0),))
        assert eng1.grid.is_dirty((0, 0)) is False

        # Trigger auto-decay move (5, 5) -> (6, 5) within chunk (0, 0)
        clk1[0] = 101.2
        eng1.step_once()
        assert eng1.grid.get_tile(5, 5).object_id == 0
        assert eng1.grid.get_tile(6, 5).object_id == 575
        eng1.shutdown_drop_all_players()
    finally:
        w1.shutdown_and_flush()

    # Reload from SQLite and verify sheep position did NOT roll back to (5, 5)
    w1_reload = PersistenceWorker(db_a, flush_interval_sec=0.05)
    persisted_after_shutdown = w1_reload.start()
    try:
        g_reload = ChunkGrid()
        assert (0, 0) in persisted_after_shutdown
        g_reload.restore_chunk_snapshot((0, 0), persisted_after_shutdown[(0, 0)])
        assert g_reload.get_tile(5, 5).object_id == 0
        assert g_reload.get_tile(6, 5).object_id == 575
    finally:
        w1_reload.shutdown_and_flush()

    # Part B: Wild ephemeral Wolf intra-chunk move avoids immediate dirty write amplification,
    #         yet persists cleanly on cold eviction so reload does NOT roll back
    db_b = tmp_path / "wolf_evict.sqlite"
    w2 = PersistenceWorker(db_b, flush_interval_sec=0.05)
    persisted2 = w2.start()
    clk2 = [100.0]
    try:
        eng2 = TickEngine(
            world_bundle=b,
            persistence=w2,
            persisted_chunks=persisted2,
            clock_fn=lambda: clk2[0],
            chunk_idle_unload_ms=5_000,
        )
        eng2.grid.ensure_chunk((2, 0), mark_dirty=False)
        eng2.grid.touch_chunk((2, 0), 100_000)
        eng2.grid.set_tile(68, 5, TileState(object_id=418), mark_dirty=True)
        eng2._flush_dirty_chunks()  # pyright: ignore[reportPrivateUsage]
        assert eng2.grid.is_dirty((2, 0)) is False

        # Start ephemeral intra-chunk move (68, 5) -> (69, 5)
        eng2._animal_motion.start_motion(  # pyright: ignore[reportPrivateUsage]
            x=68,
            y=5,
            object_id=418,
            path=[(69, 5)],
            now_ms=101_000,
            time_stretch=1.0,
            ephemeral=True,
            grid=eng2.grid,
            timing_wheel=eng2.timing_wheel,
            transition_index=eng2._transition_index,  # pyright: ignore[reportPrivateUsage]
            world_bundle=b,
            epoch_seconds=3600,
            changed_tiles_by_chunk={},
            decay_events=[],
        )
        assert eng2.grid.get_tile(68, 5).object_id == 0
        assert eng2.grid.get_tile(69, 5).object_id == 418
        # No immediate dirty mark -> avoids 20Hz write amplification
        assert eng2.grid.is_dirty((2, 0)) is False
        assert eng2._animal_motion.is_deferred_dirty_chunk((2, 0)) is True  # pyright: ignore[reportPrivateUsage]

        # Cold eviction must flush the deferred dirty chunk snapshot before unloading
        evicted = eng2._evict_cold_chunks(now_ms=120_000)  # pyright: ignore[reportPrivateUsage]
        assert evicted >= 1
        assert not eng2.grid.has_chunk((2, 0))
        assert eng2._animal_motion.is_deferred_dirty_chunk((2, 0)) is False  # pyright: ignore[reportPrivateUsage]
    finally:
        w2.shutdown_and_flush()

    # Reload chunk (2, 0) from SQLite and verify wolf is at (69, 5), not rolled back to (68, 5)
    w2_reload = PersistenceWorker(db_b, flush_interval_sec=0.05)
    persisted_after_evict = w2_reload.start()
    try:
        g_reload2 = ChunkGrid()
        assert (2, 0) in persisted_after_evict
        g_reload2.restore_chunk_snapshot((2, 0), persisted_after_evict[(2, 0)])
        assert g_reload2.get_tile(68, 5).object_id == 0
        assert g_reload2.get_tile(69, 5).object_id == 418
    finally:
        w2_reload.shutdown_and_flush()
