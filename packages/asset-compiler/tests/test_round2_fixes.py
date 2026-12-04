"""Unit and parity tests for Round-2 asset-compiler fixes."""

from __future__ import annotations

import base64
import json
import os
import sqlite3
from pathlib import Path

import pytest
from onelife_asset_compiler.cli import compile_assets, main
from onelife_asset_compiler.expanders.object_expander import expand_objects
from onelife_asset_compiler.expanders.transition_expander import expand_transitions
from onelife_asset_compiler.parsers.categories_parser import load_all_categories
from onelife_asset_compiler.parsers.i18n_parser import load_i18n_bundle
from onelife_asset_compiler.parsers.objects_parser import load_all_objects
from onelife_asset_compiler.parsers.transitions_parser import load_all_transitions
from onelife_asset_compiler.validators.integrity_validator import (
    load_bundled_quirks_allowlist,
    load_quirks_allowlist,
    validate_assets,
)
from onelife_schema import (
    I18nBundle,
    ObjectDef,
    ObjectTags,
    TransitionRule,
    decode_client_catalog,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path(os.environ.get("ONELIFE_DATA7_DIR") or (REPO_ROOT / "OneLifeData7"))

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="
)


def _make_obj(oid: int, desc: str = "", *, num_uses: int = 1) -> ObjectDef:
    name = desc or f"Obj{oid}"
    return ObjectDef(
        id=oid,
        tags=ObjectTags(raw_description=name, base_name=name.split("#", 1)[0].strip()),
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
        num_slots=0,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        slots=(),
        num_uses=num_uses,
        use_chance=1.0,
        layers=(),
    )


def _sample_object_txt(oid: int, desc: str, *, sprite_id: int = 10, num_uses: int = 1) -> str:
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
                f"numUses={num_uses},1.000000",
                "useVanishIndex=",
                "useAppearIndex=",
                "pixHeight=32",
            ]
        )
        + "\n"
    )


def _build_minimal_data(
    base: Path,
    *,
    data_version: int = 437,
    include_unused_sprite_358: bool = False,
) -> tuple[Path, Path]:
    data_dir = base / "OneLifeData7"
    lang_dir = base / "lang"
    for sub in (
        "sprites",
        "sprites_hd",
        "objects",
        "categories",
        "transitions",
        "animations",
        "sounds",
        "ground",
        "art",
    ):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)
    lang_dir.mkdir(parents=True, exist_ok=True)

    (data_dir / "dataVersionNumber.txt").write_text(f"{data_version}\n", encoding="utf-8")

    sprite_ids = [10]
    if include_unused_sprite_358:
        sprite_ids.append(358)
    for sid in sprite_ids:
        (data_dir / "sprites" / f"{sid}.txt").write_text(f"Spr{sid} 0 0 0\n", encoding="utf-8")
        (data_dir / "sprites_hd" / f"{sid}.png").write_bytes(_TINY_PNG)

    manifest_lines = ["sprite_id"] + [str(sid) for sid in sprite_ids]
    (data_dir / "art" / "redraw_manifest.csv").write_text(
        "\n".join(manifest_lines) + "\n", encoding="utf-8"
    )

    (data_dir / "objects" / "1.txt").write_text(
        _sample_object_txt(1, "Wooden Bowl", sprite_id=10, num_uses=1), encoding="utf-8"
    )
    (data_dir / "objects" / "2.txt").write_text(
        _sample_object_txt(2, "Sand Pile", sprite_id=10, num_uses=3), encoding="utf-8"
    )
    (data_dir / "objects" / "3.txt").write_text(
        _sample_object_txt(3, "Empty Ground", sprite_id=10, num_uses=1), encoding="utf-8"
    )
    (data_dir / "objects" / "4.txt").write_text(
        _sample_object_txt(4, "Tool", sprite_id=10, num_uses=3), encoding="utf-8"
    )

    # 1 _LT rule and 1 _LA rule
    (data_dir / "transitions" / "1_2_LT.txt").write_text(
        "1 3 0 0.000000 1.000000 0 0 0 1 0 0\n", encoding="utf-8"
    )
    (data_dir / "transitions" / "4_3_LA.txt").write_text(
        "0 3 0 1.000000 0.000000 0 0 0 1 0 0\n", encoding="utf-8"
    )

    (lang_dir / "English.txt").write_text('ok "OK"\n', encoding="utf-8")
    (lang_dir / "Chinese.txt").write_text('ok "好"\n', encoding="utf-8")
    (lang_dir / "objects_Chinese.txt").write_text(
        "1\t木碗\n2\t沙堆\n3\t空地\n4\t工具\n", encoding="utf-8"
    )
    return data_dir, lang_dir


