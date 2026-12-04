"""Regression tests for R4 Track A (tech tree & survival asset-compiler fixes)."""

from __future__ import annotations

import os
from pathlib import Path

import msgspec
import pytest
from onelife_asset_compiler.expanders.object_expander import expand_objects
from onelife_asset_compiler.expanders.transition_expander import (
    TransitionBank,
    expand_transitions,
)
from onelife_asset_compiler.packers.bundle_writer import write_compiled_bundle
from onelife_asset_compiler.parsers.categories_parser import load_all_categories
from onelife_asset_compiler.parsers.objects_parser import load_all_objects, parse_tags
from onelife_asset_compiler.parsers.transitions_parser import load_all_transitions
from onelife_schema.assets import (
    CategoryDef,
    I18nBundle,
    ObjectDef,
    TransitionRule,
)
from onelife_schema.bundles import ServerWorldBundle

DATA7_DIR = Path(os.environ.get("ONELIFE_DATA7_DIR", "/data/OneLifeData7"))


def _make_obj(
    oid: int,
    *,
    desc: str | None = None,
    num_uses: int = 1,
    use_chance: float = 1.0,
) -> ObjectDef:
    raw = desc if desc is not None else f"Obj {oid}"
    tags = parse_tags(raw, floor_hugging=False)
    return ObjectDef(
        id=oid,
        tags=tags,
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
        use_chance=use_chance,
        layers=(),
    )


def _make_rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    last_use_actor: bool = False,
    last_use_target: bool = False,
    reverse_use_actor: bool = False,
    reverse_use_target: bool = False,
    no_use_actor: bool = False,
    no_use_target: bool = False,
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
        no_use_actor=no_use_actor,
        no_use_target=no_use_target,
        last_use_actor=last_use_actor,
        last_use_target=last_use_target,
        move=0,
        desired_move_dist=1,
    )


@pytest.fixture(scope="module")
def real_world() -> tuple[dict[int, ObjectDef], dict[int, CategoryDef], TransitionBank]:
    if not (DATA7_DIR / "objects").is_dir():
        pytest.skip(f"Real OneLifeData7 not available at {DATA7_DIR}")
    raw_objs, _, obj_errs = load_all_objects(DATA7_DIR)
    assert not obj_errs
    objects = expand_objects(raw_objs)
    cats, rev_cats, cat_errs = load_all_categories(DATA7_DIR)
    assert not cat_errs
    authored, tr_errs = load_all_transitions(DATA7_DIR)
    assert not tr_errs
    bank = expand_transitions(authored, objects, cats, rev_cats)
    return objects, cats, bank


# ---------------------------------------------------------------------------
# Fix 1: Different-object same-numUses transitions & generic_use _LA variants
# ---------------------------------------------------------------------------


def test_fix1_diff_obj_same_uses_without_last_use_preserves_durability() -> None:
    objs = expand_objects(
        {
            10: _make_obj(10, num_uses=5, use_chance=0.2),
            20: _make_obj(20, num_uses=5, use_chance=0.2),
            30: _make_obj(30, num_uses=1),
        }
    )
    bank = expand_transitions([_make_rule(30, 10, 30, 20)], objs, {}, {})

    # Base -> base with change_chance=1.0
    r_full = bank.get_trans(30, 10)
    assert r_full is not None
    assert r_full.new_target == 20
    assert r_full.target_change_chance == pytest.approx(1.0)

    # Every dummy[u] -> new_dummy[u] including dummy[0] (no broken chain)
    for u in range(4):
        r_u = bank.get_trans(30, objs[10].use_dummy_ids[u])
        assert r_u is not None
        assert r_u.new_target == objs[20].use_dummy_ids[u]
        assert r_u.target_change_chance == pytest.approx(1.0)


