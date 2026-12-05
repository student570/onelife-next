"""Regression tests for Track W2-4 cross-chunk sync & fair fresh-chunk scheduling."""

from __future__ import annotations

import msgspec
from onelife_schema import ChunkDeltaBatch, EntityDeltaBatch, RoleLevel, ServerMsg
from onelife_server.world.broadcaster import (
    MAX_ENTITY_BATCH_BYTES,
    build_tick_broadcast,
    encode_chunk_batches_bounded,
)
from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkCoord, ChunkGrid, TileState
from onelife_server.world.entities import EntityTable


def _decode_chunk_batches(packets: list[bytes]) -> list[ChunkDeltaBatch]:
    out: list[ChunkDeltaBatch] = []
    for raw in packets:
        msg = msgspec.msgpack.decode(raw, type=ServerMsg)
        if isinstance(msg, ChunkDeltaBatch):
            out.append(msg)
    return out


def _seed_chunk_with_biomes(grid: ChunkGrid, coord: ChunkCoord, biome_val: int = 2) -> None:
    grid.ensure_chunk(coord)
    grid.set_chunk_biome_grid(coord, bytes([biome_val]) * (CHUNK_SIZE * CHUNK_SIZE))
    grid.set_chunk_biome_quads(coord, (biome_val, biome_val, biome_val, biome_val))


def test_full_chunk_snapshot_always_carries_biome_even_when_empty_and_on_reentry() -> None:
    """P0-1: Full snapshot packet 0 always carries biome_grid/quads (empty, dense, or re-entry)."""
    grid = ChunkGrid()
    entities = EntityTable()
    ent = entities.spawn_player(
        session_id=1, identifier="Alice", x=5, y=5, account_email="a@test.local"
    )
    ent.aoi_chunks.clear()
    _seed_chunk_with_biomes(grid, (0, 0), biome_val=3)

    # 1. Empty chunk (0 non-empty tiles) must still send biome_grid on packet 0
    bc1 = build_tick_broadcast(
        tick_number=1,
        grid=grid,
        entities=entities,
        entity_dirty=False,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
        ensure_chunk_fn=lambda c: _seed_chunk_with_biomes(grid, c),
        fresh_gens_budget=1,
    )
    batches_0_0 = [
        b
        for b in _decode_chunk_batches(bc1.per_session_packets.get(1, []))
        if (b.chunk_x, b.chunk_y) == (0, 0)
    ]
    assert len(batches_0_0) == 1
    assert batches_0_0[0].tiles == ()
    assert len(batches_0_0[0].biome_grid) == CHUNK_SIZE * CHUNK_SIZE

    # 2. Multi-batch dense chunk: packet 0 carries biome_grid, continuation slices omit it
    for x in range(CHUNK_SIZE):
        for y in range(CHUNK_SIZE):
            grid.set_tile(
                x,
                y,
                TileState(
                    object_id=31,
                    contained_ids=(32, 33, 34, 35),
                    contained_decay_etas_ms=(1000, 2000, 3000, 4000),
                ),
            )
    full_batch = grid.build_chunk_delta_batch((0, 0))
    pkts = encode_chunk_batches_bounded(
        full_batch.chunk_x,
        full_batch.chunk_y,
        full_batch.tiles,
        full_batch.biome_quads,
        full_batch.biome_grid,
    )
    assert len(pkts) >= 2
    assert all(len(p) <= MAX_ENTITY_BATCH_BYTES for p in pkts)
    decoded = _decode_chunk_batches(pkts)
    assert len(decoded[0].biome_grid) == CHUNK_SIZE * CHUNK_SIZE
    assert all(b.biome_grid == b"" and b.biome_quads == () for b in decoded[1:])

    # 3. Leave 3x3 AOI to (2,0), clear (0,0), return to (1,0) -> re-entry sends biome_grid
    ent.x, ent.y = 68, 5
    build_tick_broadcast(
        tick_number=2,
        grid=grid,
        entities=entities,
        entity_dirty=False,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
        ensure_chunk_fn=lambda c: _seed_chunk_with_biomes(grid, c),
        fresh_gens_budget=1,
    )
    assert (0, 0) not in ent.aoi_chunks

    for x in range(CHUNK_SIZE):
        for y in range(CHUNK_SIZE):
            grid.set_tile(x, y, TileState(object_id=0))

    ent.x, ent.y = 35, 5
    reentry_batches: list[ChunkDeltaBatch] = []
    for tick in range(3, 12):
        bc = build_tick_broadcast(
            tick_number=tick,
            grid=grid,
            entities=entities,
            entity_dirty=False,
            removed_ids=(),
            changed_tiles_by_chunk={},
            per_session={},
            ensure_chunk_fn=lambda c: _seed_chunk_with_biomes(grid, c),
            fresh_gens_budget=2,
        )
        reentry_batches.extend(
            b
            for b in _decode_chunk_batches(bc.per_session_packets.get(1, []))
            if (b.chunk_x, b.chunk_y) == (0, 0)
        )
        if reentry_batches:
            break
    assert len(reentry_batches) == 1
    assert reentry_batches[0].tiles == ()
    assert len(reentry_batches[0].biome_grid) == CHUNK_SIZE * CHUNK_SIZE