def test_r2_fix1_last_use_sides_exempt_from_min_use_fraction() -> None:
    """Fix 1: last_use sides bypass min_use_fraction while the opposite side enforces it."""
    objs = expand_objects(
        {
            1: _make_obj(1, "Bowl", num_uses=1),
            2: _make_obj(2, "SandPile", num_uses=3),
            3: _make_obj(3, "EmptySand", num_uses=1),
            4: _make_obj(4, "BerryBowl", num_uses=4),
            5: _make_obj(5, "CarrotPile", num_uses=5),
            6: _make_obj(6, "ResultActor", num_uses=1),
            7: _make_obj(7, "ResultTarget", num_uses=1),
        }
    )
    authored = [
        # _LT with target_min_use_fraction=1.0 -> target last-use side must NOT be dropped
        TransitionRule(1, 2, 1, 3, 0, 0, 0.0, 1.0, False, False, False, False, False, True, 0, 1),
        # _LT with actor_min_use_fraction=1.0 AND target_min_use_fraction=1.0:
        # target last-use exempt, non-last-use actor still enforces actor_min_use_fraction=1.0
        TransitionRule(4, 5, 6, 7, 0, 0, 1.0, 1.0, False, False, False, False, False, True, 0, 1),
        # _LA with actor_min_use_fraction=1.0 AND target_min_use_fraction=1.0:
        # actor last-use exempt, non-last-use target still enforces target_min_use_fraction=1.0
        TransitionRule(4, 2, 6, 7, 0, 0, 1.0, 1.0, False, False, False, False, True, False, 0, 1),
        # _LA + _LT with both min_use_fraction=1.0 -> both exempt
        TransitionRule(4, 5, 6, 3, 0, 0, 1.0, 1.0, False, False, False, False, True, True, 0, 1),
    ]
    bank = expand_transitions(authored, objs, {}, {})

    # 1) _LT terminal rule for (1, SandPile.dummy[0]) exists
    sand_last = objs[2].use_dummy_ids[0]
    r_sand = bank.get_trans(1, sand_last, False, False)
    assert r_sand is not None and r_sand.new_target == 3
    assert bank.get_trans(1, 2, False, True) is None

    # 2) _LT with full-actor constraint: full BerryBowl (4) works, partial dummies blocked
    carrot_last = objs[5].use_dummy_ids[0]
    r_carrot_full = bank.get_trans(4, carrot_last, False, False)
    assert (
        r_carrot_full is not None and r_carrot_full.new_actor == 6 and r_carrot_full.new_target == 7
    )
    # Partial BerryBowl dummies (index 1, 2) must be blocked by actor_min_use_fraction=1.0
    for d in objs[4].use_dummy_ids[1:]:
        assert bank.get_trans(d, carrot_last, False, False) is None

    # 3) _LA with full-target constraint: actor dummy[0] + full SandPile (2) works, partial blocked
    bowl_last = objs[4].use_dummy_ids[0]
    r_la_full = bank.get_trans(bowl_last, 2, False, False)
    assert r_la_full is not None and r_la_full.new_actor == 6 and r_la_full.new_target == 7
    for d in objs[2].use_dummy_ids:
        assert bank.get_trans(bowl_last, d, False, False) is None

    # 4) _LA + _LT both exempt: (bowl_last, carrot_last) -> (6, 3)
    r_both = bank.get_trans(bowl_last, carrot_last, False, False)
    assert r_both is not None and r_both.new_actor == 6 and r_both.new_target == 3


