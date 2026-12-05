"""Regression tests for Track W2-1: gridPlacement, Eve spiral/spawn safety & indoors BFS."""

from __future__ import annotations

import math
from pathlib import Path

import msgspec
from onelife_schema import ServerWorldBundle
from onelife_server.core.movement import is_tile_blocked
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops import GridTileView, is_environmental_hazard
from onelife_server.world.biome_gen import generate_chunk_if_absent, get_biome
from onelife_server.world.biome_gen_config import get_biome_config
from onelife_server.world.biome_gen_noise import mix64
from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkCoord, ChunkGrid, TileState
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.lineage import (
    EVE_SPIRAL_STEP_TILES,
    FOOD_RICH_TEMPERATE_BIOME_IDS,
    TEMPERATE_BIOME_IDS,
    LineageManager,
)
from onelife_server.world.property_ops import PropertyManager
from onelife_server.world.spawn_safety_ops import find_safe_eve_spawn, has_hazard_within_radius_grid
from onelife_server.world.tick_engine import TickEngine

_REPO_ROOT = Path(__file__).resolve().parents[3]
_REAL_BUNDLE_PATH = _REPO_ROOT / "dist" / "assets" / "server_world.msgpack"
_WORLD_SEED = 0x5F3759DF


def _load_real_bundle() -> ServerWorldBundle:
    assert _REAL_BUNDLE_PATH.exists(), f"Missing real compiled bundle: {_REAL_BUNDLE_PATH}"
    return msgspec.msgpack.decode(_REAL_BUNDLE_PATH.read_bytes(), type=ServerWorldBundle)


def test_grid_placement_no_cross_chunk_seam_drops_real_v437() -> None:
    """[P1-2] Blocking gridPlacement resources never drop across seams or depend on load order."""
    bundle = _load_real_bundle()
    cfg = get_biome_config(bundle)
    grid = ChunkGrid()
    for cy in range(-10, 11):
        for cx in range(-10, 11):
            generate_chunk_if_absent(grid, (cx, cy), bundle, _WORLD_SEED)

    # Verify reverse load order matches byte-for-byte on 7x7 chunk window
    grid_rev = ChunkGrid()
    coords = [(cx, cy) for cy in range(-3, 4) for cx in range(-3, 4)]
    for c in reversed(coords):
        generate_chunk_if_absent(grid_rev, c, bundle, _WORLD_SEED)
    for c in coords:
        bx, by = c[0] * CHUNK_SIZE, c[1] * CHUNK_SIZE
        for ly in range(CHUNK_SIZE):
            for lx in range(CHUNK_SIZE):
                assert (
                    grid.get_tile(bx + lx, by + ly).object_id
                    == grid_rev.get_tile(bx + lx, by + ly).object_id
                )

    # Verify zero seam-drop cells & zero duplicates for every blocking gridPlacement spec
    for sp in cfg.grid_placements:
        if not sp.blocks_walking:
            continue
        gx, gy = sp.gx, sp.gy
        cx0, cx1 = math.floor(-288 / gx), math.floor(320 / gx)
        cy0, cy1 = math.floor(-288 / gy), math.floor(320 / gy)
        spec_seed = _WORLD_SEED ^ (sp.obj_id * 0x517CC1B7)
        for cy_c in range(cy0, cy1 + 1):
            cy_hash = (cy_c * 0x85EBCA6B) & 0xFFFFFFFFFFFFFFFF
            for cx_c in range(cx0, cx1 + 1):
                x0, x1 = cx_c * gx, (cx_c + 1) * gx - 1
                y0, y1 = cy_c * gy, (cy_c + 1) * gy - 1
                if x0 < -320 or x1 > 351 or y0 < -320 or y1 > 351:
                    continue
                placed_count = sum(
                    1
                    for ty in range(y0, y1 + 1)
                    for tx in range(x0, x1 + 1)
                    if grid.get_tile(tx, ty).object_id == sp.obj_id
                )
                assert placed_count <= 1, (
                    f"Duplicate gridPlacement oid={sp.obj_id} in ({cx_c},{cy_c})"
                )
                if placed_count == 1:
                    continue
                base_h = mix64(spec_seed ^ ((cx_c * 0x9E3779B9) & 0xFFFFFFFFFFFFFFFF) ^ cy_hash)
                non_seam_valid: list[tuple[int, int]] = []
                for attempt in range(16):
                    h_x = base_h if attempt == 0 else mix64(base_h ^ (attempt * 0x9E3779B97F4A7C15))
                    h_y = mix64(h_x ^ 0xD6E8FEB86659FD93)
                    tx = cx_c * gx + (h_x % gx)
                    ty = cy_c * gy + (h_y % gy)
                    if (tx == 0 and ty == 0) or (tx % CHUNK_SIZE == 0) or (ty % CHUNK_SIZE == 0):
                        continue
                    b = grid.get_cached_biome(tx, ty)
                    if not sp.biomes or b in sp.biomes:
                        non_seam_valid.append((tx, ty))
                for tx, ty in non_seam_valid:
                    assert grid.get_tile(tx, ty).object_id != 0 or any(
                        grid.get_tile(tx + dx, ty + dy).object_id != 0
                        for dy in (-1, 0, 1)
                        for dx in (-1, 0, 1)
                    ), f"Cross-chunk seam drop for oid={sp.obj_id} at ({tx},{ty})"


