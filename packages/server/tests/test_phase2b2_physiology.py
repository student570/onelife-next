"""Phase 2B-2 Physiology Functional Core tests (Aging, FoodCap, Temp, YUM, Death, AOI dedup)."""

from __future__ import annotations

from pathlib import Path

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    CategoryDef,
    ChunkDeltaBatch,
    DeathSummary,
    EntityDeltaBatch,
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    decode_server_msg,
)
from onelife_server.core.physiology import (
    FORCE_DEATH_AGE,
    R_AIR,
    SECONDS_PER_YEAR,
    advance_age,
    compute_clothing_r,
    compute_food_capacity,
    compute_hunger_rate_multiplier,
    compute_temperature,
    evaluate_eat,
    r_combine,
    step_physiology,
)
from onelife_server.core.step_kernel import TileSnapshot
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickEngine


def _food_obj(oid: int, name: str, food_val: int) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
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
        food_value=food_val,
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


def test_age_and_food_capacity_curve() -> None:
    """Match OneLife/server/server.cpp:104, 125, 4218-4267, 4391-4411."""
    assert advance_age(0.0, SECONDS_PER_YEAR) == 1.0
    assert advance_age(59.5, SECONDS_PER_YEAR) == FORCE_DEATH_AGE

    assert compute_food_capacity(0.0) == 4
    assert compute_food_capacity(10.0) == 14
    assert compute_food_capacity(16.0) == 20
    assert compute_food_capacity(43.0) == 20
    assert compute_food_capacity(50.0) == 14
    assert compute_food_capacity(60.0) == 4


def test_clothing_insulation_and_temperature_hunger_rate() -> None:
    """Match OneLife/server/server.cpp:4774-4827."""
    naked_r = compute_clothing_r({})
    assert abs(naked_r - R_AIR) < 1e-9

    # Hat (0.25 * 0.5 = 0.125) + Tunic (0.35 * 0.8 = 0.28) => 0.405 combined with R_AIR
    dressed_r = compute_clothing_r({"h": 0.5, "t": 0.8})
    assert abs(dressed_r - r_combine(R_AIR, 0.405)) < 1e-9

    cold_naked = compute_temperature(ground_heat=-1.5, nearby_heat=0.0, clothing_r=naked_r)
    cold_dressed = compute_temperature(ground_heat=-1.5, nearby_heat=0.0, clothing_r=dressed_r)
    assert cold_dressed > cold_naked
    assert compute_hunger_rate_multiplier(0.5) == 1.0
    assert compute_hunger_rate_multiplier(cold_naked) > compute_hunger_rate_multiplier(cold_dressed)


def test_eat_and_yum_chain_bonus() -> None:
    """Match OneLife/server/server.cpp:8301-8320."""
    corn = _food_obj(1114, "Corn", 6)
    potato = _food_obj(1148, "Potato", 12)
    popcorn = _food_obj(1121, "Popcorn", 1)

    # First distinct food: yummy, chain 0 => +0 YUM bonus
    r1 = evaluate_eat(corn, current_food=2, max_food=20, yum_bonus=0, eaten_food_ids=frozenset())
    assert r1.ate is True and r1.was_yummy is True and r1.was_meh is False
    assert r1.new_food == 8 and r1.new_yum_bonus == 0 and r1.new_yum_chain == 0

    # Repeat same food: Meh penalty (-1 food, min 1) + chain reset
    r2 = evaluate_eat(
        corn, current_food=8, max_food=20, yum_bonus=0, eaten_food_ids=r1.new_eaten_food_ids
    )
    assert r2.was_yummy is False and r2.was_meh is True
    assert r2.new_food == 13 and r2.new_yum_bonus == 0 and r2.new_yum_chain == 0

    # Second distinct food: yummy, linear +1 YUM bonus (chain 1)
    r3 = evaluate_eat(
        potato, current_food=5, max_food=20, yum_bonus=0, eaten_food_ids=r2.new_eaten_food_ids
    )
    assert r3.was_yummy is True and r3.was_meh is False
    assert r3.new_food == 17 and r3.new_yum_bonus == 1 and r3.new_yum_chain == 1

    # Third distinct food: yummy, linear +1 YUM bonus (total 2, chain 2)
    r4 = evaluate_eat(
        popcorn,
        current_food=17,
        max_food=20,
        yum_bonus=1,
        eaten_food_ids=r3.new_eaten_food_ids,
        yum_chain=r3.new_yum_chain,
    )
    assert r4.was_yummy is True and r4.was_meh is False
    assert r4.new_food == 18 and r4.new_yum_bonus == 3 and r4.new_yum_chain == 2


