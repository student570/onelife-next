"""Round 3 regression tests for physiology, decay drop safety, and epoch_seconds forwarding."""

from __future__ import annotations

import random
from pathlib import Path

import msgspec
import pytest
from onelife_schema import (
    AdminCommand,
    RoleLevel,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    TileDelta,
    TransitionRule,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.core.physiology import (
    compute_clothing_r,
    normalize_ground_heat,
    step_physiology,
)
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_drop import (
    FLOOR_DECAY_SLOT_INDEX,
    drop_item_to_world,
    find_nearest_empty_floor_tile,
    find_nearest_empty_tile,
)
from onelife_server.world.decay_ops_tile_slots import process_floor_decay
from onelife_server.world.entities import EntityTable
from onelife_server.world.lifecycle_ops import step_all_physiology
from onelife_server.world.lifecycle_ops_death import (
    _find_drop_tile,  # pyright: ignore[reportPrivateUsage]
    drop_player_belongings,
)
from onelife_server.world.social_ops import SocialManager
from onelife_server.world.social_ops_dispatch import dispatch_chat_social_admin
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_property_ownership_helpers import obj as _base_obj


class _DetRng(random.Random):
    """Deterministic RNG subclass for non-cryptographic simulation tests."""


def _obj(oid: int, name: str = "Item", **kw: object) -> ServerObjectDef:
    base = _base_obj(oid, name, raw_description=name)
    defaults: dict[str, object] = {"containable": True, "contain_size": 1.0, "slot_size": 1.0}
    defaults.update(kw)
    return msgspec.structs.replace(base, **defaults)  # type: ignore[arg-type]


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
    epoch_auto_decay: int = 0,
) -> TransitionRule:
    return TransitionRule(
        actor,
        target,
        new_actor,
        new_target,
        auto_decay_seconds,
        epoch_auto_decay,
        0.0,
        0.0,
        False,
        False,
        False,
        False,
        False,
        False,
        0,
        0,
    )


def _bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
    ground_heat: dict[int, float] | None = None,
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=1,
        data_version=1,
        source_commit="test",
        objects=objects,
        transitions=transitions,
        categories={},
        ground_heat=ground_heat or {},
    )


def test_drop_item_to_world_fallback_never_overwrites_occupied_center() -> None:
    objs = {
        12: _obj(12, "Fixed Chest", permanent=True, blocks_walking=True),
        500: _obj(500, "Wall", permanent=True, blocks_walking=True, num_slots=1),
        600: _obj(600, "Stone Floor", floor=True),
        601: _obj(601, "Pine Floor", floor=True),
    }
    tidx = build_transition_index(())

    # Object layer: radius 0..16 full including center with a permanent container
    grid_obj = ChunkGrid()
    for dy in range(-16, 17):
        for dx in range(-16, 17):
            grid_obj.set_tile(dx, dy, TileState(object_id=500, contained_ids=(99,)))
    wheel_obj = DecayTimingWheel()
    changed_obj: dict[ChunkCoord, list[TileDelta]] = {}
    spot_obj = drop_item_to_world(
        grid=grid_obj,
        timing_wheel=wheel_obj,
        transition_index=tidx,
        epoch_seconds=3600,
        cx=0,
        cy=0,
        oid=12,
        eta_ms=0,
        now_ms=1_000,
        world_objects=objs,
        changed_tiles_by_chunk=changed_obj,
        fallback_to_center=True,
    )
    assert spot_obj is None
    assert grid_obj.get_tile(0, 0).object_id == 500
    assert grid_obj.get_tile(0, 0).contained_ids == (99,)
    assert changed_obj == {}

    # Floor layer: radius 0..16 all have floors including center
    grid_flr = ChunkGrid()
    for dy in range(-16, 17):
        for dx in range(-16, 17):
            grid_flr.set_tile(dx, dy, TileState(object_id=0, floor_id=600))
    wheel_flr = DecayTimingWheel()
    changed_flr: dict[ChunkCoord, list[TileDelta]] = {}
    spot_flr = drop_item_to_world(
        grid=grid_flr,
        timing_wheel=wheel_flr,
        transition_index=tidx,
        epoch_seconds=3600,
        cx=0,
        cy=0,
        oid=601,
        eta_ms=0,
        now_ms=1_000,
        world_objects=objs,
        changed_tiles_by_chunk=changed_flr,
        fallback_to_center=True,
    )
    assert spot_flr is None
    assert grid_flr.get_tile(0, 0).floor_id == 600
    assert changed_flr == {}