def test_cursed_and_normal_eve_spiral_biomes_and_uniqueness_real_v437() -> None:
    """[P1-3 & P2-1] Cursed Eves avoid duplicates/harsh biomes; normal Eves prefer food-rich."""
    bundle = _load_real_bundle()
    lm = LineageManager(bundle.objects, world_bundle=bundle, world_seed=_WORLD_SEED)

    cursed_coords: list[tuple[int, int]] = []
    for i in range(60):
        res = lm.assign_birth(
            [], 10_000 + i * 1_000, next_entity_id=100 + i, cursed=True, curse_score=3
        )
        assert res.is_eve and res.cursed
        lm.commit_birth(None, 10_000 + i * 1_000, is_eve=True, cursed=True)
        cursed_coords.append((res.birth_x, res.birth_y))
        biome = get_biome(res.birth_x, res.birth_y, _WORLD_SEED, bundle)
        assert biome in TEMPERATE_BIOME_IDS, f"Cursed Eve spawned in harsh biome {biome}"
    assert len(set(cursed_coords)) == 60
    assert lm.eve_spawn_count == 0

    # 100 normal Eves (skipping origin idx=0): strongly prefer {0, 1, 2} over Badlands {3}
    normal_coords: list[tuple[int, int]] = []
    food_rich_count = 0
    for i in range(100):
        res = lm.assign_birth([], 200_000 + i * 1_000, next_entity_id=500 + i, cursed=False)
        assert res.is_eve and not res.cursed
        lm.commit_birth(None, 200_000 + i * 1_000, is_eve=True, cursed=False)
        normal_coords.append((res.birth_x, res.birth_y))
        biome = get_biome(res.birth_x, res.birth_y, _WORLD_SEED, bundle)
        assert biome in TEMPERATE_BIOME_IDS
        if i > 0 and biome in FOOD_RICH_TEMPERATE_BIOME_IDS:
            food_rich_count += 1
    assert len(set(normal_coords)) == 100
    assert food_rich_count >= 95, (
        f"Expected >=95/99 food-rich temperate Eves, got {food_rich_count}"
    )


