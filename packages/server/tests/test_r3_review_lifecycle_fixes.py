"""R3 Track C review fixes: lifecycle, property, social commands, and persistence."""

from __future__ import annotations

import json
from pathlib import Path

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_schema import load_initial_world_state, open_wal_connection
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lifecycle_ops_death import settle_player_death
from onelife_server.world.property_ops_chat import handle_property_chat
from onelife_server.world.property_ops_manager import PropertyManager
from onelife_server.world.property_ops_models import DEFAULT_RENEWED_TTL_MS, DEFAULT_SHAKY_TTL_MS
from onelife_server.world.social_ops import SocialManager
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.tick_engine_step import PROPERTY_PRUNE_INTERVAL_TICKS
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_property_ownership_helpers import obj as make_obj
from packages.server.tests.test_property_ownership_helpers import rule as make_rule

FENCE_OID, SHAKY_FENCE_OID, RENEWED_FENCE_OID = 2959, 2982, 3093
WALL_OID, GRAVE_OID, ROCK_OID, BERRY_OID, HAT_OID = 500, 87, 31, 33, 34
HOLDABLE_DECAY_OID, UNHOLDABLE_RESULT_OID = 601, 602


def _obj(oid: int, name: str, **kw: object) -> ServerObjectDef:
    return msgspec.structs.replace(make_obj(oid, name), **kw)  # type: ignore[arg-type]


def _prop_objs() -> dict[int, ServerObjectDef]:
    return {
        19: _obj(19, "Eve", is_person=True),
        FENCE_OID: _obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True),
        SHAKY_FENCE_OID: _obj(
            SHAKY_FENCE_OID, "Shaky Property Fence", permanent=True, blocks_walking=True
        ),
        RENEWED_FENCE_OID: _obj(
            RENEWED_FENCE_OID, "Renewed Property Fence", permanent=True, blocks_walking=True
        ),
    }


def _bundle(
    objs: dict[int, ServerObjectDef], rules: tuple[TransitionRule, ...] = ()
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="test",
        objects=objs,
        transitions=rules,
        categories={},
        ground_heat={0: 0.5},
    )


def _build_ring(
    pm: PropertyManager,
    grid: ChunkGrid,
    owner: PlayerEntity,
    objs: dict[int, ServerObjectDef],
    bounds: tuple[int, int, int, int] = (0, 0, 4, 4),
    now_ms: int = 1_000,
) -> None:
    x0, y0, x1, y1 = bounds
    for x, y in [(x, y) for x in range(x0, x1 + 1) for y in (y0, y1)] + [
        (x, y) for y in range(y0 + 1, y1) for x in (x0, x1)
    ]:
        grid.set_tile(x, y, TileState(object_id=FENCE_OID))
        pm.claim_tile(
            x, y, owner, object_id=FENCE_OID, world_objects=objs, now_ms=now_ms, grid=grid
        )


def _grid0() -> ChunkGrid:
    g = ChunkGrid()
    g.ensure_chunk((0, 0))
    return g


def _load_claims(db_path: Path):
    conn = open_wal_connection(db_path)
    try:
        return load_initial_world_state(conn, eager_load_chunks=False).property_claims
    finally:
        conn.close()


