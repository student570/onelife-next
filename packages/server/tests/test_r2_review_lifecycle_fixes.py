"""R2 Track C review fixes: physiology, lifecycle, social, and property ownership (F-01..F-11)."""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ChatEvent,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
    SocialUpdate,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.step_kernel import StepDeltas, TileChangedDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_schema import (
    PropertyClaimRow,
    load_initial_world_state,
    open_wal_connection,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops import AdvancedWorldState
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_drop import find_drop_tile
from onelife_server.world.decay_ops_player import process_player_item_decays
from onelife_server.world.delta_applier_tiles import apply_tile_changes
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lifecycle_ops_death import find_unblocked_release_tile
from onelife_server.world.property_ops_chat import format_property_info
from onelife_server.world.property_ops_manager import PropertyManager
from onelife_server.world.social_ops import SocialManager
from onelife_server.world.social_ops_commands import (
    _BOND_REASON_ZH,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.world.soul_ops import handle_say_or_self_name
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_property_ownership_helpers import obj as make_obj
from packages.server.tests.test_property_ownership_helpers import rule as make_rule

FENCE_OID = 2959
SHAKY_FENCE_OID = 2982
WALL_OID = 500


def _obj(oid: int, name: str, **kw: object) -> ServerObjectDef:
    return msgspec.structs.replace(make_obj(oid, name), **kw)  # type: ignore[arg-type]


def _decay_rule(target: int, new_target: int, decay_s: int = 5) -> TransitionRule:
    return msgspec.structs.replace(
        make_rule(-1, target, 0, new_target), auto_decay_seconds=decay_s, source_kind="decay"
    )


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
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    now_ms: int = 1_000,
) -> None:
    coords = [(x, y) for x in range(x0, x1 + 1) for y in (y0, y1)] + [
        (x, y) for y in range(y0 + 1, y1) for x in (x0, x1)
    ]
    for x, y in coords:
        grid.set_tile(x, y, TileState(object_id=FENCE_OID))
        pm.claim_tile(
            x, y, owner, object_id=FENCE_OID, world_objects=objs, now_ms=now_ms, grid=grid
        )


def test_f01_trusted_rebuild_outer_wall_preserves_enclosure_ownership() -> None:
    objs = {FENCE_OID: _obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True)}
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    ents = EntityTable()
    owner = ents.spawn_player(1, "owner", x=2, y=2, age=20.0, soul_id="owner_soul")
    trusted = ents.spawn_player(2, "friend", x=2, y=1, age=20.0, soul_id="friend_soul")
    stranger = ents.spawn_player(3, "stranger", x=6, y=2, age=20.0, soul_id="stranger_soul")

    pm = PropertyManager()
    _build_ring(pm, grid, owner, objs, 0, 0, 4, 4)
    assert pm.trust_player(owner, trusted, now_ms=1_000)[0] is True

    # Trusted player demolishes 1 wall tile (2, 0), breaking closure, then rebuilds it
    grid.set_tile(2, 0, TileState(object_id=0))
    pm.on_tile_changed(
        2,
        0,
        old_oid=FENCE_OID,
        new_oid=0,
        actor=trusted,
        world_objects=objs,
        now_ms=2_000,
        grid=grid,
    )
    assert pm.find_enclosing_record(2, 2, grid, objs, now_ms=2_000) is None

    grid.set_tile(2, 0, TileState(object_id=FENCE_OID))
    pm.on_tile_changed(
        2,
        0,
        old_oid=0,
        new_oid=FENCE_OID,
        actor=trusted,
        world_objects=objs,
        now_ms=2_100,
        grid=grid,
    )
    rebuilt = pm.get_record(2, 0)
    assert rebuilt is not None and rebuilt.owner_account_id == "owner_soul"
    enc = pm.find_enclosing_record(2, 2, grid, objs, now_ms=2_100)
    assert enc is not None and enc.owner_account_id == "owner_soul"
    assert pm.is_authorized(enc, stranger, now_ms=2_100, entities=ents) is False

    # Untrusted stranger building adjacent to owner's wall does NOT inherit owner's claim
    grid.set_tile(5, 2, TileState(object_id=FENCE_OID))
    s_rec = pm.claim_tile(
        5, 2, stranger, object_id=FENCE_OID, world_objects=objs, now_ms=2_200, grid=grid
    )
    assert s_rec.owner_account_id == "stranger_soul"


