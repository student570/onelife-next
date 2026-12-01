"""Phase 3B-1.5 Godot 4 Headless Multi-Layer, SpriteMeta, Age Filter & Biome Quads Tests."""

from __future__ import annotations

import shutil
import struct
import subprocess
import zlib
from pathlib import Path

import msgspec
from onelife_schema import (
    ASSET_SCHEMA_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    AtlasEntry,
    ClientBaseObjectDef,
    ClientCatalogBundle,
    ClientDummyOverride,
    I18nBundle,
    ObjectTags,
    ServerWorldBundle,
    SpriteLayer,
    SpriteMeta,
)
from onelife_server.world.biome_gen import generate_chunk_if_absent
from onelife_server.world.chunk_grid import ChunkGrid

REPO_ROOT = Path(__file__).resolve().parents[2]
CLIENT_DIR = REPO_ROOT / "client"


def _find_godot() -> str:
    found = shutil.which("godot") or shutil.which("godot4")
    if found:
        return found
    local_bin = Path.home() / ".local" / "bin" / "godot"
    assert local_bin.is_file(), "Godot 4 binary not found"
    return str(local_bin)


def _minimal_png_bytes() -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 4, 4, 8, 6, 0, 0, 0)
    raw_scanlines = b"".join(b"\x00" + b"\xff\xff\xff\xff" * 4 for _ in range(4))
    idat = zlib.compress(raw_scanlines)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _make_layer(
    sprite_id: int,
    *,
    x: float = 0.0,
    y: float = 0.0,
    rot: float = 0.0,
    h_flip: bool = False,
    r: float = 1.0,
    g: float = 1.0,
    b: float = 1.0,
    age_start: float = -1.0,
    age_end: float = -1.0,
    additive_blend: bool = False,
) -> SpriteLayer:
    return SpriteLayer(
        sprite_id=sprite_id,
        x=x,
        y=y,
        rot=rot,
        h_flip=h_flip,
        r=r,
        g=g,
        b=b,
        age_start=age_start,
        age_end=age_end,
        parent=-1,
        invis_holding=False,
        invis_worn=0,
        behind_slots=False,
        additive_blend=additive_blend,
    )


def _make_base_obj(oid: int, name: str, layers: tuple[SpriteLayer, ...]) -> ClientBaseObjectDef:
    return ClientBaseObjectDef(
        id=oid,
        tags=ObjectTags(raw_description=name, base_name=name),
        map_chance=0.0,
        food_value=0,
        speed_mult=1.0,
        held_offset_x=0.0,
        held_offset_y=0.0,
        clothing="n",
        clothing_offset_x=0.0,
        clothing_offset_y=0.0,
        num_slots=0,
        slot_size=1.0,
        slots=(),
        num_uses=1,
        layers=layers,
    )


def _make_atlas_entry(sid: int, w: int = 4, h: int = 4) -> AtlasEntry:
    return AtlasEntry(
        sprite_id=sid,
        atlas_index=0,
        x=0,
        y=0,
        width=w,
        height=h,
        u0=0.0,
        v0=0.0,
        u1=1.0,
        v1=1.0,
        source_kind="png",
    )


def test_godot_phase3b1_rendering(tmp_path: Path) -> None:
    godot = _find_godot()
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    png = _minimal_png_bytes()
    (assets_dir / "atlas_0.png").write_bytes(png)
    for bid in range(5):
        (assets_dir / f"ground_{bid}.png").write_bytes(png)

    catalog = ClientCatalogBundle(
        schema_version=ASSET_SCHEMA_VERSION,
        data_version=441,
        source_commit="test3b15",
        sprites={
            10: SpriteMeta(
                id=10,
                tag="shadow",
                multiplicative_blend=True,
                center_anchor_x=3,
                center_anchor_y=-4,
            ),
            11: SpriteMeta(
                id=11,
                tag="glow",
                multiplicative_blend=False,
                center_anchor_x=2,
                center_anchor_y=5,
            ),
            12: SpriteMeta(
                id=12,
                tag="plain",
                multiplicative_blend=False,
                center_anchor_x=0,
                center_anchor_y=0,
            ),
            13: SpriteMeta(
                id=13,
                tag="zero",
                multiplicative_blend=False,
                center_anchor_x=0,
                center_anchor_y=0,
            ),
        },
        base_objects={
            1001: _make_base_obj(
                1001,
                "MultiLayerObj",
                (
                    _make_layer(10, x=16.0, y=32.0, rot=0.25, h_flip=True, r=0.5, g=0.25, b=0.75),
                    _make_layer(11, x=-8.0, y=-16.0, additive_blend=True),
                    _make_layer(12),
                ),
            ),
            1002: _make_base_obj(1002, "TwelveLayerObj", tuple(_make_layer(12) for _ in range(12))),
            1003: _make_base_obj(1003, "CleanResetObj", (_make_layer(12),)),
            1004: _make_base_obj(
                1004,
                "AgedPerson",
                (
                    _make_layer(10, age_start=0.0, age_end=10.0),
                    _make_layer(11, age_start=10.0, age_end=60.0),
                ),
            ),
        },
        dummy_overrides={
            2001: ClientDummyOverride(
                id=2001,
                parent_id=1001,
                dummy_kind="use",
                dummy_index=1,
                raw_description="MultiLayerObj#use1",
                base_name="MultiLayerObj",
                hidden_layer_indices=(0,),
            ),
        },
        atlas_entries={
            10: _make_atlas_entry(10),
            11: _make_atlas_entry(11),
            12: _make_atlas_entry(12),
            13: _make_atlas_entry(13, w=0, h=0),
        },
        atlas_pages=("atlas_0.png",),
        ground_textures={str(bid): f"ground_{bid}.png" for bid in range(5)},
        sounds={},
        i18n=I18nBundle(english_ui={}, chinese_ui={}, objects_chinese={}),
    )
    cat_path = assets_dir / "client_catalog.msgpack"
    cat_path.write_bytes(msgspec.msgpack.encode(catalog))

    # Build a real server ChunkDeltaBatch with biome_quads via ChunkGrid + biome_gen
    world_bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="test3b15",
        objects={},
        categories={},
        transitions=(),
        ground_heat={0: 0.0, 1: 0.1, 2: 0.2, 3: 0.3, 4: 0.4},
    )
    grid = ChunkGrid()
    generate_chunk_if_absent(grid, (0, 0), world_bundle, world_seed=42)
    batch = grid.build_chunk_delta_batch((0, 0))
    assert len(batch.biome_quads) == 4
    batch_path = tmp_path / "chunk_batch.msgpack"
    batch_path.write_bytes(msgspec.msgpack.encode(batch))

    proc = subprocess.run(
        [
            godot,
            "--headless",
            "--path",
            str(CLIENT_DIR),
            "--script",
            "res://tests/test_phase3b1_rendering.gd",
            "--",
            "--catalog",
            str(cat_path),
            "--assets-root",
            str(assets_dir),
            "--chunk-batch",
            str(batch_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"Godot Phase 3B-1.5 test failed:\n{proc.stdout}\n{proc.stderr}"
    assert "PHASE3B1_RENDERING_OK" in proc.stdout