def test_drop_item_to_world_non_floor_does_not_inherit_existing_metadata_id() -> None:
    objs = {10: _obj(10, "Berry"), 600: _obj(600, "Stone Floor", floor=True)}
    tidx = build_transition_index(())
    grid = ChunkGrid()
    # Tile has empty object layer but carries stale metadata_id=77
    grid.set_tile(2, 2, TileState(object_id=0, floor_id=600, metadata_id=77))
    grid.set_tile(3, 2, TileState(object_id=0, floor_id=600, metadata_id=88))
    wheel = DecayTimingWheel()
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    spot_no_meta = drop_item_to_world(
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        epoch_seconds=3600,
        cx=2,
        cy=2,
        oid=10,
        eta_ms=0,
        metadata_id=0,
        now_ms=1_000,
        world_objects=objs,
        changed_tiles_by_chunk=changed,
    )
    assert spot_no_meta == (2, 2)
    assert grid.get_tile(2, 2).metadata_id == 0

    spot_with_meta = drop_item_to_world(
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        epoch_seconds=3600,
        cx=3,
        cy=2,
        oid=10,
        eta_ms=0,
        metadata_id=55,
        now_ms=1_000,
        world_objects=objs,
        changed_tiles_by_chunk=changed,
    )
    assert spot_with_meta == (3, 2)
    assert grid.get_tile(3, 2).metadata_id == 55


def test_unloaded_chunks_are_not_treated_as_empty_without_ensure_chunk_fn() -> None:
    objs = {10: _obj(10, "Berry"), 500: _obj(500, "Wall", blocks_walking=True)}
    empty_grid = ChunkGrid()

    assert find_nearest_empty_tile(empty_grid, 0, 0, max_radius=2, world_objects=objs) is None
    assert find_nearest_empty_floor_tile(empty_grid, 0, 0, max_radius=2, world_objects=objs) is None
    assert _find_drop_tile(empty_grid, objs, 0, 0, max_radius=2) is None
    assert not empty_grid.has_chunk((0, 0))

    # Loaded chunk (0, 0) full at corner (0, 0): must not spill into unloaded (-1, 0) or (0, -1)
    partial_grid = ChunkGrid()
    for dy in range(0, 3):
        for dx in range(0, 3):
            partial_grid.set_tile(dx, dy, TileState(object_id=500))
    assert find_nearest_empty_tile(partial_grid, 0, 0, max_radius=2, world_objects=objs) is None
    assert not partial_grid.has_chunk((-1, 0))
    assert not partial_grid.has_chunk((0, -1))
    assert not partial_grid.has_chunk((-1, -1))


def test_carried_baby_maternal_buffer_normalizes_extreme_ground_heat() -> None:
    objs = {19: _obj(19, "Person", is_person=True, male=False)}
    extreme_desert = 100.0
    bundle = _bundle(objs, ground_heat={b: extreme_desert for b in range(7)})
    tidx = build_transition_index(())
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    entities = EntityTable()
    mom = entities.spawn_player(1, "mom", x=0, y=0, age=22.0)
    baby = entities.spawn_player(2, "baby", x=0, y=0, age=0.5)
    mom.held_player_id = baby.entity_id
    baby.carried_by_entity_id = mom.entity_id
    baby.food, baby.max_food = 4, 4

    step_all_physiology(
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        world_bundle=bundle,
        world_seed=42,
        epoch_seconds=3600,
        grave_object_id=87,
        now_ms=1_000,
        dt_sec=1.0,
        seconds_per_year=60.0,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        remove_session_fn=lambda sid: (entities.remove_session(sid), None)[1],
        changed_tiles_by_chunk={},
        phys_events=[],
        per_session={},
    )
    expected = step_physiology(
        age=0.5,
        food=4,
        yum_bonus=0,
        hunger_acc_sec=0.0,
        dt_sec=1.0,
        ground_heat=normalize_ground_heat(extreme_desert) * 0.25,
        nearby_heat=0.0,
        clothing_r=min(compute_clothing_r({}), 0.2),
        indoor_r=0.0,
        seconds_per_year=60.0,
        now_ms=1_000,
    )
    unbuffered = step_physiology(
        age=0.5,
        food=4,
        yum_bonus=0,
        hunger_acc_sec=0.0,
        dt_sec=1.0,
        ground_heat=extreme_desert * 0.25,
        nearby_heat=0.0,
        clothing_r=min(compute_clothing_r({}), 0.2),
        indoor_r=0.0,
        seconds_per_year=60.0,
        now_ms=1_000,
    )
    assert baby.temperature == pytest.approx(expected.new_temperature)
    assert baby.temperature < unbuffered.new_temperature - 0.1