def test_fix1_diff_obj_same_uses_with_lt_still_decrements() -> None:
    objs = expand_objects(
        {
            10: _make_obj(10, num_uses=4, use_chance=0.25),
            20: _make_obj(20, num_uses=4, use_chance=0.25),
            30: _make_obj(30, num_uses=1),
            40: _make_obj(40, num_uses=1),
        }
    )
    rules = [
        _make_rule(30, 10, 30, 20),
        _make_rule(30, 10, 30, 40, last_use_target=True),
    ]
    bank = expand_transitions(rules, objs, {}, {})

    # Full steps down to dummy[2] with target_change_chance=0.25
    r_full = bank.get_trans(30, 10)
    assert r_full is not None
    assert r_full.new_target == objs[20].use_dummy_ids[2]
    assert r_full.target_change_chance == pytest.approx(0.25)

    # dummy[0] hits terminal rule -> 40, with no_change -> 20.dummy[0] (Fix 2)
    r_last = bank.get_trans(30, objs[10].use_dummy_ids[0])
    assert r_last is not None
    assert r_last.new_target == 40
    assert r_last.new_target_no_change == objs[20].use_dummy_ids[0]


def test_fix1_generic_use_la_applies_to_tool_variant_transition() -> None:
    objs = expand_objects(
        {
            100: _make_obj(100, num_uses=4, use_chance=0.1),  # Tool
            101: _make_obj(101, num_uses=4, use_chance=0.1),  # Vibrating Tool
            102: _make_obj(102, num_uses=1),  # Broken Tool
            200: _make_obj(200, num_uses=1),  # Target
            201: _make_obj(201, num_uses=1),  # New Target
        }
    )
    rules = [
        _make_rule(100, -1, 102, 0, last_use_actor=True),
        _make_rule(100, 200, 101, 201),
    ]
    bank = expand_transitions(rules, objs, {}, {})

    # Full tool decrements into vibrating tool dummy[2]
    r_full = bank.get_trans(100, 200)
    assert r_full is not None
    assert r_full.new_actor == objs[101].use_dummy_ids[2]
    assert r_full.actor_change_chance == pytest.approx(0.1)

    # Last use dummy[0] does not break chain; breaks into 102, no_change -> 101.dummy[0]
    r_last = bank.get_trans(objs[100].use_dummy_ids[0], 200)
    assert r_last is not None
    assert r_last.new_actor == 102
    assert r_last.new_target == 201
    assert r_last.new_actor_no_change == objs[101].use_dummy_ids[0]


def test_fix1_real_data_75_recipes_and_tool_variants(
    real_world: tuple[dict[int, ObjectDef], dict[int, CategoryDef], TransitionBank],
) -> None:
    objects, _, bank = real_world

    for actor_id, target_id, exp_new_target in (
        (467, 468, 469),
        (441, 906, 905),
        (612, 604, 609),
        (-1, 1779, 1632),
        (-1, 1789, 1747),
    ):
        t_d0 = objects[target_id].use_dummy_ids[0]
        nt_d0 = objects[exp_new_target].use_dummy_ids[0]
        rule = bank.get_trans(actor_id, t_d0)
        assert rule is not None, f"Missing dummy[0] transition for ({actor_id}, {target_id})"
        assert rule.new_target == nt_d0
        assert rule.target_change_chance == pytest.approx(1.0)

    # Tool variant last-use transitions
    for tool_id, target_id, broken_id in (
        (441, 4349, 858),
        (462, 4778, 858),
        (568, 1874, 862),
        (568, 1925, 862),
    ):
        a_d0 = objects[tool_id].use_dummy_ids[0]
        rule = bank.get_trans(a_d0, target_id)
        assert rule is not None, f"Missing last-use tool variant ({tool_id}.d0, {target_id})"
        assert rule.new_actor == broken_id


# ---------------------------------------------------------------------------
# Fix 2: Last-use new_target_no_change / new_actor_no_change resolution
# ---------------------------------------------------------------------------


