"""Regression tests for Task A (bow 3-tile cap) and Task B (no remote pickup/interaction)."""

from __future__ import annotations

import random

from onelife_schema import ServerObjectDef, ServerWorldBundle, TileAction, TransitionRule
from onelife_server.core.container_actions import apply_container_wear_mount_action
from onelife_server.core.step_drop_actions import handle_drop_baby, handle_drop_object
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.step_pickup_swap import handle_pickup, handle_swap
from onelife_server.core.step_types import StepContext
from onelife_server.core.transition_engine import build_transition_index


def _obj(
    oid: int,
    name: str = "Obj",
    *,
    permanent: bool = False,
    blocks_walking: bool = False,
    wall_layer: bool = False,
    deadly_distance: int = 0,
    use_distance: int = 1,
    num_slots: int = 0,
    slot_size: float = 1.0,
    containable: bool = True,
    contain_size: float = 1.0,
    food_value: int = 0,
    rideable: bool = False,
    side_access: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    use_on_contained: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        base_name=name,
        raw_description=name,
        permanent=permanent,
        blocks_walking=blocks_walking,
        wall_layer=wall_layer,
        deadly_distance=deadly_distance,
        use_distance=use_distance,
        num_slots=num_slots,
        slot_size=slot_size,
        containable=containable,
        contain_size=contain_size,
        food_value=food_value,
        rideable=rideable,
        side_access=side_access,
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        use_on_contained=use_on_contained,
        min_pickup_age=0,
        biomes=(),
        max_pickup_age=-1,
        vert_slot_rot=0.0,
        held_in_hand=False,
        map_chance=0.0,
        clothing="n",
        num_uses=1,
        use_chance=1.0,
        is_person=False,
        race=0,
        male=False,
        person_no_spawn=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=0,
        var_is_numeral=False,
        use_var_serial_numbers=False,
        death_marker=False,
        home_marker=False,
        floor=False,
        floor_hugging=False,
        heat_value=0,
        r_value=0.0,
        speed_mult=1.0,
        slots_locked=False,
        slot_time_stretch=1.0,
        writable=False,
        may_have_metadata=False,
    )


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    last_use_actor: bool = False,
    move: int = 0,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=0,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=last_use_actor,
        last_use_target=False,
        move=move,
        desired_move_dist=0,
    )


def _bundle(
    objects: dict[int, ServerObjectDef],
    rules: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=1,
        data_version=437,
        source_commit="test",
        objects=objects,
        transitions=rules,
        categories={},
        ground_heat={},
    )


def test_task_a_bow_pvp_and_animal_range_capped_at_3_tiles() -> None:
    """Bow (deadly_distance=3, use_distance=5) and over-ranged weapons hit at <=3, reject at >=4."""
    objs = {
        152: _obj(152, "Bow and Arrow", deadly_distance=3, use_distance=5),
        1624: _obj(1624, "Bow and Arrow with Note", deadly_distance=3, use_distance=5),
        999: _obj(999, "Overranged Bow", deadly_distance=5, use_distance=6),
        151: _obj(151, "Bow"),
        798: _obj(798, "Arrow Wound"),
        418: _obj(418, "Wolf", permanent=True, deadly_distance=1),
        419: _obj(419, "Shot Wolf", permanent=True),
        900: _obj(900, "Stone Wall", permanent=True, blocks_walking=True, wall_layer=True),
    }
    rules = (
        _rule(152, 0, 151, 798, last_use_actor=True),
        _rule(1624, 0, 151, 798, last_use_actor=True),
        _rule(999, 0, 151, 798, last_use_actor=True),
        _rule(152, 418, 151, 419, move=1),
        _rule(1624, 418, 151, 419, move=1),
        _rule(999, 418, 151, 419, move=1),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)

    for bow_id in (152, 1624, 999):
        attacker = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=bow_id, age=20.0)

        # PvP at Chebyshev distance 3 (cardinal & diagonal) succeeds
        for vx, vy in ((3, 0), (3, 3)):
            victim = PlayerSnapshot(entity_id=2, x=vx, y=vy, facing=-1, held_object_id=0, age=20.0)
            d_hit = evaluate_tick_commands(
                commands=(SimInputCommand(1, 1, TileAction(seq=1, action="use", x=vx, y=vy)),),
                players={1: attacker, 2: victim},
                tiles={(vx, vy): TileSnapshot(object_id=0)},
                world_objects=objs,
                now_ms=10_000,
                transition_index=t_idx,
                world_bundle=bundle,
                rng=random.Random(1),  # noqa: S311
            )
            assert len(d_hit.combat_injuries) == 1

        # PvP at Chebyshev distance 4 rejected
        for vx, vy in ((4, 0), (4, 3)):
            victim = PlayerSnapshot(entity_id=2, x=vx, y=vy, facing=-1, held_object_id=0, age=20.0)
            d_miss = evaluate_tick_commands(
                commands=(SimInputCommand(1, 1, TileAction(seq=2, action="use", x=vx, y=vy)),),
                players={1: attacker, 2: victim},
                tiles={(vx, vy): TileSnapshot(object_id=0)},
                world_objects=objs,
                now_ms=10_000,
                transition_index=t_idx,
                world_bundle=bundle,
                rng=random.Random(1),  # noqa: S311
            )
            assert len(d_miss.combat_injuries) == 0
            assert not d_miss.held_changes

        # Animal hunting at distance 3 succeeds; distance 4 & 5 rejected
        d_hunt3 = evaluate_tick_commands(
            commands=(SimInputCommand(1, 1, TileAction(seq=3, action="use", x=3, y=0)),),
            players={1: attacker},
            tiles={(3, 0): TileSnapshot(object_id=418)},
            world_objects=objs,
            now_ms=10_000,
            transition_index=t_idx,
            world_bundle=bundle,
            rng=random.Random(1),  # noqa: S311
        )
        assert len(d_hunt3.tile_changes) == 1 and d_hunt3.tile_changes[0].new_object_id == 419

        for tx in (4, 5):
            d_hunt_far = evaluate_tick_commands(
                commands=(SimInputCommand(1, 1, TileAction(seq=4, action="use", x=tx, y=0)),),
                players={1: attacker},
                tiles={(tx, 0): TileSnapshot(object_id=418)},
                world_objects=objs,
                now_ms=10_000,
                transition_index=t_idx,
                world_bundle=bundle,
                rng=random.Random(1),  # noqa: S311
            )
            assert not d_hunt_far.tile_changes
            assert not d_hunt_far.held_changes

    # Wall between at distance 3 blocks bow shot
    attacker = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=152, age=20.0)
    d_wall = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=5, action="use", x=3, y=0)),),
        players={1: attacker},
        tiles={(1, 0): TileSnapshot(object_id=900), (3, 0): TileSnapshot(object_id=418)},
        world_objects=objs,
        now_ms=10_000,
        transition_index=t_idx,
        world_bundle=bundle,
        rng=random.Random(1),  # noqa: S311
    )
    assert not d_wall.tile_changes


