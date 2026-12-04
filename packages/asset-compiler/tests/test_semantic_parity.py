"""Semantic parity tests validating Phase 1 compiler against OneLife C++ bank semantics.

Every test references exact files/lines in ../OneLife/gameSource/ and real records in
../OneLifeData7/ (read-only).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from onelife_asset_compiler.expanders.object_expander import expand_objects
from onelife_asset_compiler.expanders.transition_expander import TransitionBank, expand_transitions
from onelife_asset_compiler.packers.atlas_packer import _load_sprite_image  # pyright: ignore[reportPrivateUsage]
from onelife_asset_compiler.parsers.animations_parser import load_all_animations
from onelife_asset_compiler.parsers.categories_parser import load_all_categories
from onelife_asset_compiler.parsers.i18n_parser import load_i18n_bundle
from onelife_asset_compiler.parsers.objects_parser import load_all_objects
from onelife_asset_compiler.parsers.sprites_parser import load_all_sprites
from onelife_asset_compiler.parsers.transitions_parser import load_all_transitions
from onelife_asset_compiler.validators.integrity_validator import (
    load_quirks_allowlist,
    validate_assets,
)
from onelife_schema.assets import CategoryDef, ObjectDef, ObjectTags, TransitionRule
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path(os.environ.get("ONELIFE_DATA7_DIR") or (REPO_ROOT / "OneLifeData7"))
LANG_DIR = REPO_ROOT.parent / "OneLife" / "gameSource" / "languages"
ALLOWLIST_PATH = REPO_ROOT / "packages" / "asset-compiler" / "quirks_allowlist.toml"


@pytest.fixture(scope="module")
def compiled_world() -> tuple[
    dict[int, ObjectDef],
    dict[int, ObjectDef],
    dict[int, CategoryDef],
    TransitionBank,
]:
    if not DATA_DIR.is_dir():
        pytest.skip("Local OneLifeData7 not available")
    authored_objs, _, obj_err = load_all_objects(DATA_DIR)
    assert not obj_err
    cats, rev_cats, cat_err = load_all_categories(DATA_DIR)
    assert not cat_err
    authored_trans, tr_err = load_all_transitions(DATA_DIR)
    assert not tr_err
    expanded_objs = expand_objects(authored_objs)
    bank = expand_transitions(authored_trans, expanded_objs, cats, rev_cats)
    return authored_objs, expanded_objs, cats, bank


def test_last_use_la_lt_and_legacy_l_countdown(
    compiled_world: tuple[
        dict[int, ObjectDef],
        dict[int, ObjectDef],
        dict[int, CategoryDef],
        TransitionBank,
    ],
) -> None:
    """Verify _LA, _LT, legacy _L, and numUses dummy decrement chain.

    Source ref: transitionBank.cpp:114-124, 949-1325; objectBank.cpp:2345-2428.
    Real data: 0_30_L.txt (Domestic Gooseberry Bush, numUses=6 -> 279).
    """
    _, exp_objs, _, bank = compiled_world
    bush = exp_objs[30]
    assert bush.num_uses == 6
    assert len(bush.use_dummy_ids) == 5

    # Non-reverse _L/_LT template is pruned after expanding into concrete use_dummy_ids[0] rule
    last_use_rule = bank.get_trans(0, 30, last_use_actor=False, last_use_target=True)
    assert last_use_rule is None

    # Picking full bush (30) produces use_dummy_ids[4] (5 uses left)
    full_pick = bank.get_trans(0, 30, last_use_actor=False, last_use_target=False)
    assert full_pick is not None
    assert full_pick.new_target == bush.use_dummy_ids[-1]

    # Picking 1-use-left dummy (use_dummy_ids[0]) exhausts bush into 279
    final_dummy = bush.use_dummy_ids[0]
    exhaust_pick = bank.get_trans(0, final_dummy, last_use_actor=False, last_use_target=False)
    assert exhaust_pick is not None
    assert exhaust_pick.new_actor == 31
    assert exhaust_pick.new_target == 279

    # Real _LA file check (1121_-1_LA.txt): raw template pruned, concrete dummy[0] rule present
    la_objs = [r for r in bank.compact() if r.last_use_actor and r.actor == 1121]
    assert not la_objs, "Expected non-reverse _LA template for object 1121 to be pruned"
    obj_1121 = exp_objs[1121]
    assert obj_1121.use_dummy_ids
    la_concrete = bank.get_trans(
        obj_1121.use_dummy_ids[0], -1, last_use_actor=False, last_use_target=False
    )
    assert la_concrete is not None


def test_reverse_use_actor_and_reverse_use_target(
    compiled_world: tuple[
        dict[int, ObjectDef],
        dict[int, ObjectDef],
        dict[int, CategoryDef],
        TransitionBank,
    ],
) -> None:
    """Verify reverseUseActor=1 (1300_1287.txt) and reverseUseTarget=1 (-1_3128.txt).

    Source ref: transitionBank.cpp:962-1161, 1357-1386.
    """
    _, exp_objs, _, bank = compiled_world
    actor_1300 = exp_objs[1300]
    assert actor_1300.num_uses > 1
    # Original (1300, 1287) is deleted when actor decrements in reverse (lines 1156-1161)
    assert bank.get_trans(1300, 1287, False, False) is None
    # Dummy[0] increments up to Dummy[1], and Dummy[last] increments back to 1300
    d0 = actor_1300.use_dummy_ids[0]
    d1 = actor_1300.use_dummy_ids[1]
    step0 = bank.get_trans(d0, 1287, False, False)
    assert step0 is not None
    assert step0.new_actor == d1
    assert step0.new_target == 4148

    d_last = actor_1300.use_dummy_ids[-1]
    step_last = bank.get_trans(d_last, 1287, False, False)
    assert step_last is not None
    assert step_last.new_actor == 1300

    # reverseUseTarget=1 on -1_3128.txt maps newTarget -> 3132.use_dummy_ids[0]
    target_3132 = exp_objs[3132]
    assert target_3132.num_uses > 1
    rev_target = bank.get_trans(-1, 3128, False, False)
    assert rev_target is not None
    assert rev_target.new_target == target_3132.use_dummy_ids[0]


def test_sentinel_ids_minus_one_and_minus_two(
    compiled_world: tuple[
        dict[int, ObjectDef],
        dict[int, ObjectDef],
        dict[int, CategoryDef],
        TransitionBank,
    ],
) -> None:
    """Verify -1 (auto-decay / epoch decay / empty) and -2 (generic player action) semantics.

    Source ref: transitionBank.cpp:165-167, 744-745, 1920, 1965.
    """
    _, _, _, bank = compiled_world
    # -1_1006.txt: positive autoDecaySeconds=1
    decay_pos = bank.get_trans(-1, 1006, False, False)
    assert decay_pos is not None
    assert decay_pos.auto_decay_seconds == 1
    assert decay_pos.epoch_auto_decay == 0
    assert decay_pos.new_target == 235

    # -1_1011.txt: negative autoDecaySeconds=-1 sets epoch_auto_decay=1
    decay_epoch = bank.get_trans(-1, 1011, False, False)
    assert decay_epoch is not None
    assert decay_epoch.auto_decay_seconds == -1
    assert decay_epoch.epoch_auto_decay == 1

    # -2_141.txt: generic player-triggered transition actor=-2
    tap_141 = bank.get_trans(-2, 141, False, False)
    assert tap_141 is not None
    assert tap_141.new_target == 143


def test_category_pattern_expansion_and_override_priority() -> None:
    """Verify earlier parent priority, authored override, and synchronized Pattern expansion.

    Source ref: transitionBank.cpp:388-708.
    """

    def make_obj(oid: int) -> ObjectDef:
        return ObjectDef(
            id=oid,
            tags=ObjectTags(raw_description=f"Obj{oid}", base_name=f"Obj{oid}"),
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
            num_uses=1,
            use_chance=1.0,
            layers=(),
        )

    objs = {i: make_obj(i) for i in (1, 2, 10, 11, 20, 21, 50, 60, 70, 80, 99)}
    cats = {
        50: CategoryDef(
            parent_id=50,
            is_pattern=False,
            is_probability_set=False,
            object_ids=(1, 2),
            object_weights=(0.0, 0.0),
        ),
        60: CategoryDef(
            parent_id=60,
            is_pattern=False,
            is_probability_set=False,
            object_ids=(1,),
            object_weights=(0.0,),
        ),
        70: CategoryDef(
            parent_id=70,
            is_pattern=True,
            is_probability_set=False,
            object_ids=(10, 11),
            object_weights=(0.0, 0.0),
        ),
        80: CategoryDef(
            parent_id=80,
            is_pattern=True,
            is_probability_set=False,
            object_ids=(20, 21),
            object_weights=(0.0, 0.0),
        ),
    }
    rev_cats = {1: [50, 60], 2: [50]}
    authored = [
        # Authored override for (1, 99) -> 2
        TransitionRule(1, 99, 0, 2, 0, 0, 0.0, 0.0, False, False, False, False, False, False, 0, 1),
        # Earlier parent 50 vs later parent 60 for target 98
        TransitionRule(
            50, 98, 0, 50, 0, 0, 0.0, 0.0, False, False, False, False, False, False, 0, 1
        ),
        TransitionRule(
            60, 98, 0, 99, 0, 0, 0.0, 0.0, False, False, False, False, False, False, 0, 1
        ),
        # Parent 50 rule for target 99 (must NOT override authored rule for obj 1)
        TransitionRule(
            50, 99, 0, 99, 0, 0, 0.0, 0.0, False, False, False, False, False, False, 0, 1
        ),
        # Pattern rule: pattern 70 + 99 -> pattern 80
        TransitionRule(
            70, 99, 80, 0, 0, 0, 0.0, 0.0, False, False, False, False, False, False, 0, 1
        ),
    ]
    bank = expand_transitions(authored, objs, cats, rev_cats)

    # Authored override preserved over category 50
    r_override = bank.get_trans(1, 99)
    assert r_override is not None and r_override.new_target == 2
    # Obj 2 inherits from category 50
    r_cat = bank.get_trans(2, 99)
    assert r_cat is not None and r_cat.new_target == 99
    # Earlier parent 50 wins over later parent 60 for (1, 98)
    r_prio = bank.get_trans(1, 98)
    assert r_prio is not None and r_prio.new_target == 1
    # Synchronized Pattern expansion (10->20, 11->21)
    p0 = bank.get_trans(10, 99)
    p1 = bank.get_trans(11, 99)
    assert p0 is not None and p0.new_actor == 20
    assert p1 is not None and p1.new_actor == 21


def test_container_slots_and_nesting_attributes(
    compiled_world: tuple[
        dict[int, ObjectDef],
        dict[int, ObjectDef],
        dict[int, CategoryDef],
        TransitionBank,
    ],
) -> None:
    """Verify numSlots, slotSize, timeStretch, containable, containSize, and truncated parent=.

    Source ref: objectBank.cpp:1156-1170, 1531-1585.
    Real data: objects/1521.txt (Track Cart), objects/549.txt (Basket), objects/31.txt (Berry).
    """
    _, exp_objs, _, _ = compiled_world
    cart = exp_objs[1521]
    assert cart.num_slots == 8
    assert cart.slot_size == pytest.approx(2.0)
    assert cart.slot_time_stretch == pytest.approx(1.0)
    assert len(cart.slots) == 8
    # Line 36 of objects/1521.txt has `parent=` truncated; objectBank.cpp defaults to -1
    assert cart.slots[7].parent_layer == -1
    assert cart.slots[7].vertical is True

    basket = exp_objs[292]
    assert basket.tags.base_name == "Basket"
    assert basket.num_slots > 0
    assert basket.tags.containable is True

    berry = exp_objs[31]
    assert berry.tags.containable is True
    assert berry.tags.contain_size <= basket.slot_size


def test_multiplicative_blend_and_sprites_hd_fallback(tmp_path: Path) -> None:
    """Verify multiplicativeBlend white-RGB invariant and sprites_hd->TGA fallback.

    Source ref: spriteBank.cpp:191-230, OneLifeData7/art/restyle_world.py:147-170.
    """
    if DATA_DIR.is_dir() and LANG_DIR.is_dir():
        sprites, spr_err = load_all_sprites(DATA_DIR)
        assert not spr_err
        authored_objs, _, obj_err = load_all_objects(DATA_DIR)
        assert not obj_err
        cats, rev_cats, _ = load_all_categories(DATA_DIR)
        trans, _ = load_all_transitions(DATA_DIR)
        anims, anim_err = load_all_animations(DATA_DIR)
        assert not anim_err
        exp_objs = expand_objects(authored_objs)
        exp_trans = tuple(expand_transitions(trans, exp_objs, cats, rev_cats).compact())
        i18n, i18n_err = load_i18n_bundle(LANG_DIR)
        assert not i18n_err
        sounds = {
            int(p.stem)
            for p in (DATA_DIR / "sounds").iterdir()
            if p.suffix in {".aiff", ".ogg"} and p.stem.isdigit()
        }
        allowlist = load_quirks_allowlist(ALLOWLIST_PATH)
        report = validate_assets(
            data_dir=DATA_DIR,
            sprites=sprites,
            authored_objects=authored_objs,
            expanded_objects=exp_objs,
            categories=cats,
            expanded_transitions=exp_trans,
            animations=anims,
            sound_ids_present=sounds,
            i18n=i18n,
            allowlist=allowlist,
        )
        assert not report.fatal_errors
        assert not report.warnings

    # Synthetic fallback test: sprite 1 has HD PNG, sprite 2 falls back to TGA
    (tmp_path / "sprites").mkdir()
    (tmp_path / "sprites_hd").mkdir()
    Image.new("RGBA", (8, 8), (10, 20, 30, 255)).save(tmp_path / "sprites_hd" / "1.png")
    Image.new("RGBA", (8, 8), (40, 50, 60, 255)).save(tmp_path / "sprites" / "1.tga")
    Image.new("RGBA", (8, 8), (70, 80, 90, 255)).save(tmp_path / "sprites" / "2.tga")

    _, kind_hd = _load_sprite_image(tmp_path, 1)
    _, kind_tga = _load_sprite_image(tmp_path, 2)
    assert kind_hd == "sprites_hd"
    assert kind_tga == "sprites_tga"
