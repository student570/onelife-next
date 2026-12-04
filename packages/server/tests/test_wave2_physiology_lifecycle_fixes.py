"""Wave 2 regression tests for physiology, decay, hazards, naming, and lifecycle fixes."""

from __future__ import annotations

import random
from pathlib import Path

import msgspec
from onelife_schema import (
    ChatEvent,
    DeathSummary,
    PlayerStatsUpdate,
    ServerObjectDef,
    ServerWorldBundle,
    SoulAwaken,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops_hazards import heal_bleeding_impl
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_player import process_player_item_decays
from onelife_server.world.decay_ops_player_slots import decay_slot_sequence
from onelife_server.world.decay_ops_tile import process_due_decays
from onelife_server.world.decay_ops_tile_slots import (
    process_contained_slot_decay,
    process_contained_sub_slot_decay,
)
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lifecycle_ops_death import settle_player_death
from onelife_server.world.lineage import LineageManager
from onelife_server.world.soul_ops import check_soul_awakening, handle_say_or_self_name
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.tick_engine_events import check_monuments_and_hazards
from onelife_server.world.timing_wheel import DecayTimingWheel, encode_sub_slot_index

from packages.server.tests.test_property_ownership_helpers import obj as _base_obj


class _DetRng(random.Random):
    """Deterministic RNG subclass for non-cryptographic simulation tests."""


def _obj(
    oid: int,
    name: str = "Item",
    *,
    permanent: bool = False,
    floor: bool = False,
    blocks_walking: bool = False,
    containable: bool = True,
    contain_size: float = 1.0,
    num_slots: int = 0,
    slot_size: float = 1.0,
    speed_mult: float = 1.0,
    deadly_distance: int = 0,
    is_person: bool = False,
    male: bool = False,
) -> ServerObjectDef:
    return msgspec.structs.replace(
        _base_obj(
            oid, name, raw_description=name, permanent=permanent, blocks_walking=blocks_walking
        ),
        floor=floor,
        containable=containable,
        contain_size=contain_size,
        num_slots=num_slots,
        slot_size=slot_size,
        speed_mult=speed_mult,
        deadly_distance=deadly_distance,
        is_person=is_person,
        male=male,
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
) -> TransitionRule:
    return TransitionRule(
        actor,
        target,
        new_actor,
        new_target,
        auto_decay_seconds,
        0,
        0.0,
        0.0,
        False,
        False,
        False,
        False,
        False,
        False,
        move,
        desired_move_dist,
    )


def _bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=1,
        data_version=1,
        source_commit="test",
        objects=objects,
        transitions=transitions,
        categories={},
        ground_heat={},
    )


def test_heal_bleeding_offline_attacker_speed_and_decay() -> None:
    objs = {
        192: _obj(192, "Bandage", speed_mult=0.7),
        191: _obj(191, "Used Pad", speed_mult=1.0),
        1386: _obj(1386, "Poultice", speed_mult=0.6),
        235: _obj(235, "Bowl", speed_mult=1.0),
    }
    rules = (_rule(-1, 191, 0, 0, auto_decay_seconds=20),)
    tidx = build_transition_index(rules)
    now_ms = 10_000

    healer = PlayerEntity(1, "h", 19, 0, 0, session_id=1, age=20.0)
    target = PlayerEntity(2, "t", 19, 1, 0, session_id=0, age=20.0)
    healer.held_object_id, healer.speed_mult = 192, 0.7
    target.bleeding_until_ms = target.bleed_lethal_at_ms = now_ms + 20_000
    target.last_attacker_entity_id, target.disconnected_at_ms = 99, now_ms - 1_000

    ok, _ = heal_bleeding_impl(healer, target, objs, now_ms, transition_index=tidx)
    assert not ok
    assert healer.held_object_id == 192
    assert target.last_attacker_entity_id == 99

    target.disconnected_at_ms = 0
    target.session_id = 2
    ok, _ = heal_bleeding_impl(healer, target, objs, now_ms, transition_index=tidx)
    assert ok
    assert target.last_attacker_entity_id == 0
    assert healer.held_object_id == 191
    assert healer.speed_mult == 1.0
    assert healer.held_decay_eta_ms == now_ms + 20_000

    healer.held_object_id, healer.held_decay_eta_ms, healer.speed_mult = 1386, now_ms + 99_000, 0.6
    target.bleeding_until_ms = target.bleed_lethal_at_ms = now_ms + 20_000
    ok2, _ = heal_bleeding_impl(healer, target, objs, now_ms, transition_index=tidx)
    assert ok2
    assert healer.held_object_id == 235
    assert healer.held_decay_eta_ms == 0
    assert healer.speed_mult == 1.0


