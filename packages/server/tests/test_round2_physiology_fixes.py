"""Round 2 regression tests for physiology, container decay, lineage, and hazard fixes."""

from __future__ import annotations

import random
from pathlib import Path

import msgspec
import pytest
from onelife_schema import (
    DeathSummary,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.physiology import compute_clothing_r, step_physiology
from onelife_server.core.step_kernel import AuditEventDelta, SimInputCommand
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops_hazards import try_heal_tile_action_impl
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_drop import FLOOR_DECAY_SLOT_INDEX
from onelife_server.world.decay_ops_player import process_player_item_decays
from onelife_server.world.decay_ops_player_slots import decay_slot_sequence
from onelife_server.world.decay_ops_tile_slots import process_contained_slot_decay
from onelife_server.world.entities import EntityTable
from onelife_server.world.lifecycle_ops import step_all_physiology
from onelife_server.world.lifecycle_ops_death import settle_player_death
from onelife_server.world.lineage import EVE_SPIRAL_STEP_TILES, LineageManager
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.tick_engine_events import filter_tick_commands
from onelife_server.world.timing_wheel import DecayTimingWheel, encode_sub_slot_index

from packages.server.tests.test_property_ownership_helpers import obj as _base_obj


class _DetRng(random.Random):
    """Deterministic RNG subclass for non-cryptographic simulation tests."""


def _obj(oid: int, name: str = "Item", **kw: object) -> ServerObjectDef:
    base = _base_obj(oid, name, raw_description=name)
    defaults: dict[str, object] = {"containable": True, "contain_size": 1.0, "slot_size": 1.0}
    defaults.update(kw)
    return msgspec.structs.replace(base, **defaults)  # type: ignore[arg-type]


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
    epoch_auto_decay: int = 0,
) -> TransitionRule:
    return TransitionRule(
        actor,
        target,
        new_actor,
        new_target,
        auto_decay_seconds,
        epoch_auto_decay,
        0.0,
        0.0,
        False,
        False,
        False,
        False,
        False,
        False,
        0,
        0,
    )


def _bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
    ground_heat: dict[int, float] | None = None,
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=1,
        data_version=1,
        source_commit="test",
        objects=objects,
        transitions=transitions,
        categories={},
        ground_heat=ground_heat or {},
    )


def _nested_container_fixture() -> tuple[ServerWorldBundle, tuple[TransitionRule, ...]]:
    objs = {
        100: _obj(100, "Outer Basket", num_slots=2, slot_size=2.0),
        101: _obj(101, "Old Pouch", num_slots=4, slot_size=2.0, slot_time_stretch=2.0),
        102: _obj(102, "Small Pouch", num_slots=1, slot_size=1.0, slot_time_stretch=0.5),
        201: _obj(201, "Big Stone", contain_size=2.0),
        202: _obj(202, "Permanent Root", permanent=True, contain_size=0.5),
        203: _obj(203, "Small Berry", contain_size=1.0),
        204: _obj(204, "Extra Berry", contain_size=1.0),
    }
    rules = (_rule(-1, 101, 0, 102, auto_decay_seconds=5),)
    return _bundle(objs, rules), rules


def test_l1_container_decay_filters_restretches_and_spills_l2_player_slots() -> None:
    bundle, rules = _nested_container_fixture()
    tidx = build_transition_index(rules)
    now_ms = 10_000
    spilled: list[tuple[int, int]] = []
    changed, n_ids, _, n_sub_ids, n_sub_etas = decay_slot_sequence(
        container_oid=100,
        contained_ids=(101,),
        contained_etas_ms=(now_ms,),
        contained_sub_ids=((201, 202, 203, 204),),
        contained_sub_etas_ms=((15_000, 15_000, 12_000, 14_000),),
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=now_ms,
        rng=_DetRng(1),
        spilled_out=spilled,
    )
    assert changed
    assert n_ids == (102,)
    assert n_sub_ids == ((203,),)
    assert n_sub_etas == ((18_000,),)
    assert spilled == [(201, 20_000), (202, 20_000), (204, 18_000)]


