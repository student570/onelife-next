"""Self-contained synthetic OneLifeData7 asset compiler pipeline tests (never skipped)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from onelife_asset_compiler.cli import compile_assets
from onelife_asset_compiler.expanders.object_expander import expand_objects
from onelife_asset_compiler.expanders.transition_expander import expand_transitions
from onelife_asset_compiler.parsers.categories_parser import load_all_categories
from onelife_asset_compiler.parsers.objects_parser import load_all_objects
from onelife_asset_compiler.parsers.sprites_parser import load_all_sprites
from onelife_asset_compiler.parsers.transitions_parser import load_all_transitions
from onelife_asset_compiler.validators.integrity_validator import (
    load_quirks_allowlist,
    validate_assets,
)
from onelife_schema import (
    CLIENT_ANIMATIONS_SCHEMA_VERSION,
    CLIENT_CATALOG_SCHEMA_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    decode_client_animations,
    decode_client_catalog,
    decode_server_world,
    resolve_client_object,
)
from onelife_schema.assets import I18nBundle

# Minimal valid 1x1 RGBA PNG
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="
)


def _object_txt(
    oid: int,
    desc: str,
    *,
    sprite_id: int,
    num_uses: int = 1,
    food_value: int = 0,
    is_person: bool = False,
) -> str:
    lines = [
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
        f"person={1 if is_person else 0},noSpawn=0",
        "male=0",
        "deathMarker=0",
        "homeMarker=0",
        "floor=0",
        "floorHugging=0",
        f"foodValue={food_value}",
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
        "numSprites=2",
        f"spriteID={sprite_id}",
        "pos=0.000000,0.000000",
        "rot=0.000000",
        "hFlip=0",
        "color=1.000000,1.000000,1.000000",
        "ageRange=-1.000000,-1.000000",
        "parent=-1",
        "invisHolding=0,invisWorn=0,behindSlots=0",
        f"spriteID={sprite_id}",
        "pos=2.000000,2.000000",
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
        "useVanishIndex=1" if num_uses > 1 else "useVanishIndex=",
        "useAppearIndex=",
        "pixHeight=64",
    ]
    return "\n".join(lines) + "\n"


def _build_synthetic_data_dir(base: Path) -> tuple[Path, Path]:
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

    (data_dir / "dataVersionNumber.txt").write_text("999\n", encoding="utf-8")

    # Sprites (each with .txt + minimal 1x1 .png)
    for sid, tag in ((10, "BerrySprite"), (11, "StoneSprite"), (12, "PersonSprite")):
        (data_dir / "sprites" / f"{sid}.txt").write_text(f"{tag} 0 0 0\n", encoding="utf-8")
        (data_dir / "sprites_hd").mkdir(parents=True, exist_ok=True)
        (data_dir / "sprites_hd" / f"{sid}.png").write_bytes(_TINY_PNG)

    # Objects: 1=Berry, 2=BerryBush (numUses=3 -> generates use dummies), 3=Stone, 19=Person
    (data_dir / "objects" / "1.txt").write_text(
        _object_txt(1, "Wild Berry", sprite_id=10, food_value=4),
        encoding="utf-8",
    )
    (data_dir / "objects" / "2.txt").write_text(
        _object_txt(2, "Berry Bush", sprite_id=10, num_uses=3),
        encoding="utf-8",
    )
    (data_dir / "objects" / "3.txt").write_text(
        _object_txt(3, "Stone", sprite_id=11),
        encoding="utf-8",
    )
    (data_dir / "objects" / "19.txt").write_text(
        _object_txt(19, "Female001", sprite_id=12, is_person=True),
        encoding="utf-8",
    )

    # Category containing Stone (3)
    (data_dir / "categories" / "100.txt").write_text(
        "parentID=100\nnumObjects=1\n3\n",
        encoding="utf-8",
    )

    # Transitions: pick berry (0+2->1+2), last use (0+2_LT->1+3), decay (-1+1->0+0)
    (data_dir / "transitions" / "0_2.txt").write_text("1 2 0 0 0 0 0 0 1 0 0\n", encoding="utf-8")
    (data_dir / "transitions" / "0_2_LT.txt").write_text(
        "1 3 0 0 0 0 0 0 1 0 0\n", encoding="utf-8"
    )
    (data_dir / "transitions" / "-1_1.txt").write_text("0 0 60 0 0 0 0 0 1 0 0\n", encoding="utf-8")

    # Language files
    (lang_dir / "English.txt").write_text('hello "Hello %s"\n', encoding="utf-8")
    (lang_dir / "Chinese.txt").write_text('hello "你好 %s"\n', encoding="utf-8")
    (lang_dir / "objects_Chinese.txt").write_text(
        "1\t野生浆果\n2\t浆果丛\n3\t石头\n19\t夏娃\n",
        encoding="utf-8",
    )
    return data_dir, lang_dir


def test_synthetic_pipeline_parse_expand_validate_and_pack(tmp_path: Path) -> None:
    data_dir, lang_dir = _build_synthetic_data_dir(tmp_path)
    out_dir = tmp_path / "compiled"

    # 1. Direct parser + expander + validator checks
    sprites, spr_err = load_all_sprites(data_dir)
    assert not spr_err and set(sprites.keys()) == {10, 11, 12}

    authored_objs, _ground_heat, obj_err = load_all_objects(data_dir)
    assert not obj_err and set(authored_objs.keys()) == {1, 2, 3, 19}

    cats, rev_cats, cat_err = load_all_categories(data_dir)
    assert not cat_err and 100 in cats

    authored_trans, tr_err = load_all_transitions(data_dir)
    assert not tr_err and len(authored_trans) == 3

    expanded_objs = expand_objects(authored_objs)
    bush = expanded_objs[2]
    assert bush.num_uses == 3
    assert len(bush.use_dummy_ids) == 2
    for dummy_id in bush.use_dummy_ids:
        assert dummy_id in expanded_objs

    trans_bank = expand_transitions(authored_trans, expanded_objs, cats, rev_cats)
    expanded_trans = tuple(trans_bank.compact())
    assert len(expanded_trans) >= 3
    lt_rule = trans_bank.get_trans(0, bush.use_dummy_ids[0], False, False)
    assert lt_rule is not None and lt_rule.new_actor == 1 and lt_rule.new_target == 3

    report = validate_assets(
        data_dir=data_dir,
        sprites=sprites,
        authored_objects=authored_objs,
        expanded_objects=expanded_objs,
        categories=cats,
        expanded_transitions=expanded_trans,
        animations=[],
        sound_ids_present=set(),
        i18n=I18nBundle(
            english_ui={},
            chinese_ui={},
            objects_chinese={1: "野果", 2: "灌木", 3: "枯枝", 19: "夏娃"},
        ),
        allowlist=load_quirks_allowlist(None),
    )
    assert not report.fatal_errors, f"Unexpected fatal errors: {report.fatal_errors}"

    # 2. Full CLI compile_assets() end-to-end packing (skip_media=True so no TGA/OGG tools required)
    rc = compile_assets(
        data_dir=data_dir,
        lang_dir=lang_dir,
        ui_dir=None,
        out_dir=out_dir,
        allowlist_path=None,
        strict=False,
        skip_media=True,
    )
    assert rc == 0

    server_bundle = decode_server_world((out_dir / "server_world.msgpack").read_bytes())
    assert server_bundle.schema_version == SERVER_WORLD_SCHEMA_VERSION
    assert server_bundle.data_version == 999
    assert 1 in server_bundle.objects and 2 in server_bundle.objects

    client_catalog = decode_client_catalog((out_dir / "client_catalog.msgpack").read_bytes())
    assert client_catalog.schema_version == CLIENT_CATALOG_SCHEMA_VERSION
    assert client_catalog.data_version == 999
    assert client_catalog.i18n.objects_chinese[1] == "野生浆果"
    assert len(client_catalog.dummy_overrides) == 2
    resolved_dummy = resolve_client_object(
        bush.use_dummy_ids[0], client_catalog.base_objects, client_catalog.dummy_overrides
    )
    assert resolved_dummy.id == bush.use_dummy_ids[0]
    assert len(resolved_dummy.layers) == 2

    client_anims = decode_client_animations((out_dir / "client_animations.msgpack").read_bytes())
    assert client_anims.schema_version == CLIENT_ANIMATIONS_SCHEMA_VERSION
    assert client_anims.data_version == 999

    compile_report = json.loads((out_dir / "compile_report.json").read_text(encoding="utf-8"))
    assert compile_report["data_version"] == 999
    assert compile_report["counts"]["authored_objects"] == 4
    assert compile_report["counts"]["expanded_objects"] == 6
