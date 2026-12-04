"""R4 Track D review fixes: animal doors, death property guard, heat LOS, medical, craving & yum."""

from __future__ import annotations

import random
from pathlib import Path

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ChatEvent,
    PlayerStatsUpdate,
    ServerObjectDef,
    ServerWorldBundle,
    TransitionRule,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops_hazards import (
    HEAL_EMPTY_CONTAINER_MAP,
    YELLOW_FEVER_OBJECT_ID,
    compute_animal_step,
    heal_bleeding_impl,
    try_heal_tile_action_impl,
)
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.craving_pool import build_edible_craving_pool, is_eligible_craving_food
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lifecycle_ops import sample_nearby_heat, step_all_physiology
from onelife_server.world.property_ops_manager import PropertyManager
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_property_ownership_helpers import obj as make_obj
from packages.server.tests.test_property_ownership_helpers import rule as make_rule

FENCE_OID = 2959
WALL_OID = 500
GRAVE_OID = 87
ROCK_OID = 31
BERRY_OID = 33
HAT_OID = 34
FIRE_OID = 82
WOLF_OID = 400
SPRINGY_DOOR_OID = 2757
INSULATED_DOOR_OID = 2760
OPEN_DOORWAY_OID = 2761


def _obj(oid: int, name: str, **kw: object) -> ServerObjectDef:
    return msgspec.structs.replace(make_obj(oid, name), **kw)  # type: ignore[arg-type]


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


def _grid0() -> ChunkGrid:
    g = ChunkGrid()
    g.ensure_chunk((0, 0))
    return g


def _build_fence_ring(
    pm: PropertyManager,
    grid: ChunkGrid,
    owner: PlayerEntity,
    objs: dict[int, ServerObjectDef],
    bounds: tuple[int, int, int, int] = (0, 0, 4, 4),
    now_ms: int = 1_000,
) -> None:
    x0, y0, x1, y1 = bounds
    perimeter = [(x, y) for x in range(x0, x1 + 1) for y in (y0, y1)] + [
        (x, y) for y in range(y0 + 1, y1) for x in (x0, x1)
    ]
    for x, y in perimeter:
        grid.set_tile(x, y, TileState(object_id=FENCE_OID))
        pm.claim_tile(
            x, y, owner, object_id=FENCE_OID, world_objects=objs, now_ms=now_ms, grid=grid
        )


def test_fix1_compute_animal_step_blocks_springy_and_insulated_doors() -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        WOLF_OID: _obj(WOLF_OID, "Wolf", permanent=True, blocks_walking=False),
        SPRINGY_DOOR_OID: _obj(
            SPRINGY_DOOR_OID,
            "Springy Wooden Door",
            raw_description="Springy Wooden Door# Installed +horizontalSpringyDoor +blocksMoving",
            wall_layer=True,
            blocks_walking=False,
            r_value=0.0,
        ),
        INSULATED_DOOR_OID: _obj(
            INSULATED_DOOR_OID,
            "Insulated Door",
            raw_description="Insulated Door# Installed",
            wall_layer=True,
            blocks_walking=False,
            r_value=0.6,
        ),
        OPEN_DOORWAY_OID: _obj(
            OPEN_DOORWAY_OID,
            "Open Doorway",
            raw_description="Open Doorway",
            wall_layer=True,
            blocks_walking=False,
            r_value=0.0,
        ),
    }
    chase_rule = msgspec.structs.replace(
        make_rule(-1, WOLF_OID, 0, WOLF_OID), move=1, desired_move_dist=2
    )
    ents = EntityTable()
    prey = ents.spawn_player(1, "prey", x=4, y=2, age=20.0)
    rng = random.Random(42)  # noqa: S311

    # 1. Springy door (+blocksMoving) blocks wolf
    grid = _grid0()
    grid.set_tile(1, 2, TileState(object_id=WOLF_OID))
    grid.set_tile(2, 2, TileState(object_id=SPRINGY_DOOR_OID))
    nx, ny = compute_animal_step(
        x=1, y=2, rule=chase_rule, players=[prey], grid=grid, world_objects=objs, rng=rng
    )
    assert (nx, ny) == (1, 2)

    # 2. Insulated door (r_value > 0) blocks wolf
    grid.set_tile(2, 2, TileState(object_id=INSULATED_DOOR_OID))
    nx2, ny2 = compute_animal_step(
        x=1, y=2, rule=chase_rule, players=[prey], grid=grid, world_objects=objs, rng=rng
    )
    assert (nx2, ny2) == (1, 2)

    # 3. Plain uninsulated wall_layer doorway without +blocksMoving remains passable
    grid.set_tile(2, 2, TileState(object_id=OPEN_DOORWAY_OID))
    nx3, ny3 = compute_animal_step(
        x=1, y=2, rule=chase_rule, players=[prey], grid=grid, world_objects=objs, rng=rng
    )
    assert (nx3, ny3) == (4, 2)