def test_l1_container_decay_filters_restretches_and_reschedules_l2_tile_slots() -> None:
    bundle, rules = _nested_container_fixture()
    tidx = build_transition_index(rules)
    now_ms = 10_000

    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    grid.set_tile(
        0,
        0,
        TileState(
            object_id=100,
            contained_ids=(101,),
            contained_decay_etas_ms=(now_ms,),
            contained_sub_ids=((201, 202, 203, 204),),
            contained_sub_etas_ms=((15_000, 15_000, 12_000, 14_000),),
        ),
    )
    for s_idx, (s_oid, s_eta) in enumerate(
        ((201, 15_000), (202, 15_000), (203, 12_000), (204, 14_000))
    ):
        wheel.schedule_tile(0, 0, s_oid, s_eta, slot_index=encode_sub_slot_index(0, s_idx))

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
        expected_oid=101,
        expected_eta_ms=now_ms,
        now_ms=now_ms,
        rng=_DetRng(2),
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    tile = grid.get_tile(0, 0)
    assert tile.contained_ids == (102,)
    assert tile.contained_sub_ids == ((203,),)
    assert tile.contained_sub_etas_ms == ((18_000,),)

    # Old L2 timers at 12_000/14_000/15_000 must be cancelled
    due_early = [e for e in wheel.pop_due(17_999) if (e.x, e.y) == (0, 0)]
    assert due_early == []
    due_at_18k = [e for e in wheel.pop_due(18_000) if (e.x, e.y) == (0, 0)]
    assert len(due_at_18k) == 1
    assert due_at_18k[0].expected_object_id == 203
    assert due_at_18k[0].slot_index == encode_sub_slot_index(0, 0)

    dropped_oids = sorted(
        td.object_id for tds in changed.values() for td in tds if (td.x, td.y) != (0, 0)
    )
    assert dropped_oids == [201, 202, 204]


def test_held_decay_to_floor_drops_into_floor_layer_and_schedules_floor_slot() -> None:
    objs = {
        10: _obj(10, "Floor Kit"),
        11: _obj(11, "Pine Floor", floor=True),
        50: _obj(50, "Berry", blocks_walking=False),
    }
    rules = (
        _rule(-1, 10, 0, 11, auto_decay_seconds=5),
        _rule(-1, 11, 0, 0, auto_decay_seconds=15),
    )
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.set_tile(3, 3, TileState(object_id=50))
    wheel = DecayTimingWheel()
    entities = EntityTable()
    ent = entities.spawn_player(1, "p1", x=3, y=3, age=20.0)
    ent.held_object_id, ent.held_decay_eta_ms = 10, 5_000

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
        rng=_DetRng(3),
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    assert dirty
    assert ent.held_object_id == 0
    tile = grid.get_tile(3, 3)
    assert tile.object_id == 50
    assert tile.floor_id == 11
    assert tile.floor_decay_eta_ms == 20_000
    due = wheel.pop_due(20_000)
    assert any(
        e.x == 3
        and e.y == 3
        and e.expected_object_id == 11
        and e.slot_index == FLOOR_DECAY_SLOT_INDEX
        for e in due
    )