def test_p1_1_inherited_claim_persists_heir_ancestors_across_sqlite_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "p1_1.sqlite"
    objs = _prop_objs()
    grid = _grid0()
    ents = EntityTable()
    grandma = ents.spawn_player(1, "grandma", x=0, y=1, age=50.0, soul_id="grandma_soul")
    mother = ents.spawn_player(
        2,
        "mother",
        x=0,
        y=2,
        age=30.0,
        mother_entity_id=grandma.entity_id,
        lineage_eve_id=grandma.entity_id,
        ancestor_ids=(grandma.entity_id,),
        soul_id="mother_soul",
    )
    heir = ents.spawn_player(
        3,
        "heir",
        x=0,
        y=3,
        age=14.0,
        mother_entity_id=mother.entity_id,
        lineage_eve_id=grandma.entity_id,
        ancestor_ids=(mother.entity_id, grandma.entity_id),
        soul_id="heir_soul",
    )
    stranger = ents.spawn_player(4, "stranger", x=5, y=5, age=20.0, soul_id="stranger_soul")
    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    try:
        pm = PropertyManager()
        pm.bind_persistence(
            upsert_fn=worker.enqueue_property_claim,
            delete_fn=worker.enqueue_property_claim_delete,
        )
        grid.set_tile(0, 0, TileState(object_id=FENCE_OID))
        pm.claim_tile(
            0, 0, mother, object_id=FENCE_OID, world_objects=objs, now_ms=1_000, grid=grid
        )
        chosen = pm.handle_owner_death(mother, ents, now_ms=2_000)
        assert chosen is not None and chosen.entity_id == heir.entity_id
    finally:
        worker.shutdown_and_flush()
    rows = _load_claims(db_path)
    assert len(rows) == 1 and rows[0].owner_entity_id == heir.entity_id
    persisted_anc = json.loads(rows[0].owner_ancestor_ids_json)
    assert mother.entity_id in persisted_anc and grandma.entity_id in persisted_anc
    pm_restarted = PropertyManager()
    pm_restarted.load_persisted(rows)
    rec = pm_restarted.get_record(0, 0)
    assert rec is not None
    assert pm_restarted.is_authorized(rec, grandma, now_ms=3_000)
    assert pm_restarted.is_authorized(rec, mother, now_ms=3_000)
    assert not pm_restarted.is_authorized(rec, stranger, now_ms=3_000)


def test_p1_2_reincarnation_grace_clear_respects_unloaded_shaky_and_renewed() -> None:
    objs = _prop_objs()
    grid = _grid0()
    ents = EntityTable()
    owner = ents.spawn_player(1, "owner", x=0, y=1, age=20.0, soul_id="reinc_acc")
    pm = PropertyManager()
    for x, oid in ((0, FENCE_OID), (1, SHAKY_FENCE_OID), (2, RENEWED_FENCE_OID)):
        grid.set_tile(x, 0, TileState(object_id=oid))
    solid = pm.claim_tile(
        0, 0, owner, object_id=FENCE_OID, world_objects=objs, now_ms=1_000, grid=grid
    )
    shaky = pm.claim_tile(
        1, 0, owner, object_id=SHAKY_FENCE_OID, world_objects=objs, now_ms=1_000, grid=grid
    )
    renewed = pm.claim_tile(
        2, 0, owner, object_id=RENEWED_FENCE_OID, world_objects=objs, now_ms=1_000, grid=grid
    )
    unloaded = pm.claim_tile(
        100, 0, owner, object_id=SHAKY_FENCE_OID, world_objects=objs, now_ms=1_000, grid=None
    )
    pm.handle_owner_death(owner, ents, now_ms=2_000, grace_ms=600_000)
    grace = 602_000
    assert {solid.expires_ms, shaky.expires_ms, renewed.expires_ms, unloaded.expires_ms} == {grace}
    reborn = ents.spawn_player(2, "reborn", x=0, y=2, age=14.0, soul_id="reinc_acc")
    assert pm.clear_account_grace_expiry(reborn, now_ms=5_000, grid=grid, world_objects=objs) == 2
    assert (solid.expires_ms, shaky.expires_ms, unloaded.expires_ms) == (0, grace, grace)
    assert renewed.expires_ms == 5_000 + DEFAULT_RENEWED_TTL_MS
    assert pm.clear_account_grace_expiry(reborn, now_ms=6_000, grid=None) >= 1
    assert unloaded.expires_ms == 0


