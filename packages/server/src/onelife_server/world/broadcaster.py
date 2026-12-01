"""AOI chunk delta & AOI-culled entity delta broadcast builder (with 64KiB frame guard)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import msgspec
from onelife_schema import ChunkDeltaBatch, EntityDelta, EntityDeltaBatch, TileDelta

from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.entities import EntityTable

MAX_ENTITY_BATCH_BYTES: int = 60_000


@dataclass(frozen=True)
class TickBroadcast:
    """Encoded ServerMsg packets keyed by target session_id."""

    per_session_packets: dict[int, list[bytes]]
    tick_number: int
    disconnect_session_ids: tuple[int, ...] = ()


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
    if len(full) <= MAX_ENTITY_BATCH_BYTES or len(deltas) <= 1:
        return [full]
    out: list[bytes] = []
    chunk_size = max(1, len(deltas) // ((len(full) // MAX_ENTITY_BATCH_BYTES) + 1))
    for i in range(0, len(deltas), chunk_size):
        sub = tuple(deltas[i : i + chunk_size])
        rem = removed_ids if i == 0 else ()
        out.append(
            msgspec.msgpack.encode(
                EntityDeltaBatch(server_tick=tick_number, entities=sub, removed_ids=rem)
            )
        )
    return out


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
    """Assemble per-session AOI ChunkDeltaBatch & AOI-filtered EntityDeltaBatch packets."""
    all_ents = entities.all_entities()
    deltas_by_eid: dict[int, EntityDelta] = {}
    chunk_by_eid: dict[int, ChunkCoord] = {}
    for e in all_ents:
        chunk_by_eid[e.entity_id] = world_to_chunk(e.x, e.y)[0]
    removed_set = set(removed_ids)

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

        # AOI-culled entity visibility: always include self + entities in 3x3 AOI chunks
        visible_now: set[int] = set()
        visible_deltas: list[EntityDelta] = []
        for other in all_ents:
            if (
                other.entity_id == ent.entity_id
                or ent.vog_enabled
                or chunk_by_eid[other.entity_id] in desired_aoi
            ):
                visible_now.add(other.entity_id)
                d = deltas_by_eid.get(other.entity_id)
                if d is None:
                    d = other.to_delta()
                    deltas_by_eid[other.entity_id] = d
                visible_deltas.append(d)

        prev_vis = ent.visible_entity_ids
        left_ids = tuple(sorted((prev_vis - visible_now) | removed_set))
        entered_ids = visible_now - prev_vis
        ent.visible_entity_ids = visible_now

        if entity_dirty or entered_ids or left_ids:
            packets.extend(_encode_entity_batches_bounded(tick_number, visible_deltas, left_ids))

        if not packets:
            per_session.pop(sid, None)

    return TickBroadcast(
        per_session_packets=per_session,
        tick_number=tick_number,
        disconnect_session_ids=disconnect_session_ids,
    )
