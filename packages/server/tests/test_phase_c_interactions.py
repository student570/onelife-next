"""Phase C tests: inline tags, SWAP, use_distance, floor_id preservation, blocks_walking."""

from __future__ import annotations

from onelife_asset_compiler.parsers.objects_parser import _parse_tags  # pyright: ignore[reportPrivateUsage]
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
)
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index


def _obj(
    oid: int,
    name: str,
    *,
    blocks_walking: bool = False,
    use_distance: int = 1,
    deadly_distance: int = 0,
    speed_mult: float = 1.0,
    floor: bool = False,
    containable: bool = True,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=False,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=containable,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=True,
        rideable=False,
        blocks_walking=blocks_walking,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=0,
        speed_mult=speed_mult,
        clothing="n",
        deadly_distance=deadly_distance,
        use_distance=use_distance,
        num_slots=0,
        slot_size=1.0,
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
        become_use_target=-1,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def test_parse_inline_tags_extracts_yum_road_alcohol_and_writable() -> None:
    tags = _parse_tags("Sign &writable +yum42 +road7 +alcohol2 +biomeSet3", False)
    assert tags.writable is True
    assert tags.may_have_metadata is True
    assert tags.yum_parent_id == 42
    assert tags.road_parent_id == 7
    assert tags.alcohol == 2
    assert tags.force_biome == 3


def test_swap_preserves_floor_and_ranged_use_and_collision() -> None:
    objs = {
        10: _obj(10, "Stone"),
        20: _obj(20, "Stick"),
        30: _obj(30, "Wall", blocks_walking=True),
        40: _obj(40, "Bow", use_distance=5, deadly_distance=3),
        50: _obj(50, "Deer", deadly_distance=1),
        51: _obj(51, "Dead Deer"),
        60: _obj(60, "Road", speed_mult=1.5, floor=True),
    }
    tr = TransitionRule(
        actor=40,
        target=50,
        new_actor=40,
        new_target=51,
        auto_decay_seconds=0,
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
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="phase_c",
        objects=objs,
        categories={},
        transitions=(tr,),
        ground_heat={0: 0.0},
    )
    tidx = build_transition_index(bundle.transitions)

    p = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=10, age=20.0)
    tiles = {
        (0, 0): TileSnapshot(object_id=20, floor_id=60),
        (1, 0): TileSnapshot(object_id=30),
        (3, 0): TileSnapshot(object_id=50, floor_id=60),
        (4, 0): TileSnapshot(object_id=50, floor_id=60),
    }

    # 1. SWAP exchanges held 10 and ground 20 while preserving floor_id=60
    d_swap = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="swap", x=0, y=0)),),
        players={1: p},
        tiles=tiles,
        world_objects=objs,
        now_ms=1000,
        transition_index=tidx,
        world_bundle=bundle,
    )
    assert d_swap.held_changes[0].new_held_object_id == 20
    assert d_swap.tile_changes[0].new_object_id == 10
    assert d_swap.tile_changes[0].floor_id == 60

    # 2. PlayerMove into blocks_walking tile (1, 0) is rejected
    d_move = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, PlayerMove(seq=2, target_x=1, target_y=0)),),
        players={1: p},
        tiles=tiles,
        world_objects=objs,
        now_ms=1100,
    )
    assert d_move.moves == ()

    # 3. Ranged use (distance 3) succeeds with Bow (deadly_distance=3) and preserves floor_id=60
    p_bow = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=40, age=20.0)
    d_use_far = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="use", x=4, y=0)),),
        players={1: p_bow},
        tiles=tiles,
        world_objects=objs,
        now_ms=1200,
        transition_index=tidx,
        world_bundle=bundle,
    )
    assert d_use_far.tile_changes == ()
    d_use = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=4, action="use", x=3, y=0)),),
        players={1: p_bow},
        tiles=tiles,
        world_objects=objs,
        now_ms=1200,
        transition_index=tidx,
        world_bundle=bundle,
    )
    assert d_use.tile_changes[0].new_object_id == 51
    assert d_use.tile_changes[0].floor_id == 60