def test_process_floor_decay_clears_stale_eta_when_rule_missing() -> None:
    objs = {600: _obj(600, "Stone Floor", floor=True), 50: _obj(50, "Berry")}
    bundle = _bundle(objs, transitions=())
    tidx = build_transition_index(())
    grid = ChunkGrid()
    grid.set_tile(4, 4, TileState(object_id=50, floor_id=600, floor_decay_eta_ms=5_000))
    wheel = DecayTimingWheel()
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []

    process_floor_decay(
        timing_wheel=wheel,
        grid=grid,
        transition_index=tidx,
        world_bundle=bundle,
        epoch_seconds=3600,
        x=4,
        y=4,
        expected_floor_id=600,
        expected_eta_ms=5_000,
        now_ms=5_000,
        rng=_DetRng(1),
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )
    tile = grid.get_tile(4, 4)
    assert tile.floor_id == 600
    assert tile.object_id == 50
    assert tile.floor_decay_eta_ms == 0
    assert events == []


def test_drop_player_belongings_forwards_world_objects_to_drop_item_to_world() -> None:
    objs = {
        11: _obj(11, "Pine Floor", floor=True),
        50: _obj(50, "Berry"),
    }
    tidx = build_transition_index(())
    grid = ChunkGrid()
    # Tile (2, 2) has an object but no floor; with world_objects forwarded, dropping a floor
    # item places it into floor_id instead of object_id.
    grid.set_tile(2, 2, TileState(object_id=50, floor_id=0))
    wheel = DecayTimingWheel()
    entities = EntityTable()
    ent = entities.spawn_player(1, "p1", x=2, y=2, age=20.0)
    ent.held_object_id = 11
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    drop_player_belongings(
        ent,
        grid=grid,
        timing_wheel=wheel,
        transition_index=tidx,
        epoch_seconds=3600,
        now_ms=1_000,
        changed_tiles_by_chunk=changed,
        world_objects=objs,
    )
    assert ent.held_object_id == 0
    dropped_floors = [td for tds in changed.values() for td in tds if td.floor_id == 11]
    assert len(dropped_floors) == 1
    dx, dy = dropped_floors[0].x, dropped_floors[0].y
    assert grid.get_tile(dx, dy).floor_id == 11
    assert grid.get_tile(dx, dy).object_id != 11


def test_admin_give_and_spawn_floor_forward_epoch_seconds(tmp_path: Path) -> None:
    objs = {
        19: _obj(19, "Admin", is_person=True),
        200: _obj(200, "Epoch Tool"),
        201: _obj(201, "Epoch Floor", floor=True),
    }
    rules = (
        _rule(-1, 200, 0, 0, epoch_auto_decay=3),
        _rule(-1, 201, 0, 0, epoch_auto_decay=2),
    )
    bundle = _bundle(objs, rules)
    tidx = build_transition_index(rules)
    grid = ChunkGrid()
    grid.set_tile(0, 0, TileState(object_id=0))
    wheel = DecayTimingWheel()
    entities = EntityTable()
    admin = entities.spawn_player(1, "admin", x=0, y=0, age=20.0, role=RoleLevel.ADMIN)
    account_store = AccountStore(tmp_path / "accounts.tsv")
    social = SocialManager()
    now_ms = 10_000
    custom_epoch = 120
    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    dispatch_chat_social_admin(
        [
            (1, AdminCommand(raw_command="/give 200")),
            (1, SayChat(text="/spawn 201")),
        ],
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        account_store=account_store,
        social=social,
        now_ms=now_ms,
        per_session=per_session,
        append_events=append_events,
        changed_tiles_by_chunk=changed,
        transition_index=tidx,
        epoch_seconds=custom_epoch,
    )

    assert admin.held_object_id == 200
    assert admin.held_decay_eta_ms == now_ms + 3 * custom_epoch * 1000

    floor_tile = grid.get_tile(1, 0)
    assert floor_tile.floor_id == 201
    assert floor_tile.floor_decay_eta_ms == now_ms + 2 * custom_epoch * 1000
    due = wheel.pop_due(now_ms + 2 * custom_epoch * 1000)
    assert any(
        e.x == 1
        and e.y == 0
        and e.expected_object_id == 201
        and e.slot_index == FLOOR_DECAY_SLOT_INDEX
        for e in due
    )