def test_p1_3_tick_engine_player_item_decay_respects_property_protection(tmp_path: Path) -> None:
    objs = {
        **_prop_objs(),
        ROCK_OID: _obj(ROCK_OID, "Stone", permanent=False, blocks_walking=False),
        HOLDABLE_DECAY_OID: _obj(HOLDABLE_DECAY_OID, "Hot Pot", permanent=False),
        UNHOLDABLE_RESULT_OID: _obj(
            UNHOLDABLE_RESULT_OID, "Cooling Kiln", permanent=True, blocks_walking=False
        ),
    }
    decay_rule = msgspec.structs.replace(
        make_rule(-1, HOLDABLE_DECAY_OID, 0, UNHOLDABLE_RESULT_OID),
        auto_decay_seconds=5,
        source_kind="decay",
    )
    worker = PersistenceWorker(tmp_path / "p1_3.sqlite", flush_interval_sec=5.0)
    worker.start()
    try:
        engine = TickEngine(
            world_bundle=_bundle(objs, (decay_rule,)),
            persistence=worker,
            rng_seed=11,
            clock_fn=lambda: 10.0,
        )
        owner, _ = engine.spawn_player_session(1, "owner", soul_id="owner_p13")
        stranger, _ = engine.spawn_player_session(2, "stranger", soul_id="stranger_p13")
        engine.grid.ensure_chunk((0, 0))
        for y in range(-2, 8):
            for x in range(-2, 8):
                engine.grid.set_tile(x, y, TileState(object_id=0))
        _build_ring(engine.property_manager, engine.grid, owner, objs, now_ms=10_000)
        stranger.x, stranger.y = 5, 2
        engine.grid.set_tile(5, 2, TileState(object_id=ROCK_OID))
        stranger.held_object_id = HOLDABLE_DECAY_OID
        stranger.held_decay_eta_ms = 10_000
        engine.step_once()
        assert all(
            engine.grid.get_tile(ix, iy).object_id == 0 for iy in range(1, 4) for ix in range(1, 4)
        )
        outside = [
            (x, y)
            for y in range(-2, 8)
            for x in range(5, 8)
            if engine.grid.get_tile(x, y).object_id == UNHOLDABLE_RESULT_OID
        ]
        assert len(outside) == 1
    finally:
        worker.shutdown_and_flush()


def test_p1_4_death_drops_and_grave_do_not_cross_walls_into_locked_property() -> None:
    objs = {
        **_prop_objs(),
        WALL_OID: _obj(WALL_OID, "Stone Wall", permanent=True, blocks_walking=True),
        ROCK_OID: _obj(ROCK_OID, "Stone", permanent=False, blocks_walking=False),
        BERRY_OID: _obj(BERRY_OID, "Berry", permanent=False, blocks_walking=False),
        HAT_OID: _obj(HAT_OID, "Hat", permanent=False, blocks_walking=False, clothing="h"),
        GRAVE_OID: _obj(GRAVE_OID, "Fresh Grave", permanent=True, blocks_walking=False),
    }
    grid = _grid0()
    ents = EntityTable()
    owner = ents.spawn_player(1, "owner", x=2, y=2, age=25.0, soul_id="owner_p14")
    stranger = ents.spawn_player(2, "stranger", x=5, y=2, age=25.0, soul_id="stranger_p14")
    pm = PropertyManager()
    _build_ring(pm, grid, owner, objs, now_ms=1_000)
    for ty in (1, 2, 3):
        grid.set_tile(5, ty, TileState(object_id=ROCK_OID))
    stranger.held_object_id = BERRY_OID
    stranger.clothing_slots["h"] = HAT_OID
    wheel = DecayTimingWheel()
    tidx = build_transition_index(())
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    per_session: dict[int, list[bytes]] = {}

    def _schedule(gx: int, gy: int, oid: int, _ts: int) -> int:
        grid.set_tile(gx, gy, TileState(object_id=oid))
        return 0

    settle_player_death(
        stranger,
        death_reason="starvation",
        entities=ents,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=_bundle(objs),
        epoch_seconds=100,
        grave_object_id=GRAVE_OID,
        now_ms=2_000,
        schedule_tile_fn=_schedule,
        remove_session_fn=lambda _sid: None,
        changed_tiles_by_chunk=changed,
        phys_events=events,
        per_session=per_session,
        property_manager=pm,
    )
    assert all(grid.get_tile(ix, iy).object_id == 0 for iy in range(1, 4) for ix in range(1, 4))
    outside_oids = {
        grid.get_tile(x, y).object_id
        for y in range(-2, 8)
        for x in range(5, 10)
        if grid.get_tile(x, y).object_id in (BERRY_OID, HAT_OID, GRAVE_OID)
    }
    assert outside_oids == {BERRY_OID, HAT_OID, GRAVE_OID}
    # Backward compatibility: settle_player_death without property_manager still respects walls
    stranger2 = ents.spawn_player(3, "stranger2", x=2, y=10, age=25.0, soul_id="s2")
    for wx in range(0, 6):
        grid.set_tile(wx, 9, TileState(object_id=WALL_OID))
    grid.set_tile(2, 10, TileState(object_id=ROCK_OID))
    stranger2.held_object_id = BERRY_OID
    settle_player_death(
        stranger2,
        death_reason="old_age",
        entities=ents,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=_bundle(objs),
        epoch_seconds=100,
        grave_object_id=GRAVE_OID,
        now_ms=3_000,
        schedule_tile_fn=_schedule,
        remove_session_fn=lambda _sid: None,
        changed_tiles_by_chunk=changed,
        phys_events=events,
        per_session=per_session,
    )
    assert all(grid.get_tile(x, 8).object_id == 0 for x in range(0, 6))


