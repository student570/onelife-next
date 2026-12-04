"""Regression tests for the 4 gameplay bugs:
1. Bow with quiver cannot draw/shoot/reload (+ PvP _LA/_LT preservation & 493 fallback)
2. Bear cave audio dropped during chunk hydration race (Godot headless check)
3. Death summary dropped on abrupt WS close + animal_attack death cause + empty reason fallback
4. Intermittent prey disappearance on blocked first motion step / non-cyclic dying decay
"""

from __future__ import annotations

import random
import shutil
import subprocess
from pathlib import Path

import anyio
import msgspec
import pytest
import wsproto.events
from onelife_asset_compiler.expanders.used_transition_expander import (
    expand_used_object_transitions,
)
from onelife_schema import (
    ObjectDef,
    ObjectTags,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.physiology import step_physiology
from onelife_server.core.step_kernel import evaluate_tick_commands
from onelife_server.core.step_types import PlayerSnapshot, SimInputCommand, TileSnapshot
from onelife_server.core.transition_engine import TransitionIndex, build_transition_index
from onelife_server.net.ws_gateway_conn import run_writer_loop
from onelife_server.observability.logging import get_logger
from onelife_server.world.advanced_ops_hazards import check_deadly_hazards_impl
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.animal_motion_path import is_cyclic_natural_decay
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_tile import process_due_decays
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel
from test_r2_world_net_fixes_helpers import bundle as make_bundle
from test_r2_world_net_fixes_helpers import obj as make_obj


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
    last_use_actor: bool = False,
    last_use_target: bool = False,
    reverse_use_target: bool = False,
    move: int = 0,
    desired_move_dist: int = 1,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=auto_decay_seconds,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=reverse_use_target,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=last_use_actor,
        last_use_target=last_use_target,
        move=move,
        desired_move_dist=desired_move_dist,
    )


def _obj(
    oid: int,
    name: str,
    *,
    clothing: str = "n",
    num_uses: int = 1,
    use_distance: int = 1,
    deadly_distance: int = 0,
    permanent: bool = False,
) -> ServerObjectDef:
    base = make_obj(
        oid,
        name,
        clothing=clothing,
        deadly_distance=deadly_distance,
        permanent=permanent,
    )
    return msgspec.structs.replace(base, num_uses=num_uses, use_distance=use_distance)


def _make_quiver_bundle() -> tuple[ServerWorldBundle, TransitionIndex]:
    objs = {
        148: _obj(148, "Arrow"),
        151: _obj(151, "Yew Bow"),
        152: _obj(152, "Bow and Arrow", use_distance=5, deadly_distance=3),
        493: _obj(493, "Yew Bow#just shot"),
        874: _obj(874, "Empty Arrow Quiver", clothing="p"),
        3948: _obj(3948, "Arrow Quiver", clothing="p", num_uses=5),
        4151: _obj(4151, "Arrow Quiver with Bow", clothing="p", num_uses=5),
    }
    rules = (
        _rule(0, 4151, 152, 3948),
        _rule(151, 3948, 152, 3948),
        _rule(152, 3948, 0, 4151, reverse_use_target=True),
        _rule(152, 0, 493, 148),
    )
    return make_bundle(objs, rules), build_transition_index(rules)


