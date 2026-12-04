"""Phase 2B-3 tests: containers, slot_time_stretch, 6-slot clothing, mounting, and decay."""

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
from onelife_server.core.containers import (
    can_mount_object,
    can_put_in_container,
    compute_effective_speed_mult,
    resolve_wear_slot,
    restretch_eta_on_transform,
    stretch_eta_on_put,
    unstretch_eta_on_remove,
)
from onelife_server.core.physiology import compute_clothing_r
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


def _decay(target: int, new_target: int, seconds: int) -> TransitionRule:
    return TransitionRule(
        actor=-1,
        target=target,
        new_actor=0,
        new_target=new_target,
        auto_decay_seconds=seconds,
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
    )


def test_container_capacity_size_lock_and_antirecursion() -> None:
    """Validate num_slots, containable, contain_size <= slot_size, lock, anti-recursion."""
    basket = _obj(10, "Basket", num_slots=2, slot_size=1.0, slot_time_stretch=0.5)
    locked_box = _obj(11, "LockedBox", num_slots=2, slot_size=1.0, slots_locked=True)
    apple = _obj(20, "Apple", contain_size=1.0)
    boulder = _obj(21, "Boulder", containable=False, contain_size=1.0)
    log = _obj(22, "Log", containable=True, contain_size=2.0)

    assert can_put_in_container(basket, apple, (), container_id=10, item_id=20)
    assert can_put_in_container(basket, apple, (20,), container_id=10, item_id=20)
    assert not can_put_in_container(basket, apple, (20, 20), container_id=10, item_id=20)
    assert not can_put_in_container(locked_box, apple, (), container_id=11, item_id=20)
    assert not can_put_in_container(basket, boulder, (), container_id=10, item_id=21)
    assert not can_put_in_container(basket, log, (), container_id=10, item_id=22)
    assert not can_put_in_container(basket, basket, (), container_id=10, item_id=10)


def test_slot_time_stretch_put_take_and_transform() -> None:
    """Verify map.cpp:8244 (put), 8387 (remove), and 8985-8986 (transform) formulas."""
    now = 10_000
    world_eta = 20_000  # 10s remaining
    # 0.25x stretch => 4x slower decay => 40s remaining
    stretched = stretch_eta_on_put(world_eta, now, 0.25)
    assert stretched == 50_000
    # Removing back to world => 10s remaining
    assert unstretch_eta_on_remove(stretched, now, 0.25) == 20_000
    # Container transforms from 0.25x to 0.5x => remaining 40s * (0.25 / 0.5) = 20s
    restretched = restretch_eta_on_transform(stretched, now, 0.25, 0.5)
    assert restretched == 30_000


def test_step_kernel_put_take_and_held_container_pickup_drop() -> None:
    """Verify put/take on ground container and pickup/drop preserving contained items & ETAs."""
    basket = _obj(10, "Basket", num_slots=2, slot_size=1.0, slot_time_stretch=0.5)
    berry = _obj(20, "Berry", contain_size=1.0)
    berry_rot = _obj(21, "Rotten Berry")
    decay_rule = _decay(20, 21, 10)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="test",
        objects={10: basket, 20: berry, 21: berry_rot},
        categories={},
        transitions=(decay_rule,),
        ground_heat={0: 0.0},
    )
    idx = build_transition_index(bundle.transitions)
    p = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=0,
        held_object_id=20,
        held_decay_eta_ms=11_000,
    )
    t_snap = TileSnapshot(object_id=10)
    d_put = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="put", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): t_snap},
        world_objects=bundle.objects,
        now_ms=1_000,
        transition_index=idx,
        world_bundle=bundle,
    )
    assert d_put.held_changes[0].new_held_object_id == 0
    assert d_put.tile_changes[0].contained_ids == (20,)
    # 10s remaining / 0.5 stretch = 20s => 21_000
    assert d_put.tile_changes[0].contained_decay_etas_ms == (21_000,)

    # Pick up the basket with the berry inside, then drop it at (0, 1)
    p_empty = PlayerSnapshot(entity_id=1, x=0, y=0, facing=0, held_object_id=0)
    t_full = TileSnapshot(
        object_id=10,
        contained_ids=(20,),
        contained_decay_etas_ms=(21_000,),
    )
    d_pick = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="pickup", x=1, y=0)),),
        players={1: p_empty},
        tiles={(1, 0): t_full},
        world_objects=bundle.objects,
        now_ms=1_000,
        transition_index=idx,
        world_bundle=bundle,
    )
    assert d_pick.held_changes[0].new_held_object_id == 10
    assert d_pick.held_changes[0].new_held_contained_ids == (20,)
    assert d_pick.held_changes[0].new_held_contained_etas_ms == (21_000,)

    # Take from container back to hand: unstretches ETA back to 11_000
    d_take = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="take", x=1, y=0, slot_index=0)),),
        players={1: p_empty},
        tiles={(1, 0): t_full},
        world_objects=bundle.objects,
        now_ms=1_000,
        transition_index=idx,
        world_bundle=bundle,
    )
    assert d_take.held_changes[0].new_held_object_id == 20
    assert d_take.held_changes[0].new_held_decay_eta_ms == 11_000
    assert d_take.tile_changes[0].contained_ids == ()


