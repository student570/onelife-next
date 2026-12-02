"""Deterministic probability-set helpers matching categoryBank.cpp lines 386-458 & 977-1005."""

from __future__ import annotations

import math

from onelife_schema.assets import CategoryDef


def _validate_weight(cat_id: int, oid: int, weight: float) -> None:
    if not math.isfinite(weight) or weight < 0.0:
        raise ValueError(f"Category {cat_id} object {oid} has invalid weight {weight}")


def compute_prob_set_cdf(cat: CategoryDef) -> tuple[tuple[int, float], ...]:
    """Return cumulative upper bounds `[(object_id, cumulative_weight), ...]`."""
    if not cat.is_probability_set:
        raise ValueError(f"Category {cat.parent_id} is not a probSet")
    cdf: list[tuple[int, float]] = []
    acc = 0.0
    for oid, w in zip(cat.object_ids, cat.object_weights, strict=True):
        _validate_weight(cat.parent_id, oid, w)
        acc += w
        cdf.append((oid, acc))
    return tuple(cdf)


def resolve_prob_set_pick(cat: CategoryDef, unit_sample: float) -> int:
    """Deterministically pick an object from probSet matching categoryBank.cpp:977-994."""
    if not cat.is_probability_set:
        raise ValueError(f"Category {cat.parent_id} is not a probSet")
    if not math.isfinite(unit_sample) or not (0.0 <= unit_sample <= 1.0):
        raise ValueError(f"unit_sample must be finite and in [0, 1], got {unit_sample}")
    weight_sum = 0.0
    last_nonzero_oid: int | None = None
    for oid, w in zip(cat.object_ids, cat.object_weights, strict=True):
        _validate_weight(cat.parent_id, oid, w)
        if w == 0.0:
            continue
        last_nonzero_oid = oid
        weight_sum += w
        if weight_sum >= unit_sample:
            return oid
    if last_nonzero_oid is not None and weight_sum >= 1.0 - 1e-6:
        return last_nonzero_oid
    return cat.parent_id
