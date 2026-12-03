"""Regression & feature tests for Issues 1, 2, 3, 5, and 6 server-side fixes."""

from __future__ import annotations

import sqlite3
from collections import Counter
from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    AdminResponse,
    ChatEvent,
    ChunkDeltaBatch,
    DeathSummary,
    EntityDeltaBatch,
    RoleLevel,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    SocialUpdate,
    TileAction,
    TransitionRule,
    decode_server_msg,
)
from onelife_server.config import ServerConfig
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.physiology import compute_temperature, normalize_ground_heat
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops import GridTileView
from onelife_server.world.biome_gen import (
    generate_chunk_if_absent,
    get_biome,
    get_chunk_biome_grid,
)
from onelife_server.world.broadcaster import MAX_NEW_CHUNKS_PER_TICK, build_tick_broadcast
from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkGrid, TileState
from onelife_server.world.entities import EntityTable
from onelife_server.world.tick_engine import TickEngine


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
    food_value: int = 0,
    rideable: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=raw_description or name,
        base_name=name,
        containable=False,
        contain_size=1.0,
        permanent=permanent,
        min_pickup_age=3,
        max_pickup_age=100,
        vert_slot_rot=0.0,
        blocks_walking=blocks_walking,
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        map_chance=map_chance,
        biomes=biomes,
        heat_value=0,
        r_value=r_value,
        is_person=oid == 19,
        person_no_spawn=False,
        male=False,
        race=1,
        death_marker=death_marker,
        home_marker=False,
        floor=floor,
        floor_hugging=False,
        food_value=food_value,
        speed_mult=speed_mult,
        num_uses=1,
        use_chance=1.0,
        clothing=clothing,
        num_slots=0,
        slot_size=1.0,
        slots_locked=False,
        slot_time_stretch=1.0,
        deadly_distance=deadly_distance,
        use_distance=1,
        wall_layer=wall_layer,
        writable=writable,
        may_have_metadata=writable,
        rideable=rideable,
        held_in_hand=False,
        alcohol=0,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        apocalypse_trigger=False,
        become_use_target=False,
        yum_parent_id=0,
        road_parent_id=0,
        is_use_dummy=False,
        use_dummy_index=0,
        is_variable_dummy=False,
        variable_dummy_index=0,
        var_is_numeral=False,
        use_var_serial_numbers=False,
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
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=auto_decay_seconds,
        epoch_auto_decay=0,
        last_use_actor=False,
        last_use_target=False,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        move=move,
        desired_move_dist=desired_move_dist,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        actor_change_chance=1.0,
        target_change_chance=1.0,
        new_actor_no_change=-1,
        new_target_no_change=-1,
        source_kind="normal",
    )


# ---------------------------------------------------------------------------
# Issue 1: Biome generation, density normalization, gridPlacement & ground_heat
# ---------------------------------------------------------------------------


