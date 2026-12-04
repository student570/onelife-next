"""Regression tests for R5 Track A: asset-compiler & release_verify fixes."""

from __future__ import annotations

import importlib.util
import struct
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast

import msgspec
import pytest
from onelife_asset_compiler.expanders._used_transition_helpers import build_steps
from onelife_asset_compiler.expanders.transition_expander import expand_transitions
from onelife_asset_compiler.expanders.used_transition_expander import (
    expand_used_object_transitions,
)
from onelife_asset_compiler.packers.atlas_packer import pack_texture_atlases
from onelife_asset_compiler.parsers.animations_parser import parse_animation_txt
from onelife_asset_compiler.validators.integrity_validator import (
    QuirksAllowlist,
    load_quirks_allowlist,
    validate_assets,
)
from onelife_schema import (
    ANIM_TRACK_FIELD_ORDER,
    ANIM_TRACK_SCHEMA_VERSION,
    CLIENT_ANIMATIONS_SCHEMA_VERSION,
    CLIENT_CATALOG_SCHEMA_VERSION,
    ClientAnimationsBundle,
    ClientBaseObjectDef,
    ClientCatalogBundle,
)
from onelife_schema.assets import (
    AnimationDef,
    CategoryDef,
    I18nBundle,
    ObjectDef,
    ObjectSlot,
    ObjectTags,
    SpriteLayer,
    SpriteMeta,
    TransitionRule,
)
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[3]
_VERIFY_SPEC = importlib.util.spec_from_file_location(
    "r5_release_verify", REPO_ROOT / "scripts" / "release_verify.py"
)
assert _VERIFY_SPEC is not None and _VERIFY_SPEC.loader is not None
_VERIFY_MOD = importlib.util.module_from_spec(_VERIFY_SPEC)
sys.modules["r5_release_verify"] = _VERIFY_MOD
_VERIFY_SPEC.loader.exec_module(_VERIFY_MOD)

REQUIRED_INCLUDES = cast(tuple[str, ...], _VERIFY_MOD.REQUIRED_INCLUDES)
validate_export_presets = cast(
    Callable[[Path, Path], list[str]], _VERIFY_MOD.validate_export_presets
)


class _AssetSummaryLike(Protocol):
    base_object_count: int


validate_client_assets = cast(
    Callable[[Path], _AssetSummaryLike], _VERIFY_MOD.validate_client_assets
)
verify_pck_contents = cast(Callable[[Path], list[str]], _VERIFY_MOD.verify_pck_contents)


def _make_obj(
    oid: int,
    *,
    num_uses: int = 1,
    use_dummy_ids: tuple[int, ...] = (),
    layers: tuple[SpriteLayer, ...] = (),
    slots: tuple[ObjectSlot, ...] = (),
) -> ObjectDef:
    return ObjectDef(
        id=oid,
        tags=ObjectTags(raw_description=f"Obj {oid}", base_name=f"Obj {oid}"),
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
        num_slots=len(slots),
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        slots=slots,
        num_uses=num_uses,
        use_chance=1.0,
        layers=layers,
        use_dummy_ids=use_dummy_ids,
    )


def _make_layer(sprite_id: int = 1, parent: int = -1) -> SpriteLayer:
    return SpriteLayer(
        sprite_id=sprite_id,
        x=0.0,
        y=0.0,
        rot=0.0,
        h_flip=False,
        r=1.0,
        g=1.0,
        b=1.0,
        age_start=-1.0,
        age_end=-1.0,
        parent=parent,
        invis_holding=False,
        invis_worn=0,
        behind_slots=False,
    )


def _make_rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    reverse_use_actor: bool = False,
    reverse_use_target: bool = False,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=0,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=reverse_use_actor,
        reverse_use_target=reverse_use_target,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
        move=0,
        desired_move_dist=1,
    )


