"""Phase 2C-3.5 Layer 1 Golden Cases: 80 explicit-constant Engine Semantic Contract cases.

`source_ref` cites ONLY real C++ source lines (`OneLife/server/...`) or `synthetic_fixture`.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.golden.schema import GoldenCase  # noqa: E402

_GuardSpec = tuple[str, int, int, int, float, float, bool, tuple[int, ...], tuple[int, ...], bool]
_StepSpec = tuple[int, int, int, int, int, int, float, float, float, bool, int, int]


def _phys_cases() -> tuple[GoldenCase, ...]:
    # Explicit hardcoded constants covering inflection points (-1, 0, 16, 40, 44, 45, 60, 65)
    cap_specs: tuple[tuple[float, int], ...] = (
        (-1.0, 4),
        (0.0, 4),
        (2.0, 6),
        (10.0, 14),
        (16.0, 20),
        (25.0, 20),
        (40.0, 20),
        (44.0, 20),
        (45.0, 19),
        (65.0, 4),
    )
    out: list[GoldenCase] = [
        GoldenCase(
            id=f"l1_phys_cap_{i:02d}_age_{int(age)}",
            category="physiology_capacity",
            input={"age": age},
            expected_output={"max_food": cap},
            source_ref="OneLife/server/server.cpp:4391-4411",
        )
        for i, (age, cap) in enumerate(cap_specs)
    ]
    temp_specs: tuple[tuple[float, float], ...] = (
        (0.0, 2.5),
        (0.1, 2.2),
        (0.25, 1.75),
        (0.4, 1.3),
        (0.5, 1.0),
        (0.6, 1.3),
        (0.75, 1.75),
        (0.85, 2.05),
        (0.95, 2.35),
        (1.0, 2.5),
    )
    out.extend(
        GoldenCase(
            id=f"l1_phys_temp_{i:02d}_t_{int(temp * 100)}",
            category="physiology_hunger_rate",
            input={"temperature": temp},
            expected_output={"hunger_mult": mult},
            source_ref="synthetic_fixture",
        )
        for i, (temp, mult) in enumerate(temp_specs)
    )
    return tuple(out)


def _container_cases() -> tuple[GoldenCase, ...]:
    # Explicit hardcoded stretched ETA constants (`now_ms + round((raw - now_ms) / stretch)`)
    stretch_specs: tuple[tuple[int, int, float, int], ...] = (
        (11_000, 1_000, 0.25, 41_000),
        (11_000, 1_000, 0.5, 21_000),
        (11_000, 1_000, 0.75, 14_333),
        (11_000, 1_000, 1.0, 11_000),
        (11_000, 1_000, 1.25, 9_000),
        (11_000, 1_000, 1.5, 7_667),
        (11_000, 1_000, 2.0, 6_000),
        (11_000, 1_000, 4.0, 3_500),
        (21_000, 1_000, 0.5, 41_000),
        (21_000, 1_000, 1.0, 21_000),
    )
    out: list[GoldenCase] = [
        GoldenCase(
            id=f"l1_cont_stretch_{i:02d}",
            category="container_stretch",
            input={"raw_eta_ms": raw, "now_ms": now, "slot_time_stretch": st},
            expected_output={"stretched_eta_ms": exp},
            source_ref="OneLife/server/map.cpp:8244,8387",
        )
        for i, (raw, now, st, exp) in enumerate(stretch_specs)
    ]
    guard_specs: tuple[_GuardSpec, ...] = (
        ("empty_slot_ok", 10, 20, 2, 1.0, 1.0, False, (), (), True),
        ("full_container_reject", 10, 20, 2, 1.0, 1.0, False, (20, 20), (), False),
        ("locked_container_reject", 10, 20, 2, 1.0, 1.0, True, (), (), False),
        ("oversize_item_reject", 10, 20, 2, 1.0, 2.0, False, (), (), False),
        ("zero_slots_reject", 10, 20, 0, 1.0, 1.0, False, (), (), False),
        ("non_containable_reject", 10, 20, 2, 1.0, 0.0, False, (), (), False),
        ("self_nesting_same_id_reject", 10, 10, 2, 1.0, 1.0, False, (), (), False),
        ("nonempty_held_container_nested_ok", 10, 11, 2, 1.0, 1.0, False, (), (20,), True),
        ("exact_fit_ok", 10, 20, 2, 2.0, 2.0, False, (), (), True),
        ("shrink_overflow_drop", 10, 20, 1, 1.0, 1.0, False, (20, 21), (), True),
    )
    for i, sp in enumerate(guard_specs):
        label, cid, iid, slots, slot_sz, item_sz, locked, cur, held_c, ok = sp
        cat = "container_shrink_overflow" if label == "shrink_overflow_drop" else "container_guard"
        exp_out: dict[str, object] = (
            {"allowed": ok, "kept": [20], "overflow": [21]}
            if cat == "container_shrink_overflow"
            else {"allowed": ok}
        )
        out.append(
            GoldenCase(
                id=f"l1_cont_guard_{i:02d}_{label}",
                category=cat,
                input={
                    "container_id": cid,
                    "item_id": iid,
                    "num_slots": slots,
                    "slot_size": slot_sz,
                    "item_size": item_sz,
                    "slots_locked": locked,
                    "contained": list(cur),
                    "held_contained": list(held_c),
                },
                expected_output=exp_out,
                source_ref="synthetic_fixture",
            )
        )
    return tuple(out)


def _social_cases() -> tuple[GoldenCase, ...]:
    bond_specs: tuple[tuple[str, dict[int, str], dict[int, str], str, int, int, bool], ...] = (
        ("lover_ok", {}, {}, "lover", 1, 2, True),
        ("lover_cap_1_reject", {3: "lover"}, {}, "lover", 1, 2, False),
        ("bestie_1_ok", {3: "bestie"}, {}, "bestie", 1, 2, True),
        ("bestie_cap_2_reject", {3: "bestie", 4: "bestie"}, {}, "bestie", 1, 2, False),
        ("bro_1_ok", {3: "bro"}, {}, "bro", 1, 2, True),
        ("bro_cap_2_reject", {3: "bro", 4: "bro"}, {}, "bro", 1, 2, False),
        ("family_1_ok", {3: "family"}, {}, "family", 1, 2, True),
        ("family_cap_2_reject", {3: "family", 4: "family"}, {}, "family", 1, 2, False),
        ("self_bond_reject", {}, {}, "bro", 1, 1, False),
        ("dup_bond_reject", {2: "lover"}, {1: "lover"}, "bro", 1, 2, False),
    )
    out: list[GoldenCase] = [
        GoldenCase(
            id=f"l1_soc_bond_{i:02d}_{label}",
            category="social_bond_cap",
            input={"a_bonds": ab, "b_bonds": bb, "bond_type": bt, "pa": pa, "pb": pb},
            expected_output={"allowed": ok},
            source_ref="synthetic_fixture",
        )
        for i, (label, ab, bb, bt, pa, pb, ok) in enumerate(bond_specs)
    ]
    mod_specs: tuple[tuple[str, dict[int, str], int, float, float], ...] = (
        ("none", {}, 0, 0.0, 0.0),
        ("1_family_near", {2: "family"}, 3, 0.08, 0.0),
        ("2_bestie_near", {2: "bestie", 3: "bestie"}, 4, 0.16, 0.0),
        ("3_mixed_near", {2: "bestie", 3: "bestie", 4: "family"}, 5, 0.24, 0.0),
        ("4_capped_25pct", {2: "bestie", 3: "bestie", 4: "family", 5: "family"}, 6, 0.25, 0.0),
        ("bro_speed_bonus", {2: "bro"}, 2, 0.08, 0.08),
        ("bro_out_of_range", {2: "bro"}, 9, 0.0, 0.0),
        ("lover_near", {2: "lover"}, 8, 0.08, 0.0),
        ("lover_far", {2: "lover"}, 12, 0.0, 0.0),
        ("bro_plus_family", {2: "bro", 3: "family"}, 1, 0.16, 0.08),
    )
    out.extend(
        GoldenCase(
            id=f"l1_soc_mod_{i:02d}_{label}",
            category="social_modifiers",
            input={"bonds": bonds, "peer_dist": dist},
            expected_output={"hunger_reduction": red, "speed_bonus": spd},
            source_ref="synthetic_fixture",
        )
        for i, (label, bonds, dist, red, spd) in enumerate(mod_specs)
    )
    return tuple(out)


def _movement_cases() -> tuple[GoldenCase, ...]:
    speed_specs: tuple[tuple[float, float, float], ...] = (
        (0.5, 0.0, 2.0),
        (0.65, 0.08, 2.808),
        (0.8, 0.0, 3.2),
        (0.95, 0.08, 4.104),
        (1.0, 0.0, 4.0),
        (1.0, 0.08, 4.32),
        (1.25, 0.0, 5.0),
        (1.5, 0.0, 6.0),
        (1.5, 0.08, 6.48),
        (2.0, 0.08, 8.64),
    )
    out: list[GoldenCase] = [
        GoldenCase(
            id=f"l1_move_speed_{i:02d}",
            category="movement_speed",
            input={"speed_mult": mult, "social_speed_bonus": bonus},
            expected_output={"tps": tps},
            source_ref="synthetic_fixture",
        )
        for i, (mult, bonus, tps) in enumerate(speed_specs)
    ]
    # Includes bro +8% critical boundary & Euclidean diagonal check
    step_specs: tuple[_StepSpec, ...] = (
        (0, 0, 4, 0, 1000, 0, 8.0, 1.0, 0.0, True, 4, 0),
        (0, 0, 8, 0, 1000, 0, 8.0, 1.0, 0.0, True, 8, 0),
        (0, 0, 9, 0, 1000, 0, 8.0, 1.0, 0.0, False, 0, 0),
        (0, 0, 6, 6, 1000, 0, 8.0, 1.0, 0.0, False, 0, 0),
        (4, 0, 8, 0, 2000, 1000, 0.0, 1.0, 0.0, True, 8, 0),
        (4, 0, 9, 0, 2000, 1000, 0.0, 1.0, 0.0, False, 4, 0),
        (0, 0, 3, 3, 2000, 1000, 0.0, 1.0, 0.0, False, 0, 0),
        (0, 0, 3, 3, 2000, 1000, 0.0, 1.0, 0.08, True, 3, 3),
        (0, 0, 4, 4, 2000, 1000, 4.0, 1.0, 0.08, True, 4, 4),
        (0, 0, 0, -5, 1500, 1000, 0.0, 1.0, 0.0, False, 0, 0),
    )
    for i, sp in enumerate(step_specs):
        cx, cy, tx, ty, now_ms, last_ms, bdg, mult, bon, ok, ex, ey = sp
        out.append(
            GoldenCase(
                id=f"l1_move_step_{i:02d}",
                category="movement_step",
                input={
                    "cur_x": cx,
                    "cur_y": cy,
                    "target_x": tx,
                    "target_y": ty,
                    "now_ms": now_ms,
                    "last_move_ms": last_ms,
                    "budget": bdg,
                    "speed_mult": mult,
                    "social_bonus": bon,
                },
                expected_output={"allowed": ok, "new_x": ex, "new_y": ey},
                source_ref="synthetic_fixture",
            )
        )
    return tuple(out)


GOLDEN_2C3_LAYER1_CASES: tuple[GoldenCase, ...] = (
    _phys_cases() + _container_cases() + _social_cases() + _movement_cases()
)
