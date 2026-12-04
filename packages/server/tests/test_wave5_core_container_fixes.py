"""Wave-5 F1 regression tests for PvP combat, mount/held transitions, containers & slot decay."""

from __future__ import annotations

import random
from collections.abc import Mapping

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
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.decay_ops_player import process_player_item_decays
from onelife_server.world.decay_ops_player_slots import decay_slot_sequence
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_physiology_net_audit_fixes_helpers import obj as _base_obj
from packages.server.tests.test_physiology_net_audit_fixes_helpers import rule as _rule


def _obj(
    oid: int,
    name: str,
    *,
    deadly_distance: int = 0,
    permanent: bool = False,
    containable: bool = True,
    contain_size: float = 1.0,
    num_slots: int = 0,
    slot_size: float = 1.0,
    blocks_walking: bool = False,
    rideable: bool = False,
    speed_mult: float = 1.0,
    clothing: str = "n",
) -> ServerObjectDef:
    return msgspec.structs.replace(
        _base_obj(
            oid,
            name,
            deadly_distance=deadly_distance,
            permanent=permanent,
            containable=containable,
            num_slots=num_slots,
            blocks_walking=blocks_walking,
            rideable=rideable,
            speed_mult=speed_mult,
            clothing=clothing,
        ),
        contain_size=contain_size,
        slot_size=slot_size,
    )


def _bundle(objs: list[ServerObjectDef], transitions: list[TransitionRule]) -> ServerWorldBundle:
    full_objs = {19: _obj(19, "Person"), **{o.id: o for o in objs}}
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="wave5f1-test",
        objects=full_objs,
        categories={},
        transitions=tuple(transitions),
        ground_heat={0: 0.0},
    )


class _StubPropertyGuard:
    """Denies tile actions on a specific set of coordinates."""

    def __init__(self, denied: set[tuple[int, int]], hint: str = "受保护领地禁止放置") -> None:
        self._denied = denied
        self._hint = hint

    def can_pass_gate(
        self,
        entity_id: int,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> bool | None:
        del entity_id, x, y, local_tiles
        return None

    def check_tile_action(
        self,
        entity_id: int,
        action: str,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> str | None:
        del entity_id, action, local_tiles
        return self._hint if (x, y) in self._denied else None


def test_mount_and_held_unified_hitch_unhitch_transitions() -> None:
    """Fix #5: Unhitch mounts into mounted_object_id; mounted player can hitch back with cargo."""
    bundle = _bundle(
        [
            _obj(770, "Riding Horse", permanent=True, rideable=True, speed_mult=2.0),
            _obj(774, "Hitched Riding Horse", permanent=True),
            _obj(
                778,
                "Horse-Drawn Cart",
                permanent=True,
                rideable=True,
                speed_mult=2.0,
                num_slots=4,
                slot_size=2.0,
            ),
            _obj(779, "Hitched Horse-Drawn Cart", permanent=True, num_slots=4, slot_size=2.0),
            _obj(4154, "Hitching Post", permanent=True),
            _obj(100, "Stone", containable=True, contain_size=1.0),
        ],
        [
            _rule(0, 779, 778, 4154),
            _rule(778, 4154, 0, 779),
            _rule(0, 774, 770, 4154),
        ],
    )
    t_idx = build_transition_index(bundle.transitions)

    unhitch_deltas = evaluate_tick_commands(
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0, age=20.0)},
        tiles={
            (1, 0): TileSnapshot(object_id=779, contained_ids=(100,), contained_decay_etas_ms=(0,))
        },
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        world_objects=bundle.objects,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert unhitch_deltas.held_changes == ()
    assert len(unhitch_deltas.mount_changes) == 1
    assert unhitch_deltas.mount_changes[0].new_mounted_object_id == 778
    assert unhitch_deltas.mount_changes[0].new_mounted_contained_ids == (100,)
    assert unhitch_deltas.tile_changes[0].new_object_id == 4154

    reject_deltas = evaluate_tick_commands(
        players={
            1: PlayerSnapshot(
                entity_id=1, x=0, y=0, facing=1, held_object_id=0, mounted_object_id=778, age=20.0
            )
        },
        tiles={(1, 0): TileSnapshot(object_id=774)},
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="use", x=1, y=0)),),
        world_objects=bundle.objects,
        now_ms=11_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert reject_deltas.mount_changes == ()
    assert reject_deltas.tile_changes == ()
    assert reject_deltas.held_changes == ()

    hitch_deltas = evaluate_tick_commands(
        players={
            1: PlayerSnapshot(
                entity_id=1,
                x=0,
                y=0,
                facing=1,
                held_object_id=0,
                mounted_object_id=778,
                mounted_contained_ids=(100,),
                mounted_contained_etas_ms=(0,),
                age=20.0,
            )
        },
        tiles={(1, 0): TileSnapshot(object_id=4154)},
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="use", x=1, y=0)),),
        world_objects=bundle.objects,
        now_ms=12_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(hitch_deltas.mount_changes) == 1
    assert hitch_deltas.mount_changes[0].new_mounted_object_id == 0
    assert len(hitch_deltas.tile_changes) == 1
    assert hitch_deltas.tile_changes[0].new_object_id == 779
    assert hitch_deltas.tile_changes[0].contained_ids == (100,)