def test_container_decay_preservation_and_shrink_overflow_drop() -> None:
    """Verify server.cpp:27305-27347 & map.cpp:6548-6560 container transform decay + overflow."""
    big_box = _obj(10, "BigBox", num_slots=2, slot_size=1.0, slot_time_stretch=0.5)
    small_box = _obj(11, "SmallBox", num_slots=1, slot_size=1.0, slot_time_stretch=1.0)
    apple = _obj(20, "Apple", contain_size=1.0)
    rot = _obj(21, "Rot", contain_size=1.0)
    t_box = _decay(10, 11, 10)
    t_apple = _decay(20, 21, 10)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="test",
        objects={10: big_box, 11: small_box, 20: apple, 21: rot},
        categories={},
        transitions=(t_box, t_apple),
        ground_heat={0: 0.0},
    )
    idx = build_transition_index(bundle.transitions)
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    grid.set_tile(
        0,
        0,
        TileState(
            object_id=10,
            contained_ids=(20, 20),
            decay_eta_ms=5_000,
            decay_time_stretch=0.5,
            contained_decay_etas_ms=(25_000, 35_000),
        ),
    )
    wheel.schedule_tile(0, 0, 10, 5_000, slot_index=-1)
    wheel.schedule_tile(0, 0, 20, 25_000, slot_index=0)
    wheel.schedule_tile(0, 0, 20, 35_000, slot_index=1)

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
    # BigBox -> SmallBox (1 slot): slot 0 kept and restretched (20s * 0.5 / 1.0 = 10s -> 15_000)
    center = grid.get_tile(0, 0)
    assert center.object_id == 11
    assert center.contained_ids == (20,)
    assert center.contained_decay_etas_ms == (15_000,)
    # Overflow slot 1 dropped onto adjacent empty tile (30s * 0.5 + 5_000 = 20_000)
    adj_apples = [
        grid.get_tile(x, y)
        for x in range(-1, 2)
        for y in range(-1, 2)
        if (x, y) != (0, 0) and grid.get_tile(x, y).object_id == 20
    ]
    assert len(adj_apples) == 1
    assert adj_apples[0].decay_eta_ms == 20_000


def test_six_slot_clothing_insulation_and_mount_speed() -> None:
    """Verify 6-slot wear/unwear (including s + s2), insulation R, and riding speed_mult."""
    hat = _obj(30, "Hat", clothing="h", r_value=0.5)
    shoe1 = _obj(31, "ShoeL", clothing="s", r_value=0.8, speed_mult=1.1)
    shoe2 = _obj(32, "ShoeR", clothing="s", r_value=0.8, speed_mult=1.1)
    horse = _obj(40, "Horse", permanent=False, containable=False, rideable=True, speed_mult=2.0)
    world_objects = {30: hat, 31: shoe1, 32: shoe2, 40: horse}

    slots: dict[str, int] = {}
    assert resolve_wear_slot(hat, slots) == "h"
    slots["h"] = 30
    assert resolve_wear_slot(shoe1, slots) == "s"
    slots["s"] = 31
    assert resolve_wear_slot(shoe2, slots) == "s2"
    slots["s2"] = 32
    r_map = {k: world_objects[oid].r_value for k, oid in slots.items()}
    assert compute_clothing_r(r_map) > 0.0
    assert can_mount_object(horse)
    assert compute_effective_speed_mult(world_objects, slots, 0) > 1.2
    assert compute_effective_speed_mult(world_objects, slots, 40) == 2.0

    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="test",
        objects=world_objects,
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    p = PlayerSnapshot(entity_id=1, x=0, y=0, facing=0, held_object_id=30)
    d_wear = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="wear", x=0, y=0)),),
        players={1: p},
        tiles={(0, 0): TileSnapshot(0)},
        world_objects=world_objects,
        now_ms=1000,
        world_bundle=bundle,
    )
    assert d_wear.clothing_changes[0].new_clothing_slots == (("h", 30),)
    assert d_wear.held_changes[0].new_held_object_id == 0

    p_mounted_ready = PlayerSnapshot(
        entity_id=1, x=0, y=0, facing=0, held_object_id=0, clothing_slots=(("h", 30),)
    )
    d_mount = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="mount", x=1, y=0)),),
        players={1: p_mounted_ready},
        tiles={(1, 0): TileSnapshot(40)},
        world_objects=world_objects,
        now_ms=1000,
        world_bundle=bundle,
    )
    assert d_mount.mount_changes[0].new_mounted_object_id == 40
    assert d_mount.mount_changes[0].new_speed_mult == 2.0
    assert d_mount.tile_changes[0].new_object_id == 0


def test_tick_engine_death_drops_clothing_mount_and_held_container(tmp_path: Path) -> None:
    """Verify death drops worn clothing, mounted horse, and held container with items."""
    grave = _obj(87, "Grave", permanent=True, death_marker=True)
    hat = _obj(30, "Hat", clothing="h", r_value=0.5)
    horse = _obj(40, "Horse", permanent=True, containable=False, rideable=True, speed_mult=2.0)
    basket = _obj(10, "Basket", num_slots=2, slot_size=1.0)
    berry = _obj(20, "Berry")
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="death",
        objects={10: basket, 20: berry, 30: hat, 40: horse, 87: grave},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    worker = PersistenceWorker(tmp_path / "death.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [1000.0]
    try:
        engine = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        ent, _ = engine.spawn_player_session(1, "eve")
        ent.held_object_id = 10
        ent.held_contained_ids = (20,)
        ent.clothing_slots["h"] = 30
        ent.mounted_object_id = 40
        ent.food = 1
        engine.step_once()
        clk[0] = 1060.0
        bcast = engine.step_once()
        assert 1 in bcast.disconnect_session_ids
        tiles = [engine.grid.get_tile(x, y) for x in range(-2, 3) for y in range(-2, 3)]
        oids = {t.object_id for t in tiles}
        assert {87, 10, 30, 40}.issubset(oids)
        basket_tile = next(t for t in tiles if t.object_id == 10)
        assert basket_tile.contained_ids == (20,)
    finally:
        worker.shutdown_and_flush()
