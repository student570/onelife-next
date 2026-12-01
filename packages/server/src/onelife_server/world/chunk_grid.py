"""32x32 ChunkGrid spatial storage and immutable snapshot serialization (v4 + v1/v2/v3 compat)."""

from __future__ import annotations

import msgspec
from onelife_schema import ChunkDeltaBatch, TileDelta

CHUNK_SIZE: int = 32
CHUNK_SNAPSHOT_VERSION: int = 4
ChunkCoord = tuple[int, int]
LocalCoord = tuple[int, int]


class TileState(msgspec.Struct, frozen=True):
    """Immutable state of a single non-empty world tile."""

    object_id: int
    contained_ids: tuple[int, ...] = ()
    metadata_id: int = 0
    decay_eta_ms: int = 0
    decay_time_stretch: float = 1.0
    contained_decay_etas_ms: tuple[int, ...] = ()
    floor_id: int = 0


class ChunkSnapshot(msgspec.Struct, frozen=True):
    """Immutable MessagePack v4 snapshot stored in SQLite WAL `chunks` table."""

    schema_version: int
    cx: int
    cy: int
    tiles: tuple[
        tuple[int, int, int, tuple[int, ...], int, int, float, tuple[int, ...], int],
        ...,
    ]


class _LegacyChunkSnapshotV3(msgspec.Struct, frozen=True):
    schema_version: int
    cx: int
    cy: int
    tiles: tuple[
        tuple[int, int, int, tuple[int, ...], int, int, float, tuple[int, ...]],
        ...,
    ]


class _LegacyChunkSnapshotV2(msgspec.Struct, frozen=True):
    schema_version: int
    cx: int
    cy: int
    tiles: tuple[tuple[int, int, int, tuple[int, ...], int, int, float], ...]


class _LegacyChunkSnapshotV1(msgspec.Struct, frozen=True):
    schema_version: int
    cx: int
    cy: int
    tiles: tuple[tuple[int, int, int, tuple[int, ...], int], ...]


def world_to_chunk(x: int, y: int) -> tuple[ChunkCoord, LocalCoord]:
    """Convert world coordinates to (chunk_coord, local_coord in 0..31)."""
    cx, lx = divmod(x, CHUNK_SIZE)
    cy, ly = divmod(y, CHUNK_SIZE)
    return (cx, cy), (lx, ly)


