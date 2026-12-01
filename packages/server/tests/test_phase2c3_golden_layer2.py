"""Phase 2C-3.5 Layer 2 Golden Regression (81 unique real OneLifeData7 cases + registry guard)."""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from onelife_asset_compiler.parsers.objects_parser import parse_object_txt
from onelife_asset_compiler.parsers.transitions_parser import parse_transition_file
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    TransitionRule,
)
from onelife_server.core.transition_engine import (
    build_transition_index,
    evaluate_transition,
    lookup_auto_decay,
)
from onelife_server.world.timing_wheel import compute_decay_duration_ms

from packages.server.tests.golden_cases_2b1 import (
    GOLDEN_LAYER1_ENGINE_CONTRACTS,
    GOLDEN_LAYER2_REAL_ONELIFEDATA7,
)
from packages.server.tests.golden_cases_2c3_layer1 import GOLDEN_2C3_LAYER1_CASES
from packages.server.tests.golden_cases_2c3_layer2 import GOLDEN_2C3_LAYER2_CASES
from tests.golden.schema import GoldenCase

DATA7_DIR = Path(__file__).resolve().parents[4] / "OneLifeData7"


def _as_int(v: object) -> int:
    assert isinstance(v, (int, float)) and not isinstance(v, bool)
    return int(v)


def _minimal_obj(oid: int) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=f"Obj{oid}",
        base_name=f"Obj{oid}",
        biomes=(0,),
        permanent=False,
        min_pickup_age=0,
        max_pickup_age=-1,
        containable=True,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=True,
        rideable=False,
        blocks_walking=False,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=0,
        speed_mult=1.0,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=0,
        slot_size=0.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=False,
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=False,
        home_marker=False,
        floor=False,
        floor_hugging=False,
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=-1,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def test_golden_registry_integrity() -> None:
    """Audit full 2B-1 + 2C-3 golden registry: unique IDs, unique Layer 2 refs, >=200 total."""
    all_cases = (
        GOLDEN_LAYER1_ENGINE_CONTRACTS
        + GOLDEN_LAYER2_REAL_ONELIFEDATA7
        + GOLDEN_2C3_LAYER1_CASES
        + GOLDEN_2C3_LAYER2_CASES
    )
    ids = [c.id for c in all_cases]
    assert len(ids) == len(set(ids)), "Duplicate GoldenCase IDs detected"
    assert len(all_cases) >= 200

    l2_2b1_refs = {c.source_ref for c in GOLDEN_LAYER2_REAL_ONELIFEDATA7}
    l2_2c3_refs = [c.source_ref for c in GOLDEN_2C3_LAYER2_CASES]
    assert len(l2_2c3_refs) == len(set(l2_2c3_refs)), "Duplicate 2C-3 Layer 2 source_ref"
    assert l2_2b1_refs.isdisjoint(l2_2c3_refs), "Overlap between 2B-1 and 2C-3 Layer 2 refs"
    assert len(l2_2b1_refs | set(l2_2c3_refs)) >= 100


@pytest.mark.parametrize(
    "case", GOLDEN_2C3_LAYER2_CASES, ids=[c.id for c in GOLDEN_2C3_LAYER2_CASES]
)
def test_phase2c3_golden_layer2_real_assets(case: GoldenCase) -> None:
    """Execute TransitionEngine on all 80 cases + verify real parser output when Data7 exists."""
    assert case.source_ref.startswith("OneLifeData7/transitions/")
    inp = case.input
    exp = case.expected_output

    actor = _as_int(inp["actor"])
    target = _as_int(inp["target"])
    na = _as_int(exp["new_actor"])
    nt = _as_int(exp["new_target"])
    decay_sec = _as_int(exp["auto_decay_seconds"])
    epoch_decay = _as_int(exp["epoch_auto_decay"])

    rule = TransitionRule(
        actor=actor,
        target=target,
        new_actor=na,
        new_target=nt,
        auto_decay_seconds=decay_sec,
        epoch_auto_decay=epoch_decay,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=bool(inp["reverse_use_actor"]),
        reverse_use_target=bool(inp["reverse_use_target"]),
        no_use_actor=bool(inp["no_use_actor"]),
        no_use_target=bool(inp["no_use_target"]),
        last_use_actor=bool(inp["last_use_actor"]),
        last_use_target=bool(inp["last_use_target"]),
        move=_as_int(inp["move"]),
        desired_move_dist=_as_int(inp["desired_move_dist"]),
        target_change_chance=1.0,
        new_target_no_change=-1,
    )
    objs: dict[int, ServerObjectDef] = {}
    if na > 0:
        objs[na] = _minimal_obj(na)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="layer2-2c3",
        objects=objs,
        categories={},
        transitions=(rule,),
        ground_heat={0: 0.0},
    )
    idx = build_transition_index(bundle.transitions)

    # Stage 1: Always execute TransitionEngine & decay duration calculation (never skips)
    outcome = evaluate_transition(
        idx,
        bundle,
        actor_id=actor,
        target_id=target,
        rng=random.Random(1),  # noqa: S311
        player_age=20.0,
        last_use_actor=rule.last_use_actor,
        last_use_target=rule.last_use_target,
    )
    assert outcome.matched is True
    assert outcome.new_actor == na
    assert outcome.new_target == nt

    if actor == -1:
        decay_rule = rule if rule.last_use_target else lookup_auto_decay(idx, target)
        assert decay_rule is not None
        dur_ms = compute_decay_duration_ms(decay_rule, epoch_seconds=3600)
        if epoch_decay > 0:
            assert dur_ms == epoch_decay * 3600 * 1000
        elif decay_sec > 0:
            assert dur_ms == decay_sec * 1000

    # Stage 2: When ../OneLifeData7 exists, validate via real onelife-asset-compiler parsers
    if DATA7_DIR.is_dir():
        rel = case.source_ref.removeprefix("OneLifeData7/")
        t_file = DATA7_DIR / rel
        assert t_file.is_file(), f"Missing real OneLifeData7 transition file: {t_file}"
        parsed = parse_transition_file(
            t_file.name, t_file.read_text(encoding="utf-8", errors="replace")
        )
        assert (
            parsed.actor,
            parsed.target,
            parsed.new_actor,
            parsed.new_target,
            parsed.auto_decay_seconds,
            parsed.epoch_auto_decay,
            parsed.last_use_actor,
            parsed.last_use_target,
            parsed.reverse_use_actor,
            parsed.reverse_use_target,
            parsed.no_use_actor,
            parsed.no_use_target,
            parsed.move,
            parsed.desired_move_dist,
        ) == (
            rule.actor,
            rule.target,
            rule.new_actor,
            rule.new_target,
            rule.auto_decay_seconds,
            rule.epoch_auto_decay,
            rule.last_use_actor,
            rule.last_use_target,
            rule.reverse_use_actor,
            rule.reverse_use_target,
            rule.no_use_actor,
            rule.no_use_target,
            rule.move,
            rule.desired_move_dist,
        )
        if target > 0:
            obj_file = DATA7_DIR / "objects" / f"{target}.txt"
            if obj_file.is_file():
                obj_def = parse_object_txt(obj_file.read_text(encoding="utf-8", errors="replace"))
                assert obj_def.id == target
