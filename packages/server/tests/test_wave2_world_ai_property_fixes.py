"""Regression tests for Wave 2 world collision, animal AI, and property ownership fixes."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    PlayerMove,
    RoleLevel,
    ServerObjectDef,
    ServerWorldBundle,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    SimInputCommand,
    StepDeltas,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.animal_motion_step import AnimalMotionTask
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.delta_applier_snapshots import build_step_snapshots
from onelife_server.world.delta_applier_tiles import apply_tile_changes
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.property_ops_manager import PropertyManager
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_property_ownership_helpers import (
    make_independent_adult as _make_independent_adult,
)
from packages.server.tests.test_property_ownership_helpers import (
    obj as make_obj,
)
from packages.server.tests.test_property_ownership_helpers import (
    rule as make_rule,
)

FENCE_OID = 2959
GATE_CLOSED_OID = 2962
RICKETY_FENCE_OID = 2976
WALL_OID = 9001


def _spawn_player(
    entities: EntityTable,
    sid: int,
    x: int = 0,
    y: int = 0,
    *,
    name: str = "P",
    soul_id: str = "",
    role: RoleLevel = RoleLevel.PLAYER,
    mother_entity_id: int | None = None,
    lineage_eve_id: int = 1,
) -> PlayerEntity:
    ent = entities.spawn_player(
        session_id=sid,
        identifier=f"id_{sid}",
        x=x,
        y=y,
        object_id=19,
        character_name=name,
        soul_id=soul_id or f"soul_{sid}",
    )
    ent.role = role
    ent.mother_entity_id = mother_entity_id
    ent.lineage_eve_id = lineage_eve_id
    ent.age = 20.0
    return ent


def _make_bundle(
    objects: dict[int, ServerObjectDef] | None = None,
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    objs: dict[int, ServerObjectDef] = {
        FENCE_OID: make_obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True),
        GATE_CLOSED_OID: make_obj(
            GATE_CLOSED_OID, "Property Gate", permanent=True, blocks_walking=True
        ),
        RICKETY_FENCE_OID: make_obj(
            RICKETY_FENCE_OID, "Rickety Property Fence", permanent=True, blocks_walking=True
        ),
        WALL_OID: make_obj(WALL_OID, "Stone Wall", permanent=True, blocks_walking=True),
    }
    if objects:
        objs.update(objects)
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="wave2-test",
        objects=objs,
        categories={},
        transitions=transitions,
        ground_heat={0: 0.0},
    )


# ---------------------------------------------------------------------------
# Fix 1: Unloaded chunk collision bypass on PlayerMove
# ---------------------------------------------------------------------------


def test_build_step_snapshots_ensures_unloaded_chunks_on_move_path() -> None:
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    entities = EntityTable()
    player = _spawn_player(entities, sid=1, x=31, y=0)

    loaded_chunks: list[ChunkCoord] = []

    def ensure_chunk(cc: ChunkCoord) -> None:
        loaded_chunks.append(cc)
        grid.ensure_chunk(cc)
        if cc == (1, 0):
            grid.set_tile(32, 0, TileState(object_id=WALL_OID))

    cmds = (
        SimInputCommand(1, player.entity_id, PlayerMove(seq=1, target_x=34, target_y=0)),
        # Out-of-range move should NOT force chunk generation at far coordinates
        SimInputCommand(1, player.entity_id, PlayerMove(seq=2, target_x=9999, target_y=0)),
    )
    _, tiles_snap = build_step_snapshots(
        entities,
        grid,
        cmds,
        ensure_chunk_fn=ensure_chunk,
    )

    assert (1, 0) in loaded_chunks
    assert (312, 0) not in loaded_chunks
    assert tiles_snap[(32, 0)].object_id == WALL_OID


def test_tick_engine_step_blocks_move_into_unloaded_chunk_obstacle(tmp_path: Path) -> None:
    bundle = _make_bundle()
    db_path = tmp_path / "world_move.sqlite"
    seed_worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    seed_worker.start()
    seed_grid = ChunkGrid()
    seed_grid.ensure_chunk((1, 0))
    seed_grid.set_tile(32, 0, TileState(object_id=WALL_OID))
    raw_chunk = seed_grid.unload_chunk((1, 0))
    assert raw_chunk is not None
    seed_worker.enqueue_chunk_snapshot((1, 0), raw_chunk)
    seed_worker.shutdown_and_flush()

    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks={},
            rng_seed=42,
            clock_fn=lambda: 100.0,
        )
        assert not eng.grid.has_chunk((1, 0))

        ent, _ = eng.spawn_player_session(10, "walker", soul_id="soul-walker")
        _make_independent_adult(ent)
        ent.x, ent.y = 31, 0
        ent.last_move_ms = 0
        ent.move_budget_tiles = 10.0

        eng.enqueue_command(10, PlayerMove(seq=1, target_x=33, target_y=0))
        eng.step_once()

        assert eng.grid.has_chunk((1, 0))
        assert (ent.x, ent.y) == (31, 0)
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix 2: use/drop triggered animal motion passes collision rules & source_oid
# ---------------------------------------------------------------------------


def test_use_triggered_animal_motion_uses_collision_rule_and_source_oid() -> None:
    source_oid = 500
    moving_oid = 501
    target_oid = 502
    result_oid = 503

    collision_rule = make_rule(source_oid, target_oid, 0, result_oid)
    bundle = _make_bundle(
        objects={
            source_oid: make_obj(source_oid, "Sheep", permanent=True),
            moving_oid: make_obj(moving_oid, "Moving Sheep", permanent=True),
            target_oid: make_obj(target_oid, "Wheat", permanent=True),
            result_oid: make_obj(result_oid, "Fed Sheep", permanent=True),
        },
        transitions=(collision_rule,),
    )
    transition_index = build_transition_index(bundle.transitions)

    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(5, 5, TileState(object_id=source_oid))
    for tx, ty in ((6, 5), (4, 5), (5, 4), (5, 6)):
        grid.set_tile(tx, ty, TileState(object_id=target_oid))

    entities = EntityTable()
    timing_wheel = DecayTimingWheel()
    animal_motion = AnimalMotionManager()
    changed_tiles: dict[ChunkCoord, list[TileDelta]] = {}

    tc = TileChangedDelta(
        x=5,
        y=5,
        new_object_id=moving_oid,
        move_mode=6,
        desired_move_dist=1,
    )
    deltas = StepDeltas(
        moves=(),
        tile_changes=(tc,),
        held_changes=(),
        food_changes=(),
        clothing_changes=(),
        mount_changes=(),
        audit_events=(),
    )

    moved = apply_tile_changes(
        deltas=deltas,
        entities=entities,
        grid=grid,
        timing_wheel=timing_wheel,
        transition_index=transition_index,
        world_bundle=bundle,
        rng_seed=7,
        epoch_seconds=1,
        now_ms=1000,
        changed_tiles_by_chunk=changed_tiles,
        animal_motion=animal_motion,
    )

    assert (5, 5) in moved
    dest_x, dest_y = moved[(5, 5)]
    assert grid.get_tile(5, 5).object_id == 0
    assert grid.get_tile(dest_x, dest_y).object_id == result_oid


# ---------------------------------------------------------------------------
# Fix 3: Cross-chunk property enclosure with unloaded chunk & no None cache
# ---------------------------------------------------------------------------


def test_cross_chunk_enclosure_unloaded_chunk_and_no_false_negative_cache() -> None:
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.ensure_chunk((1, 0))

    entities = EntityTable()
    owner = _spawn_player(entities, sid=1, x=30, y=5, name="ALICE", soul_id="alice")
    pm = PropertyManager()

    # Closed 3x3 ring centered at (31, 5); east edge x=32 is in chunk (1, 0)
    ring_coords = [
        (30, 4),
        (31, 4),
        (32, 4),
        (30, 5),
        (32, 5),
        (30, 6),
        (31, 6),
        (32, 6),
    ]
    for rx, ry in ring_coords:
        grid.set_tile(rx, ry, TileState(object_id=FENCE_OID))
        pm.claim_tile(rx, ry, owner, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=1000)

    # Unload chunk (1, 0)
    grid.unload_chunk((1, 0))
    assert not grid.has_chunk((1, 0))

    # Persisted claim in unloaded chunk is conservatively active
    rec = pm.get_active_record(32, 5, now_ms=1000, grid=grid, world_objects=bundle.objects)
    assert rec is not None
    assert rec.owner_account_id == "alice"

    # Interior tile (31, 5) remains protected by closed ring across unloaded chunk
    enc = pm.find_enclosing_record(31, 5, grid, bundle.objects, now_ms=1000)
    assert enc is not None
    assert enc.owner_account_id == "alice"

    # Remove one fence in chunk (1, 0) so BFS escapes through unloaded chunk
    pm.remove_claim(32, 5)
    enc_open = pm.find_enclosing_record(31, 5, grid, bundle.objects, now_ms=1000)
    assert enc_open is None
    # Because BFS encountered unloaded chunk (1, 0), None MUST NOT be cached
    assert (31, 5) not in pm._enclosure_cache  # pyright: ignore[reportPrivateUsage]


# ---------------------------------------------------------------------------
# Fix 4: Same-tick TickPropertyGuard overlays local_tiles & skips stale cache
# ---------------------------------------------------------------------------


def test_tick_property_guard_overlays_local_tiles_and_skips_stale_cache() -> None:
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    entities = EntityTable()
    owner = _spawn_player(entities, sid=1, x=4, y=5, name="ALICE", soul_id="alice")
    stranger = _spawn_player(entities, sid=2, x=5, y=5, name="BOB", soul_id="bob")

    pm = PropertyManager()
    ring_coords = [
        (4, 4),
        (5, 4),
        (6, 4),
        (4, 5),
        (6, 5),
        (4, 6),
        (5, 6),
        (6, 6),
    ]
    for rx, ry in ring_coords:
        oid = GATE_CLOSED_OID if (rx, ry) == (6, 5) else FENCE_OID
        grid.set_tile(rx, ry, TileState(object_id=oid))
        pm.claim_tile(rx, ry, owner, object_id=oid, world_objects=bundle.objects, now_ms=1000)

    guard = pm.build_step_guard(
        entities=entities,
        grid=grid,
        world_objects=bundle.objects,
        now_ms=1000,
    )

    # Warm enclosure cache: stranger is denied inside (5, 5) and at gate (6, 5)
    assert guard.check_tile_action(stranger.entity_id, "pickup", 5, 5) is not None
    assert guard.can_pass_gate(stranger.entity_id, 6, 5) is False

    # Same tick: gate at (6, 5) is demolished in local_tiles (grid still has GATE_CLOSED_OID)
    broken_local = {(6, 5): TileSnapshot(object_id=0)}
    assert guard.can_pass_gate(stranger.entity_id, 6, 5, local_tiles=broken_local) is None
    assert (
        guard.check_tile_action(stranger.entity_id, "pickup", 6, 5, local_tiles=broken_local)
        is None
    )
    assert (
        guard.check_tile_action(stranger.entity_id, "pickup", 5, 5, local_tiles=broken_local)
        is None
    )

    # Same tick: gate degrades to rickety fence in local_tiles -> no longer active property
    degraded_local = {(6, 5): TileSnapshot(object_id=RICKETY_FENCE_OID)}
    assert guard.can_pass_gate(stranger.entity_id, 6, 5, local_tiles=degraded_local) is None
    assert (
        guard.check_tile_action(stranger.entity_id, "pickup", 5, 5, local_tiles=degraded_local)
        is None
    )


# ---------------------------------------------------------------------------
# Fix 5: Animal step_all syncs PropertyManager on tile object_id changes
# ---------------------------------------------------------------------------


def test_animal_motion_step_all_syncs_property_manager() -> None:
    animal_oid = 600
    collision_rule = make_rule(animal_oid, FENCE_OID, 0, animal_oid)
    bundle = _make_bundle(
        objects={animal_oid: make_obj(animal_oid, "Bear", permanent=True)},
        transitions=(collision_rule,),
    )
    transition_index = build_transition_index(bundle.transitions)

    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(1, 1, TileState(object_id=animal_oid))
    grid.set_tile(2, 1, TileState(object_id=FENCE_OID))

    entities = EntityTable()
    owner = _spawn_player(entities, sid=1, x=0, y=0, name="ALICE", soul_id="alice")
    pm = PropertyManager()
    pm.claim_tile(2, 1, owner, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=1000)
    assert pm.get_record(2, 1) is not None

    animal_motion = AnimalMotionManager()
    task = AnimalMotionTask(
        x=1,
        y=1,
        object_id=animal_oid,
        path=[(2, 1)],
        step_duration_ms=100,
        next_step_at_ms=1000,
        ephemeral=False,
    )
    animal_motion._tasks[(1, 1)] = task  # pyright: ignore[reportPrivateUsage]

    changed_tiles: dict[ChunkCoord, list[TileDelta]] = {}
    decay_events: list[AuditEventDelta] = []
    animal_motion.step_all(
        now_ms=1100,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=transition_index,
        world_bundle=bundle,
        epoch_seconds=1,
        changed_tiles_by_chunk=changed_tiles,
        decay_events=decay_events,
        property_manager=pm,
    )

    assert grid.get_tile(2, 1).object_id == animal_oid
    assert pm.get_record(2, 1) is None


# ---------------------------------------------------------------------------
# Fix 6: ADMIN /prop release filters seed_coords & inheritance unifies trust
# ---------------------------------------------------------------------------


def test_admin_prop_release_only_releases_target_owner_not_neighbor() -> None:
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))

    entities = EntityTable()
    owner_a = _spawn_player(entities, sid=1, x=4, y=5, name="ALICE", soul_id="alice")
    owner_b = _spawn_player(entities, sid=2, x=7, y=5, name="BOB", soul_id="bob")
    admin = _spawn_player(
        entities, sid=3, x=5, y=5, name="ADMIN", soul_id="admin", role=RoleLevel.ADMIN
    )

    pm = PropertyManager()
    for rx, ry, owner in ((5, 5, owner_a), (4, 5, owner_a), (6, 5, owner_b)):
        grid.set_tile(rx, ry, TileState(object_id=FENCE_OID))
        pm.claim_tile(rx, ry, owner, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=1000)

    released = pm.release_nearby_property(admin, grid, bundle.objects, now_ms=1000)

    assert released == 2
    assert pm.get_record(5, 5) is None
    assert pm.get_record(4, 5) is None
    # Neighbor Owner B's fence at (6, 5) must NOT be deleted
    rec_b = pm.get_record(6, 5)
    assert rec_b is not None
    assert rec_b.owner_account_id == "bob"


def test_owner_death_inheritance_unifies_heir_and_inherited_trusted_lists() -> None:
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))

    entities = EntityTable()
    dead = _spawn_player(entities, sid=1, x=1, y=1, name="MOM", soul_id="mom", lineage_eve_id=1)
    heir = _spawn_player(
        entities,
        sid=2,
        x=10,
        y=10,
        name="KID",
        soul_id="kid",
        mother_entity_id=dead.entity_id,
        lineage_eve_id=1,
    )
    friend_a = _spawn_player(entities, sid=3, x=2, y=2, name="FA", soul_id="friend_a")
    friend_b = _spawn_player(entities, sid=4, x=3, y=3, name="FB", soul_id="friend_b")

    pm = PropertyManager()
    pm.claim_tile(1, 1, dead, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=1000)
    pm.trust_player(dead, friend_b, now_ms=1000)

    pm.claim_tile(10, 10, heir, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=1000)
    pm.trust_player(heir, friend_a, now_ms=1000)

    chosen_heir = pm.handle_owner_death(dead, entities, now_ms=2000)
    assert chosen_heir is heir

    rec_inherited = pm.get_record(1, 1)
    rec_existing = pm.get_record(10, 10)
    assert rec_inherited is not None and rec_existing is not None
    expected_accs = {"friend_a", "friend_b"}
    expected_eids = {friend_a.entity_id, friend_b.entity_id}
    assert rec_inherited.trusted_account_ids == expected_accs
    assert rec_existing.trusted_account_ids == expected_accs
    assert rec_inherited.trusted_entity_ids == expected_eids
    assert rec_existing.trusted_entity_ids == expected_eids

    # Subsequent new fence built by heir deterministically inherits the unified trusted set
    rec_new = pm.claim_tile(
        20, 20, heir, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=3000
    )
    assert rec_new.trusted_account_ids == expected_accs
    assert rec_new.trusted_entity_ids == expected_eids