def test_issue1_biome_distribution_density_grid_placement_and_physiology() -> None:
    objs: dict[int, ServerObjectDef] = {
        19: _obj(19, "Person"),
        # High-chance greenland clutter that previously caused >76% congestion
        101: _obj(101, "TreeA", permanent=True, blocks_walking=True, map_chance=0.5, biomes=(0,)),
        102: _obj(102, "TreeB", permanent=True, blocks_walking=True, map_chance=0.5, biomes=(0,)),
        103: _obj(
            103,
            "WideRock",
            permanent=True,
            blocks_walking=True,
            left_blocking_radius=1,
            right_blocking_radius=1,
            map_chance=0.2,
            biomes=(0, 1, 2),
        ),
        # Periodic gridPlacement resources
        3030: _obj(
            3030,
            "Natural Spring",
            raw_description="Natural Spring# gridPlacement40 evePrimaryLoc",
            permanent=True,
            map_chance=0.1,
            biomes=(0, 1, 2, 3, 4, 5, 6),
        ),
        942: _obj(
            942,
            "Muddy Iron Vein",
            raw_description="Muddy Iron Vein# gridPlacement40,40",
            permanent=True,
            map_chance=0.01,
            biomes=(0, 1, 2, 3, 4, 5, 6),
        ),
        3886: _obj(
            3886,
            "Expert Way Stone",
            raw_description="Expert Way Stone# gridPlacement20,20",
            permanent=True,
            map_chance=0.02,
            biomes=(5,),
        ),
    }
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="issue1-test",
        objects=objs,
        categories={},
        transitions=(),
        ground_heat={0: 0.0, 1: 0.2, 2: -0.2, 3: -0.5, 4: 18.555, 5: 17.46, 6: -1.1},
        content_settings={
            "biomeOrder.ini": "1, 0, 2, 3, 6, 5, 4",
            "biomeWeights.ini": "0.32, 0.12, 0.09, 0.11, 0.11, 0.11, 0.13",
            "specialBiomes.ini": "6, 5, 4",
            "specialBiomeBandOrder.ini": "4, 3, 6, 5",
            "specialBiomeBandYCenter.ini": "320, 120, -80, -282",
            "specialBiomeBandThickness.ini": "200",
        },
    )

    # 1. All 7 biomes (0..6) appear across wide latitude sampling without >60% monopoly
    counts: Counter[int] = Counter()
    for y in range(-320, 360, 16):
        for x in range(-320, 320, 16):
            counts[get_biome(x, y, 42, bundle)] += 1
    assert set(counts.keys()) == {0, 1, 2, 3, 4, 5, 6}
    total = sum(counts.values())
    assert max(counts.values()) / total < 0.55

    # 2. Fallback without content_settings still covers all biomes 0..6
    bundle_no_ini = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="issue1-fallback",
        objects=objs,
        categories={},
        transitions=(),
        ground_heat={0: 0.0, 1: 0.1, 2: -0.1, 3: -0.3, 4: 1.0, 6: -1.0},
        content_settings={},
    )
    fallback_biomes: set[int] = set()
    for y in range(-200, 200, 10):
        for x in range(-200, 200, 10):
            fallback_biomes.add(get_biome(x, y, 42, bundle_no_ini))
    assert fallback_biomes == {0, 1, 2, 3, 4, 5, 6}

    # 3. Per-tile biome_grid (1024 bytes) & ChunkDeltaBatch propagation
    bgrid = get_chunk_biome_grid((0, 0), bundle, 42)
    assert len(bgrid) == CHUNK_SIZE * CHUNK_SIZE
    grid = ChunkGrid()
    created = generate_chunk_if_absent(grid, (0, 0), bundle, 42)
    assert created is True
    # Deterministic new chunk is not marked dirty immediately (Issue 3)
    assert not grid.is_dirty((0, 0))
    batch = grid.build_chunk_delta_batch((0, 0))
    assert len(batch.biome_grid) == 1024
    assert len(batch.biome_quads) == 4

    # 4. Density normalization keeps natural chunks passable (far below 76.5% congestion)
    occupied = sum(1 for _, _, st in grid.iter_chunk_tiles((0, 0)) if st.object_id > 0)
    assert occupied / (CHUNK_SIZE * CHUNK_SIZE) < 0.35

    # 5. Deterministic gridPlacement places springs/veins across a 3x3 chunk area
    placed_ids: set[int] = set()
    for cy in range(0, 3):
        for cx in range(0, 3):
            generate_chunk_if_absent(grid, (cx, cy), bundle, 42)
            for _, _, st in grid.iter_chunk_tiles((cx, cy)):
                if st.object_id in (3030, 942):
                    placed_ids.add(st.object_id)
    assert 3030 in placed_ids or 942 in placed_ids

    # 6. Physiology ground_heat compression makes desert/jungle clothing & indoors effective
    assert normalize_ground_heat(-1.5) == -1.5
    assert normalize_ground_heat(1.0) == 1.0
    assert 1.5 < normalize_ground_heat(18.555) <= 1.85
    desert_naked = compute_temperature(ground_heat=18.555, nearby_heat=0.0, clothing_r=0.0)
    desert_indoors = compute_temperature(
        ground_heat=18.555, nearby_heat=0.0, clothing_r=0.4, indoor_r=0.8
    )
    assert desert_indoors < desert_naked


# ---------------------------------------------------------------------------
# Issue 2: Animal auto-decay seeding, 20Hz step motion, eviction & hunt hint
# ---------------------------------------------------------------------------


