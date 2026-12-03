"""Regression tests for Issues 1, 2, and 5 (biomes, animal seeding/motion, hazards)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ChatEvent,
    ChunkDeltaBatch,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    decode_server_msg,
)
from onelife_server.core.physiology import compute_temperature, normalize_ground_heat
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.biome_gen import (
    generate_chunk_if_absent,
    get_biome,
    get_chunk_biome_grid,
)
from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkGrid, TileState
from onelife_server.world.tick_engine import TickEngine

from packages.server.tests.test_six_issues_fixes_helpers import (
    make_obj as _obj,
)
from packages.server.tests.test_six_issues_fixes_helpers import (
    make_rule as _rule,
)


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

        # 2. Mosquito swarm (deadly_distance=1): diagonal (6, 6) does NOT bite;
        #    orthogonal adjacent (6, 5) DOES bite -> yellow fever + enters 2157 cooldown
        eng.grid.set_tile(5, 5, TileState(object_id=0))
        eng.grid.set_tile(6, 6, TileState(object_id=2156))
        eng.step_once()
        assert p1.bleeding_until_ms == 0
        assert p1.fever_until_ms == 0

        p1.hazard_immune_until_ms = 0
        eng.grid.set_tile(6, 6, TileState(object_id=0))
        eng.grid.set_tile(6, 5, TileState(object_id=2156))
        eng.step_once()
        assert p1.bleeding_until_ms == 0
        assert p1.fever_until_ms > 100_000
        assert p1.fever_object_id == 2155
        assert eng.grid.get_tile(6, 5).object_id == 2157

        # After 5s, 2157 recovers back to 2156
        p1.bleeding_until_ms = 0
        p1.bleed_lethal_at_ms = 0
        p1.x, p1.y = 10, 10
        clk[0] = 106.0
        eng.step_once()
        assert eng.grid.get_tile(6, 5).object_id == 2156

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