def test_fair_fresh_chunk_generation_no_head_of_line_starvation() -> None:
    """P1-2: Six players teleporting to virgin chunks all get their center chunk in <=6 ticks."""
    grid = ChunkGrid()
    entities = EntityTable()
    coords = [(-500, -500), (500, -500), (-500, 500), (500, 500), (1000, 1000), (-1000, -1000)]
    sids: list[int] = []
    for idx, (tx, ty) in enumerate(coords, start=1):
        ent = entities.spawn_player(
            session_id=idx,
            identifier=f"P{idx}",
            x=tx,
            y=ty,
            role=RoleLevel.PLAYER,
            account_email=f"p{idx}@test.local",
        )
        ent.aoi_chunks.clear()
        sids.append(idx)

    center_arrived: dict[int, int] = {}
    full_arrived: dict[int, int] = {}
    for tick in range(1, 70):
        build_tick_broadcast(
            tick_number=tick,
            grid=grid,
            entities=entities,
            entity_dirty=False,
            removed_ids=(),
            changed_tiles_by_chunk={},
            per_session={},
            ensure_chunk_fn=lambda c: _seed_chunk_with_biomes(grid, c),
            fresh_gens_budget=1,
        )
        for sid in sids:
            ent = entities.get_by_session(sid)
            assert ent is not None
            center_cc = (ent.x // CHUNK_SIZE, ent.y // CHUNK_SIZE)
            if sid not in center_arrived and center_cc in ent.aoi_chunks:
                center_arrived[sid] = tick
            desired = set(ChunkGrid.iter_aoi_coords(ent.x, ent.y))
            if sid not in full_arrived and desired.issubset(ent.aoi_chunks):
                full_arrived[sid] = tick

    assert set(center_arrived.keys()) == set(sids)
    # Every single player gets their center chunk in the first 6 ticks (not tick 46!)
    assert max(center_arrived.values()) <= len(sids)
    # Surrounding chunks are distributed evenly so all players finish within 54 ticks
    assert set(full_arrived.keys()) == set(sids)
    assert max(full_arrived.values()) <= 54
    assert max(full_arrived.values()) - min(full_arrived.values()) <= len(sids)


def test_fair_fresh_gen_shared_chunk_uses_single_budget() -> None:
    """Two players standing in the same unloaded chunk share 1 fresh gen and both receive it."""
    grid = ChunkGrid()
    entities = EntityTable()
    p1 = entities.spawn_player(
        session_id=1, identifier="A", x=-1, y=-1, account_email="a@test.local"
    )
    p2 = entities.spawn_player(
        session_id=2, identifier="B", x=-2, y=-2, account_email="b@test.local"
    )
    p1.aoi_chunks.clear()
    p2.aoi_chunks.clear()

    gen_calls: list[ChunkCoord] = []

    def _gen(c: ChunkCoord) -> None:
        gen_calls.append(c)
        _seed_chunk_with_biomes(grid, c)

    build_tick_broadcast(
        tick_number=1,
        grid=grid,
        entities=entities,
        entity_dirty=False,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
        ensure_chunk_fn=_gen,
        fresh_gens_budget=1,
    )
    assert gen_calls == [(-1, -1)]
    assert (-1, -1) in p1.aoi_chunks
    assert (-1, -1) in p2.aoi_chunks


def test_teleport_emits_entity_delta_before_chunk_delta() -> None:
    """R2-P0-1: EntityDeltaBatch must be emitted before ChunkDeltaBatch on teleport/respawn."""
    grid = ChunkGrid()
    entities = EntityTable()
    ent = entities.spawn_player(
        session_id=1, identifier="Teleporter", x=5, y=5, account_email="tp@test.local"
    )
    ent.aoi_chunks.clear()
    _seed_chunk_with_biomes(grid, (0, 0), biome_val=1)
    build_tick_broadcast(
        tick_number=1,
        grid=grid,
        entities=entities,
        entity_dirty=True,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
        ensure_chunk_fn=lambda c: _seed_chunk_with_biomes(grid, c),
        fresh_gens_budget=2,
    )

    ent.x = 10 * CHUNK_SIZE + 5
    ent.y = 10 * CHUNK_SIZE + 5
    bc_tp = build_tick_broadcast(
        tick_number=2,
        grid=grid,
        entities=entities,
        entity_dirty=True,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
        ensure_chunk_fn=lambda c: _seed_chunk_with_biomes(grid, c),
        fresh_gens_budget=2,
    )
    decoded = [msgspec.msgpack.decode(raw, type=ServerMsg) for raw in bc_tp.per_session_packets[1]]
    first_ent = next(i for i, m in enumerate(decoded) if isinstance(m, EntityDeltaBatch))
    first_chunk = next(i for i, m in enumerate(decoded) if isinstance(m, ChunkDeltaBatch))
    assert first_ent < first_chunk
