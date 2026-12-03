"""Wave 2 regression tests: containers, wear nesting, and mount/dismount property guard."""

from __future__ import annotations

from onelife_schema import ServerObjectDef, TileAction
from onelife_server.core.container_actions import apply_container_wear_mount_action
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    ClothingChangedDelta,
    HeldChangedDelta,
    MountChangedDelta,
    PlayerSnapshot,
    SimInputCommand,
    TileChangedDelta,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.property_ops import SOLID_FENCE_IDS, PropertyManager


def _obj(
    oid: int,
    name: str,
    *,
    num_slots: int = 0,
    slot_size: float = 1.0,
    contain_size: float = 1.0,
    containable: bool = True,
    clothing: str = "n",
    permanent: bool = False,
    blocks_walking: bool = False,
    speed_mult: float = 1.0,
    rideable: bool = False,
    raw_description: str = "",
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=raw_description or name,
        base_name=name,
        biomes=(0,),
        permanent=permanent,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=containable,
        contain_size=contain_size,
        vert_slot_rot=0.0,
        held_in_hand=True,
        rideable=rideable,
        blocks_walking=blocks_walking,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=0,
        speed_mult=speed_mult,
        clothing=clothing,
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
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=False,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _make_player_snap(
    eid: int = 1,
    *,
    x: int = 0,
    y: int = 0,
    held_object_id: int = 0,
    held_contained_ids: tuple[int, ...] = (),
    held_contained_etas_ms: tuple[int, ...] = (),
    held_contained_sub_ids: tuple[tuple[int, ...], ...] = (),
    held_contained_sub_etas_ms: tuple[tuple[int, ...], ...] = (),
    mounted_object_id: int = 0,
) -> PlayerSnapshot:
    return PlayerSnapshot(
        entity_id=eid,
        x=x,
        y=y,
        facing=1,
        age=20.0,
        food=10,
        max_food=20,
        held_object_id=held_object_id,
        held_contained_ids=held_contained_ids,
        held_contained_etas_ms=held_contained_etas_ms,
        held_contained_sub_ids=held_contained_sub_ids,
        held_contained_sub_etas_ms=held_contained_sub_etas_ms,
        mounted_object_id=mounted_object_id,
    )


# ---------------------------------------------------------------------------
# P1-1: wear rejects held containers with level-2 nested items
# ---------------------------------------------------------------------------


def test_p1_1_wear_rejects_nested_sub_contained_items() -> None:
    backpack = _obj(100, "Backpack", num_slots=4, slot_size=2.0, clothing="b")
    basket = _obj(101, "Basket", num_slots=3, slot_size=1.0, contain_size=1.5)
    berry = _obj(102, "Berry", contain_size=0.5)
    objs = {100: backpack, 101: basket, 102: berry}

    p = _make_player_snap(
        1,
        held_object_id=100,
        held_contained_ids=(101,),
        held_contained_etas_ms=(0,),
        held_contained_sub_ids=((102,),),
        held_contained_sub_etas_ms=((0,),),
    )
    local_players = {1: p}
    local_tiles: dict[tuple[int, int], TileSnapshot] = {(0, 0): TileSnapshot(object_id=0)}
    tile_changes: list[TileChangedDelta] = []
    held_changes: list[HeldChangedDelta] = []
    clothing_changes: list[ClothingChangedDelta] = []
    mount_changes: list[MountChangedDelta] = []
    audit_events: list[AuditEventDelta] = []
    system_hints: list[tuple[int, str]] = []

    ok = apply_container_wear_mount_action(
        msg=TileAction(seq=1, action="wear", x=0, y=0),
        p=p,
        coord=(0, 0),
        tile=local_tiles[(0, 0)],
        world_objects=objs,
        now_ms=1_000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=local_players,
        local_tiles=local_tiles,
        tile_changes=tile_changes,
        held_changes=held_changes,
        clothing_changes=clothing_changes,
        mount_changes=mount_changes,
        audit_events=audit_events,
        system_hints=system_hints,
    )
    assert ok is False
    assert local_players[1].held_object_id == 100
    assert local_players[1].held_contained_sub_ids == ((102,),)
    assert not clothing_changes
    assert not held_changes
    assert len(system_hints) == 1
    assert system_hints[0][0] == 1
    assert "嵌套" in system_hints[0][1]

    # Without level-2 sub-items, wearing the same backpack succeeds
    p_flat = _make_player_snap(
        1,
        held_object_id=100,
        held_contained_ids=(102,),
        held_contained_etas_ms=(0,),
    )
    local_players_flat = {1: p_flat}
    hints_flat: list[tuple[int, str]] = []
    ok_flat = apply_container_wear_mount_action(
        msg=TileAction(seq=2, action="wear", x=0, y=0),
        p=p_flat,
        coord=(0, 0),
        tile=local_tiles[(0, 0)],
        world_objects=objs,
        now_ms=1_000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=local_players_flat,
        local_tiles=local_tiles,
        tile_changes=tile_changes,
        held_changes=held_changes,
        clothing_changes=clothing_changes,
        mount_changes=mount_changes,
        audit_events=audit_events,
        system_hints=hints_flat,
    )
    assert ok_flat is True
    assert local_players_flat[1].held_object_id == 0
    assert ("b", 100) in local_players_flat[1].clothing_slots
    assert not hints_flat


# ---------------------------------------------------------------------------
# P1-2: mount / dismount protected by property_guard
# ---------------------------------------------------------------------------


def _build_enclosed_property() -> tuple[
    ChunkGrid,
    EntityTable,
    PropertyManager,
    dict[int, ServerObjectDef],
    PlayerEntity,
    PlayerEntity,
]:
    fence_id = next(iter(SOLID_FENCE_IDS))
    horse_id = 500
    objs = {
        fence_id: _obj(fence_id, "Property Fence", permanent=True, blocks_walking=True),
        horse_id: _obj(
            horse_id,
            "Horse-Drawn Cart",
            raw_description="Horse-Drawn Cart",
            num_slots=2,
            speed_mult=1.6,
            rideable=True,
            containable=False,
        ),
    }
    grid = ChunkGrid()
    entities = EntityTable()
    owner = entities.spawn_player(
        1, "Owner", x=0, y=0, age=20.0, soul_id="owner_soul", account_email="owner@test.local"
    )
    intruder = entities.spawn_player(
        2, "Intruder", x=2, y=2, age=20.0, soul_id="intr_soul", account_email="intr@test.local"
    )
    pm = PropertyManager()
    # 3x3 fence box around (1..3, 1..3), interior is (2, 2)
    for fx in range(1, 4):
        for fy in range(1, 4):
            if fx in (1, 3) or fy in (1, 3):
                grid.set_tile(fx, fy, TileState(object_id=fence_id))
                pm.claim_tile(fx, fy, owner, object_id=fence_id, world_objects=objs, now_ms=100)
    return grid, entities, pm, objs, owner, intruder


def test_p1_2_mount_and_dismount_enforced_by_property_guard() -> None:
    grid, entities, pm, objs, owner, intruder = _build_enclosed_property()
    horse_id = 500
    grid.set_tile(2, 2, TileState(object_id=horse_id))
    guard = pm.build_step_guard(entities=entities, grid=grid, world_objects=objs, now_ms=200)

    # Guard itself directly rejects mount & dismount for unauthorized player
    assert guard.check_tile_action(intruder.entity_id, "mount", 2, 2) is not None
    assert guard.check_tile_action(intruder.entity_id, "dismount", 2, 2) is not None

    # 1. Intruder attempting to mount horse inside owner's property via evaluate_tick_commands
    players_snap = {
        intruder.entity_id: _make_player_snap(intruder.entity_id, x=2, y=2),
    }
    tiles_snap = {(2, 2): TileSnapshot(object_id=horse_id)}
    deltas = evaluate_tick_commands(
        commands=(
            SimInputCommand(
                session_id=intruder.session_id,
                entity_id=intruder.entity_id,
                msg=TileAction(seq=1, action="mount", x=2, y=2),
            ),
        ),
        players=players_snap,
        tiles=tiles_snap,
        world_objects=objs,
        now_ms=200,
        property_guard=guard,
    )
    assert not deltas.mount_changes
    assert not deltas.tile_changes
    assert len(deltas.system_hints) == 1
    assert deltas.system_hints[0][0] == intruder.entity_id

    # 2. Intruder attempting to dismount onto tile inside owner's property
    grid.set_tile(2, 2, TileState(object_id=0))
    players_snap_m = {
        intruder.entity_id: _make_player_snap(
            intruder.entity_id, x=2, y=2, mounted_object_id=horse_id
        ),
    }
    tiles_snap_empty = {(2, 2): TileSnapshot(object_id=0)}
    deltas_dis = evaluate_tick_commands(
        commands=(
            SimInputCommand(
                session_id=intruder.session_id,
                entity_id=intruder.entity_id,
                msg=TileAction(seq=2, action="dismount", x=2, y=2),
            ),
        ),
        players=players_snap_m,
        tiles=tiles_snap_empty,
        world_objects=objs,
        now_ms=200,
        property_guard=guard,
    )
    assert not deltas_dis.mount_changes
    assert not deltas_dis.tile_changes
    assert len(deltas_dis.system_hints) == 1

    # 3. Direct call to apply_container_wear_mount_action also enforces property_guard
    direct_hints: list[tuple[int, str]] = []
    ok_direct = apply_container_wear_mount_action(
        msg=TileAction(seq=3, action="dismount", x=2, y=2),
        p=players_snap_m[intruder.entity_id],
        coord=(2, 2),
        tile=tiles_snap_empty[(2, 2)],
        world_objects=objs,
        now_ms=200,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=dict(players_snap_m),
        local_tiles=dict(tiles_snap_empty),
        tile_changes=[],
        held_changes=[],
        clothing_changes=[],
        mount_changes=[],
        audit_events=[],
        property_guard=guard,
        system_hints=direct_hints,
    )
    assert ok_direct is False
    assert len(direct_hints) == 1

    # 4. Owner CAN dismount inside their own property
    owner_snap = _make_player_snap(owner.entity_id, x=2, y=2, mounted_object_id=horse_id)
    deltas_owner = evaluate_tick_commands(
        commands=(
            SimInputCommand(
                session_id=owner.session_id,
                entity_id=owner.entity_id,
                msg=TileAction(seq=4, action="dismount", x=2, y=2),
            ),
        ),
        players={owner.entity_id: owner_snap},
        tiles=tiles_snap_empty,
        world_objects=objs,
        now_ms=200,
        property_guard=guard,
    )
    assert len(deltas_owner.mount_changes) == 1
    assert deltas_owner.mount_changes[0].new_mounted_object_id == 0
