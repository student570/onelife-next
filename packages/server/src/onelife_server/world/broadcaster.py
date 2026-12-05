"""AOI chunk delta & AOI-culled entity delta broadcast builder (with 64KiB frame guard)."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass

import msgspec
from onelife_schema import ChunkDeltaBatch, EntityDelta, EntityDeltaBatch, RoleLevel, TileDelta

from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity

MAX_ENTITY_BATCH_BYTES: int = 60_000
MAX_NEW_CHUNKS_PER_TICK: int = 2
MAX_VOG_NEW_CHUNKS_PER_TICK: int = 8
MAX_FRESH_CHUNK_GENS_PER_TICK: int = 1


@dataclass(frozen=True)
class TickBroadcast:
    """Encoded ServerMsg packets keyed by target session_id."""

    per_session_packets: dict[int, list[bytes]]
    tick_number: int
    disconnect_session_ids: tuple[int, ...] = ()
    replaced_session_ids: tuple[int, ...] = ()


def _dedup_tile_deltas(tile_list: list[TileDelta]) -> tuple[TileDelta, ...]:
    """Keep the latest TileDelta per `(x, y)` coordinate while preserving order."""
    if len(tile_list) <= 1:
        return tuple(tile_list)
    by_coord: dict[tuple[int, int], TileDelta] = {}
    for td in tile_list:
        by_coord[(td.x, td.y)] = td
    return tuple(by_coord.values())


def _encode_chunk_batches_bounded(
    chunk_x: int,
    chunk_y: int,
    tiles: tuple[TileDelta, ...],
    biome_quads: tuple[int, ...] = (),
    biome_grid: bytes = b"",
) -> list[bytes]:
    """Encode ChunkDeltaBatch split under 60KiB so frames never exceed the 64KiB WS limit."""
    full = msgspec.msgpack.encode(
        ChunkDeltaBatch(
            chunk_x=chunk_x,
            chunk_y=chunk_y,
            tiles=tiles,
            biome_quads=biome_quads,
            biome_grid=biome_grid,
        )
    )
    if len(full) <= MAX_ENTITY_BATCH_BYTES or len(tiles) <= 1:
        return [full]
    out: list[bytes] = []
    n = len(tiles)
    est_size = max(1, n // ((len(full) // MAX_ENTITY_BATCH_BYTES) + 1))
    idx = 0
    while idx < n:
        end = min(n, idx + est_size)
        quads = biome_quads if idx == 0 else ()
        bgrid = biome_grid if idx == 0 else b""
        pkt = msgspec.msgpack.encode(
            ChunkDeltaBatch(
                chunk_x=chunk_x,
                chunk_y=chunk_y,
                tiles=tiles[idx:end],
                biome_quads=quads,
                biome_grid=bgrid,
            )
        )
        while len(pkt) > MAX_ENTITY_BATCH_BYTES and (end - idx) > 1:
            end = idx + max(1, (end - idx) // 2)
            pkt = msgspec.msgpack.encode(
                ChunkDeltaBatch(
                    chunk_x=chunk_x,
                    chunk_y=chunk_y,
                    tiles=tiles[idx:end],
                    biome_quads=quads,
                    biome_grid=bgrid,
                )
            )
        out.append(pkt)
        idx = end
    return out


encode_chunk_batches_bounded = _encode_chunk_batches_bounded


def _encode_entity_batches_bounded(
    tick_number: int,
    deltas: list[EntityDelta],
    removed_ids: tuple[int, ...],
) -> list[bytes]:
    """Encode EntityDeltaBatch split under 60KiB so frames never exceed the 64KiB WS limit."""
    if not deltas and not removed_ids:
        return []
    full = msgspec.msgpack.encode(
        EntityDeltaBatch(
            server_tick=tick_number,
            entities=tuple(deltas),
            removed_ids=removed_ids,
        )
    )
    if len(full) <= MAX_ENTITY_BATCH_BYTES:
        return [full]

    out: list[bytes] = []
    rem_idx = 0
    rem_len = len(removed_ids)
    ent_idx = 0
    ent_len = len(deltas)

    if ent_len > 0:
        est_size = max(1, ent_len // ((len(full) // MAX_ENTITY_BATCH_BYTES) + 1))
        while ent_idx < ent_len:
            end = min(ent_len, ent_idx + est_size)
            rem_slice = removed_ids[rem_idx:] if (ent_idx == 0 and rem_len <= 1024) else ()
            pkt = msgspec.msgpack.encode(
                EntityDeltaBatch(
                    server_tick=tick_number,
                    entities=tuple(deltas[ent_idx:end]),
                    removed_ids=rem_slice,
                )
            )
            if len(pkt) > MAX_ENTITY_BATCH_BYTES and rem_slice:
                rem_slice = ()
                pkt = msgspec.msgpack.encode(
                    EntityDeltaBatch(
                        server_tick=tick_number,
                        entities=tuple(deltas[ent_idx:end]),
                        removed_ids=(),
                    )
                )
            while len(pkt) > MAX_ENTITY_BATCH_BYTES and (end - ent_idx) > 1:
                end = ent_idx + max(1, (end - ent_idx) // 2)
                pkt = msgspec.msgpack.encode(
                    EntityDeltaBatch(
                        server_tick=tick_number,
                        entities=tuple(deltas[ent_idx:end]),
                        removed_ids=rem_slice,
                    )
                )
            out.append(pkt)
            if rem_slice:
                rem_idx = rem_len
            ent_idx = end

    if rem_idx < rem_len:
        rem_chunk = 4096
        while rem_idx < rem_len:
            end = min(rem_len, rem_idx + rem_chunk)
            pkt = msgspec.msgpack.encode(
                EntityDeltaBatch(
                    server_tick=tick_number,
                    entities=(),
                    removed_ids=removed_ids[rem_idx:end],
                )
            )
            while len(pkt) > MAX_ENTITY_BATCH_BYTES and (end - rem_idx) > 1:
                end = rem_idx + max(1, (end - rem_idx) // 2)
                pkt = msgspec.msgpack.encode(
                    EntityDeltaBatch(
                        server_tick=tick_number,
                        entities=(),
                        removed_ids=removed_ids[rem_idx:end],
                    )
                )
            out.append(pkt)
            rem_idx = end

    return out


def _pregenerate_fair_fresh_chunks(
    *,
    grid: ChunkGrid,
    session_plans: list[tuple[int, PlayerEntity, set[ChunkCoord], int, list[ChunkCoord]]],
    tick_number: int,
    ensure_chunk_fn: Callable[[ChunkCoord], None],
    fresh_gens_budget: int,
) -> int:
    """Allocate fresh chunk gens fairly: all players' center chunks first, then round-robin."""
    n = len(session_plans)
    start = tick_number % n if n > 0 else 0
    order = [session_plans[(start + i) % n] for i in range(n)]
    used = 0
    # Phase 1: prioritize each player's standing center chunk (distance 0)
    for _sid, ent, _desired, _budget, newly_entered in order:
        if used >= fresh_gens_budget:
            return used
        player_cc = world_to_chunk(ent.x, ent.y)[0]
        if player_cc in newly_entered and not grid.has_chunk(player_cc):
            ensure_chunk_fn(player_cc)
            used += 1
    # Phase 2: round-robin remaining unloaded AOI chunks across players
    cursors = [0] * n
    while used < fresh_gens_budget:
        progressed = False
        for idx, (_sid, _ent, _desired, _budget, newly_entered) in enumerate(order):
            if used >= fresh_gens_budget:
                break
            pos = cursors[idx]
            while pos < len(newly_entered) and grid.has_chunk(newly_entered[pos]):
                pos += 1
            if pos < len(newly_entered):
                ensure_chunk_fn(newly_entered[pos])
                used += 1
                pos += 1
                progressed = True
            cursors[idx] = pos
        if not progressed:
            break
    return used


