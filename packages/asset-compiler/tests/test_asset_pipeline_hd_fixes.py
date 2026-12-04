"""Regression tests for Segment 1: offline compiler input layer & HD atlas packing fixes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from onelife_asset_compiler.cli import compile_assets, main
from onelife_asset_compiler.packers.atlas_packer import (
    ATLAS_SIZE,
    MAX_ATLAS_SIZE,
    PADDING,
    pack_texture_atlases,
)
from onelife_asset_compiler.packers.audio_transcoder import transcode_audio_assets
from onelife_asset_compiler.parsers.sprites_parser import load_all_sprites
from onelife_asset_compiler.validators.integrity_validator import load_bundled_quirks_allowlist
from onelife_schema import decode_client_catalog
from PIL import Image


def _sample_object_txt(oid: int, desc: str, *, sprite_id: int) -> str:
    return (
        "\n".join(
            [
                f"id={oid}",
                desc,
                "containable=1",
                "containSize=1,vertSlotRot=0",
                "permanent=0,minPickupAge=3",
                "noFlip=0",
                "sideAccess=0",
                "heldInHand=1",
                "blocksWalking=0,leftBlockingRadius=0,rightBlockingRadius=0,drawBehindPlayer=0",
                "mapChance=0.000000#biomes_0",
                "heatValue=0",
                "rValue=0.000000",
                "person=0,noSpawn=0",
                "male=0",
                "deathMarker=0",
                "homeMarker=0",
                "floor=0",
                "floorHugging=0",
                "foodValue=0",
                "speedMult=1.000000",
                "heldOffset=0.000000,0.000000",
                "clothing=n",
                "clothingOffset=0.000000,0.000000",
                "deadlyDistance=0",
                "useDistance=1",
                "sounds=-1:0.0,-1:0.0,-1:0.0,-1:0.0",
                "creationSoundInitialOnly=0",
                "creationSoundForce=0",
                "numSlots=0",
                "slotSize=1.000000",
                "slotsLocked=0",
                "numSprites=1",
                f"spriteID={sprite_id}",
                "pos=0.000000,0.000000",
                "rot=0.000000",
                "hFlip=0",
                "color=1.000000,1.000000,1.000000",
                "ageRange=-1.000000,-1.000000",
                "parent=-1",
                "invisHolding=0,invisWorn=0,behindSlots=0",
                "spritesDrawnBehind=",
                "spritesAdditiveBlend=",
                "headIndex=-1",
                "bodyIndex=-1",
                "backFootIndex=-1",
                "frontFootIndex=-1",
                "numUses=1,1.000000",
                "useVanishIndex=",
                "useAppearIndex=",
                "pixHeight=32",
            ]
        )
        + "\n"
    )


def _make_base_dataset(
    base: Path,
    *,
    data_version: int = 437,
    sprite_specs: tuple[tuple[int, str, tuple[int, int]], ...] = (
        (10, "Rock 0 0 0", (16, 16)),
        (11, "Stick 0 0 0", (8, 8)),
    ),
) -> tuple[Path, Path]:
    data_dir = base / "OneLifeData7"
    lang_dir = base / "lang"
    for sub in (
        "sprites",
        "objects",
        "categories",
        "transitions",
        "animations",
        "sounds",
        "ground",
    ):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)
    lang_dir.mkdir(parents=True, exist_ok=True)

    (data_dir / "dataVersionNumber.txt").write_text(f"{data_version}\n", encoding="utf-8")

    zh_lines: list[str] = []
    for idx, (sid, meta_line, size) in enumerate(sprite_specs, start=1):
        (data_dir / "sprites" / f"{sid}.txt").write_text(f"{meta_line}\n", encoding="utf-8")
        Image.new("RGBA", size, (10 + idx, 20 + idx, 30 + idx, 255)).save(
            data_dir / "sprites" / f"{sid}.tga"
        )
        (data_dir / "objects" / f"{idx}.txt").write_text(
            _sample_object_txt(idx, f"Obj{idx}", sprite_id=sid),
            encoding="utf-8",
        )
        zh_lines.append(f"{idx}\t物体{idx}")

    (lang_dir / "English.txt").write_text('ok "OK"\n', encoding="utf-8")
    (lang_dir / "Chinese.txt").write_text('ok "好"\n', encoding="utf-8")
    (lang_dir / "objects_Chinese.txt").write_text("\n".join(zh_lines) + "\n", encoding="utf-8")
    return data_dir, lang_dir


def test_fix1_art_overlay_and_sprites_hd_dir_keep_data_dir_readonly(tmp_path: Path) -> None:
    """Fix 1: --art-overlay-dir and --sprites-hd-dir override sprites without writing data_dir."""
    data_dir, lang_dir = _make_base_dataset(tmp_path)
    # Existing data_dir/sprites_hd/10.png (red) should be overridden by overlay (green)
    (data_dir / "sprites_hd").mkdir()
    Image.new("RGBA", (32, 32), (255, 0, 0, 255)).save(data_dir / "sprites_hd" / "10.png")

    overlay_dir = tmp_path / "art_overlay"
    (overlay_dir / "sprites_hd").mkdir(parents=True)
    Image.new("RGBA", (32, 32), (0, 255, 0, 255)).save(overlay_dir / "sprites_hd" / "10.png")

    out_dir = tmp_path / "compiled"
    rc = main(
        [
            "--data-dir",
            str(data_dir),
            "--art-overlay-dir",
            str(overlay_dir),
            "--lang-dir",
            str(lang_dir),
            "--out",
            str(out_dir),
            "--strict",
        ]
    )
    assert rc == 0

    cc = decode_client_catalog((out_dir / "client_catalog.msgpack").read_bytes())
    assert cc.sprites[10].has_hd_png is True
    assert cc.sprites[10].hd_scale == pytest.approx(2.0)
    assert cc.sprites[11].has_hd_png is False
    assert cc.atlas_entries[10].source_kind == "sprites_hd"
    assert cc.atlas_entries[10].scale == pytest.approx(2.0)

    entry10 = cc.atlas_entries[10]
    with Image.open(out_dir / cc.atlas_pages[entry10.atlas_index]) as atlas_im:
        assert atlas_im.getpixel((entry10.x, entry10.y)) == (0, 255, 0, 255)

    # Also test --sprites-hd-dir alias directly containing <id>.png (blue overrides overlay green)
    hd_alias_dir = tmp_path / "custom_hd"
    hd_alias_dir.mkdir()
    Image.new("RGBA", (32, 32), (0, 0, 255, 255)).save(hd_alias_dir / "10.png")

    out_alias = tmp_path / "compiled_alias"
    rc_alias = main(
        [
            "--data-dir",
            str(data_dir),
            "--sprites-hd-dir",
            str(hd_alias_dir),
            "--lang-dir",
            str(lang_dir),
            "--out",
            str(out_alias),
            "--strict",
        ]
    )
    assert rc_alias == 0
    cc_alias = decode_client_catalog((out_alias / "client_catalog.msgpack").read_bytes())
    e_alias = cc_alias.atlas_entries[10]
    with Image.open(out_alias / cc_alias.atlas_pages[e_alias.atlas_index]) as atlas_im:
        assert atlas_im.getpixel((e_alias.x, e_alias.y)) == (0, 0, 255, 255)

    # Verify multiplicativeBlend=1 invariant is enforced on overlay HD PNG too
    (data_dir / "sprites" / "10.txt").write_text("Shadow 1 0 0\n", encoding="utf-8")
    Image.new("RGBA", (32, 32), (0, 0, 0, 0)).save(overlay_dir / "sprites_hd" / "10.png")
    rc_bad_mult = compile_assets(
        data_dir=data_dir,
        lang_dir=lang_dir,
        ui_dir=None,
        out_dir=tmp_path / "compiled_bad_mult",
        allowlist_path=None,
        strict=False,
        art_overlay_dir=overlay_dir,
    )
    assert rc_bad_mult == 2


def test_fix2_ground_png_overlay_and_missing_music_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Fix 2: ground/*.png overlay precedence + explicit stderr warning when music is missing."""
    data_dir, lang_dir = _make_base_dataset(tmp_path)
    # data_dir has ground_0.tga (red 16x16) and ground_1.tga (blue 16x16)
    Image.new("RGBA", (16, 16), (200, 10, 10, 255)).save(data_dir / "ground" / "ground_0.tga")
    Image.new("RGBA", (16, 16), (10, 10, 200, 255)).save(data_dir / "ground" / "ground_1.tga")

    overlay_dir = tmp_path / "overlay"
    (overlay_dir / "ground").mkdir(parents=True)
    # Overlay ground_0.png (HD 32x32 green RGBA) overrides data_dir/ground/ground_0.tga
    Image.new("RGBA", (32, 32), (10, 220, 20, 255)).save(overlay_dir / "ground" / "ground_0.png")

    out_dir = tmp_path / "compiled"
    rc = compile_assets(
        data_dir=data_dir,
        lang_dir=lang_dir,
        ui_dir=None,
        out_dir=out_dir,
        allowlist_path=None,
        strict=True,
        art_overlay_dir=overlay_dir,
    )
    assert rc == 0
    captured = capsys.readouterr()
    assert "[WARN]" in captured.err and "Music directory not found" in captured.err

    cc = decode_client_catalog((out_dir / "client_catalog.msgpack").read_bytes())
    assert cc.ground_textures == {"0": "ground/ground_0.png", "1": "ground/ground_1.png"}

    with Image.open(out_dir / "ground" / "ground_0.png") as g0:
        assert g0.size == (32, 32)
        assert g0.getpixel((0, 0)) == (10, 220, 20, 255)
    with Image.open(out_dir / "ground" / "ground_1.png") as g1:
        assert g1.size == (16, 16)
        assert g1.getpixel((0, 0)) == (10, 10, 200, 255)

    # Empty music/ directory also emits explicit warning without failing
    (data_dir / "music").mkdir()
    _, _, music_map = transcode_audio_assets(data_dir, tmp_path / "audio_empty")
    assert music_map == {}
    captured2 = capsys.readouterr()
    assert "[WARN]" in captured2.err and "0 music tracks" in captured2.err


