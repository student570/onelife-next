"""Wave 2 regression tests: sub-container decay, floor decay stale ETA, and animal motion."""

from __future__ import annotations

import random

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.world.animal_motion import AnimalMotionManager
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops import (
    FLOOR_DECAY_SLOT_INDEX,
    process_due_decays,
    process_player_item_decays,
)
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel, encode_sub_slot_index


def _obj(
    oid: int,
    name: str,
    *,
    num_slots: int = 0,
    slot_size: float = 1.0,
    contain_size: float = 1.0,
    floor: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=False,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=True,
        contain_size=contain_size,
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
        num_slots=num_slots,
        slot_size=slot_size,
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
        floor=floor,
        floor_hugging=False,
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=False,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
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
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
        move=0,
        desired_move_dist=1,
        actor_change_chance=1.0,
        target_change_chance=1.0,
        new_actor_no_change=-1,
        new_target_no_change=-1,
        source_kind="test",
    )


def _bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=1,
        source_commit="test",
        objects=objects,
        transitions=transitions,
        categories={},
        ground_heat={0: 0.0},
    )


# ---------------------------------------------------------------------------
# P1-4: Sub-container decay to 0 or num_slots <= 0 spills level-2 items & cancels timers
# ---------------------------------------------------------------------------


def test_p1_4_ground_subcontainer_decay_spills_items_and_cancels_timers() -> None:
    cart = _obj(200, "Cart", num_slots=4, slot_size=2.0)
    basket_decay0 = _obj(201, "Fragile Basket", num_slots=3, slot_size=1.0, contain_size=1.5)
    basket_shrink = _obj(202, "Burning Basket", num_slots=3, slot_size=1.0, contain_size=1.5)
    ash = _obj(203, "Ash Pile", num_slots=0, contain_size=1.0)
    berry = _obj(204, "Berry", contain_size=0.5)
    objs = {200: cart, 201: basket_decay0, 202: basket_shrink, 203: ash, 204: berry}
    transitions = (
        _rule(-1, 201, 0, 0, auto_decay_seconds=10),
        _rule(-1, 202, 0, 203, auto_decay_seconds=10),
        _rule(-1, 204, 0, 0, auto_decay_seconds=100),
    )
    bundle = _bundle(objs, transitions)
    t_index = build_transition_index(transitions)
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []

    # Case A: sub-container 201 decays to 0 while holding berry 204
    grid.set_tile(
        5,
        5,
        TileState(
            object_id=200,
            contained_ids=(201,),
            contained_decay_etas_ms=(1_000,),
            contained_sub_ids=((204,),),
            contained_sub_etas_ms=((50_000,),),
        ),
    )
    wheel.schedule_tile(5, 5, 201, 1_000, slot_index=0)
    wheel.schedule_tile(5, 5, 204, 50_000, slot_index=encode_sub_slot_index(0, 0))

    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=t_index,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=1_000,
        rng=random.Random(1),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    assert grid.get_tile(5, 5).contained_ids == ()
    assert grid.get_tile(5, 5).contained_sub_ids == ()
    spilled_a = [
        (x, y)
        for x in range(3, 8)
        for y in range(3, 8)
        if (x, y) != (5, 5) and grid.get_tile(x, y).object_id == 204
    ]
    assert len(spilled_a) == 1
    due_later = wheel.pop_due(60_000)
    assert not any((e.x, e.y) == (5, 5) for e in due_later)

    # Case B: sub-container 202 decays to 203 (num_slots == 0) while holding two berries
    wheel2 = DecayTimingWheel()
    grid2 = ChunkGrid()
    grid2.set_tile(
        10,
        10,
        TileState(
            object_id=200,
            contained_ids=(202,),
            contained_decay_etas_ms=(2_000,),
            contained_sub_ids=((204, 204),),
            contained_sub_etas_ms=((60_000, 65_000),),
        ),
    )
    wheel2.schedule_tile(10, 10, 202, 2_000, slot_index=0)
    wheel2.schedule_tile(10, 10, 204, 60_000, slot_index=encode_sub_slot_index(0, 0))
    wheel2.schedule_tile(10, 10, 204, 65_000, slot_index=encode_sub_slot_index(0, 1))

    process_due_decays(
        timing_wheel=wheel2,
        grid=grid2,
        transition_index=t_index,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=2_000,
        rng=random.Random(2),  # noqa: S311
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert grid2.get_tile(10, 10).contained_ids == (203,)
    assert grid2.get_tile(10, 10).contained_sub_ids == ()
    spilled_b = [
        (x, y)
        for x in range(8, 13)
        for y in range(8, 13)
        if (x, y) != (10, 10) and grid2.get_tile(x, y).object_id == 204
    ]
    assert len(spilled_b) == 2
    due_b = wheel2.pop_due(100_000)
    assert not any((e.x, e.y) == (10, 10) for e in due_b)


def test_p1_4_player_held_subcontainer_decay_spills_level2_items() -> None:
    cart = _obj(200, "Cart", num_slots=4, slot_size=2.0)
    basket = _obj(201, "Fragile Basket", num_slots=3, slot_size=1.0, contain_size=1.5)
    berry = _obj(204, "Berry", contain_size=0.5)
    objs = {200: cart, 201: basket, 204: berry}
    transitions = (_rule(-1, 201, 0, 0, auto_decay_seconds=10),)
    bundle = _bundle(objs, transitions)
    t_index = build_transition_index(transitions)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    entities = EntityTable()
    p = entities.spawn_player(1, "Carrier", x=4, y=4, age=20.0)
    p.held_object_id = 200
    p.held_contained_ids = (201,)
    p.held_contained_etas_ms = (1_000,)
    p.held_contained_sub_ids = ((204,),)
    p.held_contained_sub_etas_ms = ((0,),)

    dirty = process_player_item_decays(
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_index,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=1_000,
        rng=random.Random(3),  # noqa: S311
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert dirty is True
    assert p.held_contained_ids == ()
    assert p.held_contained_sub_ids == ()
    spilled = [
        (x, y) for x in range(2, 7) for y in range(2, 7) if grid.get_tile(x, y).object_id == 204
    ]
    assert len(spilled) == 1


# ---------------------------------------------------------------------------
# P2-7: _process_floor_decay stale ETA guard
# ---------------------------------------------------------------------------


def test_p2_7_floor_decay_ignores_stale_eta() -> None:
    floor_id = 400
    objs = {floor_id: _obj(floor_id, "Temp Floor", floor=True)}
    transitions = (_rule(-1, floor_id, 0, 0, auto_decay_seconds=10),)
    bundle = _bundle(objs, transitions)
    t_index = build_transition_index(transitions)
    grid = ChunkGrid()
    wheel = DecayTimingWheel()

    # Tile has newer floor_decay_eta_ms=5000, while timing_wheel holds stale eta=1000
    grid.set_tile(2, 2, TileState(object_id=0, floor_id=floor_id, floor_decay_eta_ms=5_000))
    wheel.schedule_tile(2, 2, floor_id, 1_000, slot_index=FLOOR_DECAY_SLOT_INDEX)

    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=t_index,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=1_500,
        rng=random.Random(7),  # noqa: S311
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    # Stale timer must NOT delete the newer floor
    assert grid.get_tile(2, 2).floor_id == floor_id
    assert grid.get_tile(2, 2).floor_decay_eta_ms == 5_000

    # Matching ETA decays normally
    wheel.schedule_tile(2, 2, floor_id, 5_000, slot_index=FLOOR_DECAY_SLOT_INDEX)
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=t_index,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=5_000,
        rng=random.Random(7),  # noqa: S311
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert grid.get_tile(2, 2).floor_id == 0


# ---------------------------------------------------------------------------
# P2-8: animal_motion preserves/spills contained_ids on transform & cancels dest main timer
# ---------------------------------------------------------------------------


def test_p2_8_animal_motion_transform_preserves_contained_and_cancels_dest_timer() -> None:
    animal_a = _obj(600, "Pack Llama", num_slots=2, slot_size=2.0)
    animal_b = _obj(601, "Fed Llama", num_slots=2, slot_size=2.0)
    food_tile = _obj(602, "Grass Clump")
    cargo = _obj(603, "Cargo Item", contain_size=1.0)
    objs = {600: animal_a, 601: animal_b, 602: food_tile, 603: cargo}
    # Moving collision rule: animal_a (600) + food_tile (602) -> leaves 0, becomes animal_b (601)
    transitions = (
        _rule(600, 602, 0, 601),
        _rule(-1, 602, 0, 0, auto_decay_seconds=30),
    )
    bundle = _bundle(objs, transitions)
    t_index = build_transition_index(transitions)
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    motion = AnimalMotionManager()

    # Origin (0,0) has animal_a carrying cargo 603
    grid.set_tile(
        0,
        0,
        TileState(object_id=600, contained_ids=(603,), contained_decay_etas_ms=(0,)),
    )
    # Destination (1,0) has food_tile 602 with an active main decay timer
    grid.set_tile(1, 0, TileState(object_id=602, decay_eta_ms=9_000))
    wheel.schedule_tile(1, 0, 602, 9_000, slot_index=-1)

    motion.start_motion(
        x=0,
        y=0,
        object_id=600,
        path=[(1, 0), (2, 0)],
        now_ms=1_000,
        time_stretch=1.0,
        ephemeral=False,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_index,
        world_bundle=bundle,
        epoch_seconds=3600,
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    dest_tile = grid.get_tile(1, 0)
    assert dest_tile.object_id == 601
    assert dest_tile.contained_ids == (603,)
    # Old main decay timer for 602 at (1, 0) must be cancelled
    due = wheel.pop_due(20_000)
    assert not any(e.x == 1 and e.y == 0 and e.expected_object_id == 602 for e in due)


# P2-5: timing_wheel.rebuild_from_grid supports is_ephemeral_fn


def test_p2_5_rebuild_from_grid_respects_is_ephemeral_fn() -> None:
    grid = ChunkGrid()
    grid.set_tile(1, 1, TileState(object_id=301, decay_eta_ms=5_000))
    grid.set_tile(40, 1, TileState(object_id=302, decay_eta_ms=5_000))

    wheel = DecayTimingWheel()
    restored = wheel.rebuild_from_grid(grid, is_ephemeral_fn=lambda oid: oid == 301)
    assert restored == 2
    assert wheel.has_timers_in_chunk((0, 0)) is True
    assert wheel.has_persistent_timers_in_chunk((0, 0)) is False
    assert wheel.has_timers_in_chunk((1, 0)) is True
    assert wheel.has_persistent_timers_in_chunk((1, 0)) is True

    # Default (is_ephemeral_fn=None) keeps backwards-compatible persistent behavior
    wheel_default = DecayTimingWheel()
    wheel_default.rebuild_from_grid(grid)
    assert wheel_default.has_persistent_timers_in_chunk((0, 0)) is True
