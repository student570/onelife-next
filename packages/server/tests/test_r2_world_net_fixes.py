"""Comprehensive unit tests for all 18 Round-2 world/net/auth/persistence fixes."""

from __future__ import annotations

import random
import time
from pathlib import Path

import anyio
import msgspec
import pytest
from anyio.streams.memory import MemoryObjectSendStream
from onelife_schema import (
    PROTOCOL_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    AuthLogin,
    ChatEvent,
    ChunkDeltaBatch,
    EntityDeltaBatch,
    PlayerStatsUpdate,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    SocialUpdate,
    TileDelta,
    TransitionRule,
    VogStateUpdate,
    decode_server_msg,
)
from onelife_server.auth.account_store import (
    AccountExistsError,
    AccountStore,
    SoulAlreadyBoundError,
)
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    FoodChangedDelta,
    HeldChangedDelta,
    StepDeltas,
    TileChangedDelta,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.net.admin_handlers import (
    AdminRouteContext,
    _handle_account_upsert,  # pyright: ignore[reportPrivateUsage]
    _handle_activate,  # pyright: ignore[reportPrivateUsage]
    _handle_bind_soul,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_auth import LoginRateLimiter, handle_unauthenticated_login
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world import delta_applier
from onelife_server.world.advanced_ops import AdvancedWorldState, handle_advanced_chat
from onelife_server.world.animal_motion import (
    MAX_CHASE_PATH_STEPS,
    AnimalMotionManager,
    plan_animal_path,
)
from onelife_server.world.biome_gen import (
    _TARGET_BIOME_DENSITY,  # pyright: ignore[reportPrivateUsage]
    _tile_biome,  # pyright: ignore[reportPrivateUsage]
    generate_chunk_if_absent,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops import (
    FLOOR_DECAY_SLOT_INDEX,
    process_due_decays,
)
from onelife_server.world.delta_applier import apply_step_deltas
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.lifecycle_ops import drop_player_belongings
from onelife_server.world.lineage import LineageManager
from onelife_server.world.soul_ops import handle_say_or_self_name
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel
from wsproto.events import Event as WsEvent
from wsproto.frame_protocol import CloseReason


def _obj(
    oid: int,
    name: str,
    *,
    raw_description: str = "",
    permanent: bool = False,
    blocks_walking: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    map_chance: float = 0.0,
    biomes: tuple[int, ...] = (),
    deadly_distance: int = 0,
    speed_mult: float = 1.0,
    clothing: str = "n",
    r_value: float = 0.0,
    floor: bool = False,
    wall_layer: bool = False,
    death_marker: bool = False,
    writable: bool = False,
    may_have_metadata: bool = False,
    food_value: int = 0,
    rideable: bool = False,
    is_person: bool = False,
    monument_call: bool = False,
    monument_step: bool = False,
    apocalypse_trigger: bool = False,
    num_slots: int = 0,
    containable: bool = False,
    slot_size: float = 1.0,
    contain_size: float = 1.0,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=raw_description or name,
        base_name=name,
        biomes=biomes,
        permanent=permanent,
        min_pickup_age=3,
        max_pickup_age=100,
        containable=containable,
        contain_size=contain_size,
        vert_slot_rot=0.0,
        held_in_hand=False,
        rideable=rideable,
        blocks_walking=blocks_walking,
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        map_chance=map_chance,
        heat_value=0,
        r_value=r_value,
        food_value=food_value,
        speed_mult=speed_mult,
        clothing=clothing,
        deadly_distance=deadly_distance,
        use_distance=1,
        num_slots=num_slots,
        slot_size=slot_size,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=is_person,
        race=1,
        person_no_spawn=False,
        male=False,
        death_marker=death_marker,
        home_marker=False,
        floor=floor,
        floor_hugging=False,
        wall_layer=wall_layer,
        apocalypse_trigger=apocalypse_trigger,
        monument_step=monument_step,
        monument_done=False,
        monument_call=monument_call,
        become_use_target=0,
        var_is_numeral=False,
        use_var_serial_numbers=False,
        writable=writable,
        may_have_metadata=may_have_metadata,
    )


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
    move: int = 0,
    desired_move_dist: int = 1,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=auto_decay_seconds,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
        move=move,
        desired_move_dist=desired_move_dist,
    )


def _bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
    ground_heat: dict[int, float] | None = None,
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="r2-tests",
        objects=objects,
        categories={},
        transitions=transitions,
        ground_heat=ground_heat if ground_heat is not None else {0: 0.0, 3: 0.0},
    )