def test_fix3_hd_scale_aspect_ratio_validation(tmp_path: Path) -> None:
    """Fix 3: reject non-proportional HD PNGs while allowing 1~2px or 1% rounding tolerance."""
    data_dir, lang_dir = _make_base_dataset(
        tmp_path,
        sprite_specs=(
            (10, "Uniform 0 0 0", (33, 17)),
            (11, "Stretched 0 0 0", (16, 16)),
        ),
    )
    overlay_dir = tmp_path / "overlay"
    (overlay_dir / "sprites_hd").mkdir(parents=True)
    # 33x17 -> 66x35 is 1px rounding off (allowed)
    Image.new("RGBA", (66, 35), (100, 100, 100, 255)).save(overlay_dir / "sprites_hd" / "10.png")
    # 16x16 -> 32x16 is 2x width / 1x height (stretched -> must fail)
    Image.new("RGBA", (32, 16), (100, 100, 100, 255)).save(overlay_dir / "sprites_hd" / "11.png")

    sprites, errs = load_all_sprites(data_dir, art_overlay_dir=overlay_dir)
    assert 10 in sprites
    assert 11 not in sprites
    assert any("11" in e and "not proportionally scaled" in e for e in errs)

    rc = compile_assets(
        data_dir=data_dir,
        lang_dir=lang_dir,
        ui_dir=None,
        out_dir=tmp_path / "out_fail",
        allowlist_path=None,
        strict=False,
        art_overlay_dir=overlay_dir,
    )
    assert rc == 1

    # Direct pack_texture_atlases call also rejects stretched HD sprite
    Image.new("RGBA", (32, 32), (100, 100, 100, 255)).save(overlay_dir / "sprites_hd" / "11.png")
    ok_sprites, ok_errs = load_all_sprites(data_dir, art_overlay_dir=overlay_dir)
    assert not ok_errs
    Image.new("RGBA", (32, 16), (100, 100, 100, 255)).save(overlay_dir / "sprites_hd" / "11.png")
    with pytest.raises(ValueError, match="not proportionally scaled"):
        pack_texture_atlases(
            data_dir, ok_sprites, tmp_path / "out_pack", art_overlay_dir=overlay_dir
        )


