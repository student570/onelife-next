"""Regression tests for Track R3-Fix-2: tutorial bounds, container fire, hysteresis & welcome."""

from __future__ import annotations

from pathlib import Path

import msgspec
import pytest
from onelife_schema import (
    PlayerMove,
    ServerWorldBundle,
    TutorialStateUpdate,
    decode_server_msg,
)
from onelife_server.world.chunk_grid import TileState, world_to_chunk
from onelife_server.world.timing_wheel import encode_sub_slot_index
from onelife_server.world.tutorial_ops import (
    TUTORIAL1_WELCOME_MESSAGE,
    TUTORIAL2_WELCOME_MESSAGE,
    TUTORIAL_FIREBRAND_OID,
    _find_nearest_tutorial_step_tag,  # pyright: ignore[reportPrivateUsage]
    clamp_tutorial_player_bounds,
    create_tutorial_engine,
    ensure_empty_tutorial_chunk,
    load_tutorial_map_tiles,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
BUNDLE_PATH = REPO_ROOT / "dist/assets/server_world.msgpack"
BASKET_OID: int = 292
HAND_CART_OID: int = 778


@pytest.fixture(scope="module")
def world_bundle() -> ServerWorldBundle:
    assert BUNDLE_PATH.is_file(), f"Missing compiled bundle: {BUNDLE_PATH}"
    return msgspec.msgpack.decode(BUNDLE_PATH.read_bytes(), type=ServerWorldBundle)


def test_tutorial_first_tick_and_peripheral_aoi_zero_wildlife_or_random_biomes(
    world_bundle: ServerWorldBundle,
) -> None:
    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(world_bundle, tutorial_mode=1, clock_fn=lambda: now_sec[0])
    prefilled_chunks = {
        world_to_chunk(t.x, t.y)[0] for t in load_tutorial_map_tiles(world_bundle, "tutorial1")
    }

    engine.spawn_player_session(101, "isolated_newbie")
    now_sec[0] += 0.1
    engine.step_once()

    # Explicitly trigger loading a far peripheral chunk via TickEngine._ensure_chunk_loaded
    far_coord = (12, 12)
    assert far_coord not in prefilled_chunks
    engine._ensure_chunk_loaded(far_coord, int(now_sec[0] * 1000.0))  # pyright: ignore[reportPrivateUsage]

    loaded = set(engine.grid.loaded_chunk_coords())
    peripheral = loaded - prefilled_chunks
    assert far_coord in peripheral
    assert len(peripheral) >= 2

    empty_grid = bytes(1024)
    for cc in peripheral:
        assert engine.grid.has_chunk(cc)
        assert engine.grid.iter_chunk_tiles(cc) == []
        assert engine.grid.get_chunk_biome_grid(cc) == empty_grid

    # Direct helper check on an unloaded chunk
    ensure_empty_tutorial_chunk(engine.grid, (-9, -9), int(now_sec[0] * 1000.0))
    assert engine.grid.has_chunk((-9, -9))
    assert engine.grid.iter_chunk_tiles((-9, -9)) == []
    assert engine.grid.get_chunk_biome_grid((-9, -9)) == empty_grid
    assert engine.timing_wheel.active_count() == 0


def test_tutorial_out_of_bounds_movement_clamped_to_map_bounds(
    world_bundle: ServerWorldBundle,
) -> None:
    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(world_bundle, tutorial_mode=2, clock_fn=lambda: now_sec[0])
    bounds = engine._tutorial_bounds  # pyright: ignore[reportPrivateUsage]
    assert bounds is not None
    min_x, max_x, min_y, max_y = bounds
    assert min_x <= 0 <= max_x
    assert min_y <= 0 <= max_y

    ent, _ = engine.spawn_player_session(102, "boundary_walker")
    # Place at western edge and request a move outside the boundary
    ent.x, ent.y = min_x, 0
    assert engine.enqueue_command(102, PlayerMove(seq=1, target_x=min_x - 1, target_y=0))
    now_sec[0] += 0.2
    engine.step_once()

    live = engine.entities.get_by_session(102)
    assert live is not None
    assert min_x <= live.x <= max_x
    assert min_y <= live.y <= max_y
    assert (live.x, live.y) == (min_x, 0)

    # Out-of-bounds coordinates on all four sides are clamped back inside bounds
    live.x, live.y = max_x + 20, min_y - 15
    clamped = clamp_tutorial_player_bounds(engine)
    assert live.entity_id in clamped
    assert (live.x, live.y) == (max_x, min_y)


def test_tutorial_firebrand_protected_in_ground_and_player_level1_and_level2_slots(
    world_bundle: ServerWorldBundle,
) -> None:
    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(world_bundle, tutorial_mode=1, clock_fn=lambda: now_sec[0])
    ent, _ = engine.spawn_player_session(103, "fire_carrier")
    base_ms = int(now_sec[0] * 1000.0)
    due_eta = base_ms + 5_000

    # 1. Ground level-1 container (Basket holding Firebrand #248)
    engine.grid.set_tile(
        1,
        0,
        TileState(
            object_id=BASKET_OID,
            contained_ids=(TUTORIAL_FIREBRAND_OID,),
            contained_decay_etas_ms=(due_eta,),
        ),
    )
    engine.timing_wheel.schedule_tile(1, 0, TUTORIAL_FIREBRAND_OID, due_eta, slot_index=0)

    # 2. Ground level-2 nested container (Hand Cart -> Basket -> Firebrand #248)
    engine.grid.set_tile(
        2,
        0,
        TileState(
            object_id=HAND_CART_OID,
            contained_ids=(BASKET_OID,),
            contained_decay_etas_ms=(0,),
            contained_sub_ids=((TUTORIAL_FIREBRAND_OID,),),
            contained_sub_etas_ms=((due_eta,),),
        ),
    )
    engine.timing_wheel.schedule_tile(
        2, 0, TUTORIAL_FIREBRAND_OID, due_eta, slot_index=encode_sub_slot_index(0, 0)
    )

    # 3. Player held container with both level-1 and level-2 Firebrand #248
    ent.held_object_id = HAND_CART_OID
    ent.held_contained_ids = (TUTORIAL_FIREBRAND_OID, BASKET_OID)
    ent.held_contained_etas_ms = (due_eta, 0)
    ent.held_contained_sub_ids = ((), (TUTORIAL_FIREBRAND_OID,))
    ent.held_contained_sub_etas_ms = ((), (due_eta,))

    # Advance 70 seconds across multiple ticks so every Firebrand timer fires
    for _ in range(7):
        now_sec[0] += 10.0
        engine.step_once()

    final_ms = int(now_sec[0] * 1000.0)
    t1 = engine.grid.get_tile(1, 0)
    assert t1.contained_ids == (TUTORIAL_FIREBRAND_OID,)
    assert t1.contained_decay_etas_ms[0] > final_ms

    t2 = engine.grid.get_tile(2, 0)
    assert t2.contained_sub_ids == ((TUTORIAL_FIREBRAND_OID,),)
    assert t2.contained_sub_etas_ms[0][0] > final_ms

    live = engine.entities.get_by_session(103)
    assert live is not None
    assert live.held_contained_ids == (TUTORIAL_FIREBRAND_OID, BASKET_OID)
    assert live.held_contained_etas_ms[0] > final_ms
    assert live.held_contained_sub_ids == ((), (TUTORIAL_FIREBRAND_OID,))
    assert live.held_contained_sub_etas_ms[1][0] > final_ms


def test_overlapping_tutorial_stones_hysteresis_and_deterministic_ordering(
    world_bundle: ServerWorldBundle,
) -> None:
    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(world_bundle, tutorial_mode=1, clock_fn=lambda: now_sec[0])
    # Replace stone map with two overlapping stones 4 tiles apart (midline at x=12)
    engine._tutorial_stone_coords = {  # pyright: ignore[reportPrivateUsage]
        (14, 0): "tutorial 2",
        (10, 0): "tutorial 1",
    }
    # Deterministic tie-breaking by (cheb, manhattan, sx, sy) picks (10, 0) over (14, 0)
    assert _find_nearest_tutorial_step_tag(engine, 12, 0, prev_tag="") == "tutorial 1"

    ent, _ = engine.spawn_player_session(104, "stone_walker")
    ent.x, ent.y = 11, 0
    now_sec[0] += 0.1
    bc0 = engine.step_once()
    msgs0 = [decode_server_msg(raw) for raw in bc0.per_session_packets.get(104, ())]
    assert any(isinstance(m, TutorialStateUpdate) and m.step_tag == "tutorial 1" for m in msgs0)

    # Step onto exact midline (12, 0): equal distance (2 vs 2) must keep "tutorial 1"
    ent.x, ent.y = 12, 0
    now_sec[0] += 0.1
    bc1 = engine.step_once()
    msgs1 = [decode_server_msg(raw) for raw in bc1.per_session_packets.get(104, ())]
    assert not any(isinstance(m, TutorialStateUpdate) for m in msgs1)

    # Step to (13, 0): new stone is strictly closer (cheb 1 vs 3), switches to "tutorial 2"
    ent.x, ent.y = 13, 0
    now_sec[0] += 0.1
    bc2 = engine.step_once()
    msgs2 = [decode_server_msg(raw) for raw in bc2.per_session_packets.get(104, ())]
    upd2 = [m for m in msgs2 if isinstance(m, TutorialStateUpdate)]
    assert len(upd2) == 1
    assert upd2[0].step_tag == "tutorial 2"

    # Step back onto midline (12, 0): hysteresis keeps "tutorial 2" with zero oscillation
    ent.x, ent.y = 12, 0
    now_sec[0] += 0.1
    bc3 = engine.step_once()
    msgs3 = [decode_server_msg(raw) for raw in bc3.per_session_packets.get(104, ())]
    assert not any(isinstance(m, TutorialStateUpdate) for m in msgs3)
    assert engine._tutorial_last_step_by_sid[104] == "tutorial 2"  # pyright: ignore[reportPrivateUsage]


def test_tutorial1_and_tutorial2_emit_distinct_nonempty_welcome_messages(
    world_bundle: ServerWorldBundle,
) -> None:
    now_sec = [1_700_000_000.0]
    eng1 = create_tutorial_engine(world_bundle, tutorial_mode=1, clock_fn=lambda: now_sec[0])
    eng2 = create_tutorial_engine(world_bundle, tutorial_mode=2, clock_fn=lambda: now_sec[0])

    eng1.spawn_player_session(201, "p1")
    eng2.spawn_player_session(202, "p2")
    now_sec[0] += 0.1
    bc1 = eng1.step_once()
    bc2 = eng2.step_once()

    upd1 = [
        m
        for raw in bc1.per_session_packets.get(201, ())
        if isinstance((m := decode_server_msg(raw)), TutorialStateUpdate)
    ]
    upd2 = [
        m
        for raw in bc2.per_session_packets.get(202, ())
        if isinstance((m := decode_server_msg(raw)), TutorialStateUpdate)
    ]
    assert len(upd1) == 1
    assert len(upd2) == 1
    assert upd1[0].map_name == "tutorial1"
    assert upd2[0].map_name == "tutorial2"
    assert upd1[0].message == TUTORIAL1_WELCOME_MESSAGE
    assert upd2[0].message == TUTORIAL2_WELCOME_MESSAGE
    assert upd1[0].message.strip() != ""
    assert upd2[0].message.strip() != ""
    assert upd1[0].message != upd2[0].message