def test_f02_nested_enclosures_pick_innermost_owner_without_cache_pollution() -> None:
    objs = {FENCE_OID: _obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True)}
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    ents = EntityTable()
    outer_owner = ents.spawn_player(1, "outer", x=1, y=1, age=20.0, soul_id="outer_soul")
    inner_owner = ents.spawn_player(2, "inner", x=4, y=4, age=20.0, soul_id="inner_soul")

    pm = PropertyManager()
    # Place outer_owner's post at (3, 3) first, then inner ring, then outer ring
    # so BFS from (4, 4) hits both owners while inner_owner forms the smaller ring.
    grid.set_tile(3, 3, TileState(object_id=FENCE_OID))
    pm.claim_tile(
        3, 3, outer_owner, object_id=FENCE_OID, world_objects=objs, now_ms=1_000, grid=grid
    )
    _build_ring(pm, grid, inner_owner, objs, 2, 2, 6, 6)
    _build_ring(pm, grid, outer_owner, objs, 0, 0, 8, 8)
    pm.invalidate_cache()

    inner_enc = pm.find_enclosing_record(4, 4, grid, objs, now_ms=2_000, use_cache=True)
    assert inner_enc is not None and inner_enc.owner_account_id == "inner_soul"
    assert (4, 4) in pm._enclosure_cache  # pyright: ignore[reportPrivateUsage]
    assert (5, 5) not in pm._enclosure_cache  # pyright: ignore[reportPrivateUsage]
    assert (1, 1) not in pm._enclosure_cache  # pyright: ignore[reportPrivateUsage]

    outer_enc = pm.find_enclosing_record(1, 1, grid, objs, now_ms=2_000, use_cache=True)
    assert outer_enc is not None and outer_enc.owner_account_id == "outer_soul"


