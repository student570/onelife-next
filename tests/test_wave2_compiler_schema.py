"""Wave 2 regression tests: release_verify, asset compiler & schema consistency."""

from __future__ import annotations

import importlib.util
import struct
import sys
import zlib
from pathlib import Path
from types import ModuleType
from typing import Any

import msgspec
import pytest
from onelife_asset_compiler.packers.bundle_writer import enrich_dummy_chinese_names
from onelife_asset_compiler.validators.integrity_validator import QuirksAllowlist, validate_assets
from onelife_schema import (
    ANIM_TRACK_FIELD_ORDER,
    ANIM_TRACK_SCHEMA_VERSION,
    CLIENT_ANIMATIONS_SCHEMA_VERSION,
    CLIENT_CATALOG_SCHEMA_VERSION,
    AtlasEntry,
    BundleCorruptError,
    ClientAnimationsBundle,
    ClientBaseObjectDef,
    ClientCatalogBundle,
    I18nBundle,
    ObjectDef,
    ObjectTags,
    SoundAsset,
    SpriteLayer,
    SpriteMeta,
    TransitionRule,
    decode_client_catalog,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_script(name: str) -> ModuleType:
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _minimal_png() -> bytes:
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


def _make_base_object(
    oid: int,
    *,
    blocks_walking: bool = False,
    tags_blocks_walking: bool | None = None,
    side_access: bool = False,
    tags_side_access: bool | None = None,
) -> ClientBaseObjectDef:
    tbw = blocks_walking if tags_blocks_walking is None else tags_blocks_walking
    tsa = side_access if tags_side_access is None else tags_side_access
    return ClientBaseObjectDef(
        id=oid,
        tags=ObjectTags(
            raw_description="Rock",
            base_name="Rock",
            blocks_walking=tbw,
            side_access=tsa,
        ),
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
        layers=(
            SpriteLayer(
                10,
                0.0,
                0.0,
                0.0,
                False,
                1.0,
                1.0,
                1.0,
                -1.0,
                -1.0,
                -1,
                invis_holding=False,
                invis_worn=0,
                behind_slots=False,
                use_vanish=False,
            ),
        ),
        blocks_walking=blocks_walking,
        side_access=side_access,
    )


def _make_object_def(
    oid: int,
    base_name: str,
    *,
    is_variable_dummy: bool = False,
    variable_dummy_parent: int = 0,
    is_variable_hidden: bool = False,
) -> ObjectDef:
    return ObjectDef(
        id=oid,
        tags=ObjectTags(
            raw_description=base_name,
            base_name=base_name,
            is_variable_hidden=is_variable_hidden,
        ),
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=0,
        speed_mult=1.0,
        held_offset_x=0.0,
        held_offset_y=0.0,
        clothing="n",
        clothing_offset_x=0.0,
        clothing_offset_y=0.0,
        deadly_distance=0,
        use_distance=1,
        creation_sound="",
        using_sound="",
        eating_sound="",
        decay_sound="",
        creation_sound_initial_only=False,
        creation_sound_force=False,
        num_slots=0,
        slot_size=1.0,
        slots=(),
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        layers=(
            SpriteLayer(
                1,
                0.0,
                0.0,
                0.0,
                False,
                1.0,
                1.0,
                1.0,
                -1.0,
                -1.0,
                -1,
                invis_holding=False,
                invis_worn=0,
                behind_slots=False,
            ),
        ),
        is_variable_dummy=is_variable_dummy,
        variable_dummy_parent=variable_dummy_parent,
    )


# ---------------------------------------------------------------------------
# P1-6: release_verify music, font/config REQUIRED_INCLUDES, and i18n CJK checks
# ---------------------------------------------------------------------------
def test_p1_6_release_verify_music_includes_and_i18n_cjk(tmp_path: Path) -> None:
    rv: Any = _load_script("release_verify")

    # Font & config patterns are enforced in REQUIRED_INCLUDES
    for pat in (
        "*.ttc",
        "*.ttf",
        "*.otf",
        "assets/client_endpoint.txt",
        "assets/client_config.json",
    ):
        assert pat in rv.REQUIRED_INCLUDES

    # Repo export_presets.cfg must still pass
    assert (
        rv.validate_export_presets(
            REPO_ROOT / "client" / "export_presets.cfg",
            REPO_ROOT / "client" / "project.godot",
        )
        == []
    )

    # Synthetic assets with missing music file -> FileNotFoundError
    assets_dir = tmp_path / "assets"
    (assets_dir / "atlases").mkdir(parents=True)
    (assets_dir / "atlases" / "a0.png").write_bytes(_minimal_png())
    (assets_dir / "audio" / "sounds").mkdir(parents=True)
    (assets_dir / "audio" / "sounds" / "1.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt ")
    (assets_dir / "audio" / "music").mkdir(parents=True)

    def _write_catalog(*, music: dict[str, str], objects_chinese: dict[int, str]) -> None:
        cat = ClientCatalogBundle(
            schema_version=CLIENT_CATALOG_SCHEMA_VERSION,
            data_version=441,
            source_commit="w2",
            sprites={10: SpriteMeta(10, "s10", False, 0, 0)},
            base_objects={10: _make_base_object(10)},
            dummy_overrides={},
            atlas_entries={10: AtlasEntry(10, 0, 0, 0, 4, 4, 0.0, 0.0, 1.0, 1.0, "png")},
            atlas_pages=("atlases/a0.png",),
            ground_textures={},
            sounds={1: SoundAsset(1, "audio/sounds/1.wav", "wav", "wav")},
            i18n=I18nBundle(english_ui={}, chinese_ui={}, objects_chinese=objects_chinese),
            music=music,
        )
        anim = ClientAnimationsBundle(
            schema_version=CLIENT_ANIMATIONS_SCHEMA_VERSION,
            data_version=441,
            track_schema_version=ANIM_TRACK_SCHEMA_VERSION,
            track_field_order=ANIM_TRACK_FIELD_ORDER,
            animations=(),
        )
        (assets_dir / "client_catalog.msgpack").write_bytes(msgspec.msgpack.encode(cat))
        (assets_dir / "client_animations.msgpack").write_bytes(msgspec.msgpack.encode(anim))

    _write_catalog(music={"theme": "audio/music/theme.ogg"}, objects_chinese={10: "石头"})
    with pytest.raises(FileNotFoundError, match="Missing music file"):
        rv.validate_client_assets(assets_dir)

    # Create music file, then test CJK coverage failure when objects_chinese lacks CJK
    (assets_dir / "audio" / "music" / "theme.ogg").write_bytes(b"OggS")
    _write_catalog(music={"theme": "audio/music/theme.ogg"}, objects_chinese={10: "Rock"})
    with pytest.raises(ValueError, match="CJK coverage"):
        rv.validate_client_assets(assets_dir)

    # Valid CJK + valid music passes
    _write_catalog(music={"theme": "audio/music/theme.ogg"}, objects_chinese={10: "石头"})
    summary = rv.validate_client_assets(assets_dir)
    assert summary.music_count == 1

    # Also verify real dist/assets if compiled locally
    real_dist = REPO_ROOT / "dist" / "assets"
    if (real_dist / "client_catalog.msgpack").is_file():
        real_summary = rv.validate_client_assets(real_dist)
        assert real_summary.base_object_count > 0
        assert real_summary.music_count > 0


# ---------------------------------------------------------------------------
# P2-9: integrity_validator, bundle_writer suffix, and schema loader consistency
# ---------------------------------------------------------------------------
def test_p2_9_integrity_validator_checks_no_change_refs(tmp_path: Path) -> None:
    obj1 = _make_object_def(1, "Stone")
    obj2 = _make_object_def(2, "Stick")
    sprites = {1: SpriteMeta(1, "s1", False, 0, 0)}
    objects = {1: obj1, 2: obj2}
    bad_rule = TransitionRule(
        actor=1,
        target=2,
        new_actor=1,
        new_target=2,
        auto_decay_seconds=0,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
        move=0,
        desired_move_dist=0,
        new_actor_no_change=99999,
        new_target_no_change=88888,
    )
    report = validate_assets(
        data_dir=tmp_path,
        sprites=sprites,
        authored_objects=objects,
        expanded_objects=objects,
        categories={},
        expanded_transitions=(bad_rule,),
        animations=[],
        sound_ids_present=set(),
        i18n=I18nBundle({}, {}, {1: "石头", 2: "木棍"}),
        allowlist=QuirksAllowlist(frozenset(), frozenset()),
    )
    assert any("new_actor_no_change=99999" in e for e in report.fatal_errors)
    assert any("new_target_no_change=88888" in e for e in report.fatal_errors)


def test_p2_9_bundle_writer_suffix_extraction_edge_cases() -> None:
    objs = {
        # Parent without " - "
        10: _make_object_def(10, "Gravestone"),
        11: _make_object_def(
            11, "Gravestone - A", is_variable_dummy=True, variable_dummy_parent=10
        ),
        # Parent already contains " - " and child appends another " - "
        20: _make_object_def(20, "Sign - Wood"),
        21: _make_object_def(
            21, "Sign - Wood - 01", is_variable_dummy=True, variable_dummy_parent=20
        ),
        # Parent contains " - $10" placeholder replaced by " - A"
        30: _make_object_def(30, "Carving - $10"),
        31: _make_object_def(31, "Carving - A", is_variable_dummy=True, variable_dummy_parent=30),
        # Variable at prefix while trailing " - Box" is unchanged -> must NOT duplicate " - Box"
        40: _make_object_def(40, "$5 - Box"),
        41: _make_object_def(41, "A - Box", is_variable_dummy=True, variable_dummy_parent=40),
    }
    enriched = enrich_dummy_chinese_names(
        objs,
        {10: "墓碑", 20: "木牌", 30: "雕刻", 40: "盒子"},
    )
    assert enriched[11] == "墓碑 - A"
    assert enriched[21] == "木牌 - 01"
    assert enriched[31] == "雕刻 - A"
    assert enriched[41] == "盒子"


def test_p2_9_decode_client_catalog_enforces_base_object_consistency() -> None:
    bad_obj = _make_base_object(
        10,
        blocks_walking=True,
        tags_blocks_walking=False,
    )
    bad_bundle = ClientCatalogBundle(
        schema_version=CLIENT_CATALOG_SCHEMA_VERSION,
        data_version=441,
        source_commit="w2",
        sprites={10: SpriteMeta(10, "s10", False, 0, 0)},
        base_objects={10: bad_obj},
        dummy_overrides={},
        atlas_entries={10: AtlasEntry(10, 0, 0, 0, 4, 4, 0.0, 0.0, 1.0, 1.0, "png")},
        atlas_pages=("atlases/a0.png",),
        ground_textures={},
        sounds={},
        i18n=I18nBundle({}, {}, {10: "石头"}),
    )
    raw = msgspec.msgpack.encode(bad_bundle)
    with pytest.raises(BundleCorruptError, match="blocks_walking"):
        decode_client_catalog(raw)

    # Real compiled dist/assets/client_catalog.msgpack must pass consistency validation
    real_cat = REPO_ROOT / "dist" / "assets" / "client_catalog.msgpack"
    if real_cat.is_file():
        decoded = decode_client_catalog(real_cat.read_bytes())
        assert len(decoded.base_objects) > 0