def test_step_physiology_yum_buffer_starvation_and_old_age() -> None:
    """Verify YUM bonus drains before food and starvation/old-age trigger cleanly."""
    # 15s at neutral temp drains 1 point: yum_bonus 1 -> 0, food stays 5
    s1 = step_physiology(
        age=20.0,
        food=5,
        yum_bonus=1,
        hunger_acc_sec=0.0,
        dt_sec=15.0,
        ground_heat=0.0,
        nearby_heat=0.0,
        clothing_r=R_AIR,
    )
    assert s1.new_yum_bonus == 0 and s1.new_food == 5 and s1.death_reason is None

    # Another 15s drains food 1 -> 0 => starvation
    s2 = step_physiology(
        age=20.0,
        food=1,
        yum_bonus=0,
        hunger_acc_sec=0.0,
        dt_sec=15.0,
        ground_heat=0.0,
        nearby_heat=0.0,
        clothing_r=R_AIR,
    )
    assert s2.new_food == 0 and s2.death_reason == "starvation"

    # Age reaching 60.0 => old_age
    s3 = step_physiology(
        age=59.5,
        food=10,
        yum_bonus=0,
        hunger_acc_sec=0.0,
        dt_sec=30.0,
        ground_heat=0.0,
        nearby_heat=0.0,
        clothing_r=R_AIR,
    )
    assert s3.new_age == FORCE_DEATH_AGE and s3.death_reason == "old_age"


def test_tick_engine_aoi_deduplicates_newly_entered_chunk_delta(tmp_path: Path) -> None:
    """When a player enters a new chunk and mutates it in the same tick, emit 1 ChunkDeltaBatch."""
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="aoi-dedup",
        objects={31: _food_obj(31, "Berry", 2)},
        categories={1: CategoryDef(1, False, False, (31,), (0.0,))},
        transitions=(),
        ground_heat={},
    )
    worker = PersistenceWorker(tmp_path / "dedup.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    try:
        engine = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: 100.0,
        )
        engine.grid.set_tile(64, 0, engine.grid.get_tile(64, 0).__class__(object_id=31))
        ent, _ = engine.spawn_player_session(1, "mover")
        ent.x = 62

        # Move into chunk (2, 0) [x=64] and pick up tile (64, 0) in the same tick
        engine.enqueue_command(1, PlayerMove(seq=1, target_x=64, target_y=0))
        engine.enqueue_command(1, TileAction(seq=2, action="pickup", x=64, y=0))
        bcast = engine.step_once()

        chunk_batches = [
            msg
            for raw in bcast.per_session_packets[1]
            if isinstance((msg := decode_server_msg(raw)), ChunkDeltaBatch)
            and msg.chunk_x == 2
            and msg.chunk_y == 0
        ]
        assert len(chunk_batches) == 1
    finally:
        worker.shutdown_and_flush()


def test_evaluate_eat_rejects_full_and_normalizes_use_dummy_yum() -> None:
    """Match OneLife/server/server.cpp:28878 (full) and 8229-8231 (useDummy YUM)."""
    corn = _food_obj(1114, "Corn", 6)
    full = evaluate_eat(corn, current_food=20, max_food=20, yum_bonus=0, eaten_food_ids=frozenset())
    assert full.ate is False and full.new_food == 20 and full.new_yum_bonus == 0

    pie_bite_1 = msgspec.structs.replace(corn, id=5001, is_use_dummy=True, use_dummy_parent=5000)
    pie_bite_2 = msgspec.structs.replace(corn, id=5002, is_use_dummy=True, use_dummy_parent=5000)
    r1 = evaluate_eat(
        pie_bite_1, current_food=2, max_food=20, yum_bonus=0, eaten_food_ids=frozenset()
    )
    r2 = evaluate_eat(
        pie_bite_2,
        current_food=8,
        max_food=20,
        yum_bonus=r1.new_yum_bonus,
        eaten_food_ids=r1.new_eaten_food_ids,
    )
    assert r1.was_yummy is True
    assert r2.was_yummy is False
    assert r2.new_eaten_food_ids == frozenset({5000})