# ---------------------------------------------------------------------------
# Fix #1: Nested sub-containers & floor decay persistence, no WeakKeyDictionary
# ---------------------------------------------------------------------------
def test_r2_fix01_sub_containers_floor_decay_persistence_and_delta_applier(tmp_path: Path) -> None:
    assert not hasattr(delta_applier, "_TILE_SUB_CONTAINED")
    assert not hasattr(delta_applier, "_ENTITY_HELD_SUB_CONTAINED")

    # 1. ChunkSnapshot round-trip preserves sub-contained & floor_decay_eta_ms, plus legacy compat
    grid = ChunkGrid()
    grid.set_tile(
        2,
        3,
        TileState(
            object_id=50,
            contained_ids=(60, 61),
            contained_decay_etas_ms=(10_000, 20_000),
            floor_id=3290,
            contained_sub_ids=((70, 71), ()),
            contained_sub_etas_ms=((15_000, 16_000), ()),
            floor_decay_eta_ms=99_000,
        ),
    )
    batch = grid.build_chunk_delta_batch((0, 0))
    td = next(t for t in batch.tiles if (t.x, t.y) == (2, 3))
    assert td.contained_sub_ids == ((70, 71), ())

    raw = grid.encode_chunk((0, 0))
    grid2 = ChunkGrid()
    grid2.restore_chunk_snapshot((0, 0), raw)
    restored = grid2.get_tile(2, 3)
    assert restored.contained_sub_ids == ((70, 71), ())
    assert restored.contained_sub_etas_ms == ((15_000, 16_000), ())
    assert restored.floor_decay_eta_ms == 99_000

    # Legacy snapshot without tile_sub_contained / tile_floor_decay_etas still restores
    from onelife_server.world.chunk_grid import CHUNK_SNAPSHOT_VERSION

    legacy_raw = msgspec.msgpack.encode(
        {
            "schema_version": CHUNK_SNAPSHOT_VERSION,
            "cx": 0,
            "cy": 0,
            "tiles": [(1, 1, 50, [60], 0, 0, 1.0, [0], 3290)],
        }
    )
    grid3 = ChunkGrid()
    grid3.restore_chunk_snapshot((0, 0), legacy_raw)
    assert grid3.get_tile(1, 1).floor_id == 3290
    assert grid3.get_tile(1, 1).contained_sub_ids == ()
    assert grid3.get_tile(1, 1).floor_decay_eta_ms == 0

    # rebuild_from_grid restores FLOOR_DECAY_SLOT_INDEX (-2)
    tw = DecayTimingWheel()
    tw.rebuild_from_grid(grid2)
    due = tw.pop_due(100_000)
    assert any(
        e.x == 2 and e.y == 3 and e.slot_index == FLOOR_DECAY_SLOT_INDEX and e.eta_ms == 99_000
        for e in due
    )

    # 2. delta_applier: held heavy speed_mult, yum_chain, floor cancel, sub_contained
    objs = {
        19: _obj(19, "Eve", is_person=True),
        50: _obj(50, "Cart", num_slots=2, speed_mult=0.75),
        60: _obj(60, "Basket", num_slots=2, containable=True),
        70: _obj(70, "Berry", containable=True),
        3290: _obj(3290, "Pine Floor", floor=True),
    }
    b = _bundle(objs)
    t_idx = build_transition_index(())
    ents = EntityTable()
    p = ents.spawn_player(1, "p1", x=5, y=5)
    wheel = DecayTimingWheel()
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    wheel.schedule_tile(2, 3, 3290, 99_000, slot_index=FLOOR_DECAY_SLOT_INDEX)
    deltas = StepDeltas(
        moves=(),
        tile_changes=(
            TileChangedDelta(x=2, y=3, new_object_id=0, floor_id=0, floor_decay_eta_ms=0),
        ),
        held_changes=(
            HeldChangedDelta(
                entity_id=p.entity_id,
                new_held_object_id=50,
                new_held_contained_ids=(60,),
                new_held_contained_etas_ms=(0,),
                new_held_decay_eta_ms=0,
                new_held_contained_sub_ids=((70,),),
                new_held_contained_sub_etas_ms=((12_000,),),
            ),
        ),
        food_changes=(
            FoodChangedDelta(
                entity_id=p.entity_id,
                new_food=10,
                new_yum_bonus=2,
                last_ate_id=70,
                new_eaten_food_ids=frozenset({70}),
            ),
        ),
        clothing_changes=(),
        mount_changes=(),
        audit_events=(),
    )
    apply_step_deltas(
        deltas=deltas,
        entities=ents,
        grid=grid2,
        timing_wheel=wheel,
        transition_index=t_idx,
        world_bundle=b,
        rng_seed=1,
        epoch_seconds=60,
        now_ms=10_000,
        changed_tiles_by_chunk=changed,
    )
    assert abs(p.speed_mult - 0.75) < 1e-6
    assert p.held_contained_sub_ids == ((70,),)
    assert grid2.get_tile(2, 3).floor_decay_eta_ms == 0
    assert not any(e.slot_index == FLOOR_DECAY_SLOT_INDEX for e in wheel.pop_due(200_000))

    # 3. drop_player_belongings migrates held & mounted sub-contained
    p.mounted_object_id = 50
    p.mounted_contained_ids = (60,)
    p.mounted_contained_etas_ms = (0,)
    p.mounted_contained_sub_ids = ((70,),)
    p.mounted_contained_sub_etas_ms = ((14_000,),)
    drop_player_belongings(
        p,
        grid=grid2,
        timing_wheel=wheel,
        transition_index=t_idx,
        epoch_seconds=60,
        now_ms=10_000,
        changed_tiles_by_chunk=changed,
        world_objects=objs,
    )
    assert p.held_contained_sub_ids == ()
    assert p.mounted_contained_sub_ids == ()
    dropped_tiles = [st for _, _, st in grid2.iter_chunk_tiles((0, 0)) if st.object_id == 50]
    assert len(dropped_tiles) == 2
    assert all(st.contained_sub_ids == ((70,),) for st in dropped_tiles)

    # 4. decay_ops: extra etas doesn't crash strict=True, popping slot pops sub_contained
    objs_dec = {
        **objs,
        51: _obj(51, "Cart2", num_slots=2),
        61: _obj(61, "RottingBasket", num_slots=2, containable=True),
    }
    b_dec = _bundle(
        objs_dec,
        transitions=(
            _rule(-1, 61, 0, 0, auto_decay_seconds=1),
            _rule(-1, 50, 0, 51, auto_decay_seconds=2),
        ),
    )
    t_dec = build_transition_index(b_dec.transitions)
    g_dec = ChunkGrid()
    w_dec = DecayTimingWheel()
    g_dec.set_tile(
        4,
        4,
        TileState(
            object_id=50,
            contained_ids=(61, 60),
            # Deliberately longer etas tuple to test truncation guard
            contained_decay_etas_ms=(1000, 0, 9999),
            contained_sub_ids=((70,), (70, 70)),
            contained_sub_etas_ms=((5000,), (6000, 7000)),
        ),
    )
    w_dec.schedule_tile(4, 4, 61, 1000, slot_index=0)
    evts: list[AuditEventDelta] = []
    process_due_decays(
        timing_wheel=w_dec,
        grid=g_dec,
        transition_index=t_dec,
        world_bundle=b_dec,
        epoch_seconds=60,
        now_ms=2000,
        rng=random.Random(1),  # noqa: S311
        changed_tiles_by_chunk={},
        decay_events=evts,
    )
    st4 = g_dec.get_tile(4, 4)
    assert st4.contained_ids == (60,)
    assert st4.contained_sub_ids == ((70, 70),)

    # Outer container transform preserves contained_sub_ids
    g_dec.set_tile(
        4,
        4,
        TileState(
            object_id=50,
            contained_ids=(60,),
            contained_decay_etas_ms=(0,),
            decay_eta_ms=3000,
            contained_sub_ids=((70, 70),),
            contained_sub_etas_ms=((6000, 7000),),
        ),
    )
    w_dec.schedule_tile(4, 4, 50, 3000, slot_index=-1)
    process_due_decays(
        timing_wheel=w_dec,
        grid=g_dec,
        transition_index=t_dec,
        world_bundle=b_dec,
        epoch_seconds=60,
        now_ms=3500,
        rng=random.Random(1),  # noqa: S311
        changed_tiles_by_chunk={},
        decay_events=evts,
    )
    assert g_dec.get_tile(4, 4).object_id == 51
    assert g_dec.get_tile(4, 4).contained_sub_ids == ((70, 70),)

    # 5. TickEngine._ensure_chunk_loaded restores FLOOR_DECAY_SLOT_INDEX from persisted SQLite
    db = tmp_path / "floor_restore.sqlite"
    fl_bundle = _bundle(
        {19: _obj(19, "Eve", is_person=True), 3290: _obj(3290, "Pine Floor", floor=True)},
        transitions=(_rule(-1, 3290, 0, 0, auto_decay_seconds=10),),
    )
    g_save = ChunkGrid()
    g_save.set_tile(33, 33, TileState(object_id=0, floor_id=3290, floor_decay_eta_ms=55_000))
    w_init = PersistenceWorker(db, flush_interval_sec=5.0)
    w_init.start()
    w_init.enqueue_chunk_snapshot((1, 1), g_save.encode_chunk((1, 1)))
    w_init.shutdown_and_flush()

    worker = PersistenceWorker(db, flush_interval_sec=5.0)
    worker.start()
    try:
        eng = TickEngine(
            world_bundle=fl_bundle,
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: 50.0,
        )
        eng._ensure_chunk_loaded((1, 1), 50_000)  # pyright: ignore[reportPrivateUsage]
        due_fl = eng.timing_wheel.pop_due(60_000)
        assert any(
            e.x == 33 and e.y == 33 and e.slot_index == FLOOR_DECAY_SLOT_INDEX for e in due_fl
        )
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fixes #2, #3, #4: Biome latitude bands, density swap, gridPlacement retries
# ---------------------------------------------------------------------------
def test_r2_fix02_03_04_biome_bands_densities_and_grid_placement_retry() -> None:
    from onelife_server.world.biome_gen import _BiomeConfig  # pyright: ignore[reportPrivateUsage]

    # Fix #3: Desert (5) = 0.12, Jungle (6) = 0.18
    assert _TARGET_BIOME_DENSITY[5] == 0.12
    assert _TARGET_BIOME_DENSITY[6] == 0.18

    # Fix #2: Unconditional band match (including non-special band 3) & no [-400, -382) blind spot
    cfg = _BiomeConfig(  # pyright: ignore[reportPrivateUsage]
        biome_order=(4, 5, 6),
        weight_cdf=(0.33, 0.66, 1.0),
        special_biomes=frozenset({4, 5, 6}),
        temperate_biomes=(0, 1, 2, 3),
        use_content_bands=True,
        band_order=(4, 5, 3, 6),
        band_y_centers=(380.0, 180.0, 0.0, -240.0),
        band_thickness=160.0,
        cdf_by_biome={},
        grid_placements=(),
    )
    # Band 3 (not in special_biomes) must still return 3 unconditionally at y=0 (far from origin)
    assert _tile_biome(200, 0, 42, cfg) == 3
    # Center of desert band (+180) returns 5
    assert _tile_biome(200, 180, 42, cfg) == 5
    # Center of jungle band (-240) returns 6
    assert _tile_biome(200, -240, 42, cfg) == 6
    # [-400, -382) cyclic wrap around +380 (distance 20 <= 80) maps to arctic band 4, not blind spot
    for y in (-399, -395, -390, -385, -383):
        assert _tile_biome(200, y, 42, cfg) == 4

    # Fix #4: gridPlacement retries within gx x gy cell to find matching biome
    iron_vein = _obj(
        555,
        "Iron Vein",
        raw_description="Iron Vein +gridPlacement8x8",
        permanent=True,
        biomes=(1,),
    )
    b = _bundle(
        {555: iron_vein},
        ground_heat={0: 0.0, 1: 0.0, 2: 0.0, 3: 0.0},
    )
    grid = ChunkGrid()
    placed_iron = 0
    for cy in range(-1, 2):
        for cx in range(-1, 2):
            generate_chunk_if_absent(grid, (cx, cy), b, 12345)
            for _, _, st in grid.iter_chunk_tiles((cx, cy)):
                if st.object_id == 555:
                    placed_iron += 1
    assert placed_iron > 0