def test_issue2_animal_seeding_20hz_motion_cancel_eviction_and_hunt_hint(tmp_path: Path) -> None:
    wolf = _obj(418, "Wolf", permanent=True, speed_mult=1.0, deadly_distance=1, map_chance=0.05)
    rabbit_hole = _obj(161, "Rabbit Hole", permanent=True, map_chance=0.05)
    grave = _obj(87, "Grave", death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="issue2-test",
        objects={19: _obj(19, "Person"), 418: wolf, 161: rabbit_hole, 87: grave},
        categories={},
        transitions=(
            _rule(-1, 418, 0, 418, auto_decay_seconds=1, move=6, desired_move_dist=3),
            _rule(-1, 161, 0, 161, auto_decay_seconds=10),
        ),
        ground_heat={0: 0.0},
    )
    worker = PersistenceWorker(tmp_path / "issue2.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
            chunk_idle_unload_ms=5_000,
        )
        p1, _ = eng.spawn_player_session(1, "hunter")
        p1.x, p1.y = 0, 0

        # 1. Seeded ephemeral timers on a cold chunk allow cold eviction without leaking timers
        eng.grid.ensure_chunk((5, 5), mark_dirty=False)
        eng.grid.set_tile(5 * CHUNK_SIZE + 2, 5 * CHUNK_SIZE + 2, TileState(object_id=161))
        eng._seed_chunk_auto_decays((5, 5), 100_000)  # pyright: ignore[reportPrivateUsage]
        assert eng.timing_wheel.has_timers_in_chunk((5, 5))
        assert not eng.timing_wheel.has_persistent_timers_in_chunk((5, 5))
        eng.grid.touch_chunk((5, 5), 100_000)
        evicted = eng._evict_cold_chunks(110_000)  # pyright: ignore[reportPrivateUsage]
        assert evicted >= 1
        assert not eng.grid.has_chunk((5, 5))
        assert not eng.timing_wheel.has_timers_in_chunk((5, 5))

        # 2. 20Hz tile-by-tile motion emits from_x/from_y/move_duration_ms/facing
        eng.grid.set_tile(5, 5, TileState(object_id=418))
        eng.schedule_tile_with_decay(5, 5, 418, now_ms=100_000)
        clk[0] = 101.1
        b1 = eng.step_once()
        # Only moved 1 tile (to 6, 5), NOT teleported 3 tiles to (8, 5)
        assert eng.grid.get_tile(6, 5).object_id == 418
        assert eng.grid.get_tile(8, 5).object_id == 0
        chunk_pkts = [
            m
            for raw in b1.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), ChunkDeltaBatch)
        ]
        moved_td = [
            td
            for b in chunk_pkts
            for td in b.tiles
            if td.x == 6 and td.y == 5 and td.object_id == 418
        ]
        assert moved_td
        assert moved_td[0].from_x == 5 and moved_td[0].from_y == 5
        assert moved_td[0].move_duration_ms > 0
        assert moved_td[0].facing == 1

        # 3. Empty-hand use on permanent animal returns friendly tool hint
        p1.x, p1.y = 6, 6
        p1.held_object_id = 0
        eng.enqueue_command(1, TileAction(seq=1, action="use", x=6, y=5))
        b_hint = eng.step_once()
        hint_chats = [
            m
            for raw in b_hint.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), ChatEvent) and m.is_system
        ]
        assert any("弓箭" in m.text or "小刀" in m.text for m in hint_chats)

        # 4. Modifying/killing animal tile mid-motion cancels the remaining path
        eng._animal_motion.cancel_at(6, 5)  # pyright: ignore[reportPrivateUsage]
        eng.grid.set_tile(6, 5, TileState(object_id=0))
        clk[0] = 102.0
        eng.step_once()
        assert eng.grid.get_tile(7, 5).object_id == 0
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Issue 5: Mosquito same-tile contact, non-hazard tools & attack cooldowns
# ---------------------------------------------------------------------------