def test_fix1_bow_quiver_draw_shoot_reload_and_sheathe() -> None:
    world_bundle, idx = _make_quiver_bundle()
    player = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=0,
        age=20.0,
        clothing_slots=(("p", 4151),),
    )
    tiles = {(0, 0): TileSnapshot(object_id=0), (2, 0): TileSnapshot(object_id=0)}

    # 1. Barehanded take_worn draws 152 (Bow and Arrow) from worn 4151 -> 3948
    d1 = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, TileAction(seq=1, action="take_worn", x=0, y=0, slot_index=5)),
        ),
        players={1: player},
        tiles=dict(tiles),
        world_objects=world_bundle.objects,
        now_ms=1000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(1),  # noqa: S311
    )
    assert len(d1.held_changes) == 1
    assert d1.held_changes[0].new_held_object_id == 152
    assert dict(d1.clothing_changes[0].new_clothing_slots)["p"] == 3948

    # 2. Shooting empty ground produces 493 (Yew Bow#just shot) + 148 on ground
    p_bow = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=152,
        age=20.0,
        clothing_slots=(("p", 3948),),
    )
    d2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="use", x=2, y=0)),),
        players={1: p_bow},
        tiles=dict(tiles),
        world_objects=world_bundle.objects,
        now_ms=2000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(2),  # noqa: S311
    )
    assert d2.held_changes[0].new_held_object_id == 493
    assert d2.tile_changes[0].new_object_id == 148

    # 3. Reloading 493 (Yew Bow#just shot) against worn 3948 via put_worn falls back to 151 -> 152
    p_shot = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=493,
        age=20.0,
        clothing_slots=(("p", 3948),),
    )
    d3 = evaluate_tick_commands(
        commands=(
            SimInputCommand(1, 1, TileAction(seq=3, action="put_worn", x=0, y=0, slot_index=5)),
        ),
        players={1: p_shot},
        tiles=dict(tiles),
        world_objects=world_bundle.objects,
        now_ms=3000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(3),  # noqa: S311
    )
    assert d3.held_changes[0].new_held_object_id == 152

    # 4. Self-tile `use` with 152 while wearing 3948 sheathes into 4151 instead of shooting ground
    d4 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=4, action="use", x=0, y=0)),),
        players={1: p_bow},
        tiles=dict(tiles),
        world_objects=world_bundle.objects,
        now_ms=4000,
        transition_index=idx,
        world_bundle=world_bundle,
        rng=random.Random(4),  # noqa: S311
    )
    assert d4.held_changes[0].new_held_object_id == 0
    assert dict(d4.clothing_changes[0].new_clothing_slots)["p"] == 4151
    assert not d4.tile_changes


def test_fix1_compiler_preserves_single_use_weapon_pvp_last_use_rules() -> None:
    bow = ObjectDef(
        id=152,
        tags=ObjectTags(raw_description="Bow and Arrow", base_name="Bow and Arrow"),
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
        deadly_distance=3,
        use_distance=5,
        num_slots=0,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        slots=(),
        num_uses=1,
        use_chance=1.0,
        layers=(),
    )
    pvp_la = _rule(152, 0, 749, 798, last_use_actor=True)
    pvp_lt = _rule(152, 0, 749, 752, last_use_target=True)
    to_delete, additions = expand_used_object_transitions([pvp_la, pvp_lt], {152: bow})
    assert (152, 0, True, False) not in to_delete
    assert (152, 0, False, True) in to_delete
    assert additions == []


def test_fix3_animal_attack_death_reason_and_ws_graceful_close() -> None:
    wolf = _obj(418, "Wolf", deadly_distance=1, permanent=True)
    world_bundle = make_bundle({418: wolf})
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(1, 0, TileState(object_id=418))
    ents = EntityTable()
    ent = ents.spawn_player(7, "tester", x=0, y=0, age=20.0, food=18, max_food=18)

    injured = check_deadly_hazards_impl(
        max_rad=1,
        entities=ents,
        grid=grid,
        world_objects=world_bundle.objects,
        now_ms=5000,
    )
    assert len(injured) == 1
    assert ent.last_hazard_object_id == 418
    assert ent.last_attacker_entity_id == 0

    out = step_physiology(
        age=20.0,
        food=18,
        yum_bonus=0,
        hunger_acc_sec=0.0,
        dt_sec=0.05,
        ground_heat=0.5,
        nearby_heat=0.0,
        clothing_r=0.0,
        indoor_r=0.0,
        now_ms=ent.bleed_lethal_at_ms + 1,
        bleeding=True,
        bleed_lethal_at_ms=ent.bleed_lethal_at_ms,
        last_attacker_entity_id=ent.last_attacker_entity_id,
        last_hazard_object_id=ent.last_hazard_object_id,
    )
    assert out.death_reason == "animal_attack"

    # WS writer loop delivers payload + CloseConnection and pauses briefly before cancelling
    async def _run_writer_check() -> tuple[list[wsproto.events.Event], float]:
        send_s, recv_s = anyio.create_memory_object_stream[bytes](4)
        sent: list[wsproto.events.Event] = []
        scope = anyio.CancelScope()

        async def _ws_send(ev: wsproto.events.Event) -> None:
            sent.append(ev)

        send_s.send_nowait(b"death_summary_payload")
        send_s.close()
        t0 = anyio.current_time()
        await run_writer_loop(recv_s, _ws_send, scope, get_logger("test_ws"))
        elapsed = anyio.current_time() - t0
        return sent, elapsed

    sent_events, elapsed = anyio.run(_run_writer_check)
    assert any(isinstance(e, wsproto.events.Message) for e in sent_events)
    assert any(isinstance(e, wsproto.events.CloseConnection) for e in sent_events)
    assert elapsed >= 0.2