def test_swap_rejects_permanent_and_non_identity_drop_transitions() -> None:
    """Fix #6: handle_swap rejects permanent held items and non-identity (old_held, -1) drops."""
    bundle = _bundle(
        [
            _obj(501, "Permanent Held", permanent=True),
            _obj(502, "Hot Tongs"),
            _obj(503, "Empty Tongs"),
            _obj(504, "Hot Iron"),
            _obj(505, "Normal Rock"),
            _obj(506, "Ground Stick"),
        ],
        [_rule(502, -1, 503, 504)],
    )
    t_idx = build_transition_index(bundle.transitions)

    for blocked_held in (501, 502):
        deltas = evaluate_tick_commands(
            players={
                1: PlayerSnapshot(
                    entity_id=1, x=0, y=0, facing=1, held_object_id=blocked_held, age=20.0
                )
            },
            tiles={(1, 0): TileSnapshot(object_id=506)},
            commands=(SimInputCommand(1, 1, TileAction(seq=1, action="swap", x=1, y=0)),),
            world_objects=bundle.objects,
            now_ms=10_000,
            transition_index=t_idx,
            world_bundle=bundle,
        )
        assert deltas.tile_changes == ()
        assert deltas.held_changes == ()

    ok_deltas = evaluate_tick_commands(
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=505, age=20.0)},
        tiles={(1, 0): TileSnapshot(object_id=506)},
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="swap", x=1, y=0)),),
        world_objects=bundle.objects,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(ok_deltas.tile_changes) == 1
    assert ok_deltas.tile_changes[0].new_object_id == 505
    assert ok_deltas.held_changes[0].new_held_object_id == 506


def test_held_container_take_respects_drop_transitions() -> None:
    """Fix #7: held_container_take handles (taken, -1) drops and rejects new_actor > 0."""
    bundle = _bundle(
        [
            _obj(292, "Basket", num_slots=3, slot_size=1.0),
            _obj(1324, "Wild Piglet", containable=True, contain_size=1.0),
            _obj(1335, "Fleeing Wild Piglet", containable=True, contain_size=1.0),
            _obj(601, "Tongs With Coal", containable=True, contain_size=1.0),
            _obj(602, "Empty Tongs", containable=True, contain_size=1.0),
            _obj(603, "Hot Coal", containable=True, contain_size=1.0),
        ],
        [
            _rule(1324, -1, 0, 1335),
            _rule(601, -1, 602, 603),
        ],
    )
    t_idx = build_transition_index(bundle.transitions)

    pig_deltas = evaluate_tick_commands(
        players={
            1: PlayerSnapshot(
                entity_id=1,
                x=0,
                y=0,
                facing=1,
                held_object_id=292,
                held_contained_ids=(1324,),
                held_contained_etas_ms=(0,),
                age=20.0,
            )
        },
        tiles={(1, 0): TileSnapshot(object_id=0)},
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="take", x=1, y=0)),),
        world_objects=bundle.objects,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(pig_deltas.tile_changes) == 1
    assert pig_deltas.tile_changes[0].new_object_id == 1335
    assert pig_deltas.held_changes[0].new_held_contained_ids == ()

    reject_deltas = evaluate_tick_commands(
        players={
            1: PlayerSnapshot(
                entity_id=1,
                x=0,
                y=0,
                facing=1,
                held_object_id=292,
                held_contained_ids=(601,),
                held_contained_etas_ms=(0,),
                age=20.0,
            )
        },
        tiles={(1, 0): TileSnapshot(object_id=0)},
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="take", x=1, y=0)),),
        world_objects=bundle.objects,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert reject_deltas.tile_changes == ()
    assert reject_deltas.held_changes == ()