def test_step_kernel_food_residual_timer_preservation_and_baby_eat_block() -> None:
    """Verify _consume_held_food_id, unchanged use timer preservation, and baby eat block."""
    from onelife_schema import TransitionRule
    from onelife_server.core.step_kernel import (
        PlayerSnapshot,
        SimInputCommand,
        evaluate_tick_commands,
    )
    from onelife_server.core.transition_engine import build_transition_index

    corn = _food_obj(1114, "Corn", 4)
    campfire = msgspec.structs.replace(_food_obj(99, "Campfire", 0), permanent=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="kernel-2b25",
        objects={1114: corn, 99: campfire, 34: _food_obj(34, "Tool", 0)},
        categories={1: CategoryDef(1, False, False, (1114,), (0.0,))},
        transitions=(
            # Ground-placement rule (new_target=1114 > 0) must NOT be treated as eat residual!
            TransitionRule(
                actor=1114,
                target=-1,
                new_actor=0,
                new_target=1114,
                auto_decay_seconds=0,
                epoch_auto_decay=0,
                actor_min_use_fraction=0.0,
                target_min_use_fraction=0.0,
                reverse_use_actor=False,
                reverse_use_target=False,
                no_use_actor=False,
                no_use_target=False,
                last_use_actor=False,
                last_use_target=False,
                move=0,
                desired_move_dist=0,
            ),
            # Use rule that leaves target unchanged (99 -> 99) must NOT emit TileChangedDelta
            TransitionRule(
                actor=34,
                target=99,
                new_actor=0,
                new_target=99,
                auto_decay_seconds=0,
                epoch_auto_decay=0,
                actor_min_use_fraction=0.0,
                target_min_use_fraction=0.0,
                reverse_use_actor=False,
                reverse_use_target=False,
                no_use_actor=False,
                no_use_target=False,
                last_use_actor=False,
                last_use_target=False,
                move=0,
                desired_move_dist=0,
            ),
            TransitionRule(
                actor=-1,
                target=99,
                new_actor=0,
                new_target=0,
                auto_decay_seconds=30,
                epoch_auto_decay=0,
                actor_min_use_fraction=0.0,
                target_min_use_fraction=0.0,
                reverse_use_actor=False,
                reverse_use_target=False,
                no_use_actor=False,
                no_use_target=False,
                last_use_actor=False,
                last_use_target=False,
                move=0,
                desired_move_dist=0,
            ),
        ),
        ground_heat={},
    )
    idx = build_transition_index(bundle.transitions)

    # 1. Baby (age 1.0) cannot eat or feed
    baby = PlayerSnapshot(
        entity_id=1, x=0, y=0, facing=1, held_object_id=1114, age=1.0, food=2, max_food=5
    )
    d_baby = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="eat", x=0, y=0)),),
        players={1: baby},
        tiles={},
        world_objects=bundle.objects,
        now_ms=1000,
        transition_index=idx,
        world_bundle=bundle,
    )
    assert len(d_baby.food_changes) == 0

    # 2. Adult eat clears held_object_id even with ground-placement (1114, -1) rule
    adult = PlayerSnapshot(
        entity_id=2, x=0, y=0, facing=1, held_object_id=1114, age=20.0, food=5, max_food=20
    )
    d_eat = evaluate_tick_commands(
        commands=(SimInputCommand(2, 2, TileAction(seq=1, action="eat", x=0, y=0)),),
        players={2: adult},
        tiles={},
        world_objects=bundle.objects,
        now_ms=1000,
        transition_index=idx,
        world_bundle=bundle,
    )
    assert d_eat.food_changes[0].new_food == 9
    assert d_eat.held_changes[0].new_held_object_id == 0

    # 3. Use leaving target unchanged (99 -> 99) does NOT emit TileChangedDelta
    tool_user = PlayerSnapshot(entity_id=3, x=0, y=0, facing=1, held_object_id=34, age=20.0)
    d_use = evaluate_tick_commands(
        commands=(SimInputCommand(3, 3, TileAction(seq=1, action="use", x=1, y=0)),),
        players={3: tool_user},
        tiles={(1, 0): TileSnapshot(99)},
        world_objects=bundle.objects,
        now_ms=1000,
        transition_index=idx,
        world_bundle=bundle,
    )
    assert len(d_use.tile_changes) == 0
    assert d_use.held_changes[0].new_held_object_id == 0