def test_fix2_physiology_death_passes_property_manager_to_protect_enclosed_claim(
    tmp_path: Path,
) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        FENCE_OID: _obj(FENCE_OID, "Property Fence", permanent=True, blocks_walking=True),
        ROCK_OID: _obj(ROCK_OID, "Stone", permanent=False, blocks_walking=False),
        BERRY_OID: _obj(BERRY_OID, "Berry", permanent=False, blocks_walking=False, food_value=4),
        HAT_OID: _obj(HAT_OID, "Hat", permanent=False, blocks_walking=False, clothing="h"),
        GRAVE_OID: _obj(GRAVE_OID, "Fresh Grave", permanent=True, blocks_walking=False),
    }
    now_sec = [100.0]
    worker = PersistenceWorker(tmp_path / "r4_fix2.sqlite", flush_interval_sec=5.0)
    worker.start()
    try:
        engine = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker,
            rng_seed=17,
            clock_fn=lambda: now_sec[0],
        )
        owner, _ = engine.spawn_player_session(1, "owner", soul_id="owner_r4_2")
        stranger, _ = engine.spawn_player_session(2, "stranger", soul_id="stranger_r4_2")
        engine.grid.ensure_chunk((0, 0))
        for y in range(-2, 8):
            for x in range(-2, 8):
                engine.grid.set_tile(x, y, TileState(object_id=0))
        _build_fence_ring(engine.property_manager, engine.grid, owner, objs, now_ms=100_000)

        # Place stranger just outside fence with adjacent tiles occupied so drop search fans out
        stranger.x, stranger.y = 5, 2
        for ty in (1, 2, 3):
            engine.grid.set_tile(5, ty, TileState(object_id=ROCK_OID))
        stranger.held_object_id = BERRY_OID
        stranger.clothing_slots["h"] = HAT_OID
        stranger.bleeding_until_ms = 99_000
        stranger.bleed_lethal_at_ms = 99_000

        engine.step_once()

        # Interior (1..3, 1..3) of locked property must remain completely untouched
        assert all(
            engine.grid.get_tile(ix, iy).object_id == 0 for iy in range(1, 4) for ix in range(1, 4)
        )
        # Belongings and grave must be placed outside the property
        outside_oids = {
            engine.grid.get_tile(x, y).object_id
            for y in range(-2, 8)
            for x in range(5, 10)
            if engine.grid.get_tile(x, y).object_id in (BERRY_OID, HAT_OID, GRAVE_OID)
        }
        assert outside_oids == {BERRY_OID, HAT_OID, GRAVE_OID}
    finally:
        worker.shutdown_and_flush()


def test_fix3_sample_nearby_heat_respects_wall_obstruction() -> None:
    objs = {
        WALL_OID: _obj(WALL_OID, "Stone Wall", permanent=True, blocks_walking=True),
        FIRE_OID: _obj(FIRE_OID, "Hot Fire", permanent=True, blocks_walking=False, heat_value=20),
        31: _obj(31, "Hot Stone", permanent=False, blocks_walking=False, heat_value=10),
    }
    grid = _grid0()
    grid.set_tile(2, 0, TileState(object_id=FIRE_OID))

    # Open line-of-sight: fire warms player at (0, 0)
    assert sample_nearby_heat(grid, objs, 0, 0) > 0.0

    # Solid wall between (0, 0) and (2, 0) blocks outdoor fire radiation
    grid.set_tile(1, 0, TileState(object_id=WALL_OID))
    assert sample_nearby_heat(grid, objs, 0, 0) == 0.0

    # Diagonal corner wall also blocks fire at (1, 1)
    grid.set_tile(2, 0, TileState(object_id=0))
    grid.set_tile(0, 1, TileState(object_id=WALL_OID))
    grid.set_tile(1, 1, TileState(object_id=FIRE_OID))
    assert sample_nearby_heat(grid, objs, 0, 0) == 0.0

    # Same-tile and held heat sources still warm player regardless of surrounding walls
    grid.set_tile(0, 0, TileState(object_id=FIRE_OID))
    assert sample_nearby_heat(grid, objs, 0, 0) > 0.0
    grid.set_tile(0, 0, TileState(object_id=0))
    assert sample_nearby_heat(grid, objs, 0, 0, held_object_id=31) > 0.0


