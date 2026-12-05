"""Unit tests for gameplay audit fixes 06-12 (containers, floor, doors, motion, drops)."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    ChunkDeltaBatch,
    TileAction,
    decode_server_msg,
)
from onelife_server.core.containers import can_mount_object, can_put_in_container
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import (
    build_transition_index,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.decay_ops import find_nearest_empty_tile
from onelife_server.world.tick_engine import TickEngine

from packages.server.tests.test_gameplay_audit_fixes_helpers import (
    make_bundle as _bundle,
)
from packages.server.tests.test_gameplay_audit_fixes_helpers import (
    make_obj as _obj,
)
from packages.server.tests.test_gameplay_audit_fixes_helpers import (
    make_rule as _rule,
)


def test_06_wearable_containers_and_container_nesting(tmp_path: Path) -> None:
    """Issue 6 [P1]: Wear/put/take on worn containers & non-empty basket nesting in larger cart."""
    backpack = _obj(558, "Backpack", clothing="p", num_slots=4, slot_size=1.0)
    basket = _obj(292, "Basket", num_slots=3, slot_size=1.0, contain_size=1.0)
    big_cart = _obj(774, "Hand Cart", num_slots=4, slot_size=2.0, contain_size=3.0)
    berry = _obj(31, "Berry", contain_size=1.0)
    b = _bundle({558: backpack, 292: basket, 774: big_cart, 31: berry})

    # can_put_in_container respects contain_size for basket in cart vs cart in basket
    assert can_put_in_container(big_cart, basket, (), container_id=774, item_id=292)
    assert not can_put_in_container(basket, big_cart, (), container_id=292, item_id=774)

    worker = PersistenceWorker(tmp_path / "containers.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=b,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "packer")
        p1.x, p1.y = 0, 0

        # 1. Wear a non-empty backpack -> preserves berry inside ent.clothing_contained["p"]
        p1.held_object_id = 558
        p1.held_contained_ids = (31,)
        p1.held_contained_etas_ms = (0,)
        eng.enqueue_command(1, TileAction(seq=1, action="wear", x=0, y=0))
        eng.step_once()
        assert p1.held_object_id == 0
        assert p1.clothing_slots.get("p") == 558
        assert p1.clothing_contained.get("p") == [31]

        # 2. Direct put into worn backpack on own tile (0, 0)
        p1.held_object_id = 31
        eng.enqueue_command(1, TileAction(seq=2, action="put", x=0, y=0))
        eng.step_once()
        assert p1.held_object_id == 0
        assert p1.clothing_contained.get("p") == [31, 31]

        # 3. Direct take from worn backpack on own tile (0, 0)
        eng.enqueue_command(1, TileAction(seq=3, action="take", x=0, y=0))
        eng.step_once()
        assert p1.held_object_id == 31
        assert p1.clothing_contained.get("p") == [31]

        # 4. Unwear non-empty backpack -> restores remaining berry into hand
        p1.held_object_id = 0
        eng.enqueue_command(1, TileAction(seq=4, action="unwear", x=0, y=0))
        eng.step_once()
        assert p1.held_object_id == 558
        assert p1.held_contained_ids == (31,)
        assert "p" not in p1.clothing_contained

        # 5. Nest non-empty basket (292 containing berry 31) into Hand Cart (774) and take back
        eng.grid.set_tile(1, 0, TileState(object_id=774))
        p1.held_object_id = 292
        p1.held_contained_ids = (31,)
        p1.held_contained_etas_ms = (0,)
        eng.enqueue_command(1, TileAction(seq=5, action="put", x=1, y=0))
        eng.step_once()
        assert p1.held_object_id == 0
        assert eng.grid.get_tile(1, 0).contained_ids == (292,)

        eng.enqueue_command(1, TileAction(seq=6, action="take", x=1, y=0))
        eng.step_once()
        assert p1.held_object_id == 292
        assert p1.held_contained_ids == (31,)
    finally:
        worker.shutdown_and_flush()


def test_07_floor_system_fixes(tmp_path: Path) -> None:
    """Issue 7 [P1]: No bare-hand floor pickup, floor under object, no road mount, floor decay."""
    pine_floor = _obj(3290, "Pine Floor", floor=True)
    stone_road = _obj(1596, "Stone Road", floor=True, rideable=True, speed_mult=1.5)
    berry = _obj(31, "Berry")
    wall = _obj(50, "Wall", blocks_walking=True)
    b = _bundle(
        {3290: pine_floor, 1596: stone_road, 31: berry, 50: wall},
        transitions=(_rule(-1, 3290, 0, 0, auto_decay_seconds=5),),
    )

    # 1. can_mount_object strictly excludes floor objects (Stone Road 1596)
    assert not can_mount_object(stone_road)

    worker = PersistenceWorker(tmp_path / "floor_fixes.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=b,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "builder")
        p1.x, p1.y = 0, 0

        # 2. Bare-hand pickup of laid floor (object_id=0, floor_id=3290) is blocked
        eng.grid.set_tile(1, 0, TileState(object_id=0, floor_id=3290))
        eng.enqueue_command(1, TileAction(seq=1, action="pickup", x=1, y=0))
        eng.step_once()
        assert p1.held_object_id == 0
        assert eng.grid.get_tile(1, 0).floor_id == 3290

        # 3. Dropping floor onto tile with existing non-blocking Berry lays into floor_id
        eng.grid.set_tile(0, 1, TileState(object_id=31, floor_id=0))
        p1.held_object_id = 3290
        eng.enqueue_command(1, TileAction(seq=2, action="drop", x=0, y=1))
        eng.step_once()
        assert p1.held_object_id == 0
        t_under = eng.grid.get_tile(0, 1)
        assert t_under.object_id == 31 and t_under.floor_id == 3290
        # Floor auto-decay timer was scheduled in chunk (0, 0)
        assert eng.timing_wheel.has_timers_in_chunk((0, 0))

        # 4. Dropping floor onto tile that already has a floor is rejected (never becomes object_id)
        p1.held_object_id = 3290
        eng.enqueue_command(1, TileAction(seq=3, action="drop", x=1, y=0))
        eng.step_once()
        assert p1.held_object_id == 3290
        assert eng.grid.get_tile(1, 0).object_id == 0

        # 5. Advancing time past 5s auto-decays floor_id -> 0 while preserving Berry
        clk[0] = 106.0
        eng.step_once()
        t_after = eng.grid.get_tile(0, 1)
        assert t_after.floor_id == 0
        assert t_after.object_id == 31
    finally:
        worker.shutdown_and_flush()


def test_08_player_overlap_trapping_guard() -> None:
    """Issue 8 [P2]: Closing door, dropping blocker, or dismounting guards player overlap."""
    open_door = _obj(100, "Open Door", wall_layer=True, blocks_walking=False)
    closed_door = _obj(101, "Closed Door", wall_layer=True, blocks_walking=True)
    crate = _obj(102, "Blocking Crate", blocks_walking=True)
    horse = _obj(103, "Blocking Horse", rideable=True, blocks_walking=True)
    rules = (_rule(0, 100, 0, 101),)
    idx = build_transition_index(rules)
    objs = {100: open_door, 101: closed_door, 102: crate, 103: horse}

    # 1. Closing open door while player 2 stands on (1, 0) is blocked
    d_door = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={
            1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0),
            2: PlayerSnapshot(entity_id=2, x=1, y=0, facing=1, held_object_id=0),
        },
        tiles={(1, 0): TileSnapshot(object_id=100)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert not d_door.tile_changes

    # 2. Dropping blocking crate onto player 2's tile (1, 0) will NOT trap player 2
    d_drop = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="drop", x=1, y=0)),),
        players={
            1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=102),
            2: PlayerSnapshot(entity_id=2, x=1, y=0, facing=1, held_object_id=0),
        },
        tiles={(1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
    )
    assert all((tc.x, tc.y) != (1, 0) for tc in d_drop.tile_changes)

    # 3. Dismounting blocking horse onto tile occupied by player 2 is blocked
    d_dismount = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="dismount", x=1, y=0)),),
        players={
            1: PlayerSnapshot(
                entity_id=1, x=0, y=0, facing=1, held_object_id=0, mounted_object_id=103
            ),
            2: PlayerSnapshot(entity_id=2, x=1, y=0, facing=1, held_object_id=0),
        },
        tiles={(1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_dismount.mount_changes


def test_09_open_door_no_los_or_reach_block() -> None:
    """Issue 9 [P2]: Open door (wall_layer=True, blocks_walking=False) does not block LOS/reach."""
    open_door = _obj(100, "Open Door", wall_layer=True, blocks_walking=False)
    closed_door = _obj(101, "Closed Door", wall_layer=True, blocks_walking=True)
    bow = _obj(152, "Bow", deadly_distance=3, use_distance=3)
    empty_bow = _obj(151, "Empty Bow")
    wolf = _obj(31, "Wolf", permanent=True, deadly_distance=1)
    shot_wolf = _obj(32, "Shot Wolf", permanent=True)
    objs = {100: open_door, 101: closed_door, 152: bow, 151: empty_bow, 31: wolf, 32: shot_wolf}
    rules = (_rule(152, 31, 151, 32),)
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)

    # Through open door at (1, 0), player at (0, 0) CAN shoot wolf at (2, 0) within bow range
    d_open = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=2, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=152)},
        tiles={(1, 0): TileSnapshot(object_id=100), (2, 0): TileSnapshot(object_id=31)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_open.tile_changes) == 1 and d_open.tile_changes[0].new_object_id == 32

    # Through closed door at (1, 0), player at (0, 0) CANNOT shoot wolf at (2, 0)
    d_closed = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=2, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=152)},
        tiles={(1, 0): TileSnapshot(object_id=101), (2, 0): TileSnapshot(object_id=31)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert not d_closed.tile_changes


def test_10_side_access_and_mount_max_pickup_age() -> None:
    """Issue 10 [P2]: side_access restricts to side approach; mount enforces max_pickup_age."""
    fence_gate = _obj(200, "Side Bench", side_access=True, permanent=True)
    tool = _obj(201, "Tool")
    result = _obj(202, "Used Bench", permanent=True)
    pony = _obj(203, "Pony", rideable=True, min_pickup_age=3, max_pickup_age=10)
    idx = build_transition_index((_rule(201, 200, 201, 202),))
    objs = {200: fence_gate, 201: tool, 202: result, 203: pony}

    # 1. side_access: vertical (5, 4) -> (5, 5) rejected; horizontal (4, 5) -> (5, 5) allowed
    d_vert = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=5, y=5)),),
        players={1: PlayerSnapshot(entity_id=1, x=5, y=4, facing=1, held_object_id=201)},
        tiles={(5, 5): TileSnapshot(object_id=200)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert not d_vert.tile_changes

    d_horiz = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=5, y=5)),),
        players={1: PlayerSnapshot(entity_id=1, x=4, y=5, facing=1, held_object_id=201)},
        tiles={(5, 5): TileSnapshot(object_id=200)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert len(d_horiz.tile_changes) == 1 and d_horiz.tile_changes[0].new_object_id == 202

    # 2. mount enforces max_pickup_age (age 8 allowed, age 15 blocked)
    d_young = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="mount", x=1, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0, age=8.0)},
        tiles={(1, 0): TileSnapshot(object_id=203)},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_young.mount_changes) == 1 and d_young.mount_changes[0].new_mounted_object_id == 203
    d_old = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="mount", x=1, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0, age=15.0)},
        tiles={(1, 0): TileSnapshot(object_id=203)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_old.mount_changes


def test_11_active_use_animal_smooth_motion(tmp_path: Path) -> None:
    """Issue 11 [P2]: Active use-triggered animal move routes via animal_motion (no teleport)."""
    spear = _obj(60, "Spear")
    boar = _obj(61, "Boar", speed_mult=1.0)
    b = _bundle(
        {60: spear, 61: boar},
        transitions=(_rule(60, 61, 0, 61, move=6, desired_move_dist=2),),
    )
    worker = PersistenceWorker(tmp_path / "use_motion.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=b,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "hunter")
        p1.x, p1.y = 0, 1
        p1.held_object_id = 60
        eng.grid.set_tile(1, 1, TileState(object_id=61))

        # Active use triggers smooth motion: first tick steps 1 tile to (2, 1), not (3, 1)
        eng.enqueue_command(1, TileAction(seq=1, action="use", x=1, y=1))
        out1 = eng.step_once()
        assert eng.grid.get_tile(1, 1).object_id == 0
        assert eng.grid.get_tile(2, 1).object_id == 61
        assert eng.grid.get_tile(3, 1).object_id == 0
        assert eng._animal_motion.has_task_at(2, 1)  # pyright: ignore[reportPrivateUsage]

        # Verify first-step ChunkDeltaBatch includes smooth motion duration
        tile_deltas_1 = [
            td
            for raw in out1.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), ChunkDeltaBatch)
            for td in m.tiles
            if (td.x, td.y) == (2, 1) and td.object_id == 61
        ]
        assert any(td.move_duration_ms > 0 for td in tile_deltas_1)

        # Advance 0.5s -> animal smoothly completes second step to (3, 1)
        clk[0] = 100.5
        eng.step_once()
        assert eng.grid.get_tile(2, 1).object_id == 0
        assert eng.grid.get_tile(3, 1).object_id == 61
    finally:
        worker.shutdown_and_flush()


def test_12_drop_item_expanded_radius_and_wide_blocker_filter() -> None:
    """Issue 12 [P1]: find_nearest_empty_tile filters wide blockers and searches beyond radius 4."""
    wide_wall = _obj(
        500, "Wide Fence", blocks_walking=True, left_blocking_radius=1, right_blocking_radius=1
    )
    rock = _obj(501, "Rock")
    objs = {500: wide_wall, 501: rock}

    grid = ChunkGrid()
    # Fill all tiles within Chebyshev distance 5 around (0, 0) with rocks
    for y in range(-5, 6):
        for x in range(-5, 6):
            grid.set_tile(x, y, TileState(object_id=501))
    # Place a wide blocker at (6, 0) so (5, 0), (6, 0), and (7, 0) are all blocked!
    grid.set_tile(6, 0, TileState(object_id=500))

    found = find_nearest_empty_tile(grid, 0, 0, world_objects=objs)
    assert found is not None
    fx, fy = found
    # Must be at distance >= 6 and NOT on the wide-blocker wing (7, 0) or center (6, 0)
    assert max(abs(fx), abs(fy)) >= 6
    assert (fx, fy) not in {(6, 0), (7, 0)}