def test_p2_1_grace_period_repair_inherits_expiry_instead_of_permanent() -> None:
    objs = _prop_objs()
    grid = _grid0()
    ents = EntityTable()
    owner = ents.spawn_player(1, "owner", x=2, y=2, age=25.0, soul_id="owner_p21")
    friend = ents.spawn_player(2, "friend", x=2, y=1, age=25.0, soul_id="friend_p21")
    pm = PropertyManager()
    _build_ring(pm, grid, owner, objs, now_ms=1_000)
    assert pm.trust_player(owner, friend, now_ms=1_000)[0] is True
    pm.handle_owner_death(owner, ents, now_ms=2_000, grace_ms=600_000)
    grace = 602_000
    grid.set_tile(2, 0, TileState(object_id=0))
    pm.on_tile_changed(
        2,
        0,
        old_oid=FENCE_OID,
        new_oid=0,
        actor=friend,
        world_objects=objs,
        now_ms=5_000,
        grid=grid,
    )
    grid.set_tile(2, 0, TileState(object_id=FENCE_OID))
    pm.on_tile_changed(
        2,
        0,
        old_oid=0,
        new_oid=FENCE_OID,
        actor=friend,
        world_objects=objs,
        now_ms=5_100,
        grid=grid,
    )
    rebuilt = pm.get_record(2, 0)
    assert rebuilt is not None and (rebuilt.owner_account_id, rebuilt.expires_ms) == (
        "owner_p21",
        grace,
    )
    grid.set_tile(2, 2, TileState(object_id=FENCE_OID))
    inner = pm.claim_tile(
        2, 2, friend, object_id=FENCE_OID, world_objects=objs, now_ms=5_200, grid=grid
    )
    assert inner.owner_account_id == "owner_p21" and inner.expires_ms == grace
    grid.set_tile(1, 1, TileState(object_id=RENEWED_FENCE_OID))
    renewed_inner = pm.claim_tile(
        1, 1, friend, object_id=RENEWED_FENCE_OID, world_objects=objs, now_ms=5_300, grid=grid
    )
    assert renewed_inner.expires_ms == grace
    owner2 = ents.spawn_player(3, "owner2", x=10, y=10, age=25.0, soul_id="owner2_p21")
    grid.set_tile(10, 10, TileState(object_id=RENEWED_FENCE_OID))
    pm.claim_tile(
        10, 10, owner2, object_id=RENEWED_FENCE_OID, world_objects=objs, now_ms=10_000, grid=grid
    )
    pm.trust_player(owner2, friend, now_ms=10_000)
    grid.set_tile(11, 10, TileState(object_id=SHAKY_FENCE_OID))
    shaky_adj = pm.claim_tile(
        11, 10, friend, object_id=SHAKY_FENCE_OID, world_objects=objs, now_ms=10_100, grid=grid
    )
    assert shaky_adj.owner_account_id == "owner2_p21"
    assert shaky_adj.expires_ms == 10_100 + DEFAULT_SHAKY_TTL_MS


