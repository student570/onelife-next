"""Shared helpers for gameplay audit fix tests."""

from __future__ import annotations

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    TransitionRule,
)


def make_obj(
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


def make_rule(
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


def make_bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    objs = dict(objects)
    objs.setdefault(19, make_obj(19, "Person"))
    objs.setdefault(87, make_obj(87, "Grave", permanent=True, death_marker=True))
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="gameplay-audit",
        objects=objs,
        categories={},
        transitions=transitions,
        ground_heat={0: 0.0},
    )