def _make_pck_v2(entries: dict[str, bytes]) -> bytes:
    header = struct.pack(
        "<IIIIIIQ16II",
        int.from_bytes(b"GDPC", "little"),
        2,
        4,
        3,
        0,
        0,
        0,
        *([0] * 16),
        len(entries),
    )
    dir_chunks: list[bytes] = []
    for path_str, payload in entries.items():
        raw_path = path_str.encode("utf-8")
        padded_len = ((len(raw_path) + 3) // 4) * 4
        raw_path = raw_path.ljust(padded_len, b"\x00")
        dir_chunks.append(struct.pack("<I", len(raw_path)))
        dir_chunks.append(raw_path)
        dir_chunks.append(struct.pack("<QQ16sI", 0, len(payload), b"\x00" * 16, 0))
    return header + b"".join(dir_chunks)


def _write_minimal_release_assets(
    assets_dir: Path,
    *,
    english_ui: dict[str, str],
    chinese_ui: dict[str, str],
    objects_chinese: dict[int, str],
) -> None:
    (assets_dir / "atlases").mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (8, 8), (255, 255, 255, 255)).save(assets_dir / "atlases" / "atlas_0.png")
    base_obj = ClientBaseObjectDef(
        id=1,
        tags=ObjectTags(raw_description="Stone", base_name="Stone"),
        map_chance=0.0,
        food_value=0,
        speed_mult=1.0,
        slot_size=1.0,
        held_offset_x=0.0,
        held_offset_y=0.0,
        clothing="n",
        clothing_offset_x=0.0,
        clothing_offset_y=0.0,
        num_slots=0,
        slots=(),
        num_uses=1,
        layers=(),
    )
    cat = ClientCatalogBundle(
        schema_version=CLIENT_CATALOG_SCHEMA_VERSION,
        data_version=437,
        source_commit="deadbeef",
        atlas_pages=("atlases/atlas_0.png",),
        sprites={},
        base_objects={1: base_obj},
        dummy_overrides={},
        atlas_entries={},
        ground_textures={},
        sounds={},
        i18n=I18nBundle(
            english_ui=english_ui,
            chinese_ui=chinese_ui,
            objects_chinese=objects_chinese,
        ),
    )
    anim = ClientAnimationsBundle(
        schema_version=CLIENT_ANIMATIONS_SCHEMA_VERSION,
        data_version=437,
        track_schema_version=ANIM_TRACK_SCHEMA_VERSION,
        track_field_order=ANIM_TRACK_FIELD_ORDER,
        animations=(),
    )
    (assets_dir / "client_catalog.msgpack").write_bytes(msgspec.msgpack.encode(cat))
    (assets_dir / "client_animations.msgpack").write_bytes(msgspec.msgpack.encode(anim))