def test_fix4_atlas_padding_8_auto_4096_for_2x_tall_sprite_and_optimize_png(
    tmp_path: Path,
) -> None:
    """Fix 4: PADDING=8, auto-promote 512x2048 2x sprite to 4096 atlas, support --optimize-png."""
    assert PADDING == 8
    assert ATLAS_SIZE == 2048
    assert MAX_ATLAS_SIZE == 4096

    # Simulate 3387.tga (256x1024) with 2x HD PNG (512x2048)
    data_dir, lang_dir = _make_base_dataset(
        tmp_path,
        sprite_specs=((3387, "TallTree 0 0 0", (256, 1024)),),
    )
    overlay_dir = tmp_path / "overlay"
    (overlay_dir / "sprites_hd").mkdir(parents=True)
    Image.new("RGBA", (512, 2048), (40, 120, 40, 255)).save(overlay_dir / "sprites_hd" / "3387.png")

    out_dir = tmp_path / "compiled_4k"
    rc = main(
        [
            "--data-dir",
            str(data_dir),
            "--art-overlay-dir",
            str(overlay_dir),
            "--lang-dir",
            str(lang_dir),
            "--out",
            str(out_dir),
            "--optimize-png",
            "--strict",
        ]
    )
    assert rc == 0

    cc = decode_client_catalog((out_dir / "client_catalog.msgpack").read_bytes())
    assert len(cc.atlas_pages) == 1
    entry = cc.atlas_entries[3387]
    assert (entry.width, entry.height) == (512, 2048)
    assert (entry.x, entry.y) == (8, 8)
    assert entry.scale == pytest.approx(2.0)
    assert 0.0 <= entry.u0 < entry.u1 <= 1.0
    assert 0.0 <= entry.v0 < entry.v1 <= 1.0

    with Image.open(out_dir / cc.atlas_pages[0]) as atlas_im:
        assert atlas_im.size == (4096, 4096)