# ---------------------------------------------------------------------------
# Fix #5: Spawn hazard avoidance (radius 2) + 4000ms hazard immunity
# ---------------------------------------------------------------------------
def test_r2_fix05_spawn_avoids_nearby_hazard_and_grants_4s_immunity(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        418: _obj(418, "Wolf", permanent=True, deadly_distance=1),
    }
    worker = PersistenceWorker(tmp_path / "spawn.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: clk[0],
        )
        # Place a wolf 1 tile away from (0, 0)
        eng.grid.set_tile(1, 0, TileState(object_id=418))
        eve, _ = eng.spawn_player_session(1, "eve1")
        assert eve.hazard_immune_until_ms == 104_000
        # Eve must be relocated outside radius 2 of (1, 0)
        assert max(abs(eve.x - 1), abs(eve.y - 0)) > 2

        # Baby born to mother near a wolf also gets 4s immunity and relocates away from wolf
        eve.age = 22.0
        eve.food = 18
        eve.x, eve.y = 10, 10
        eng.grid.set_tile(11, 10, TileState(object_id=418))
        baby, _ = eng.spawn_player_session(2, "baby1")
        assert baby.mother_entity_id == eve.entity_id
        assert baby.hazard_immune_until_ms == 104_000
        assert max(abs(baby.x - 11), abs(baby.y - 10)) > 2
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fixes #6 & #7: _is_wall_at uses blocks_walking; indoors BFS seal rules
# ---------------------------------------------------------------------------
def test_r2_fix06_07_wall_bite_blocking_and_indoors_door_seal() -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        100: _obj(
            100, "Pine Wall", permanent=True, blocks_walking=True, wall_layer=True, r_value=0.8
        ),
        114: _obj(114, "Closed Pine Door", permanent=True, blocks_walking=True, r_value=0.0),
        115: _obj(
            115,
            "Open Pine Door",
            permanent=True,
            blocks_walking=False,
            wall_layer=True,
            r_value=0.8,
        ),
        418: _obj(418, "Wolf", permanent=True, deadly_distance=2),
    }
    grid = ChunkGrid()
    ents = EntityTable()
    p = ents.spawn_player(1, "p1", x=0, y=0)
    adv = AdvancedWorldState()

    # Closed door (blocks_walking=True, wall_layer=False) blocks wolf bite at (2, 0)
    grid.set_tile(1, 0, TileState(object_id=114))
    grid.set_tile(2, 0, TileState(object_id=418))
    assert adv.check_deadly_hazards(ents, grid, objs, 10_000) == []

    # Open door (blocks_walking=False, wall_layer=True) does NOT block wolf bite
    grid.set_tile(1, 0, TileState(object_id=115))
    assert adv.check_deadly_hazards(ents, grid, objs, 10_000) == [p]

    # Fix #7: Indoors BFS — closed door (r_value=0.0, blocks_walking=True) seals cleanly
    room = ChunkGrid()
    for x in range(0, 5):
        room.set_tile(x, 0, TileState(object_id=100))
        room.set_tile(x, 4, TileState(object_id=100))
    for y in range(0, 5):
        room.set_tile(0, y, TileState(object_id=100))
        room.set_tile(4, y, TileState(object_id=100))
    room.set_tile(2, 0, TileState(object_id=114))
    is_in, avg_r = compute_indoors_status(room, objs, 2, 2)
    assert is_in is True
    assert avg_r >= 0.75

    # Open door (blocks_walking=False, wall_layer=True) breaks the seal!
    room.set_tile(2, 0, TileState(object_id=115))
    is_in_open, _ = compute_indoors_status(room, objs, 2, 2)
    assert is_in_open is False