def test_f03_entity_ancestors_sqlite_migration_and_restore(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.sqlite"
    raw = sqlite3.connect(db_path)
    raw.executescript(
        """
        CREATE TABLE property_claims (
            x INTEGER NOT NULL, y INTEGER NOT NULL,
            owner_account_id TEXT NOT NULL, owner_entity_id INTEGER NOT NULL,
            owner_lineage_id INTEGER NOT NULL, owner_name TEXT NOT NULL DEFAULT '',
            trusted_accounts TEXT NOT NULL DEFAULT '[]',
            trusted_entities TEXT NOT NULL DEFAULT '[]',
            created_ms INTEGER NOT NULL DEFAULT 0, expires_ms INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (x, y)
        );
        INSERT INTO property_claims
        VALUES (1, 2, 'child_soul', 30, 10, 'CHILD', '[]', '[]', 100, 0);
        """
    )
    raw.commit()
    raw.close()

    conn = open_wal_connection(db_path)
    try:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(property_claims)").fetchall()}
        assert "owner_ancestor_ids_json" in cols
        conn.execute(
            "UPDATE property_claims SET owner_ancestor_ids_json = '[20, 10]' WHERE x = 1 AND y = 2"
        )
        conn.commit()
        init = load_initial_world_state(conn, eager_load_chunks=True)
    finally:
        conn.close()

    assert len(init.property_claims) == 1
    assert init.property_claims[0].owner_ancestor_ids_json == "[20, 10]"

    pm = PropertyManager()
    pm.load_persisted(init.property_claims)
    ents = EntityTable()
    grandma = ents.spawn_player(1, "gm", x=0, y=0, age=50.0, soul_id="gm_soul")
    grandma.entity_id = 10
    mother = ents.spawn_player(2, "mom", x=0, y=1, age=30.0, soul_id="mom_soul")
    mother.entity_id = 20
    rec = pm.get_record(1, 2)
    assert rec is not None
    assert pm.is_authorized(rec, mother, now_ms=200, entities=ents) is True
    assert pm.is_authorized(rec, grandma, now_ms=200, entities=ents) is True

    saved_rows: list[PropertyClaimRow] = []
    pm.bind_persistence(upsert_fn=saved_rows.append, delete_fn=None)
    child = ents.spawn_player(
        3, "ch", x=2, y=2, age=15.0, mother_entity_id=20, ancestor_ids=(10,), soul_id="c2"
    )
    pm.claim_tile(2, 2, child, object_id=FENCE_OID, now_ms=300)
    assert saved_rows and saved_rows[-1].owner_ancestor_ids_json == "[20, 10]"


def test_f04_worn_mount_and_overflow_decay_fallback_to_center_when_full() -> None:
    objs = {
        10: _obj(10, "Bag", clothing="p", num_slots=1, slot_size=1.0),
        11: _obj(11, "Rubble", permanent=True, blocks_walking=True),
        20: _obj(20, "Horse", rideable=True, num_slots=1, slot_size=1.0),
        21: _obj(21, "Cart Wreck", permanent=True, blocks_walking=True),
        99: _obj(99, "Berry", containable=True, contain_size=1.0),
        WALL_OID: _obj(WALL_OID, "Wall", permanent=True, blocks_walking=True),
    }
    rules = (_decay_rule(10, 11), _decay_rule(20, 21))
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)

    grid = ChunkGrid()
    for dy in range(-8, 9):
        for dx in range(-8, 9):
            grid.set_tile(dx, dy, TileState(object_id=WALL_OID))
    ents = EntityTable()
    p = ents.spawn_player(1, "p1", x=0, y=0, age=20.0)
    p.clothing_slots["p"], p.clothing_decay_etas_ms["p"] = 10, 5_000
    p.clothing_contained["p"], p.clothing_contained_etas_ms["p"] = [99], [0]
    p.mounted_object_id, p.mounted_decay_eta_ms = 20, 5_000
    p.mounted_contained_ids, p.mounted_contained_etas_ms = (99,), (0,)

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    dirty = process_player_item_decays(
        entities=ents,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=5_000,
        rng=random.Random(1),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=[],
        ensure_chunk_fn=grid.ensure_chunk,
    )
    assert dirty is True
    dropped_oids = [td.object_id for tds in changed.values() for td in tds]
    assert 11 in dropped_oids and 21 in dropped_oids and dropped_oids.count(99) == 2


def test_f05_player_decay_drop_cannot_cross_fence_into_closed_property() -> None:
    objs = {
        FENCE_OID: _obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True),
        10: _obj(10, "Growing Box"),
        12: _obj(12, "Fixed Chest", permanent=True, blocks_walking=True),
        99: _obj(99, "Rock", containable=True),
    }
    rules = (_decay_rule(10, 12),)
    bundle = _bundle(objs, rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    ents = EntityTable()
    owner = ents.spawn_player(1, "owner", x=2, y=2, age=20.0, soul_id="owner_soul")
    stranger = ents.spawn_player(2, "stranger", x=5, y=2, age=20.0, soul_id="stranger_soul")

    pm = PropertyManager()
    _build_ring(pm, grid, owner, objs, 0, 0, 4, 4)
    grid.set_tile(5, 2, TileState(object_id=99))

    spot = find_drop_tile(grid, 5, 2, world_objects=objs, require_reachable=True)
    assert spot is not None and not (1 <= spot[0] <= 3 and 1 <= spot[1] <= 3)

    stranger.held_object_id, stranger.held_decay_eta_ms = 10, 5_000
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    process_player_item_decays(
        entities=ents,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=build_transition_index(rules),
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=5_000,
        rng=random.Random(2),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=[],
        ensure_chunk_fn=grid.ensure_chunk,
        property_manager=pm,
    )
    placed = [(td.x, td.y) for tds in changed.values() for td in tds if td.object_id == 12]
    assert len(placed) == 1
    assert not (1 <= placed[0][0] <= 3 and 1 <= placed[0][1] <= 3)
    assert grid.get_tile(3, 2).object_id == 0


def test_f06_delta_applier_forwards_grid_to_on_tile_changed() -> None:
    objs = {FENCE_OID: _obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True)}
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    ents = EntityTable()
    actor = ents.spawn_player(1, "p1", x=1, y=1, age=20.0, soul_id="p1_soul")
    pm_mock = MagicMock(spec=PropertyManager)
    deltas = StepDeltas(
        moves=(),
        held_changes=(),
        tile_changes=(
            TileChangedDelta(x=2, y=2, new_object_id=FENCE_OID, actor_entity_id=actor.entity_id),
        ),
        food_changes=(),
        clothing_changes=(),
        mount_changes=(),
        audit_events=(),
    )
    apply_tile_changes(
        deltas=deltas,
        entities=ents,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=build_transition_index(()),
        world_bundle=_bundle(objs),
        rng_seed=1,
        epoch_seconds=3600,
        now_ms=1_000,
        changed_tiles_by_chunk={},
        property_manager=pm_mock,
    )
    assert pm_mock.on_tile_changed.call_count == 1
    assert pm_mock.on_tile_changed.call_args.kwargs["grid"] is grid


