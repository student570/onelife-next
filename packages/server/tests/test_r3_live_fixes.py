"""Regression tests for Round 3 live runtime playtest fixes."""

from __future__ import annotations

import random

from onelife_schema import (
    ServerObjectDef,
    ServerWorldBundle,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.step_kernel import MountChangedDelta, StepDeltas
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.world.admin_ops import _populate_aoi  # pyright: ignore[reportPrivateUsage]
from onelife_server.world.advanced_ops import compute_animal_step
from onelife_server.world.animal_motion import AnimalMotionManager, plan_animal_path
from onelife_server.world.broadcaster import MAX_NEW_CHUNKS_PER_TICK, build_tick_broadcast
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.delta_applier import apply_step_deltas
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel


def _make_obj(
    oid: int,
    name: str,
    *,
    wall_layer: bool = False,
    blocks_walking: bool = False,
    num_slots: int = 0,
    slot_size: float = 1.0,
    contain_size: float = 1.0,
    permanent: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        base_name=name,
        raw_description=name,
        biomes=(0,),
        min_pickup_age=0,
        max_pickup_age=-1,
        containable=not permanent,
        contain_size=contain_size,
        vert_slot_rot=0.0,
        permanent=permanent,
        held_in_hand=False,
        rideable=False,
        blocks_walking=blocks_walking,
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
        floor=False,
        floor_hugging=False,
        wall_layer=wall_layer,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=False,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _make_bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=1,
        data_version=437,
        source_commit="test",
        objects=objects,
        transitions=transitions,
        categories={},
        ground_heat={},
    )


def test_mount_delta_applier_preserves_nested_sub_containers() -> None:
    """R3-1: Mounting a cart with a basket containing berries preserves sub_ids & sub_etas."""
    entities = EntityTable()
    ent = entities.spawn_player(
        session_id=1,
        identifier="alice@test.local",
        character_name="Alice",
        object_id=19,
        x=10,
        y=10,
    )
    grid = ChunkGrid()
    bundle = _make_bundle({})
    deltas = StepDeltas(
        moves=(),
        tile_changes=(),
        held_changes=(),
        food_changes=(),
        clothing_changes=(),
        audit_events=(),
        mount_changes=(
            MountChangedDelta(
                entity_id=ent.entity_id,
                new_mounted_object_id=778,
                new_speed_mult=2.0,
                new_mounted_contained_ids=(292,),
                new_mounted_contained_etas_ms=(50_000,),
                new_mounted_decay_eta_ms=90_000,
                mounted_contained_sub_ids=((31, 31),),
                mounted_contained_sub_etas_ms=((60_000, 61_000),),
            ),
        ),
    )
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    apply_step_deltas(
        deltas=deltas,
        entities=entities,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=build_transition_index(bundle.transitions),
        world_bundle=bundle,
        rng_seed=1,
        epoch_seconds=1,
        now_ms=10_000,
        changed_tiles_by_chunk=changed,
    )
    assert ent.mounted_object_id == 778
    assert ent.mounted_contained_ids == (292,)
    assert ent.mounted_contained_sub_ids == ((31, 31),)
    assert ent.mounted_contained_sub_etas_ms == ((60_000, 61_000),)


def test_predator_chases_through_open_door_and_stops_on_closed_door() -> None:
    """R3-3: Wild predators step across open doors without destroying them; closed doors block."""
    open_door = _make_obj(117, "Open Pine Door", wall_layer=True, blocks_walking=False)
    closed_door = _make_obj(116, "Closed Pine Door", wall_layer=True, blocks_walking=True)
    wall = _make_obj(115, "Pine Wall", wall_layer=True, blocks_walking=True)
    bear = _make_obj(631, "Hungry Grizzly Bear", permanent=True)
    objects = {117: open_door, 116: closed_door, 115: wall, 631: bear}

    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    for wy in range(2, 9):
        grid.set_tile(5, wy, TileState(object_id=117 if wy == 5 else 115))
    grid.set_tile(6, 5, TileState(object_id=631))

    entities = EntityTable()
    player = entities.spawn_player(
        session_id=1,
        identifier="prey",
        character_name="Prey",
        object_id=19,
        x=3,
        y=5,
    )
    rule = TransitionRule(
        actor=-1,
        target=631,
        new_actor=0,
        new_target=631,
        auto_decay_seconds=1,
        epoch_auto_decay=False,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        move=1,
        desired_move_dist=4,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
    )

    path = plan_animal_path(
        x=6,
        y=5,
        rule=rule,
        players=[player],
        grid=grid,
        world_objects=objects,
        rng=random.Random(42),  # noqa: S311
    )
    assert (4, 5) in path, f"Bear should cross open door (5,5) to (4,5); got {path}"
    assert (5, 5) not in path, "Bear must not overwrite the open door tile itself"

    step_x, step_y = compute_animal_step(
        x=6,
        y=5,
        rule=rule,
        players=[player],
        grid=grid,
        world_objects=objects,
        rng=random.Random(42),  # noqa: S311
    )
    assert step_x < 5 and step_y == 5, f"Bear should cross open door (5,5); got {(step_x, step_y)}"

    mgr = AnimalMotionManager()
    bundle = _make_bundle(objects, (rule,))
    tidx = build_transition_index(bundle.transitions)
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    mgr.start_motion(
        x=6,
        y=5,
        object_id=631,
        path=[(4, 5)],
        time_stretch=1.0,
        ephemeral=True,
        now_ms=1_000,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=1,
        changed_tiles_by_chunk=changed,
        decay_events=[],
    )
    assert grid.get_tile(4, 5).object_id == 631
    assert grid.get_tile(5, 5).object_id == 117

    # Close door (116) while bear tries to step back through (5, 5) -> must be blocked
    grid.set_tile(5, 5, TileState(object_id=116))
    mgr.start_motion(
        x=4,
        y=5,
        object_id=631,
        path=[(6, 5)],
        time_stretch=1.0,
        ephemeral=True,
        now_ms=2_000,
        grid=grid,
        timing_wheel=DecayTimingWheel(),
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=1,
        changed_tiles_by_chunk=changed,
        decay_events=[],
    )
    assert grid.get_tile(4, 5).object_id == 631
    assert grid.get_tile(6, 5).object_id == 0


def test_populate_aoi_is_center_only_and_broadcaster_streams_incrementally() -> None:
    """R3-4: /tp _populate_aoi loads only 1 center chunk; broadcaster streams outer AOI."""
    grid = ChunkGrid()
    bundle = _make_bundle({})
    loaded: list[ChunkCoord] = []

    def _ensure(cc: ChunkCoord) -> None:
        if not grid.has_chunk(cc):
            grid.ensure_chunk(cc)
            loaded.append(cc)

    _populate_aoi(grid, 100, 100, bundle, world_seed=1, ensure_chunk_fn=_ensure)
    assert len(loaded) == 1, f"Expected 1 center chunk synchronously, got {len(loaded)}: {loaded}"

    entities = EntityTable()
    ent = entities.spawn_player(
        session_id=7,
        identifier="admin",
        character_name="Admin",
        object_id=19,
        x=100,
        y=100,
    )
    before = len(loaded)
    build_tick_broadcast(
        tick_number=1,
        grid=grid,
        entities=entities,
        entity_dirty=True,
        removed_ids=(),
        changed_tiles_by_chunk={},
        per_session={},
        ensure_chunk_fn=_ensure,
    )
    newly_loaded = len(loaded) - before
    assert newly_loaded <= MAX_NEW_CHUNKS_PER_TICK
    assert len(ent.aoi_chunks) <= MAX_NEW_CHUNKS_PER_TICK