def test_r2_fix1_real_onelife_data7_sand_and_carrot_piles() -> None:
    """Fix 1 real-data parity: 235_3895_LT.txt (235, 7787) and 253_4182_LT.txt (253, 7088/8040)."""
    if not DATA_DIR.is_dir():
        pytest.skip("Local OneLifeData7 not available")

    authored_objs, _, obj_err = load_all_objects(DATA_DIR)
    assert not obj_err
    cats, rev_cats, cat_err = load_all_categories(DATA_DIR)
    assert not cat_err
    authored_trans, tr_err = load_all_transitions(DATA_DIR)
    assert not tr_err

    exp_objs = expand_objects(authored_objs)
    allowlist = load_bundled_quirks_allowlist()
    bank = expand_transitions(
        authored_trans,
        exp_objs,
        cats,
        rev_cats,
        allowed_legacy_last_use=allowlist.legacy_last_use_single_use_transitions,
    )

    sand_last = exp_objs[3895].use_dummy_ids[0]
    assert sand_last == 7787
    r_sand = bank.get_trans(235, sand_last, False, False)
    assert r_sand is not None
    assert r_sand.new_actor == 2570
    assert r_sand.new_target == 2571

    carrot_last_1 = exp_objs[2742].use_dummy_ids[0]
    carrot_last_2 = exp_objs[3978].use_dummy_ids[0]
    assert carrot_last_1 == 7088
    assert carrot_last_2 == 8040
    for cid, expected_nt in ((carrot_last_1, 402), (carrot_last_2, 40)):
        r_carrot = bank.get_trans(253, cid, False, False)
        assert r_carrot is not None
        assert r_carrot.new_actor == 258
        assert r_carrot.new_target == expected_nt
        # Non-last-use actor 253 still enforces actor_min_use_fraction=1.0
        for partial_bowl in exp_objs[253].use_dummy_ids:
            assert bank.get_trans(partial_bowl, cid, False, False) is None


def test_r2_fix2_bundled_allowlist_autoload_and_no_allowlist_flag(tmp_path: Path) -> None:
    """Fix 2: auto-load bundled quirks_allowlist.toml by default; --no-allowlist disables it."""
    bundled = load_bundled_quirks_allowlist()
    assert 358 in bundled.unused_sprites
    assert bundled.data_version == 437
    assert load_quirks_allowlist(None, use_bundled_default=True) == bundled
    assert load_quirks_allowlist(None).unused_sprites == frozenset()

    data_dir, lang_dir = _build_minimal_data(tmp_path, include_unused_sprite_358=True)

    # 1) Default CLI (no --allowlist, no --no-allowlist): auto-loads bundled allowlist
    out_default = tmp_path / "out_default"
    rc_default = main(
        [
            "--data-dir",
            str(data_dir),
            "--lang-dir",
            str(lang_dir),
            "--out",
            str(out_default),
            "--strict",
            "--skip-media",
        ]
    )
    assert rc_default == 0
    rep_default = json.loads((out_default / "compile_report.json").read_text(encoding="utf-8"))
    assert "unused_sprite:358" in rep_default["quirks_applied"]
    assert rep_default["warnings"] == []

    # 2) --no-allowlist disables bundled allowlist -> sprite 358 becomes unallowlisted warning
    out_no_al = tmp_path / "out_no_al"
    rc_strict_fail = main(
        [
            "--data-dir",
            str(data_dir),
            "--lang-dir",
            str(lang_dir),
            "--out",
            str(out_no_al),
            "--no-allowlist",
            "--strict",
            "--skip-media",
        ]
    )
    assert rc_strict_fail == 3

    rc_nonstrict = main(
        [
            "--data-dir",
            str(data_dir),
            "--lang-dir",
            str(lang_dir),
            "--out",
            str(out_no_al),
            "--no-allowlist",
            "--skip-media",
        ]
    )
    assert rc_nonstrict == 0
    rep_no_al = json.loads((out_no_al / "compile_report.json").read_text(encoding="utf-8"))
    assert rep_no_al["quirks_applied"] == []
    assert any("Unallowlisted unused sprite 358" in w for w in rep_no_al["warnings"])


