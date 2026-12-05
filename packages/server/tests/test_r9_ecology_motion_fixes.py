"""Regression tests for Track W2-2: moving container metadata, lasso cyclic, offline decay."""

from __future__ import annotations

import random

from onelife_schema import ServerObjectDef, ServerWorldBundle, TileDelta, TransitionRule
from onelife_server.core.container_slot_meta import (
    get_contained_metadata_ids,
    set_contained_metadata_ids,
)
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.world.animal_motion import AnimalMotionManager, is_cyclic_natural_decay
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_player import process_player_item_decays
from onelife_server.world.decay_ops_tile import process_due_decays
from onelife_server.world.decay_ops_tile_slots import process_contained_slot_decay
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lifecycle_ops_death import drop_player_belongings
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_r2_world_net_fixes_helpers import (
    bundle as _bundle,
)
from packages.server.tests.test_r2_world_net_fixes_helpers import (
    obj as _obj,
)
from packages.server.tests.test_r2_world_net_fixes_helpers import (
    rule as _rule,
)


class _TestRng(random.Random):
    """Deterministic RNG subclass for simulation tests."""


def _make_bundle(
    objects: list[ServerObjectDef],
    rules: list[TransitionRule],
) -> ServerWorldBundle:
    return _bundle({o.id: o for o in objects}, tuple(rules))


def _setup_grid() -> ChunkGrid:
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    return grid


def _start_cart(
    motion: AnimalMotionManager,
    grid: ChunkGrid,
    wheel: DecayTimingWheel,
    wb: ServerWorldBundle,
    path: list[tuple[int, int]],
) -> bool:
    return motion.start_motion(
        x=2,
        y=2,
        object_id=780,
        path=path,
        now_ms=1000,
        time_stretch=1.0,
        ephemeral=False,
        grid=grid,
        timing_wheel=wheel,
        transition_index=build_transition_index(wb.transitions),
        world_bundle=wb,
        epoch_seconds=60,
        changed_tiles_by_chunk={},
        decay_events=[],
        source_object_id=780,
    )


def _run_due(
    wheel: DecayTimingWheel,
    grid: ChunkGrid,
    wb: ServerWorldBundle,
    now_ms: int,
    *,
    entities: EntityTable | None = None,
    seed: int = 1,
) -> list[AuditEventDelta]:
    events: list[AuditEventDelta] = []
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=build_transition_index(wb.transitions),
        world_bundle=wb,
        epoch_seconds=60,
        now_ms=now_ms,
        rng=_TestRng(seed),
        changed_tiles_by_chunk={},
        decay_events=events,
        entities=entities,
    )
    return events


def _run_player_decays(
    entities: EntityTable,
    grid: ChunkGrid,
    wheel: DecayTimingWheel,
    wb: ServerWorldBundle,
    now_ms: int,
) -> None:
    process_player_item_decays(
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=build_transition_index(wb.transitions),
        world_bundle=wb,
        epoch_seconds=60,
        now_ms=now_ms,
        rng=_TestRng(1),
        changed_tiles_by_chunk={},
        decay_events=[],
    )


# 1. [P1-1a] AnimalMotionManager step migrates contained_metadata_ids across tiles