def test_task_b_server_blocks_remote_pickup_drop_swap_use_container_feed() -> None:
    """Normal pickup, drop, swap, use, container put/take, mount/dismount, feed require dist <=1."""
    objs = {
        31: _obj(31, "Berry", food_value=4),
        32: _obj(32, "Stone"),
        100: _obj(100, "Basket", num_slots=3, slot_size=2.0),
        101: _obj(101, "Table", permanent=True, num_slots=2, slot_size=2.0, use_on_contained=True),
        200: _obj(200, "Horse", rideable=True, permanent=False),
        2414: _obj(2414, "Snowman Foundation", permanent=True, use_distance=4),
        2415: _obj(2415, "Blank Snowman", permanent=True, use_distance=4),
        3991: _obj(3991, "Dog Stick", use_distance=10),
        3992: _obj(3992, "Used Target", permanent=True),
        706: _obj(706, "Wide Bench", permanent=True, side_access=True, left_blocking_radius=1),
        707: _obj(707, "Used Wide Bench", permanent=True, side_access=True, left_blocking_radius=1),
    }
    rules = (
        _rule(3991, 2414, 3991, 3992),
        _rule(31, 2414, 0, 2415),
        _rule(32, 31, 32, 32),
        _rule(0, 706, 0, 707),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(rules)

    # 1. Pickup at dist 2 rejected, dist 1 succeeds
    p_empty = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0, age=20.0)
    d_pick2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="pickup", x=2, y=0)),),
        players={1: p_empty},
        tiles={(2, 0): TileSnapshot(object_id=31)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_pick2.held_changes
    d_pick1 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="pickup", x=1, y=1)),),
        players={1: p_empty},
        tiles={(1, 1): TileSnapshot(object_id=31)},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_pick1.held_changes) == 1 and d_pick1.held_changes[0].new_held_object_id == 31

    # 2. Drop at dist 2 rejected, dist 1 succeeds
    p_stone = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=32, age=20.0)
    d_drop2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="drop", x=2, y=0)),),
        players={1: p_stone},
        tiles={(2, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_drop2.tile_changes
    d_drop1 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=4, action="drop", x=1, y=0)),),
        players={1: p_stone},
        tiles={(1, 0): TileSnapshot(object_id=0)},
        world_objects=objs,
        now_ms=1000,
    )
    assert len(d_drop1.tile_changes) == 1 and d_drop1.tile_changes[0].new_object_id == 32

    # 3. Swap at dist 2 rejected
    d_swap2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=5, action="swap", x=2, y=0)),),
        players={1: p_stone},
        tiles={(2, 0): TileSnapshot(object_id=31)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_swap2.held_changes

    # 4. Non-weapon items with high use_distance (Dog Stick=10, Snowman=4) still capped at dist <=1
    p_stick = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=3991, age=20.0)
    d_use2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=6, action="use", x=2, y=0)),),
        players={1: p_stick},
        tiles={(2, 0): TileSnapshot(object_id=2414)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert not d_use2.tile_changes
    d_use1 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=7, action="use", x=1, y=0)),),
        players={1: p_stick},
        tiles={(1, 0): TileSnapshot(object_id=2414)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_use1.tile_changes) == 1 and d_use1.tile_changes[0].new_object_id == 3992

    # 5. +useOnContained at dist 2 rejected, dist 1 succeeds
    d_uoc2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=8, action="use", x=2, y=0)),),
        players={1: p_stone},
        tiles={(2, 0): TileSnapshot(object_id=101, contained_ids=(31,))},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert not d_uoc2.tile_changes

    # 6. Container put/take & mount/dismount & feed at dist 2 rejected
    d_put2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=9, action="put", x=2, y=0)),),
        players={1: p_stone},
        tiles={(2, 0): TileSnapshot(object_id=100)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_put2.tile_changes
    d_take2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=10, action="take", x=2, y=0)),),
        players={1: p_empty},
        tiles={(2, 0): TileSnapshot(object_id=100, contained_ids=(31,))},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_take2.held_changes
    d_mount2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=11, action="mount", x=2, y=0)),),
        players={1: p_empty},
        tiles={(2, 0): TileSnapshot(object_id=200)},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_mount2.mount_changes

    p_feeder = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=31, age=20.0)
    p_hungry = PlayerSnapshot(
        entity_id=2, x=2, y=0, facing=-1, held_object_id=0, food=5, max_food=18, age=20.0
    )
    d_feed2 = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=12, action="feed", x=2, y=0)),),
        players={1: p_feeder, 2: p_hungry},
        tiles={},
        world_objects=objs,
        now_ms=1000,
    )
    assert not d_feed2.food_changes

    # 7. Side-access multi-tile object still reachable on same row at 1 + left_blocking_radius
    d_sa = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=13, action="use", x=2, y=0)),),
        players={1: p_empty},
        tiles={(2, 0): TileSnapshot(object_id=706)},
        world_objects=objs,
        now_ms=1000,
        transition_index=t_idx,
        world_bundle=bundle,
    )
    assert len(d_sa.tile_changes) == 1 and d_sa.tile_changes[0].new_object_id == 707


