"""Comprehensive regression tests verifying all OHOL audit fixes (Top 10 pitfalls & D1-D8)."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    PlayerMove,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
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


def _obj(
    oid: int,
    name: str,
    *,
    food_value: int = 0,
    blocks_walking: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    floor: bool = False,
    wall_layer: bool = False,
    r_value: float = 0.0,
    rideable: bool = False,
    num_slots: int = 0,
    slot_size: float = 1.0,
    containable: bool = True,
    contain_size: float = 1.0,
    deadly_distance: int = 0,
    permanent: bool = False,
    home_marker: bool = False,
    writable: bool = False,
    yum_parent_id: int = -1,
    is_person: bool = False,
    male: bool = False,
    race: int = 0,
    death_marker: bool = False,
    speed_mult: float = 1.0,
    num_uses: int = 1,
    monument_call: bool = False,
    apocalypse_trigger: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=permanent,
        min_pickup_age=0,
        max_pickup_age=-1,
        containable=containable,
        contain_size=contain_size,
        vert_slot_rot=0.0,
        held_in_hand=True,
        rideable=rideable,
        blocks_walking=blocks_walking,
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        map_chance=0.0,
        heat_value=0,
        r_value=r_value,
        food_value=food_value,
        speed_mult=speed_mult,
        clothing="n",
        deadly_distance=deadly_distance,
        use_distance=1,
        num_slots=num_slots,
        slot_size=slot_size,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=num_uses,
        use_chance=1.0,
        is_person=is_person,
        race=race,
        person_no_spawn=False,
        male=male,
        death_marker=death_marker,
        home_marker=home_marker,
        floor=floor,
        floor_hugging=False,
        wall_layer=wall_layer,
        apocalypse_trigger=apocalypse_trigger,
        monument_step=False,
        monument_done=False,
        monument_call=monument_call,
        become_use_target=0,
        var_is_numeral=False,
        use_var_serial_numbers=False,
        yum_parent_id=yum_parent_id,
        writable=writable,
    )


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
    move: int = 0,
    desired_move_dist: int = 0,
    last_use_actor: bool = False,
    last_use_target: bool = False,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=auto_decay_seconds,
        epoch_auto_decay=0,
        last_use_actor=last_use_actor,
        last_use_target=last_use_target,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        move=move,
        desired_move_dist=desired_move_dist,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        actor_change_chance=1.0,
        target_change_chance=1.0,
        new_actor_no_change=-1,
        new_target_no_change=-1,
        source_kind="raw",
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
        eng.enqueue_command(1, TileAction(seq=1, action="drop", x=2, y=0))
        eng.enqueue_command(1, SayChat(text="/happy"))
        out1 = eng.step_once()
        # Home marker synced in PlayerStatsUpdate & emote synced in EntityDelta
        stats_msgs = [
            m
            for raw in out1.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), PlayerStatsUpdate)
        ]
        assert any(m.has_home and m.home_x == 2 and m.home_y == 0 for m in stats_msgs)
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