def test_animal_motion_step_migrates_contained_metadata_ids() -> None:
    """Moving container (#780 cart) transfers slot metadata and clears origin."""
    cart = _obj(780, "Escaped Horse-Drawn Cart", num_slots=4, slot_size=2.0)
    note = _obj(101, "Written Note", containable=True, contain_size=1.0)
    apple = _obj(102, "Apple", containable=True, contain_size=1.0)
    cart_rule = _rule(-1, 780, 0, 780, auto_decay_seconds=1, move=2)
    wb = _make_bundle([cart, note, apple], [cart_rule])
    tidx = build_transition_index(wb.transitions)

    grid, wheel = _setup_grid(), DecayTimingWheel()
    motion = AnimalMotionManager()
    contained = (101, 102, 101)
    metas = (9001, 0, 9002)

    grid.set_tile(
        2,
        2,
        TileState(
            object_id=780,
            contained_ids=contained,
            decay_eta_ms=1000,
            contained_decay_etas_ms=(0, 0, 0),
        ),
    )
    set_contained_metadata_ids(("ground", 2, 2), 780, contained, metas)

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    started = _start_cart(motion, grid, wheel, wb, [(3, 2), (4, 2)])
    assert started is True
    assert grid.get_tile(2, 2).object_id == 0
    assert grid.get_tile(3, 2).object_id == 780
    assert get_contained_metadata_ids(("ground", 2, 2), 780, contained) == (0, 0, 0)
    assert get_contained_metadata_ids(("ground", 3, 2), 780, contained) == metas

    # Advance to final destination (4, 2)
    motion.step_all(
        now_ms=2000,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=60,
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    assert grid.get_tile(3, 2).object_id == 0
    assert grid.get_tile(4, 2).object_id == 780
    assert get_contained_metadata_ids(("ground", 3, 2), 780, contained) == (0, 0, 0)
    assert get_contained_metadata_ids(("ground", 4, 2), 780, contained) == metas


def test_animal_motion_step_clears_metadata_when_container_vanishes() -> None:
    """When a moving-object transition turns destination into 0, origin metadata is pruned."""
    cart = _obj(780, "Escaped Horse-Drawn Cart", num_slots=4, slot_size=2.0)
    note = _obj(101, "Written Note", containable=True, contain_size=1.0)
    pit = _obj(200, "Deep Pit")
    mv_rule = _rule(780, 200, 0, 0)
    wb = _make_bundle([cart, note, pit], [mv_rule])

    grid, wheel = _setup_grid(), DecayTimingWheel()
    motion = AnimalMotionManager()
    contained = (101,)
    grid.set_tile(2, 2, TileState(object_id=780, contained_ids=contained, decay_eta_ms=1000))
    grid.set_tile(3, 2, TileState(object_id=200))
    set_contained_metadata_ids(("ground", 2, 2), 780, contained, (7777,))

    started = _start_cart(motion, grid, wheel, wb, [(3, 2)])
    assert started is True
    assert grid.get_tile(3, 2).object_id == 101
    assert grid.get_tile(3, 2).contained_ids == ()
    assert get_contained_metadata_ids(("ground", 2, 2), 780, contained) == (0,)
    assert get_contained_metadata_ids(("ground", 3, 2), 780, contained) == (0,)


# 2. [P1-1b] decay_ops_tile moved=True fallback (animal_motion=None) migrates metadata


def test_decay_ops_tile_moved_fallback_migrates_contained_metadata_ids() -> None:
    """Single-step fallback move (animal_motion=None) migrates contained_metadata_ids."""
    cart = _obj(780, "Escaped Horse-Drawn Cart", num_slots=4, slot_size=2.0)
    note = _obj(101, "Written Note", containable=True, contain_size=1.0)
    cart_rule = _rule(-1, 780, 0, 780, auto_decay_seconds=1, move=3)
    wb = _make_bundle([cart, note], [cart_rule])

    grid, wheel = _setup_grid(), DecayTimingWheel()
    contained = (101, 101)
    metas = (5001, 5002)

    grid.set_tile(
        4,
        4,
        TileState(
            object_id=780,
            contained_ids=contained,
            decay_eta_ms=1000,
            contained_decay_etas_ms=(0, 0),
        ),
    )
    set_contained_metadata_ids(("ground", 4, 4), 780, contained, metas)
    wheel.schedule_tile(4, 4, 780, 1000, slot_index=-1)

    _run_due(wheel, grid, wb, 1000, entities=EntityTable(), seed=42)

    assert grid.get_tile(4, 4).object_id == 0
    assert get_contained_metadata_ids(("ground", 4, 4), 780, contained) == (0, 0)

    found_coords = [
        (x, y)
        for x in range(3, 6)
        for y in range(3, 6)
        if (x, y) != (4, 4) and grid.get_tile(x, y).object_id == 780
    ]
    assert len(found_coords) == 1
    dx, dy = found_coords[0]
    assert get_contained_metadata_ids(("ground", dx, dy), 780, contained) == metas


# 3. [P2-1] Lassoed/roped/leashed wild animals must not be classified as cyclic ephemeral


def test_lassoed_wild_horse_is_not_cyclic_natural_decay() -> None:
    """#2710 Wild Horse with Lasso (and roped/leashed variants) is non-cyclic; #769 stays cyclic."""
    lasso_horse, wild_horse = _obj(2710, "Wild Horse with Lasso"), _obj(769, "Wild Horse")
    roped_horse, leashed_dog = _obj(2711, "Roped Wild Horse"), _obj(2712, "Leashed Guard Dog")

    lasso_rule = _rule(-1, 2710, 0, 769, auto_decay_seconds=1, move=2)
    wild_rule = _rule(-1, 769, 0, 769, auto_decay_seconds=5, move=2)
    roped_rule = _rule(-1, 2711, 0, 769, auto_decay_seconds=1, move=2)
    leashed_rule = _rule(-1, 2712, 0, 769, auto_decay_seconds=1, move=2)

    wb = _make_bundle(
        [lasso_horse, wild_horse, roped_horse, leashed_dog],
        [lasso_rule, wild_rule, roped_rule, leashed_rule],
    )
    tidx = build_transition_index(wb.transitions)

    assert is_cyclic_natural_decay(2710, lasso_rule, tidx, world_objects=wb.objects) is False
    assert is_cyclic_natural_decay(2711, roped_rule, tidx, world_objects=wb.objects) is False
    assert is_cyclic_natural_decay(2712, leashed_rule, tidx, world_objects=wb.objects) is False
    assert is_cyclic_natural_decay(769, wild_rule, tidx, world_objects=wb.objects) is True


# 4. [P2-2] Multi-stage offline chained decay catch-up


def test_offline_chained_decay_catches_up_to_terminal_zero() -> None:
    """Milkweed Debris #53 (60s) -> #56 (60s) -> 0 catches up completely after 723s offline."""
    debris1, debris2 = _obj(53, "Milkweed Debris"), _obj(56, "Milkweed Debris Stage 2")
    r1, r2 = _rule(-1, 53, 0, 56, auto_decay_seconds=60), _rule(-1, 56, 0, 0, auto_decay_seconds=60)
    wb = _make_bundle([debris1, debris2], [r1, r2])

    grid, wheel = _setup_grid(), DecayTimingWheel()
    grid.set_tile(5, 5, TileState(object_id=53, decay_eta_ms=60_000))
    wheel.schedule_tile(5, 5, 53, 60_000, slot_index=-1)

    for step in range(3):
        _run_due(wheel, grid, wb, 723_000 + step * 50)

    final_tile = grid.get_tile(5, 5)
    assert final_tile.object_id == 0
    assert final_tile.decay_eta_ms == 0


def test_offline_three_stage_chain_preserves_remaining_time() -> None:
    """3-stage chain (60s -> 60s -> 60s) offline 150s reaches stage 3 with 30s remaining."""
    s1, s2, s3 = _obj(10, "Fresh Compost"), _obj(11, "Warm Compost"), _obj(12, "Rich Soil")
    wb = _make_bundle(
        [s1, s2, s3],
        [
            _rule(-1, 10, 0, 11, auto_decay_seconds=60),
            _rule(-1, 11, 0, 12, auto_decay_seconds=60),
            _rule(-1, 12, 0, 0, auto_decay_seconds=60),
        ],
    )

    grid, wheel = _setup_grid(), DecayTimingWheel()
    grid.set_tile(6, 6, TileState(object_id=10, decay_eta_ms=60_000))
    wheel.schedule_tile(6, 6, 10, 60_000, slot_index=-1)

    _run_due(wheel, grid, wb, 150_000, seed=2)

    tile = grid.get_tile(6, 6)
    assert tile.object_id == 12
    assert tile.decay_eta_ms == 180_000


def test_offline_cyclic_rule_does_not_backlog_spin() -> None:
    """2-stage cyclic decay (#200 <-> #201) schedules from now_ms without backlog-spinning."""
    a, b = _obj(200, "Wild Rabbit Hole Open"), _obj(201, "Wild Rabbit Hole Closed")
    wb = _make_bundle(
        [a, b],
        [
            _rule(-1, 200, 0, 201, auto_decay_seconds=10),
            _rule(-1, 201, 0, 200, auto_decay_seconds=10),
        ],
    )

    grid, wheel = _setup_grid(), DecayTimingWheel()
    grid.set_tile(7, 7, TileState(object_id=200, decay_eta_ms=10_000))
    wheel.schedule_tile(7, 7, 200, 10_000, slot_index=-1)

    events = _run_due(wheel, grid, wb, 1_000_000, seed=3)

    tile = grid.get_tile(7, 7)
    assert tile.object_id == 201
    assert tile.decay_eta_ms == 1_010_000
    assert len(events) == 1


# 8. [R2-P1-3] Player container self-decay migrates held/worn/mounted metadata


def test_player_container_self_decay_migrates_held_worn_mount_metadata() -> None:
    """Self-decaying held/worn/mounted containers migrate metadata and clear stale keys."""
    objs = [
        _obj(861, "Old Hand Cart", num_slots=3, slot_size=2.0),
        _obj(846, "Broken Hand Cart", num_slots=3, slot_size=2.0, blocks_walking=True),
        _obj(198, "Backpack", num_slots=2, slot_size=1.0, clothing="p"),
        _obj(199, "Worn Backpack", num_slots=2, slot_size=1.0, clothing="p"),
        _obj(778, "Horse Cart", num_slots=2, slot_size=2.0, rideable=True, speed_mult=1.5),
        _obj(780, "Stopped Cart", num_slots=2, slot_size=2.0, rideable=False),
        _obj(101, "Written Note", containable=True, contain_size=1.0),
    ]
    wb = _make_bundle(
        objs,
        [_rule(-1, s, 0, d, auto_decay_seconds=1) for s, d in ((861, 846), (198, 199), (778, 780))],
    )
    grid, wheel, entities = _setup_grid(), DecayTimingWheel(), EntityTable()
    ent = entities.spawn_player(session_id=1, identifier="p42", object_id=19, x=5, y=5)
    eid = ent.entity_id
    ent.held_object_id, ent.held_decay_eta_ms, ent.held_contained_ids = 861, 1000, (101, 101)
    ent.held_contained_etas_ms = (0, 0)
    ent.clothing_slots, ent.clothing_decay_etas_ms = {"p": 198}, {"p": 1000}
    ent.clothing_contained, ent.clothing_contained_etas_ms = {"p": [101]}, {"p": [0]}
    ent.mounted_object_id, ent.mounted_decay_eta_ms, ent.mounted_contained_ids = 778, 1000, (101,)
    ent.mounted_contained_etas_ms = (0,)
    set_contained_metadata_ids(("held", eid, 0), 861, (101, 101), (701, 702))
    set_contained_metadata_ids(("worn", eid, "p"), 198, (101,), (703,))
    set_contained_metadata_ids(("mounted", eid, 0), 778, (101,), (704,))
    _run_player_decays(entities, grid, wheel, wb, 1000)
    assert get_contained_metadata_ids(("held", eid, 0), 861, (101, 101)) == (0, 0)
    assert get_contained_metadata_ids(("worn", eid, "p"), 199, (101,)) == (703,)
    assert get_contained_metadata_ids(("mounted", eid, 0), 778, (101,)) == (0,)
    tiles = [(x, y, grid.get_tile(x, y).object_id) for x in range(11) for y in range(11)]
    assert [
        get_contained_metadata_ids(("ground", x, y), 846, (101, 101))
        for x, y, o in tiles
        if o == 846
    ] == [(701, 702)]
    assert [
        get_contained_metadata_ids(("ground", x, y), 780, (101,)) for x, y, o in tiles if o == 780
    ] == [(704,)]


# 9. [R2-P1-4] Running Paver is player machinery, not cyclic natural decay


def test_running_paver_is_not_cyclic_natural_decay() -> None:
    """Player-built Running Paver variants must remain persistent (not ephemeral)."""
    r = _rule(-1, 4425, 0, 4425, auto_decay_seconds=1, move=7)
    wb = _make_bundle([_obj(4425, "Running Paver West")], [r])
    assert (
        is_cyclic_natural_decay(4425, r, build_transition_index(wb.transitions), wb.objects)
        is False
    )


# 10. [R2-P1-5 & R2-P2-5] Death drop failure safety & 0-slot mount metadata cleanup


def test_death_drop_failure_and_zero_slot_mount_metadata_safety() -> None:
    """Failed drops never overwrite ground metadata; 0-slot dismounts clear mounted key."""
    objs = [
        _obj(780, "Cart", num_slots=2, slot_size=2.0),
        _obj(101, "Note", containable=True, contain_size=1.0),
        _obj(200, "Wall", blocks_walking=True),
        _obj(781, "Empty Saddle", num_slots=0),
    ]
    wb = _make_bundle(objs, [_rule(780, -1, 0, 781)])
    tidx, grid, wheel = build_transition_index(wb.transitions), _setup_grid(), DecayTimingWheel()
    for x in range(5, 26):
        for y in range(5, 26):
            grid.set_tile(x, y, TileState(object_id=200))
    grid.set_tile(15, 15, TileState(object_id=780, contained_ids=(101,)))
    set_contained_metadata_ids(("ground", 15, 15), 780, (101,), (999,))
    ent = PlayerEntity(entity_id=99, identifier="p99", object_id=19, x=15, y=15)
    ent.held_object_id, ent.held_contained_ids, ent.held_contained_etas_ms = 780, (101,), (0,)
    ent.mounted_object_id, ent.mounted_contained_ids, ent.mounted_contained_etas_ms = (
        780,
        (101,),
        (0,),
    )
    set_contained_metadata_ids(("held", 99, 0), 780, (101,), (123,))
    set_contained_metadata_ids(("mounted", 99, 0), 780, (101,), (456,))
    drop_player_belongings(
        ent,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        epoch_seconds=60,
        now_ms=1000,
        changed_tiles_by_chunk={},
        world_objects=wb.objects,
    )
    assert get_contained_metadata_ids(("ground", 15, 15), 780, (101,)) == (999,)
    assert get_contained_metadata_ids(("held", 99, 0), 780, (101,)) == (0,)
    assert get_contained_metadata_ids(("mounted", 99, 0), 780, (101,)) == (0,)


# 11. [R2-P2-3] Tile and player slot unfit spill preserves spilled metadata_id


def test_slot_unfit_spill_preserves_metadata_on_tile_and_player() -> None:
    """Unfit slot decay spill carries the popped slot metadata_id onto the ground tile."""
    objs = [
        _obj(198, "Bag", num_slots=2, slot_size=1.0),
        _obj(301, "Small", containable=True, contain_size=1.0),
        _obj(302, "Big", containable=True, contain_size=2.0),
    ]
    wb = _make_bundle(objs, [_rule(-1, 301, 0, 302, auto_decay_seconds=1)])
    tidx, grid, wheel = build_transition_index(wb.transitions), _setup_grid(), DecayTimingWheel()
    grid.set_tile(4, 4, TileState(198, (301, 301), contained_decay_etas_ms=(1000, 9000)))
    set_contained_metadata_ids(("ground", 4, 4), 198, (301, 301), (111, 222))
    process_contained_slot_decay(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx,
        world_bundle=wb,
        epoch_seconds=60,
        x=4,
        y=4,
        slot_idx=0,
        expected_oid=301,
        expected_eta_ms=1000,
        now_ms=1000,
        rng=_TestRng(1),
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert get_contained_metadata_ids(("ground", 4, 4), 198, (301,)) == (222,)
    assert [
        grid.get_tile(x, y).metadata_id
        for x in range(10)
        for y in range(10)
        if grid.get_tile(x, y).object_id == 302
    ] == [111]
    entities = EntityTable()
    ent = entities.spawn_player(session_id=2, identifier="p43", object_id=19, x=12, y=12)
    ent.held_object_id, ent.held_contained_ids = 198, (301, 301)
    ent.held_contained_etas_ms = (1000, 9000)
    set_contained_metadata_ids(("held", ent.entity_id, 0), 198, (301, 301), (333, 444))
    _run_player_decays(entities, grid, wheel, wb, 1000)
    assert get_contained_metadata_ids(("held", ent.entity_id, 0), 198, (301,)) == (444,)
    assert (grid.get_tile(12, 12).object_id, grid.get_tile(12, 12).metadata_id) == (302, 333)


# 12. [R2-P2-4] 3-cycle with metadata_id > 0 stops catchup after 1 cycle


def test_offline_three_cycle_with_metadata_terminates_without_spin() -> None:
    """3-stage decay cycle with metadata_id>0 must not spin across 10h offline backlog."""
    wb = _make_bundle(
        [_obj(50, "Milkweed"), _obj(51, "Flowering"), _obj(52, "Fruiting")],
        [_rule(-1, a, 0, b, auto_decay_seconds=20) for a, b in ((50, 51), (51, 52), (52, 50))],
    )
    grid, wheel = _setup_grid(), DecayTimingWheel()
    grid.set_tile(2, 2, TileState(object_id=50, metadata_id=999, decay_eta_ms=1000))
    wheel.schedule_tile(2, 2, 50, 1000)
    events = _run_due(wheel, grid, wb, 36_001_000)
    assert len(events) <= 3 and grid.get_tile(2, 2).decay_eta_ms > 36_001_000
