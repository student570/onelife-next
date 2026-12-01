"""AOI chunk delta & entity delta broadcast builder (with same-tick deduplication)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import msgspec
from onelife_schema import ChunkDeltaBatch, EntityDeltaBatch, TileDelta

from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.entities import EntityTable


@dataclass(frozen=True)
class TickBroadcast:
    """Encoded ServerMsg packets keyed by target session_id."""

    per_session_packets: dict[int, list[bytes]]
    tick_number: int
    disconnect_session_ids: tuple[int, ...] = ()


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
) -> TickBroadcast:
    """Assemble per-session AOI ChunkDeltaBatch & EntityDeltaBatch packets."""
    ent_batch_bytes: bytes | None = None
    if entity_dirty and (entities.count() > 0 or removed_ids):
        ent_batch = EntityDeltaBatch(
            server_tick=tick_number,
            entities=tuple(e.to_delta() for e in entities.all_entities()),
            removed_ids=removed_ids,
        )
        ent_batch_bytes = msgspec.msgpack.encode(ent_batch)

    for sid in entities.session_ids():
        ent = entities.get_by_session(sid)
        if ent is None:
            continue
        packets = per_session.setdefault(sid, [])
        desired_aoi = set(ChunkGrid.iter_aoi_coords(ent.x, ent.y))
        newly_entered = sorted(desired_aoi - ent.aoi_chunks)
        newly_entered_set = set(newly_entered)
        ent.aoi_chunks = desired_aoi
        for coord in newly_entered:
            packets.append(msgspec.msgpack.encode(grid.build_chunk_delta_batch(coord)))
        for coord, tile_list in changed_tiles_by_chunk.items():
            if coord in desired_aoi and coord not in newly_entered_set:
                packets.append(
                    msgspec.msgpack.encode(
                        ChunkDeltaBatch(chunk_x=coord[0], chunk_y=coord[1], tiles=tuple(tile_list))
                    )
                )
        if ent_batch_bytes is not None:
            packets.append(ent_batch_bytes)
        if not packets:
            per_session.pop(sid, None)

    return TickBroadcast(
        per_session_packets=per_session,
        tick_number=tick_number,
        disconnect_session_ids=disconnect_session_ids,
    )