def test_fix4_yellow_fever_not_cured_by_suturing_or_wool_pad() -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        191: _obj(191, "Bone Needle"),
        192: _obj(192, "Needle and Thread"),
        1386: _obj(1386, "Sterile Wool Pad"),
        235: _obj(235, "Bowl"),
    }
    ents = EntityTable()
    healer = ents.spawn_player(1, "healer", x=2, y=2, age=20.0)
    patient = ents.spawn_player(2, "patient", x=3, y=2, age=20.0)
    now_ms = 10_000

    # 1. Pure yellow fever: Needle and Thread (192) does not cure or consume item
    healer.held_object_id = 192
    patient.fever_until_ms = now_ms + 35_000
    patient.fever_object_id = YELLOW_FEVER_OBJECT_ID
    patient.emote = "ill"
    ok, msg = heal_bleeding_impl(healer, patient, objs, now_ms)
    assert ok is False
    assert "黄热病" in msg and "自然消退" in msg
    assert healer.held_object_id == 192
    assert patient.fever_until_ms == now_ms + 35_000
    assert patient.fever_object_id == YELLOW_FEVER_OBJECT_ID

    # 2. Pure yellow fever via tile click with Sterile Wool Pad (1386): sends hint, no consumption
    healer.held_object_id = 1386
    per_session: dict[int, list[bytes]] = {}
    handled, dirty = try_heal_tile_action_impl(
        healer, "use", patient.x, patient.y, ents, objs, now_ms, per_session
    )
    assert handled is True and dirty is False
    assert healer.held_object_id == 1386
    assert patient.fever_until_ms == now_ms + 35_000
    msgs = [msgspec.msgpack.decode(pkt, type=ChatEvent) for pkt in per_session[healer.session_id]]
    assert any("黄热病" in m.text for m in msgs)

    # 3. Bleeding + yellow fever: heals bleeding & consumes pad, but leaves yellow fever intact
    patient.bleeding_until_ms = now_ms + 25_000
    patient.bleed_lethal_at_ms = now_ms + 25_000
    ok2, msg2 = heal_bleeding_impl(healer, patient, objs, now_ms)
    assert ok2 is True and "包扎止血" in msg2
    assert patient.bleeding_until_ms == 0 and patient.bleed_lethal_at_ms == 0
    assert patient.fever_until_ms == now_ms + 35_000
    assert patient.fever_object_id == YELLOW_FEVER_OBJECT_ID
    assert healer.held_object_id == 235


def test_fix5_needle_and_ball_of_thread_exhausts_to_bone_needle_in_six_uses() -> None:
    assert HEAL_EMPTY_CONTAINER_MAP[1126] == 191

    dummy_ids = (5601, 5602, 5603, 5604, 5605)
    objs: dict[int, ServerObjectDef] = {
        19: _obj(19, "Eve", is_person=True),
        191: _obj(191, "Bone Needle"),
        192: _obj(192, "Needle and Thread"),
        1126: _obj(1126, "Needle and Ball of Thread", num_uses=6, use_dummy_ids=dummy_ids),
    }
    for idx, did in enumerate(dummy_ids):
        objs[did] = _obj(
            did,
            f"Needle and Ball of Thread #{idx + 1}",
            is_use_dummy=True,
            use_dummy_parent=1126,
            use_dummy_index=idx,
        )

    ents = EntityTable()
    healer = ents.spawn_player(1, "healer", x=1, y=1, age=20.0)
    victim = ents.spawn_player(2, "victim", x=2, y=1, age=20.0)
    healer.held_object_id = 1126

    expected_after_use = [5605, 5604, 5603, 5602, 5601, 191]
    for step, expected_held in enumerate(expected_after_use, start=1):
        now_ms = step * 5_000
        victim.bleeding_until_ms = now_ms + 25_000
        victim.bleed_lethal_at_ms = now_ms + 25_000
        ok, _ = heal_bleeding_impl(healer, victim, objs, now_ms)
        assert ok is True
        assert healer.held_object_id == expected_held

    # 7th attempt with exhausted Bone Needle (191) must fail
    victim.bleeding_until_ms = 40_000
    victim.bleed_lethal_at_ms = 40_000
    ok7, _ = heal_bleeding_impl(healer, victim, objs, 35_000)
    assert ok7 is False
    assert healer.held_object_id == 191