def test_fix5_version_compat_and_incremental_redraw_manifest(tmp_path: Path) -> None:
    """Fix 5: bundled allowlist accepts v437 in --strict; partial redraw_manifest is non-fatal."""
    bundled = load_bundled_quirks_allowlist()
    assert bundled.data_version == 437
    assert 437 in bundled.compatible_data_versions
    assert len(bundled.animation_sprite_track_mismatches) == 255
    assert len(bundled.animation_slot_track_mismatches) == 10
    assert (1226, 0) in bundled.animation_sprite_track_mismatches
    assert (4655, 0) in bundled.animation_slot_track_mismatches

    data_dir, lang_dir = _make_base_dataset(tmp_path, data_version=437)
    # Simulate git repo with a different commit than v441
    (data_dir / ".git").mkdir()
    (data_dir / ".git" / "HEAD").write_text(f"{bundled.source_commit}\n", encoding="utf-8")

    # Partial redraw_manifest.csv covering only 1 of 2 sprites
    (data_dir / "art").mkdir()
    (data_dir / "art" / "redraw_manifest.csv").write_text("sprite_id\n10\n", encoding="utf-8")

    out_v437 = tmp_path / "out_v437"
    rc_v437 = main(
        [
            "--data-dir",
            str(data_dir),
            "--lang-dir",
            str(lang_dir),
            "--out",
            str(out_v437),
            "--strict",
            "--skip-media",
        ]
    )
    assert rc_v437 == 0
    rep = json.loads((out_v437 / "compile_report.json").read_text(encoding="utf-8"))
    assert rep["warnings"] == []
    assert rep["stats"]["redraw_manifest_entries"] == 1
    assert rep["stats"]["redraw_manifest_missing"] == 1

    # Opt-in --require-full-redraw-manifest still fails fatally on partial manifest
    rc_req_full = main(
        [
            "--data-dir",
            str(data_dir),
            "--lang-dir",
            str(lang_dir),
            "--out",
            str(tmp_path / "out_req_full"),
            "--require-full-redraw-manifest",
            "--skip-media",
        ]
    )
    assert rc_req_full == 2

    # Unrecognized version (e.g. 450) still warns under --strict unless --ignore-allowlist-metadata
    (data_dir / "dataVersionNumber.txt").write_text("450\n", encoding="utf-8")
    rc_450_strict = main(
        [
            "--data-dir",
            str(data_dir),
            "--lang-dir",
            str(lang_dir),
            "--out",
            str(tmp_path / "out_450_strict"),
            "--strict",
            "--skip-media",
        ]
    )
    assert rc_450_strict == 3

    rc_450_ignore = main(
        [
            "--data-dir",
            str(data_dir),
            "--lang-dir",
            str(lang_dir),
            "--out",
            str(tmp_path / "out_450_ignore"),
            "--ignore-allowlist-metadata",
            "--strict",
            "--skip-media",
        ]
    )
    assert rc_450_ignore == 0
