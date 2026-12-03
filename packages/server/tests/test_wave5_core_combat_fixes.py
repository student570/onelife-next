"""Wave-5 F1 regression tests for PvP combat, mount/held transitions, containers & slot decay."""

from __future__ import annotations

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TileDelta,
    TransitionRule,
)
from onelife_server.core.physiology import step_physiology
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.delta_applier import apply_step_deltas, build_step_snapshots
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


def test_pvp_war_sword_hits_and_turns_bloody() -> None:
    """Fix #1: War Sword (3047) without (3047, 0) rule hits adjacent player and turns into 3048."""
    bundle = _bundle(
        [
            _obj(3047, "War Sword", deadly_distance=1, contain_size=2.0),
            _obj(3048, "Bloody War Sword", deadly_distance=0, containable=False),
        ],
        [_rule(-1, 3048, 0, 3047, auto_decay_seconds=10)],
    )
    t_idx = build_transition_index(bundle.transitions)
    players = {
        1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=3047, age=20.0),
        2: PlayerSnapshot(entity_id=2, x=1, y=0, facing=1, held_object_id=0, age=20.0),
    }
    deltas = evaluate_tick_commands(
        players=players,
        tiles={(1, 0): TileSnapshot(object_id=0)},
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        world_objects=bundle.objects,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(deltas.combat_injuries) == 1
    assert deltas.combat_injuries[0].attacker_entity_id == 1
    assert deltas.combat_injuries[0].victim_entity_id == 2
    assert deltas.combat_injuries[0].weapon_object_id == 3047
    assert len(deltas.held_changes) == 1
    assert deltas.held_changes[0].new_held_object_id == 3048
    assert deltas.held_changes[0].new_held_decay_eta_ms == 20_000


def test_pvp_snowball_does_not_cause_lethal_bleeding() -> None:
    """Fix #2: Snowball (2407) at range 4 must not trigger PvP lethal bleeding."""
    bundle = _bundle(
        [
            _obj(2407, "Snowball", deadly_distance=4),
            _obj(2465, "Thrown Snowball Hand"),
            _obj(2413, "Splat Snowball"),
            _obj(9901, "Giant Snowball", deadly_distance=4),
        ],
        [
            _rule(2407, 0, 2465, 2413),
            _rule(9901, 0, 0, 2413),
        ],
    )
    t_idx = build_transition_index(bundle.transitions)
    for oid in (2407, 9901):
        players = {
            1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=oid, age=20.0),
            2: PlayerSnapshot(entity_id=2, x=4, y=0, facing=1, held_object_id=0, age=20.0),
        }
        deltas = evaluate_tick_commands(
            players=players,
            tiles={(4, 0): TileSnapshot(object_id=0)},
            commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=4, y=0)),),
            world_objects=bundle.objects,
            now_ms=10_000,
            transition_index=t_idx,
            world_bundle=bundle,
        )
        assert deltas.combat_injuries == ()


def test_pvp_protects_babies_spawn_immune_and_disconnected_players() -> None:
    """Fix #3: Skip babies (<3), spawn-immune, and disconnected targets in PvP."""
    bundle = _bundle(
        [
            _obj(560, "Knife", deadly_distance=1),
            _obj(750, "Bloody Knife", permanent=True, containable=False),
        ],
        [_rule(560, 0, 560, 0)],
    )
    t_idx = build_transition_index(bundle.transitions)
    now_ms = 50_000

    entities = EntityTable()
    grid = ChunkGrid()
    attacker = entities.spawn_player(1, "atk", x=0, y=0, age=20.0)
    attacker.held_object_id = 560
    immune = entities.spawn_player(2, "imm", x=1, y=0, age=20.0)
    immune.hazard_immune_until_ms = now_ms + 5_000
    dc = entities.spawn_player(3, "dc", x=0, y=1, age=20.0)
    dc.disconnected_at_ms = now_ms - 1_000
    baby = entities.spawn_player(4, "baby", x=-1, y=0, age=1.5)

    snaps, tiles = build_step_snapshots(entities, grid, ())
    assert snaps[immune.entity_id].hazard_immune_until_ms == now_ms + 5_000
    assert snaps[dc.entity_id].disconnected_at_ms == now_ms - 1_000

    for target_ent in (immune, dc, baby):
        deltas = evaluate_tick_commands(
            players=snaps,
            tiles=tiles,
            commands=(
                SimInputCommand(
                    1,
                    attacker.entity_id,
                    TileAction(seq=1, action="use", x=target_ent.x, y=target_ent.y),
                ),
            ),
            world_objects=bundle.objects,
            now_ms=now_ms,
            transition_index=t_idx,
            world_bundle=bundle,
        )
        assert deltas.combat_injuries == ()
        assert deltas.held_changes == ()


