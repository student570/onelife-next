"""Shared craving candidate pool filtering for TickEngine and lifecycle physiology."""

from __future__ import annotations

from collections.abc import Mapping

from onelife_schema import ServerObjectDef

from onelife_server.core.physiology import canonical_yum_food_id

EXCLUDED_CRAVING_OBJECT_IDS: frozenset[int] = frozenset({837})  # Psilocybe Mushroom
MAX_CRAVING_FOOD_VALUE: int = 20


def is_eligible_craving_food(obj: ServerObjectDef) -> bool:
    """Return True if `obj` is eligible for player cravings."""
    if obj.food_value <= 0 or obj.food_value > MAX_CRAVING_FOOD_VALUE:
        return False
    if obj.is_use_dummy or obj.is_variable_dummy:
        return False
    if obj.alcohol > 0:
        return False
    if obj.id in EXCLUDED_CRAVING_OBJECT_IDS:
        return False
    return canonical_yum_food_id(obj) not in EXCLUDED_CRAVING_OBJECT_IDS


def build_edible_craving_pool(objects: Mapping[int, ServerObjectDef]) -> tuple[int, ...]:
    """Build sorted tuple of canonical food IDs eligible for player cravings."""
    return tuple(
        sorted(
            {
                canonical_yum_food_id(obj)
                for obj in objects.values()
                if is_eligible_craving_food(obj)
            }
        )
    )
