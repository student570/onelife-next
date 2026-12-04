"""Regression tests for Wave 2 Track C (physiology, lifecycle, social, and property fixes)."""

from __future__ import annotations

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ChatEvent,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
    SocialUpdate,
    TileDelta,
)
from onelife_server.core.social import SOCIAL_RADIUS, can_form_bond
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import AppendEvent, PropertyClaimRow
from onelife_server.world.advanced_ops import AdvancedWorldState
from onelife_server.world.advanced_ops_chat import LEAD_MAX_RADIUS, handle_advanced_chat
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lifecycle_ops import step_all_physiology
from onelife_server.world.lifecycle_ops_death import (
    find_unblocked_release_tile,
    settle_player_death,
)
from onelife_server.world.property_ops_manager import PropertyManager
from onelife_server.world.social_ops import SocialManager
from onelife_server.world.soul_ops import handle_say_or_self_name
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_property_ownership_helpers import obj as _obj

FENCE_OID = 2959
WALL_OID = 9001
GRAVE_OID = 9002


def _make_bundle() -> ServerWorldBundle:
    objs: dict[int, ServerObjectDef] = {
        19: _obj(19, "Female"),
        FENCE_OID: _obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True),
        WALL_OID: _obj(WALL_OID, "Stone Wall", permanent=True, blocks_walking=True),
        GRAVE_OID: _obj(GRAVE_OID, "Grave", permanent=True),
    }
    return ServerWorldBundle(
        SERVER_WORLD_SCHEMA_VERSION, 437, "wave2-track-c", objs, {}, (), {0: 0.5}
    )


