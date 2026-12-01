"""Deterministic probability-set helpers matching categoryBank.cpp lines 386-458 & 977-1005."""

from __future__ import annotations

from onelife_schema.assets import CategoryDef


def compute_prob_set_cdf(cat: CategoryDef) -> tuple[tuple[int, float], ...]:
    """Return cumulative upper bounds `[(object_id, cumulative_weight), ...]`."""
    if not cat.is_probability_set:
        raise ValueError(f"Category {cat.parent_id} is not a probSet")
    cdf: list[tuple[int, float]] = []
    acc = 0.0
    for oid, w in zip(cat.object_ids, cat.object_weights, strict=True):
        acc += w
        cdf.append((oid, acc))
    return tuple(cdf)


def resolve_prob_set_pick(cat: CategoryDef, unit_sample: float) -> int:
    """Deterministically pick an object from probSet matching categoryBank.cpp:977-994."""
    if not cat.is_probability_set:
        raise ValueError(f"Category {cat.parent_id} is not a probSet")
    weight_sum = 0.0
    for oid, w in zip(cat.object_ids, cat.object_weights, strict=True):
        weight_sum += w
        if weight_sum >= unit_sample:
            return oid
    return cat.parent_id
