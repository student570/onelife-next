"""Regression tests for R3-P1-1: empty & non-empty v1..v5 chunk snapshot restore and corruption."""

from __future__ import annotations

import msgspec
import pytest
from onelife_server.core.container_slot_meta import (
    clear_contained_metadata_store,
    get_contained_metadata_ids,
    set_contained_metadata_ids,
)
from onelife_server.world.chunk_grid import (
    CHUNK_SIZE,
    ChunkCorruptError,
    ChunkGrid,
    ChunkSnapshot,
    TileState,
    _LegacyChunkSnapshotV1,  # pyright: ignore[reportPrivateUsage]
    _LegacyChunkSnapshotV2,  # pyright: ignore[reportPrivateUsage]
    _LegacyChunkSnapshotV3,  # pyright: ignore[reportPrivateUsage]
)


def _encode_snapshot(version: int, cx: int, cy: int, *, empty: bool) -> bytes:
    if version == 1:
        tiles_v1 = () if empty else ((5, 5, 292, (100,), 11),)
        return msgspec.msgpack.encode(_LegacyChunkSnapshotV1(1, cx, cy, tiles_v1))
    if version == 2:
        tiles_v2 = () if empty else ((5, 5, 292, (100,), 11, 50_000, 1.0),)
        return msgspec.msgpack.encode(_LegacyChunkSnapshotV2(2, cx, cy, tiles_v2))
    if version == 3:
        tiles_v3 = () if empty else ((5, 5, 292, (100,), 11, 50_000, 1.0, (60_000,)),)
        return msgspec.msgpack.encode(_LegacyChunkSnapshotV3(3, cx, cy, tiles_v3))
    if version == 4:
        tiles_v4 = () if empty else ((5, 5, 292, (100,), 11, 50_000, 1.0, (60_000,), 884),)
        return msgspec.msgpack.encode(ChunkSnapshot(4, cx, cy, tiles_v4))
    tiles_v5 = () if empty else ((5, 5, 292, (100,), 11, 50_000, 1.0, (60_000,), 884),)
    slot_meta = () if empty else ((5, 5, (777,)),)
    return msgspec.msgpack.encode(
        ChunkSnapshot(5, cx, cy, tiles_v5, tile_contained_metadata=slot_meta)
    )


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5])
def test_r3_p1_1_empty_chunk_snapshot_v1_to_v5_restores_and_purges_stale_meta(version: int) -> None:
    """[R3-P1-1] Empty (tiles=()) v1/v2/v3/v4/v5 snapshots restore cleanly and purge stale meta."""
    clear_contained_metadata_store()
    coord = (-3, 2)
    wx = coord[0] * CHUNK_SIZE + 5
    wy = coord[1] * CHUNK_SIZE + 5
    grid = ChunkGrid()
    grid.set_tile(wx, wy, TileState(object_id=292, contained_ids=(100,)))
    set_contained_metadata_ids(("ground", wx, wy), 292, (100,), (999,))

    raw = _encode_snapshot(version, coord[0], coord[1], empty=True)
    grid.restore_chunk_snapshot(coord, raw)

    assert grid.has_chunk(coord)
    assert grid.iter_chunk_tiles(coord) == []
    assert get_contained_metadata_ids(("ground", wx, wy), 292, (100,)) == (0,)


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5])
def test_r3_p1_1_non_empty_chunk_snapshot_v1_to_v5_restores_correctly(version: int) -> None:
    """Non-empty v1..v5 snapshots restore expected fields and purge/replace slot metadata."""
    clear_contained_metadata_store()
    coord = (-1, -2)
    wx = coord[0] * CHUNK_SIZE + 5
    wy = coord[1] * CHUNK_SIZE + 5
    grid = ChunkGrid()
    set_contained_metadata_ids(("ground", wx, wy), 292, (100,), (999,))

    raw = _encode_snapshot(version, coord[0], coord[1], empty=False)
    grid.restore_chunk_snapshot(coord, raw)

    st = grid.get_tile(wx, wy)
    assert st.object_id == 292
    assert st.contained_ids == (100,)
    assert st.metadata_id == 11
    if version >= 2:
        assert st.decay_eta_ms == 50_000
    if version >= 3:
        assert st.contained_decay_etas_ms == (60_000,)
    if version >= 4:
        assert st.floor_id == 884
    expected_meta = (777,) if version == 5 else (0,)
    assert get_contained_metadata_ids(("ground", wx, wy), 292, (100,)) == expected_meta


def test_r3_p1_1_corrupt_truncated_or_unknown_version_preserves_existing_chunk_and_meta() -> None:
    """Malformed, truncated, mismatched, or unknown-version blobs raise without wiping state."""
    clear_contained_metadata_store()
    coord = (-4, 1)
    wx = coord[0] * CHUNK_SIZE + 5
    wy = coord[1] * CHUNK_SIZE + 5
    grid = ChunkGrid()
    grid.set_tile(wx, wy, TileState(object_id=292, contained_ids=(100,)))
    set_contained_metadata_ids(("ground", wx, wy), 292, (100,), (888,))

    valid_v5 = _encode_snapshot(5, coord[0], coord[1], empty=False)
    bad_blobs: list[tuple[str, bytes]] = [
        ("empty_bytes", b""),
        ("truncated_msgpack", valid_v5[:10]),
        ("random_garbage", b"\xff\xfe\xfd\xfc\x00\x01"),
        ("wrong_type_dict", msgspec.msgpack.encode({"bad": "data"})),
        ("unknown_version_0", msgspec.msgpack.encode(ChunkSnapshot(0, coord[0], coord[1], ()))),
        ("unknown_version_99", msgspec.msgpack.encode(ChunkSnapshot(99, coord[0], coord[1], ()))),
        ("wrong_coord_v5", msgspec.msgpack.encode(ChunkSnapshot(5, 99, 99, ()))),
        ("wrong_coord_v3_empty", _encode_snapshot(3, 99, 99, empty=True)),
        ("wrong_coord_v2_empty", _encode_snapshot(2, 99, 99, empty=True)),
        ("wrong_coord_v1_empty", _encode_snapshot(1, 99, 99, empty=True)),
    ]

    for label, blob in bad_blobs:
        with pytest.raises(ChunkCorruptError, match=r"Chunk|Corrupt"):
            grid.restore_chunk_snapshot(coord, blob)
        assert grid.get_tile(wx, wy).object_id == 292, f"{label} clobbered existing tile"
        assert get_contained_metadata_ids(("ground", wx, wy), 292, (100,)) == (888,), (
            f"{label} clobbered existing slot metadata"
        )