def test_f07_reincarnation_clears_grace_expiry_and_non_eve_relocates_from_blocked(
    tmp_path: Path,
) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        FENCE_OID: _obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True),
        SHAKY_FENCE_OID: _obj(
            SHAKY_FENCE_OID, "Shaky Property Fence", permanent=True, blocks_walking=True
        ),
        WALL_OID: _obj(WALL_OID, "Wall", permanent=True, blocks_walking=True),
    }
    worker = PersistenceWorker(tmp_path / "f07.sqlite", flush_interval_sec=5.0)
    worker.start()
    try:
        engine = TickEngine(
            world_bundle=_bundle(objs), persistence=worker, rng_seed=7, clock_fn=lambda: 10.0
        )
        # 1. Heirless death starts grace; same-account reincarnation clears solid claim grace only
        eve, _ = engine.spawn_player_session(1, "eve", soul_id="acc_reinc")
        engine.grid.set_tile(0, 0, TileState(object_id=FENCE_OID))
        engine.grid.set_tile(1, 0, TileState(object_id=SHAKY_FENCE_OID))
        solid_rec = engine.property_manager.claim_tile(
            0, 0, eve, object_id=FENCE_OID, world_objects=objs, now_ms=1_000, grid=engine.grid
        )
        shaky_rec = engine.property_manager.claim_tile(
            1, 0, eve, object_id=SHAKY_FENCE_OID, world_objects=objs, now_ms=1_000, grid=engine.grid
        )
        engine.property_manager.handle_owner_death(
            eve, engine.entities, now_ms=2_000, grace_ms=600_000
        )
        assert solid_rec.expires_ms > 0 and shaky_rec.expires_ms > 0
        engine.remove_player_session(1)

        reborn, _ = engine.spawn_player_session(2, "eve2", soul_id="acc_reinc")
        assert solid_rec.expires_ms == 0
        assert shaky_rec.expires_ms > 0

        # 2. Non-Eve baby born on a blocked tile relocates to a safe unblocked tile
        reborn.age = 20.0
        reborn.x, reborn.y = 5, 5
        engine.grid.set_tile(5, 5, TileState(object_id=WALL_OID))
        baby, _ = engine.spawn_player_session(3, "baby", soul_id="acc_baby")
        assert not baby.is_eve
        assert (baby.x, baby.y) != (5, 5)
        assert engine.grid.get_tile(baby.x, baby.y).object_id == 0
    finally:
        worker.shutdown_and_flush()


def test_f08_format_property_info_forwards_entities_to_is_authorized() -> None:
    objs = {FENCE_OID: _obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True)}
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    ents = EntityTable()
    mother = ents.spawn_player(1, "mom", x=1, y=0, age=30.0, soul_id="mom_soul")
    child = ents.spawn_player(
        2, "kid", x=0, y=0, age=15.0, mother_entity_id=mother.entity_id, soul_id="kid_soul"
    )
    pm = PropertyManager()
    grid.set_tile(0, 0, TileState(object_id=FENCE_OID))
    pm.claim_tile(0, 0, child, object_id=FENCE_OID, world_objects=objs, now_ms=1_000, grid=grid)
    pm._entity_ancestors.clear()  # pyright: ignore[reportPrivateUsage]
    pm._entities_ref = None  # pyright: ignore[reportPrivateUsage]
    info = format_property_info(pm, mother, grid, objs, entities=ents, now_ms=1_000)
    assert "你的权限: 有" in info


