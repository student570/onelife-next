"""Regression tests for Wave-4 concurrency, overflow atomicity, and reconnect race fixes."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    EntityDeltaBatch,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TileDelta,
    decode_server_msg,
)
from onelife_server.core.step_kernel import (
    HeldChangedDelta,
    StepDeltas,
    TileChangedDelta,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.delta_applier import apply_step_deltas
from onelife_server.world.entities import EntityTable
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel


def _make_obj(
    oid: int,
    name: str,
    *,
    is_person: bool = False,
    rideable: bool = False,
    num_slots: int = 0,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=False,
        min_pickup_age=0,
        max_pickup_age=-1,
        containable=not rideable and not is_person,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=not is_person and not rideable,
        rideable=rideable,
        blocks_walking=False,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=0,
        speed_mult=1.5 if rideable else 1.0,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=num_slots,
        slot_size=1.0 if num_slots > 0 else 0.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=is_person,
        race=1 if is_person else 0,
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


def _make_bundle() -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="test_wave4_concurrency",
        objects={
            19: _make_obj(19, "Female001", is_person=True),
            33: _make_obj(33, "Stone"),
            34: _make_obj(34, "Sharp Stone"),
            35: _make_obj(35, "Basket", num_slots=3),
            36: _make_obj(36, "Berry"),
            50: _make_obj(50, "Horse", rideable=True),
        },
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )


def _make_engine(
    tmp_path: Path, *, reconnect_grace_ms: int = 0
) -> tuple[TickEngine, PersistenceWorker, list[float]]:
    bundle = _make_bundle()
    now = [1000.0]
    worker = PersistenceWorker(tmp_path / "world.sqlite", flush_interval_sec=0.5)
    worker.start()
    engine = TickEngine(
        world_bundle=bundle,
        persistence=worker,
        clock_fn=lambda: now[0],
        reconnect_grace_ms=reconnect_grace_ms,
    )
    return engine, worker, now


def _count_object_in_box(
    grid: ChunkGrid, cx: int, cy: int, radius: int, oid: int
) -> list[tuple[int, int, TileState]]:
    found: list[tuple[int, int, TileState]] = []
    for y in range(cy - radius, cy + radius + 1):
        for x in range(cx - radius, cx + radius + 1):
            st = grid.get_tile(x, y)
            if st.object_id == oid:
                found.append((x, y, st))
    return found


def test_p0_held_overflow_not_overwritten_by_same_tick_tile_change() -> None:
    """HeldChangedDelta overflow drop must not be overwritten by a same-tick TileChangedDelta."""
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    entities = EntityTable()
    timing_wheel = DecayTimingWheel()
    transition_index = build_transition_index(bundle.transitions)
    ent = entities.spawn_player(1, "alice", x=10, y=10)

    changed_tiles: dict[ChunkCoord, list[TileDelta]] = {}
    now_ms = 10_000
    overflow_eta = now_ms + 60_000
    deltas = StepDeltas(
        moves=(),
        tile_changes=(TileChangedDelta(x=10, y=10, new_object_id=34),),
        held_changes=(
            HeldChangedDelta(
                entity_id=ent.entity_id,
                new_held_object_id=0,
                overflow_drops=((35, overflow_eta, (36,), (now_ms + 30_000,)),),
            ),
        ),
        food_changes=(),
        clothing_changes=(),
        mount_changes=(),
        home_changes=(),
        carry_changes=(),
        combat_injuries=(),
        audit_events=(),
        system_hints=(),
    )

    apply_step_deltas(
        deltas=deltas,
        entities=entities,
        grid=grid,
        timing_wheel=timing_wheel,
        transition_index=transition_index,
        world_bundle=bundle,
        rng_seed=1,
        epoch_seconds=3600,
        now_ms=now_ms,
        changed_tiles_by_chunk=changed_tiles,
    )

    assert grid.get_tile(10, 10).object_id == 34
    baskets = _count_object_in_box(grid, 10, 10, 2, 35)
    assert len(baskets) == 1
    bx, by, bst = baskets[0]
    assert (bx, by) != (10, 10)
    assert bst.contained_ids == (36,)
    assert bst.decay_eta_ms == overflow_eta
    # Dirty tile broadcast must include both the tile change and the overflow drop
    all_deltas = [td for batch in changed_tiles.values() for td in batch]
    assert any(td.x == 10 and td.y == 10 and td.object_id == 34 for td in all_deltas)
    assert any(
        td.x == bx and td.y == by and td.object_id == 35 and td.contained_ids == (36,)
        for td in all_deltas
    )


def test_p0_tile_overflow_not_overwritten_by_later_same_tick_tile_change() -> None:
    """Earlier TileChangedDelta overflow must not be overwritten by a later TileChangedDelta."""
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    entities = EntityTable()
    timing_wheel = DecayTimingWheel()
    transition_index = build_transition_index(bundle.transitions)

    # Occupy all tiles around (10, 10) within radius 1 except (10, 9), which is the
    # first neighbor that find_nearest_empty_tile() visits when (10, 10) is occupied.
    for dy in range(-1, 2):
        for dx in range(-1, 2):
            if (dx, dy) not in ((0, 0), (0, -1)):
                grid.set_tile(10 + dx, 10 + dy, TileState(object_id=33))

    changed_tiles: dict[ChunkCoord, list[TileDelta]] = {}
    now_ms = 20_000
    deltas = StepDeltas(
        moves=(),
        tile_changes=(
            TileChangedDelta(
                x=10,
                y=10,
                new_object_id=33,
                overflow_drops=((36, now_ms + 50_000, (), ()),),
            ),
            # Second tile change in the same tick targets (10, 9)
            TileChangedDelta(x=10, y=9, new_object_id=34),
        ),
        held_changes=(),
        food_changes=(),
        clothing_changes=(),
        mount_changes=(),
        home_changes=(),
        carry_changes=(),
        combat_injuries=(),
        audit_events=(),
        system_hints=(),
    )

    apply_step_deltas(
        deltas=deltas,
        entities=entities,
        grid=grid,
        timing_wheel=timing_wheel,
        transition_index=transition_index,
        world_bundle=bundle,
        rng_seed=2,
        epoch_seconds=3600,
        now_ms=now_ms,
        changed_tiles_by_chunk=changed_tiles,
    )

    assert grid.get_tile(10, 10).object_id == 33
    assert grid.get_tile(10, 9).object_id == 34
    berries = _count_object_in_box(grid, 10, 10, 3, 36)
    assert len(berries) == 1
    fx, fy, fst = berries[0]
    assert (fx, fy) not in ((10, 10), (10, 9))
    assert fst.decay_eta_ms == now_ms + 50_000


def test_p1_grace_disconnect_marks_carry_peer_dirty_and_broadcasts(tmp_path: Path) -> None:
    """Releasing carry links during grace disconnect must mark peer dirty for broadcast."""
    engine, worker, now = _make_engine(tmp_path, reconnect_grace_ms=5000)
    try:
        mother, _ = engine.spawn_player_session(1, "mother", account_email="m@test.local")
        baby, _ = engine.spawn_player_session(2, "baby", account_email="b@test.local")
        mother.age = 20.0
        baby.age = 1.0
        mother.x, mother.y = 10, 10
        baby.x, baby.y = 10, 10
        mother.held_player_id = baby.entity_id
        baby.carried_by_entity_id = mother.entity_id

        # Flush initial dirty flags
        now[0] += 0.1
        engine.step_once()

        # Mother disconnects into grace period -> baby must be marked dirty and broadcast
        engine.handle_player_disconnect(1)
        assert baby.carried_by_entity_id == 0
        assert baby.entity_id in engine._pending_dirty_eids  # pyright: ignore[reportPrivateUsage]

        now[0] += 0.1
        bcast = engine.step_once()
        baby_packets = bcast.per_session_packets.get(2, [])
        decoded = [decode_server_msg(pkt) for pkt in baby_packets]
        entity_batches = [m for m in decoded if isinstance(m, EntityDeltaBatch)]
        assert any(
            snap.entity_id == baby.entity_id and snap.carried_by_entity_id == 0
            for batch in entity_batches
            for snap in batch.entities
        )

        # Re-attach mother, re-establish carry link, and test baby disconnecting into grace
        mother_re, _ = engine.spawn_player_session(3, "mother", account_email="m@test.local")
        assert mother_re.entity_id == mother.entity_id
        mother.held_player_id = baby.entity_id
        baby.carried_by_entity_id = mother.entity_id
        now[0] += 0.1
        engine.step_once()

        engine.handle_player_disconnect(2)
        assert mother.held_player_id == 0
        assert mother.entity_id in engine._pending_dirty_eids  # pyright: ignore[reportPrivateUsage]

        now[0] += 0.1
        bcast2 = engine.step_once()
        mother_packets = bcast2.per_session_packets.get(3, [])
        decoded2 = [decode_server_msg(pkt) for pkt in mother_packets]
        entity_batches2 = [m for m in decoded2 if isinstance(m, EntityDeltaBatch)]
        assert any(
            snap.entity_id == mother.entity_id and snap.held_player_id == 0
            for batch in entity_batches2
            for snap in batch.entities
        )
    finally:
        worker.shutdown_and_flush()


def test_p1_reconnect_after_grace_expiry_before_tick_cleans_detached_entity(
    tmp_path: Path,
) -> None:
    """Reconnecting after grace expiry (before tick sweep) must not leave duplicate entities."""
    engine, worker, now = _make_engine(tmp_path, reconnect_grace_ms=5000)
    try:
        old_ent, _ = engine.spawn_player_session(
            1, "player1", soul_id="soul-dup-1", account_email="dup@test.local"
        )
        old_ent.x, old_ent.y = 12, 12
        old_ent.held_object_id = 33
        old_eid = old_ent.entity_id
        engine.grid.ensure_chunk((0, 0))
        engine.grid.set_tile(12, 12, TileState(object_id=0))

        # Disconnect into grace period
        engine.handle_player_disconnect(1)
        assert engine.entities.get_by_entity_id(old_eid) is not None
        assert old_ent.session_id == 0

        # Advance clock past grace period WITHOUT stepping the engine
        now[0] += 6.0

        # Reconnect same account before expire_grace_disconnected() has run
        new_ent, _ = engine.spawn_player_session(
            2, "player1", soul_id="soul-dup-1", account_email="dup@test.local"
        )

        assert new_ent.entity_id != old_eid
        assert engine.entities.get_by_entity_id(old_eid) is None
        matching = [
            e
            for e in engine.entities.all_entities()
            if e.soul_id == "soul-dup-1" or e.account_email == "dup@test.local"
        ]
        assert len(matching) == 1
        assert matching[0].entity_id == new_ent.entity_id
        assert old_eid in engine._pending_removed_eids  # pyright: ignore[reportPrivateUsage]
        # Belongings from the expired detached entity must have dropped to the world
        stones = _count_object_in_box(engine.grid, 12, 12, 3, 33)
        assert len(stones) >= 1
    finally:
        worker.shutdown_and_flush()


def test_p2_mounted_player_cannot_pickup_baby(tmp_path: Path) -> None:
    """A mounted adult player must be rejected when attempting to pick up a baby."""
    engine, worker, now = _make_engine(tmp_path)
    try:
        rider, _ = engine.spawn_player_session(1, "rider")
        baby, _ = engine.spawn_player_session(2, "baby")
        rider.age = 20.0
        baby.age = 1.0
        rider.x, rider.y = 10, 10
        baby.x, baby.y = 11, 10
        rider.held_object_id = 0
        rider.held_player_id = 0
        rider.mounted_object_id = 50

        # Attempt baby pickup while mounted -> must be rejected
        assert engine.enqueue_command(1, TileAction(seq=1, action="pickup", x=11, y=10))
        now[0] += 0.1
        engine.step_once()
        assert rider.held_player_id == 0
        assert baby.carried_by_entity_id == 0

        # Dismount and retry -> baby pickup succeeds
        rider.mounted_object_id = 0
        assert engine.enqueue_command(1, TileAction(seq=2, action="pickup", x=11, y=10))
        now[0] += 0.1
        engine.step_once()
        assert rider.held_player_id == baby.entity_id
        assert baby.carried_by_entity_id == rider.entity_id
    finally:
        worker.shutdown_and_flush()