# ---------------------------------------------------------------------------
# Fix #8: Predator attack cancels animal_motion & ephemeral cooldown; chase <= 3
# ---------------------------------------------------------------------------
def test_r2_fix08_predator_cooldown_cancels_motion_and_chase_step_cap(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        418: _obj(418, "Wolf", permanent=True, deadly_distance=1),
        427: _obj(427, "Attacking Wolf", permanent=True, deadly_distance=0),
    }
    chase_rule = _rule(-1, 418, 0, 418, auto_decay_seconds=1, move=1, desired_move_dist=10)
    b = _bundle(
        objs,
        transitions=(
            chase_rule,
            _rule(-1, 427, 0, 418, auto_decay_seconds=2),
        ),
    )
    grid = ChunkGrid()
    grid.set_tile(0, 0, TileState(object_id=418))
    p = PlayerEntity(entity_id=1, identifier="p1", object_id=19, x=8, y=0, session_id=1)
    path = plan_animal_path(
        x=0,
        y=0,
        rule=chase_rule,
        players=[p],
        grid=grid,
        world_objects=objs,
        rng=random.Random(1),  # noqa: S311
    )
    assert 0 < len(path) <= MAX_CHASE_PATH_STEPS == 3

    worker = PersistenceWorker(tmp_path / "wolf.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=b, persistence=worker, persisted_chunks={}, clock_fn=lambda: clk[0]
        )
        victim, _ = eng.spawn_player_session(1, "victim")
        victim.hazard_immune_until_ms = 0
        victim.x, victim.y = 5, 5
        eng.grid.set_tile(6, 5, TileState(object_id=418))
        # Start an active animal motion at (6, 5)
        am: AnimalMotionManager = eng._animal_motion  # pyright: ignore[reportPrivateUsage]
        am.start_motion(
            x=6,
            y=5,
            object_id=418,
            path=[(7, 5), (8, 5)],
            now_ms=100_000,
            time_stretch=1.0,
            ephemeral=True,
            grid=eng.grid,
            timing_wheel=eng.timing_wheel,
            transition_index=eng._transition_index,  # pyright: ignore[reportPrivateUsage]
            world_bundle=b,
            epoch_seconds=60,
            changed_tiles_by_chunk={},
            decay_events=list[AuditEventDelta](),
        )
        assert len(am._tasks) > 0  # pyright: ignore[reportPrivateUsage]
        # Re-place wolf at (6, 5) with active motion keyed at (6, 5) so hazard bite cancels it
        eng.grid.set_tile(6, 5, TileState(object_id=418))
        if (6, 5) not in am._tasks:  # pyright: ignore[reportPrivateUsage]
            am._tasks[(6, 5)] = next(iter(am._tasks.values()))  # pyright: ignore[reportPrivateUsage]
        eng.step_once()
        assert victim.bleeding_until_ms > 100_000
        assert eng.grid.get_tile(6, 5).object_id == 427
        assert not am.has_task_at(6, 5)
        assert not eng.timing_wheel.has_persistent_timers_in_chunk((0, 0))
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix #9: Carried baby maternal thermostatic buffer (tundra & desert)
# ---------------------------------------------------------------------------
def test_r2_fix09_carried_baby_maternal_thermostatic_buffer(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        200: _obj(200, "Heavy Fur Coat", clothing="t", r_value=0.95),
        201: _obj(201, "Fur Hat", clothing="h", r_value=0.95),
    }
    b = _bundle(objs, ground_heat={4: -1.5, 5: 1.5})
    worker = PersistenceWorker(tmp_path / "temp.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=b, persistence=worker, persisted_chunks={}, clock_fn=lambda: clk[0]
        )
        mom, _ = eng.spawn_player_session(1, "mom")
        mom.age = 22.0
        mom.food = 18
        baby, _ = eng.spawn_player_session(2, "baby")
        baby.age = 0.5
        baby.food = 4
        baby.x, baby.y = mom.x, mom.y
        baby.carried_by_entity_id = mom.entity_id
        mom.held_player_id = baby.entity_id

        # 1. Naked Eve in arctic tundra (-1.5): baby stays warm near 0.5
        cx, cy = mom.x // 32, mom.y // 32
        eng.grid.set_chunk_biome_grid((cx, cy), bytes([4] * (32 * 32)))
        clk[0] += 1.0
        eng.step_once()
        assert 0.40 <= baby.temperature <= 0.55

        # 2. Fur-clad mother in hot desert (+1.5): baby does NOT overheat
        mom.clothing_slots["t"] = 200
        mom.clothing_slots["h"] = 201
        eng.grid.set_chunk_biome_grid((cx, cy), bytes([5] * (32 * 32)))
        baby.env_cache_ms = -1
        clk[0] += 1.0
        eng.step_once()
        assert 0.45 <= baby.temperature <= 0.60
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix #10: Authoritative protocol sync (6-slot clothing, fever, leader) & fever heal
# ---------------------------------------------------------------------------
def test_r2_fix10_protocol_sync_and_medical_clears_fever(tmp_path: Path) -> None:
    p = PlayerEntity(entity_id=7, identifier="p7", object_id=19, x=0, y=0, session_id=7)
    p.clothing_slots = {"t": 200, "p": 201}
    p.clothing_contained = {"p": [33, 40]}
    p.mounted_object_id = 50
    p.mounted_contained_ids = (60,)
    p.held_object_id = 51
    p.held_contained_ids = (61,)
    p.held_contained_sub_ids = ((70,),)
    p.fever_until_ms = 50_000
    p.leader_entity_id = 99

    d = p.to_delta(now_ms=10_000)
    assert d.clothing_ids == (0, 200, 0, 0, 0, 201)
    assert d.clothing_contained == ((), (), (), (), (), (33, 40))
    assert d.mounted_contained_ids == (60,)
    assert d.held_contained_sub_ids == ((70,),)
    assert d.fever is True
    assert d.leader_entity_id == 99
    assert p.to_delta(now_ms=60_000).fever is False

    # Medical item clears Yellow Fever & PlayerStatsUpdate emits fever=True/False
    objs = {
        19: _obj(19, "Eve", is_person=True),
        1378: _obj(1378, "Sterile Wool Pad"),
    }
    worker = PersistenceWorker(tmp_path / "fever.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "p1")
        p1.age = 20.0
        p1.food = 15
        p1.fever_until_ms = 135_000
        p1.emote = "ill"
        out1 = eng.step_once()
        stats1 = [
            m
            for raw in out1.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), PlayerStatsUpdate)
        ]
        assert any(s.fever is True for s in stats1)

        p1.held_object_id = 1378
        eng.enqueue_command(1, SayChat(text="/bandage"))
        clk[0] += 0.1
        out2 = eng.step_once()
        assert p1.fever_until_ms == 0
        assert p1.emote == ""
        assert p1.held_object_id == 0
        stats2 = [
            m
            for raw in out2.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), PlayerStatsUpdate)
        ]
        assert any(s.fever is False for s in stats2)
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix #11: drop_player_belongings in grace expiry & kick passes world_objects
# ---------------------------------------------------------------------------
def test_r2_fix11_grace_expiry_and_kick_avoid_wide_blocking_tiles(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        33: _obj(33, "Berry"),
        102: _obj(
            102,
            "WideWall",
            permanent=True,
            blocks_walking=True,
            left_blocking_radius=1,
            right_blocking_radius=1,
        ),
    }
    worker = PersistenceWorker(tmp_path / "drop_wo.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: clk[0],
            reconnect_grace_ms=1_000,
        )
        p1, _ = eng.spawn_player_session(1, "p1", account_email="p1@example.com")
        p1.x, p1.y = 5, 5
        p1.held_object_id = 33
        # Wide wall at (6, 5) blocks (5, 5) via left_blocking_radius=1
        eng.grid.set_tile(6, 5, TileState(object_id=102))
        eng.handle_player_disconnect(1)
        clk[0] = 102.0
        eng.step_once()
        # Item must NOT be dropped onto blocked tile (5, 5)
        assert eng.grid.get_tile(5, 5).object_id == 0
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix #12: ws_auth bounded AOI batches, now_ms in to_delta, reconnect Social & VOG
# ---------------------------------------------------------------------------
def test_r2_fix12_ws_auth_bounded_aoi_fever_and_reconnect_social_vog(tmp_path: Path) -> None:
    objs = {19: _obj(19, "Eve", is_person=True), 33: _obj(33, "Berry")}
    worker = PersistenceWorker(tmp_path / "ws_auth.sqlite", flush_interval_sec=5.0)
    worker.start()
    store = AccountStore(tmp_path / "ws_auth_accounts.tsv", require_local_auth=True)
    store.upsert_account("a@test.com", "pwA", soul_id="SoulA")
    try:
        eng = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker,
            persisted_chunks={},
            account_store=store,
            reconnect_grace_ms=30_000,
        )
        p1, _ = eng.spawn_player_session(
            1, "a@test.com", account_email="a@test.com", soul_id="SoulA"
        )
        p2, _ = eng.spawn_player_session(2, "p2", account_email="b@test.com", soul_id="SoulB")
        p1.age = 20.0
        p1.fever_until_ms = int(time.time() * 1000) + 60_000
        p1.vog_enabled = True
        eng.social._bonds.setdefault(p1.entity_id, {})[p2.entity_id] = "bro"  # pyright: ignore[reportPrivateUsage]
        eng.social._bonds.setdefault(p2.entity_id, {})[p1.entity_id] = "bro"  # pyright: ignore[reportPrivateUsage]
        # Fill chunk (0, 0) heavily to test bounded frame encoding
        for lx in range(32):
            for ly in range(32):
                eng.grid.set_tile(
                    lx,
                    ly,
                    TileState(object_id=33, contained_ids=(33, 33, 33, 33, 33, 33)),
                )
        eng.handle_player_disconnect(1)

        sent_frames: list[bytes] = []

        async def _run() -> bool:
            send_s, recv_s = anyio.create_memory_object_stream[bytes](512)

            async def _fake_ws_send(_ev: WsEvent) -> None:
                return None

            async def _fake_close(_ws: object, _reason: CloseReason, _msg: str) -> None:
                return None

            ok = await handle_unauthenticated_login(
                msg=AuthLogin(
                    protocol_version=PROTOCOL_VERSION,
                    data_version=441,
                    identifier="a@test.com",
                    key="pwA",
                ),
                session_id=10,
                send_stream=send_s,
                ws_send=_fake_ws_send,
                send_close_bounded=_fake_close,  # pyright: ignore[reportArgumentType]
                expected_protocol_version=PROTOCOL_VERSION,
                expected_data_version=441,
                persistence=worker,
                tick_engine=eng,
                peer_ip="127.0.0.1",
                rate_limiter=LoginRateLimiter(),
            )
            send_s.close()
            async for item in recv_s:
                sent_frames.append(item)
            return ok

        assert anyio.run(_run) is True
        assert all(len(f) <= 65_536 for f in sent_frames)
        decoded = [decode_server_msg(f) for f in sent_frames]
        assert any(isinstance(m, ChunkDeltaBatch) for m in decoded)
        ent_batches = [m for m in decoded if isinstance(m, EntityDeltaBatch)]
        assert any(any(ed.fever for ed in b.entities) for b in ent_batches)
        assert any(isinstance(m, SocialUpdate) and len(m.bonds) == 1 for m in decoded)
        assert any(isinstance(m, VogStateUpdate) and m.enabled is True for m in decoded)
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fixes #13, #14, #15, #16, #17: Curse broadcast, monument persist, neighbor write/read,
# leader cleanup, lowercase curse keys, mother exclusions, surname inheritance
# ---------------------------------------------------------------------------
def test_r2_fix13_15_16_17_curse_broadcast_grave_write_leader_and_lineage(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        1012: _obj(1012, "Grave", permanent=True, blocks_walking=True, death_marker=True),
    }
    worker = PersistenceWorker(tmp_path / "social.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "p1", soul_id="SoulAlpha")
        p2, _ = eng.spawn_player_session(2, "p2", soul_id="SoulBeta")
        p3, _ = eng.spawn_player_session(3, "p3", soul_id="SoulGamma")
        p1.age = p2.age = p3.age = 20.0
        p1.x, p1.y = 0, 0
        p2.x, p2.y = 1, 0
        p3.x, p3.y = 2, 0
        p1.character_name = "ALICE"
        p2.character_name = "BOB"
        p3.character_name = "CAROL"

        # Fix #13 & #17: Curse broadcasts ChatEvent(is_curse=True) & uses lowercase soul_id key
        eng.enqueue_command(1, SayChat(text="CURSE YOU BOB"))
        out = eng.step_once()
        for sid in (2, 3):
            evts = [decode_server_msg(r) for r in out.per_session_packets.get(sid, ())]
            assert any(isinstance(e, ChatEvent) and e.is_curse is True for e in evts)
        assert "soulbeta" in eng._advanced.curse_scores_by_soul  # pyright: ignore[reportPrivateUsage]
        assert eng._advanced.curse_scores_by_soul["soulbeta"] == 1  # pyright: ignore[reportPrivateUsage]

        # Fix #15: /write and /read fallback to 4-neighbor blocking grave (1012)
        eng.grid.set_tile(0, 1, TileState(object_id=1012))
        per_sess: dict[int, list[bytes]] = {}
        handled_w, _, msg_w = handle_advanced_chat(
            eng._advanced,  # pyright: ignore[reportPrivateUsage]
            p1,
            "/write REST IN PEACE",
            eng.entities,
            eng.grid,
            lambda _a, _n, _e: None,
            world_objects=objs,
            now_ms=100_000,
            per_session=per_sess,
        )
        assert handled_w is True and "已写入铭文" in (msg_w or "")
        handled_r, _, msg_r = handle_advanced_chat(
            eng._advanced,  # pyright: ignore[reportPrivateUsage]
            p1,
            "/read",
            eng.entities,
            eng.grid,
            lambda _a, _n, _e: None,
            world_objects=objs,
            now_ms=100_000,
            per_session=per_sess,
        )
        assert handled_r is True and "REST IN PEACE" in (msg_r or "")

        # Fix #16: Leader death/removal resets followers' leader_entity_id = 0
        p2.leader_entity_id = p1.entity_id
        p3.leader_entity_id = p1.entity_id
        eng.remove_player_session(1)
        assert p2.leader_entity_id == 0
        assert p3.leader_entity_id == 0
    finally:
        worker.shutdown_and_flush()

    # Fix #17: Mother selection excludes fever, holding baby, and extreme temp
    lm = LineageManager(objs)
    base_mom = PlayerEntity(
        entity_id=10, identifier="m", object_id=19, x=0, y=0, session_id=10, age=22.0, food=18
    )
    # 1) Fever excluded
    base_mom.fever_until_ms = 50_000
    assert lm.assign_birth([base_mom], 10_000, next_entity_id=20).is_eve is True
    base_mom.fever_until_ms = 0
    # 2) Carrying baby excluded
    base_mom.held_player_id = 99
    assert lm.assign_birth([base_mom], 10_000, next_entity_id=21).is_eve is True
    base_mom.held_player_id = 0
    # 3) Extreme temperature excluded
    base_mom.temperature = 0.10
    assert lm.assign_birth([base_mom], 10_000, next_entity_id=22).is_eve is True
    base_mom.temperature = 0.90
    assert lm.assign_birth([base_mom], 10_000, next_entity_id=23).is_eve is True
    # 4) Comfortable healthy mother eligible
    base_mom.temperature = 0.50
    assert lm.assign_birth([base_mom], 10_000, next_entity_id=24).is_eve is False

    # Fix #17: Surname inheritance on YOU ARE
    ents = EntityTable()
    mom = ents.spawn_player(1, "mom", x=0, y=0, age=22.0)
    mom.character_name = "EVE SMITH"
    child = ents.spawn_player(2, "baby", x=1, y=0, age=1.0, mother_entity_id=mom.entity_id)
    assert handle_say_or_self_name(mom, "YOU ARE ALICE", ents, {}) is True
    assert child.character_name == "ALICE SMITH"


def test_r2_fix14_monument_and_apocalypse_world_meta_persistence(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Eve", is_person=True),
        901: _obj(901, "Monument Call", monument_call=True),
        902: _obj(902, "Monument Step", monument_step=True),
        903: _obj(903, "Apocalypse", apocalypse_trigger=True),
    }
    db = tmp_path / "monument.sqlite"
    worker1 = PersistenceWorker(db, flush_interval_sec=0.05)
    worker1.start()
    try:
        eng1 = TickEngine(
            world_bundle=_bundle(objs),
            persistence=worker1,
            persisted_chunks={},
            clock_fn=lambda: 200.0,
        )
        eng1._advanced.record_monument_or_apocalypse(objs[901], now_ms=200_000)  # pyright: ignore[reportPrivateUsage]
        eng1._advanced.record_monument_or_apocalypse(objs[902], now_ms=200_100)  # pyright: ignore[reportPrivateUsage]
        eng1._advanced.record_monument_or_apocalypse(objs[903], now_ms=200_200)  # pyright: ignore[reportPrivateUsage]
    finally:
        worker1.shutdown_and_flush()

    worker2 = PersistenceWorker(db, flush_interval_sec=0.05)
    persisted2 = worker2.start()
    try:
        eng2 = TickEngine(
            world_bundle=_bundle(objs), persistence=worker2, persisted_chunks=persisted2
        )
        assert eng2._advanced.monument_calls == 1  # pyright: ignore[reportPrivateUsage]
        assert eng2._advanced.monument_steps == 1  # pyright: ignore[reportPrivateUsage]
        assert eng2._advanced.apocalypse_triggered is True  # pyright: ignore[reportPrivateUsage]
        assert eng2._advanced.apocalypse_count == 1  # pyright: ignore[reportPrivateUsage]
        assert eng2._advanced.apocalypse_triggered_at_ms == 200_200  # pyright: ignore[reportPrivateUsage]
    finally:
        worker2.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Fix #18: Atomic AccountStore, 409 Conflict on createOnly, SayChat backpressure
# ---------------------------------------------------------------------------
def test_r2_fix18_atomic_account_store_409_and_say_backpressure(tmp_path: Path) -> None:
    store = AccountStore(tmp_path / "accounts.tsv", require_local_auth=True)
    # activate_account is atomic and rejects active duplicate
    rec = store.activate_account("alice@test.com", "key123", soul_id="AliceSoul")
    assert rec.status == "active" and rec.soul_id == "AliceSoul"
    with pytest.raises(AccountExistsError):
        store.activate_account("alice@test.com", "key999", soul_id="AliceSoul2")

    # bind_soul_id(allow_overwrite=False) rejects already-bound account
    with pytest.raises(SoulAlreadyBoundError):
        store.bind_soul_id("alice@test.com", "OtherSoul", allow_overwrite=False)

    # upsert_account(create_only=True) rejects existing email
    with pytest.raises(AccountExistsError):
        store.upsert_account("alice@test.com", "newkey", create_only=True)

    # Admin handlers return 409 Conflict
    worker = PersistenceWorker(tmp_path / "admin.sqlite", flush_interval_sec=5.0)
    worker.start()
    try:
        ctx = AdminRouteContext(account_store=store, persistence=worker)
        st_act, body_act = _handle_activate(
            {"email": "alice@test.com", "soulId": "OtherSoul", "key": "k2"}, ctx
        )
        assert st_act == 409 and body_act["error"] == "account_already_exists"

        st_bind, body_bind = _handle_bind_soul(
            {"identifier": "alice@test.com", "soulId": "OtherSoul"}, ctx
        )
        assert st_bind == 409 and body_bind["error"] == "soul_already_bound"

        st_up, body_up = _handle_account_upsert(
            {"email": "alice@test.com", "key": "k3", "createOnly": True}, ctx
        )
        assert st_up == 409 and body_up["error"] == "account_already_exists"

        # WSGateway backpressure: state-mutating SayChat rejected, normal chat exempt
        eng = TickEngine(
            world_bundle=_bundle({19: _obj(19, "Eve", is_person=True)}),
            persistence=worker,
            persisted_chunks={},
        )
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            tick_engine=eng,
            persistence=worker,
            expected_protocol_version=PROTOCOL_VERSION,
            expected_data_version=441,
            max_connections=10,
            handshake_timeout_sec=5.0,
            max_ws_message_bytes=65_536,
            outbound_queue_size=64,
        )
        worker.can_accept_event = lambda: False  # type: ignore[method-assign]

        async def _check_bp() -> tuple[bool, list[bool]]:
            send_s: MemoryObjectSendStream[bytes]
            send_s, _recv_s = anyio.create_memory_object_stream[bytes](16)
            from onelife_server.net.ws_gateway import _SessionSlot  # pyright: ignore[reportPrivateUsage]

            slot = _SessionSlot(
                session_id=1,
                send_stream=send_s,
                cancel_scope=anyio.CancelScope(),
                peer_ip="127.0.0.1",
                authenticated=True,
            )

            async def _noop_ws(_ev: WsEvent) -> None:
                return None

            eng.spawn_player_session(1, "p1")
            from onelife_schema import encode_msg

            normal_ok = await gw._handle_payload(  # pyright: ignore[reportPrivateUsage]
                encode_msg(SayChat(text="hello friend")), slot, _noop_ws
            )
            mutating_results: list[bool] = []
            for txt in ("/write HI", "I AM EVE", "YOU ARE BOB", "CURSE BOB", "FORGIVE BOB"):
                mutating_results.append(
                    await gw._handle_payload(  # pyright: ignore[reportPrivateUsage]
                        encode_msg(SayChat(text=txt)), slot, _noop_ws
                    )
                )
            send_s.close()
            return normal_ok, mutating_results

        normal_ok, mut_res = anyio.run(_check_bp)
        assert normal_ok is True
        assert all(r is False for r in mut_res)
    finally:
        worker.shutdown_and_flush()