def build_tick_broadcast(
    *,
    tick_number: int,
    grid: ChunkGrid,
    entities: EntityTable,
    entity_dirty: bool,
    removed_ids: tuple[int, ...],
    changed_tiles_by_chunk: Mapping[ChunkCoord, list[TileDelta]],
    per_session: dict[int, list[bytes]],
    disconnect_session_ids: tuple[int, ...] = (),
    replaced_session_ids: tuple[int, ...] = (),
    now_ms: int | None = None,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    fresh_gens_budget: int = MAX_FRESH_CHUNK_GENS_PER_TICK,
    dirty_entity_ids: Collection[int] | None = None,
    rejected_move_eids: Collection[int] | None = None,
) -> TickBroadcast:
    """Assemble per-session AOI ChunkDeltaBatch & AOI-filtered EntityDeltaBatch packets."""
    del removed_ids  # left_ids is derived from prev_vis - visible_now per session
    all_ents = entities.all_entities()
    deltas_by_eid: dict[int, EntityDelta] = {}
    entities_by_chunk: dict[ChunkCoord, list[PlayerEntity]] = {}
    for e in all_ents:
        cc = world_to_chunk(e.x, e.y)[0]
        entities_by_chunk.setdefault(cc, []).append(e)

    dirty_set: frozenset[int] = frozenset(dirty_entity_ids) if dirty_entity_ids else frozenset()
    rejected_set: frozenset[int] = (
        frozenset(rejected_move_eids) if rejected_move_eids else frozenset()
    )

    # Pre-encode deduplicated changed chunk batches once outside the session loop
    encoded_changed_chunks: dict[ChunkCoord, list[bytes]] = {}
    for coord, tile_list in changed_tiles_by_chunk.items():
        if not tile_list:
            continue
        deduped = _dedup_tile_deltas(tile_list)
        encoded_changed_chunks[coord] = _encode_chunk_batches_bounded(coord[0], coord[1], deduped)

    # Cache full chunk snapshots across sessions entering the same chunk in this tick
    encoded_full_chunks: dict[ChunkCoord, list[bytes]] = {}

    def _get_delta(target: PlayerEntity) -> EntityDelta:
        oid = target.entity_id
        d = deltas_by_eid.get(oid)
        if d is None:
            d = target.to_delta(now_ms=now_ms)
            deltas_by_eid[oid] = d
        return d

    session_plans: list[tuple[int, PlayerEntity, set[ChunkCoord], int, list[ChunkCoord]]] = []
    for sid in entities.session_ids():
        ent = entities.get_by_session(sid)
        if ent is None:
            continue
        desired_aoi = set(ChunkGrid.iter_aoi_coords(ent.x, ent.y))
        if ent.vog_enabled and ent.role == RoleLevel.ADMIN:
            desired_aoi.update(entities_by_chunk.keys())
            desired_aoi.update(grid.loaded_chunk_coords())
            chunk_budget = MAX_VOG_NEW_CHUNKS_PER_TICK
        else:
            chunk_budget = MAX_NEW_CHUNKS_PER_TICK
        player_cc = world_to_chunk(ent.x, ent.y)[0]
        newly_entered = sorted(
            desired_aoi - ent.aoi_chunks,
            key=lambda c: ((c[0] - player_cc[0]) ** 2 + (c[1] - player_cc[1]) ** 2, c),
        )
        session_plans.append((sid, ent, desired_aoi, chunk_budget, newly_entered))

    if ensure_chunk_fn is not None and fresh_gens_budget > 0 and session_plans:
        _pregenerate_fair_fresh_chunks(
            grid=grid,
            session_plans=session_plans,
            tick_number=tick_number,
            ensure_chunk_fn=ensure_chunk_fn,
            fresh_gens_budget=fresh_gens_budget,
        )

    for sid, ent, desired_aoi, chunk_budget, newly_entered in session_plans:
        packets = per_session.setdefault(sid, [])

        # Send EntityDeltaBatch BEFORE ChunkDeltaBatch so teleport/respawn updates local
        # position before new AOI chunk snapshots arrive on the client.
        visible_now: set[int] = set()
        visible_entities: list[PlayerEntity] = []
        candidates: list[PlayerEntity]
        if ent.vog_enabled and ent.role == RoleLevel.ADMIN:
            candidates = all_ents
        else:
            candidates = []
            seen_self = False
            for coord in desired_aoi:
                bucket = entities_by_chunk.get(coord)
                if bucket:
                    for other in bucket:
                        if other.entity_id == ent.entity_id:
                            seen_self = True
                        candidates.append(other)
            if not seen_self:
                candidates.append(ent)

        for other in candidates:
            oid = other.entity_id
            if oid in visible_now:
                continue
            visible_now.add(oid)
            visible_entities.append(other)

        prev_vis = ent.visible_entity_ids
        left_ids = tuple(sorted(prev_vis - visible_now))
        entered_ids = visible_now - prev_vis
        ent.visible_entity_ids = visible_now

        self_rejected = ent.entity_id in rejected_set
        if entity_dirty:
            send_deltas = [_get_delta(other) for other in visible_entities]
            packets.extend(_encode_entity_batches_bounded(tick_number, send_deltas, left_ids))
        else:
            session_dirty_ids = visible_now & dirty_set
            if session_dirty_ids or entered_ids or left_ids or self_rejected:
                send_ids = session_dirty_ids | entered_ids
                if self_rejected:
                    send_ids = send_ids | {ent.entity_id}
                send_deltas = [
                    _get_delta(other) for other in visible_entities if other.entity_id in send_ids
                ]
                packets.extend(_encode_entity_batches_bounded(tick_number, send_deltas, left_ids))

        to_send: list[ChunkCoord] = []
        for coord in newly_entered:
            if len(to_send) >= chunk_budget:
                break
            if ensure_chunk_fn is not None and not grid.has_chunk(coord):
                continue
            to_send.append(coord)
        to_send_set = set(to_send)
        ent.aoi_chunks = (ent.aoi_chunks & desired_aoi) | to_send_set
        for coord in to_send:
            cached_full = encoded_full_chunks.get(coord)
            if cached_full is None:
                batch = grid.build_chunk_delta_batch(coord)
                cached_full = _encode_chunk_batches_bounded(
                    batch.chunk_x,
                    batch.chunk_y,
                    batch.tiles,
                    batch.biome_quads,
                    batch.biome_grid,
                )
                encoded_full_chunks[coord] = cached_full
            packets.extend(cached_full)
        for coord, pkts in encoded_changed_chunks.items():
            if coord in ent.aoi_chunks and coord not in to_send_set:
                packets.extend(pkts)

        if not packets:
            per_session.pop(sid, None)

    return TickBroadcast(
        per_session_packets=per_session,
        tick_number=tick_number,
        disconnect_session_ids=disconnect_session_ids,
        replaced_session_ids=replaced_session_ids,
    )
