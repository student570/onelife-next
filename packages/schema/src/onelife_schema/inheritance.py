"""Pure inheritance resolution & cycle detection for ClientDummyOverride records."""

from __future__ import annotations

from collections.abc import Mapping

import msgspec

from onelife_schema.assets import ObjectSlot, ObjectTags, SpriteLayer
from onelife_schema.bundles import ClientBaseObjectDef, ClientDummyOverride
from onelife_schema.version import InheritanceCycleError, MissingParentError


class ResolvedSpriteLayer(msgspec.Struct, frozen=True):
    """Resolved client sprite layer including dummy visibility state."""

    layer: SpriteLayer
    skip_drawing: bool = False


class ResolvedClientObject(msgspec.Struct, frozen=True):
    """Fully materialized client object after resolving parent_id inheritance."""

    id: int
    parent_id: int | None
    dummy_kind: str | None
    dummy_index: int
    tags: ObjectTags
    map_chance: float
    food_value: int
    speed_mult: float
    held_offset_x: float
    held_offset_y: float
    clothing: str
    clothing_offset_x: float
    clothing_offset_y: float
    num_slots: int
    slot_size: float
    slots: tuple[ObjectSlot, ...]
    num_uses: int
    layers: tuple[ResolvedSpriteLayer, ...]
    creation_sound: str
    using_sound: str
    eating_sound: str
    decay_sound: str
    creation_sound_initial_only: bool
    creation_sound_force: bool
    cached_height: int
    use_distance: int = 1
    deadly_distance: int = 0
    heat_value: int = 0
    r_value: float = 0.0
    blocks_walking: bool = False
    side_access: bool = False
    head_indices: tuple[int, ...] = ()
    body_indices: tuple[int, ...] = ()
    back_foot_indices: tuple[int, ...] = ()
    front_foot_indices: tuple[int, ...] = ()
    slots_locked: bool = False


def _apply_override(
    parent: ResolvedClientObject,
    ov: ClientDummyOverride,
) -> ResolvedClientObject:
    new_tags = msgspec.structs.replace(
        parent.tags,
        raw_description=ov.raw_description,
        base_name=ov.base_name,
        is_variable_hidden=ov.is_variable_hidden,
    )
    layer_count = len(parent.layers)
    for idx in ov.hidden_layer_indices:
        if isinstance(idx, bool) or idx < 0 or idx >= layer_count:
            raise ValueError(
                f"ClientDummyOverride(id={ov.id}): hidden_layer_indices contains "
                f"out-of-bounds index {idx} for layer count {layer_count}"
            )
    hidden_set = frozenset(ov.hidden_layer_indices)
    # For `use` dummies, `hidden_layer_indices` is the exact hidden set so `use_appear`
    # layers hidden on the base object become visible unless explicitly hidden here.
    is_use_dummy = ov.dummy_kind == "use"
    resolved_layers = tuple(
        ResolvedSpriteLayer(
            layer=rl.layer,
            skip_drawing=(
                (idx in hidden_set) if is_use_dummy else (rl.skip_drawing or (idx in hidden_set))
            ),
        )
        for idx, rl in enumerate(parent.layers)
    )
    return ResolvedClientObject(
        id=ov.id,
        parent_id=ov.parent_id,
        dummy_kind=ov.dummy_kind,
        dummy_index=ov.dummy_index,
        tags=new_tags,
        map_chance=(
            ov.map_chance_override if ov.map_chance_override is not None else parent.map_chance
        ),
        food_value=parent.food_value,
        speed_mult=parent.speed_mult,
        held_offset_x=parent.held_offset_x,
        held_offset_y=parent.held_offset_y,
        clothing=parent.clothing,
        clothing_offset_x=parent.clothing_offset_x,
        clothing_offset_y=parent.clothing_offset_y,
        num_slots=parent.num_slots,
        slot_size=parent.slot_size,
        slots=parent.slots,
        num_uses=0 if is_use_dummy else parent.num_uses,
        layers=resolved_layers,
        creation_sound=(
            ov.creation_sound_override
            if ov.creation_sound_override is not None
            else parent.creation_sound
        ),
        using_sound=parent.using_sound,
        eating_sound=parent.eating_sound,
        decay_sound=parent.decay_sound,
        creation_sound_initial_only=parent.creation_sound_initial_only,
        creation_sound_force=parent.creation_sound_force,
        cached_height=parent.cached_height,
        use_distance=parent.use_distance,
        deadly_distance=parent.deadly_distance,
        heat_value=parent.heat_value,
        r_value=parent.r_value,
        blocks_walking=parent.blocks_walking,
        side_access=parent.side_access,
        head_indices=parent.head_indices,
        body_indices=parent.body_indices,
        back_foot_indices=parent.back_foot_indices,
        front_foot_indices=parent.front_foot_indices,
        slots_locked=parent.slots_locked,
    )