class ChunkGrid:
    """Authoritative in-memory 32x32 chunk grid (solely mutated by TickEngine)."""

    def __init__(self) -> None:
        self._chunks: dict[ChunkCoord, dict[LocalCoord, TileState]] = {}
        self._dirty_coords: set[ChunkCoord] = set()
        self._biome_quads: dict[ChunkCoord, tuple[int, ...]] = {}
        self._chunk_last_access_ms: dict[ChunkCoord, int] = {}

    def has_chunk(self, coord: ChunkCoord) -> bool:
        return coord in self._chunks

    def touch_chunk(self, coord: ChunkCoord, now_ms: int) -> None:
        if coord in self._chunks:
            self._chunk_last_access_ms[coord] = now_ms

    def loaded_chunk_coords(self) -> list[ChunkCoord]:
        return list(self._chunks.keys())

    def unload_chunk(self, coord: ChunkCoord) -> bytes | None:
        """Unload a chunk from memory; returns encoded snapshot if dirty, else None."""
        raw: bytes | None = None
        if coord in self._dirty_coords:
            raw = self.encode_chunk(coord)
            self._dirty_coords.discard(coord)
        self._chunks.pop(coord, None)
        self._biome_quads.pop(coord, None)
        self._chunk_last_access_ms.pop(coord, None)
        return raw

    def chunk_last_access_ms(self, coord: ChunkCoord) -> int:
        return self._chunk_last_access_ms.get(coord, 0)

    def has_biome_quads(self, coord: ChunkCoord) -> bool:
        return coord in self._biome_quads

    def set_chunk_biome_quads(self, coord: ChunkCoord, quads: tuple[int, ...]) -> None:
        self._biome_quads[coord] = quads

    def ensure_chunk(self, coord: ChunkCoord) -> None:
        if coord not in self._chunks:
            self._chunks[coord] = {}
            self._dirty_coords.add(coord)

    def iter_non_empty_tiles(self) -> list[tuple[int, int, TileState]]:
        """Return all non-empty (world_x, world_y, TileState) entries for timer rebuild."""
        out: list[tuple[int, int, TileState]] = []
        for (cx, cy), chunk in sorted(self._chunks.items()):
            base_x = cx * CHUNK_SIZE
            base_y = cy * CHUNK_SIZE
            for (lx, ly), state in sorted(chunk.items()):
                out.append((base_x + lx, base_y + ly, state))
        return out

    def get_tile(self, x: int, y: int) -> TileState:
        chunk_coord, local_coord = world_to_chunk(x, y)
        chunk = self._chunks.get(chunk_coord)
        if chunk is None:
            return TileState(object_id=0)
        return chunk.get(local_coord, TileState(object_id=0))

    def set_tile(self, x: int, y: int, state: TileState) -> None:
        chunk_coord, local_coord = world_to_chunk(x, y)
        chunk = self._chunks.setdefault(chunk_coord, {})
        if (
            state.object_id == 0
            and not state.contained_ids
            and state.metadata_id == 0
            and state.floor_id == 0
        ):
            chunk.pop(local_coord, None)
        else:
            chunk[local_coord] = state
        self._dirty_coords.add(chunk_coord)

    def encode_chunk(self, coord: ChunkCoord) -> bytes:
        """Serialize one chunk to immutable MessagePack v4 bytes (including floor_id)."""
        chunk = self._chunks.get(coord, {})
        tiles = tuple(
            (
                lx,
                ly,
                st.object_id,
                st.contained_ids,
                st.metadata_id,
                st.decay_eta_ms,
                st.decay_time_stretch,
                st.contained_decay_etas_ms,
                st.floor_id,
            )
            for (lx, ly), st in sorted(chunk.items())
        )
        snap = ChunkSnapshot(
            schema_version=CHUNK_SNAPSHOT_VERSION,
            cx=coord[0],
            cy=coord[1],
            tiles=tiles,
        )
        return msgspec.msgpack.encode(snap)

    def restore_chunk_snapshot(self, coord: ChunkCoord, raw: bytes) -> None:
        """Restore a persisted chunk snapshot during cold startup or lazy load (v4/v3/v2/v1)."""
        try:
            snap = msgspec.msgpack.decode(raw, type=ChunkSnapshot)
            if snap.schema_version != CHUNK_SNAPSHOT_VERSION:
                raise ValueError(
                    f"ChunkSnapshot version mismatch at {coord}: {snap.schema_version}"
                )
            chunk: dict[LocalCoord, TileState] = {}
            for lx, ly, oid, contained, meta, eta_ms, stretch, c_etas, floor_id in snap.tiles:
                chunk[(lx, ly)] = TileState(
                    object_id=oid,
                    contained_ids=contained,
                    metadata_id=meta,
                    decay_eta_ms=eta_ms,
                    decay_time_stretch=stretch,
                    contained_decay_etas_ms=c_etas,
                    floor_id=floor_id,
                )
            self._chunks[(snap.cx, snap.cy)] = chunk
            return
        except msgspec.ValidationError:
            pass

        try:
            v3 = msgspec.msgpack.decode(raw, type=_LegacyChunkSnapshotV3)
            if v3.schema_version != 3:
                raise ValueError(f"ChunkSnapshot version mismatch at {coord}: {v3.schema_version}")
            chunk_v3: dict[LocalCoord, TileState] = {}
            for lx, ly, oid, contained, meta, eta_ms, stretch, c_etas in v3.tiles:
                chunk_v3[(lx, ly)] = TileState(
                    object_id=oid,
                    contained_ids=contained,
                    metadata_id=meta,
                    decay_eta_ms=eta_ms,
                    decay_time_stretch=stretch,
                    contained_decay_etas_ms=c_etas,
                )
            self._chunks[(v3.cx, v3.cy)] = chunk_v3
            return
        except msgspec.ValidationError:
            pass

        try:
            v2 = msgspec.msgpack.decode(raw, type=_LegacyChunkSnapshotV2)
            if v2.schema_version != 2:
                raise ValueError(f"ChunkSnapshot version mismatch at {coord}: {v2.schema_version}")
            chunk_v2: dict[LocalCoord, TileState] = {}
            for lx, ly, oid, contained, meta, eta_ms, stretch in v2.tiles:
                chunk_v2[(lx, ly)] = TileState(
                    object_id=oid,
                    contained_ids=contained,
                    metadata_id=meta,
                    decay_eta_ms=eta_ms,
                    decay_time_stretch=stretch,
                )
            self._chunks[(v2.cx, v2.cy)] = chunk_v2
            return
        except msgspec.ValidationError:
            v1 = msgspec.msgpack.decode(raw, type=_LegacyChunkSnapshotV1)
            if v1.schema_version != 1:
                raise ValueError(
                    f"ChunkSnapshot version mismatch at {coord}: {v1.schema_version}"
                ) from None
            chunk_v1: dict[LocalCoord, TileState] = {}
            for lx, ly, oid, contained, meta in v1.tiles:
                chunk_v1[(lx, ly)] = TileState(
                    object_id=oid,
                    contained_ids=contained,
                    metadata_id=meta,
                )
            self._chunks[(v1.cx, v1.cy)] = chunk_v1

    def pop_dirty_snapshots(self) -> list[tuple[ChunkCoord, bytes]]:
        """Serialize and clear all dirty chunk coords for PersistenceWorker handoff."""
        if not self._dirty_coords:
            return []
        coords = sorted(self._dirty_coords)
        self._dirty_coords.clear()
        return [(coord, self.encode_chunk(coord)) for coord in coords]

    def build_chunk_delta_batch(
        self, coord: ChunkCoord, biome_quads: tuple[int, ...] | None = None
    ) -> ChunkDeltaBatch:
        """Build full snapshot ChunkDeltaBatch for AOI subscription/sync."""
        cx, cy = coord
        base_x = cx * CHUNK_SIZE
        base_y = cy * CHUNK_SIZE
        chunk = self._chunks.get(coord, {})
        tiles = tuple(
            TileDelta(
                x=base_x + lx,
                y=base_y + ly,
                object_id=st.object_id,
                contained_ids=st.contained_ids,
                metadata_id=st.metadata_id,
                floor_id=st.floor_id,
            )
            for (lx, ly), st in sorted(chunk.items())
        )
        quads = biome_quads if biome_quads is not None else self._biome_quads.get(coord, ())
        return ChunkDeltaBatch(chunk_x=cx, chunk_y=cy, tiles=tiles, biome_quads=quads)

    @staticmethod
    def iter_aoi_coords(world_x: int, world_y: int, radius_chunks: int = 1) -> list[ChunkCoord]:
        (cx, cy), _ = world_to_chunk(world_x, world_y)
        return [
            (cx + dx, cy + dy)
            for dy in range(-radius_chunks, radius_chunks + 1)
            for dx in range(-radius_chunks, radius_chunks + 1)
        ]
