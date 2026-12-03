"""Unit tests for gameplay audit fixes 01-05 (transitions, floor, pvp, animal, metadata)."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    TileAction,
)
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