def test_tick_engine_heat_starvation_held_drop_and_age_broadcast(tmp_path: Path) -> None:
    """Verify nearby heat, integer age EntityDeltaBatch, and starvation held drop + grave."""
    fire = msgspec.structs.replace(_food_obj(99, "Campfire", 0), permanent=True, heat_value=10)
    grave = msgspec.structs.replace(_food_obj(87, "Grave", 0), permanent=True, death_marker=True)
    stone = _food_obj(33, "Stone", 0)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="heat-starve",
        objects={33: stone, 87: grave, 99: fire},
        categories={1: CategoryDef(1, False, False, (33,), (0.0,))},
        transitions=(),
        ground_heat={0: -1.0},
    )
    worker = PersistenceWorker(tmp_path / "heat.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    worker_cold = PersistenceWorker(tmp_path / "cold.sqlite", flush_interval_sec=5.0)
    persisted_cold = worker_cold.start()
    clk = [1000.0]
    try:
        engine = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        engine_cold = TickEngine(
            world_bundle=bundle,
            persistence=worker_cold,
            persisted_chunks=persisted_cold,
            clock_fn=lambda: clk[0],
        )
        engine.grid.set_tile(1, 0, engine.grid.get_tile(1, 0).__class__(object_id=99))
        bystander, _ = engine.spawn_player_session(2, "bystander")
        bystander.food = 100
        ent, _ = engine.spawn_player_session(1, "eve")
        ent_cold, _ = engine_cold.spawn_player_session(1, "eve_cold")
        ent.held_object_id, ent.age, ent.max_food, ent.food = 33, 14.0, 18, 18
        ent_cold.age, ent_cold.max_food, ent_cold.food = 14.0, 18, 18
        bcast_init = engine.step_once()  # initialize _last_tick_ms at 1000.0 & broadcast spawn
        assert any(
            isinstance(msg := decode_server_msg(r), EntityDeltaBatch)
            and any(d.entity_id == ent.entity_id for d in msg.entities)
            for r in bcast_init.per_session_packets.get(2, ())
        )
        engine_cold.step_once()

        # Advance 60s (1 year): crosses integer year AND warms near campfire vs cold!
        clk[0] = 1060.0
        bcast = engine.step_once()
        engine_cold.step_once()
        assert ent.temperature > ent_cold.temperature
        assert any(
            isinstance(msg := decode_server_msg(r), EntityDeltaBatch)
            and any(d.entity_id == ent.entity_id for d in msg.entities)
            for r in bcast.per_session_packets.get(2, ())
        )

        # Now starve eve
        ent.food = 1
        clk[0] = 1080.0
        bcast_death = engine.step_once()
        assert 1 in bcast_death.disconnect_session_ids
        assert any(
            isinstance(decode_server_msg(r), DeathSummary)
            for r in bcast_death.per_session_packets[1]
        )
        # Held stone (33) and Grave (87) both placed without evaporation
        placed = {engine.grid.get_tile(x, y).object_id for x in range(-1, 2) for y in range(-1, 2)}
        assert 33 in placed and 87 in placed
    finally:
        worker.shutdown_and_flush()
        worker_cold.shutdown_and_flush()
