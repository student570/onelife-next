"""Phase 4A: headless Godot test for OneLife Tools EditorPlugin dock/audit + 3B-3.5 wrap-ups."""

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
    ClientDummyOverride,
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


def _png() -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 4, 4, 8, 6, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\xff\xff\xff\xff" * 4 for _ in range(4))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _layer(
    sprite_id: int, *, age_start: float = -1.0, age_end: float = -1.0, invis_holding: bool = False
) -> SpriteLayer:
    return SpriteLayer(
        sprite_id=sprite_id,
        x=0.0,
        y=0.0,
        rot=0.0,
        h_flip=False,
        r=1.0,
        g=1.0,
        b=1.0,
        age_start=age_start,
        age_end=age_end,
        parent=-1,
        invis_holding=invis_holding,
        invis_worn=0,
        behind_slots=False,
        use_vanish=False,
    )


def _obj(
    oid: int, name: str, layers: tuple[SpriteLayer, ...], clothing: str = "n"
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
        clothing_offset_x=0.0,
        clothing_offset_y=0.0,
        num_slots=0,
        slot_size=1.0,
        slots=(),
        num_uses=1,
        layers=layers,
        creation_sound="",
    )


def _catalog(*, bad: bool) -> ClientCatalogBundle:
    objs = {
        1004: _obj(
            1004,
            "AgedPerson",
            (
                _layer(10, age_start=0.0, age_end=10.0),
                _layer(77 if bad else 11, age_start=10.0, age_end=60.0),
            ),
        ),
        1006: _obj(1006, "OrbitBoneObj", (_layer(10), _layer(11))),
        1010: _obj(1010, "HeldShadow", (_layer(10, invis_holding=True), _layer(11))),
        301: _obj(301, "Hat", (_layer(10),), clothing="h"),
        302: _obj(302, "Tunic", (_layer(10),), clothing="t"),
    }
    overrides = {
        2001: ClientDummyOverride(
            id=2001,
            parent_id=301,
            dummy_kind="use",
            dummy_index=1,
            raw_description="DummyHat",
            base_name="DummyHat",
        )
    }
    pages = ("atlas_0.png",)
    sounds = {
        100: SoundAsset(
            sound_id=100, rel_path="audio/sounds/100.wav", format="wav", source_ext="wav"
        )
    }
    if bad:
        overrides[2002] = ClientDummyOverride(
            id=2002,
            parent_id=9999,
            dummy_kind="use",
            dummy_index=2,
            raw_description="Broken",
            base_name="Broken",
        )
        overrides[2003] = ClientDummyOverride(
            id=2003,
            parent_id=2004,
            dummy_kind="use",
            dummy_index=3,
            raw_description="CycleA",
            base_name="CycleA",
        )
        overrides[2004] = ClientDummyOverride(
            id=2004,
            parent_id=2003,
            dummy_kind="use",
            dummy_index=4,
            raw_description="CycleB",
            base_name="CycleB",
        )
        pages = ("atlas_0.png", "missing_page.png")
        sounds = {
            100: SoundAsset(
                sound_id=100, rel_path="audio/sounds/missing.wav", format="wav", source_ext="wav"
            )
        }
    return ClientCatalogBundle(
        schema_version=ASSET_SCHEMA_VERSION,
        data_version=441,
        source_commit="test4a",
        sprites={
            sid: SpriteMeta(
                id=sid,
                tag=f"s{sid}",
                multiplicative_blend=False,
                center_anchor_x=0,
                center_anchor_y=0,
            )
            for sid in (10, 11)
        },
        base_objects=objs,
        dummy_overrides=overrides,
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
        atlas_pages=pages,
        ground_textures={},
        sounds=sounds,
        i18n=I18nBundle(english_ui={}, chinese_ui={}, objects_chinese={1004: "老人"}),
    )


def _track() -> tuple[float, ...]:
    vals = [0.0] * len(ANIM_TRACK_FIELD_ORDER)
    vals[ANIM_TRACK_FIELD_ORDER.index("fade_max")] = 1.0
    vals[ANIM_TRACK_FIELD_ORDER.index("rot_per_sec")] = 1.0
    return tuple(vals)


def test_godot_phase4a_editor_plugin(tmp_path: Path) -> None:
    assets = tmp_path / "assets"
    (assets / "audio" / "sounds").mkdir(parents=True)
    (assets / "atlas_0.png").write_bytes(_png())
    (assets / "audio" / "sounds" / "100.wav").write_bytes(b"RIFF")
    good = assets / "client_catalog.msgpack"
    bad = assets / "bad_catalog.msgpack"
    good.write_bytes(msgspec.msgpack.encode(_catalog(bad=False)))
    bad.write_bytes(msgspec.msgpack.encode(_catalog(bad=True)))
    anims = ClientAnimationsBundle(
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
                sprite_tracks=(_track(), _track()),
                slot_tracks=(),
            ),
        ),
    )
    anim_path = assets / "client_animations.msgpack"
    anim_path.write_bytes(msgspec.msgpack.encode(anims))

    proc = subprocess.run(
        [
            _find_godot(),
            "--headless",
            "--path",
            str(CLIENT_DIR),
            "--script",
            "res://tests/test_phase4a_editor_plugin.gd",
            "--",
            "--catalog",
            str(good),
            "--bad-catalog",
            str(bad),
            "--animations",
            str(anim_path),
            "--assets-root",
            str(assets),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"Phase 4A test failed:\n{proc.stdout}\n{proc.stderr}"
    assert "PHASE4A_PLUGIN_OK" in proc.stdout
    assert "SCRIPT ERROR" not in proc.stderr


def test_onelife_tools_tool_closure() -> None:
    """Every script in addons/onelife_tools and its transitive dependencies must have @tool."""
    required_closure = [
        CLIENT_DIR / "addons/onelife_tools/plugin.gd",
        CLIENT_DIR / "addons/onelife_tools/inspector_dock.gd",
        CLIENT_DIR / "addons/onelife_tools/asset_audit.gd",
        CLIENT_DIR / "scripts/assets/asset_bundle_loader.gd",
        CLIENT_DIR / "scripts/assets/animation_bundle_loader.gd",
        CLIENT_DIR / "scripts/world/layered_object_view.gd",
        CLIENT_DIR / "scripts/world/layered_animator.gd",
        CLIENT_DIR / "scripts/protocol/msgpack.gd",
        CLIENT_DIR / "scripts/protocol/generated_protocol.gd",
    ]
    for path in required_closure:
        assert path.is_file(), f"Missing plugin closure file: {path}"
        head = path.read_text(encoding="utf-8").splitlines()[:5]
        assert any(line.strip() == "@tool" for line in head), (
            f"Script in EditorPlugin closure missing @tool: {path}"
        )


def test_godot_editor_mode_plugin_load() -> None:
    """Verify Godot editor mode loads plugin scripts without PlaceHolderScriptInstance errors."""
    proc = subprocess.run(
        [
            _find_godot(),
            "--headless",
            "--editor",
            "--quit",
            "--path",
            str(CLIENT_DIR),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"Godot --editor --quit failed:\n{proc.stdout}\n{proc.stderr}"
    combined = proc.stdout + "\n" + proc.stderr
    for bad_token in ("SCRIPT ERROR", "Parse Error", "PlaceHolderScriptInstance"):
        assert bad_token not in combined, f"Editor mode error ({bad_token}):\n{combined}"