def test_fix2_symmetric_la_and_lt_no_change_resolution() -> None:
    objs = expand_objects(
        {
            10: _make_obj(10, num_uses=5, use_chance=0.1),  # Actor A
            11: _make_obj(11, num_uses=5, use_chance=0.1),  # Actor A'
            12: _make_obj(12, num_uses=1),  # Actor depleted
            20: _make_obj(20, num_uses=5, use_chance=0.1),  # Target T
            21: _make_obj(21, num_uses=5, use_chance=0.1),  # Target T'
            22: _make_obj(22, num_uses=1),  # Target depleted
            30: _make_obj(30, num_uses=1),  # Plain
        }
    )
    rules = [
        # LT pair
        _make_rule(30, 20, 30, 21),
        _make_rule(30, 20, 30, 22, last_use_target=True),
        # LA pair
        _make_rule(10, 30, 11, 30),
        _make_rule(10, 30, 12, 30, last_use_actor=True),
    ]
    bank = expand_transitions(rules, objs, {}, {})

    lt_rule = bank.get_trans(30, objs[20].use_dummy_ids[0])
    assert lt_rule is not None
    assert lt_rule.new_target == 22
    assert lt_rule.new_target_no_change == objs[21].use_dummy_ids[0]

    la_rule = bank.get_trans(objs[10].use_dummy_ids[0], 30)
    assert la_rule is not None
    assert la_rule.new_actor == 12
    assert la_rule.new_actor_no_change == objs[11].use_dummy_ids[0]


def test_fix2_real_data_newcomen_pump_use1_no_change(
    real_world: tuple[dict[int, ObjectDef], dict[int, CategoryDef], TransitionBank],
) -> None:
    objects, _, bank = real_world
    wet_pump_d0 = objects[2234].use_dummy_ids[0]
    dry_pump_d0 = objects[3262].use_dummy_ids[0]
    assert wet_pump_d0 == 7007
    assert dry_pump_d0 == 7241

    r_pump = bank.get_trans(2302, wet_pump_d0)
    assert r_pump is not None
    assert r_pump.new_target == 3032
    assert r_pump.new_target_no_change == dry_pump_d0
    assert r_pump.target_change_chance == pytest.approx(0.1)


# ---------------------------------------------------------------------------
# Fix 3: Dual multi-use non-decrementing transitions include full-durability pairs
# ---------------------------------------------------------------------------


def test_fix3_dual_multi_use_branches_include_full_durability_pairs() -> None:
    objs = expand_objects(
        {
            10: _make_obj(10, num_uses=3),
            20: _make_obj(20, num_uses=4),
            30: _make_obj(30, num_uses=4),
            40: _make_obj(40, num_uses=3),
            50: _make_obj(50, num_uses=6),
        }
    )
    rules = [
        # Branch 1: target (20, uses=4) -> new_actor (30, uses=4), actor (10, uses=3)
        _make_rule(10, 20, 30, 0),
        # Branch 2: actor (10, uses=3) -> new_target (40, uses=3), target (50, uses=6)
        _make_rule(10, 50, 0, 40),
        # Branch 3: target (20, uses=4) -> new_target (50, uses=6), actor (10, uses=3)
        _make_rule(40, 20, 0, 50),
    ]
    bank = expand_transitions(rules, objs, {}, {})

    # Branch 1: (actor_dummy, full_target)
    b1 = bank.get_trans(objs[10].use_dummy_ids[0], 20)
    assert b1 is not None
    assert b1.new_actor == 30
    assert b1.new_target == 0

    # Branch 2: (full_actor, target_dummy)
    b2 = bank.get_trans(10, objs[50].use_dummy_ids[0])
    assert b2 is not None
    assert b2.new_actor == 0
    assert b2.new_target == 40

    # Branch 3: (actor_dummy, full_target)
    b3 = bank.get_trans(objs[40].use_dummy_ids[0], 20)
    assert b3 is not None
    assert b3.new_actor == 0
    assert b3.new_target == 50


