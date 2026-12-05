"""32x32 ChunkGrid spatial storage and immutable snapshot serialization (v5 + v1..v4 compat)."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable

import msgspec
from onelife_schema import ChunkDeltaBatch, TileDelta

from onelife_server.core.container_slot_meta import (
    get_contained_metadata_ids,
    purge_chunk_contained_metadata,
    set_contained_metadata_ids,
)

CHUNK_SIZE: int = 32
CHUNK_SNAPSHOT_VERSION: int = 5
ChunkCoord = tuple[int, int]
LocalCoord = tuple[int, int]


class ChunkCorruptError(ValueError):
    """Raised when a persisted chunk snapshot is malformed, corrupt, or has mismatched coords."""


class TileState(msgspec.Struct, frozen=True):
    """Immutable state of a single non-empty world tile."""

    object_id: int
    contained_ids: tuple[int, ...] = ()
    metadata_id: int = 0
    decay_eta_ms: int = 0
    decay_time_stretch: float = 1.0
    contained_decay_etas_ms: tuple[int, ...] = ()
    floor_id: int = 0
    contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()
    floor_decay_eta_ms: int = 0


class ChunkSnapshot(msgspec.Struct, frozen=True):
    """Immutable MessagePack v5 snapshot stored in SQLite WAL `chunks` table (v4-compatible)."""

    schema_version: int
    cx: int
    cy: int
    tiles: tuple[
        tuple[int, int, int, tuple[int, ...], int, int, float, tuple[int, ...], int],
        ...,
    ]
    tile_sub_contained: tuple[
        tuple[int, int, tuple[tuple[int, ...], ...], tuple[tuple[int, ...], ...]],
        ...,
    ] = ()
    tile_floor_decay_etas: tuple[tuple[int, int, int], ...] = ()
    tile_contained_metadata: tuple[tuple[int, int, tuple[int, ...]], ...] = ()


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


class _SnapshotVersionHeader(msgspec.Struct, frozen=True):
    schema_version: int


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
        self._biome_grids: dict[ChunkCoord, bytes] = {}
        self._chunk_last_access_ms: OrderedDict[ChunkCoord, int] = OrderedDict()

    def has_chunk(self, coord: ChunkCoord) -> bool:
        return coord in self._chunks

    def touch_chunk(self, coord: ChunkCoord, now_ms: int) -> None:
        if coord in self._chunks:
            self._chunk_last_access_ms[coord] = now_ms
            self._chunk_last_access_ms.move_to_end(coord)

    def loaded_chunk_coords(self) -> list[ChunkCoord]:
        return list(self._chunks.keys())

    def is_dirty(self, coord: ChunkCoord) -> bool:
        return coord in self._dirty_coords

    def mark_dirty(self, coord: ChunkCoord) -> None:
        """Mark a loaded chunk coordinate dirty (e.g., to retry after enqueue failure)."""
        if coord in self._chunks:
            self._dirty_coords.add(coord)

    def mark_many_dirty(self, coords: Iterable[ChunkCoord]) -> None:
        for coord in coords:
            if coord in self._chunks:
                self._dirty_coords.add(coord)

    def unload_chunk(self, coord: ChunkCoord) -> bytes | None:
        """Unload a chunk from memory; returns encoded snapshot if dirty, else None."""
        raw: bytes | None = None
        if coord in self._dirty_coords:
            raw = self.encode_chunk(coord)
            self._dirty_coords.discard(coord)
        self._chunks.pop(coord, None)
        self._biome_quads.pop(coord, None)
        self._biome_grids.pop(coord, None)
        self._chunk_last_access_ms.pop(coord, None)
        purge_chunk_contained_metadata(coord[0], coord[1], CHUNK_SIZE)
        return raw

    def chunk_last_access_ms(self, coord: ChunkCoord) -> int:
        return self._chunk_last_access_ms.get(coord, 0)

    def has_biome_quads(self, coord: ChunkCoord) -> bool:
        return coord in self._biome_quads

    def get_chunk_biome_quads(self, coord: ChunkCoord) -> tuple[int, ...]:
        return self._biome_quads.get(coord, ())

    def set_chunk_biome_quads(self, coord: ChunkCoord, quads: tuple[int, ...]) -> None:
        self._biome_quads[coord] = quads

    def has_biome_grid(self, coord: ChunkCoord) -> bool:
        return coord in self._biome_grids

    def get_chunk_biome_grid(self, coord: ChunkCoord) -> bytes:
        return self._biome_grids.get(coord, b"")

    def set_chunk_biome_grid(self, coord: ChunkCoord, biome_grid: bytes) -> None:
        self._biome_grids[coord] = biome_grid

    def get_cached_biome(self, x: int, y: int) -> int | None:
        """Return cached per-tile biome ID if the chunk's biome_grid is loaded, else None."""
        cc, (lx, ly) = world_to_chunk(x, y)
        bg = self._biome_grids.get(cc)
        if bg and len(bg) == CHUNK_SIZE * CHUNK_SIZE:
            return bg[ly * CHUNK_SIZE + lx]
        return None

    def ensure_chunk(self, coord: ChunkCoord, *, mark_dirty: bool = True) -> None:
        if coord not in self._chunks:
            self._chunks[coord] = {}
            if mark_dirty:
                self._dirty_coords.add(coord)

    def iter_chunk_tiles(self, coord: ChunkCoord) -> list[tuple[int, int, TileState]]:
        """Return all non-empty `(world_x, world_y, TileState)` entries within `coord`."""
        chunk = self._chunks.get(coord)
        if not chunk:
            return []
        base_x = coord[0] * CHUNK_SIZE
        base_y = coord[1] * CHUNK_SIZE
        return [(base_x + lx, base_y + ly, st) for (lx, ly), st in sorted(chunk.items())]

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

    def set_tile(self, x: int, y: int, state: TileState, *, mark_dirty: bool = True) -> None:
        chunk_coord, local_coord = world_to_chunk(x, y)
        is_empty = (
            state.object_id == 0
            and not state.contained_ids
            and state.metadata_id == 0
            and state.floor_id == 0
        )
        if is_empty and chunk_coord not in self._chunks:
            return
        chunk = self._chunks.setdefault(chunk_coord, {})
        if is_empty:
            if chunk.pop(local_coord, None) is None:
                return
        else:
            chunk[local_coord] = state
        if mark_dirty:
            self._dirty_coords.add(chunk_coord)

    def encode_chunk(self, coord: ChunkCoord) -> bytes:
        """Serialize one chunk to immutable MessagePack v5 bytes (including slot metadata)."""
        chunk = self._chunks.get(coord, {})
        sorted_items = sorted(chunk.items())
        base_x = coord[0] * CHUNK_SIZE
        base_y = coord[1] * CHUNK_SIZE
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
            for (lx, ly), st in sorted_items
        )
        tile_sub_contained = tuple(
            (lx, ly, st.contained_sub_ids, st.contained_sub_etas_ms)
            for (lx, ly), st in sorted_items
            if st.contained_sub_ids or st.contained_sub_etas_ms
        )
        tile_floor_decay_etas = tuple(
            (lx, ly, st.floor_decay_eta_ms)
            for (lx, ly), st in sorted_items
            if st.floor_id > 0 and st.floor_decay_eta_ms > 0
        )
        slot_meta_rows: list[tuple[int, int, tuple[int, ...]]] = []
        for (lx, ly), st in sorted_items:
            if st.object_id > 0 and st.contained_ids:
                metas = get_contained_metadata_ids(
                    ("ground", base_x + lx, base_y + ly),
                    st.object_id,
                    st.contained_ids,
                )
                if any(m > 0 for m in metas):
                    slot_meta_rows.append((lx, ly, metas))
        snap = ChunkSnapshot(
            schema_version=CHUNK_SNAPSHOT_VERSION,
            cx=coord[0],
            cy=coord[1],
            tiles=tiles,
            tile_sub_contained=tile_sub_contained,
            tile_floor_decay_etas=tile_floor_decay_etas,
            tile_contained_metadata=tuple(slot_meta_rows),
        )
        return msgspec.msgpack.encode(snap)

    @staticmethod
    def _valid_local(lx: int, ly: int) -> bool:
        return 0 <= lx < CHUNK_SIZE and 0 <= ly < CHUNK_SIZE

    def restore_chunk_snapshot(self, coord: ChunkCoord, raw: bytes) -> None:
        """Restore a persisted chunk snapshot during cold startup or lazy load (v5/v4/v3/v2/v1)."""
        try:
            version = msgspec.msgpack.decode(raw, type=_SnapshotVersionHeader).schema_version
        except (msgspec.ValidationError, msgspec.DecodeError) as exc:
            raise ChunkCorruptError(f"Corrupt chunk snapshot at {coord}") from exc

        if version in (CHUNK_SNAPSHOT_VERSION, 4):
            try:
                snap = msgspec.msgpack.decode(raw, type=ChunkSnapshot)
            except (msgspec.ValidationError, msgspec.DecodeError) as exc:
                raise ChunkCorruptError(f"Corrupt chunk snapshot at {coord}") from exc
            if (snap.cx, snap.cy) != coord:
                raise ChunkCorruptError(
                    f"ChunkSnapshot coord mismatch: expected {coord}, got {(snap.cx, snap.cy)}"
                )
            sub_map: dict[
                LocalCoord, tuple[tuple[tuple[int, ...], ...], tuple[tuple[int, ...], ...]]
            ] = {}
            for lx, ly, s_ids, s_etas in snap.tile_sub_contained:
                if self._valid_local(lx, ly):
                    sub_map[(lx, ly)] = (s_ids, s_etas)
            floor_eta_map: dict[LocalCoord, int] = {}
            for lx, ly, f_eta in snap.tile_floor_decay_etas:
                if self._valid_local(lx, ly) and f_eta > 0:
                    floor_eta_map[(lx, ly)] = f_eta
            chunk: dict[LocalCoord, TileState] = {}
            for lx, ly, oid, contained, meta, eta_ms, stretch, c_etas, floor_id in snap.tiles:
                if not self._valid_local(lx, ly):
                    continue
                s_ids, s_etas = sub_map.get((lx, ly), ((), ()))
                chunk[(lx, ly)] = TileState(
                    object_id=oid,
                    contained_ids=contained,
                    metadata_id=meta,
                    decay_eta_ms=eta_ms,
                    decay_time_stretch=stretch,
                    contained_decay_etas_ms=c_etas,
                    floor_id=floor_id,
                    contained_sub_ids=s_ids,
                    contained_sub_etas_ms=s_etas,
                    floor_decay_eta_ms=floor_eta_map.get((lx, ly), 0) if floor_id > 0 else 0,
                )
            self._chunks[coord] = chunk
            purge_chunk_contained_metadata(coord[0], coord[1], CHUNK_SIZE)
            base_x = coord[0] * CHUNK_SIZE
            base_y = coord[1] * CHUNK_SIZE
            for lx, ly, metas in snap.tile_contained_metadata:
                if not self._valid_local(lx, ly):
                    continue
                st = chunk.get((lx, ly))
                if st is not None and st.object_id > 0 and st.contained_ids:
                    set_contained_metadata_ids(
                        ("ground", base_x + lx, base_y + ly),
                        st.object_id,
                        st.contained_ids,
                        metas,
                    )
            return

        if version == 3:
            try:
                v3 = msgspec.msgpack.decode(raw, type=_LegacyChunkSnapshotV3)
            except (msgspec.ValidationError, msgspec.DecodeError) as exc:
                raise ChunkCorruptError(f"Corrupt chunk snapshot at {coord}") from exc
            if (v3.cx, v3.cy) != coord:
                raise ChunkCorruptError(
                    f"ChunkSnapshot coord mismatch: expected {coord}, got {(v3.cx, v3.cy)}"
                )
            chunk_v3: dict[LocalCoord, TileState] = {}
            for lx, ly, oid, contained, meta, eta_ms, stretch, c_etas in v3.tiles:
                if not self._valid_local(lx, ly):
                    continue
                chunk_v3[(lx, ly)] = TileState(
                    object_id=oid,
                    contained_ids=contained,
                    metadata_id=meta,
                    decay_eta_ms=eta_ms,
                    decay_time_stretch=stretch,
                    contained_decay_etas_ms=c_etas,
                )
            self._chunks[coord] = chunk_v3
            purge_chunk_contained_metadata(coord[0], coord[1], CHUNK_SIZE)
            return

        if version == 2:
            try:
                v2 = msgspec.msgpack.decode(raw, type=_LegacyChunkSnapshotV2)
            except (msgspec.ValidationError, msgspec.DecodeError) as exc:
                raise ChunkCorruptError(f"Corrupt chunk snapshot at {coord}") from exc
            if (v2.cx, v2.cy) != coord:
                raise ChunkCorruptError(
                    f"ChunkSnapshot coord mismatch: expected {coord}, got {(v2.cx, v2.cy)}"
                )
            chunk_v2: dict[LocalCoord, TileState] = {}
            for lx, ly, oid, contained, meta, eta_ms, stretch in v2.tiles:
                if not self._valid_local(lx, ly):
                    continue
                chunk_v2[(lx, ly)] = TileState(
                    object_id=oid,
                    contained_ids=contained,
                    metadata_id=meta,
                    decay_eta_ms=eta_ms,
                    decay_time_stretch=stretch,
                )
            self._chunks[coord] = chunk_v2
            purge_chunk_contained_metadata(coord[0], coord[1], CHUNK_SIZE)
            return

        if version == 1:
            try:
                v1 = msgspec.msgpack.decode(raw, type=_LegacyChunkSnapshotV1)
            except (msgspec.ValidationError, msgspec.DecodeError) as exc:
                raise ChunkCorruptError(f"Corrupt chunk snapshot at {coord}") from exc
            if (v1.cx, v1.cy) != coord:
                raise ChunkCorruptError(
                    f"ChunkSnapshot coord mismatch: expected {coord}, got {(v1.cx, v1.cy)}"
                )
            chunk_v1: dict[LocalCoord, TileState] = {}
            for lx, ly, oid, contained, meta in v1.tiles:
                if not self._valid_local(lx, ly):
                    continue
                chunk_v1[(lx, ly)] = TileState(
                    object_id=oid,
                    contained_ids=contained,
                    metadata_id=meta,
                )
            self._chunks[coord] = chunk_v1
            purge_chunk_contained_metadata(coord[0], coord[1], CHUNK_SIZE)
            return

        raise ChunkCorruptError(f"ChunkSnapshot version mismatch at {coord}: {version}")

    def peek_dirty_snapshots(self) -> list[tuple[ChunkCoord, bytes]]:
        """Serialize all dirty chunk coords without clearing dirty flags (for safe retry)."""
        if not self._dirty_coords:
            return []
        return [(coord, self.encode_chunk(coord)) for coord in sorted(self._dirty_coords)]

    def clear_dirty(self, coords: Iterable[ChunkCoord]) -> None:
        for coord in coords:
            self._dirty_coords.discard(coord)

    def pop_dirty_snapshots(self) -> list[tuple[ChunkCoord, bytes]]:
        """Serialize and clear all dirty chunk coords for PersistenceWorker handoff."""
        if not self._dirty_coords:
            return []
        coords = sorted(self._dirty_coords)
        self._dirty_coords.clear()
        return [(coord, self.encode_chunk(coord)) for coord in coords]

    def build_chunk_delta_batch(
        self,
        coord: ChunkCoord,
        biome_quads: tuple[int, ...] | None = None,
        biome_grid: bytes | None = None,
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
                contained_sub_ids=st.contained_sub_ids,
            )
            for (lx, ly), st in sorted(chunk.items())
        )
        quads = biome_quads if biome_quads is not None else self._biome_quads.get(coord, ())
        bgrid = biome_grid if biome_grid is not None else self._biome_grids.get(coord, b"")
        return ChunkDeltaBatch(
            chunk_x=cx,
            chunk_y=cy,
            tiles=tiles,
            biome_quads=quads,
            biome_grid=bgrid,
        )

    @staticmethod
    def iter_aoi_coords(world_x: int, world_y: int, radius_chunks: int = 1) -> list[ChunkCoord]:
        (cx, cy), _ = world_to_chunk(world_x, world_y)
        return [
            (cx + dx, cy + dy)
            for dy in range(-radius_chunks, radius_chunks + 1)
            for dx in range(-radius_chunks, radius_chunks + 1)
        ]