def test_task_b_direct_handler_defensive_distance_guards() -> None:
    """Direct calls to pickup/swap/drop/container handlers reject distance > 1."""
    objs = {
        31: _obj(31, "Berry"),
        32: _obj(32, "Stone"),
        100: _obj(100, "Basket", num_slots=2, slot_size=2.0),
    }
    p_empty = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0, age=20.0)
    p_stone = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=32, age=20.0)
    p_carry = PlayerSnapshot(
        entity_id=1, x=0, y=0, facing=1, held_object_id=0, held_player_id=2, age=20.0
    )
    baby = PlayerSnapshot(
        entity_id=2, x=0, y=0, facing=1, held_object_id=0, carried_by_entity_id=1, age=1.0
    )

    ctx = StepContext(
        players={1: p_empty},
        tiles={(2, 0): TileSnapshot(object_id=31)},
        world_objects=objs,
        now_ms=1000,
        transition_index=None,
        world_bundle=None,
        sim_rng=random.Random(1),  # noqa: S311
        epoch_seconds=0,
        property_guard=None,
    )
    handle_pickup(
        ctx, 0, p_empty, TileAction(seq=1, action="pickup", x=2, y=0), (2, 0), TileSnapshot(31)
    )
    assert not ctx.held_changes

    ctx_s = StepContext(
        players={1: p_stone},
        tiles={(2, 0): TileSnapshot(object_id=31)},
        world_objects=objs,
        now_ms=1000,
        transition_index=None,
        world_bundle=None,
        sim_rng=random.Random(1),  # noqa: S311
        epoch_seconds=0,
        property_guard=None,
    )
    handle_swap(
        ctx_s, p_stone, TileAction(seq=1, action="swap", x=2, y=0), (2, 0), TileSnapshot(31)
    )
    assert not ctx_s.held_changes
    handle_drop_object(
        ctx_s, p_stone, TileAction(seq=2, action="drop", x=2, y=0), (2, 0), TileSnapshot(0)
    )
    assert not ctx_s.tile_changes

    ctx_b = StepContext(
        players={1: p_carry, 2: baby},
        tiles={},
        world_objects=objs,
        now_ms=1000,
        transition_index=None,
        world_bundle=None,
        sim_rng=random.Random(1),  # noqa: S311
        epoch_seconds=0,
        property_guard=None,
    )
    handle_drop_baby(ctx_b, 0, p_carry, TileAction(seq=1, action="drop", x=2, y=0))
    assert not ctx_b.carry_changes

    ok_put = apply_container_wear_mount_action(
        msg=TileAction(seq=1, action="put", x=2, y=0),
        p=p_stone,
        coord=(2, 0),
        tile=TileSnapshot(object_id=100),
        world_objects=objs,
        now_ms=1000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players={1: p_stone},
        local_tiles={(2, 0): TileSnapshot(object_id=100)},
        tile_changes=[],
        held_changes=[],
        clothing_changes=[],
        mount_changes=[],
        audit_events=[],
    )
    assert not ok_put