def _spawn(
    entities: EntityTable,
    sid: int,
    x: int = 0,
    y: int = 0,
    *,
    name: str = "P",
    soul_id: str = "",
    age: float = 20.0,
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
    ent.age = age
    return ent


def _build_5x5_ring(
    grid: ChunkGrid, pm: PropertyManager, owner: PlayerEntity, bundle: ServerWorldBundle
) -> None:
    for rx in range(8, 13):
        for ry in range(8, 13):
            if rx in (8, 12) or ry in (8, 12):
                grid.set_tile(rx, ry, TileState(object_id=FENCE_OID))
                pm.claim_tile(
                    rx, ry, owner, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=1000
                )


def _decode_pkts(per_session: dict[int, list[bytes]], sid: int) -> list[object]:
    out: list[object] = []
    for raw in per_session.get(sid, ()):
        for cls in (ChatEvent, SocialUpdate):
            try:
                out.append(msgspec.msgpack.decode(raw, type=cls))
                break
            except msgspec.DecodeError:
                continue
    return out


# 1. [P1] Closed enclosure interior protection cannot be breached by a single foreign fence


def test_p1_non_owner_claim_inside_enclosure_inherits_owner_and_isolated_foreign_tile_safe() -> (
    None
):
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    entities = EntityTable()
    alice = _spawn(entities, 1, 10, 10, name="ALICE", soul_id="soul-alice")
    bob = _spawn(entities, 2, 10, 10, name="BOB", soul_id="soul-bob")

    pm = PropertyManager()
    _build_5x5_ring(grid, pm, alice, bundle)

    # Non-owner building a fence inside Alice's closed ring must NOT create a foreign claim
    grid.set_tile(10, 10, TileState(object_id=FENCE_OID))
    inner_rec = pm.claim_tile(
        10, 10, bob, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=2000, grid=grid
    )
    assert inner_rec.owner_account_id == "soul-alice"
    enc = pm.find_enclosing_record(9, 9, grid, bundle.objects, now_ms=2000)
    assert enc is not None and enc.owner_account_id == "soul-alice"

    # Even if an isolated foreign tile exists inside Alice's ring (e.g. from persisted DB),
    # outer single-owner ring still protects other interior tiles
    rows = [r.to_row() for r in pm.all_records() if (r.x, r.y) != (10, 10)]
    rows.append(
        PropertyClaimRow(
            x=10,
            y=10,
            owner_account_id="soul-bob",
            owner_entity_id=bob.entity_id,
            owner_lineage_id=bob.lineage_eve_id,
            owner_name="BOB",
            trusted_accounts_json="[]",
            trusted_entities_json="[]",
            created_ms=1000,
            expires_ms=0,
        )
    )
    pm.load_persisted(rows)
    enc2 = pm.find_enclosing_record(9, 9, grid, bundle.objects, now_ms=2000)
    assert enc2 is not None and enc2.owner_account_id == "soul-alice"

    # Mixed-owner OUTER ring still breaks single-owner enclosure
    pm.remove_claim(8, 10)
    pm.claim_tile(8, 10, bob, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=2000)
    assert pm.find_enclosing_record(9, 9, grid, bundle.objects, now_ms=2000) is None


# 2. [P1] Baby release & mother death must use 4-connected passable BFS (no wall teleport)


def test_p1_baby_release_and_mother_death_never_teleport_across_walls() -> None:
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    # Seal (10, 10) with walls on all 4 cardinal sides; outer tiles (12, 10) etc. are open
    grid.set_tile(10, 10, TileState(object_id=WALL_OID))
    for wx, wy in ((11, 10), (9, 10), (10, 11), (10, 9)):
        grid.set_tile(wx, wy, TileState(object_id=FENCE_OID))

    assert find_unblocked_release_tile(grid, bundle.objects, 10, 10) == (10, 10)

    # Mother dies while carrying baby on sealed (10, 10) -> baby stays at (10, 10), not outside
    entities = EntityTable()
    mom = _spawn(entities, 1, 10, 10, name="MOM", soul_id="s-mom", age=30.0)
    baby = _spawn(entities, 2, 10, 10, name="BABY", soul_id="s-baby", age=1.0)
    mom.held_player_id = baby.entity_id
    baby.carried_by_entity_id = mom.entity_id

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    per_session: dict[int, list[bytes]] = {}
    settle_player_death(
        mom,
        death_reason="old_age",
        entities=entities,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=build_transition_index(()),
        world_bundle=bundle,
        epoch_seconds=1,
        grave_object_id=GRAVE_OID,
        now_ms=10_000,
        schedule_tile_fn=lambda _x, _y, _o, _t: 0,
        remove_session_fn=lambda _sid: None,
        changed_tiles_by_chunk=changed,
        phys_events=events,
        per_session=per_session,
    )
    assert (baby.x, baby.y) == (10, 10)
    assert baby.carried_by_entity_id == 0

    # Open one cardinal neighbor (9, 10) -> 4-connected BFS picks (9, 10)
    grid.set_tile(9, 10, TileState(object_id=0))
    assert find_unblocked_release_tile(grid, bundle.objects, 10, 10) == (9, 10)


# 3. [P1] Direct lineage auth for non-Eve intermediate mother & same-account reincarnation


def test_p1_property_auth_intermediate_ancestor_and_reincarnated_owner_child() -> None:
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    entities = EntityTable()

    eve = _spawn(entities, 1, 5, 5, name="EVE", soul_id="s-eve", age=50.0)
    eve.lineage_eve_id = eve.entity_id
    mom = _spawn(entities, 2, 5, 5, name="MOM", soul_id="s-mom", age=35.0)
    mom.mother_entity_id = eve.entity_id
    mom.ancestor_ids = (eve.entity_id,)
    mom.lineage_eve_id = eve.entity_id
    daughter = _spawn(entities, 3, 5, 5, name="DAUGHTER", soul_id="s-dau", age=20.0)
    daughter.mother_entity_id = mom.entity_id
    daughter.ancestor_ids = (mom.entity_id, eve.entity_id)
    daughter.lineage_eve_id = eve.entity_id
    aunt = _spawn(entities, 4, 5, 5, name="AUNT", soul_id="s-aunt", age=32.0)
    aunt.mother_entity_id = eve.entity_id
    aunt.ancestor_ids = (eve.entity_id,)
    aunt.lineage_eve_id = eve.entity_id

    pm = PropertyManager()
    grid.set_tile(6, 5, TileState(object_id=FENCE_OID))
    rec = pm.claim_tile(
        6, 5, daughter, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=1000
    )
    # Non-Eve direct mother & Eve grandmother authorized; collateral aunt denied
    assert pm.is_authorized(rec, mom, now_ms=1000) is True
    assert pm.is_authorized(rec, eve, now_ms=1000) is True
    assert pm.is_authorized(rec, aunt, now_ms=1000) is False

    # Same-account reincarnation: Life 1 built fence, Life 2 is alive with a biological child
    life1 = _spawn(entities, 5, 2, 2, name="ALICE1", soul_id="s-reinc", age=55.0)
    grid.set_tile(2, 3, TileState(object_id=FENCE_OID))
    reinc_rec = pm.claim_tile(
        2, 3, life1, object_id=FENCE_OID, world_objects=bundle.objects, now_ms=1000
    )
    entities.remove_entity(life1.entity_id)

    life2 = _spawn(entities, 6, 2, 2, name="ALICE2", soul_id="s-reinc", age=22.0)
    life2_child = _spawn(entities, 7, 2, 2, name="KID", soul_id="s-kid", age=5.0)
    life2_child.mother_entity_id = life2.entity_id
    life2_child.ancestor_ids = (life2.entity_id,)
    stranger = _spawn(entities, 8, 2, 2, name="STRANGER", soul_id="s-stranger", age=20.0)

    guard = pm.build_step_guard(
        entities=entities, grid=grid, world_objects=bundle.objects, now_ms=2000
    )
    assert guard.check_tile_action(life2_child.entity_id, "use", 2, 3) is None
    assert guard.check_tile_action(stranger.entity_id, "use", 2, 3) is not None
    assert pm.is_authorized(reinc_rec, life2_child, now_ms=2000, entities=entities) is True
    assert pm.is_authorized(reinc_rec, stranger, now_ms=2000, entities=entities) is False


# 4. [P2] /accept distance re-check & minimum age >= 3.0 for non-lover bonds


def test_p2_social_accept_distance_recheck_and_lover_min_age() -> None:
    # Lover bonds require >= 14.0 years; non-lover bonds remain allowed for babies
    ok_lover, reason_lover = can_form_bond({}, {}, "lover", 1, 2, age_a=0.5, age_b=20.0)
    assert ok_lover is False
    assert reason_lover == "too_young_for_lover"
    assert can_form_bond({}, {}, "bestie", 1, 2, age_a=0.5, age_b=20.0)[0] is True

    entities = EntityTable()
    alice = _spawn(entities, 1, 0, 0, name="ALICE", soul_id="s-a", age=20.0)
    bob = _spawn(entities, 2, 1, 0, name="BOB", soul_id="s-b", age=20.0)
    sm = SocialManager()

    per_s: dict[int, list[bytes]] = {}
    app: list[AppendEvent] = []
    # Invite succeeds nearby, then Alice walks > SOCIAL_RADIUS away -> /accept rejected
    per_s.clear()
    sm.handle_command(
        alice,
        SocialCommand(op="invite", bond_type="bestie", target="BOB"),
        entities,
        1000,
        per_s,
        app,
    )
    alice.x = bob.x + SOCIAL_RADIUS + 1
    per_s.clear()
    sm.handle_command(bob, SocialCommand(op="accept"), entities, 2000, per_s, app)
    assert not sm.are_bonded(alice.entity_id, bob.entity_id)
    bob_pkts = _decode_pkts(per_s, 2)
    assert any(isinstance(m, ChatEvent) and "距离过远" in m.text for m in bob_pkts)
    assert any(isinstance(m, SocialUpdate) and m.clear_invite for m in bob_pkts)


# 5. [P2] /lead distance limit (<= 16 tiles)


def test_p2_lead_command_enforces_max_distance() -> None:
    entities = EntityTable()
    grid = ChunkGrid()
    state = AdvancedWorldState()
    chief = _spawn(entities, 1, 0, 0, name="CHIEF", soul_id="s-chief", age=25.0)
    follower = _spawn(entities, 2, LEAD_MAX_RADIUS + 1, 0, name="FOL", soul_id="s-fol", age=20.0)

    handled, dirty, reply = handle_advanced_chat(
        state, follower, "/lead CHIEF", entities, grid, lambda _a, _t, _e: chief
    )
    assert handled is True
    assert dirty is False
    assert reply is not None and "距离过远" in reply
    assert follower.leader_entity_id == 0

    follower.x = LEAD_MAX_RADIUS
    handled2, dirty2, _ = handle_advanced_chat(
        state, follower, "/lead CHIEF", entities, grid, lambda _a, _t, _e: chief
    )
    assert handled2 is True
    assert dirty2 is True
    assert follower.leader_entity_id == chief.entity_id


# 6. [P2] 0-year-old baby saying `YOU ARE ...` falls back to infant speech truncation


def test_p2_underage_you_are_falls_back_to_infant_speech_cap() -> None:
    entities = EntityTable()
    baby = _spawn(entities, 1, 0, 0, name="", soul_id="s-baby", age=0.0)
    mom = _spawn(entities, 2, 1, 0, name="EVE", soul_id="s-mom", age=14.0)
    baby.mother_entity_id = mom.entity_id

    per_s: dict[int, list[bytes]] = {}
    dirty = handle_say_or_self_name(baby, "YOU ARE BOB", entities, per_s)
    assert dirty is False
    baby_msgs = [m for m in _decode_pkts(per_s, 1) if isinstance(m, ChatEvent)]
    assert len(baby_msgs) == 1
    assert baby_msgs[0].is_system is False
    assert baby_msgs[0].text == "Y"

    # Mother (age >= 14.0) saying `YOU ARE BOB` still names her unnamed child
    per_s.clear()
    dirty_mom = handle_say_or_self_name(mom, "YOU ARE BOB", entities, per_s)
    assert dirty_mom is True
    assert baby.character_name == "BOB"


# 7. [P2] Carried baby reaching age >= 3.0 is auto-released in the same tick


def test_p2_carried_baby_auto_released_same_tick_on_reaching_age_3() -> None:
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    entities = EntityTable()
    mom = _spawn(entities, 1, 5, 5, name="MOM", soul_id="s-mom", age=25.0)
    baby = _spawn(entities, 2, 5, 5, name="BABY", soul_id="s-baby", age=2.95)
    baby.food = 4
    baby.max_food = 4
    mom.held_player_id = baby.entity_id
    baby.carried_by_entity_id = mom.entity_id

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    per_session: dict[int, list[bytes]] = {}
    dirty, _ = step_all_physiology(
        entities=entities,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=build_transition_index(()),
        world_bundle=bundle,
        world_seed=1,
        epoch_seconds=1,
        grave_object_id=GRAVE_OID,
        now_ms=10_000,
        dt_sec=6.0,
        seconds_per_year=60.0,
        schedule_tile_fn=lambda _x, _y, _o, _t: 0,
        remove_session_fn=lambda _sid: None,
        changed_tiles_by_chunk=changed,
        phys_events=events,
        per_session=per_session,
    )
    assert baby.age >= 3.0
    assert dirty is True
    assert baby.carried_by_entity_id == 0
    assert mom.held_player_id == 0
    assert (baby.x, baby.y) == (5, 5)
