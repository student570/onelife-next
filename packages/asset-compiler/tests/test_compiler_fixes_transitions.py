"""Unit & real-data parity tests covering transition expansion fixes in asset-compiler."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from onelife_asset_compiler.expanders.object_expander import expand_objects
from onelife_asset_compiler.expanders.transition_expander import expand_transitions
from onelife_asset_compiler.parsers.categories_parser import load_all_categories
from onelife_asset_compiler.parsers.objects_parser import load_all_objects
from onelife_asset_compiler.parsers.transitions_parser import load_all_transitions
from onelife_asset_compiler.validators.integrity_validator import load_quirks_allowlist
from onelife_schema import CategoryDef, ObjectDef, ObjectTags, TransitionRule

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path(os.environ.get("ONELIFE_DATA7_DIR") or (REPO_ROOT / "OneLifeData7"))
ALLOWLIST_PATH = REPO_ROOT / "packages" / "asset-compiler" / "quirks_allowlist.toml"


def _make_obj(
    oid: int,
    desc: str = "",
    *,
    num_uses: int = 1,
    use_chance: float = 1.0,
    map_chance: float = 0.0,
    side_access: bool = False,
) -> ObjectDef:
    name = desc or f"Obj{oid}"
    return ObjectDef(
        id=oid,
        tags=ObjectTags(
            raw_description=name,
            base_name=name.split("#", 1)[0].strip(),
            side_access=side_access,
        ),
        map_chance=map_chance,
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
        use_chance=use_chance,
        layers=(),
    )


def test_fix3_reverse_use_lt_full_state_terminal_not_dropped() -> None:
    """Fix 3: reverseUse + _LT terminal rule emits (False, False) and prunes _LT template."""
    objs = expand_objects(
        {
            1: _make_obj(1, "Clay"),
            10: _make_obj(10, "Clay Pit", num_uses=3),
            20: _make_obj(20, "Full Clay Deposit"),
        }
    )
    authored = [
        # Put _LT BEFORE normal rule to verify order-independence
        TransitionRule(
            actor=1,
            target=10,
            new_actor=0,
            new_target=20,
            auto_decay_seconds=0,
            epoch_auto_decay=0,
            actor_min_use_fraction=0.0,
            target_min_use_fraction=0.0,
            reverse_use_actor=False,
            reverse_use_target=True,
            no_use_actor=False,
            no_use_target=False,
            last_use_actor=False,
            last_use_target=True,
            move=0,
            desired_move_dist=1,
        ),
        TransitionRule(
            actor=1,
            target=10,
            new_actor=0,
            new_target=10,
            auto_decay_seconds=0,
            epoch_auto_decay=0,
            actor_min_use_fraction=0.0,
            target_min_use_fraction=0.0,
            reverse_use_actor=False,
            reverse_use_target=True,
            no_use_actor=False,
            no_use_target=False,
            last_use_actor=False,
            last_use_target=False,
            move=0,
            desired_move_dist=1,
        ),
    ]
    bank = expand_transitions(authored, objs, {}, {})
    # _LT template must be pruned
    assert bank.get_trans(1, 10, False, True) is None
    # Full state (1, 10, False, False) must transition to 20
    full_rule = bank.get_trans(1, 10, False, False)
    assert full_rule is not None
    assert full_rule.new_target == 20
    # Ramp-up steps d0->d1 and d1->10 must exist
    d0, d1 = objs[10].use_dummy_ids
    step0 = bank.get_trans(1, d0, False, False)
    step1 = bank.get_trans(1, d1, False, False)
    assert step0 is not None and step0.new_target == d1
    assert step1 is not None and step1.new_target == 10


def test_fix4_dual_normal_category_cartesian_product() -> None:
    """Fix 4: dual normal-category transitions produce full (member_A x member_T) product."""
    objs = {i: _make_obj(i) for i in (1, 2, 10, 11, 50, 60, 99)}
    cats = {
        50: CategoryDef(50, False, False, (1, 2), (0.0, 0.0)),
        60: CategoryDef(60, False, False, (10, 11), (0.0, 0.0)),
    }
    rev_cats = {1: [50], 2: [50], 10: [60], 11: [60]}
    authored = [
        TransitionRule(
            50, 60, 50, 99, 0, 0, 0.0, 0.0, False, False, False, False, False, False, 0, 1
        )
    ]
    bank = expand_transitions(authored, objs, cats, rev_cats)
    for a in (1, 2):
        for t in (10, 11):
            r = bank.get_trans(a, t, False, False)
            assert r is not None, f"Missing Cartesian pair ({a}, {t})"
            assert r.new_actor == a
            assert r.new_target == 99


def test_fix5_min_use_fraction_filtering_in_build_steps_and_last_use() -> None:
    """Fix 5: _build_steps and _LA/_LT enforce minUseFraction."""
    objs = expand_objects(
        {
            10: _make_obj(10, "Hammer", num_uses=5),
            20: _make_obj(20, "Anvil"),
            30: _make_obj(30, "Forged"),
            40: _make_obj(40, "BrokenHammer"),
        }
    )
    authored = [
        # Generic last-use for hammer
        TransitionRule(
            10, -1, 40, 0, 0, 0, 0.0, 0.0, False, False, False, False, True, False, 0, 1
        ),
        # Hammer + Anvil requires full hammer (actor_min_use_fraction=1.0)
        TransitionRule(
            10, 20, 10, 30, 0, 0, 1.0, 0.0, False, False, False, False, False, False, 0, 1
        ),
    ]
    bank = expand_transitions(authored, objs, {}, {})
    # Full hammer (10) works and decrements to dummy[3]
    full_r = bank.get_trans(10, 20, False, False)
    assert full_r is not None
    assert full_r.new_actor == objs[10].use_dummy_ids[-1]
    assert full_r.new_target == 30
    # None of the partially used dummies (1/5..4/5 < 1.0) may trigger
    for d in objs[10].use_dummy_ids:
        assert bank.get_trans(d, 20, False, False) is None


def test_fix6_la_lt_decrements_other_side_multi_use_durability() -> None:
    """Fix 6: _LT and _LA decrement multi-use durability on the opposite side."""
    objs = expand_objects(
        {
            10: _make_obj(10, "Pickaxe", num_uses=4, use_chance=0.5),
            20: _make_obj(20, "OreVein", num_uses=3),
            30: _make_obj(30, "EmptyVein"),
        }
    )
    authored = [
        TransitionRule(
            actor=10,
            target=20,
            new_actor=10,
            new_target=30,
            auto_decay_seconds=0,
            epoch_auto_decay=0,
            actor_min_use_fraction=0.0,
            target_min_use_fraction=0.0,
            reverse_use_actor=False,
            reverse_use_target=False,
            no_use_actor=False,
            no_use_target=False,
            last_use_actor=False,
            last_use_target=True,
            move=0,
            desired_move_dist=1,
        )
    ]
    bank = expand_transitions(authored, objs, {}, {})
    ore_last = objs[20].use_dummy_ids[0]
    pick_d = objs[10].use_dummy_ids

    r_full = bank.get_trans(10, ore_last, False, False)
    assert r_full is not None
    assert r_full.new_actor == pick_d[2]
    assert r_full.new_target == 30
    assert r_full.actor_change_chance == pytest.approx(0.5)
    assert r_full.new_actor_no_change == 10

    r_d1 = bank.get_trans(pick_d[1], ore_last, False, False)
    assert r_d1 is not None
    assert r_d1.new_actor == pick_d[0]
    assert r_d1.new_actor_no_change == pick_d[1]


def test_fix11_zero_num_uses_use_chance_does_not_pollute_transitions() -> None:
    """Fix 11: num_uses=0 with use_chance=0.0 must yield change_chance=1.0."""
    objs = expand_objects(
        {
            1: _make_obj(1, "SingleItem", num_uses=0, use_chance=0.0),
            2: _make_obj(2, "MultiTarget", num_uses=3, use_chance=0.5),
            3: _make_obj(3, "ResultItem"),
        }
    )
    authored = [
        TransitionRule(1, 2, 3, 2, 0, 0, 0.0, 0.0, False, False, False, False, False, False, 0, 1)
    ]
    bank = expand_transitions(authored, objs, {}, {})
    r = bank.get_trans(1, 2, False, False)
    assert r is not None
    assert r.actor_change_chance == pytest.approx(1.0)
    assert r.target_change_chance == pytest.approx(0.5)


def test_fix13_dead_single_use_last_use_rules_pruned() -> None:
    """Fix 13: dead legacy last_use rules on num_uses<=1 objects are pruned from bank."""
    objs = expand_objects(
        {1: _make_obj(1, "SingleA", num_uses=1), 2: _make_obj(2, "SingleT", num_uses=1)}
    )
    authored = [
        TransitionRule(1, 2, 0, 0, 0, 0, 0.0, 0.0, False, False, False, False, False, True, 0, 1)
    ]
    bank = expand_transitions(authored, objs, {}, {})
    assert bank.compact() == []


def test_real_data_parity_for_all_fixes() -> None:
    """Parity verification on read-only OneLifeData7 when present."""
    if not DATA_DIR.is_dir():
        pytest.skip("Local OneLifeData7 not available")

    obj_res = load_all_objects(DATA_DIR)
    authored_objs, _, obj_err = obj_res
    assert not obj_err
    cats, rev_cats, cat_err = load_all_categories(DATA_DIR)
    assert not cat_err
    authored_trans, tr_err = load_all_transitions(DATA_DIR)
    assert not tr_err
    allowlist = load_quirks_allowlist(ALLOWLIST_PATH)

    # Fix 13a: all 8 newly allowlisted truncated slotParent objects are covered
    assert not (obj_res.truncated_slot_parent_ids - allowlist.truncated_slot_parent_objects)

    # Fix 10: all 6 sports cars
    for car_id in (4673, 4683, 4692, 4701, 4710, 4720):
        assert authored_objs[car_id].tags.use_var_serial_numbers is True

    exp_objs = expand_objects(authored_objs)
    bank = expand_transitions(
        authored_trans,
        exp_objs,
        cats,
        rev_cats,
        allowed_legacy_last_use=allowlist.legacy_last_use_single_use_transitions,
    )
    rules = bank.compact()

    # Fix 11: zero polluted change_chance==0.0 transitions
    assert not any(r.actor_change_chance == 0.0 or r.target_change_chance == 0.0 for r in rules)

    # Fix 13b: only single-use non-permanent deadly weapon (actor, 0, LA=True, LT=False) PvP rules
    # may remain with last_use flags; all other _LA/_LT rules must be pruned.
    remaining_last_use = [r for r in rules if r.last_use_actor or r.last_use_target]
    for r in remaining_last_use:
        actor_obj = exp_objs.get(r.actor)
        assert r.last_use_actor is True
        assert r.last_use_target is False
        assert r.target == 0
        assert actor_obj is not None
        assert actor_obj.num_uses <= 1
        assert actor_obj.deadly_distance > 0
        assert not actor_obj.tags.permanent

    # Fix 3: key reverseUse + _LT full-state transitions exist
    for actor_id, target_id, expected_nt in (
        (-1, 3132, 3131),
        (33, 1096, 3963),
        (660, 672, 671),
        (126, 409, 125),
        (212, 411, 211),
        (2570, 2568, 2567),
        (1463, 1479, 1491),
        (1226, 2128, 2127),
        (1481, 1483, 2125),
        (900, 3810, 3861),
    ):
        tr = bank.get_trans(actor_id, target_id, False, False)
        assert tr is not None and tr.new_target == expected_nt

    # Fix 4: 40 dual-normal-category base recipes expanded
    for cat_a, cat_t in ((849, 903), (394, 783), (394, 2122), (1001, 998), (964, 853)):
        for a in cats[cat_a].object_ids:
            for t in cats[cat_t].object_ids:
                assert bank.get_trans(a, t, False, False) is not None

    # Fix 5: smithing hammer 441 minUseFraction=1.0
    for d in exp_objs[441].use_dummy_ids:
        assert bank.get_trans(d, 4131, False, False) is None
    assert bank.get_trans(441, 4131, False, False) is not None

    # Fix 6: steel pickaxe 684 decrements durability on last ore 944
    ore_last = exp_objs[944].use_dummy_ids[0]
    pick_full = bank.get_trans(684, ore_last, False, False)
    assert pick_full is not None and pick_full.new_actor == exp_objs[684].use_dummy_ids[-1]
