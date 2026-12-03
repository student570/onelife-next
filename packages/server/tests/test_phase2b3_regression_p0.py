"""Phase 2B-3.5 P0/P1 regression tests: held ETA, multi-slot conflict, guards, metadata."""

from __future__ import annotations

import random
from pathlib import Path

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops import process_due_decays
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel


def _obj(oid: int, name: str, **kw: object) -> ServerObjectDef:
    base = ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=False,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=True,
        contain_size=1.0,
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
        num_slots=0,
        slot_size=0.0,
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
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=-1,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )
    return msgspec.structs.replace(base, **kw)  # type: ignore[arg-type]


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
    target_change_chance: float = 1.0,
    new_target_no_change: int = -1,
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
        desired_move_dist=0,
        target_change_chance=target_change_chance,
        new_target_no_change=new_target_no_change,
    )


def test_cross_tick_held_decay_eta_preservation_and_death_drop(tmp_path: Path) -> None:
    """pickup/take -> advance time -> drop/put/death preserves remaining held_decay_eta_ms."""
    berry = _obj(20, "Berry")
    rot = _obj(21, "Rot")
    grave = _obj(87, "Grave", permanent=True, death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="held-eta",
        objects={20: berry, 21: rot, 87: grave},
        categories={},
        transitions=(_rule(-1, 20, 0, 21, auto_decay_seconds=20),),
        ground_heat={0: 0.0},
    )
    worker = PersistenceWorker(tmp_path / "held_eta.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [1000.0]
    try:
        engine = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        engine.schedule_tile_with_decay(1, 0, 20, now_ms=1_000_000)
        ent, _ = engine.spawn_player_session(1, "eve")
        ent.food = 18
        engine.step_once()

        # Advance 10s, pickup Berry (eta 1_020_000), advance 5s, drop -> eta stays 1_020_000
        clk[0] = 1010.0
        engine.enqueue_command(1, TileAction(seq=1, action="pickup", x=1, y=0))
        engine.step_once()
        assert ent.held_decay_eta_ms == 1_020_000

        clk[0] = 1015.0
        engine.enqueue_command(1, TileAction(seq=2, action="drop", x=1, y=0))
        engine.step_once()
        assert engine.grid.get_tile(1, 0).decay_eta_ms == 1_020_000

        # Pick up again and starve -> held berry decays to rot(21) at 1035s then drops on death
        engine.enqueue_command(1, TileAction(seq=3, action="pickup", x=1, y=0))
        engine.step_once()
        ent.food = 1
        clk[0] = 1035.0
        engine.step_once()
        dropped_rot = [
            engine.grid.get_tile(x, y)
            for x in range(-2, 3)
            for y in range(-2, 3)
            if engine.grid.get_tile(x, y).object_id == 21
        ]
        assert len(dropped_rot) == 1
    finally:
        worker.shutdown_and_flush()


def test_same_tick_multislot_and_main_tile_restretch_no_miskill() -> None:
    """4-slot identical items (2 due, 2 fresh) and main-tile restretch do not mis-kill."""
    big_box = _obj(10, "BigBox", num_slots=4, slot_size=1.0, slot_time_stretch=0.5)
    small_box = _obj(11, "SmallBox", num_slots=4, slot_size=1.0, slot_time_stretch=1.0)
    apple = _obj(20, "Apple")
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="multislot",
        objects={10: big_box, 11: small_box, 20: apple},
        categories={},
        transitions=(
            _rule(-1, 20, 0, 0, auto_decay_seconds=10),
            _rule(-1, 10, 0, 11, auto_decay_seconds=10),
        ),
        ground_heat={0: 0.0},
    )
    idx = build_transition_index(bundle.transitions)
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    grid.set_tile(
        0,
        0,
        TileState(
            object_id=11,
            contained_ids=(20, 20, 20, 20),
            contained_decay_etas_ms=(5_000, 5_000, 30_000, 30_000),
        ),
    )
    wheel.schedule_tile(0, 0, 20, 5_000, slot_index=0)
    wheel.schedule_tile(0, 0, 20, 5_000, slot_index=1)
    wheel.schedule_tile(0, 0, 20, 30_000, slot_index=2)
    wheel.schedule_tile(0, 0, 20, 30_000, slot_index=3)

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    process_due_decays(
        timing_wheel=wheel,
        grid=grid,
        transition_index=idx,
        world_bundle=bundle,
        epoch_seconds=0,
        now_ms=5_000,
        rng=random.Random(1),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    st = grid.get_tile(0, 0)
    assert st.contained_ids == (20, 20)
    assert st.contained_decay_etas_ms == (30_000, 30_000)

    # Main-tile restretch extends slot 0 ETA while old slot 0 timer is in same pop_due batch
    grid2 = ChunkGrid()
    wheel2 = DecayTimingWheel()
    grid2.set_tile(
        0,
        0,
        TileState(
            object_id=10,
            contained_ids=(20,),
            decay_eta_ms=5_000,
            contained_decay_etas_ms=(5_000,),
        ),
    )
    wheel2.schedule_tile(0, 0, 10, 5_000, slot_index=-1)
    wheel2.schedule_tile(0, 0, 20, 5_000, slot_index=0)
    process_due_decays(
        timing_wheel=wheel2,
        grid=grid2,
        transition_index=idx,
        world_bundle=bundle,
        epoch_seconds=0,
        now_ms=5_000,
        rng=random.Random(1),  # noqa: S311
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    # Main tile ran first (offset==0 preserved), and due slot item decays on schedule
    assert grid2.get_tile(0, 0).object_id == 11
    assert grid2.get_tile(0, 0).contained_ids == ()


def test_evaporation_guards_use_transform_and_metadata_preservation(tmp_path: Path) -> None:
    """Non-empty put/wear/mount blocked; use container transform & metadata_id preserved."""
    pack = _obj(10, "Pack", num_slots=2, slot_size=1.0, clothing="p")
    small_pack = _obj(11, "SmallPack", num_slots=1, slot_size=1.0, clothing="p")
    cart = _obj(40, "Cart", num_slots=2, slot_size=1.0, rideable=True, speed_mult=2.0)
    berry = _obj(20, "Berry")
    knife = _obj(50, "Knife")
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="guards",
        objects={10: pack, 11: small_pack, 20: berry, 40: cart, 50: knife},
        categories={},
        transitions=(_rule(50, 10, 50, 11),),
        ground_heat={0: 0.0},
    )
    p_nonempty = PlayerSnapshot(
        entity_id=1, x=0, y=0, facing=0, held_object_id=10, held_contained_ids=(20,)
    )
    d_put = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="put", x=1, y=0)),),
        players={1: p_nonempty},
        tiles={(1, 0): TileSnapshot(10)},
        world_objects=bundle.objects,
        now_ms=1000,
    )
    assert not d_put.held_changes and not d_put.tile_changes

    d_wear = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="wear", x=0, y=0)),),
        players={1: p_nonempty},
        tiles={(0, 0): TileSnapshot(0)},
        world_objects=bundle.objects,
        now_ms=1000,
    )
    assert len(d_wear.clothing_changes) == 1
    assert ("p", (20,)) in d_wear.clothing_changes[0].new_clothing_contained_ids

    p_empty = PlayerSnapshot(entity_id=1, x=0, y=0, facing=0, held_object_id=0)
    d_mount = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="mount", x=1, y=0)),),
        players={1: p_empty},
        tiles={(1, 0): TileSnapshot(40, contained_ids=(20,))},
        world_objects=bundle.objects,
        now_ms=1000,
    )
    assert len(d_mount.mount_changes) == 1
    assert d_mount.mount_changes[0].new_mounted_contained_ids == (20,)

    # Legacy v1/v2 snapshot (empty contained_decay_etas_ms) + metadata_id preservation on put/take
    d_legacy_put = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=4, action="put", x=1, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=0, held_object_id=20)},
        tiles={
            (1, 0): TileSnapshot(10, contained_ids=(20,), metadata_id=77, decay_time_stretch=0.8)
        },
        world_objects=bundle.objects,
        now_ms=1000,
    )
    assert d_legacy_put.tile_changes[0].contained_decay_etas_ms == (0, 0)
    assert d_legacy_put.tile_changes[0].metadata_id == 77
    assert d_legacy_put.tile_changes[0].decay_time_stretch == 0.8

    # Ground container `use` transformation preserves slot 0 and drops overflow slot 1 in TickEngine
    worker = PersistenceWorker(tmp_path / "use_ov.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    try:
        engine = TickEngine(world_bundle=bundle, persistence=worker, persisted_chunks=persisted)
        engine.grid.set_tile(1, 0, TileState(object_id=10, contained_ids=(20, 20), metadata_id=77))
        ent, _ = engine.spawn_player_session(1, "eve")
        ent.held_object_id = 50
        engine.enqueue_command(1, TileAction(seq=5, action="use", x=1, y=0))
        engine.step_once()
        st = engine.grid.get_tile(1, 0)
        assert st.object_id == 11 and st.contained_ids == (20,) and st.metadata_id == 77
        adj = [
            engine.grid.get_tile(x, y).object_id
            for x in range(0, 3)
            for y in range(-1, 2)
            if (x, y) != (1, 0) and engine.grid.get_tile(x, y).object_id == 20
        ]
        assert len(adj) == 1
    finally:
        worker.shutdown_and_flush()