def test_issue5_hazards_exclude_tools_mosquito_same_tile_and_cooldown(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Person"),
        87: _obj(87, "Grave", death_marker=True),
        # Non-hazard tools/weapons that must NEVER injure players on ground
        152: _obj(
            152, "Bow and Arrow", raw_description="Bow and Arrow +toolArchery", deadly_distance=4
        ),
        560: _obj(560, "Knife", raw_description="Knife +tool", permanent=True, deadly_distance=1),
        3047: _obj(3047, "War Sword", raw_description="War Sword +tool", deadly_distance=1),
        2407: _obj(2407, "Snowball", permanent=False, deadly_distance=3),
        3282: _obj(3282, "Tattoo Needle", permanent=True, deadly_distance=1),
        # Mosquito swarm + cooldown
        2156: _obj(2156, "Mosquito Swarm", permanent=True, deadly_distance=1),
        2157: _obj(2157, "Mosquito Swarm#just bit", permanent=True, deadly_distance=0),
        2155: _obj(2155, "Mosquito Bite"),
        # Wolf + cooldown
        418: _obj(418, "Wolf", permanent=True, deadly_distance=1),
        427: _obj(427, "Attacking Wolf", permanent=True, deadly_distance=0),
    }
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="issue5-test",
        objects=objs,
        categories={},
        transitions=(
            _rule(2156, 0, 2157, 2155),
            _rule(-1, 2157, 0, 2156, auto_decay_seconds=5),
            _rule(-1, 427, 0, 418, auto_decay_seconds=1),
        ),
        ground_heat={0: 0.0},
    )
    worker = PersistenceWorker(tmp_path / "issue5.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "victim")
        p1.x, p1.y = 5, 5

        # 1. Ground tools (bow, knife, sword, snowball, tattoo needle) never trigger bleeding
        eng.grid.set_tile(5, 5, TileState(object_id=152))
        eng.grid.set_tile(6, 5, TileState(object_id=560))
        eng.grid.set_tile(4, 5, TileState(object_id=3047))
        eng.grid.set_tile(5, 6, TileState(object_id=2407))
        eng.grid.set_tile(5, 4, TileState(object_id=3282))
        eng.step_once()
        assert p1.bleeding_until_ms == 0

        # 2. Mosquito swarm adjacent (6, 5) does NOT bite; same-tile (5, 5) DOES bite + enters 2157
        eng.grid.set_tile(5, 5, TileState(object_id=0))
        eng.grid.set_tile(6, 5, TileState(object_id=2156))
        eng.step_once()
        assert p1.bleeding_until_ms == 0

        p1.hazard_immune_until_ms = 0
        eng.grid.set_tile(6, 5, TileState(object_id=0))
        eng.grid.set_tile(5, 5, TileState(object_id=2156))
        eng.step_once()
        assert p1.bleeding_until_ms == 0
        assert p1.fever_until_ms > 100_000
        assert p1.fever_object_id == 2155
        assert eng.grid.get_tile(5, 5).object_id == 2157

        # After 5s, 2157 recovers back to 2156
        p1.bleeding_until_ms = 0
        p1.bleed_lethal_at_ms = 0
        p1.x, p1.y = 10, 10
        clk[0] = 106.0
        eng.step_once()
        assert eng.grid.get_tile(5, 5).object_id == 2156

        # 3. Wolf diagonal (11, 11) does NOT bite; orthogonal (11, 10) bites & enters 427 cooldown
        eng.grid.set_tile(11, 11, TileState(object_id=418))
        eng.step_once()
        assert p1.bleeding_until_ms == 0

        eng.grid.set_tile(11, 11, TileState(object_id=0))
        eng.grid.set_tile(11, 10, TileState(object_id=418))
        # Disconnected player is skipped
        p1.disconnected_at_ms = 106_000
        eng.step_once()
        assert p1.bleeding_until_ms == 0

        p1.disconnected_at_ms = 0
        eng.step_once()
        assert p1.bleeding_until_ms > 106_000
        assert eng.grid.get_tile(11, 10).object_id == 427
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Issue 3: Persistent RO SQLite connection, chunk throttling, speed_mult sync
# ---------------------------------------------------------------------------


def test_issue3_ro_conn_reuse_chunk_throttling_and_speed_mult(tmp_path: Path) -> None:
    cfg = ServerConfig(server_world_path=tmp_path / "w.msgpack", db_path=tmp_path / "w.sqlite")
    assert cfg.outbound_queue_size == 256

    # 1. Persistent RO connection reused across load_chunk_on_demand calls & cleanly closed
    db = tmp_path / "ro_test.sqlite"
    worker = PersistenceWorker(db, flush_interval_sec=0.05)
    worker.start()
    try:
        g = ChunkGrid()
        g.set_tile(1, 1, TileState(object_id=10))
        worker.enqueue_chunk_snapshot((0, 0), g.encode_chunk((0, 0)))
        worker.shutdown_and_flush()
    except Exception:
        worker.shutdown_and_flush()
        raise

    worker2 = PersistenceWorker(db, flush_interval_sec=0.5, eager_load_chunks=False)
    worker2.start()
    try:
        raw1 = worker2.load_chunk_on_demand((0, 0))
        conn1 = worker2._ro_conn  # pyright: ignore[reportPrivateUsage]
        raw2 = worker2.load_chunk_on_demand((0, 0))
        conn2 = worker2._ro_conn  # pyright: ignore[reportPrivateUsage]
        assert raw1 is not None and raw2 == raw1
        assert conn1 is not None and conn1 is conn2
    finally:
        stats = worker2.shutdown_and_flush()
    assert stats.clean_shutdown is True
    assert worker2._ro_conn is None  # pyright: ignore[reportPrivateUsage]

    # 2. Broadcaster throttles newly_entered chunks to MAX_NEW_CHUNKS_PER_TICK (2) sorted by dist
    grid = ChunkGrid()
    for cy in range(-1, 2):
        for cx in range(-1, 2):
            grid.ensure_chunk((cx, cy), mark_dirty=False)
    ents = EntityTable()
    p = ents.spawn_player(1, "runner", x=5, y=5)
    p.aoi_chunks = set()  # simulate 9 unreceived AOI chunks
    out1 = build_tick_broadcast(
        tick_number=1,
        grid=grid,
        entities=ents,
        entity_dirty=True,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
    )
    batches1 = [
        m
        for raw in out1.per_session_packets.get(1, ())
        if isinstance((m := decode_server_msg(raw)), ChunkDeltaBatch)
    ]
    assert len(batches1) == MAX_NEW_CHUNKS_PER_TICK == 2
    assert batches1[0].chunk_x == 0 and batches1[0].chunk_y == 0
    assert len(p.aoi_chunks) == 2

    # Subsequent ticks drain the remaining 7 chunks cleanly
    total_received = len(batches1)
    for tick in range(2, 7):
        out_n = build_tick_broadcast(
            tick_number=tick,
            grid=grid,
            entities=ents,
            entity_dirty=False,
            removed_ids=(),
            changed_tiles_by_chunk={},
            per_session={},
        )
        total_received += sum(
            1
            for raw in out_n.per_session_packets.get(1, ())
            if isinstance(decode_server_msg(raw), ChunkDeltaBatch)
        )
    assert total_received == 9
    assert len(p.aoi_chunks) == 9

    # 3. EntityDelta carries effective speed_mult (e.g., floor boost + elder age)
    road_floor = _obj(500, "Stone Road", floor=True, speed_mult=1.5)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="issue3-speed",
        objects={19: _obj(19, "Person"), 500: road_floor, 87: _obj(87, "Grave", death_marker=True)},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    w3 = PersistenceWorker(tmp_path / "speed.sqlite", flush_interval_sec=5.0)
    p3 = w3.start()
    try:
        eng = TickEngine(
            world_bundle=bundle, persistence=w3, persisted_chunks=p3, clock_fn=lambda: 100.0
        )
        pl, _ = eng.spawn_player_session(1, "speedster")
        pl.age = 20.0
        eng.grid.set_tile(pl.x, pl.y, TileState(object_id=0, floor_id=500))
        b = eng.step_once()
        ent_pkts = [
            m
            for raw in b.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), EntityDeltaBatch)
        ]
        assert any(
            abs(d.speed_mult - 1.5) < 1e-3
            for pkt in ent_pkts
            for d in pkt.entities
            if d.entity_id == pl.entity_id
        )
    finally:
        w3.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Issue 6: /die, /help, unknown slash command, parsing fixes & social chat echo
