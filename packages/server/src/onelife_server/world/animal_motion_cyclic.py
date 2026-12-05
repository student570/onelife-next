"""Cyclic natural decay detection for wild animals and rabbit holes."""

from __future__ import annotations

from collections.abc import Mapping

from onelife_schema import ServerObjectDef, TransitionRule

from onelife_server.core.transition_engine import TransitionIndex, lookup_auto_decay

RABBIT_HOLE_OBJECT_ID: int = 161
RABBIT_FAMILY_HOLE_OUT_OBJECT_ID: int = 173
_RABBIT_HOLE_INTERVENED_KEYWORDS: tuple[str, ...] = ("snare", "baited", "dug")
_PERSISTENT_ANIMAL_IDS: frozenset[int] = frozenset({575})
_PREDATOR_COOLDOWN_IDS: frozenset[int] = frozenset({427, 653, 1333, 2157})
_PREDATOR_COOLDOWN_KEYWORDS: tuple[str, ...] = (
    "attacking",
    "just bit",
    "just attacked",
    "biting",
)
_NON_CYCLIC_ANIMAL_KEYWORDS: tuple[str, ...] = (
    "domestic",
    "tame",
    "sheared",
    "shorn",
    "milked",
    "saddled",
    "harnessed",
    "penned",
    "escaped",
    "cart",
    "crowned",
    "shot",
    "dying",
    "dead ",
    "rotten",
    "fed ",
    "wounded",
    "lasso",
    "roped",
    "leashed",
    "paver",
)
_STANDALONE_JUVENILE_KEYWORDS: tuple[str, ...] = (
    "lamb",
    "calf",
    "piglet",
    "puppy",
    "chick",
    "foal",
)
_MAX_CYCLIC_DECAY_HOPS: int = 36


def _is_persistent_or_evolving_animal(
    object_id: int, world_objects: Mapping[int, ServerObjectDef] | None
) -> bool:
    if object_id in _PERSISTENT_ANIMAL_IDS:
        return True
    if world_objects is None:
        return False
    obj = world_objects.get(object_id)
    if obj is None:
        return False
    if obj.num_slots > 0:
        return True
    low = f"{obj.base_name} {obj.raw_description}".lower()
    if any(kw in low for kw in _NON_CYCLIC_ANIMAL_KEYWORDS):
        return True
    return any(kw in low and f"with {kw}" not in low for kw in _STANDALONE_JUVENILE_KEYWORDS)


def _is_attacking_predator_cooldown(
    object_id: int, world_objects: Mapping[int, ServerObjectDef] | None
) -> bool:
    if object_id in _PREDATOR_COOLDOWN_IDS:
        return True
    if world_objects is None:
        return False
    obj = world_objects.get(object_id)
    if obj is None:
        return False
    low = f"{obj.base_name} {obj.raw_description}".lower()
    return any(kw in low for kw in _PREDATOR_COOLDOWN_KEYWORDS)


def _is_wild_rabbit_hole(
    object_id: int, world_objects: Mapping[int, ServerObjectDef] | None
) -> bool:
    if world_objects is not None:
        obj = world_objects.get(object_id)
        if obj is not None:
            if obj.num_slots > 0:
                return False
            low = f"{obj.base_name} {obj.raw_description}".lower()
            if any(kw in low for kw in _RABBIT_HOLE_INTERVENED_KEYWORDS):
                return False
            return "rabbit hole" in low or "rabbit family hole" in low
    return object_id in (RABBIT_HOLE_OBJECT_ID, RABBIT_FAMILY_HOLE_OUT_OBJECT_ID)


def is_cyclic_natural_decay(
    object_id: int,
    rule: TransitionRule,
    transition_index: TransitionIndex | None = None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
) -> bool:
    """Return True if `(object_id, rule)` is a cyclic natural wild-animal or rabbit-hole timer."""
    if _is_persistent_or_evolving_animal(object_id, world_objects):
        return False
    if object_id == RABBIT_HOLE_OBJECT_ID or (rule.move != 0 and rule.new_target == object_id):
        return True
    if rule.new_target <= 0:
        return False
    is_wild_rabbit = _is_wild_rabbit_hole(object_id, world_objects)
    if transition_index is None:
        return is_wild_rabbit and _is_wild_rabbit_hole(rule.new_target, world_objects)
    if rule.new_target == RABBIT_HOLE_OBJECT_ID:
        return True
    allow_subcycle = rule.move != 0 or _is_attacking_predator_cooldown(object_id, world_objects)
    cur_oid = rule.new_target
    visited: set[int] = {object_id}
    for _ in range(_MAX_CYCLIC_DECAY_HOPS):
        if _is_persistent_or_evolving_animal(cur_oid, world_objects):
            return False
        if cur_oid == object_id:
            return True
        if cur_oid in visited:
            return allow_subcycle
        visited.add(cur_oid)
        if is_wild_rabbit and not _is_wild_rabbit_hole(cur_oid, world_objects):
            is_wild_rabbit = False
        nxt = lookup_auto_decay(transition_index, cur_oid)
        if nxt is None:
            return is_wild_rabbit and _is_wild_rabbit_hole(cur_oid, world_objects)
        if nxt.new_target <= 0:
            return False
        if nxt.new_target == object_id:
            return True
        if nxt.move != 0 and nxt.new_target == cur_oid and allow_subcycle:
            return True
        cur_oid = nxt.new_target
    return False