def test_fix6_craving_pool_filters_alcohol_psilocybe_and_feast_plate(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        33: _obj(33, "Gooseberry", food_value=4),
        50: _obj(50, "Mutton Pie", food_value=20),
        837: _obj(837, "Psilocybe Mushroom", food_value=1),
        3358: _obj(3358, "Glass of Wine", food_value=1, alcohol=1),
        3375: _obj(3375, "Feast Plate", food_value=60),
        3376: _obj(3376, "Oversized Banquet", food_value=21),
    }

    assert is_eligible_craving_food(objs[33]) is True
    assert is_eligible_craving_food(objs[50]) is True
    assert is_eligible_craving_food(objs[837]) is False
    assert is_eligible_craving_food(objs[3358]) is False
    assert is_eligible_craving_food(objs[3375]) is False
    assert is_eligible_craving_food(objs[3376]) is False

    pool = build_edible_craving_pool(objs)
    assert pool == (33, 50)

    # TickEngine uses the same filtered pool
    worker = PersistenceWorker(tmp_path / "r4_fix6.sqlite", flush_interval_sec=5.0)
    worker.start()
    try:
        engine = TickEngine(
            world_bundle=_bundle(objs), persistence=worker, rng_seed=9, clock_fn=lambda: 10.0
        )
        assert engine._edible_canonical_ids == (33, 50)  # pyright: ignore[reportPrivateUsage]
    finally:
        worker.shutdown_and_flush()

    # step_all_physiology fallback (edible_canonical_ids=None) also excludes them
    grid = _grid0()
    ents = EntityTable()
    p = ents.spawn_player(1, "p", x=0, y=0, age=20.0)
    p.satisfied_craving_pending = True
    p.eaten_food_ids.add(33)
    step_all_physiology(
        entities=ents,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=build_transition_index(()),
        world_bundle=_bundle(objs),
        world_seed=1,
        epoch_seconds=100,
        grave_object_id=GRAVE_OID,
        now_ms=10_000,
        dt_sec=0.05,
        seconds_per_year=60.0,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        remove_session_fn=lambda _sid: None,
        changed_tiles_by_chunk={},
        phys_events=[],
        per_session={},
        edible_canonical_ids=None,
    )
    assert p.craving_id == 50


def test_fix7_player_stats_update_includes_yum_chain() -> None:
    objs = {19: _obj(19, "Eve", is_person=True)}
    grid = _grid0()
    ents = EntityTable()
    p = ents.spawn_player(1, "p", x=0, y=0, age=20.0)
    p.yum_chain = 5
    p.yum_bonus = 15
    per_session: dict[int, list[bytes]] = {}

    step_all_physiology(
        entities=ents,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=build_transition_index(()),
        world_bundle=_bundle(objs),
        world_seed=1,
        epoch_seconds=100,
        grave_object_id=GRAVE_OID,
        now_ms=10_000,
        dt_sec=0.05,
        seconds_per_year=60.0,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        remove_session_fn=lambda _sid: None,
        changed_tiles_by_chunk={},
        phys_events=[],
        per_session=per_session,
    )

    stats_msgs = [
        msgspec.msgpack.decode(pkt, type=PlayerStatsUpdate) for pkt in per_session[p.session_id]
    ]
    assert len(stats_msgs) == 1
    assert stats_msgs[0].yum_chain == 5
    assert stats_msgs[0].yum_bonus == 15
