"""Comprehensive unit tests for the 12 gameplay & transition audit fixes."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ChunkDeltaBatch,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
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
    lookup_auto_decay,
    lookup_transition,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.decay_ops import find_nearest_empty_tile
from onelife_server.world.tick_engine import TickEngine


def _obj(
    oid: int,
    name: str,
    *,
    permanent: bool = False,
    num_uses: int = 1,
    num_slots: int = 0,
    slot_size: float = 1.0,
    containable: bool = True,
    contain_size: float = 1.0,
    clothing: str = "n",
    floor: bool = False,
    rideable: bool = False,
    speed_mult: float = 1.0,
    blocks_walking: bool = False,
    wall_layer: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    use_distance: int = 1,
    side_access: bool = False,
    min_pickup_age: int = 3,
    max_pickup_age: int = 100,
    food_value: int = 0,
    death_marker: bool = False,
    deadly_distance: int = 0,
    raw_description: str = "",
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=raw_description or name,
        base_name=name,
        biomes=(),
        permanent=permanent,
        min_pickup_age=min_pickup_age,
        max_pickup_age=max_pickup_age,
        containable=containable,
        contain_size=contain_size,
        vert_slot_rot=False,
        held_in_hand=False,
        rideable=rideable,
        blocks_walking=blocks_walking,
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=food_value,
        speed_mult=speed_mult,
        clothing=clothing,
        deadly_distance=deadly_distance,
        use_distance=use_distance,
        num_slots=num_slots,
        slot_size=slot_size,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=num_uses,
        use_chance=1.0,
        is_person=False,
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=death_marker,
        home_marker=False,
        floor=floor,
        floor_hugging=False,
        wall_layer=wall_layer,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=False,
        var_is_numeral=False,
        use_var_serial_numbers=False,
        side_access=side_access,
    )


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
    last_use_actor: bool = False,
    last_use_target: bool = False,
    reverse_use_actor: bool = False,
    reverse_use_target: bool = False,
    move: int = 0,
    desired_move_dist: int = 0,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=auto_decay_seconds,
        epoch_auto_decay=0,
        last_use_actor=last_use_actor,
        last_use_target=last_use_target,
        reverse_use_actor=reverse_use_actor,
        reverse_use_target=reverse_use_target,
        no_use_actor=False,
        no_use_target=False,
        move=move,
        desired_move_dist=desired_move_dist,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
    )


def _bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    objs = dict(objects)
    objs.setdefault(19, _obj(19, "Person"))
    objs.setdefault(87, _obj(87, "Grave", permanent=True, death_marker=True))
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="gameplay-audit",
        objects=objs,
        categories={},
        transitions=transitions,
        ground_heat={0: 0.0},
    )


def test_01_reverse_use_last_use_target_fallback() -> None:
    """Issue 1 [P0]: reverseUse + _LT full-state fallback for num_uses > 1 base objects."""
    bucket_water = _obj(382, "Bucket of Water", num_uses=1)
    empty_bucket = _obj(381, "Empty Bucket", num_uses=1)
    cistern_base = _obj(1096, "Stone Cistern", permanent=True, num_uses=20)
    cistern_full = _obj(1097, "Full Stone Cistern", permanent=True, num_uses=1)
    cistern_dry = _obj(1098, "Dry Cistern", permanent=True, num_uses=1)

    rules = (
        _rule(382, 1096, 381, 1097, last_use_target=True, reverse_use_target=True),
        _rule(-1, 1096, 0, 1098, auto_decay_seconds=60, last_use_target=True),
    )
    idx = build_transition_index(rules)
    objs = {
        382: bucket_water,
        381: empty_bucket,
        1096: cistern_base,
        1097: cistern_full,
        1098: cistern_dry,
    }

    # Direct lookup_transition falls back to LT=True when target > 0 and LT=False is absent
    matched, _ = lookup_transition(idx, 382, 1096, last_use_actor=False, last_use_target=False)
    assert matched is not None
    assert matched.new_actor == 381 and matched.new_target == 1097

    # Auto-decay lookup also falls back to (-1, base_id, False, True)
    decay_matched = lookup_auto_decay(idx, 1096)
    assert decay_matched is not None
    assert decay_matched.new_target == 1098

    # End-to-end step_kernel execution on base cistern (num_uses=20)
    p = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=382)
    d = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): TileSnapshot(object_id=1096)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert len(d.tile_changes) == 1 and d.tile_changes[0].new_object_id == 1097
    assert len(d.held_changes) == 1 and d.held_changes[0].new_held_object_id == 381


def test_02_empty_ground_floor_priority_and_no_generic_consume_fallback() -> None:
    """Issue 2 [P0]: Empty ground forbids (actor,-1) consume/refill & prioritizes tile.floor_id."""
    empty_bowl = _obj(235, "Clay Bowl")
    water_bowl = _obj(382, "Bowl of Water")
    berry = _obj(31, "Berry", food_value=4)
    steel_adze = _obj(462, "Steel Adze", num_uses=1)
    pine_floor = _obj(3290, "Pine Floor", floor=True)
    seed_bag = _obj(403, "Seed Bag")
    planted = _obj(402, "Planted Seed")

    rules = (
        # Generic consume/refill rules (new_target == 0) that must NOT trigger on empty ground
        _rule(235, -1, 382, 0),
        _rule(31, -1, 0, 0),
        _rule(462, -1, 0, 0, last_use_actor=True),
        # Floor removal rule
        _rule(462, 3290, 462, 0),
        # Legitimate ground placement rule (new_target > 0)
        _rule(403, -1, 0, 402),
    )
    idx = build_transition_index(rules)
    objs = {
        235: empty_bowl,
        382: water_bowl,
        31: berry,
        462: steel_adze,
        3290: pine_floor,
        403: seed_bag,
        402: planted,
    }

    # 1. Empty bowl on empty ground must NOT refill water
    d_bowl = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=235)},
        tiles={(1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert not d_bowl.held_changes and not d_bowl.tile_changes

    # 2. Food on empty ground must NOT vanish
    d_food = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=31)},
        tiles={(1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert not d_food.held_changes and not d_food.tile_changes

    # 3. 1-use Steel Adze on tile with object_id=0 & floor_id=3290 removes floor & survives!
    d_floor = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=462)},
        tiles={(1, 0): TileSnapshot(object_id=0, floor_id=3290)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert len(d_floor.tile_changes) == 1
    assert d_floor.tile_changes[0].floor_id == 0
    assert d_floor.tile_changes[0].new_object_id == 0
    assert not d_floor.held_changes or d_floor.held_changes[0].new_held_object_id == 462

    # 4. Legitimate ground placement (new_target > 0) still works on empty ground
    d_place = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=403)},
        tiles={(1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert len(d_place.tile_changes) == 1 and d_place.tile_changes[0].new_object_id == 402


def test_03_weapon_empty_ground_no_pvp_wound_trigger() -> None:
    """Issue 3 [P1]: Weapon use on empty ground must NOT trigger PvP (actor, 0, LA=True) rules."""
    bow = _obj(152, "Bow and Arrow", deadly_distance=4, use_distance=4)
    empty_bow = _obj(151, "Bow")
    arrow_wound = _obj(798, "Arrow Wound")
    knife = _obj(560, "Knife", deadly_distance=1)
    knife_wound = _obj(3816, "Knife Wound")
    snowball = _obj(2407, "Snowball", deadly_distance=3, use_distance=3)
    snow_splat = _obj(2405, "Snowball Splat")

    rules = (
        _rule(152, 0, 151, 798, last_use_actor=True),
        _rule(560, 0, 560, 3816, last_use_actor=True),
        _rule(2407, 0, 0, 2405, last_use_actor=True),
    )
    idx = build_transition_index(rules)
    objs = {
        152: bow,
        151: empty_bow,
        798: arrow_wound,
        560: knife,
        3816: knife_wound,
        2407: snowball,
        2405: snow_splat,
    }

    for weapon_id in (152, 560, 2407):
        rule_hit, _ = lookup_transition(idx, weapon_id, 0, last_use_actor=True)
        assert rule_hit is None
        d = evaluate_tick_commands(
            commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
            players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=weapon_id)},
            tiles={(1, 0): TileSnapshot(object_id=0)},
            world_objects=objs,
            now_ms=1000,
            transition_index=idx,
        )
        assert not d.tile_changes
        assert not d.held_changes


def test_04_animal_cross_chunk_dirty_and_cold_eviction_guard(tmp_path: Path) -> None:
    """Issue 4 [P1]: Cross-chunk animal motion marks both chunks dirty & resists cold eviction."""
    wolf = _obj(418, "Wolf", permanent=True, speed_mult=1.0)
    b = _bundle(
        {418: wolf},
        transitions=(_rule(-1, 418, 0, 418, auto_decay_seconds=1, move=6, desired_move_dist=3),),
    )
    worker = PersistenceWorker(tmp_path / "animal_chunk.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=b,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
            chunk_idle_unload_ms=5_000,
        )
        p1, _ = eng.spawn_player_session(1, "observer")
        p1.x, p1.y = 30, 0
        eng.grid.ensure_chunk((0, 0), mark_dirty=False)
        eng.grid.ensure_chunk((1, 0), mark_dirty=False)
        eng.grid.set_tile(31, 0, TileState(object_id=418))
        eng.grid.clear_dirty(((0, 0), (1, 0)))
        eng.schedule_tile_with_decay(31, 0, 418, now_ms=100_000)

        # Trigger auto-decay motion from (31, 0) [chunk (0,0)] -> (32, 0) [chunk (1,0)]
        clk[0] = 101.1
        eng.step_once()

        # Wolf crossed into chunk (1, 0) at (32, 0)
        assert eng.grid.get_tile(31, 0).object_id == 0
        dst_tile = eng.grid.get_tile(32, 0)
        assert dst_tile.object_id == 418
        # Fallback non-zero decay_eta_ms preserved during active motion
        assert dst_tile.decay_eta_ms > 0
        # Active motion chunk is protected from cold eviction
        assert eng._animal_motion.has_tasks_in_chunk((1, 0))  # pyright: ignore[reportPrivateUsage]

        # Directly verify AnimalMotionManager marks both origin & destination chunks dirty on cross
        g2 = ChunkGrid()
        g2.ensure_chunk((0, 0), mark_dirty=False)
        g2.ensure_chunk((1, 0), mark_dirty=False)
        g2.set_tile(31, 0, TileState(object_id=418))
        g2.clear_dirty(((0, 0), (1, 0)))
        from onelife_server.world.animal_motion import AnimalMotionManager

        mgr = AnimalMotionManager()
        mgr.start_motion(
            x=31,
            y=0,
            object_id=418,
            path=[(32, 0), (33, 0)],
            now_ms=100_000,
            time_stretch=1.0,
            ephemeral=True,
            grid=g2,
            timing_wheel=eng.timing_wheel,
            transition_index=build_transition_index(b.transitions),
            world_bundle=b,
            epoch_seconds=3600,
            changed_tiles_by_chunk={},
            decay_events=[],
        )
        assert g2.is_dirty((0, 0)) and g2.is_dirty((1, 0))
    finally:
        worker.shutdown_and_flush()


def test_05_cross_end_container_and_metadata_transfer_on_use() -> None:
    """Issue 5 [P1]: Cross-end container contents & metadata_id transfer during crafting use."""
    horse = _obj(484, "Horse")
    cart = _obj(774, "Hand Cart", num_slots=4, slot_size=2.0)
    horse_cart = _obj(779, "Horse-Drawn Cart", num_slots=4, slot_size=2.0, rideable=True)
    lasso = _obj(780, "Lasso")
    caught_cart = _obj(778, "Caught Cart", num_slots=4, slot_size=2.0)
    tag = _obj(979, "Tag")
    tagged_box = _obj(981, "Tagged Box", num_slots=2, slot_size=1.0)
    broken = _obj(999, "Broken Wood", num_slots=0)
    berry = _obj(31, "Berry")

    rules = (
        # Tile container (774) -> new tile container (779) preserving contents + metadata
        _rule(484, 774, 0, 779),
        # Tile container (774) -> new HELD container (778) (cross-end: tile -> actor)
        _rule(780, 774, 778, 0),
        # Held container (778) -> new TILE container (779) (cross-end: actor -> tile)
        _rule(778, 979, 0, 779),
        # Held container (778) -> non-container (999) overflows to ground
        _rule(778, 981, 0, 999),
    )
    idx = build_transition_index(rules)
    objs = {
        484: horse,
        774: cart,
        779: horse_cart,
        780: lasso,
        778: caught_cart,
        979: tag,
        981: tagged_box,
        999: broken,
        31: berry,
    }

    # 1. Tile->Tile container + metadata preservation (484 + 774 -> 779)
    d1 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=484)},
        tiles={
            (1, 0): TileSnapshot(
                object_id=774,
                contained_ids=(31, 31),
                contained_decay_etas_ms=(5000, 6000),
                metadata_id=42,
            )
        },
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert d1.tile_changes[0].new_object_id == 779
    assert d1.tile_changes[0].contained_ids == (31, 31)
    assert d1.tile_changes[0].metadata_id == 42

    # 2. Cross-end Tile->Actor container + metadata transfer (780 + 774 -> held 778)
    d2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=780)},
        tiles={
            (1, 0): TileSnapshot(
                object_id=774,
                contained_ids=(31,),
                contained_decay_etas_ms=(7000,),
                metadata_id=77,
            )
        },
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert d2.held_changes[0].new_held_object_id == 778
    assert d2.held_changes[0].new_held_contained_ids == (31,)
    assert d2.held_changes[0].held_metadata_id == 77

    # 3. Cross-end Actor->Tile container + metadata transfer (held 778 + tile 979 -> tile 779)
    d3 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={
            1: PlayerSnapshot(
                entity_id=1,
                x=0,
                y=0,
                facing=1,
                held_object_id=778,
                held_contained_ids=(31,),
                held_contained_etas_ms=(8000,),
                held_metadata_id=99,
            )
        },
        tiles={(1, 0): TileSnapshot(object_id=979)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert d3.tile_changes[0].new_object_id == 779
    assert d3.tile_changes[0].contained_ids == (31,)
    assert d3.tile_changes[0].metadata_id == 99

    # 4. Non-container destination overflows safely onto nearby ground
    d4 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        players={
            1: PlayerSnapshot(
                entity_id=1,
                x=0,
                y=0,
                facing=1,
                held_object_id=778,
                held_contained_ids=(31,),
                held_contained_etas_ms=(8000,),
            )
        },
        tiles={(1, 0): TileSnapshot(object_id=981), (2, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
        transition_index=idx,
        world_bundle=_bundle(objs),
    )
    assert d4.held_changes[0].overflow_drops == ((31, 8000, (), ()),)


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
    berry = _obj(31, "Berry")
    objs = {100: open_door, 101: closed_door, 31: berry}

    # Through open door at (1, 0), player at (0, 0) CAN pick up berry at (2, 0)
    d_open = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="pickup", x=2, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0)},
        tiles={(1, 0): TileSnapshot(object_id=100), (2, 0): TileSnapshot(object_id=31)},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_open.held_changes) == 1 and d_open.held_changes[0].new_held_object_id == 31

    # Through closed door at (1, 0), player at (0, 0) CANNOT pick up berry at (2, 0)
    d_closed = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="pickup", x=2, y=0)),),
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0)},
        tiles={(1, 0): TileSnapshot(object_id=101), (2, 0): TileSnapshot(object_id=31)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_closed.held_changes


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