def _base_to_resolved(base: ClientBaseObjectDef) -> ResolvedClientObject:
    # Base objects with numUses > 1 hide `use_appear` layers initially (objectBank.cpp:2355-2360).
    hide_appear = base.num_uses > 1
    layers = tuple(
        ResolvedSpriteLayer(
            layer=lay,
            skip_drawing=hide_appear and lay.use_appear,
        )
        for lay in base.layers
    )
    return ResolvedClientObject(
        id=base.id,
        parent_id=None,
        dummy_kind=None,
        dummy_index=-1,
        tags=base.tags,
        map_chance=base.map_chance,
        food_value=base.food_value,
        speed_mult=base.speed_mult,
        held_offset_x=base.held_offset_x,
        held_offset_y=base.held_offset_y,
        clothing=base.clothing,
        clothing_offset_x=base.clothing_offset_x,
        clothing_offset_y=base.clothing_offset_y,
        num_slots=base.num_slots,
        slot_size=base.slot_size,
        slots=base.slots,
        num_uses=base.num_uses,
        layers=layers,
        creation_sound=base.creation_sound,
        using_sound=base.using_sound,
        eating_sound=base.eating_sound,
        decay_sound=base.decay_sound,
        creation_sound_initial_only=base.creation_sound_initial_only,
        creation_sound_force=base.creation_sound_force,
        cached_height=base.cached_height,
        use_distance=base.use_distance,
        deadly_distance=base.deadly_distance,
        heat_value=base.heat_value,
        r_value=base.r_value,
        blocks_walking=base.blocks_walking,
        side_access=base.side_access,
        head_indices=base.head_indices,
        body_indices=base.body_indices,
        back_foot_indices=base.back_foot_indices,
        front_foot_indices=base.front_foot_indices,
        slots_locked=base.slots_locked,
    )


def resolve_client_object(
    obj_id: int,
    base_objects: Mapping[int, ClientBaseObjectDef],
    dummy_overrides: Mapping[int, ClientDummyOverride],
    *,
    max_depth: int = 8,
) -> ResolvedClientObject:
    """Resolve a base or dummy object ID via pure parent_id traversal with cycle detection."""
    if obj_id in base_objects:
        if obj_id in dummy_overrides:
            raise ValueError(
                f"Object ID collision between base_objects and dummy_overrides: {obj_id}"
            )
        base = base_objects[obj_id]
        if base.id != obj_id:
            raise ValueError(f"Base object key {obj_id} does not match record id {base.id}")
        return _base_to_resolved(base)

    chain: list[ClientDummyOverride] = []
    visited: set[int] = set()
    cur_id = obj_id

    while cur_id not in base_objects:
        if cur_id in visited:
            cycle_path = " -> ".join(str(ov.id) for ov in chain) + f" -> {cur_id}"
            raise InheritanceCycleError(f"Inheritance cycle detected: {cycle_path}")
        if len(chain) >= max_depth:
            raise InheritanceCycleError(f"Inheritance depth exceeded {max_depth} for {obj_id}")
        visited.add(cur_id)
        ov = dummy_overrides.get(cur_id)
        if ov is None:
            raise MissingParentError(f"Object {cur_id} missing while resolving {obj_id}")
        if ov.id != cur_id:
            raise ValueError(
                f"Dummy override key {cur_id} does not match record id {ov.id} "
                f"while resolving {obj_id}"
            )
        chain.append(ov)
        cur_id = ov.parent_id

    if cur_id in dummy_overrides:
        raise ValueError(f"Object ID collision between base_objects and dummy_overrides: {cur_id}")
    base_anc = base_objects[cur_id]
    if base_anc.id != cur_id:
        raise ValueError(
            f"Base object key {cur_id} does not match record id {base_anc.id} "
            f"while resolving {obj_id}"
        )
    resolved = _base_to_resolved(base_anc)
    for ov in reversed(chain):
        resolved = _apply_override(resolved, ov)
    return resolved


def resolve_all_client_objects(
    base_objects: Mapping[int, ClientBaseObjectDef],
    dummy_overrides: Mapping[int, ClientDummyOverride],
    *,
    max_depth: int = 8,
) -> dict[int, ResolvedClientObject]:
    """Resolve every base object and dummy override, verifying zero cycles or broken parents."""
    collisions = set(base_objects.keys()) & set(dummy_overrides.keys())
    if collisions:
        sample = sorted(collisions)[:5]
        raise ValueError(f"Object ID collision between base_objects and dummy_overrides: {sample}")
    out: dict[int, ResolvedClientObject] = {}
    for oid, base in base_objects.items():
        if base.id != oid:
            raise ValueError(f"Base object key {oid} does not match record id {base.id}")
        out[oid] = _base_to_resolved(base)
    for did in dummy_overrides:
        out[did] = resolve_client_object(did, base_objects, dummy_overrides, max_depth=max_depth)
    return out