def test_r2_fix3_allow_missing_i18n_fallback_and_warning(tmp_path: Path) -> None:
    """Fix 3: --allow-missing-i18n falls back to base_name and downgrades missing zh to warning."""
    data_dir, _ = _build_minimal_data(tmp_path)
    missing_lang = tmp_path / "does_not_exist"

    # Direct parser check
    _, strict_errs = load_i18n_bundle(missing_lang, allow_missing=False)
    assert strict_errs
    empty_bundle, relaxed_errs = load_i18n_bundle(missing_lang, allow_missing=True)
    assert not relaxed_errs
    assert empty_bundle.objects_chinese == {}
    empty_none, none_errs = load_i18n_bundle(None, allow_missing=True)
    assert not none_errs
    assert empty_none.objects_chinese == {}

    # 1) CLI without --lang-dir, with --allow-missing-i18n (non-strict) -> succeeds with fallback
    out_missing = tmp_path / "out_missing"
    rc = main(
        [
            "--data-dir",
            str(data_dir),
            "--out",
            str(out_missing),
            "--allow-missing-i18n",
            "--skip-media",
        ]
    )
    assert rc == 0
    rep = json.loads((out_missing / "compile_report.json").read_text(encoding="utf-8"))
    assert any("objects_Chinese.txt missing" in w for w in rep["warnings"])

    cc = decode_client_catalog((out_missing / "client_catalog.msgpack").read_bytes())
    assert cc.i18n.objects_chinese[1] == "Wooden Bowl"
    assert cc.i18n.objects_chinese[2] == "Sand Pile"
    # Dummies also inherit the fallback base_name
    for dummy_id in cc.dummy_overrides:
        assert cc.i18n.objects_chinese[dummy_id] in {"Sand Pile", "Tool"}

    conn = sqlite3.connect(out_missing / "world_data.sqlite")
    try:
        rows = dict(conn.execute("SELECT id, zh_name FROM objects").fetchall())
    finally:
        conn.close()
    assert rows[1] == "Wooden Bowl"
    assert rows[2] == "Sand Pile"

    # 2) --allow-missing-i18n with --strict still rejects due to warning (exit code 3)
    rc_strict = main(
        [
            "--data-dir",
            str(data_dir),
            "--lang-dir",
            str(missing_lang),
            "--out",
            str(tmp_path / "out_strict"),
            "--allow-missing-i18n",
            "--strict",
            "--skip-media",
        ]
    )
    assert rc_strict == 3

    # 3) Partial objects_Chinese.txt: existing Chinese names preserved, missing ones fall back
    partial_lang = tmp_path / "partial_lang"
    partial_lang.mkdir()
    (partial_lang / "English.txt").write_text('ok "OK"\n', encoding="utf-8")
    (partial_lang / "Chinese.txt").write_text('ok "好"\n', encoding="utf-8")
    (partial_lang / "objects_Chinese.txt").write_text("1\t木碗\n", encoding="utf-8")

    # Default (allow_missing_i18n=False) fails fatally (exit code 2)
    rc_default_fail = compile_assets(
        data_dir=data_dir,
        lang_dir=partial_lang,
        ui_dir=None,
        out_dir=tmp_path / "out_partial_fail",
        allowlist_path=None,
        strict=False,
        skip_media=True,
        allow_missing_i18n=False,
    )
    assert rc_default_fail == 2

    out_partial = tmp_path / "out_partial"
    rc_partial = compile_assets(
        data_dir=data_dir,
        lang_dir=partial_lang,
        ui_dir=None,
        out_dir=out_partial,
        allowlist_path=None,
        strict=False,
        skip_media=True,
        allow_missing_i18n=True,
    )
    assert rc_partial == 0
    cc_partial = decode_client_catalog((out_partial / "client_catalog.msgpack").read_bytes())
    assert cc_partial.i18n.objects_chinese[1] == "木碗"
    assert cc_partial.i18n.objects_chinese[2] == "Sand Pile"


def test_r2_fix4_stats_last_use_transitions_counts_authored_rules(tmp_path: Path) -> None:
    """Fix 4: compile_report.json stats.last_use_transitions counts authored last_use rules."""
    data_dir, lang_dir = _build_minimal_data(tmp_path)
    out_dir = tmp_path / "out_stats"

    rc = compile_assets(
        data_dir=data_dir,
        lang_dir=lang_dir,
        ui_dir=None,
        out_dir=out_dir,
        allowlist_path=None,
        strict=True,
        skip_media=True,
    )
    assert rc == 0
    rep = json.loads((out_dir / "compile_report.json").read_text(encoding="utf-8"))
    # _build_minimal_data defines 1_2_LT.txt and 4_3_LA.txt -> 2 authored last_use rules
    assert rep["stats"]["last_use_transitions"] == 2

    # Also check validate_assets directly with authored_transitions
    authored = [
        TransitionRule(1, 2, 1, 3, 0, 0, 0.0, 0.0, False, False, False, False, False, True, 0, 1),
        TransitionRule(1, 3, 1, 3, 0, 0, 0.0, 0.0, False, False, False, False, True, False, 0, 1),
        TransitionRule(1, 4, 1, 3, 0, 0, 0.0, 0.0, False, False, False, False, True, True, 0, 1),
        TransitionRule(1, 5, 1, 3, 0, 0, 0.0, 0.0, False, False, False, False, False, False, 0, 1),
    ]
    report = validate_assets(
        data_dir=data_dir,
        sprites={},
        authored_objects={},
        expanded_objects={},
        categories={},
        expanded_transitions=(),
        animations=[],
        sound_ids_present=set(),
        i18n=I18nBundle({}, {}, {}),
        allowlist=load_quirks_allowlist(None),
        authored_transitions=authored,
    )
    assert report.stats["last_use_transitions"] == 3