def test_fix3_real_data_well_full_durability_pairs(
    real_world: tuple[dict[int, ObjectDef], dict[int, CategoryDef], TransitionBank],
) -> None:
    _, _, bank = real_world
    for a_id, t_id in ((6809, 1861), (5412, 662)):
        rule = bank.get_trans(a_id, t_id)
        assert rule is not None, f"Missing full-durability pair ({a_id}, {t_id})"
        assert rule.new_actor == 0
        assert rule.new_target == 4085


# ---------------------------------------------------------------------------
# Fix 4: Tech-tree tag parsing & bundle export
# ---------------------------------------------------------------------------


def test_fix4_tag_parsing_and_bundle_export(tmp_path: Path) -> None:
    t_hungry = parse_tags("Cut Stones - Hungry Work#just removed +hungryWork10", False)
    assert t_hungry.hungry_work_cost == 10
    assert t_hungry.can_fly is False
    assert t_hungry.use_on_contained is False
    assert t_hungry.cont_tags == ()

    t_plane = parse_tags("Running Crude Airplane# +fly", False)
    assert t_plane.can_fly is True
    assert t_plane.hungry_work_cost == 0

    t_table = parse_tags(
        "Lab Table# +contLabDish +contAnyTable +contLabDish +useOnContained +contFoodDish",
        False,
    )
    assert t_table.use_on_contained is True
    assert t_table.cont_tags == ("+contAnyTable", "+contFoodDish", "+contLabDish")

    # End-to-end bundle_writer export -> ServerWorldBundle round-trip
    obj_hungry = _make_obj(1, desc="Cut Stones# +hungryWork12")
    obj_plane = _make_obj(2, desc="Plane# +fly")
    obj_table = _make_obj(3, desc="Table# +contFoodDish +contAnyTable +useOnContained")
    objects = {1: obj_hungry, 2: obj_plane, 3: obj_table}

    write_compiled_bundle(
        tmp_path,
        data_version=1,
        source_commit="test",
        sprites={},
        authored_object_count=3,
        objects=objects,
        categories={},
        authored_transition_count=0,
        transitions=(),
        animations=(),
        atlas_entries={},
        atlas_pages=(),
        ground_textures={},
        ground_heat={},
        sounds={},
        i18n=I18nBundle(english_ui={}, chinese_ui={}, objects_chinese={}),
        quirks_applied=0,
    )
    bundle = msgspec.msgpack.decode(
        (tmp_path / "server_world.msgpack").read_bytes(), type=ServerWorldBundle
    )
    assert bundle.objects[1].hungry_work_cost == 12
    assert bundle.objects[2].can_fly is True
    assert bundle.objects[3].use_on_contained is True
    assert bundle.objects[3].cont_tags == ("+contAnyTable", "+contFoodDish")


def test_fix4_real_data_tech_tree_tags(
    real_world: tuple[dict[int, ObjectDef], dict[int, CategoryDef], TransitionBank],
    tmp_path: Path,
) -> None:
    objects, _, _ = real_world
    subset = {oid: objects[oid] for oid in (1853, 2698, 3371, 3894)}

    write_compiled_bundle(
        tmp_path,
        data_version=1,
        source_commit="test-real",
        sprites={},
        authored_object_count=len(subset),
        objects=subset,
        categories={},
        authored_transition_count=0,
        transitions=(),
        animations=(),
        atlas_entries={},
        atlas_pages=(),
        ground_textures={},
        ground_heat={},
        sounds={},
        i18n=I18nBundle(english_ui={}, chinese_ui={}, objects_chinese={}),
        quirks_applied=0,
    )
    bundle = msgspec.msgpack.decode(
        (tmp_path / "server_world.msgpack").read_bytes(), type=ServerWorldBundle
    )

    assert bundle.objects[1853].hungry_work_cost == 10
    assert bundle.objects[2698].can_fly is True

    table = bundle.objects[3371]
    assert table.use_on_contained is True
    assert table.cont_tags == ("+contAnyTable", "+contFoodDish")

    lab_table = bundle.objects[3894]
    assert lab_table.use_on_contained is True
    assert lab_table.cont_tags == ("+contAnyTable", "+contLabDish")