def test_held_decay_drops_unholdable_result_to_world() -> None:
    objs = {
        10: _obj(10, "Heavy Seed", speed_mult=0.5),
        11: _obj(11, "Grown Tree", permanent=True, blocks_walking=True),
    }
    rules = (_rule(-1, 10, 0, 11, auto_decay_seconds=5),)
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    entities = EntityTable()
    ent = entities.spawn_player(1, "p1", x=2, y=2, age=20.0)
    ent.held_object_id, ent.held_decay_eta_ms, ent.speed_mult = 10, 5_000, 0.5

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    dirty = process_player_item_decays(
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=5_000,
        rng=_DetRng(1),
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    assert dirty
    assert ent.held_object_id == 0
    assert ent.held_decay_eta_ms == 0
    assert ent.speed_mult == 1.0
    assert grid.get_tile(2, 2).object_id == 11


def test_container_slot_decay_fits_container_ejection() -> None:
    objs = {
        100: _obj(100, "Basket", num_slots=2, slot_size=1.0),
        101: _obj(101, "Pouch", num_slots=2, slot_size=1.0, containable=True, contain_size=1.0),
        200: _obj(200, "Small Egg", containable=True, contain_size=1.0),
        201: _obj(201, "Giant Boulder", containable=True, contain_size=5.0),
        202: _obj(202, "Rooted Shrub", permanent=True, containable=True, contain_size=1.0),
    }
    rules = (
        _rule(-1, 200, 0, 201, auto_decay_seconds=5),
        _rule(-1, 201, 0, 202, auto_decay_seconds=10),
    )
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    rng = _DetRng(2)
    now_ms = 10_000

    # 1) Ground container level-1 slot decay ejects oversized item to world
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    grid.set_tile(
        0, 0, TileState(object_id=100, contained_ids=(200,), contained_decay_etas_ms=(now_ms,))
    )
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    process_contained_slot_decay(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        x=0,
        y=0,
        slot_idx=0,
        expected_oid=200,
        expected_eta_ms=now_ms,
        now_ms=now_ms,
        rng=rng,
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    assert grid.get_tile(0, 0).contained_ids == ()
    dropped_l1 = [td.object_id for tds in changed.values() for td in tds if (td.x, td.y) != (0, 0)]
    assert 201 in dropped_l1

    # 2) Ground container level-2 sub-slot decay ejects oversized item to world
    grid2 = ChunkGrid()
    wheel2 = DecayTimingWheel()
    grid2.set_tile(
        0,
        0,
        TileState(
            object_id=100,
            contained_ids=(101,),
            contained_decay_etas_ms=(0,),
            contained_sub_ids=((200,),),
            contained_sub_etas_ms=((now_ms,),),
        ),
    )
    changed2: dict[ChunkCoord, list[TileDelta]] = {}
    events2: list[AuditEventDelta] = []
    process_contained_sub_slot_decay(
        timing_wheel=wheel2,
        grid=grid2,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        x=0,
        y=0,
        parent_idx=0,
        sub_idx=0,
        expected_oid=200,
        expected_eta_ms=now_ms,
        now_ms=now_ms,
        rng=rng,
        changed_tiles_by_chunk=changed2,
        decay_events=events2,
    )
    assert grid2.get_tile(0, 0).contained_sub_ids == ()
    dropped_l2 = [td.object_id for tds in changed2.values() for td in tds if (td.x, td.y) != (0, 0)]
    assert 201 in dropped_l2

    # 3) Player container level-2 sub-slot decay spills oversized item
    spilled: list[tuple[int, int]] = []
    did_change, n_ids, _, n_sub_ids, _ = decay_slot_sequence(
        container_oid=100,
        contained_ids=(101,),
        contained_etas_ms=(0,),
        contained_sub_ids=((200,),),
        contained_sub_etas_ms=((now_ms,),),
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=now_ms,
        rng=rng,
        spilled_out=spilled,
    )
    assert did_change
    assert n_ids == (101,)
    assert n_sub_ids == ()
    assert [oid for oid, _ in spilled] == [201]


def test_soul_awakening_grace_reserved_names_and_death_settlement() -> None:
    entities = EntityTable()
    ent = entities.spawn_player(1, "p1", x=0, y=0, age=18.5, soul_id="soul-abc")
    entities.detach_session(1, now_ms=1_000)

    per_session: dict[int, list[bytes]] = {}
    assert not check_soul_awakening(entities, per_session)
    assert not ent.soul_awakened
    assert per_session == {}

    entities.reattach_session(ent.entity_id, 2)
    assert check_soul_awakening(entities, per_session)
    assert ent.soul_awakened
    pkts = [msgspec.msgpack.decode(raw, type=SoulAwaken) for raw in per_session[2]]
    assert len(pkts) == 1 and pkts[0].soul_id == "soul-abc"

    for bad in ("I AM ADMIN SMITH", "I AM [SYSTEM]", "I AM ADMIN_1", "I AM JOHN MOD"):
        per_session.clear()
        assert not handle_say_or_self_name(ent, bad, entities, per_session)
        assert ent.character_name == ""
    per_session.clear()
    assert handle_say_or_self_name(ent, "I AM MODERN ALICE", entities, per_session)
    assert ent.character_name == "MODERN ALICE"

    child = entities.spawn_player(3, "c1", x=5, y=5, age=17.9, soul_id="soul-child")
    child.home_x, child.home_y, child.has_home = 12, -7, True
    child.bleeding_until_ms = child.bleed_lethal_at_ms = 50_000
    child.starving_since_ms, child.food = 9_000, 0
    bundle = _bundle({87: _obj(87, "Fresh Grave")})
    tidx = build_transition_index(())
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    death_pkts: dict[int, list[bytes]] = {}

    def _rm_session(sid: int) -> None:
        entities.remove_session(sid)

    settle_player_death(
        child,
        death_reason="bleeding",
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        grave_object_id=87,
        now_ms=10_000,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        remove_session_fn=_rm_session,
        changed_tiles_by_chunk={},
        phys_events=[],
        per_session=death_pkts,
    )
    decoded_stats = msgspec.msgpack.decode(death_pkts[3][0], type=PlayerStatsUpdate)
    decoded_summary = msgspec.msgpack.decode(death_pkts[3][1], type=DeathSummary)
    assert decoded_stats.bleeding is True
    assert decoded_stats.dying is True
    assert (decoded_stats.home_x, decoded_stats.home_y, decoded_stats.has_home) == (12, -7, True)
    assert decoded_summary.age_years == 17
    assert decoded_summary.soul_id is None


def test_bleeding_plus_mosquito_sends_yellow_fever_alert(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        2156: _obj(2156, "Mosquito Swarm", permanent=True, deadly_distance=2),
    }
    bundle = _bundle(objs)
    persistence = PersistenceWorker(tmp_path / "fever.db")
    persistence.start()
    try:
        engine = TickEngine(world_bundle=bundle, persistence=persistence)
        ent, _ = engine.spawn_player_session(1, "p1")
        ent.x, ent.y, ent.hazard_immune_until_ms = 0, 0, 0
        ent.bleeding_until_ms = 50_000
        ent.bleed_lethal_at_ms = 50_000
        engine.grid.set_tile(1, 0, TileState(object_id=2156))

        per_session: dict[int, list[bytes]] = {}
        dirty: set[int] = set()
        check_monuments_and_hazards(
            engine,
            tile_changes=(),
            changed_tiles_by_chunk={},
            now_ms=10_000,
            per_session=per_session,
            dirty_entity_ids=dirty,
        )
        assert ent.entity_id in dirty
        assert ent.fever_until_ms > 10_000
        chats = [msgspec.msgpack.decode(raw, type=ChatEvent) for raw in per_session[1]]
        assert any("黄热病" in c.text for c in chats)
        assert not any("咬伤流血" in c.text for c in chats)
    finally:
        persistence.shutdown_and_flush()


def test_lineage_excludes_mounted_mother_and_cursed_eve_spiral() -> None:
    objs = {19: _obj(19, "Female", is_person=True, male=False)}
    lm = LineageManager(objs)
    now_ms = 100_000

    mounted_mom = PlayerEntity(1, "m1", 19, 10, 10, session_id=1, age=22.0, food=10)
    mounted_mom.mounted_object_id = 770
    res1 = lm.assign_birth([mounted_mom], now_ms, next_entity_id=2)
    assert res1.is_eve

    unmounted_mom = PlayerEntity(2, "m2", 19, 20, 20, session_id=2, age=22.0, food=10)
    res2 = lm.assign_birth([mounted_mom, unmounted_mom], now_ms, next_entity_id=3)
    assert not res2.is_eve
    assert res2.mother_entity_id == 2

    assert lm.eve_spawn_count == 0
    cursed_birth = lm.assign_birth([], now_ms, next_entity_id=4, cursed=True, curse_score=3)
    assert cursed_birth.is_eve and cursed_birth.cursed
    lm.commit_birth(cursed_birth.mother_entity_id, now_ms, is_eve=cursed_birth.is_eve)
    assert lm.eve_spawn_count == 0

    lm.commit_birth(None, now_ms, is_eve=True, cursed=True)
    assert lm.eve_spawn_count == 0

    normal_birth = lm.assign_birth([], now_ms, next_entity_id=5, cursed=False)
    assert normal_birth.is_eve and not normal_birth.cursed
    lm.commit_birth(normal_birth.mother_entity_id, now_ms, is_eve=normal_birth.is_eve)
    assert lm.eve_spawn_count == 1


def test_release_carry_links_finds_unblocked_tile(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        500: _obj(500, "Wall", permanent=True, blocks_walking=True),
    }
    bundle = _bundle(objs)
    persistence = PersistenceWorker(tmp_path / "carry.db")
    persistence.start()
    try:
        engine = TickEngine(world_bundle=bundle, persistence=persistence)
        mom, _ = engine.spawn_player_session(1, "mom")
        baby, _ = engine.spawn_player_session(2, "baby")
        mom.x = mom.y = baby.x = baby.y = 5
        mom.held_player_id, baby.carried_by_entity_id = baby.entity_id, mom.entity_id
        engine.grid.set_tile(5, 5, TileState(object_id=500))

        engine._release_carry_links(mom)  # pyright: ignore[reportPrivateUsage]
        assert mom.held_player_id == 0
        assert baby.carried_by_entity_id == 0
        assert (baby.x, baby.y) != (5, 5)
        assert engine.grid.get_tile(baby.x, baby.y).object_id == 0
    finally:
        persistence.shutdown_and_flush()


def test_animal_fallback_move_cancels_dest_old_timers() -> None:
    objs = {300: _obj(300, "Rabbit"), 301: _obj(301, "Carrot"), 302: _obj(302, "Fed Rabbit")}
    rules = (
        _rule(-1, 300, 0, 300, auto_decay_seconds=5, move=6, desired_move_dist=1),
        _rule(300, 301, 0, 302),
    )
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    entities = EntityTable()
    now_ms = 10_000

    grid.set_tile(0, 0, TileState(object_id=300, decay_eta_ms=now_ms))
    wheel.schedule_tile(0, 0, 300, now_ms, slot_index=-1)
    grid.set_tile(1, 0, TileState(object_id=301, decay_eta_ms=now_ms + 50_000))
    wheel.schedule_tile(1, 0, 301, now_ms + 50_000, slot_index=-1)
    wheel.schedule_tile(1, 0, 301, now_ms + 20_000, slot_index=0)
    wheel.schedule_tile(1, 0, 301, now_ms + 25_000, slot_index=encode_sub_slot_index(0, 0))

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=now_ms,
        rng=_DetRng(3),
        changed_tiles_by_chunk=changed,
        decay_events=events,
        entities=entities,
        animal_motion=None,
    )
    assert grid.get_tile(1, 0).object_id == 302
    assert wheel.pop_due(now_ms + 60_000) == []
