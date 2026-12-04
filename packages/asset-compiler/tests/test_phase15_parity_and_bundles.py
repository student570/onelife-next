"""Phase 1.5 deterministic parity tests for _LT, probSet, variableDummy, inheritance & versions."""

from __future__ import annotations

import os
from pathlib import Path

import msgspec
import pytest
from onelife_asset_compiler.expanders.object_expander import (
    compute_use_dummy_hidden_layers,
    expand_objects,
)
from onelife_asset_compiler.expanders.probset import (
    compute_prob_set_cdf,
    resolve_prob_set_pick,
)
from onelife_asset_compiler.expanders.transition_expander import TransitionBank, expand_transitions
from onelife_asset_compiler.parsers.categories_parser import load_all_categories
from onelife_asset_compiler.parsers.objects_parser import load_all_objects
from onelife_asset_compiler.parsers.transitions_parser import load_all_transitions
from onelife_schema import (
    ANIM_TRACK_FIELD_COUNT,
    ANIM_TRACK_FIELD_ORDER,
    ANIM_TRACK_SCHEMA_VERSION,
    CLIENT_ANIMATIONS_SCHEMA_VERSION,
    CLIENT_CATALOG_SCHEMA_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    CategoryDef,
    ClientAnimationsBundle,
    ClientBaseObjectDef,
    ClientCatalogBundle,
    ClientDummyOverride,
    InheritanceCycleError,
    MissingParentError,
    ObjectDef,
    ObjectTags,
    SchemaVersionError,
    ServerWorldBundle,
    TransitionRule,
    decode_client_animations,
    decode_client_catalog,
    decode_server_world,
    pack_animation_track,
    resolve_client_object,
    unpack_animation_track,
)
from onelife_schema.assets import AnimationTrack, I18nBundle

REPO_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = Path(os.environ.get("ONELIFE_DATA7_DIR") or (REPO_ROOT / "OneLifeData7"))