def test_slot_decay_spills_invalid_product_including_worn_pockets() -> None:
    """Fix #8: Slot decay validates containable/permanent/size and spills worn pocket items."""
    bundle = _bundle(
        [
            _obj(800, "Apron", clothing="t", num_slots=2, slot_size=1.0),
            _obj(801, "Small Seed", containable=True, contain_size=1.0),
            _obj(802, "Huge Tree", containable=False, permanent=True, contain_size=5.0),
        ],
        [_rule(-1, 801, 0, 802, auto_decay_seconds=5)],
    )
    t_idx = build_transition_index(bundle.transitions)
    rng = random.Random(1)  # noqa: S311 - deterministic test RNG

    spilled: list[tuple[int, int]] = []
    changed, new_ids, _, _, _ = decay_slot_sequence(
        container_oid=800,
        contained_ids=(801,),
        contained_etas_ms=(10_000,),
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=10_000,
        rng=rng,
        spilled_out=spilled,
    )
    assert changed is True
    assert new_ids == ()
    assert len(spilled) == 1
    assert spilled[0][0] == 802

    entities = EntityTable()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    ent = entities.spawn_player(1, "p1", x=3, y=4, age=20.0)
    ent.clothing_slots["t"] = 800
    ent.clothing_contained["t"] = [801]
    ent.clothing_contained_etas_ms["t"] = [10_000]
    changed_tiles: dict[ChunkCoord, list[TileDelta]] = {}
    dirty = process_player_item_decays(
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_idx,
        world_bundle=bundle,
        epoch_seconds=3600,
        now_ms=10_000,
        rng=rng,
        changed_tiles_by_chunk=changed_tiles,
        decay_events=[],
    )
    assert dirty is True
    assert "t" not in ent.clothing_contained
    assert grid.get_tile(3, 4).object_id == 802


def test_use_overflow_placement_respects_property_guard() -> None:
    """Fix #9: step_use_actions overflow placement skips protected property tiles."""
    bundle = _bundle(
        [
            _obj(900, "Wall Kit"),
            _obj(901, "Blocking Wall", blocks_walking=True),
        ],
        [_rule(900, 0, 0, 901)],
    )
    t_idx = build_transition_index(bundle.transitions)

    denied_tiles = {(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1)}
    guard = _StubPropertyGuard(denied_tiles)
    deltas = evaluate_tick_commands(
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=900, age=20.0)},
        tiles={(0, 0): TileSnapshot(object_id=0)},
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=0, y=0)),),
        world_objects=bundle.objects,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
        property_guard=guard,
    )
    assert len(deltas.tile_changes) == 1
    assert (deltas.tile_changes[0].x, deltas.tile_changes[0].y) == (1, 1)

    guard_all = _StubPropertyGuard(denied_tiles | {(1, 1)})
    denied_deltas = evaluate_tick_commands(
        players={1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=900, age=20.0)},
        tiles={(0, 0): TileSnapshot(object_id=0)},
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="use", x=0, y=0)),),
        world_objects=bundle.objects,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
        property_guard=guard_all,
    )
    assert denied_deltas.tile_changes == ()
    assert any("受保护领地" in h for _, h in denied_deltas.system_hints)