# ---------------------------------------------------------------------------


def test_issue6_chat_commands_die_help_unknown_aliases_and_social_echo(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Person"),
        87: _obj(87, "Grave", death_marker=True),
        88: _obj(88, "Sign", writable=True),
        31: _obj(31, "Berry", food_value=4),
    }
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="issue6-test",
        objects=objs,
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    db = tmp_path / "issue6.sqlite"
    worker = PersistenceWorker(db, flush_interval_sec=0.05)
    persisted = worker.start()
    clk = [200.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "alice", role=RoleLevel.PLAYER, soul_id="SOUL_A")
        p2, _ = eng.spawn_player_session(2, "bob", role=RoleLevel.ADMIN, soul_id="SOUL_B")
        p1.age = 20.0
        p2.age = 20.0
        p1.x, p1.y = 0, 0
        p2.x, p2.y = 1, 0

        # 1. Multi-space I AM naming
        eng.enqueue_command(1, SayChat(text="I   AM   ALICE"))
        eng.enqueue_command(2, SayChat(text="I   AM   BOB"))
        eng.step_once()
        assert p1.character_name == "ALICE"
        assert p2.character_name == "BOB"

        # 2. Normal player /help vs Admin /help + unknown slash command (no permission denied)
        eng.enqueue_command(1, SayChat(text="/help"))
        eng.enqueue_command(2, SayChat(text="/help"))
        eng.enqueue_command(1, SayChat(text="/foobar"))
        b_help = eng.step_once()
        p1_msgs = [decode_server_msg(r) for r in b_help.per_session_packets.get(1, ())]
        p2_msgs = [decode_server_msg(r) for r in b_help.per_session_packets.get(2, ())]
        assert any(isinstance(m, ChatEvent) and "/die" in m.text for m in p1_msgs)
        assert not any(isinstance(m, AdminResponse) for m in p1_msgs)
        assert any(isinstance(m, ChatEvent) and "未知命令: /foobar" in m.text for m in p1_msgs)
        assert any(isinstance(m, ChatEvent) and "/give" in m.text for m in p2_msgs)

        # 3. Missing-arg /write, /lead, /exile, bare CURSE, CURSE <name>, /follow, /give
        eng.enqueue_command(1, SayChat(text="/write"))
        eng.enqueue_command(1, SayChat(text="/lead"))
        eng.enqueue_command(1, SayChat(text="/exile"))
        eng.enqueue_command(1, SayChat(text="CURSE"))
        eng.enqueue_command(1, SayChat(text="/follow BOB"))
        eng.enqueue_command(1, SayChat(text="CURSE BOB"))
        eng.enqueue_command(2, SayChat(text="/give 31"))
        b_cmds = eng.step_once()
        p1_cmd_texts = [
            m.text
            for r in b_cmds.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(r)), ChatEvent) and m.is_system
        ]
        assert any("用法: /write" in t for t in p1_cmd_texts)
        assert any("用法: /lead" in t for t in p1_cmd_texts)
        assert any("用法: /exile" in t for t in p1_cmd_texts)
        assert any("用法: CURSE" in t for t in p1_cmd_texts)
        assert p1.leader_entity_id == p2.entity_id
        assert p2.curse_score == 1
        assert eng.grid.get_tile(p2.x + 1, p2.y).object_id == 31

        # 4. /rel, /accept, /unrel emit both SocialUpdate AND ChatEvent(is_system=True)
        eng.enqueue_command(1, SayChat(text="/invite bro BOB"))
        eng.step_once()
        eng.enqueue_command(2, SayChat(text="/accept"))
        b_acc = eng.step_once()
        p2_acc = [decode_server_msg(r) for r in b_acc.per_session_packets.get(2, ())]
        assert any(isinstance(m, SocialUpdate) for m in p2_acc)
        assert any(isinstance(m, ChatEvent) and m.is_system and "结缘" in m.text for m in p2_acc)

        eng.enqueue_command(1, SayChat(text="/rel"))
        b_rel = eng.step_once()
        p1_rel = [decode_server_msg(r) for r in b_rel.per_session_packets.get(1, ())]
        assert any(isinstance(m, SocialUpdate) for m in p1_rel)
        assert any(isinstance(m, ChatEvent) and m.is_system and "BOB" in m.text for m in p1_rel)

        eng.enqueue_command(1, SayChat(text="/unrel BOB"))
        b_unrel = eng.step_once()
        p1_unrel = [decode_server_msg(r) for r in b_unrel.per_session_packets.get(1, ())]
        assert any(isinstance(m, SocialUpdate) for m in p1_unrel)
        assert any(isinstance(m, ChatEvent) and m.is_system and "解除" in m.text for m in p1_unrel)

        # 5. /die triggers suicide settlement (grave, drop, DeathSummary, disconnect)
        p1.held_object_id = 31
        eng.enqueue_command(1, SayChat(text="/die"))
        b_die = eng.step_once()
        assert 1 in b_die.disconnect_session_ids
        assert eng.entities.get_by_session(1) is None
        p1_die = [decode_server_msg(r) for r in b_die.per_session_packets.get(1, ())]
        summaries = [m for m in p1_die if isinstance(m, DeathSummary)]
        assert len(summaries) == 1
        assert summaries[0].death_reason == "suicide"
        # Grave placed near (0, 0) and held berry dropped
        nearby_oids = {
            eng.grid.get_tile(x, y).object_id for x in range(-2, 3) for y in range(-2, 3)
        }
        assert 87 in nearby_oids
        assert 31 in nearby_oids
        assert not is_tile_blocked(p2.x, p2.y, GridTileView(eng.grid), bundle.objects)
    finally:
        worker.shutdown_and_flush()

    # Verify life_history recorded suicide event in SQLite
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT event_type FROM append_events WHERE event_type = 'life_history'"
        ).fetchall()
        assert len(rows) >= 1
    finally:
        conn.close()