def test_held_decay_unholdable_expands_or_falls_back_to_center_when_full() -> None:
    objs = {
        10: _obj(10, "Growing Box", num_slots=1, slot_size=1.0),
        12: _obj(
            12, "Fixed Chest", permanent=True, blocks_walking=True, num_slots=1, slot_size=1.0
        ),
        99: _obj(99, "Gem", containable=True, contain_size=1.0),
        500: _obj(500, "Wall", permanent=True, blocks_walking=True),
    }
    rules = (_rule(-1, 10, 0, 12, auto_decay_seconds=5),)
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)

    # Case A: radius 0..8 full -> expands to find (9, 0)
    grid_a = ChunkGrid()
    for dy in range(-8, 9):
        for dx in range(-8, 9):
            grid_a.set_tile(dx, dy, TileState(object_id=500))
    wheel_a = DecayTimingWheel()
    ents_a = EntityTable()
    ent_a = ents_a.spawn_player(1, "p1", x=0, y=0, age=20.0)
    ent_a.held_object_id, ent_a.held_decay_eta_ms = 10, 5_000
    ent_a.held_contained_ids, ent_a.held_contained_etas_ms = (99,), (0,)
    changed_a: dict[ChunkCoord, list[TileDelta]] = {}
    process_player_item_decays(
        entities=ents_a,
        grid=grid_a,
        timing_wheel=wheel_a,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=5_000,
        rng=_DetRng(4),
        changed_tiles_by_chunk=changed_a,
        decay_events=[],
    )
    assert ent_a.held_object_id == 0
    placed_a = [td for tds in changed_a.values() for td in tds if td.object_id == 12]
    assert len(placed_a) == 1
    assert max(abs(placed_a[0].x), abs(placed_a[0].y)) == 9
    assert grid_a.get_tile(placed_a[0].x, placed_a[0].y).contained_ids == (99,)

    # Case B: radius 0..16 completely full -> falls back to player's current tile (0, 0)
    grid_b = ChunkGrid()
    for dy in range(-16, 17):
        for dx in range(-16, 17):
            grid_b.set_tile(dx, dy, TileState(object_id=500))
    wheel_b = DecayTimingWheel()
    ents_b = EntityTable()
    ent_b = ents_b.spawn_player(1, "p2", x=0, y=0, age=20.0)
    ent_b.held_object_id, ent_b.held_decay_eta_ms = 10, 5_000
    ent_b.held_contained_ids, ent_b.held_contained_etas_ms = (99,), (0,)
    process_player_item_decays(
        entities=ents_b,
        grid=grid_b,
        timing_wheel=wheel_b,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=5_000,
        rng=_DetRng(5),
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert ent_b.held_object_id == 0
    center = grid_b.get_tile(0, 0)
    # Round 3 P1 safety: never overwrite an occupied/permanent center tile
    assert center.object_id == 500
    assert center.contained_ids == ()


def test_lineage_eve_spawn_advances_past_skipped_non_temperate_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    objs = {19: _obj(19, "Eve", is_person=True, male=False)}
    bundle = _bundle(objs, ground_heat={0: 0.0, 6: 1.0})

    # Steps 1, 2, 4 are non-temperate biome 6; steps 3 and 5 are temperate biome 0
    temperate_xs = {-3 * EVE_SPIRAL_STEP_TILES, -5 * EVE_SPIRAL_STEP_TILES}

    def _fake_biome(x: int, _y: int, _seed: int, _bundle: ServerWorldBundle) -> int:
        return 0 if x in temperate_xs else 6

    monkeypatch.setattr("onelife_server.world.lineage.get_biome", _fake_biome)

    lm = LineageManager(objs, world_bundle=bundle, eve_spawn_count=1)
    b1 = lm.assign_birth([], 1_000, next_entity_id=10)
    assert b1.is_eve
    assert b1.birth_x == -3 * EVE_SPIRAL_STEP_TILES
    lm.commit_birth(b1.mother_entity_id, 1_000, is_eve=b1.is_eve)
    assert lm.eve_spawn_count == 4

    b2 = lm.assign_birth([], 2_000, next_entity_id=11)
    assert b2.is_eve
    assert b2.birth_x == -5 * EVE_SPIRAL_STEP_TILES
    assert (b2.birth_x, b2.birth_y) != (b1.birth_x, b1.birth_y)
    lm.commit_birth(b2.mother_entity_id, 2_000, is_eve=b2.is_eve)
    assert lm.eve_spawn_count == 6

    # Cursed Eve must not advance eve_spawn_count
    bc = lm.assign_birth([], 3_000, next_entity_id=12, cursed=True, curse_score=3)
    assert bc.is_eve and bc.cursed
    lm.commit_birth(bc.mother_entity_id, 3_000, is_eve=bc.is_eve)
    assert lm.eve_spawn_count == 6


def test_grave_epitaph_age_matches_death_summary_int_truncation() -> None:
    entities = EntityTable()
    ent = entities.spawn_player(1, "p1", x=2, y=2, age=17.9, soul_id="soul-1")
    ent.character_name = "Alice"
    bundle = _bundle({87: _obj(87, "Fresh Grave")})
    tidx = build_transition_index(())
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    per_session: dict[int, list[bytes]] = {}
    epitaphs: list[str] = []

    def _write_meta(_gx: int, _gy: int, text: str) -> int:
        epitaphs.append(text)
        return 1

    settle_player_death(
        ent,
        death_reason="starvation",
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        grave_object_id=87,
        now_ms=10_000,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        remove_session_fn=lambda sid: (entities.remove_session(sid), None)[1],
        changed_tiles_by_chunk={},
        phys_events=[],
        per_session=per_session,
        write_grave_metadata_fn=_write_meta,
    )
    summary = msgspec.msgpack.decode(per_session[1][1], type=DeathSummary)
    assert summary.age_years == 17
    assert epitaphs == ["ALICE (age 17, starvation)"]


def test_carried_baby_temperature_matches_hunger_rate_no_double_dampening() -> None:
    objs = {19: _obj(19, "Person", is_person=True, male=False)}
    bundle = _bundle(
        objs, ground_heat={0: -1.0, 1: -1.0, 2: -1.0, 3: -1.0, 4: -1.0, 5: -1.0, 6: -1.0}
    )
    tidx = build_transition_index(())
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    entities = EntityTable()
    mom = entities.spawn_player(1, "mom", x=0, y=0, age=22.0)
    baby = entities.spawn_player(2, "baby", x=0, y=0, age=0.5)
    mom.held_player_id = baby.entity_id
    baby.carried_by_entity_id = mom.entity_id
    baby.food, baby.max_food = 4, 4

    step_all_physiology(
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=bundle,
        world_seed=42,
        epoch_seconds=3600,
        grave_object_id=87,
        now_ms=1_000,
        dt_sec=1.0,
        seconds_per_year=60.0,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        remove_session_fn=lambda sid: (entities.remove_session(sid), None)[1],
        changed_tiles_by_chunk={},
        phys_events=[],
        per_session={},
    )
    expected = step_physiology(
        age=0.5,
        food=4,
        yum_bonus=0,
        hunger_acc_sec=0.0,
        dt_sec=1.0,
        ground_heat=-1.0 * 0.25,
        nearby_heat=0.0,
        clothing_r=compute_clothing_r({}),
        indoor_r=0.0,
        seconds_per_year=60.0,
        now_ms=1_000,
    )
    assert baby.temperature == pytest.approx(expected.new_temperature)
    assert baby.hunger_acc_sec == pytest.approx(expected.new_hunger_acc_sec)


def test_try_heal_tile_action_and_filter_tick_commands_forward_epoch_seconds(
    tmp_path: Path,
) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        192: _obj(192, "Bandage"),
        191: _obj(191, "Used Pad"),
    }
    # epoch_auto_decay = 2 => 2 * epoch_seconds
    rules = (_rule(-1, 191, 0, 0, epoch_auto_decay=2),)
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    now_ms = 10_000
    custom_epoch = 120

    # 1) Direct try_heal_tile_action_impl forwarding
    entities = EntityTable()
    healer = entities.spawn_player(1, "h", x=0, y=0, age=20.0)
    healer.held_object_id = 192
    healer.bleeding_until_ms = healer.bleed_lethal_at_ms = now_ms + 20_000
    per_session: dict[int, list[bytes]] = {}
    handled, ok = try_heal_tile_action_impl(
        healer,
        "use",
        0,
        0,
        entities,
        objs,
        now_ms,
        per_session,
        transition_index=tidx,
        epoch_seconds=custom_epoch,
    )
    assert handled and ok
    assert healer.held_object_id == 191
    assert healer.held_decay_eta_ms == now_ms + 2 * custom_epoch * 1000

    # 2) filter_tick_commands forwarding epoch_seconds
    persistence = PersistenceWorker(tmp_path / "heal_epoch.db")
    persistence.start()
    try:
        engine = TickEngine(world_bundle=bundle, persistence=persistence)
        p, _ = engine.spawn_player_session(1, "p1")
        p.x = p.y = 0
        p.age = 20.0
        p.held_object_id = 192
        p.bleeding_until_ms = p.bleed_lethal_at_ms = now_ms + 20_000

        cmd = SimInputCommand(1, p.entity_id, TileAction(seq=1, x=0, y=0, action="use"))
        rem, heal_dirty = filter_tick_commands(engine, (cmd,), now_ms, epoch_seconds=custom_epoch)
        assert rem == ()
        assert heal_dirty is True
        assert p.held_object_id == 191
        assert p.held_decay_eta_ms == now_ms + 2 * custom_epoch * 1000
    finally:
        persistence.shutdown_and_flush()