def test_p2_2_prune_expired_claims_memory_sqlite_and_tick_engine(tmp_path: Path) -> None:
    db_path = tmp_path / "p2_2.sqlite"
    objs = _prop_objs()
    ents = EntityTable()
    owner = ents.spawn_player(1, "owner", x=0, y=0, age=20.0, soul_id="owner_p22")
    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    try:
        pm = PropertyManager()
        pm.bind_persistence(
            upsert_fn=worker.enqueue_property_claim,
            delete_fn=worker.enqueue_property_claim_delete,
        )
        for x, exp in ((0, 5_000), (1, 0), (2, 20_000)):
            pm.claim_tile(
                x, 0, owner, object_id=FENCE_OID, world_objects=objs, now_ms=1_000, expires_ms=exp
            )
        assert pm.prune_expired(10_000) == 1
        assert pm.claim_count() == 2 and pm.get_record(0, 0) is None
    finally:
        worker.shutdown_and_flush()
    rows = _load_claims(db_path)
    assert {(r.x, r.y) for r in rows} == {(1, 0), (2, 0)}
    worker2 = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker2.start()
    try:
        pm2 = PropertyManager()
        pm2.bind_persistence(
            upsert_fn=worker2.enqueue_property_claim,
            delete_fn=worker2.enqueue_property_claim_delete,
        )
        pm2.load_persisted(rows, now_ms=25_000)
        assert pm2.claim_count() == 1 and pm2.get_record(2, 0) is None
    finally:
        worker2.shutdown_and_flush()
    assert {(r.x, r.y) for r in _load_claims(db_path)} == {(1, 0)}
    worker3 = PersistenceWorker(tmp_path / "p2_2_eng.sqlite", flush_interval_sec=5.0)
    worker3.start()
    try:
        engine = TickEngine(
            world_bundle=_bundle(objs), persistence=worker3, rng_seed=3, clock_fn=lambda: 100.0
        )
        eve, _ = engine.spawn_player_session(1, "eve", soul_id="eve_p22")
        engine.property_manager.claim_tile(
            3, 3, eve, object_id=FENCE_OID, world_objects=objs, now_ms=1_000, expires_ms=50_000
        )
        engine._tick_count = PROPERTY_PRUNE_INTERVAL_TICKS - 1  # pyright: ignore[reportPrivateUsage]
        engine.step_once()
        assert engine.property_manager.claim_count() == 0
    finally:
        worker3.shutdown_and_flush()


def test_p2_3_duplicate_names_unrel_and_untrust_resolve_matching_partner() -> None:
    objs = _prop_objs()
    grid = _grid0()
    ents = EntityTable()
    actor = ents.spawn_player(1, "actor", x=0, y=0, age=25.0, soul_id="actor_p23")
    alice_first = ents.spawn_player(2, "alice1", x=1, y=0, age=25.0, soul_id="alice1_p23")
    alice_second = ents.spawn_player(3, "alice2", x=2, y=0, age=25.0, soul_id="alice2_p23")
    alice_first.character_name = alice_second.character_name = "ALICE"
    social = SocialManager()
    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []
    social._bonds[actor.entity_id] = {alice_second.entity_id: "bestie"}  # pyright: ignore[reportPrivateUsage]
    social._bonds[alice_second.entity_id] = {actor.entity_id: "bestie"}  # pyright: ignore[reportPrivateUsage]
    social.handle_command(
        actor,
        SocialCommand(op="unrel", target="ALICE"),
        ents,
        now_ms=2_000,
        per_session=per_session,
        append_events=append_events,
    )
    assert not social.are_bonded(actor.entity_id, alice_second.entity_id)
    pm = PropertyManager()
    grid.set_tile(0, 0, TileState(object_id=FENCE_OID))
    rec = pm.claim_tile(
        0, 0, actor, object_id=FENCE_OID, world_objects=objs, now_ms=1_000, grid=grid
    )
    assert pm.trust_player(actor, alice_second, now_ms=1_000)[0]
    assert pm.is_authorized(rec, alice_second, now_ms=1_500)
    assert not pm.is_authorized(rec, alice_first, now_ms=1_500)
    handled, reply = handle_property_chat(
        pm,
        actor,
        "/untrust ALICE",
        ents,
        grid,
        social._find_target,  # pyright: ignore[reportPrivateUsage]
        world_objects=objs,
        now_ms=2_000,
        per_session=per_session,
    )
    assert handled is True and reply is not None and "已撤销" in reply
    assert pm.is_authorized(rec, alice_second, now_ms=2_100) is False
