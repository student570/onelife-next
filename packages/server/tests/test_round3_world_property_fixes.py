"""Regression tests for Round 3 AI, monument deduplication, property TTL, and heal wrapper fixes."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops import AdvancedWorldState
from onelife_server.world.advanced_ops_hazards import try_heal_tile_action_impl
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.animal_motion_step import AnimalMotionTask
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.property_ops_manager import PropertyManager
from onelife_server.world.property_ops_models import (
    DEFAULT_HEIRLESS_GRACE_MS,
    DEFAULT_RENEWED_TTL_MS,
    DEFAULT_SHAKY_TTL_MS,
)
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.tick_engine_events import check_monuments_and_hazards
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_property_ownership_helpers import obj as make_obj
from packages.server.tests.test_property_ownership_helpers import rule as make_rule

FENCE_OID = 2959
SHAKY_FENCE_OID = 2982
RENEWED_FENCE_OID = 3093
STONE_OID = 33
BANDAGE_OID = 746


def _spawn(
    entities: EntityTable, sid: int, x: int = 0, y: int = 0, *, name: str = "P", soul_id: str = ""
) -> PlayerEntity:
    ent = entities.spawn_player(
        sid,
        f"id_{sid}",
        x=x,
        y=y,
        object_id=19,
        character_name=name,
        soul_id=soul_id or f"soul_{sid}",
    )
    ent.age = 20.0
    return ent


def _make_bundle(
    objects: dict[int, ServerObjectDef] | None = None,
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    objs: dict[int, ServerObjectDef] = {
        19: make_obj(19, "Female"),
        STONE_OID: make_obj(STONE_OID, "Stone"),
        FENCE_OID: make_obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True),
        SHAKY_FENCE_OID: make_obj(
            SHAKY_FENCE_OID, "Shaky Property Fence", permanent=True, blocks_walking=True
        ),
        RENEWED_FENCE_OID: make_obj(
            RENEWED_FENCE_OID, "Renewed Property Fence", permanent=True, blocks_walking=True
        ),
        BANDAGE_OID: make_obj(BANDAGE_OID, "Sterile Wool Pad"),
    }
    if objects:
        objs.update(objects)
    return ServerWorldBundle(
        SERVER_WORLD_SCHEMA_VERSION, 437, "round3-test", objs, {}, transitions, {0: 0.0}
    )


def _monument_obj(
    oid: int, name: str, *, call: bool = False, step: bool = False, done: bool = False
) -> ServerObjectDef:
    return msgspec.structs.replace(
        make_obj(oid, name, permanent=True),
        monument_call=call,
        monument_step=step,
        monument_done=done,
    )


# Issue 1 [P1]: Monument deduplication by coordinate + oid, clear on change, persist & reset


def test_monument_does_not_retrigger_on_metadata_floor_or_container_updates(
    tmp_path: Path,
) -> None:
    mon_call = _monument_obj(9101, "Monument Plaque", call=True)
    mon_step = _monument_obj(9102, "Monument Step", step=True)
    mon_done = _monument_obj(9103, "Monument Done", done=True)
    bundle = _make_bundle(
        objects={mon_call.id: mon_call, mon_step.id: mon_step, mon_done.id: mon_done}
    )
    worker = PersistenceWorker(tmp_path / "mon_dedup.sqlite", flush_interval_sec=5.0)
    worker.start()
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks={},
            rng_seed=1,
            clock_fn=lambda: 100.0,
        )
        eng.spawn_player_session(1, "p1", soul_id="s1")

        # 1. Initial monument_call at (5, 5) triggers once
        per_session: dict[int, list[bytes]] = {}
        changed: dict[ChunkCoord, list[TileDelta]] = {(0, 0): [TileDelta(5, 5, mon_call.id)]}
        check_monuments_and_hazards(
            eng,
            tile_changes=(),
            changed_tiles_by_chunk=changed,
            now_ms=100_000,
            per_session=per_session,
            dirty_entity_ids=set(),
        )
        assert eng._advanced.monument_calls == 1  # pyright: ignore[reportPrivateUsage]
        assert len(per_session.get(1, [])) == 1

        # 2. write_metadata, floor decay, and container put/take on same (5, 5) must NOT re-trigger
        eng.grid.set_tile(5, 5, TileState(object_id=mon_call.id))
        for delta in (
            TileDelta(5, 5, mon_call.id, metadata_id=1),
            TileDelta(5, 5, mon_call.id, floor_id=0),
            TileDelta(5, 5, mon_call.id, contained_ids=(STONE_OID,)),
        ):
            per_session.clear()
            check_monuments_and_hazards(
                eng,
                tile_changes=(),
                changed_tiles_by_chunk={(0, 0): [delta]},
                now_ms=101_000,
                per_session=per_session,
                dirty_entity_ids=set(),
            )
            assert eng._advanced.monument_calls == 1  # pyright: ignore[reportPrivateUsage]
            assert per_session == {}

        # 3. Advancing (5, 5) to mon_step triggers once, then re-emission is ignored
        per_session.clear()
        check_monuments_and_hazards(
            eng,
            tile_changes=(),
            changed_tiles_by_chunk={(0, 0): [TileDelta(5, 5, mon_step.id)]},
            now_ms=102_000,
            per_session=per_session,
            dirty_entity_ids=set(),
        )
        assert eng._advanced.monument_steps == 1  # pyright: ignore[reportPrivateUsage]
        assert len(per_session.get(1, [])) == 1

        per_session.clear()
        check_monuments_and_hazards(
            eng,
            tile_changes=(),
            changed_tiles_by_chunk={(0, 0): [TileDelta(5, 5, mon_step.id, metadata_id=2)]},
            now_ms=103_000,
            per_session=per_session,
            dirty_entity_ids=set(),
        )
        assert eng._advanced.monument_steps == 1  # pyright: ignore[reportPrivateUsage]
        assert per_session == {}

        # 4. Advancing (5, 5) to mon_done triggers once, then re-emission is ignored
        per_session.clear()
        check_monuments_and_hazards(
            eng,
            tile_changes=(),
            changed_tiles_by_chunk={(0, 0): [TileDelta(5, 5, mon_done.id)]},
            now_ms=104_000,
            per_session=per_session,
            dirty_entity_ids=set(),
        )
        assert len(per_session.get(1, [])) == 1

        per_session.clear()
        check_monuments_and_hazards(
            eng,
            tile_changes=(),
            changed_tiles_by_chunk={(0, 0): [TileDelta(5, 5, mon_done.id, floor_id=0)]},
            now_ms=105_000,
            per_session=per_session,
            dirty_entity_ids=set(),
        )
        assert per_session == {}
    finally:
        worker.shutdown_and_flush()


def test_monument_clears_on_removal_or_replacement_and_persists_across_reload_and_reset(
    tmp_path: Path,
) -> None:
    mon_call = _monument_obj(9101, "Monument Plaque", call=True)
    bundle = _make_bundle(objects={mon_call.id: mon_call})
    db_path = tmp_path / "mon_persist.sqlite"

    w1 = PersistenceWorker(db_path, flush_interval_sec=5.0)
    w1.start()
    try:
        eng1 = TickEngine(
            world_bundle=bundle,
            persistence=w1,
            persisted_chunks={},
            rng_seed=2,
            clock_fn=lambda: 100.0,
        )
        eng1.spawn_player_session(1, "p1", soul_id="s1")
        per_session: dict[int, list[bytes]] = {}
        check_monuments_and_hazards(
            eng1,
            tile_changes=(),
            changed_tiles_by_chunk={(0, 0): [TileDelta(8, 8, mon_call.id)]},
            now_ms=100_000,
            per_session=per_session,
            dirty_entity_ids=set(),
        )
        assert eng1._advanced.monument_calls == 1  # pyright: ignore[reportPrivateUsage]
        assert eng1._advanced.monument_tiles == {(8, 8): mon_call.id}  # pyright: ignore[reportPrivateUsage]
    finally:
        w1.shutdown_and_flush()

    # Reload into a fresh TickEngine: persisted monument_tiles prevents duplicate trigger
    w2 = PersistenceWorker(db_path, flush_interval_sec=5.0)
    w2.start()
    try:
        eng2 = TickEngine(
            world_bundle=bundle,
            persistence=w2,
            persisted_chunks={},
            rng_seed=2,
            clock_fn=lambda: 200.0,
        )
        eng2.spawn_player_session(1, "p1", soul_id="s1")
        assert eng2._advanced.monument_tiles == {(8, 8): mon_call.id}  # pyright: ignore[reportPrivateUsage]

        per_session = {}
        check_monuments_and_hazards(
            eng2,
            tile_changes=(),
            changed_tiles_by_chunk={(0, 0): [TileDelta(8, 8, mon_call.id, metadata_id=3)]},
            now_ms=200_000,
            per_session=per_session,
            dirty_entity_ids=set(),
        )
        assert eng2._advanced.monument_calls == 1  # pyright: ignore[reportPrivateUsage]
        assert per_session == {}

        # Clearing tile to 0 removes coordinate record so a new monument there triggers again
        check_monuments_and_hazards(
            eng2,
            tile_changes=(),
            changed_tiles_by_chunk={(0, 0): [TileDelta(8, 8, 0)]},
            now_ms=201_000,
            per_session={},
            dirty_entity_ids=set(),
        )
        assert (8, 8) not in eng2._advanced.monument_tiles  # pyright: ignore[reportPrivateUsage]

        per_session = {}
        check_monuments_and_hazards(
            eng2,
            tile_changes=(),
            changed_tiles_by_chunk={(0, 0): [TileDelta(8, 8, mon_call.id)]},
            now_ms=202_000,
            per_session=per_session,
            dirty_entity_ids=set(),
        )
        assert eng2._advanced.monument_calls == 2  # pyright: ignore[reportPrivateUsage]
        assert len(per_session.get(1, [])) == 1

        # Replacing with non-monument object also clears coordinate record
        check_monuments_and_hazards(
            eng2,
            tile_changes=(),
            changed_tiles_by_chunk={(0, 0): [TileDelta(8, 8, STONE_OID)]},
            now_ms=203_000,
            per_session={},
            dirty_entity_ids=set(),
        )
        assert (8, 8) not in eng2._advanced.monument_tiles  # pyright: ignore[reportPrivateUsage]

        # World meta reset clears monument_tiles & counters
        eng2._advanced.monument_tiles[(9, 9)] = mon_call.id  # pyright: ignore[reportPrivateUsage]
        eng2._advanced.load_world_meta({})  # pyright: ignore[reportPrivateUsage]
        assert eng2._advanced.monument_tiles == {}  # pyright: ignore[reportPrivateUsage]
        assert eng2._advanced.monument_calls == 0  # pyright: ignore[reportPrivateUsage]
    finally:
        w2.shutdown_and_flush()


# Issue 2 [P2]: animal_motion.step_all must not double-step an animal entering a due pos


def test_animal_motion_step_all_does_not_double_step_animal_entering_due_pos() -> None:
    animal_a = 620
    animal_b = 621
    bundle = _make_bundle(
        objects={
            animal_a: make_obj(animal_a, "Wolf", permanent=True),
            animal_b: make_obj(animal_b, "Rabbit", permanent=True),
        },
        transitions=(make_rule(animal_a, animal_b, 0, animal_a),),
    )
    t_idx = build_transition_index(bundle.transitions)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(1, 1, TileState(object_id=animal_a))
    grid.set_tile(2, 1, TileState(object_id=animal_b))

    am = AnimalMotionManager()
    # Both (1, 1) and (2, 1) are due at now_ms=1000; A moves onto (2, 1) first
    am._tasks[(1, 1)] = AnimalMotionTask(  # pyright: ignore[reportPrivateUsage]
        x=1,
        y=1,
        object_id=animal_a,
        path=[(2, 1), (3, 1)],
        step_duration_ms=200,
        next_step_at_ms=1000,
    )
    am._tasks[(2, 1)] = AnimalMotionTask(  # pyright: ignore[reportPrivateUsage]
        x=2,
        y=1,
        object_id=animal_b,
        path=[(2, 2)],
        step_duration_ms=200,
        next_step_at_ms=1000,
    )

    am.step_all(
        now_ms=1000,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=1,
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    # Animal A must advance only ONE tile to (2, 1), NOT double-step to (3, 1) in the same tick
    assert grid.get_tile(1, 1).object_id == 0
    assert grid.get_tile(2, 1).object_id == animal_a
    assert grid.get_tile(3, 1).object_id == 0
    assert am.has_task_at(2, 1)
    assert am._tasks[(2, 1)].next_step_at_ms == 1200  # pyright: ignore[reportPrivateUsage]

    # On the next due tick (now_ms=1200), Animal A advances to (3, 1)
    am.step_all(
        now_ms=1200,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=1,
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert grid.get_tile(2, 1).object_id == 0
    assert grid.get_tile(3, 1).object_id == animal_a
    assert not am.has_task_at(3, 1)


# Issue 3 [P2]: Shaky/temporary property tightens renewed 7d expiry without extending shorter grace


def test_property_shaky_transition_tightens_renewed_expiry_without_extending_shorter_grace() -> (
    None
):
    bundle = _make_bundle()
    entities = EntityTable()
    owner = _spawn(entities, sid=1, x=10, y=10, name="ALICE", soul_id="alice")
    upsert_mock = MagicMock()
    pm = PropertyManager()
    pm.bind_persistence(upsert_fn=upsert_mock, delete_fn=None)

    # 1. on_tile_decayed: renewed 7d -> shaky tightens expiry to now + DEFAULT_SHAKY_TTL_MS
    rec_decay = pm.claim_tile(
        10, 10, owner, object_id=RENEWED_FENCE_OID, world_objects=bundle.objects, now_ms=1000
    )
    assert rec_decay.expires_ms == 1000 + DEFAULT_RENEWED_TTL_MS
    upsert_mock.reset_mock()
    pm.on_tile_decayed(
        10,
        10,
        old_oid=RENEWED_FENCE_OID,
        new_oid=SHAKY_FENCE_OID,
        world_objects=bundle.objects,
        now_ms=5000,
    )
    assert rec_decay.expires_ms == 5000 + DEFAULT_SHAKY_TTL_MS
    assert upsert_mock.call_count == 1

    # 2. claim_tile (via on_tile_changed): renewed 7d fence -> shaky fence tightens expiry
    rec_claim = pm.claim_tile(
        11, 11, owner, object_id=RENEWED_FENCE_OID, world_objects=bundle.objects, now_ms=1000
    )
    assert rec_claim.expires_ms == 1000 + DEFAULT_RENEWED_TTL_MS
    pm.on_tile_changed(
        11,
        11,
        old_oid=RENEWED_FENCE_OID,
        new_oid=SHAKY_FENCE_OID,
        actor=owner,
        world_objects=bundle.objects,
        now_ms=6000,
    )
    assert rec_claim.expires_ms == 6000 + DEFAULT_SHAKY_TTL_MS

    # 3. Shorter heirless grace (10 min < 1h shaky TTL) is NOT extended on decay or claim_tile
    rec_grace = pm.claim_tile(
        12, 12, owner, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=1000
    )
    short_exp = 5000 + DEFAULT_HEIRLESS_GRACE_MS
    rec_grace.expires_ms = short_exp
    pm.on_tile_decayed(
        12,
        12,
        old_oid=FENCE_OID,
        new_oid=SHAKY_FENCE_OID,
        world_objects=bundle.objects,
        now_ms=5000,
    )
    assert rec_grace.expires_ms == short_exp
    pm.claim_tile(
        12, 12, owner, object_id=SHAKY_FENCE_OID, world_objects=bundle.objects, now_ms=5000
    )
    assert rec_grace.expires_ms == short_exp

    # 4. Solid permanent (expires_ms=0) decaying to shaky still sets shaky TTL
    rec_solid = pm.claim_tile(
        13, 13, owner, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=1000
    )
    assert rec_solid.expires_ms == 0
    pm.on_tile_decayed(
        13,
        13,
        old_oid=FENCE_OID,
        new_oid=SHAKY_FENCE_OID,
        world_objects=bundle.objects,
        now_ms=7000,
    )
    assert rec_solid.expires_ms == 7000 + DEFAULT_SHAKY_TTL_MS


# Issue 4 [P2]: AdvancedWorldState.try_heal_tile_action forwards epoch_seconds


def test_try_heal_tile_action_forwards_epoch_seconds() -> None:
    bundle = _make_bundle()
    entities = EntityTable()
    healer = _spawn(entities, sid=1, x=4, y=4, name="HEALER", soul_id="h1")
    healer.held_object_id = BANDAGE_OID
    healer.bleeding_until_ms = 50_000
    healer.bleed_lethal_at_ms = 50_000
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    t_idx = build_transition_index(())
    per_session: dict[int, list[bytes]] = {}
    state = AdvancedWorldState()

    with patch(
        "onelife_server.world.advanced_ops.try_heal_tile_action_impl",
        wraps=try_heal_tile_action_impl,
    ) as spy:
        handled, ok = state.try_heal_tile_action(
            healer,
            "use",
            4,
            4,
            entities,
            bundle.objects,
            now_ms=20_000,
            per_session=per_session,
            grid=grid,
            transition_index=t_idx,
            epoch_seconds=123,
        )
    assert handled is True
    assert ok is True
    assert healer.bleeding_until_ms == 0
    assert spy.call_count == 1
    assert spy.call_args.kwargs["epoch_seconds"] == 123
