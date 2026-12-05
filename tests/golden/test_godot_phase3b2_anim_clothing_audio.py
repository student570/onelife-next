"""Phase 3B-2.5 Godot 4 Headless Animation, Bone Orbit, 6-Slot Clothing & Audio Tests."""

from __future__ import annotations

import shutil
import struct
import subprocess
import zlib
from pathlib import Path

import msgspec
from onelife_schema import (
    ANIM_TRACK_FIELD_ORDER,
    ANIM_TRACK_SCHEMA_VERSION,
    ASSET_SCHEMA_VERSION,
    CLIENT_ANIMATIONS_SCHEMA_VERSION,
    AtlasEntry,
    ClientAnimationsBundle,
    ClientBaseObjectDef,
    ClientCatalogBundle,
    CompactAnimationDef,
    I18nBundle,
    ObjectTags,
    SoundAsset,
    SpriteLayer,
    SpriteMeta,
)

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


def _wav_bytes(audio_format: int = 1, bits_per_sample: int = 16, pcm: bytes | None = None) -> bytes:
    if pcm is None:
        pcm = b"\x00\x00" * 160 if bits_per_sample == 16 else b"\x80" * 160
    channels = 1
    sample_rate = 8000
    byte_rate = sample_rate * channels * (bits_per_sample // 8)
    block_align = channels * (bits_per_sample // 8)
    fmt = struct.pack(
        "<HHIIHH", audio_format, channels, sample_rate, byte_rate, block_align, bits_per_sample
    )
    riff_size = 4 + (8 + len(fmt)) + (8 + len(pcm))
    return (
        b"RIFF"
        + struct.pack("<I", riff_size)
        + b"WAVEfmt "
        + struct.pack("<I", len(fmt))
        + fmt
        + b"data"
        + struct.pack("<I", len(pcm))
        + pcm
    )


def _make_layer(
    sprite_id: int,
    *,
    x: float = 0.0,
    y: float = 0.0,
    parent: int = -1,
    skip_drawing: bool = False,
    age_start: float = -1.0,
    age_end: float = -1.0,
    invis_holding: bool = False,
    invis_worn: int = 0,
) -> SpriteLayer:
    return SpriteLayer(
        sprite_id=sprite_id,
        x=x,
        y=y,
        rot=0.0,
        h_flip=False,
        r=1.0,
        g=1.0,
        b=1.0,
        age_start=age_start,
        age_end=age_end,
        parent=parent,
        invis_holding=invis_holding,
        invis_worn=invis_worn,
        behind_slots=False,
        use_vanish=skip_drawing,
    )


def _make_base_obj(
    oid: int,
    name: str,
    layers: tuple[SpriteLayer, ...],
    *,
    clothing: str = "n",
    clothing_offset_x: float = 0.0,
    clothing_offset_y: float = 0.0,
    creation_sound: str = "",
) -> ClientBaseObjectDef:
    return ClientBaseObjectDef(
        id=oid,
        tags=ObjectTags(raw_description=name, base_name=name),
        map_chance=0.0,
        food_value=0,
        speed_mult=1.0,
        held_offset_x=0.0,
        held_offset_y=0.0,
        clothing=clothing,
        clothing_offset_x=clothing_offset_x,
        clothing_offset_y=clothing_offset_y,
        num_slots=0,
        slot_size=1.0,
        slots=(),
        num_uses=1,
        layers=layers,
        creation_sound=creation_sound,
    )


def _zero_track(**overrides: float) -> tuple[float, ...]:
    vals = [0.0] * len(ANIM_TRACK_FIELD_ORDER)
    vals[ANIM_TRACK_FIELD_ORDER.index("fade_max")] = 1.0
    for k, v in overrides.items():
        vals[ANIM_TRACK_FIELD_ORDER.index(k)] = v
    return tuple(vals)


def test_godot_phase3b2_anim_clothing_audio(tmp_path: Path) -> None:
    godot = _find_godot()
    assets_dir = tmp_path / "assets"
    sounds_dir = assets_dir / "audio" / "sounds"
    sounds_dir.mkdir(parents=True)
    (assets_dir / "atlas_0.png").write_bytes(_minimal_png_bytes())
    (sounds_dir / "100.wav").write_bytes(_wav_bytes(1, 16))
    (sounds_dir / "101.wav").write_bytes(_wav_bytes(3, 16))
    (sounds_dir / "102.wav").write_bytes(_wav_bytes(1, 24, b"\x00" * 240))
    (sounds_dir / "103.wav").write_bytes(_wav_bytes(1, 8, b"\x80" * 160))

    catalog = ClientCatalogBundle(
        schema_version=ASSET_SCHEMA_VERSION,
        data_version=441,
        source_commit="test3b25",
        sprites={
            10: SpriteMeta(
                id=10, tag="s10", multiplicative_blend=False, center_anchor_x=0, center_anchor_y=0
            ),
            11: SpriteMeta(
                id=11, tag="s11", multiplicative_blend=False, center_anchor_x=0, center_anchor_y=0
            ),
        },
        base_objects={
            1004: _make_base_obj(
                1004,
                "AgedPerson",
                (
                    _make_layer(10, age_start=0.0, age_end=10.0),
                    _make_layer(11, age_start=10.0, age_end=60.0),
                ),
            ),
            1006: _make_base_obj(
                1006,
                "OrbitBoneObj",
                (
                    _make_layer(10, x=0.0, y=0.0, parent=-1),
                    _make_layer(
                        99999, x=0.0, y=0.0, parent=0
                    ),  # missing texture = hidden middle bone
                    _make_layer(11, x=32.0, y=0.0, parent=1),
                ),
            ),
            1007: _make_base_obj(
                1007,
                "HeldWithShadow",
                (_make_layer(10, invis_holding=True), _make_layer(11, invis_holding=False)),
            ),
            301: _make_base_obj(
                301,
                "Hat",
                (_make_layer(10, invis_worn=1), _make_layer(11, invis_worn=2)),
                clothing="h",
                clothing_offset_x=10.0,
                clothing_offset_y=20.0,
            ),
            302: _make_base_obj(302, "Tunic", (_make_layer(10),), clothing="t"),
            303: _make_base_obj(303, "Bottom", (_make_layer(10),), clothing="b"),
            304: _make_base_obj(304, "ShoeA", (_make_layer(10),), clothing="s"),
            305: _make_base_obj(305, "ShoeB", (_make_layer(10),), clothing="s"),
            306: _make_base_obj(306, "Backpack", (_make_layer(10),), clothing="p"),
            307: _make_base_obj(307, "SoundTile", (_make_layer(10),), creation_sound="100:0.5"),
        },
        dummy_overrides={},
        atlas_entries={
            sid: AtlasEntry(
                sprite_id=sid,
                atlas_index=0,
                x=0,
                y=0,
                width=4,
                height=4,
                u0=0.0,
                v0=0.0,
                u1=1.0,
                v1=1.0,
                source_kind="png",
            )
            for sid in (10, 11)
        },
        atlas_pages=("atlas_0.png",),
        ground_textures={},
        sounds={
            100: SoundAsset(
                sound_id=100, rel_path="audio/sounds/100.wav", format="wav", source_ext="wav"
            ),
            101: SoundAsset(
                sound_id=101, rel_path="audio/sounds/101.wav", format="wav", source_ext="wav"
            ),
            102: SoundAsset(
                sound_id=102, rel_path="audio/sounds/102.wav", format="wav", source_ext="wav"
            ),
            103: SoundAsset(
                sound_id=103, rel_path="audio/sounds/103.wav", format="wav", source_ext="wav"
            ),
        },
        i18n=I18nBundle(english_ui={}, chinese_ui={}, objects_chinese={}),
    )
    cat_path = assets_dir / "client_catalog.msgpack"
    cat_path.write_bytes(msgspec.msgpack.encode(catalog))

    animations = ClientAnimationsBundle(
        schema_version=CLIENT_ANIMATIONS_SCHEMA_VERSION,
        data_version=441,
        track_schema_version=ANIM_TRACK_SCHEMA_VERSION,
        track_field_order=ANIM_TRACK_FIELD_ORDER,
        animations=(
            CompactAnimationDef(
                object_id=1006,
                anim_type=2,
                extra_index=-1,
                random_start_phase=False,
                force_zero_start=True,
                sounds=(),
                sprite_tracks=(
                    _zero_track(rot_center_x=16.0, rot_center_y=0.0, rot_per_sec=1.0),
                    _zero_track(),
                    _zero_track(),
                ),
                slot_tracks=(),
            ),
        ),
    )
    anim_path = assets_dir / "client_animations.msgpack"
    anim_path.write_bytes(msgspec.msgpack.encode(animations))

    cmd = [
        godot,
        "--headless",
        "--path",
        str(CLIENT_DIR),
        "--script",
        "res://tests/test_phase3b2_anim_clothing_audio.gd",
        "--",
        "--catalog",
        str(cat_path),
        "--animations",
        str(anim_path),
        "--assets-root",
        str(assets_dir),
    ]
    real_dir: Path | None = None
    for candidate in (REPO_ROOT / "dist" / "assets", REPO_ROOT / "dist" / "assets" / "v437"):
        if (candidate / "client_catalog.msgpack").is_file() and (
            candidate / "client_animations.msgpack"
        ).is_file():
            real_dir = candidate
            break
    if real_dir is not None:
        cmd.extend(["--real-root", str(real_dir)])

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=90 if real_dir is not None else 30,
    )
    assert proc.returncode == 0, f"Godot Phase 3B-2.5 test failed:\n{proc.stdout}\n{proc.stderr}"
    assert "PHASE3B2_ANIM_CLOTHING_AUDIO_OK" in proc.stdout