def test_f09_find_unblocked_release_tile_adjacent_and_wall_safe() -> None:
    objs = {WALL_OID: _obj(WALL_OID, "Wall", permanent=True, blocks_walking=True)}
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    assert find_unblocked_release_tile(grid, objs, 5, 5) == (5, 5)
    grid.set_tile(5, 5, TileState(object_id=WALL_OID))
    rx, ry = find_unblocked_release_tile(grid, objs, 5, 5)
    assert abs(rx - 5) + abs(ry - 5) == 1
    for wx, wy in ((6, 5), (4, 5), (5, 6), (5, 4)):
        grid.set_tile(wx, wy, TileState(object_id=WALL_OID))
    assert find_unblocked_release_tile(grid, objs, 5, 5) == (5, 5)


def test_f10_social_expired_offline_clear_invite_and_no_dead_reason() -> None:
    assert "too_young_for_bond" not in _BOND_REASON_ZH
    ents = EntityTable()
    p1 = ents.spawn_player(1, "p1", x=0, y=0, age=20.0, soul_id="s1")
    p2 = ents.spawn_player(2, "p2", x=1, y=0, age=20.0, soul_id="s2")
    sm = SocialManager()

    cmd_inv = SocialCommand(op="invite", bond_type="bro", target=str(p2.entity_id))
    sm.handle_command(p1, cmd_inv, ents, 1_000, {}, [])
    ps_exp: dict[int, list[bytes]] = {}
    sm.handle_command(p2, SocialCommand(op="accept"), ents, 999_999, ps_exp, [])
    updates = [msgspec.msgpack.decode(b, type=SocialUpdate | ChatEvent) for b in ps_exp.get(2, [])]
    assert any(isinstance(u, SocialUpdate) and u.clear_invite is True for u in updates)

    sm.handle_command(p1, cmd_inv, ents, 1_000, {}, [])
    p1.session_id = 0
    ps_off: dict[int, list[bytes]] = {}
    sm.handle_command(p2, SocialCommand(op="accept"), ents, 2_000, ps_off, [])
    u_off = [msgspec.msgpack.decode(b, type=SocialUpdate | ChatEvent) for b in ps_off.get(2, [])]
    assert any(isinstance(u, SocialUpdate) and u.clear_invite is True for u in u_off)


def test_f11_curse_rejects_disconnected_and_you_are_passes_through_without_child() -> None:
    ents = EntityTable()
    giver = ents.spawn_player(1, "g", x=0, y=0, age=20.0, soul_id="giver_s")
    target = ents.spawn_player(2, "t", x=1, y=0, age=20.0, soul_id="target_s")
    target.disconnected_at_ms = 5_000
    adv = AdvancedWorldState()
    ok, msg = adv.apply_curse(giver, target, delta=1)
    assert ok is False and "断线" in msg and giver.curse_tokens == 1

    ps1: dict[int, list[bytes]] = {}
    assert handle_say_or_self_name(giver, "you are awesome", ents, ps1) is False
    heard = [msgspec.msgpack.decode(b, type=ChatEvent) for b in ps1.get(2, [])]
    assert any(not c.is_system and c.text == "you are awesome" for c in heard)

    off_child = ents.spawn_player(0, "off_c", x=1, y=1, age=1.0, mother_entity_id=giver.entity_id)
    assert handle_say_or_self_name(giver, "YOU ARE BOB", ents, {}) is False
    assert off_child.character_name == ""

    on_child = ents.spawn_player(3, "on_c", x=1, y=1, age=1.0, mother_entity_id=giver.entity_id)
    assert handle_say_or_self_name(giver, "YOU ARE ALICE", ents, {}) is True
    assert on_child.character_name == "ALICE"