def test_pvp_bloody_knife_arrow_drop_and_murder_attribution() -> None:
    """Fix #4: Knife->750, Bow->493 + safe Arrow 148 drop, and murder death attribution."""
    bundle = _bundle(
        [
            _obj(560, "Knife", deadly_distance=1),
            _obj(750, "Bloody Knife", permanent=True, containable=False),
            _obj(152, "Bow and Arrow", deadly_distance=3, containable=False),
            _obj(493, "Bow", containable=False),
            _obj(148, "Arrow", containable=True),
            _obj(100, "Stone", containable=True),
        ],
        [
            _rule(560, 0, 560, 0),
            _rule(-1, 750, 0, 560, auto_decay_seconds=60),
            _rule(152, 0, 493, 148),
        ],
    )
    t_idx = build_transition_index(bundle.transitions)

    deltas_knife = evaluate_tick_commands(
        players={
            1: PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=560, age=20.0),
            2: PlayerSnapshot(entity_id=2, x=1, y=0, facing=1, held_object_id=0, age=20.0),
        },
        tiles={(1, 0): TileSnapshot(object_id=0)},
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=1, y=0)),),
        world_objects=bundle.objects,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(deltas_knife.held_changes) == 1
    assert deltas_knife.held_changes[0].new_held_object_id == 750
    assert deltas_knife.held_changes[0].new_held_decay_eta_ms == 70_000

    entities = EntityTable()
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    e1 = entities.spawn_player(1, "archer", x=0, y=0, age=20.0)
    e1.held_object_id = 152
    e2 = entities.spawn_player(2, "victim", x=2, y=0, age=20.0)
    grid.set_tile(2, 0, TileState(object_id=100))
    cmd = SimInputCommand(1, e1.entity_id, TileAction(seq=1, action="use", x=2, y=0))
    snaps, tiles = build_step_snapshots(entities, grid, (cmd,))
    deltas_bow = evaluate_tick_commands(
        players=snaps,
        tiles=tiles,
        commands=(cmd,),
        world_objects=bundle.objects,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(deltas_bow.held_changes) == 1
    assert deltas_bow.held_changes[0].new_held_object_id == 493
    assert any(tc.new_object_id == 148 and (tc.x, tc.y) != (2, 0) for tc in deltas_bow.tile_changes)

    changed_tiles: dict[ChunkCoord, list[TileDelta]] = {}
    apply_step_deltas(
        deltas=deltas_bow,
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        transition_index=t_idx,
        world_bundle=bundle,
        rng_seed=1,
        epoch_seconds=3600,
        now_ms=10_000,
        changed_tiles_by_chunk=changed_tiles,
    )
    assert grid.get_tile(2, 0).object_id == 100
    assert e2.last_attacker_entity_id == e1.entity_id

    murder_out = step_physiology(
        age=20.0,
        food=15,
        yum_bonus=0,
        hunger_acc_sec=0.0,
        dt_sec=0.05,
        ground_heat=0.0,
        nearby_heat=0.0,
        clothing_r=0.04,
        now_ms=e2.bleed_lethal_at_ms,
        bleeding=True,
        bleed_lethal_at_ms=e2.bleed_lethal_at_ms,
        last_attacker_entity_id=e2.last_attacker_entity_id,
    )
    assert murder_out.death_reason == "murder"

    animal_bleed_out = step_physiology(
        age=20.0,
        food=15,
        yum_bonus=0,
        hunger_acc_sec=0.0,
        dt_sec=0.05,
        ground_heat=0.0,
        nearby_heat=0.0,
        clothing_r=0.04,
        now_ms=e2.bleed_lethal_at_ms,
        bleeding=True,
        bleed_lethal_at_ms=e2.bleed_lethal_at_ms,
        last_attacker_entity_id=0,
    )
    assert animal_bleed_out.death_reason == "bleeding"
