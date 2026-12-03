"""Unit & pipeline tests covering asset-compiler sprite, bundle, i18n, and parser fixes."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from onelife_asset_compiler.cli import compile_assets
from onelife_asset_compiler.packers.atlas_packer import pack_texture_atlases
from onelife_asset_compiler.packers.audio_transcoder import transcode_audio_assets
from onelife_asset_compiler.parsers.objects_parser import parse_object_txt
from onelife_asset_compiler.parsers.sprites_parser import load_all_sprites
from onelife_asset_compiler.validators.integrity_validator import (
    load_quirks_allowlist,
    validate_assets,
)
from onelife_schema import (
    I18nBundle,
    decode_client_catalog,
    decode_server_world,
    resolve_client_object,
)
from PIL import Image


def _sample_object_txt(
    oid: int,
    desc: str,
    *,
    sprite_id: int = 1,
    side_access: int = 0,
    map_chance: float = 0.25,
    num_uses: int = 1,
) -> str:
    return (
        "\n".join(
            [
                f"id={oid}",
                desc,
                "containable=1",
                "containSize=1,vertSlotRot=0",
                "permanent=0,minPickupAge=3",
                "noFlip=0",
                f"sideAccess={side_access}",
                "heldInHand=1",
                "blocksWalking=0,leftBlockingRadius=0,rightBlockingRadius=0,drawBehindPlayer=0",
                f"mapChance={map_chance:.6f}#biomes_0",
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
                f"numUses={num_uses},1.000000",
                "useVanishIndex=",
                "useAppearIndex=",
                "pixHeight=32",
            ]
        )
        + "\n"
    )


def test_fix1_and_fix7_mult_blend_tga_fallback_sanitization_and_hd_scale(tmp_path: Path) -> None:
    """Fix 1 & 7: TGA fallback for multiplicativeBlend=1, alpha==0 sanitization, and hd_scale."""
    data_dir = tmp_path / "data"
    out_dir = tmp_path / "out"
    (data_dir / "sprites").mkdir(parents=True)
    (data_dir / "sprites_hd").mkdir(parents=True)

    # Sprite 1: multiplicativeBlend=1, TGA only (no sprites_hd), has non-white transparent pixel
    (data_dir / "sprites" / "1.txt").write_text("Shadow 1 0 0\n", encoding="utf-8")
    tga1 = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    tga1.putpixel((1, 1), (10, 20, 30, 128))
    tga1.save(data_dir / "sprites" / "1.tga")

    # Sprite 2: normal sprite with 2x HD PNG vs TGA
    (data_dir / "sprites" / "2.txt").write_text("Body 0 2 3\n", encoding="utf-8")
    Image.new("RGBA", (4, 4), (100, 110, 120, 255)).save(data_dir / "sprites" / "2.tga")
    Image.new("RGBA", (8, 8), (100, 110, 120, 255)).save(data_dir / "sprites_hd" / "2.png")

    sprites, errs = load_all_sprites(data_dir)
    assert not errs
    assert sprites[1].has_hd_png is False
    assert sprites[1].hd_scale == pytest.approx(1.0)
    assert sprites[2].has_hd_png is True
    assert sprites[2].hd_scale == pytest.approx(2.0)

    # Validator must NOT emit fatal error for multiplicativeBlend=1 when TGA exists
    report = validate_assets(
        data_dir=data_dir,
        sprites=sprites,
        authored_objects={},
        expanded_objects={},
        categories={},
        expanded_transitions=(),
        animations=[],
        sound_ids_present=set(),
        i18n=I18nBundle({}, {}, {}),
        allowlist=load_quirks_allowlist(None),
    )
    assert not report.fatal_errors

    # Atlas packer sanitizes alpha==0 pixels of multiplicativeBlend TGA to (255, 255, 255, 0)
    entries, pages, _ = pack_texture_atlases(data_dir, sprites, out_dir)
    assert len(pages) == 1
    assert entries[1].source_kind == "sprites_tga"
    assert entries[1].scale == pytest.approx(1.0)
    assert entries[2].source_kind == "sprites_hd"
    assert entries[2].scale == pytest.approx(2.0)

    with Image.open(out_dir / pages[0]) as atlas_im:
        e1 = entries[1]
        assert atlas_im.getpixel((e1.x, e1.y)) == (255, 255, 255, 0)
        assert atlas_im.getpixel((e1.x + 1, e1.y + 1)) == (10, 20, 30, 128)


def test_fix2_fix8_fix9_fix12_bundle_pipeline(tmp_path: Path) -> None:
    """Fix 2/8/9/12: dummy zh names, music manifest, side_access, variableDummy map_chance."""
    data_dir = tmp_path / "OneLifeData7"
    lang_dir = tmp_path / "lang"
    out_dir = tmp_path / "compiled"
    for sub in (
        "sprites",
        "objects",
        "categories",
        "transitions",
        "animations",
        "sounds",
        "ground",
        "music",
    ):
        (data_dir / sub).mkdir(parents=True)
    lang_dir.mkdir(parents=True)

    (data_dir / "dataVersionNumber.txt").write_text("441\n", encoding="utf-8")
    (data_dir / "sprites" / "1.txt").write_text("Spr 0 0 0\n", encoding="utf-8")
    Image.new("RGBA", (4, 4), (255, 255, 255, 255)).save(data_dir / "sprites" / "1.tga")

    # Music OGG files
    (data_dir / "music" / "music_01.ogg").write_bytes(b"OggS-fake-1")
    (data_dir / "music" / "music_02.ogg").write_bytes(b"OggS-fake-2")

    # Objects:
    # 1: multi-use tool with sideAccess=1
    # 2: visible variableDummy (Key $3) with mapChance=0.5
    # 3: hidden variableDummy (Door# vert $2) with mapChance=0.5
    (data_dir / "objects" / "1.txt").write_text(
        _sample_object_txt(1, "Steel Pick", sprite_id=1, side_access=1, num_uses=3),
        encoding="utf-8",
    )
    (data_dir / "objects" / "2.txt").write_text(
        _sample_object_txt(2, "Key $3", sprite_id=1, map_chance=0.5),
        encoding="utf-8",
    )
    (data_dir / "objects" / "3.txt").write_text(
        _sample_object_txt(3, "Door# vert $2", sprite_id=1, map_chance=0.5),
        encoding="utf-8",
    )

    (lang_dir / "English.txt").write_text('ok "OK"\n', encoding="utf-8")
    (lang_dir / "Chinese.txt").write_text('ok "好"\n', encoding="utf-8")
    (lang_dir / "objects_Chinese.txt").write_text(
        "1\t钢镐\n2\t钥匙\n3\t木门\n",
        encoding="utf-8",
    )

    # Also test transcode_audio_assets directly
    _, _, music_map = transcode_audio_assets(
        data_dir, tmp_path / "audio_only", skip_transcode=False
    )
    assert music_map == {
        "music_01": "audio/music/music_01.ogg",
        "music_02": "audio/music/music_02.ogg",
    }
    assert (tmp_path / "audio_only" / "audio" / "music" / "music_01.ogg").is_file()

    rc = compile_assets(
        data_dir=data_dir,
        lang_dir=lang_dir,
        ui_dir=None,
        out_dir=out_dir,
        allowlist_path=None,
        strict=False,
        skip_media=False,
    )
    assert rc == 0

    sw = decode_server_world((out_dir / "server_world.msgpack").read_bytes())
    assert sw.objects[1].side_access is True
    assert sw.objects[2].side_access is False

    cc = decode_client_catalog((out_dir / "client_catalog.msgpack").read_bytes())
    # Fix 8: music manifest
    assert cc.music == {
        "music_01": "audio/music/music_01.ogg",
        "music_02": "audio/music/music_02.ogg",
    }

    # Fix 2: dummy Chinese name inheritance (client_catalog & sqlite)
    use_dummies = sw.objects[1].use_dummy_ids
    assert len(use_dummies) == 2
    for did in use_dummies:
        assert cc.i18n.objects_chinese[did] == "钢镐"

    key_vars = sw.objects[2].variable_dummy_ids
    assert len(key_vars) == 3
    assert cc.i18n.objects_chinese[key_vars[0]] == "钥匙 - A"
    assert cc.i18n.objects_chinese[key_vars[2]] == "钥匙 - C"

    door_vars = sw.objects[3].variable_dummy_ids
    assert len(door_vars) == 2
    assert cc.i18n.objects_chinese[door_vars[0]] == "木门"

    conn = sqlite3.connect(out_dir / "world_data.sqlite")
    try:
        rows = dict(conn.execute("SELECT id, zh_name FROM objects").fetchall())
    finally:
        conn.close()
    assert rows[use_dummies[0]] == "钢镐"
    assert rows[key_vars[0]] == "钥匙 - A"
    assert rows[door_vars[0]] == "木门"

    # Fix 12: variableDummy map_chance_override == 0.0
    for vid in key_vars + door_vars:
        assert cc.dummy_overrides[vid].map_chance_override == 0.0
        resolved = resolve_client_object(vid, cc.base_objects, cc.dummy_overrides)
        assert resolved.map_chance == 0.0


def test_fix10_var_serial_number_prefix_parsing() -> None:
    """Fix 10: +varSerialNumber1 sets use_var_serial_numbers=True."""
    obj = parse_object_txt(
        _sample_object_txt(
            4673, "Unfueled Red Sports Car $30# +varNumeral +varSerialNumber1 justBuilt"
        )
    )
    assert obj.tags.var_is_numeral is True
    assert obj.tags.use_var_serial_numbers is True