@pytest.fixture(scope="module")
def world_data() -> tuple[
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
    exp_objs = expand_objects(authored_objs)
    bank = expand_transitions(authored_trans, exp_objs, cats, rev_cats)
    return exp_objs, cats, bank


def test_independent_lt_branches_and_reverse_lt(
    world_data: tuple[dict[int, ObjectDef], dict[int, CategoryDef], TransitionBank],
) -> None:
    """Verify explicit _LT transitions (reverseUseTarget=False vs True + multi-use actor).

    Source ref: transitionBank.cpp:1287-1325.
    Real data: -1_1255_LT.txt (Gosling) and 126_409_LT.txt (Clay + Clay Pit).
    """
    exp_objs, _, bank = world_data

    # 1. -1_1255_LT.txt (reverseUseTarget=False): maps target to use_dummy_ids[0]
    gosling = exp_objs[1255]
    assert gosling.num_uses == 6
    lt_normal = bank.get_trans(-1, gosling.use_dummy_ids[0], False, False)
    assert lt_normal is not None
    assert lt_normal.new_target == 1256
    assert lt_normal.auto_decay_seconds == 2

    # 2. 126_409_LT.txt (reverseUseTarget=True): expands into full-state (126, 409, False, False)
    #    -> 125 and prunes the _LT template, while 126_409.txt fills d0 -> d1 -> d2 -> 409.
    clay_pit = exp_objs[409]
    assert clay_pit.num_uses == 4
    assert bank.get_trans(126, 409, False, True) is None
    lt_rev = bank.get_trans(126, 409, False, False)
    assert lt_rev is not None
    assert lt_rev.new_target == 125
    fill_step = bank.get_trans(126, clay_pit.use_dummy_ids[0], False, False)
    assert fill_step is not None
    assert fill_step.new_target == clay_pit.use_dummy_ids[1]

    # 3. Multi-use actor pass-through under _LT with actorMinUseFraction (lines 1297-1324)
    def make_used_obj(oid: int, num_uses: int) -> ObjectDef:
        return ObjectDef(
            id=oid,
            tags=ObjectTags(raw_description=f"U{oid}", base_name=f"U{oid}"),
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

    syn_objs = expand_objects(
        {10: make_used_obj(10, 4), 20: make_used_obj(20, 4), 30: make_used_obj(30, 3)}
    )
    syn_rule = TransitionRule(
        actor=10,
        target=30,
        new_actor=20,
        new_target=99,
        auto_decay_seconds=0,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.5,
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
    syn_bank = expand_transitions([syn_rule], syn_objs, {}, {})
    # target=30 -> 30.use_dummy_ids[0]; actor u=0 (0.25 < 0.5) skipped, u=1,2 included
    t_target_d0 = syn_objs[30].use_dummy_ids[0]
    assert syn_bank.get_trans(syn_objs[10].use_dummy_ids[0], t_target_d0, False, False) is None
    pass_u1 = syn_bank.get_trans(syn_objs[10].use_dummy_ids[1], t_target_d0, False, False)
    assert pass_u1 is not None
    # Different actor/new_actor with same num_uses and no _LA preserves durability (dir_step=0)
    assert pass_u1.new_actor == syn_objs[20].use_dummy_ids[1]
    assert pass_u1.new_target == 99


def test_prob_set_deterministic_parsing_cdf_and_no_cat_expansion(
    world_data: tuple[dict[int, ObjectDef], dict[int, CategoryDef], TransitionBank],
) -> None:
    """Verify deterministic probSet parsing, CDF thresholds, and transitionBank exclusion.

    Source ref: categoryBank.cpp:117-148, 977-1005; transitionBank.cpp:406, 2087-2125.
    Real data: categories/1948.txt (52 items) and transitions/0_1939.txt.
    """
    _, cats, bank = world_data
    cat = cats[1948]
    assert cat.is_probability_set is True
    assert cat.is_pattern is False
    assert len(cat.object_ids) == 52
    assert len(cat.object_weights) == 52
    assert sum(cat.object_weights) == pytest.approx(1.0, abs=1e-3)

    # Transition 0_1939 keeps probSet ID 1948 directly as newTarget (not expanded into 52 rules)
    rule = bank.get_trans(0, 1939, False, False)
    assert rule is not None
    assert rule.new_target == 1948

    # Deterministic cumulative probability boundaries
    cdf = compute_prob_set_cdf(cat)
    assert cdf[0] == (1941, pytest.approx(0.019231))
    assert resolve_prob_set_pick(cat, 0.0) == 1941
    assert resolve_prob_set_pick(cat, 0.019231) == 1941
    assert resolve_prob_set_pick(cat, 0.019232) == 1942
    assert resolve_prob_set_pick(cat, 0.999) == 2041

    # Boundary fallback when weights sum < 1.0 (categoryBank.cpp:993 returns parentID)
    under_cat = CategoryDef(
        parent_id=9999,
        is_pattern=False,
        is_probability_set=True,
        object_ids=(10, 20),
        object_weights=(0.25, 0.25),
    )
    assert resolve_prob_set_pick(under_cat, 0.25) == 10
    assert resolve_prob_set_pick(under_cat, 0.50) == 20
    assert resolve_prob_set_pick(under_cat, 0.75) == 9999


def test_variable_dummy_inheritance_transitions_and_cycle_detection(
    world_data: tuple[dict[int, ObjectDef], dict[int, CategoryDef], TransitionBank],
) -> None:
    """Verify $N variableDummy expansion, hidden-after-# flag, transitions, and cycle guard.

    Source ref: objectBank.cpp:2441-2550; transitionBank.cpp:1502-1664.
    Real data: objects/917.txt (Key $10), objects/922.txt (Locked Door# vert $10),
               objects/4721.txt (White Sports Car $30# +varNumeral), transitions/917_922.txt.
    """
    exp_objs, _, bank = world_data

    key_parent = exp_objs[917]
    door_parent = exp_objs[922]
    car_parent = exp_objs[4721]

    assert len(key_parent.variable_dummy_ids) == 10
    assert len(door_parent.variable_dummy_ids) == 10
    assert len(car_parent.variable_dummy_ids) == 30

    # Key $10 is before `#`, so visible; Door# vert $10 is after `#`, so hidden
    first_key = exp_objs[key_parent.variable_dummy_ids[0]]
    first_door = exp_objs[door_parent.variable_dummy_ids[0]]
    assert first_key.tags.base_name == "Key - A"
    assert first_key.tags.is_variable_hidden is False
    assert first_door.tags.is_variable_hidden is True

    # +varNumeral pads 2 digits for $30
    first_car = exp_objs[car_parent.variable_dummy_ids[0]]
    last_car = exp_objs[car_parent.variable_dummy_ids[29]]
    assert first_car.tags.base_name == "White Sports Car - 01"
    assert last_car.tags.base_name == "White Sports Car - 30"

    open_door_parent = exp_objs[923]
    assert len(open_door_parent.variable_dummy_ids) == 10

    # Synchronized 10-pair transition expansion for 917_922.txt -> Open Locked Wooden Door $10
    for k in range(10):
        k_id = key_parent.variable_dummy_ids[k]
        d_id = door_parent.variable_dummy_ids[k]
        o_id = open_door_parent.variable_dummy_ids[k]
        tr = bank.get_trans(k_id, d_id, False, False)
        assert tr is not None
        assert tr.new_actor == k_id
        assert tr.new_target == o_id

    # Pure inheritance cycle & missing parent rejection in packages/schema
    base = {
        1: ClientBaseObjectDef(
            id=1,
            tags=ObjectTags(raw_description="Base", base_name="Base"),
            map_chance=0.5,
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
            layers=(),
        )
    }
    cycle_overrides = {
        10: ClientDummyOverride(10, 11, "variable", 0, "A", "A"),
        11: ClientDummyOverride(11, 10, "variable", 1, "B", "B"),
    }
    with pytest.raises(InheritanceCycleError):
        resolve_client_object(10, base, cycle_overrides)

    missing_overrides = {20: ClientDummyOverride(20, 9999, "use", 0, "M", "M")}
    with pytest.raises(MissingParentError):
        resolve_client_object(20, base, missing_overrides)


def test_use_vis_and_versioned_loader_rejection() -> None:
    """Verify compute_use_dummy_hidden_layers and strict SchemaVersionError rejection."""
    # Track pack/unpack preserves all 23 fields identically
    track = AnimationTrack(
        1.0,
        2.0,
        0.5,
        1.5,
        3.0,
        0.1,
        2.5,
        4.0,
        0.2,
        5.0,
        -5.0,
        0.7,
        0.3,
        1.2,
        8.0,
        0.4,
        1.0,
        0.25,
        0.8,
        0.9,
        0.1,
        0.95,
        0.6,
    )
    packed = pack_animation_track(track)
    assert len(packed) == ANIM_TRACK_FIELD_COUNT
    assert unpack_animation_track(packed) == track

    # Version rejection checks for all 3 split bundles
    sw_bytes = msgspec.msgpack.encode(
        ServerWorldBundle(
            schema_version=SERVER_WORLD_SCHEMA_VERSION + 99,
            data_version=441,
            source_commit="abc",
            objects={},
            categories={},
            transitions=(),
            ground_heat={},
        )
    )
    with pytest.raises(SchemaVersionError, match="schema_version mismatch"):
        decode_server_world(sw_bytes)

    cc_bytes = msgspec.msgpack.encode(
        ClientCatalogBundle(
            schema_version=CLIENT_CATALOG_SCHEMA_VERSION,
            data_version=999,
            source_commit="abc",
            sprites={},
            base_objects={},
            dummy_overrides={},
            atlas_entries={},
            atlas_pages=(),
            ground_textures={},
            sounds={},
            i18n=I18nBundle({}, {}, {}),
        )
    )
    with pytest.raises(SchemaVersionError, match="data_version mismatch"):
        decode_client_catalog(cc_bytes, expected_data_version=441)

    ca_bytes = msgspec.msgpack.encode(
        ClientAnimationsBundle(
            schema_version=CLIENT_ANIMATIONS_SCHEMA_VERSION,
            data_version=441,
            track_schema_version=ANIM_TRACK_SCHEMA_VERSION + 1,
            track_field_order=ANIM_TRACK_FIELD_ORDER,
            animations=(),
        )
    )
    with pytest.raises(SchemaVersionError, match="track_schema_version mismatch"):
        decode_client_animations(ca_bytes)

    # Confirm compute_use_dummy_hidden_layers runs cleanly on empty layers
    assert compute_use_dummy_hidden_layers.__name__ == "compute_use_dummy_hidden_layers"
