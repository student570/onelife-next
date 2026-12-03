"""Regression tests for OHOL audit fixes: floor, tunneling, decay, starvation, kinship."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    PlayerMove,
    ServerWorldBundle,
    TileAction,
)
from onelife_server.core.movement import compute_age_speed_mult, iter_line_steps
from onelife_server.core.physiology import (
    CRAVING_BONUS_YUM,
    STARVATION_GRACE_MS,
    evaluate_eat,
    step_physiology,
)
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.biome_gen import get_biome
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.lineage import LineageManager, compute_kinship_label
from onelife_server.world.soul_ops import max_speech_length_for_age
from onelife_server.world.tick_engine import TickEngine

from packages.server.tests.test_ohol_audit_fixes_helpers import (
    make_obj as _obj,
)
from packages.server.tests.test_ohol_audit_fixes_helpers import (
    make_rule as _rule,
)


def test_floor_layer_placement_persistence_and_mount_preservation(tmp_path: Path) -> None:
    """Pitfall #1: Floor objects place into floor_id, persist across restart & survive mount."""
    pine_floor = _obj(3290, "Pine Floor", floor=True, r_value=0.2)
    cart = _obj(40, "Cart", rideable=True, num_slots=4, speed_mult=1.5)
    berry = _obj(20, "Berry", food_value=4)
    grave = _obj(87, "Grave", death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="floor-test",
        objects={3290: pine_floor, 40: cart, 20: berry, 87: grave},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    db = tmp_path / "floor.sqlite"
    worker = PersistenceWorker(db, flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [1000.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        ent, _ = eng.spawn_player_session(1, "builder")
        ent.held_object_id = 3290
        eng.enqueue_command(1, TileAction(seq=1, action="drop", x=1, y=0))
        eng.step_once()
        assert eng.grid.get_tile(1, 0).floor_id == 3290
        assert eng.grid.get_tile(1, 0).object_id == 0

        # Place loaded cart on top of floor, mount it, and dismount -> floor_id & cargo preserved!
        eng.grid.set_tile(1, 0, TileState(object_id=40, contained_ids=(20,), floor_id=3290))
        eng.enqueue_command(1, TileAction(seq=2, action="mount", x=1, y=0))
        eng.step_once()
        assert ent.mounted_object_id == 40
        assert ent.mounted_contained_ids == (20,)
        assert eng.grid.get_tile(1, 0).floor_id == 3290

        eng.enqueue_command(1, TileAction(seq=3, action="dismount", x=1, y=0))
        eng.step_once()
        t = eng.grid.get_tile(1, 0)
        assert t.object_id == 40 and t.contained_ids == (20,) and t.floor_id == 3290
    finally:
        worker.shutdown_and_flush()

    # Cold restart restores floor_id from v4 ChunkSnapshot
    worker2 = PersistenceWorker(db, flush_interval_sec=5.0)
    persisted2 = worker2.start()
    try:
        grid2 = ChunkGrid()
        for coord, raw in persisted2.items():
            grid2.restore_chunk_snapshot(coord, raw)
        assert grid2.get_tile(1, 0).floor_id == 3290
    finally:
        worker2.shutdown_and_flush()


def test_anti_wall_tunneling_and_wide_blocking_radius() -> None:
    """Pitfall #5 & D1-04: PlayerMove rejects jumping over a 1-tile wall & wide blocking radius."""
    wall = _obj(50, "Wall", blocks_walking=True)
    gate = _obj(
        51, "WideGate", blocks_walking=True, left_blocking_radius=1, right_blocking_radius=1
    )
    objs = {50: wall, 51: gate}
    assert iter_line_steps(0, 0, 2, 0) == [(1, 0), (2, 0)]

    p = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0)
    # Try to tunnel across wall at (1, 0) to (2, 0)
    d_wall = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, PlayerMove(seq=1, target_x=2, target_y=0)),),
        players={1: p},
        tiles={(1, 0): TileSnapshot(50)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_wall.moves

    # Try to step onto (1, 0) blocked by WideGate at (2, 0) with left_blocking_radius=1
    d_wide = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, PlayerMove(seq=2, target_x=1, target_y=0)),),
        players={1: p},
        tiles={(2, 0): TileSnapshot(51)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_wide.moves


def test_held_decay_and_last_use_rule_matching(tmp_path: Path) -> None:
    """Pitfall #4 & D1-16: Hot steel decays in hand; single-use last_use_target rule matches."""
    hot_steel = _obj(328, "Hot Steel")
    cold_steel = _obj(329, "Cold Steel")
    hammer = _obj(441, "Hammer", num_uses=1)
    ore = _obj(442, "Ore", num_uses=1)
    ingot = _obj(443, "Ingot")
    grave = _obj(87, "Grave", death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="held-lastuse",
        objects={328: hot_steel, 329: cold_steel, 441: hammer, 442: ore, 443: ingot, 87: grave},
        categories={},
        transitions=(
            _rule(-1, 328, 0, 329, auto_decay_seconds=5),
            _rule(441, 442, 441, 443, last_use_target=True),
        ),
        ground_heat={0: 0.0},
    )
    # Verify last_use_target match in step_kernel
    idx = build_transition_index(bundle.transitions)
    p = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=441)
    d = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): TileSnapshot(442)},
        world_objects=bundle.objects,
        now_ms=1000,
        transition_index=idx,
        world_bundle=bundle,
    )
    assert len(d.tile_changes) == 1 and d.tile_changes[0].new_object_id == 443

    # Verify held hot steel decays in hand after 5 seconds
    worker = PersistenceWorker(tmp_path / "held_decay.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        ent, _ = eng.spawn_player_session(1, "smith")
        eng.grid.set_tile(1, 0, TileState(object_id=328))
        eng.enqueue_command(1, TileAction(seq=1, action="pickup", x=1, y=0))
        eng.step_once()
        assert ent.held_object_id == 328 and ent.held_decay_eta_ms == 105_000
        clk[0] = 106.0
        eng.step_once()
        assert ent.held_object_id == 329
    finally:
        worker.shutdown_and_flush()


def test_starvation_grace_yum_parent_craving_and_age_speed() -> None:
    """Pitfall #10 & D2-02..07: Starvation grace, yum_parent_id dedup, craving & speed."""
    assert compute_age_speed_mult(0.5) < compute_age_speed_mult(25.0)
    assert compute_age_speed_mult(55.0) < compute_age_speed_mult(25.0)

    pie_a = _obj(101, "Berry Pie A", food_value=4, yum_parent_id=100)
    pie_b = _obj(102, "Berry Pie B", food_value=4, yum_parent_id=100)
    r1 = evaluate_eat(
        pie_a, current_food=2, max_food=18, yum_bonus=0, eaten_food_ids=frozenset(), craving_id=101
    )
    assert (
        r1.ate and r1.was_yummy and r1.satisfied_craving and r1.new_yum_bonus == CRAVING_BONUS_YUM
    )
    # Equivalent yum_parent_id food does not re-trigger yum
    r2 = evaluate_eat(
        pie_b,
        current_food=6,
        max_food=18,
        yum_bonus=r1.new_yum_bonus,
        eaten_food_ids=r1.new_eaten_food_ids,
    )
    assert r2.ate and not r2.was_yummy and r2.new_yum_bonus == r1.new_yum_bonus

    # Starvation grace window: hitting 0 food enters dying countdown rather than instant death
    s1 = step_physiology(
        age=20.0,
        food=1,
        yum_bonus=0,
        hunger_acc_sec=14.0,
        dt_sec=1.5,
        ground_heat=0.0,
        nearby_heat=0.0,
        clothing_r=0.04,
        now_ms=10_000,
        starving_since_ms=0,
        starvation_grace_ms=STARVATION_GRACE_MS,
    )
    assert s1.new_food == 0 and s1.death_reason is None and s1.new_starving_since_ms == 9_500
    s2 = step_physiology(
        age=20.0,
        food=0,
        yum_bonus=0,
        hunger_acc_sec=0.0,
        dt_sec=1.0,
        ground_heat=0.0,
        nearby_heat=0.0,
        clothing_r=0.04,
        now_ms=10_000 + STARVATION_GRACE_MS,
        starving_since_ms=s1.new_starving_since_ms,
        starvation_grace_ms=STARVATION_GRACE_MS,
    )
    assert s2.death_reason == "starvation"


def test_baby_carry_nursing_speech_cap_appearance_and_kinship(tmp_path: Path) -> None:
    """D2-09, D4-01..06: Baby pickup/nurse, speech cap, random race/gender, Eve spiral, kinship."""
    assert max_speech_length_for_age(0.2) == 1
    assert max_speech_length_for_age(2.5) == 4
    assert max_speech_length_for_age(20.0) == 512

    f1 = _obj(19, "Female1", is_person=True, male=False, race=1)
    m1 = _obj(20, "Male1", is_person=True, male=True, race=1)
    f2 = _obj(21, "Female2", is_person=True, male=False, race=2)
    grave = _obj(87, "Grave", death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="lineage-test",
        objects={19: f1, 20: m1, 21: f2, 87: grave},
        categories={},
        transitions=(),
        ground_heat={0: 0.0, 1: -0.6, 2: 0.6},
    )
    # Continuous biome determinism
    assert get_biome(32, 32, 42, bundle) == get_biome(32, 32, 42, bundle)

    lm = LineageManager(bundle.objects, world_bundle=bundle, world_seed=42)
    e1 = lm.assign_birth([], 1000, next_entity_id=1)
    assert e1.is_eve and (e1.birth_x, e1.birth_y) == (0, 0)
    lm.commit_birth(None, 1000, is_eve=True)
    e2 = lm.assign_birth([], 2000, next_entity_id=2)
    assert e2.is_eve and (e2.birth_x, e2.birth_y) != (0, 0)

    # Carry & auto-nurse baby in TickEngine
    worker = PersistenceWorker(tmp_path / "nurse.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        mom, _ = eng.spawn_player_session(1, "mom")
        mom.age = 20.0
        mom.food = 15
        baby, _ = eng.spawn_player_session(2, "baby")
        assert not baby.is_eve and baby.mother_entity_id == mom.entity_id
        assert compute_kinship_label(baby, mom, bundle.objects) == "母亲"
        baby.food = 1
        # Mom picks up baby and moves -> baby follows & gets nursed
        eng.enqueue_command(1, TileAction(seq=1, action="pickup", x=baby.x, y=baby.y))
        eng.step_once()
        assert mom.held_player_id == baby.entity_id and baby.carried_by_entity_id == mom.entity_id
        clk[0] = 105.0
        eng.enqueue_command(1, PlayerMove(seq=2, target_x=1, target_y=0))
        eng.step_once()
        assert (baby.x, baby.y) == (1, 0)
        assert baby.food >= 2
    finally:
        worker.shutdown_and_flush()
