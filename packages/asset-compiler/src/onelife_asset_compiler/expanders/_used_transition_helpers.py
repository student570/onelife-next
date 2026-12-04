"""Helper routines for used_transition_expander.py."""

from __future__ import annotations

import math

from onelife_schema.assets import ObjectDef


def round_half_up_c(val: float) -> int:
    """Approximate C lrint() behavior for positive non-negative fractions."""
    return math.floor(val + 0.5)


def build_steps(
    obj: ObjectDef | None,
    new_obj: ObjectDef | None,
    orig_id: int,
    orig_new_id: int,
    reverse_use: bool,
    no_use: bool,
    min_use_fraction: float,
    *,
    has_last_use: bool = False,
) -> tuple[bool, bool, list[tuple[int, int, int]]]:
    """Return (did_decrement, is_same_uses_map, list of (from_id, to_id, no_change_id)).

    When ``obj`` and ``new_obj`` share ``num_uses > 1``:
    - Step durability (``dir_step = -1/+1``, ``did_decrement = True``) only if
      ``not no_use`` and (``obj.id == new_obj.id`` or ``has_last_use`` or ``reverse_use``).
    - Otherwise preserve durability (``dir_step = 0``, ``did_decrement = False``) so
      ``dummy[u] -> new_dummy[u]`` and ``base -> new_base`` with ``change_chance = 1.0``.
    """
    if (
        obj is not None
        and new_obj is not None
        and obj.num_uses > 1
        and obj.num_uses == new_obj.num_uses
    ):
        steps: list[tuple[int, int, int]] = []
        should_step = (not no_use) and (obj.id == new_obj.id or has_last_use or reverse_use)
        if should_step:
            dir_step = 1 if reverse_use else -1
        else:
            dir_step = 0
            steps.append((obj.id, new_obj.id, new_obj.id))

        for u in range(obj.num_uses):
            if (u + 1) / float(obj.num_uses) < min_use_fraction:
                continue
            u_to = u + dir_step
            from_id = -1
            if u < obj.num_uses - 1:
                from_id = obj.use_dummy_ids[u]
            elif dir_step == -1:
                from_id = obj.id

            to_id = -1
            no_change_id = -1
            if 0 <= u_to < obj.num_uses - 1:
                to_id = new_obj.use_dummy_ids[u_to]
                no_change_id = new_obj.use_dummy_ids[u] if u < obj.num_uses - 1 else new_obj.id
            elif u_to < 0:
                pass
            elif u_to >= obj.num_uses - 1:
                to_id = new_obj.id
                if dir_step == 1 and from_id != -1:
                    no_change_id = (
                        new_obj.use_dummy_ids[u] if u < new_obj.num_uses - 1 else new_obj.id
                    )
                else:
                    no_change_id = new_obj.id

            if from_id != -1 and to_id != -1:
                steps.append((from_id, to_id, no_change_id))

        return should_step, True, steps

    if reverse_use and new_obj is not None and new_obj.num_uses > 1:
        return False, False, [(orig_id, new_obj.use_dummy_ids[0], -1)]

    steps = [(orig_id, orig_new_id, orig_new_id)]
    if obj is not None and obj.num_uses > 1:
        for u in range(obj.num_uses - 1):
            use_fraction = (u + 1) / float(obj.num_uses)
            if use_fraction >= min_use_fraction:
                steps.append((obj.use_dummy_ids[u], orig_new_id, orig_new_id))
    return False, False, steps


def eligible_dummies_with_self(
    obj: ObjectDef | None, orig_id: int, min_use_fraction: float
) -> list[int]:
    out: list[int] = []
    if obj is not None and obj.num_uses > 1:
        for u in range(obj.num_uses - 1):
            if (u + 1) / float(obj.num_uses) >= min_use_fraction:
                out.append(obj.use_dummy_ids[u])
    out.append(orig_id)
    return out


def resolve_last_use_no_change(
    obj: ObjectDef,
    cur_id: int,
    reverse_use: bool,
    normal_new_id: int | None,
    objects: dict[int, ObjectDef],
) -> int:
    """Resolve new_*_no_change for a last_use terminal transition.

    When the paired normal transition transforms ``obj`` into a different object
    with identical ``num_uses > 1`` (e.g. Wet Newcomen Pump -> Dry Newcomen Pump),
    a failed ``use_chance`` roll on use 1 transitions to the counterpart's
    matching durability state rather than staying on ``obj`` itself.
    """
    if normal_new_id is None or normal_new_id <= 0 or normal_new_id == obj.id:
        return cur_id
    normal_new_obj = objects.get(normal_new_id)
    if (
        normal_new_obj is None
        or obj.num_uses <= 1
        or normal_new_obj.num_uses != obj.num_uses
        or not normal_new_obj.use_dummy_ids
    ):
        return cur_id
    return normal_new_obj.id if reverse_use else normal_new_obj.use_dummy_ids[0]
