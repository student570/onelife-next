"""Pure Functional Core for containers, slot_time_stretch, 6-slot clothing, and mounting.

Aligns with `../OneLife/server/map.cpp:6548-6560, 8244, 8387, 8985-8986` and
`../OneLife/server/server.cpp:4793-4826, 27305-27347`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping

from onelife_schema import ServerObjectDef

from onelife_server.core.container_slot_meta import (
    ContainerMetaKey as ContainerMetaKey,
)
from onelife_server.core.container_slot_meta import (
    append_contained_metadata_id as append_contained_metadata_id,
)
from onelife_server.core.container_slot_meta import (
    clear_contained_metadata_store as clear_contained_metadata_store,
)
from onelife_server.core.container_slot_meta import (
    get_contained_metadata_ids as get_contained_metadata_ids,
)
from onelife_server.core.container_slot_meta import (
    move_contained_metadata_ids as move_contained_metadata_ids,
)
from onelife_server.core.container_slot_meta import (
    pop_contained_metadata_id as pop_contained_metadata_id,
)
from onelife_server.core.container_slot_meta import (
    set_contained_metadata_ids as set_contained_metadata_ids,
)
from onelife_server.core.container_slot_meta import (
    swap_contained_metadata_ids as swap_contained_metadata_ids,
)
from onelife_server.core.container_slot_meta import (
    sync_transformed_container_metadata as sync_transformed_container_metadata,
)
from onelife_server.core.container_slot_meta import (
    sync_use_action_container_metadata as sync_use_action_container_metadata,
)
from onelife_server.core.container_slot_meta import (
    update_slot_oid_metadata as update_slot_oid_metadata,
)


def extract_cont_tags(obj: ServerObjectDef) -> frozenset[str]:
    """Return normalized container compatibility tags (e.g. `contFoodDish`, `contLabDish`)."""
    if obj.cont_tags:
        return frozenset(t.lstrip("+") for t in obj.cont_tags if t)
    tags = [
        tok.lstrip("+")
        for tok in obj.raw_description.replace("#", " ").split()
        if tok.startswith("+cont") and not tok.startswith("+contain")
    ]
    return frozenset(tags)


def is_never_drop(obj: ServerObjectDef | None) -> bool:
    """Return True if held object carries `+neverDrop` and cannot be dropped/stashed."""
    if obj is None:
        return False
    if obj.never_drop:
        return True
    return "+neverDrop" in obj.raw_description.replace("#", " ").split()


def _safe_stretch(val: float) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(f) or f <= 0.0:
        return 1.0
    return max(0.01, f)


def can_put_in_container(
    container_obj: ServerObjectDef,
    item_obj: ServerObjectDef,
    contained_ids: tuple[int, ...],
    *,
    container_id: int = 0,
    item_id: int = 0,
    has_sub_contained: bool = False,
) -> bool:
    """Validate container slot capacity, size, lock, and anti-recursion."""
    if has_sub_contained:
        return False
    if container_obj.num_slots <= 0 or container_obj.slots_locked:
        return False
    if len(contained_ids) >= container_obj.num_slots:
        return False
    if not item_obj.containable:
        return False
    if (
        not math.isfinite(item_obj.contain_size)
        or not math.isfinite(container_obj.slot_size)
        or item_obj.contain_size < 0.0
        or container_obj.slot_size < 0.0
    ):
        return False
    if item_obj.contain_size > container_obj.slot_size:
        return False
    if container_id > 0 and item_id > 0 and container_id == item_id:
        return False
    container_base = (
        container_obj.use_dummy_parent
        if container_obj.is_use_dummy and container_obj.use_dummy_parent > 0
        else (container_id if container_id > 0 else container_obj.id)
    )
    item_base = (
        item_obj.use_dummy_parent
        if item_obj.is_use_dummy and item_obj.use_dummy_parent > 0
        else (item_id if item_id > 0 else item_obj.id)
    )
    if container_base > 0 and item_base > 0 and container_base == item_base:
        return False
    container_tags = extract_cont_tags(container_obj)
    if container_tags and not (container_tags & extract_cont_tags(item_obj)):
        return False
    return True


def stretch_eta_on_put(item_eta_ms: int, now_ms: int, slot_time_stretch: float) -> int:
    """Convert world-rate decay ETA into container-stretched ETA (`map.cpp:8244`)."""
    if item_eta_ms <= 0:
        return 0
    offset = item_eta_ms - now_ms
    if offset <= 0:
        return now_ms
    stretch = _safe_stretch(slot_time_stretch)
    return now_ms + max(1, round(float(offset) / stretch))


def unstretch_eta_on_remove(slot_eta_ms: int, now_ms: int, slot_time_stretch: float) -> int:
    """Convert container-stretched ETA back to world-rate ETA (`map.cpp:8387`)."""
    if slot_eta_ms <= 0:
        return 0
    offset = slot_eta_ms - now_ms
    if offset <= 0:
        return now_ms
    stretch = _safe_stretch(slot_time_stretch)
    return now_ms + max(1, round(float(offset) * stretch))


def stretch_eta_tuple(
    etas: tuple[int, ...],
    now_ms: int,
    slot_time_stretch: float,
    *,
    unstretch: bool = False,
) -> tuple[int, ...]:
    """Scale or unscale a tuple of nested sub-container decay ETAs."""
    if not etas:
        return ()
    fn = unstretch_eta_on_remove if unstretch else stretch_eta_on_put
    return tuple(fn(e, now_ms, slot_time_stretch) for e in etas)


def restretch_eta_on_transform(
    slot_eta_ms: int,
    now_ms: int,
    old_stretch: float,
    new_stretch: float,
) -> int:
    """Re-scale contained item ETA when container transforms (`map.cpp:8985-8986`)."""
    if slot_eta_ms <= 0:
        return 0
    old_s = _safe_stretch(old_stretch)
    new_s = _safe_stretch(new_stretch)
    if abs(old_s - new_s) < 1e-9:
        return slot_eta_ms
    offset = slot_eta_ms - now_ms
    if offset <= 0:
        return now_ms
    return now_ms + max(1, round(float(offset) * old_s / new_s))


def resolve_wear_slot(
    item_obj: ServerObjectDef,
    current_slots: Mapping[str, int],
    *,
    preferred_slot: str | None = None,
) -> str | None:
    """Resolve target clothing slot key (`h`, `t`, `b`, `s`, `s2`, `p`) or None."""
    c_type = item_obj.clothing
    if c_type in ("h", "t", "b", "p"):
        return c_type
    if c_type == "s":
        if preferred_slot in ("s", "s2"):
            return preferred_slot
        if "s" not in current_slots:
            return "s"
        if "s2" not in current_slots:
            return "s2"
        return "s"
    return None


_NON_MOUNTABLE_RIDEABLE_IDS: frozenset[int] = frozenset({4735, 4960, 4963})


def can_mount_object(obj: ServerObjectDef, *, allow_permanent: bool = True) -> bool:
    """Return True if object can be mounted as a movable, non-food rideable."""
    if obj.id in _NON_MOUNTABLE_RIDEABLE_IDS:
        return False
    if not obj.rideable or obj.floor:
        return False
    if obj.permanent and not allow_permanent:
        return False
    if not math.isfinite(obj.speed_mult) or obj.speed_mult <= 0.0:
        return False
    if obj.blocks_walking and obj.speed_mult <= 1.0 and obj.num_slots <= 0:
        return False
    if obj.food_value > 0:
        return False
    if "pile of" in obj.base_name.lower() or "pile of" in obj.raw_description.lower():
        return False
    return True


def compute_effective_speed_mult(
    world_objects: Mapping[int, ServerObjectDef],
    clothing_slots: Mapping[str, int],
    mounted_object_id: int,
    held_object_id: int = 0,
) -> float:
    """Aggregate movement speed multiplier from worn clothing, mount, and held object."""
    mount_obj = world_objects.get(mounted_object_id) if mounted_object_id > 0 else None
    if (
        mount_obj is not None
        and math.isfinite(mount_obj.speed_mult)
        and mount_obj.speed_mult <= 0.0
    ):
        return 0.0
    mounted_valid = (
        mount_obj is not None and math.isfinite(mount_obj.speed_mult) and mount_obj.speed_mult > 0.0
    )
    mult = 1.0
    for slot_key, oid in clothing_slots.items():
        if mounted_valid and slot_key in ("s", "s2"):
            continue
        obj = world_objects.get(oid)
        if obj is not None and math.isfinite(obj.speed_mult) and obj.speed_mult > 0.0:
            mult *= obj.speed_mult
    if mounted_valid and mount_obj is not None:
        mult *= mount_obj.speed_mult
        if held_object_id > 0:
            held_obj = world_objects.get(held_object_id)
            if held_obj is not None and math.isfinite(held_obj.speed_mult):
                if held_obj.speed_mult <= 0.0:
                    return 0.0
                if held_obj.speed_mult < 1.0:
                    mult *= held_obj.speed_mult
    elif mounted_object_id <= 0 and held_object_id > 0:
        held_obj = world_objects.get(held_object_id)
        if held_obj is not None and math.isfinite(held_obj.speed_mult):
            if held_obj.speed_mult <= 0.0:
                return 0.0
            mult *= held_obj.speed_mult
    if not math.isfinite(mult):
        return 1.0
    return max(0.1, min(10.0, mult))


def transform_container_contents_with_subs(
    world_objects: Mapping[int, ServerObjectDef],
    old_object_id: int,
    new_object_id: int,
    contained_ids: tuple[int, ...],
    contained_decay_etas_ms: tuple[int, ...],
    contained_sub_ids: tuple[tuple[int, ...], ...],
    contained_sub_etas_ms: tuple[tuple[int, ...], ...],
    now_ms: int,
) -> tuple[
    tuple[int, ...],
    tuple[int, ...],
    tuple[tuple[int, ...], ...],
    tuple[tuple[int, ...], ...],
    tuple[tuple[int, int, tuple[int, ...], tuple[int, ...]], ...],
]:
    """Preserve/restretch contained items and nested sub-containers across transformation."""
    if not contained_ids:
        return (), (), (), (), ()
    old_obj = world_objects.get(old_object_id)
    new_obj = world_objects.get(new_object_id) if new_object_id > 0 else None
    old_stretch = old_obj.slot_time_stretch if old_obj is not None else 1.0
    new_stretch = new_obj.slot_time_stretch if new_obj is not None else 1.0
    new_slots = new_obj.num_slots if new_obj is not None else 0

    kept_ids: list[int] = []
    kept_etas: list[int] = []
    kept_sub_ids: list[tuple[int, ...]] = []
    kept_sub_etas: list[tuple[int, ...]] = []
    overflow: list[tuple[int, int, tuple[int, ...], tuple[int, ...]]] = []
    for idx, c_oid in enumerate(contained_ids):
        c_eta = contained_decay_etas_ms[idx] if idx < len(contained_decay_etas_ms) else 0
        c_sub_ids = contained_sub_ids[idx] if idx < len(contained_sub_ids) else ()
        c_sub_etas = contained_sub_etas_ms[idx] if idx < len(contained_sub_etas_ms) else ()
        c_obj = world_objects.get(c_oid)
        fits_size = new_obj is not None and (
            c_obj is None or (c_obj.containable and c_obj.contain_size <= new_obj.slot_size)
        )
        if len(kept_ids) < new_slots and fits_size:
            kept_ids.append(c_oid)
            kept_etas.append(restretch_eta_on_transform(c_eta, now_ms, old_stretch, new_stretch))
            kept_sub_ids.append(c_sub_ids)
            kept_sub_etas.append(
                tuple(
                    restretch_eta_on_transform(e, now_ms, old_stretch, new_stretch)
                    for e in c_sub_etas
                )
            )
        else:
            overflow.append(
                (
                    c_oid,
                    unstretch_eta_on_remove(c_eta, now_ms, old_stretch),
                    c_sub_ids,
                    stretch_eta_tuple(c_sub_etas, now_ms, old_stretch, unstretch=True),
                )
            )
    return (
        tuple(kept_ids),
        tuple(kept_etas),
        tuple(kept_sub_ids),
        tuple(kept_sub_etas),
        tuple(overflow),
    )


def transform_container_contents(
    world_objects: Mapping[int, ServerObjectDef],
    old_object_id: int,
    new_object_id: int,
    contained_ids: tuple[int, ...],
    contained_decay_etas_ms: tuple[int, ...],
    now_ms: int,
) -> tuple[tuple[int, ...], tuple[int, ...], tuple[tuple[int, int], ...]]:
    """Preserve/restretch contained items across container transformation and emit overflows."""
    kept_ids, kept_etas, _, _, overflow_with_subs = transform_container_contents_with_subs(
        world_objects,
        old_object_id,
        new_object_id,
        contained_ids,
        contained_decay_etas_ms,
        (),
        (),
        now_ms,
    )
    overflow = tuple((oid, eta) for oid, eta, _, _ in overflow_with_subs)
    return kept_ids, kept_etas, overflow
