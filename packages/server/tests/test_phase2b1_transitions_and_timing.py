"""Phase 2B-1.5 tests: Two-layer Golden Cases, Anti-Fake Traceability, TimingWheel compaction."""

from __future__ import annotations

import random
import sys
from pathlib import Path
from typing import cast

import pytest
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    CategoryDef,
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
)
from onelife_server.core.transition_engine import (
    build_transition_index,
    can_pickup_age,
    can_pickup_ground_object,
    evaluate_transition,
    lookup_auto_decay,
    pick_from_prob_set,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import TileState
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel, compute_decay_duration_ms

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[2]
EXTERNAL_DATA_DIR = REPO_ROOT.parent / "OneLifeData7"
for _p in (str(REPO_ROOT), str(TESTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from golden_cases_2b1 import (  # type: ignore[import-not-found]  # noqa: E402
    GOLDEN_CASES_2B1,
    GOLDEN_LAYER1_ENGINE_CONTRACTS,
    GOLDEN_LAYER2_REAL_ONELIFEDATA7,
)

from tests.golden.schema import GoldenCase, GoldenSuite  # noqa: E402


def _obj(
    oid: int,
    name: str,
    *,
    permanent: bool = False,
    min_pickup_age: int = 3,
    max_pickup_age: int = -1,
    num_slots: int = 0,
    num_uses: int = 1,
    use_chance: float = 1.0,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=permanent,
        min_pickup_age=min_pickup_age,
        max_pickup_age=max_pickup_age,
        containable=not permanent,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=not permanent,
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
        num_slots=num_slots,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=num_uses,
        use_chance=use_chance,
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


def _tr(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
    epoch_auto_decay: int = 0,
    last_use_actor: bool = False,
    last_use_target: bool = False,
    actor_change_chance: float = 1.0,
    target_change_chance: float = 1.0,
    new_actor_no_change: int = -1,
    new_target_no_change: int = -1,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=auto_decay_seconds,
        epoch_auto_decay=epoch_auto_decay,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=last_use_actor,
        last_use_target=last_use_target,
        move=0,
        desired_move_dist=0,
        actor_change_chance=actor_change_chance,
        target_change_chance=target_change_chance,
        new_actor_no_change=new_actor_no_change,
        new_target_no_change=new_target_no_change,
    )


def _build_golden_world() -> ServerWorldBundle:
    objects = {
        31: _obj(31, "Wild Gooseberry", min_pickup_age=3),
        33: _obj(33, "Stone", min_pickup_age=3),
        34: _obj(34, "Sharp Stone", min_pickup_age=3),
        101: _obj(101, "Branch"),
        102: _obj(102, "Kindling"),
        141: _obj(141, "Domestic Gooseberry Bush", permanent=True),
        142: _obj(142, "Empty Gooseberry Bush", permanent=True),
        143: _obj(143, "Berry Bush", permanent=True),
        144: _obj(144, "Wild Gooseberry"),
        191: _obj(191, "Empty Bowl"),
        235: _obj(235, "Decayed Target", permanent=True),
        401: _obj(401, "Basket"),
        402: _obj(402, "Fertile Soil", permanent=True),
        403: _obj(403, "Basket of Soil"),
        455: _obj(455, "Object 455"),
        495: _obj(495, "Object 495", permanent=True),
        812: _obj(812, "Sword", permanent=False, min_pickup_age=14),
        876: _obj(876, "Target 876", permanent=True),
        877: _obj(877, "Target 877", permanent=True),
        917: _obj(917, "Actor 917"),
        921: _obj(921, "Target 921", permanent=True),
        922: _obj(922, "Target 922", permanent=True),
        1000: _obj(1000, "Actor 1000"),
        1001: _obj(1001, "Hot Coal", permanent=True),
        1002: _obj(1002, "Warm Coal", permanent=True),
        1003: _obj(1003, "Cold Ash", permanent=True),
        1006: _obj(1006, "Decay 1006", permanent=True),
        1016: _obj(1016, "Epoch 1016", permanent=True),
        1025: _obj(1025, "Epoch 1025", permanent=True),
        1026: _obj(1026, "Epoch 1026", permanent=True),
        1033: _obj(1033, "Target 1033", permanent=True),
        1034: _obj(1034, "Target 1034", permanent=True),
        1037: _obj(1037, "Actor 1037"),
        1069: _obj(1069, "Target 1069", permanent=True),
        1070: _obj(1070, "Target 1070", permanent=True, num_uses=5, use_chance=0.04),
        1101: _obj(1101, "Signpost", permanent=True),
        1102: _obj(1102, "Signpost Turned", permanent=True),
        1103: _obj(1103, "Loose Rock"),
        1104: _obj(1104, "Lever", permanent=True),
        1105: _obj(1105, "Lever Pulled", permanent=True),
        1107: _obj(1107, "Lever Last Use", permanent=True),
        1126: _obj(1126, "Actor 1126"),
        1200: _obj(1200, "Axe Empty"),
        1201: _obj(1201, "Axe_1"),
        1202: _obj(1202, "Axe_2"),
        1203: _obj(1203, "Axe_3"),
        1287: _obj(1287, "Target 1287", permanent=True),
        1300: _obj(1300, "Actor 1300"),
        1301: _obj(1301, "Bush_1", permanent=True),
        1399: _obj(1399, "Dead Bush", permanent=True),
        1600: _obj(1600, "Broken Flint"),
        1601: _obj(1601, "Chipped Flint"),
        1602: _obj(1602, "Fragile Pot", permanent=True),
        1603: _obj(1603, "Cracked Pot", permanent=True),
        1604: _obj(1604, "Indestructible Tool"),
        1701: _obj(1701, "Tiny Toy", min_pickup_age=3, max_pickup_age=12),
        2611: _obj(2611, "Permanent 2611", permanent=True, min_pickup_age=3),
        3076: _obj(3076, "Target 3076", permanent=True),
        3128: _obj(3128, "Target 3128", permanent=True),
        3132: _obj(3132, "Target 3132", permanent=True),
        3217: _obj(3217, "Target 3217", permanent=True),
        3218: _obj(3218, "Target 3218", permanent=True),
        4058: _obj(4058, "Ground 4058", permanent=True),
        4148: _obj(4148, "Target 4148", permanent=True),
    }
    categories = {
        1: CategoryDef(1, False, False, (31,), (0.0,)),
        1966: CategoryDef(
            1966,
            False,
            True,
            (1958, 1959, 1960, 1961, 1962, 1963),
            (0.167, 0.167, 0.167, 0.167, 0.166, 0.166),
        ),
        9001: CategoryDef(9001, False, True, (31, 33, 34), (0.25, 0.50, 0.25)),
        9002: CategoryDef(9002, False, True, (31, 33), (0.25, 0.25)),
    }
    transitions = (
        _tr(34, 101, 34, 102),
        _tr(0, 143, 144, 142),
        _tr(403, -1, 401, 402),
        _tr(-2, 1101, 0, 1102),
        _tr(-2, 1103, 0, 1102),
        _tr(0, 1104, 0, 1107, last_use_target=True),
        _tr(0, 1104, 0, 1105),
        _tr(1203, 31, 1202, 0),
        _tr(1201, 31, 0, 0, last_use_actor=True),
        _tr(1201, 31, 1200, 0, last_use_actor=False),
        _tr(0, 1301, 31, 1399, last_use_target=True),
        _tr(1601, 33, 1600, 33, actor_change_chance=0.5, new_actor_no_change=1601),
        _tr(34, 1602, 34, 1603, target_change_chance=0.5, new_target_no_change=1602),
        _tr(1604, 33, 1600, 33, actor_change_chance=0.0, new_actor_no_change=1604),
        _tr(-1, 1001, 0, 1002, auto_decay_seconds=10),
        _tr(-1, 1002, 0, 1003, auto_decay_seconds=20),
        # Layer 2 real OneLifeData7 rules
        _tr(1001, 876, 917, 921),
        _tr(1001, 877, 917, 922),
        _tr(1003, 3076, 0, 495),
        _tr(1003, 921, 1000, 876),
        _tr(1001, -1, 917, 4058),
        _tr(-2, 141, 0, 143),
        _tr(-1, 1006, 0, 235, auto_decay_seconds=1),
        _tr(0, 1033, 1037, 1034, last_use_target=True),
        _tr(1126, 3217, 191, 3218, last_use_actor=True),
        _tr(1300, 1287, 1300, 4148),
        _tr(-1, 3128, 0, 3132, auto_decay_seconds=2),
        _tr(0, 1070, 455, 1069),
        _tr(-1, 1016, 0, 1025, auto_decay_seconds=-1, epoch_auto_decay=1),
        _tr(-1, 1025, 0, 1026, auto_decay_seconds=-1, epoch_auto_decay=1),
    )
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="phase2b15-golden",
        objects=objects,
        categories=categories,
        transitions=transitions,
        ground_heat={},
    )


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


def test_prob_set_does_not_consume_rng_for_non_probset() -> None:
    """Confirm rng.random() is NOT called when new_actor/new_target are not probSets."""
    world = _build_golden_world()
    index = build_transition_index(world.transitions)
    rng_a = random.Random(123)  # noqa: S311
    rng_b = random.Random(123)  # noqa: S311
    out = evaluate_transition(index, world, actor_id=34, target_id=101, rng=rng_a)
    assert out.matched is True
    assert rng_a.random() == rng_b.random()


def test_timing_wheel_lazy_heap_compaction() -> None:
    """High-frequency timer overwrites must compact stale heap entries cleanly."""
    wheel = DecayTimingWheel(compaction_factor=4, min_compaction_heap_size=8)
    for i in range(1, 201):
        wheel.schedule_tile(0, 0, 1001, eta_ms=1000 + i)
    assert wheel.active_count() == 1
    assert wheel.heap_size <= 32
    due = wheel.pop_due(1200)
    assert len(due) == 1 and due[0].eta_ms == 1200


def test_tick_engine_chained_decay_and_cold_restart_recovery(tmp_path: Path) -> None:
    """Verify ChunkSnapshot v2 persists decay ETA + time_stretch across cold SQLite restart."""
    db_path = tmp_path / "decay_restart.sqlite"
    world = _build_golden_world()

    w1 = PersistenceWorker(db_path, flush_interval_sec=0.05)
    p1 = w1.start()
    clk1 = [1000.0]
    e1 = TickEngine(
        world_bundle=world, persistence=w1, persisted_chunks=p1, clock_fn=lambda: clk1[0]
    )
    eta = e1.schedule_tile_with_decay(6, 6, 1001, time_stretch=2.0, now_ms=1_000_000)
    assert eta == 1_005_000
    e1.step_once()
    assert w1.shutdown_and_flush().clean_shutdown is True

    w2 = PersistenceWorker(db_path, flush_interval_sec=0.05)
    p2 = w2.start()
    try:
        clk2 = [1004.0]
        e2 = TickEngine(
            world_bundle=world, persistence=w2, persisted_chunks=p2, clock_fn=lambda: clk2[0]
        )
        assert e2.timing_wheel.active_count() == 1
        assert e2.grid.get_tile(6, 6).object_id == 1001

        e2.step_once()
        assert e2.grid.get_tile(6, 6).object_id == 1001

        clk2[0] = 1005.0
        e2.step_once()
        assert e2.grid.get_tile(6, 6).object_id == 1002
        assert e2.timing_wheel.active_count() == 1

        clk2[0] = 1015.0
        e2.step_once()
        assert e2.grid.get_tile(6, 6).object_id == 1003
        assert e2.timing_wheel.active_count() == 0
    finally:
        assert w2.shutdown_and_flush().clean_shutdown is True


def test_tick_engine_use_action_with_transitions(tmp_path: Path) -> None:
    """Verify TileAction('use') executes TransitionEngine inside TickEngine.step_once()."""
    worker = PersistenceWorker(tmp_path / "use_action.sqlite", flush_interval_sec=0.05)
    persisted = worker.start()
    try:
        engine = TickEngine(
            world_bundle=_build_golden_world(),
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: 2000.0,
        )
        engine.grid.set_tile(4, 1, TileState(object_id=101))
        ent, _ = engine.spawn_player_session(1, "crafter")
        assert engine.get_birth_context(ent).is_eve is True

        engine.enqueue_command(1, PlayerMove(seq=1, target_x=4, target_y=0))
        engine.enqueue_command(1, TileAction(seq=2, action="pickup", x=4, y=0))
        engine.enqueue_command(1, TileAction(seq=3, action="use", x=4, y=1))
        engine.step_once()

        assert ent.held_object_id == 34
        assert engine.grid.get_tile(4, 1).object_id == 102
    finally:
        assert worker.shutdown_and_flush().clean_shutdown is True
