"""Two-layer Golden test cases for Phase 2B-1 TransitionEngine & DecayTimingWheel.

Layer 1 (`GOLDEN_LAYER1_ENGINE_CONTRACTS`): Self-contained synthetic contract cases.
  `source_ref` cites ONLY real C++ source lines (`OneLife/server/...`, `OneLife/gameSource/...`)
  or `synthetic_fixture` — zero fabricated `OneLifeData7/transitions/*.txt` paths.
Layer 2 (`GOLDEN_LAYER2_REAL_ONELIFEDATA7`): Real data extracted from `../OneLifeData7`,
  verified by `test_real_onelife_data7_source_refs_verified` when `../OneLifeData7` is present.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.golden.schema import GoldenCase  # noqa: E402

# ---------------------------------------------------------------------------
# Layer 1: Engine Semantic Contracts (Self-Contained Synthetic Fixtures)
# ---------------------------------------------------------------------------
GOLDEN_LAYER1_ENGINE_CONTRACTS: tuple[GoldenCase, ...] = (
    GoldenCase(
        id="l1_exact_01_matched_pair",
        category="exact_transition",
        input={"actor": 34, "target": 101, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 34, "new_target": 102},
        source_ref="OneLife/gameSource/transitionBank.cpp:2021-2051",
    ),
    GoldenCase(
        id="l1_exact_02_unmatched_pair",
        category="exact_transition",
        input={"actor": 33, "target": 31, "rng_seed": 1},
        expected_output={"matched": False, "new_actor": 33, "new_target": 31},
        source_ref="OneLife/gameSource/transitionBank.cpp:2021-2051",
    ),
    GoldenCase(
        id="l1_sentinel_01_generic_ground_minus_one",
        category="sentinel_fallback",
        input={"actor": 403, "target": 0, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 401, "new_target": 402},
        source_ref="synthetic_fixture",
    ),
    GoldenCase(
        id="l1_sentinel_02_default_minus_two_with_held_actor",
        category="sentinel_fallback",
        input={"actor": 33, "target": 1101, "rng_seed": 1},
        expected_output={
            "matched": True,
            "new_actor": 33,
            "new_target": 1102,
            "is_default_trans": True,
        },
        source_ref="OneLife/server/server.cpp:27364",
    ),
    GoldenCase(
        id="l1_sentinel_03_default_minus_two_on_perm_empty_hand",
        category="sentinel_fallback",
        input={"actor": 0, "target": 1101, "rng_seed": 1},
        expected_output={
            "matched": True,
            "new_actor": 0,
            "new_target": 1102,
            "is_default_trans": True,
        },
        source_ref="OneLife/server/server.cpp:27350-27368",
    ),
    GoldenCase(
        id="l1_sentinel_04_default_minus_two_blocked_non_perm_empty_hand",
        category="sentinel_fallback",
        input={"actor": 0, "target": 1103, "rng_seed": 1},
        expected_output={"matched": False, "new_actor": 0, "new_target": 1103},
        source_ref="OneLife/server/server.cpp:27350-27353",
    ),
    GoldenCase(
        id="l1_sentinel_05_bare_hand_zero_fallback_when_new_actor_zero",
        category="sentinel_fallback",
        input={"actor": 33, "target": 1104, "rng_seed": 1},
        expected_output={
            "matched": True,
            "new_actor": 33,
            "new_target": 1105,
            "is_default_trans": True,
        },
        source_ref="OneLife/server/server.cpp:27369-27389",
    ),
    GoldenCase(
        id="l1_sentinel_06_bare_hand_zero_blocked_when_new_actor_nonzero",
        category="sentinel_fallback",
        input={"actor": 33, "target": 143, "rng_seed": 1},
        expected_output={"matched": False, "new_actor": 33, "new_target": 143},
        source_ref="OneLife/server/server.cpp:27385-27392",
    ),
    GoldenCase(
        id="l1_sentinel_07_bare_hand_zero_LT_fallback",
        category="sentinel_fallback",
        input={"actor": 33, "target": 1104, "last_use_target": True, "rng_seed": 1},
        expected_output={
            "matched": True,
            "new_actor": 33,
            "new_target": 1107,
            "is_default_trans": True,
        },
        source_ref="OneLife/server/server.cpp:27383",
    ),
    GoldenCase(
        id="l1_usedummy_01_actor_3_to_2",
        category="use_dummy",
        input={"actor": 1203, "target": 31, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 1202, "new_target": 0},
        source_ref="OneLife/gameSource/transitionBank.cpp:861-950",
    ),
    GoldenCase(
        id="l1_usedummy_02_actor_LA_flag",
        category="use_dummy",
        input={"actor": 1201, "target": 31, "last_use_actor": True, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 0, "new_target": 0},
        source_ref="OneLife/gameSource/transitionBank.cpp:2043-2046",
    ),
    GoldenCase(
        id="l1_usedummy_03_dual_last_use_falls_back_to_LA_first",
        category="use_dummy",
        input={
            "actor": 1201,
            "target": 31,
            "last_use_actor": True,
            "last_use_target": True,
            "rng_seed": 1,
        },
        expected_output={"matched": True, "new_actor": 0, "new_target": 0},
        source_ref="OneLife/gameSource/transitionBank.cpp:2043-2046",
    ),
    GoldenCase(
        id="l1_usedummy_04_dual_last_use_falls_back_to_LT_second",
        category="use_dummy",
        input={
            "actor": 0,
            "target": 1301,
            "last_use_actor": True,
            "last_use_target": True,
            "rng_seed": 1,
        },
        expected_output={"matched": True, "new_actor": 31, "new_target": 1399},
        source_ref="OneLife/gameSource/transitionBank.cpp:2043-2046",
    ),
    GoldenCase(
        id="l1_chance_01_actor_change_succeeds_low_roll",
        category="use_chance",
        input={"actor": 1601, "target": 33, "rng_seed": 7},
        expected_output={"matched": True, "new_actor": 1600, "new_target": 33},
        source_ref="OneLife/gameSource/transitionBank.cpp:2105-2111",
    ),
    GoldenCase(
        id="l1_chance_02_actor_no_change_high_roll",
        category="use_chance",
        input={"actor": 1601, "target": 33, "rng_seed": 42},
        expected_output={"matched": True, "new_actor": 1601, "new_target": 33},
        source_ref="OneLife/gameSource/transitionBank.cpp:2105-2111",
    ),
    GoldenCase(
        id="l1_chance_03_target_change_succeeds_low_roll",
        category="use_chance",
        input={"actor": 34, "target": 1602, "rng_seed": 7},
        expected_output={"matched": True, "new_actor": 34, "new_target": 1603},
        source_ref="OneLife/gameSource/transitionBank.cpp:2112-2118",
    ),
    GoldenCase(
        id="l1_chance_04_target_no_change_high_roll",
        category="use_chance",
        input={"actor": 34, "target": 1602, "rng_seed": 42},
        expected_output={"matched": True, "new_actor": 34, "new_target": 1602},
        source_ref="OneLife/gameSource/transitionBank.cpp:2112-2118",
    ),
    GoldenCase(
        id="l1_chance_05_zero_chance_never_passes_even_at_zero_rng",
        category="use_chance",
        input={"actor": 1604, "target": 33, "rng_seed": 0},
        expected_output={"matched": True, "new_actor": 1604, "new_target": 33},
        source_ref="OneLife/gameSource/transitionBank.cpp:2105-2111",
    ),
    GoldenCase(
        id="l1_probset_01_first_bin",
        category="prob_set",
        input={"cat_id": 9001, "rand_float": 0.1},
        expected_output={"picked_id": 31},
        source_ref="OneLife/gameSource/categoryBank.cpp:977-994",
    ),
    GoldenCase(
        id="l1_probset_02_boundary_equals_first_weight",
        category="prob_set",
        input={"cat_id": 9001, "rand_float": 0.25},
        expected_output={"picked_id": 31},
        source_ref="OneLife/gameSource/categoryBank.cpp:987",
    ),
    GoldenCase(
        id="l1_probset_03_second_bin",
        category="prob_set",
        input={"cat_id": 9001, "rand_float": 0.5},
        expected_output={"picked_id": 33},
        source_ref="OneLife/gameSource/categoryBank.cpp:985-989",
    ),
    GoldenCase(
        id="l1_probset_04_incomplete_weights_fallback_to_parent",
        category="prob_set",
        input={"cat_id": 9002, "rand_float": 0.85},
        expected_output={"picked_id": 9002},
        source_ref="OneLife/gameSource/categoryBank.cpp:992-993",
    ),
    GoldenCase(
        id="l1_age_01_baby_age_2_blocked_from_sharp_stone",
        category="age_gate",
        input={"obj_id": 34, "player_age": 2.0, "ground": False},
        expected_output={"can_pickup": False},
        source_ref="OneLife/gameSource/objectBank.cpp:6998-7010",
    ),
    GoldenCase(
        id="l1_age_02_held_permanent_transition_allowed_by_age",
        category="age_gate",
        input={"obj_id": 143, "player_age": 20.0, "ground": False},
        expected_output={"can_pickup": True},
        source_ref="OneLife/server/server.cpp:27165-27167",
    ),
    GoldenCase(
        id="l1_age_03_ground_permanent_blocked",
        category="age_gate",
        input={"obj_id": 143, "player_age": 25.0, "ground": True},
        expected_output={"can_pickup": False},
        source_ref="OneLife/server/server.cpp:27720",
    ),
    GoldenCase(
        id="l1_age_04_max_pickup_age_exceeded_blocked",
        category="age_gate",
        input={"obj_id": 1701, "player_age": 15.0, "ground": True},
        expected_output={"can_pickup": False},
        source_ref="OneLife/gameSource/objectBank.cpp:6998-7010",
    ),
    GoldenCase(
        id="l1_age_05_baby_blocked_from_new_actor_zero_action",
        category="age_gate",
        input={"actor": 0, "target": 1104, "player_age": 2.0, "rng_seed": 1},
        expected_output={"matched": False, "blocked_by_age": True},
        source_ref="OneLife/server/server.cpp:27486-27490",
    ),
    GoldenCase(
        id="l1_age_06_baby_blocked_from_default_minus_two_action",
        category="age_gate",
        input={"actor": 33, "target": 1101, "player_age": 1.5, "rng_seed": 1},
        expected_output={"matched": False, "blocked_by_age": True},
        source_ref="OneLife/server/server.cpp:27486-27490",
    ),
    GoldenCase(
        id="l1_decay_01_positive_seconds_literal",
        category="timing_wheel",
        input={"auto_decay_seconds": 10, "epoch_auto_decay": 0, "time_stretch": 1.0},
        expected_output={"duration_ms": 10000},
        source_ref="OneLife/server/server.cpp:6153",
    ),
    GoldenCase(
        id="l1_decay_02_epoch_auto_decay_scales_by_epoch",
        category="timing_wheel",
        input={
            "auto_decay_seconds": -2,
            "epoch_auto_decay": 2,
            "epoch_seconds": 3600,
            "time_stretch": 1.0,
        },
        expected_output={"duration_ms": 7200000},
        source_ref="OneLife/gameSource/transitionBank.cpp:3220-3221",
    ),
    GoldenCase(
        id="l1_decay_03_time_stretch_2x_accelerates",
        category="timing_wheel",
        input={"auto_decay_seconds": 10, "epoch_auto_decay": 0, "time_stretch": 2.0},
        expected_output={"duration_ms": 5000},
        source_ref="OneLife/server/server.cpp:30862",
    ),
    GoldenCase(
        id="l1_decay_04_time_stretch_0_5x_preserves",
        category="timing_wheel",
        input={"auto_decay_seconds": 10, "epoch_auto_decay": 0, "time_stretch": 0.5},
        expected_output={"duration_ms": 20000},
        source_ref="OneLife/server/map.cpp:8244",
    ),
    GoldenCase(
        id="l1_decay_05_chained_decay_1001_to_1002_to_1003",
        category="timing_wheel",
        input={"start_obj": 1001, "start_sec": 1000.0, "step_secs": [1009.0, 1010.0, 1030.0]},
        expected_output={"objs_at_steps": [1001, 1002, 1003]},
        source_ref="OneLife/server/server.cpp:13373-13384",
    ),
)

# ---------------------------------------------------------------------------
# Layer 2: Real OneLifeData7 Golden Regression (Verified Against ../OneLifeData7)
# ---------------------------------------------------------------------------
GOLDEN_LAYER2_REAL_ONELIFEDATA7: tuple[GoldenCase, ...] = (
    GoldenCase(
        id="l2_real_01_empty_hand_goose_pond_feather_0_143",
        category="exact_transition",
        input={"actor": 0, "target": 143, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 144, "new_target": 142},
        source_ref="OneLifeData7/transitions/0_143.txt",
    ),
    GoldenCase(
        id="l2_real_02_exact_1001_876",
        category="exact_transition",
        input={"actor": 1001, "target": 876, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 917, "new_target": 921},
        source_ref="OneLifeData7/transitions/1001_876.txt",
    ),
    GoldenCase(
        id="l2_real_03_exact_1001_877",
        category="exact_transition",
        input={"actor": 1001, "target": 877, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 917, "new_target": 922},
        source_ref="OneLifeData7/transitions/1001_877.txt",
    ),
    GoldenCase(
        id="l2_real_04_exact_1003_3076",
        category="exact_transition",
        input={"actor": 1003, "target": 3076, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 0, "new_target": 495},
        source_ref="OneLifeData7/transitions/1003_3076.txt",
    ),
    GoldenCase(
        id="l2_real_05_exact_1003_921",
        category="exact_transition",
        input={"actor": 1003, "target": 921, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 1000, "new_target": 876},
        source_ref="OneLifeData7/transitions/1003_921.txt",
    ),
    GoldenCase(
        id="l2_real_06_sentinel_generic_ground_1001_-1",
        category="sentinel_fallback",
        input={"actor": 1001, "target": 0, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 917, "new_target": 4058},
        source_ref="OneLifeData7/transitions/1001_-1.txt",
    ),
    GoldenCase(
        id="l2_real_07_sentinel_default_minus_two_141",
        category="sentinel_fallback",
        input={"actor": 33, "target": 141, "rng_seed": 1},
        expected_output={
            "matched": True,
            "new_actor": 33,
            "new_target": 143,
            "raw_new_actor": 0,
            "is_default_trans": True,
        },
        source_ref="OneLifeData7/transitions/-2_141.txt",
    ),
    GoldenCase(
        id="l2_real_08_sentinel_auto_decay_1006",
        category="sentinel_fallback",
        input={"decay_target": 1006},
        expected_output={"auto_decay_seconds": 1, "new_actor": 0, "new_target": 235},
        source_ref="OneLifeData7/transitions/-1_1006.txt",
    ),
    GoldenCase(
        id="l2_real_09_bare_hand_last_use_target_0_1033_LT",
        category="use_dummy",
        input={"actor": 0, "target": 1033, "last_use_target": True, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 1037, "new_target": 1034},
        source_ref="OneLifeData7/transitions/0_1033_LT.txt",
    ),
    GoldenCase(
        id="l2_real_10_last_use_actor_1126_3217_LA",
        category="use_dummy",
        input={"actor": 1126, "target": 3217, "last_use_actor": True, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 191, "new_target": 3218},
        source_ref="OneLifeData7/transitions/1126_3217_LA.txt",
    ),
    GoldenCase(
        id="l2_real_11_reverse_use_actor_1300_1287",
        category="use_dummy",
        input={"actor": 1300, "target": 1287, "rng_seed": 1},
        expected_output={
            "matched": True,
            "new_actor": 1300,
            "new_target": 4148,
            "reverse_use_actor": True,
        },
        source_ref="OneLifeData7/transitions/1300_1287.txt",
    ),
    GoldenCase(
        id="l2_real_12_reverse_use_target_-1_3128",
        category="sentinel_fallback",
        input={"decay_target": 3128},
        expected_output={
            "auto_decay_seconds": 2,
            "new_actor": 0,
            "new_target": 3132,
            "reverse_use_target": True,
        },
        source_ref="OneLifeData7/transitions/-1_3128.txt",
    ),
    GoldenCase(
        id="l2_real_13_use_chance_0_1070_prob_0_04",
        category="use_chance",
        input={"actor": 0, "target": 1070, "rng_seed": 1},
        expected_output={"matched": True, "new_actor": 455, "new_target": 1069},
        source_ref="OneLifeData7/transitions/0_1070.txt",
    ),
    GoldenCase(
        id="l2_real_14_use_chance_object_1070_metadata",
        category="use_chance_obj",
        input={"obj_id": 1070},
        expected_output={"num_uses": 5, "use_chance": 0.04},
        source_ref="OneLifeData7/objects/1070.txt",
    ),
    GoldenCase(
        id="l2_real_15_probset_1966_first_bin",
        category="prob_set",
        input={"cat_id": 1966, "rand_float": 0.1},
        expected_output={"picked_id": 1958},
        source_ref="OneLifeData7/categories/1966.txt",
    ),
    GoldenCase(
        id="l2_real_16_probset_1966_last_bin",
        category="prob_set",
        input={"cat_id": 1966, "rand_float": 0.99},
        expected_output={"picked_id": 1963},
        source_ref="OneLifeData7/categories/1966.txt",
    ),
    GoldenCase(
        id="l2_real_17_age_gate_812_min_14_blocked_at_10",
        category="age_gate",
        input={"obj_id": 812, "player_age": 10.0, "ground": True},
        expected_output={"can_pickup": False, "permanent": False, "min_pickup_age": 14},
        source_ref="OneLifeData7/objects/812.txt",
    ),
    GoldenCase(
        id="l2_real_18_permanent_2611_ground_blocked",
        category="age_gate",
        input={"obj_id": 2611, "player_age": 20.0, "ground": True},
        expected_output={"can_pickup": False, "permanent": True, "min_pickup_age": 3},
        source_ref="OneLifeData7/objects/2611.txt",
    ),
    GoldenCase(
        id="l2_real_19_epoch_decay_-1_1016",
        category="sentinel_fallback",
        input={"decay_target": 1016},
        expected_output={"auto_decay_seconds": -1, "new_actor": 0, "new_target": 1025},
        source_ref="OneLifeData7/transitions/-1_1016.txt",
    ),
    GoldenCase(
        id="l2_real_20_epoch_decay_chain_-1_1025",
        category="sentinel_fallback",
        input={"decay_target": 1025},
        expected_output={"auto_decay_seconds": -1, "new_actor": 0, "new_target": 1026},
        source_ref="OneLifeData7/transitions/-1_1025.txt",
    ),
)

GOLDEN_CASES_2B1: tuple[GoldenCase, ...] = (
    GOLDEN_LAYER1_ENGINE_CONTRACTS + GOLDEN_LAYER2_REAL_ONELIFEDATA7
)
