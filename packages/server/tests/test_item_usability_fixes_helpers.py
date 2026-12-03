"""Shared helpers for item usability fix tests."""

from __future__ import annotations

import random

from onelife_schema import (
    ServerObjectDef,
    ServerWorldBundle,
    TransitionRule,
)


def make_rng(seed: int = 1) -> random.Random:
    return random.Random(seed)  # noqa: S311


def make_obj(
    oid: int,
    *,
    name: str = "",
    raw_description: str = "",
    floor: bool = False,
    wall_layer: bool = False,
    blocks_walking: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    permanent: bool = False,
    num_slots: int = 0,
    slot_size: float = 0.0,
    slots_locked: bool = False,
    slot_time_stretch: float = 1.0,
    containable: bool = False,
    contain_size: float = 0.0,
    rideable: bool = False,
    speed_mult: float = 1.0,
    deadly_distance: int = 0,
    use_distance: int = 1,
    r_value: float = 0.0,
    food_value: int = 0,
    heat_value: int = 0,
    min_pickup_age: int = 3,
    writable: bool = False,
    may_have_metadata: bool = False,
    death_marker: bool = False,
    road_parent_id: int = 0,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        base_name=name or f"Obj{oid}",
        raw_description=raw_description or (name or f"Obj{oid}"),
        food_value=food_value,
        heat_value=heat_value,
        r_value=r_value,
        speed_mult=speed_mult,
        blocks_walking=blocks_walking,
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        permanent=permanent,
        containable=containable,
        contain_size=contain_size,
        num_slots=num_slots,
        slot_size=slot_size,
        slots_locked=slots_locked,
        slot_time_stretch=slot_time_stretch,
        floor=floor,
        wall_layer=wall_layer,
        rideable=rideable,
        deadly_distance=deadly_distance,
        use_distance=use_distance,
        min_pickup_age=min_pickup_age,
        writable=writable,
        may_have_metadata=may_have_metadata,
        death_marker=death_marker,
        road_parent_id=road_parent_id,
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
        person_no_spawn=False,
        male=False,
        home_marker=False,
        floor_hugging=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=False,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def make_rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
    last_use_actor: bool = False,
    last_use_target: bool = False,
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
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        move=move,
        desired_move_dist=desired_move_dist,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        actor_change_chance=1.0,
        target_change_chance=1.0,
        new_actor_no_change=-1,
        new_target_no_change=-1,
        source_kind="test",
    )


def make_bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=1,
        data_version=437,
        source_commit="test",
        objects=objects,
        transitions=transitions,
        categories={},
        ground_heat={0: 0.0},
    )