def test_eve_spawn_avoids_sealed_room_locked_property_wall_block_and_wolves(tmp_path: Path) -> None:
    """[P1-1] Eve avoids sealed rooms, locked property fences, solid wall blocks, and wolves."""
    bundle = _load_real_bundle()
    db_path = tmp_path / "spawn_safety.sqlite"
    pers = PersistenceWorker(db_path)
    pers.start()
    try:
        clock_t = [1_000_000.0]
        engine = TickEngine(
            world_bundle=bundle,
            persistence=pers,
            rng_seed=_WORLD_SEED,
            clock_fn=lambda: clock_t[0],
            reconnect_grace_ms=0,
        )
        tile_view = GridTileView(engine.grid)
        now_ms = int(clock_t[0] * 1000)
        lm = engine._lineage  # pyright: ignore[reportPrivateUsage]

        def _ensure_area(cx: int, cy: int, rad: int = 16) -> None:
            for dy in range(-rad, rad + 1, 8):
                for dx in range(-rad, rad + 1, 8):
                    cc = ((cx + dx) // CHUNK_SIZE, (cy + dy) // CHUNK_SIZE)
                    engine._ensure_chunk_loaded(cc, now_ms)  # pyright: ignore[reportPrivateUsage]

        def _peek_next_eve() -> tuple[int, int]:
            res = lm.assign_birth([], now_ms, next_entity_id=engine.entities.peek_next_id())
            return res.birth_x, res.birth_y

        lm.eve_spawn_count = 5

        # Case 1: Sealed 5x5 Adobe Wall (#156) room around next Eve target
        tx1, ty1 = _peek_next_eve()
        _ensure_area(tx1, ty1)
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                oid = 156 if (abs(dx) == 2 or abs(dy) == 2) else 0
                engine.grid.set_tile(tx1 + dx, ty1 + dy, TileState(object_id=oid))
        e1, _ = engine.spawn_player_session(101, "eve_room", soul_id="soul_room")
        assert not compute_indoors_status(engine.grid, bundle.objects, e1.x, e1.y)[0]
        assert not is_tile_blocked(e1.x, e1.y, tile_view, bundle.objects)
        engine.handle_player_disconnect(101, force_drop=True)

        # Case 2: Stranger-owned locked 5x5 Property Fence (#2982 + #2984 gate)
        tx2, ty2 = _peek_next_eve()
        _ensure_area(tx2, ty2)
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                oid = (
                    (2984 if (dx == 0 and dy == 2) else 2982)
                    if (abs(dx) == 2 or abs(dy) == 2)
                    else 0
                )
                engine.grid.set_tile(tx2 + dx, ty2 + dy, TileState(object_id=oid))
        landlord = engine.entities.spawn_player(
            888, "landlord", x=tx2, y=ty2 + 3, age=45.0, soul_id="soul_landlord"
        )
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                if abs(dx) == 2 or abs(dy) == 2:
                    foid = 2984 if (dx == 0 and dy == 2) else 2982
                    engine.property_manager.claim_tile(
                        tx2 + dx,
                        ty2 + dy,
                        landlord,
                        object_id=foid,
                        world_objects=bundle.objects,
                        now_ms=now_ms,
                        grid=engine.grid,
                    )
        e2, _ = engine.spawn_player_session(102, "eve_prop", soul_id="soul_prop")
        encl = engine.property_manager.find_enclosing_record(
            e2.x, e2.y, engine.grid, bundle.objects, now_ms=now_ms
        )
        assert encl is None or engine.property_manager.is_authorized(encl, e2)
        engine.handle_player_disconnect(102, force_drop=True)
        engine.handle_player_disconnect(888, force_drop=True)

        # Case 3: Solid 27x27 Adobe Wall block (> max_radius=12) forces spiral relocation
        tx3, ty3 = _peek_next_eve()
        _ensure_area(tx3, ty3, rad=20)
        for dy in range(-13, 14):
            for dx in range(-13, 14):
                engine.grid.set_tile(tx3 + dx, ty3 + dy, TileState(object_id=156))
        e3, _ = engine.spawn_player_session(103, "eve_wall", soul_id="soul_wall")
        assert not is_tile_blocked(e3.x, e3.y, tile_view, bundle.objects)
        assert engine.grid.get_tile(e3.x, e3.y).object_id == 0
        engine.handle_player_disconnect(103, force_drop=True)

        # Case 4: Dense Wolves (#418) every 2 tiles in radius 13 forces spiral relocation
        tx4, ty4 = _peek_next_eve()
        _ensure_area(tx4, ty4, rad=20)
        for dy in range(-13, 14):
            for dx in range(-13, 14):
                oid = 418 if (dx % 2 == 0 and dy % 2 == 0) else 0
                engine.grid.set_tile(tx4 + dx, ty4 + dy, TileState(object_id=oid))
        e4, _ = engine.spawn_player_session(104, "eve_wolves", soul_id="soul_wolves")
        assert engine.grid.get_tile(e4.x, e4.y).object_id == 0
        assert not any(
            is_environmental_hazard(
                bundle.objects.get(engine.grid.get_tile(e4.x + dx, e4.y + dy).object_id)
            )
            for dy in range(-2, 3)
            for dx in range(-2, 3)
            if engine.grid.get_tile(e4.x + dx, e4.y + dy).object_id > 0
        )
        engine.handle_player_disconnect(104, force_drop=True)
    finally:
        pers.shutdown_and_flush()


def test_indoors_ops_cross_chunk_lazy_load() -> None:
    """[P2-3] compute_indoors_status loads adjacent chunks on demand via ensure_chunk_fn."""
    bundle = _load_real_bundle()
    objs = {156: bundle.objects[156]}
    grid = ChunkGrid()
    # 3x3 Adobe Wall room centered at (31, 10); east wall sits at x=32 in chunk (1, 0)
    for x, y in [(30, 9), (31, 9), (30, 10), (30, 11), (31, 11)]:
        grid.set_tile(x, y, TileState(object_id=156))

    # Without ensure_chunk_fn, unloaded east wall at x=32 leaks to outdoors
    is_in_no_cb, _ = compute_indoors_status(grid, objs, 31, 10)
    assert is_in_no_cb is False

    loaded_chunks: list[ChunkCoord] = []

    def _ensure_chunk(cc: ChunkCoord) -> None:
        loaded_chunks.append(cc)
        grid.ensure_chunk(cc)
        if cc == (1, 0):
            for y in (9, 10, 11):
                grid.set_tile(32, y, TileState(object_id=156))

    is_in_cb, avg_r = compute_indoors_status(grid, objs, 31, 10, ensure_chunk_fn=_ensure_chunk)
    assert is_in_cb is True
    assert avg_r > 0.8
    assert (1, 0) in loaded_chunks


def test_r2_p1_1_cold_restart_cross_chunk_sealed_room_and_no_wilderness_gen(tmp_path: Path) -> None:
    """[R2-P1-1] Cold-restarted Eve detects persisted cross-chunk rooms without extra wilderness."""
    bundle = _load_real_bundle()
    db_path = tmp_path / "r2_p1_1_room.db"
    now_ms = 1_700_000_000_000

    # Boot 1: pick a non-origin Eve target (tx, ty) and block its local ring so Eve spirals to
    # step 1 (sx, sy), where we place a 5x5 Adobe Wall (#156) sealed room spanning chunk seams.
    pers1 = PersistenceWorker(db_path)
    pers1.start()
    try:
        eng1 = TickEngine(world_bundle=bundle, persistence=pers1, rng_seed=_WORLD_SEED)
        lm1 = eng1._lineage  # pyright: ignore[reportPrivateUsage]
        tx, ty, chosen_count = 0, 0, 1
        for candidate_count in range(1, 30):
            lm1.eve_spawn_count = candidate_count
            peek = lm1.assign_birth([], now_ms, next_entity_id=1)
            if peek.birth_x != 0 and (
                peek.birth_x % CHUNK_SIZE == 0 or peek.birth_y % CHUNK_SIZE == 0
            ):
                tx, ty, chosen_count = peek.birth_x, peek.birth_y, candidate_count
                break
        assert tx != 0
        lm1.eve_spawn_count = chosen_count
        # Fill origin ±13 so Eve must relocate via spiral step 1.
        for dy in range(-13, 14):
            for dx in range(-13, 14):
                cc = ((tx + dx) // CHUNK_SIZE, (ty + dy) // CHUNK_SIZE)
                eng1._ensure_chunk_loaded(cc, now_ms)  # pyright: ignore[reportPrivateUsage]
                eng1.grid.set_tile(tx + dx, ty + dy, TileState(object_id=156))

        # Spiral step 1 lands at (sx, sy); shift room center to a seam tile right at (sx, sy)
        # (since sx = tx - 240, align if needed by using a 35x35 or seam-straddling room; here
        # step 2 has dx = -480 which is divisible by 32, so step 1 is at offset 16 and we place a
        # sealed room at (sx, sy) AND a cross-chunk seam room at step 2 where sx2 % 32 == 0).
        sx1, sy1 = tx - EVE_SPIRAL_STEP_TILES, ty + ((1 % 5) - 2) * 32
        for dy in range(-13, 14):
            for dx in range(-13, 14):
                cc = ((sx1 + dx) // CHUNK_SIZE, (sy1 + dy) // CHUNK_SIZE)
                eng1._ensure_chunk_loaded(cc, now_ms)  # pyright: ignore[reportPrivateUsage]
                eng1.grid.set_tile(sx1 + dx, sy1 + dy, TileState(object_id=156))

        sx2, sy2 = tx - 2 * EVE_SPIRAL_STEP_TILES, ty + ((2 % 5) - 2) * 32
        assert sx2 % CHUNK_SIZE == 0 or sy2 % CHUNK_SIZE == 0
        center_cc = (sx2 // CHUNK_SIZE, sy2 // CHUNK_SIZE)
        seam_chunks: set[ChunkCoord] = set()
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                cc = ((sx2 + dx) // CHUNK_SIZE, (sy2 + dy) // CHUNK_SIZE)
                seam_chunks.add(cc)
                eng1._ensure_chunk_loaded(cc, now_ms)  # pyright: ignore[reportPrivateUsage]
        assert len(seam_chunks) >= 2
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                oid = 156 if (abs(dx) == 2 or abs(dy) == 2) else 0
                eng1.grid.set_tile(sx2 + dx, sy2 + dy, TileState(object_id=oid))
        eng1._flush_dirty_chunks()  # pyright: ignore[reportPrivateUsage]
        eng1.shutdown_drop_all_players()
    finally:
        pers1.shutdown_and_flush()

    # Boot 2 (cold restart): step-2 neighbor chunks exist only in SQLite (not in login AOI).
    pers2 = PersistenceWorker(db_path)
    pers2.start()
    try:
        eng2 = TickEngine(world_bundle=bundle, persistence=pers2, rng_seed=_WORLD_SEED)
        neighbor_ccs = [cc for cc in seam_chunks if cc != center_cc]
        assert neighbor_ccs
        for ncc in neighbor_ccs:
            assert not eng2.grid.has_chunk(ncc)
        eve, _ = eng2.spawn_player_session(201, "eve_cold_room", soul_id="soul_cold_room")

        def _load_persisted(cc: ChunkCoord) -> None:
            eng2._load_persisted_chunk_if_present(cc, now_ms)  # pyright: ignore[reportPrivateUsage]

        is_in, _ = compute_indoors_status(
            eng2.grid, bundle.objects, eve.x, eve.y, ensure_chunk_fn=_load_persisted
        )
        assert not is_in, f"Eve spawned indoors inside cross-chunk room at ({eve.x}, {eve.y})"
        assert not is_tile_blocked(eve.x, eve.y, GridTileView(eng2.grid), bundle.objects)
        assert not (abs(eve.x - sx2) <= 1 and abs(eve.y - sy2) <= 1)
    finally:
        pers2.shutdown_and_flush()

    # Pure wilderness check: persisted-only neighbor lookups must not generate wilderness chunks.
    wild_db = tmp_path / "r2_p1_1_wild.db"
    pers_wild = PersistenceWorker(wild_db)
    pers_wild.start()
    try:
        eng_w = TickEngine(world_bundle=bundle, persistence=pers_wild, rng_seed=_WORLD_SEED)
        eng_w.spawn_player_session(202, "eve_wild", soul_id="soul_wild")
        assert len(eng_w.grid.loaded_chunk_coords()) <= 2
    finally:
        pers_wild.shutdown_and_flush()


def test_r2_p1_2_cursed_eve_spawn_count_persists_across_cold_restart(tmp_path: Path) -> None:
    """[R2-P1-2] cursed_spawn_count persists in world_meta so cold restarts never collide."""
    bundle = _load_real_bundle()
    db_path = tmp_path / "r2_p1_2_cursed.db"

    pers1 = PersistenceWorker(db_path)
    pers1.start()
    try:
        eng1 = TickEngine(world_bundle=bundle, persistence=pers1, rng_seed=_WORLD_SEED)
        adv1 = eng1._advanced  # pyright: ignore[reportPrivateUsage]
        lm1 = eng1._lineage  # pyright: ignore[reportPrivateUsage]
        adv1.curse_scores_by_soul["soul_cursed_a"] = 5
        e1, _ = eng1.spawn_player_session(301, "cursed_a", soul_id="soul_cursed_a")
        assert e1.cursed is True
        count1 = lm1.cursed_spawn_count
        assert count1 > 0
        pos1 = (e1.x, e1.y)
        eng1.shutdown_drop_all_players()
    finally:
        pers1.shutdown_and_flush()

    pers2 = PersistenceWorker(db_path)
    pers2.start()
    try:
        eng2 = TickEngine(world_bundle=bundle, persistence=pers2, rng_seed=_WORLD_SEED)
        adv2 = eng2._advanced  # pyright: ignore[reportPrivateUsage]
        lm2 = eng2._lineage  # pyright: ignore[reportPrivateUsage]
        assert lm2.cursed_spawn_count == count1
        adv2.curse_scores_by_soul["soul_cursed_b"] = 5
        e2, _ = eng2.spawn_player_session(302, "cursed_b", soul_id="soul_cursed_b")
        assert e2.cursed is True
        assert lm2.cursed_spawn_count > count1
        assert (e2.x, e2.y) != pos1
        assert e2.x < pos1[0]
    finally:
        pers2.shutdown_and_flush()


def test_r2_p2_7_eve_spawn_all_16_spiral_steps_blocked_falls_back_west(tmp_path: Path) -> None:
    """[R2-P2-7] Exhausting all 16 spiral steps steps linearly west instead of spawning in walls."""
    bundle = _load_real_bundle()
    db_path = tmp_path / "r2_p2_7_walls.db"
    now_ms = 1_700_000_000_000

    pers = PersistenceWorker(db_path)
    pers.start()
    try:
        engine = TickEngine(world_bundle=bundle, persistence=pers, rng_seed=_WORLD_SEED)
        lm = engine._lineage  # pyright: ignore[reportPrivateUsage]
        peek = lm.assign_birth([], now_ms, next_entity_id=engine.entities.peek_next_id())
        rx, ry = peek.birth_x, peek.birth_y

        def _wall_block(cx: int, cy: int) -> None:
            for y in range(cy - 13, cy + 14):
                for x in range(cx - 13, cx + 14):
                    cc = (x // CHUNK_SIZE, y // CHUNK_SIZE)
                    if not engine.grid.has_chunk(cc):
                        engine._ensure_chunk_loaded(cc, now_ms)  # pyright: ignore[reportPrivateUsage]
                    engine.grid.set_tile(x, y, TileState(object_id=156))

        # Block the origin and every one of the 16 spiral relocation targets beyond max_radius=12.
        _wall_block(rx, ry)
        for step in range(1, 17):
            sx = rx - step * EVE_SPIRAL_STEP_TILES
            sy = ry + ((step % 5) - 2) * 32
            _wall_block(sx, sy)

        eve, _ = engine.spawn_player_session(401, "eve_all_walled", soul_id="soul_all_walled")
        assert not is_tile_blocked(eve.x, eve.y, GridTileView(engine.grid), bundle.objects)
        assert not compute_indoors_status(engine.grid, bundle.objects, eve.x, eve.y)[0]
        assert engine.grid.get_tile(eve.x, eve.y).object_id == 0
        assert eve.x < rx
    finally:
        pers.shutdown_and_flush()


def test_r3_p2_1_cursed_eve_mixed_curse_scores_zero_collisions() -> None:
    """[R3-P2-1] 200 cursed Eves with varying curse_scores never collide on spawn coords."""
    bundle = _load_real_bundle()
    lm = LineageManager(bundle.objects, world_bundle=bundle, world_seed=_WORLD_SEED)
    coords: list[tuple[int, int]] = []
    for i in range(1, 201):
        res = lm.assign_birth(
            [], 1_000 * i, next_entity_id=i * 3, cursed=True, curse_score=6 - (i % 4)
        )
        lm.commit_birth(None, 1_000 * i, is_eve=True, cursed=True)
        assert res.birth_x <= -2048
        coords.append((res.birth_x, res.birth_y))
    assert len(set(coords)) == 200
    assert all(coords[i][0] < coords[i - 1][0] for i in range(1, len(coords)))


def test_r3_p2_2_linear_fallback_prefers_hazard_free_over_wolf_tile() -> None:
    """[R3-P2-2] Westward linear fallback picks hazard-free tile over a wolf-occupied tile."""
    bundle, grid = _load_real_bundle(), ChunkGrid()
    centers = [(0, 0)] + [(-s * EVE_SPIRAL_STEP_TILES, ((s % 5) - 2) * 32) for s in range(1, 17)]
    for cx, cy in centers:
        for dy in range(-12, 13):
            for dx in range(-12, 13):
                grid.set_tile(cx + dx, cy + dy, TileState(object_id=156), mark_dirty=False)
    grid.set_tile(-16, 0, TileState(object_id=418), mark_dirty=False)
    grid.set_tile(-32, 0, TileState(object_id=53), mark_dirty=False)
    for step in range(3, 65):
        grid.set_tile(-step * 16, 0, TileState(object_id=156), mark_dirty=False)
    eve = PlayerEntity(
        entity_id=9, session_id=1, identifier="EVE", object_id=19, x=0, y=0, is_eve=True
    )
    spot = find_safe_eve_spawn(
        grid,
        bundle.objects,
        PropertyManager(),
        0,
        0,
        5_000_000,
        eve,
        ensure_chunk_fn=lambda cc: grid.ensure_chunk(cc, mark_dirty=False),
        load_persisted_fn=lambda _cc: False,
    )
    assert spot == (-32, 0)
    assert not has_hazard_within_radius_grid(grid, bundle.objects, -32, 0, radius=2)
