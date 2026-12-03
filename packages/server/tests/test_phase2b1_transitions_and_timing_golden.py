"""Phase 2B-1.5 golden suite schema, traceability, and parametrized execution tests."""

from __future__ import annotations

import random
from pathlib import Path
from typing import cast

import pytest
from onelife_server.core.transition_engine import (
    build_transition_index,
    can_pickup_age,
    can_pickup_ground_object,
    evaluate_transition,
    lookup_auto_decay,
    pick_from_prob_set,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import compute_decay_duration_ms

from packages.server.tests.golden_cases_2b1 import (
    GOLDEN_CASES_2B1,
    GOLDEN_LAYER1_ENGINE_CONTRACTS,
    GOLDEN_LAYER2_REAL_ONELIFEDATA7,
)
from packages.server.tests.test_phase2b1_transitions_and_timing_helpers import (
    EXTERNAL_DATA_DIR,
)
from packages.server.tests.test_phase2b1_transitions_and_timing_helpers import (
    build_golden_world as _build_golden_world,
)
from packages.server.tests.test_phase2b1_transitions_and_timing_helpers import (
    make_tr as _tr,
)
from tests.golden.schema import GoldenCase, GoldenSuite


def test_golden_suite_schema_and_count() -> None:
    """Verify two-layer golden suite has >= 50 cases and strict source_ref hygiene."""
    assert len(GOLDEN_CASES_2B1) >= 50
    suite = GoldenSuite(schema_version=1, data_version=441, cases=GOLDEN_CASES_2B1)
    assert len(suite.cases) == len(GOLDEN_CASES_2B1)
    ids = [c.id for c in suite.cases]
    assert len(set(ids)) == len(ids)

    for case in GOLDEN_LAYER1_ENGINE_CONTRACTS:
        assert not case.source_ref.startswith("OneLifeData7/")
        assert case.source_ref == "synthetic_fixture" or case.source_ref.startswith("OneLife/")
    for case in GOLDEN_LAYER2_REAL_ONELIFEDATA7:
        assert case.source_ref.startswith("OneLifeData7/")


def test_real_onelife_data7_source_refs_verified() -> None:
    """Anti-fake traceability: verify every OneLifeData7/* source_ref exists & matches."""
    if not EXTERNAL_DATA_DIR.is_dir():
        return
    for case in GOLDEN_CASES_2B1:
        if not case.source_ref.startswith("OneLifeData7/"):
            continue
        rel = case.source_ref.removeprefix("OneLifeData7/")
        target_path = EXTERNAL_DATA_DIR / rel
        assert target_path.is_file(), f"Missing real asset file: {target_path}"
        exp = case.expected_output
        text = target_path.read_text(encoding="utf-8")

        if rel.startswith("transitions/"):
            fields = text.strip().split()
            exp_actor = int(exp.get("raw_new_actor", exp["new_actor"]))  # type: ignore[arg-type]
            assert int(fields[0]) == exp_actor, f"{rel}: actor mismatch"
            assert int(fields[1]) == int(exp["new_target"]), f"{rel}: target mismatch"  # type: ignore[arg-type]
            if "auto_decay_seconds" in exp:
                assert int(fields[2]) == int(exp["auto_decay_seconds"])  # type: ignore[arg-type]
            if "reverse_use_actor" in exp:
                assert (fields[5] == "1") is bool(exp["reverse_use_actor"])
            if "reverse_use_target" in exp:
                assert (fields[6] == "1") is bool(exp["reverse_use_target"])
        elif rel.startswith("categories/"):
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            assert "probSet" in lines
            ids = [int(ln.split()[0]) for ln in lines[3:]]
            assert int(exp["picked_id"]) in ids  # type: ignore[arg-type]
        elif rel.startswith("objects/"):
            if "num_uses" in exp:
                assert f"numUses={exp['num_uses']},{exp['use_chance']:.6f}" in text
            if "permanent" in exp:
                perm_i = 1 if exp["permanent"] else 0
                assert f"permanent={perm_i},minPickupAge={exp['min_pickup_age']}" in text


@pytest.mark.parametrize("case", GOLDEN_CASES_2B1, ids=[c.id for c in GOLDEN_CASES_2B1])
def test_golden_case_execution(case: GoldenCase, tmp_path: Path) -> None:
    world = _build_golden_world()
    index = build_transition_index(world.transitions)
    inp = case.input
    exp = case.expected_output

    if case.category in ("exact_transition", "sentinel_fallback", "use_dummy", "use_chance"):
        if "decay_target" in inp:
            rule = lookup_auto_decay(index, int(inp["decay_target"]))  # type: ignore[arg-type]
            assert rule is not None
            assert rule.auto_decay_seconds == exp["auto_decay_seconds"]
            assert rule.new_target == exp["new_target"]
            return

        rng = random.Random(int(inp.get("rng_seed", 1)))  # type: ignore[arg-type]  # noqa: S311
        out = evaluate_transition(
            index,
            world,
            actor_id=int(inp["actor"]),  # type: ignore[arg-type]
            target_id=int(inp["target"]),  # type: ignore[arg-type]
            rng=rng,
            last_use_actor=bool(inp.get("last_use_actor", False)),
            last_use_target=bool(inp.get("last_use_target", False)),
        )
        assert out.matched is exp["matched"]
        assert out.new_actor == exp["new_actor"]
        assert out.new_target == exp["new_target"]
        if "is_default_trans" in exp:
            assert out.is_default_trans is exp["is_default_trans"]
        return

    if case.category == "use_chance_obj":
        obj_def = world.objects[int(inp["obj_id"])]  # type: ignore[arg-type]
        assert obj_def.num_uses == exp["num_uses"]
        assert obj_def.use_chance == pytest.approx(float(exp["use_chance"]))  # type: ignore[arg-type]
        return

    if case.category == "prob_set":
        picked = pick_from_prob_set(
            int(inp["cat_id"]),  # type: ignore[arg-type]
            world.categories,
            float(inp["rand_float"]),  # type: ignore[arg-type]
        )
        assert picked == exp["picked_id"]
        return

    if case.category == "age_gate":
        if "obj_id" in inp:
            oid = int(inp["obj_id"])  # type: ignore[arg-type]
            age = float(inp["player_age"])  # type: ignore[arg-type]
            ok = (
                can_pickup_ground_object(oid, age, world.objects)
                if bool(inp.get("ground", True))
                else can_pickup_age(oid, age, world.objects)
            )
            assert ok is exp["can_pickup"]
        else:
            out = evaluate_transition(
                index,
                world,
                actor_id=int(inp["actor"]),  # type: ignore[arg-type]
                target_id=int(inp["target"]),  # type: ignore[arg-type]
                rng=random.Random(int(inp.get("rng_seed", 1))),  # type: ignore[arg-type]  # noqa: S311
                player_age=float(inp["player_age"]),  # type: ignore[arg-type]
            )
            assert out.matched is exp["matched"]
            assert out.blocked_by_age is exp["blocked_by_age"]
        return

    if case.category == "timing_wheel":
        if "duration_ms" in exp:
            rule = _tr(
                -1,
                1,
                0,
                2,
                auto_decay_seconds=int(inp["auto_decay_seconds"]),  # type: ignore[arg-type]
                epoch_auto_decay=int(inp["epoch_auto_decay"]),  # type: ignore[arg-type]
            )
            dur = compute_decay_duration_ms(
                rule,
                epoch_seconds=int(inp.get("epoch_seconds", 3600)),  # type: ignore[arg-type]
                time_stretch=float(inp.get("time_stretch", 1.0)),  # type: ignore[arg-type]
            )
            assert dur == exp["duration_ms"]
            return

        worker = PersistenceWorker(tmp_path / f"{case.id}.sqlite", flush_interval_sec=5.0)
        persisted = worker.start()
        try:
            clk = [float(inp["start_sec"])]  # type: ignore[arg-type]
            engine = TickEngine(
                world_bundle=world,
                persistence=worker,
                persisted_chunks=persisted,
                clock_fn=lambda: clk[0],
            )
            engine.schedule_tile_with_decay(8, 8, int(inp["start_obj"]))  # type: ignore[arg-type]
            observed: list[int] = []
            ts_list = cast(list[float | int], inp["step_secs"])
            for ts in ts_list:
                clk[0] = float(ts)
                engine.step_once()
                observed.append(engine.grid.get_tile(8, 8).object_id)
            assert observed == exp["objs_at_steps"]
        finally:
            worker.shutdown_and_flush()
        return

    pytest.fail(f"Unknown golden category: {case.category}")
