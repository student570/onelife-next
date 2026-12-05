"""Regression tests for Phase B1: isolated tutorial engine, anti-softlock, and completion."""

from __future__ import annotations

from pathlib import Path

import msgspec
import pytest
from onelife_schema import (
    ChatEvent,
    PlayerStatsUpdate,
    SayChat,
    ServerWorldBundle,
    TileAction,
    TutorialStateUpdate,
    decode_server_msg,
)
from onelife_server.core.container_slot_meta import (
    clear_contained_metadata_store,
    get_contained_metadata_ids,
    purge_chunk_contained_metadata,
    set_contained_metadata_ids,
    use_contained_metadata_store,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops_hazards import (
    _LAST_HAZARD_KINDS,  # pyright: ignore[reportPrivateUsage]
    pop_last_hazard_kind,
    use_hazard_kinds_store,
)
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.tutorial_ops import (
    FINAL_TUTORIAL_TORCH_LIT_OID,
    FINAL_TUTORIAL_TORCH_UNLIT_OID,
    TUTORIAL2_SLOW_FIRE_OID,
    TUTORIAL_ASHES_OID,
    TUTORIAL_FIRE_OID,
    TUTORIAL_FIREBRAND_OID,
    TUTORIAL_HOT_COALS_OID,
    TUTORIAL_NORMAL_COALS_OID,
    create_tutorial_engine,
    extract_tutorial_step_tag,
    load_tutorial_map_tiles,
    override_tutorial_fire_decay,
    resolve_tutorial_map_name,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
BUNDLE_PATH = REPO_ROOT / "dist/assets/server_world.msgpack"


@pytest.fixture(scope="module")
def world_bundle() -> ServerWorldBundle:
    assert BUNDLE_PATH.is_file(), f"Missing compiled bundle: {BUNDLE_PATH}"
    return msgspec.msgpack.decode(BUNDLE_PATH.read_bytes(), type=ServerWorldBundle)


def test_isolated_stores_zero_crosstalk_between_main_and_tutorial(
    world_bundle: ServerWorldBundle, tmp_path: Path
) -> None:
    clear_contained_metadata_store()
    _LAST_HAZARD_KINDS.clear()
    persistence = PersistenceWorker(tmp_path / "main.sqlite", flush_interval_sec=0.05)
    persisted = persistence.start()
    try:
        main_engine = TickEngine(
            world_bundle=world_bundle, persistence=persistence, persisted_chunks=persisted
        )
        tut_engine = create_tutorial_engine(world_bundle, tutorial_mode=1)

        ent_main, _ = main_engine.spawn_player_session(1, "main@example.com")
        ent_tut, _ = tut_engine.spawn_player_session(2, "tut@example.com")
        assert ent_main.entity_id == 1
        assert ent_tut.entity_id == 1

        basket_oid, note_oid = 292, 1615
        set_contained_metadata_ids(("held", 1, 0), basket_oid, (note_oid,), (101,))
        set_contained_metadata_ids(("ground", 0, 0), basket_oid, (note_oid,), (202,))

        with use_contained_metadata_store(tut_engine._contained_meta_store):  # pyright: ignore[reportPrivateUsage]
            set_contained_metadata_ids(("held", 1, 0), basket_oid, (note_oid,), (999,))
            set_contained_metadata_ids(("ground", 0, 0), basket_oid, (note_oid,), (888,))
            assert get_contained_metadata_ids(("held", 1, 0), basket_oid, (note_oid,)) == (999,)
            purged = purge_chunk_contained_metadata(0, 0)
            assert purged == 1
            assert get_contained_metadata_ids(("ground", 0, 0), basket_oid, (note_oid,)) == (0,)

        # Main world container metadata must remain completely intact
        assert get_contained_metadata_ids(("held", 1, 0), basket_oid, (note_oid,)) == (101,)
        assert get_contained_metadata_ids(("ground", 0, 0), basket_oid, (note_oid,)) == (202,)

        # Hazard kinds store isolation
        with use_hazard_kinds_store(tut_engine._hazard_kinds_store) as tut_hz:  # pyright: ignore[reportPrivateUsage]
            tut_hz[1] = "fever"
            assert pop_last_hazard_kind(1) == "fever"
            tut_hz[1] = "bleeding"
        assert pop_last_hazard_kind(1) == ""
        with use_hazard_kinds_store(tut_engine._hazard_kinds_store):  # pyright: ignore[reportPrivateUsage]
            assert pop_last_hazard_kind(1) == "bleeding"
    finally:
        clear_contained_metadata_store()
        _LAST_HAZARD_KINDS.clear()
        persistence.shutdown_and_flush()


def test_load_real_tutorial1_and_tutorial2_maps_and_biome_clamping(
    world_bundle: ServerWorldBundle,
) -> None:
    assert resolve_tutorial_map_name(1) == "tutorial1"
    assert resolve_tutorial_map_name(2) == "tutorial2"
    assert resolve_tutorial_map_name(0) == "tutorial1"

    t1_tiles = load_tutorial_map_tiles(world_bundle, "tutorial1")
    t2_tiles = load_tutorial_map_tiles(world_bundle, "tutorial2")
    assert len(t1_tiles) > 2000
    assert len(t2_tiles) > 50
    assert all(t.biome >= 0 for t in t1_tiles)
    assert all(t.biome >= 0 for t in t2_tiles)

    eng1 = create_tutorial_engine(world_bundle, tutorial_mode=1)
    assert eng1.is_tutorial is True
    assert eng1.tutorial_map == "tutorial1"
    assert eng1.tutorial_completed is False
    assert (237, -1) in eng1._tutorial_torch_coords  # pyright: ignore[reportPrivateUsage]
    assert eng1.grid.get_tile(237, -1).object_id == FINAL_TUTORIAL_TORCH_UNLIT_OID
    assert len(eng1.grid.get_chunk_biome_grid((0, 0))) == 1024

    eng2 = create_tutorial_engine(world_bundle, tutorial_mode=2)
    assert eng2.tutorial_map == "tutorial2"
    assert eng2.grid.get_tile(-13, -1).object_id == FINAL_TUTORIAL_TORCH_UNLIT_OID
    assert eng2.grid.get_tile(-12, -1).object_id == TUTORIAL2_SLOW_FIRE_OID
    assert eng2.grid.get_tile(-12, -1).decay_eta_ms == 0


def test_tutorial_survival_protection_700s_and_no_cold_eviction(
    world_bundle: ServerWorldBundle,
) -> None:
    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(world_bundle, tutorial_mode=1, clock_fn=lambda: now_sec[0])
    loaded_before = set(engine.grid.loaded_chunk_coords())
    assert len(loaded_before) >= 2

    ent, batches = engine.spawn_player_session(
        10, "newbie@example.com", soul_id="TutSoul1", account_email="newbie@example.com"
    )
    assert (ent.x, ent.y) == (0, 0)
    assert ent.age == 14.0
    assert ent.food == 18
    assert ent.is_eve is True
    assert len(batches) >= 1

    # Inject lethal bleeding + fever + near-starvation and advance 720 seconds across 60 ticks
    ent.food = 1
    ent.bleeding_until_ms = int(now_sec[0] * 1000) + 10_000
    ent.bleed_lethal_at_ms = int(now_sec[0] * 1000) + 5_000
    ent.fever_until_ms = int(now_sec[0] * 1000) + 10_000

    for _ in range(60):
        now_sec[0] += 12.0
        bc = engine.step_once()
        assert 10 not in bc.disconnect_session_ids

    live = engine.entities.get_by_session(10)
    assert live is not None
    assert live.food >= 4
    assert live.age <= 55.0
    assert live.bleed_lethal_at_ms == 0
    assert live.fever_until_ms == 0
    # Cold tutorial chunks must never be evicted
    assert loaded_before.issubset(set(engine.grid.loaded_chunk_coords()))


def test_tutorial_fire_anti_softlock_prevents_ashes(
    world_bundle: ServerWorldBundle,
) -> None:
    assert (
        override_tutorial_fire_decay(TUTORIAL_FIRE_OID, TUTORIAL_ASHES_OID, is_tutorial=False)
        == TUTORIAL_ASHES_OID
    )
    assert (
        override_tutorial_fire_decay(TUTORIAL_FIRE_OID, TUTORIAL_ASHES_OID, is_tutorial=True)
        == TUTORIAL_HOT_COALS_OID
    )
    assert (
        override_tutorial_fire_decay(
            TUTORIAL_NORMAL_COALS_OID, TUTORIAL_ASHES_OID, is_tutorial=True
        )
        == TUTORIAL_HOT_COALS_OID
    )
    assert (
        override_tutorial_fire_decay(TUTORIAL2_SLOW_FIRE_OID, TUTORIAL_ASHES_OID, is_tutorial=True)
        == TUTORIAL2_SLOW_FIRE_OID
    )

    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(world_bundle, tutorial_mode=1, clock_fn=lambda: now_sec[0])
    engine.spawn_player_session(11, "firetester")
    base_ms = int(now_sec[0] * 1000.0)

    # Place Fire (#82), Hot Coals (#85), and Large Slow Fire (#346) with auto-decay timers
    engine.schedule_tile_with_decay(2, 0, TUTORIAL_FIRE_OID, now_ms=base_ms)
    engine.schedule_tile_with_decay(3, 0, TUTORIAL_NORMAL_COALS_OID, now_ms=base_ms)
    engine.schedule_tile_with_decay(4, 0, TUTORIAL2_SLOW_FIRE_OID, now_ms=base_ms)

    # Advance 600 seconds in 10s increments so all fire/coal decay chains trigger
    for _ in range(60):
        now_sec[0] += 10.0
        engine.step_once()

    assert engine.grid.get_tile(2, 0).object_id != TUTORIAL_ASHES_OID
    assert engine.grid.get_tile(2, 0).object_id == TUTORIAL_HOT_COALS_OID
    assert engine.grid.get_tile(3, 0).object_id == TUTORIAL_HOT_COALS_OID
    assert engine.grid.get_tile(4, 0).object_id == TUTORIAL2_SLOW_FIRE_OID


def test_tutorial_stone_proximity_emits_step_tag_updates(
    world_bundle: ServerWorldBundle,
) -> None:
    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(world_bundle, tutorial_mode=1, clock_fn=lambda: now_sec[0])
    ent, _ = engine.spawn_player_session(20, "walker")

    # Verify extract_tutorial_step_tag works on real ServerObjectDef
    assert extract_tutorial_step_tag(world_bundle.objects.get(1390)) == "tutorial 1"
    assert (
        extract_tutorial_step_tag(world_bundle.objects.get(FINAL_TUTORIAL_TORCH_LIT_OID))
        == "tutorial 21 done"
    )

    # First tick delivers initial TutorialStateUpdate queued at spawn
    now_sec[0] += 0.1
    bc0 = engine.step_once()
    msgs0 = [decode_server_msg(raw) for raw in bc0.per_session_packets.get(20, ())]
    tut_msgs0 = [m for m in msgs0 if isinstance(m, TutorialStateUpdate)]
    assert len(tut_msgs0) == 1
    assert tut_msgs0[0].active is True
    assert tut_msgs0[0].map_name == "tutorial1"
    init_tag = tut_msgs0[0].step_tag

    # Find another Tutorial Stone with a different tag and move player next to it
    target_coord: tuple[int, int] | None = None
    target_tag = ""
    for coord, tag in engine._tutorial_stone_coords.items():  # pyright: ignore[reportPrivateUsage]
        if tag and tag != init_tag:
            target_coord = coord
            target_tag = tag
            break
    assert target_coord is not None
    ent.x, ent.y = target_coord[0], target_coord[1] + 1

    now_sec[0] += 0.1
    bc1 = engine.step_once()
    msgs1 = [decode_server_msg(raw) for raw in bc1.per_session_packets.get(20, ())]
    tut_msgs1 = [m for m in msgs1 if isinstance(m, TutorialStateUpdate)]
    assert len(tut_msgs1) == 1
    assert tut_msgs1[0].step_tag == target_tag
    assert tut_msgs1[0].completed is False

    # Standing still on next tick should not emit a duplicate TutorialStateUpdate
    now_sec[0] += 0.1
    bc2 = engine.step_once()
    msgs2 = [decode_server_msg(raw) for raw in bc2.per_session_packets.get(20, ())]
    assert not any(isinstance(m, TutorialStateUpdate) for m in msgs2)


def test_lighting_final_torch_triggers_completion_and_callback(
    world_bundle: ServerWorldBundle,
) -> None:
    completed_accounts: list[str] = []
    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(
        world_bundle,
        tutorial_mode=2,
        on_tutorial_completed=completed_accounts.append,
        clock_fn=lambda: now_sec[0],
    )
    ent, _ = engine.spawn_player_session(
        30, "finisher", soul_id="FinisherSoul", account_email="finisher@example.com"
    )
    # In tutorial2.txt, Final Tutorial Torch (#1415) is at (-13, -1)
    torch_x, torch_y = -13, -1
    assert engine.grid.get_tile(torch_x, torch_y).object_id == FINAL_TUTORIAL_TORCH_UNLIT_OID

    # Place player adjacent holding Firebrand (#248) and use it on the unlit torch
    ent.x, ent.y = torch_x, torch_y + 1
    ent.held_object_id = 248
    assert engine.enqueue_command(30, TileAction(seq=1, action="use", x=torch_x, y=torch_y))

    now_sec[0] += 0.1
    bc = engine.step_once()
    assert engine.grid.get_tile(torch_x, torch_y).object_id == FINAL_TUTORIAL_TORCH_LIT_OID
    assert engine.tutorial_completed is True
    assert completed_accounts == ["finisher@example.com"]

    msgs = [decode_server_msg(raw) for raw in bc.per_session_packets.get(30, ())]
    done_msgs = [m for m in msgs if isinstance(m, TutorialStateUpdate) and m.completed]
    assert len(done_msgs) == 1
    assert done_msgs[0].step_tag == "tutorial 21 done"
    assert done_msgs[0].map_name == "tutorial2"
    assert "恭喜完成新手教程" in done_msgs[0].message

    # Subsequent ticks near another Tutorial Stone must not overwrite completion or re-fire
    for coord, tag in engine._tutorial_stone_coords.items():  # pyright: ignore[reportPrivateUsage]
        if tag and tag != "tutorial 21 done":
            ent.x, ent.y = coord[0], coord[1] + 1
            break
    for _ in range(3):
        now_sec[0] += 0.1
        bc_after = engine.step_once()
        after_msgs = [decode_server_msg(r) for r in bc_after.per_session_packets.get(30, ())]
        assert not any(isinstance(m, TutorialStateUpdate) for m in after_msgs)
    assert completed_accounts == ["finisher@example.com"]


def test_tutorial_completion_callback_falls_back_to_soul_id(
    world_bundle: ServerWorldBundle,
) -> None:
    completed: list[str] = []
    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(
        world_bundle,
        tutorial_mode=2,
        on_tutorial_completed=completed.append,
        clock_fn=lambda: now_sec[0],
    )
    ent, _ = engine.spawn_player_session(31, "soulonly", soul_id="SoulFallback", account_email="")
    ent.x, ent.y = -13, 0
    ent.held_object_id = TUTORIAL_FIREBRAND_OID
    assert engine.enqueue_command(31, TileAction(seq=1, action="use", x=-13, y=-1))
    now_sec[0] += 0.1
    engine.step_once()
    assert completed == ["SoulFallback"]


def test_tutorial_blocks_die_command_and_emits_hint(
    world_bundle: ServerWorldBundle,
) -> None:
    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(world_bundle, tutorial_mode=1, clock_fn=lambda: now_sec[0])
    engine.spawn_player_session(40, "survivor")
    assert engine.enqueue_command(40, SayChat(text="/die"))
    now_sec[0] += 0.1
    bc = engine.step_once()
    assert 40 not in bc.disconnect_session_ids
    assert engine.entities.get_by_session(40) is not None
    msgs = [decode_server_msg(raw) for raw in bc.per_session_packets.get(40, ())]
    hints = [m for m in msgs if isinstance(m, ChatEvent) and m.is_system and "/die" in m.text]
    assert len(hints) == 1


def test_tutorial_firebrand_held_61s_does_not_extinguish(
    world_bundle: ServerWorldBundle,
) -> None:
    assert (
        override_tutorial_fire_decay(TUTORIAL_FIREBRAND_OID, 0, is_tutorial=True)
        == TUTORIAL_FIREBRAND_OID
    )
    assert override_tutorial_fire_decay(TUTORIAL_FIREBRAND_OID, 0, is_tutorial=False) == 0

    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(world_bundle, tutorial_mode=1, clock_fn=lambda: now_sec[0])
    ent, _ = engine.spawn_player_session(41, "torchbearer")
    base_ms = int(now_sec[0] * 1000.0)
    ent.held_object_id = TUTORIAL_FIREBRAND_OID
    ent.held_decay_eta_ms = base_ms + 60_000

    for _ in range(7):
        now_sec[0] += 10.0
        engine.step_once()

    live = engine.entities.get_by_session(41)
    assert live is not None
    assert live.held_object_id == TUTORIAL_FIREBRAND_OID
    assert live.held_decay_eta_ms > int(now_sec[0] * 1000.0)


def test_tutorial_skips_rattlesnake_hazard_and_same_frame_bleeding_fever(
    world_bundle: ServerWorldBundle,
) -> None:
    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(world_bundle, tutorial_mode=1, clock_fn=lambda: now_sec[0])
    ent, _ = engine.spawn_player_session(42, "snakewalker")
    base_ms = int(now_sec[0] * 1000.0)
    # Remove spawn immunity and place a Rattlesnake (#764) right next to player
    ent.hazard_immune_until_ms = 0
    engine.schedule_tile_with_decay(ent.x + 1, ent.y, 764, now_ms=base_ms)
    # Inject stale bleeding/fever flags to verify same-frame PlayerStatsUpdate clears both
    ent.bleeding_until_ms = base_ms + 30_000
    ent.bleed_lethal_at_ms = base_ms + 30_000
    ent.fever_until_ms = base_ms + 30_000

    now_sec[0] += 0.2
    bc = engine.step_once()
    assert 42 not in bc.disconnect_session_ids
    msgs = [decode_server_msg(raw) for raw in bc.per_session_packets.get(42, ())]
    assert not any(
        isinstance(m, ChatEvent) and ("响尾蛇" in m.text or "咬伤" in m.text) for m in msgs
    )
    stats = [m for m in msgs if isinstance(m, PlayerStatsUpdate)]
    assert stats
    assert all(not s.bleeding and not s.fever for s in stats)
