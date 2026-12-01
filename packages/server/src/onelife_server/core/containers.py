"""Pure Functional Core for containers, slot_time_stretch, 6-slot clothing, and mounting.

Aligns with `../OneLife/server/map.cpp:6548-6560, 8244, 8387, 8985-8986` and
`../OneLife/server/server.cpp:4793-4826, 27305-27347`.
"""

from __future__ import annotations

from collections.abc import Mapping

from onelife_schema import ServerObjectDef


def can_put_in_container(
    container_obj: ServerObjectDef,
    item_obj: ServerObjectDef,
    contained_ids: tuple[int, ...],
    *,
    container_id: int = 0,
    item_id: int = 0,
) -> bool:
    """Validate container slot capacity, size, lock, and anti-recursion."""
    if container_obj.num_slots <= 0 or container_obj.slots_locked:
        return False
    if len(contained_ids) >= container_obj.num_slots:
        return False
    if not item_obj.containable:
        return False
    if item_obj.contain_size > container_obj.slot_size:
        return False
    if container_id > 0 and item_id > 0 and container_id == item_id:
        return False
    return True


def stretch_eta_on_put(item_eta_ms: int, now_ms: int, slot_time_stretch: float) -> int:
    """Convert world-rate decay ETA into container-stretched ETA (`map.cpp:8244`)."""
    if item_eta_ms <= 0:
        return 0
    offset = max(0, item_eta_ms - now_ms)
    stretch = max(0.01, float(slot_time_stretch))
    return now_ms + max(1, round(float(offset) / stretch))


def unstretch_eta_on_remove(slot_eta_ms: int, now_ms: int, slot_time_stretch: float) -> int:
    """Convert container-stretched ETA back to world-rate ETA (`map.cpp:8387`)."""
    if slot_eta_ms <= 0:
        return 0
    offset = max(0, slot_eta_ms - now_ms)
    stretch = max(0.01, float(slot_time_stretch))
    return now_ms + max(1, round(float(offset) * stretch))


def restretch_eta_on_transform(
    slot_eta_ms: int,
    now_ms: int,
    old_stretch: float,
    new_stretch: float,
) -> int:
    """Re-scale contained item ETA when container transforms (`map.cpp:8985-8986`)."""
    if slot_eta_ms <= 0:
        return 0
    old_s = max(0.01, float(old_stretch))
    new_s = max(0.01, float(new_stretch))
    if abs(old_s - new_s) < 1e-9:
        return slot_eta_ms
    offset = max(0, slot_eta_ms - now_ms)
    return now_ms + max(1, round(float(offset) * old_s / new_s))


def resolve_wear_slot(
    item_obj: ServerObjectDef,
    current_slots: Mapping[str, int],
) -> str | None:
    """Resolve target clothing slot key (`h`, `t`, `b`, `s`, `s2`, `p`) or None."""
    c_type = item_obj.clothing
    if c_type in ("h", "t", "b", "p"):
        return c_type
    if c_type == "s":
        if "s" not in current_slots:
            return "s"
        if "s2" not in current_slots:
            return "s2"
        return "s"
    return None


def can_mount_object(obj: ServerObjectDef) -> bool:
    """Return True if object can be mounted as a rideable (`rideable=True`)."""
    return obj.rideable


def compute_effective_speed_mult(
    world_objects: Mapping[int, ServerObjectDef],
    clothing_slots: Mapping[str, int],
    mounted_object_id: int,
) -> float:
    """Aggregate movement speed multiplier from worn clothing and mounted object."""
    mult = 1.0
    for oid in clothing_slots.values():
        obj = world_objects.get(oid)
        if obj is not None and obj.speed_mult > 0.0:
            mult *= obj.speed_mult
    if mounted_object_id > 0:
        mount_obj = world_objects.get(mounted_object_id)
        if mount_obj is not None and mount_obj.speed_mult > 0.0:
            mult *= mount_obj.speed_mult
    return max(0.1, mult)


def transform_container_contents(
    world_objects: Mapping[int, ServerObjectDef],
    old_object_id: int,
    new_object_id: int,
    contained_ids: tuple[int, ...],
    contained_decay_etas_ms: tuple[int, ...],
    now_ms: int,
) -> tuple[tuple[int, ...], tuple[int, ...], tuple[tuple[int, int], ...]]:
    """Preserve/restretch contained items across container transformation and emit overflows."""
    if not contained_ids:
        return (), (), ()
    old_obj = world_objects.get(old_object_id)
    new_obj = world_objects.get(new_object_id) if new_object_id > 0 else None
    old_stretch = old_obj.slot_time_stretch if old_obj is not None else 1.0
    new_stretch = new_obj.slot_time_stretch if new_obj is not None else 1.0
    new_slots = new_obj.num_slots if new_obj is not None else 0

    kept_ids: list[int] = []
    kept_etas: list[int] = []
    overflow: list[tuple[int, int]] = []
    for idx, c_oid in enumerate(contained_ids):
        c_eta = contained_decay_etas_ms[idx] if idx < len(contained_decay_etas_ms) else 0
        if idx < new_slots:
            kept_ids.append(c_oid)
            kept_etas.append(restretch_eta_on_transform(c_eta, now_ms, old_stretch, new_stretch))
        else:
            overflow.append((c_oid, unstretch_eta_on_remove(c_eta, now_ms, old_stretch)))
    return tuple(kept_ids), tuple(kept_etas), tuple(overflow)