def test_fix4_dying_prey_non_cyclic_and_blocked_first_step_emits_tile_delta() -> None:
    dying_rule = _rule(-1, 420, 0, 429, auto_decay_seconds=1, move=2, desired_move_dist=1)
    wander_rule = _rule(-1, 418, 0, 418, auto_decay_seconds=2, move=3, desired_move_dist=2)
    assert is_cyclic_natural_decay(420, dying_rule) is False
    assert is_cyclic_natural_decay(418, wander_rule) is True

    # Simulate blocked first step when 420 decays into 429 (with move=2)
    objs = {
        420: _obj(420, "Shot Wolf", permanent=True),
        429: _obj(429, "Dying Shot Wolf", permanent=True),
        421: _obj(421, "Dead Wolf with Arrow"),
    }
    rules = (
        dying_rule,
        _rule(-1, 429, 0, 421, auto_decay_seconds=3, move=0),
    )
    world_bundle = make_bundle(objs, rules)
    idx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    grid.set_tile(0, 0, TileState(object_id=420, decay_eta_ms=1000))
    wheel = DecayTimingWheel()
    wheel.schedule_tile(0, 0, 420, 1000, slot_index=-1)
    ents = EntityTable()
    ents.spawn_player(1, "hunter", x=-2, y=0)

    class _BlockedMotion(AnimalMotionManager):
        def start_motion(self, **kwargs: object) -> bool:  # type: ignore[override]
            _ = kwargs
            return False

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=idx,
        world_bundle=world_bundle,
        epoch_seconds=3600,
        now_ms=1000,
        rng=random.Random(42),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=[],
        entities=ents,
        animal_motion=_BlockedMotion(),
    )
    assert grid.get_tile(0, 0).object_id == 429
    deltas = changed.get((0, 0), [])
    assert any(d.x == 0 and d.y == 0 and d.object_id == 429 for d in deltas)


def test_fix2_and_fix3_godot_client_hydration_audio_and_death_fallback(tmp_path: Path) -> None:
    godot_bin = shutil.which("godot") or "/home/spark/.local/bin/godot"
    if not Path(godot_bin).exists():
        pytest.skip("godot binary not found")
    script = tmp_path / "verify_client_fixes.gd"
    script.write_text(
        """extends SceneTree

func _init() -> void:
\t# 1. ChunkHydrationQueue.collect_pending_chunks
\tvar q: ChunkHydrationQueue = ChunkHydrationQueue.new()
\tq.enqueue(Vector2i(1, 1), 630, 0, false, false, 0, true)
\tq.enqueue(Vector2i(65, 1), 100, 0, false, false, 0, false)
\tvar pending_a: Dictionary = q.collect_pending_chunks(32)
\tassert(pending_a.has(Vector2i(0, 0)) and pending_a.has(Vector2i(2, 0)))
\tvar _popped: Dictionary = q.pop_one()
\tvar pending_b: Dictionary = q.collect_pending_chunks(32)
\tassert(not pending_b.has(Vector2i(0, 0)) and pending_b.has(Vector2i(2, 0)))

\t# 2. DeathModal empty/null death_reason fallback
\tvar modal: DeathModal = DeathModal.new()
\troot.add_child(modal)
\tmodal.show_death({"character_name": "Test", "age_years": 25, "death_reason": ""})
\tvar sum_txt: String = modal._summary_text
\tassert(sum_txt.find("未知原因") >= 0)
\tmodal.queue_free()
\tprint("GODOT_CLIENT_FIXES_OK")
\tquit(0)
""",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [godot_bin, "--headless", "--path", "client", "--script", str(script)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Godot failed:\n{proc.stdout}\n{proc.stderr}"
    assert "GODOT_CLIENT_FIXES_OK" in proc.stdout