def test_atlas_packer_padding_zero_preserves_neighbor_pixels(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    (data_dir / "sprites").mkdir(parents=True)
    Image.new("RGBA", (4, 4), (255, 0, 0, 255)).save(data_dir / "sprites" / "1.tga")
    Image.new("RGBA", (4, 4), (0, 255, 0, 255)).save(data_dir / "sprites" / "2.tga")

    sprites = {
        1: SpriteMeta(
            id=1, tag="red", multiplicative_blend=False, center_anchor_x=0, center_anchor_y=0
        ),
        2: SpriteMeta(
            id=2, tag="green", multiplicative_blend=True, center_anchor_x=0, center_anchor_y=0
        ),
    }

    out_zero = tmp_path / "out_zero"
    entries, pages, _ = pack_texture_atlases(data_dir, sprites, out_zero, atlas_size=16, padding=0)
    assert len(pages) == 1
    with Image.open(out_zero / pages[0]) as atlas:
        e1 = entries[1]
        for y in range(e1.y, e1.y + e1.height):
            for x in range(e1.x, e1.x + e1.width):
                assert atlas.getpixel((x, y)) == (255, 0, 0, 255)

    out_padded = tmp_path / "out_padded"
    entries_p, pages_p, _ = pack_texture_atlases(
        data_dir, sprites, out_padded, atlas_size=32, padding=4
    )
    with Image.open(out_padded / pages_p[0]) as atlas_p:
        e2 = entries_p[2]
        assert atlas_p.getpixel((e2.x - 1, e2.y)) == (255, 255, 255, 0)


def test_dual_same_category_expansion_avoids_item_cloning() -> None:
    objects = {10: _make_obj(10), 20: _make_obj(20), 99: _make_obj(99)}
    categories = {
        100: CategoryDef(
            parent_id=100,
            is_pattern=False,
            is_probability_set=False,
            object_ids=(10, 20),
            object_weights=(1.0, 1.0),
        )
    }
    reverse_cat_map = {10: [100], 20: [100]}
    authored = [
        _make_rule(100, 100, 100, 100),
        _make_rule(100, 99, 0, 100),
    ]
    bank = expand_transitions(authored, objects, categories, reverse_cat_map)

    for a, t in ((10, 10), (20, 20), (10, 20), (20, 10)):
        r = bank.get_trans(a, t)
        assert r is not None
        assert (r.new_actor, r.new_target) == (a, t)

    r_single = bank.get_trans(10, 99)
    assert r_single is not None
    assert (r_single.new_actor, r_single.new_target) == (0, 10)


def test_build_steps_reverse_use_with_none_obj() -> None:
    target_obj = _make_obj(50, num_uses=3, use_dummy_ids=(5001, 5002))
    did_dec, same_map, steps = build_steps(
        None, target_obj, 0, 50, reverse_use=True, no_use=False, min_use_fraction=0.0
    )
    assert (did_dec, same_map, steps) == (False, False, [(0, 5001, -1)])

    objects = {50: target_obj, 60: _make_obj(60)}
    rule = _make_rule(0, 60, 50, 0, reverse_use_actor=True)
    _, additions = expand_used_object_transitions([rule], objects)
    assert any(r.actor == 0 and r.target == 60 and r.new_actor == 5001 for r in additions)


def test_release_verify_i18n_and_font_rules(tmp_path: Path) -> None:
    assert "*.svg" in REQUIRED_INCLUDES
    assert "assets/manifest.json" in REQUIRED_INCLUDES

    empty_zh_dir = tmp_path / "empty_zh"
    _write_minimal_release_assets(
        empty_zh_dir,
        english_ui={"play": "Play"},
        chinese_ui={},
        objects_chinese={1: "石头"},
    )
    with pytest.raises(ValueError, match="chinese_ui is empty"):
        validate_client_assets(empty_zh_dir)

    ext_a_dir = tmp_path / "ext_a"
    _write_minimal_release_assets(
        ext_a_dir,
        english_ui={"play": "Play"},
        chinese_ui={"play": "\u3400"},
        objects_chinese={1: "\u3401"},
    )
    (ext_a_dir / "i18n").mkdir()
    (ext_a_dir / "i18n" / "zh.txt").write_text("\u3402", encoding="utf-8")
    (ext_a_dir / "ui" / "fonts").mkdir(parents=True)
    (ext_a_dir / "ui" / "fonts" / "web.woff2").write_bytes(b"woff2")
    with pytest.raises(ValueError, match="no font files"):
        validate_client_assets(ext_a_dir)

    (ext_a_dir / "ui" / "fonts" / "ui.ttf").write_bytes(b"ttf")
    summary = validate_client_assets(ext_a_dir)
    assert summary.base_object_count == 1

    woff_pck = tmp_path / "woff_only.pck"
    woff_pck.write_bytes(
        _make_pck_v2(
            {
                "res://assets/client_catalog.msgpack": b"c",
                "res://assets/client_animations.msgpack": b"a",
                "res://assets/atlases/atlas_0.png": b"p",
                "res://assets/ui/fonts/web.woff2": b"w",
            }
        )
    )
    with pytest.raises(ValueError, match="missing font files"):
        verify_pck_contents(woff_pck)


def test_release_verify_editor_plugins_ini_parsing(tmp_path: Path) -> None:
    presets_cfg = REPO_ROOT / "client" / "export_presets.cfg"
    base_proj = (REPO_ROOT / "client" / "project.godot").read_text(encoding="utf-8")

    empty_ep = tmp_path / "empty_ep.godot"
    empty_ep.write_text(
        base_proj + "\n[editor_plugins]\n\nenabled=PackedStringArray()\n",
        encoding="utf-8",
    )
    assert validate_export_presets(presets_cfg, empty_ep) == []

    other_sec = tmp_path / "other_sec.godot"
    other_sec.write_text(
        base_proj + "\n[editor_plugins]\n\n[other]\nenabled=true\n",
        encoding="utf-8",
    )
    assert validate_export_presets(presets_cfg, other_sec) == []

    nonempty_ep = tmp_path / "nonempty_ep.godot"
    nonempty_ep.write_text(
        base_proj
        + '\n[editor_plugins]\n\nenabled=PackedStringArray("res://addons/onelife_tools/plugin.cfg")\n',
        encoding="utf-8",
    )
    errs = validate_export_presets(presets_cfg, nonempty_ep)
    assert any("editor_plugins" in e for e in errs)


def test_integrity_validator_slot_parent_and_anim_extra_index(tmp_path: Path) -> None:
    spr = {
        1: SpriteMeta(
            id=1, tag="s", multiplicative_blend=False, center_anchor_x=0, center_anchor_y=0
        )
    }
    bad_obj = _make_obj(
        10,
        layers=(_make_layer(1, parent=-1),),
        slots=(
            ObjectSlot(x=0.0, y=0.0, vertical=False, parent_layer=-2),
            ObjectSlot(x=0.0, y=0.0, vertical=False, parent_layer=1),
        ),
    )
    good_obj = _make_obj(
        20,
        layers=(_make_layer(1, parent=-1),),
        slots=(ObjectSlot(x=0.0, y=0.0, vertical=False, parent_layer=0),),
    )
    anims = [
        AnimationDef(20, 7, -1, False, False, (), (), (), ""),
        AnimationDef(20, 7, 0, False, False, (), (), (), ""),
        AnimationDef(20, 7, 1, False, False, (), (), (), ""),
    ]
    toml_path = tmp_path / "allowlist.toml"
    toml_path.write_text(
        """
[animation_sprite_track_mismatches]
pairs = [[20, 7], [20, 7, 0]]
[animation_slot_track_mismatches]
pairs = [[20, 7], [20, 7, 0]]
""",
        encoding="utf-8",
    )
    allowlist = load_quirks_allowlist(toml_path)
    report = validate_assets(
        tmp_path,
        spr,
        {10: bad_obj, 20: good_obj},
        {10: bad_obj, 20: good_obj},
        {},
        (),
        anims,
        set(),
        I18nBundle(english_ui={}, chinese_ui={}, objects_chinese={10: "甲", 20: "乙"}),
        allowlist,
    )
    assert any(
        "Object 10 slot 0 has out-of-range parent_layer -2" in e for e in report.fatal_errors
    )
    assert any("Object 10 slot 1 has out-of-range parent_layer 1" in e for e in report.fatal_errors)
    assert "animation_sprite_track_mismatch:20:7:-1" in report.quirks_applied
    assert "animation_sprite_track_mismatch:20:7:0" in report.quirks_applied
    assert "animation_slot_track_mismatch:20:7:-1" in report.quirks_applied
    assert "animation_slot_track_mismatch:20:7:0" in report.quirks_applied
    assert any("20, type=7, extra_index=1" in w and "sprite_tracks" in w for w in report.warnings)
    assert any("20, type=7, extra_index=1" in w and "slot_tracks" in w for w in report.warnings)
    assert isinstance(allowlist, QuirksAllowlist)


def test_animations_parser_author_tag() -> None:
    base_txt = (
        "id=2171\n"
        "type=0,randStartPhase=0\n"
        "forceZeroStart=0\n"
        "numSounds=0\n"
        "numSprites=1\n"
        "numSlots=0\n"
        "offset=(0.0,0.0)\n"
        "startPause=0.0\n"
        "animParam=0 0 0 0 0 0 (0,0) 0 0 0 0 0 1 0 0 0 0 1 0\n"
    )
    with_author = parse_animation_txt(base_txt + "author=2BE17D1AC5\n")
    assert with_author.author_tag == "2BE17D1AC5"
    without_author = parse_animation_txt(base_txt)
    assert without_author.author_tag == ""
