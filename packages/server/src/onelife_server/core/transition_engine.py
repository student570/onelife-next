"""Pure Functional Core for deterministic OneLife transition matching & probSet evaluation.

Strictly matches `../OneLife/gameSource/transitionBank.cpp`, `../OneLife/gameSource/objectBank.cpp`,
`../OneLife/gameSource/categoryBank.cpp`, and `../OneLife/server/server.cpp`:
1. Consumes pre-expanded `ServerWorldBundle.transitions` directly (never re-expands categories).
2. Dual last-use fallback order: `(True, True) -> (True, False) -> (False, True) -> (False, False)`,
   plus full-state `num_uses > 1` base-object `LT=True` / `reverseUse` fallback.
3. Default `-2` and bare-hand `0` fallbacks also respect `last_use_target` (`0_*_LT.txt`).
4. Empty-ground (`target_id == 0`) blocks PvP `(actor, 0, LA=True)` rules and only falls back to
   `(actor, -1, False, False)` when `new_target > 0` (placement), never generic-consume/refill.
5. `actor_change_chance` / `target_change_chance`: `chance <= 0.0 or rng.random() >= chance`.
6. `probSet`: `rng.random()` is consumed ONLY when target/actor is a confirmed `is_probability_set`.
7. Splits `can_pickup_age()` (held transitions) from `can_pickup_ground_object()` (ground pickup)
   and enforces `DEFAULT_ACTION_AGE (3.0)` when `new_actor == 0` (`server.cpp:27486-27490`).
"""

from __future__ import annotations

import math
import random
from collections.abc import Mapping

import msgspec
from onelife_schema import CategoryDef, ServerObjectDef, ServerWorldBundle

from onelife_server.core.transition_lookup import (
    TransitionIndex,
    TransitionKey,
    build_transition_index,
    lookup_auto_decay,
    lookup_transition,
)

DEFAULT_ACTION_AGE: float = 3.0


class TransitionOutcome(msgspec.Struct, frozen=True):
    """Immutable result of evaluating a single transition attempt."""

    matched: bool
    actor_id: int
    target_id: int
    new_actor: int
    new_target: int
    auto_decay_seconds: int = 0
    epoch_auto_decay: int = 0
    is_default_trans: bool = False
    move: int = 0
    desired_move_dist: int = 0
    blocked_by_age: bool = False
    rule_source_kind: str = ""


def can_pickup_age(
    obj_id: int,
    player_age: float,
    objects: Mapping[int, ServerObjectDef],
) -> bool:
    """Check `min_pickup_age` / `max_pickup_age` only (`objectBank.cpp:6998-7010`).

    Does NOT reject `permanent=True` so held permanent transitions (`server.cpp:27165-27167`)
    remain valid.
    """
    if not math.isfinite(player_age) or player_age < 0.0:
        return False
    if obj_id <= 0:
        return True
    obj = objects.get(obj_id)
    if obj is None:
        return False
    if player_age < float(obj.min_pickup_age):
        return False
    if obj.max_pickup_age >= 0 and player_age > float(obj.max_pickup_age):
        return False
    return True


def can_pickup_ground_object(
    obj_id: int,
    player_age: float,
    objects: Mapping[int, ServerObjectDef],
) -> bool:
    """Check ground pickup: `not permanent` + `can_pickup_age()` (`server.cpp:27720`)."""
    if obj_id <= 0:
        return False
    obj = objects.get(obj_id)
    if obj is None or obj.permanent:
        return False
    return can_pickup_age(obj_id, player_age, objects)


def _is_prob_set(obj_id: int, categories: Mapping[int, CategoryDef]) -> bool:
    if obj_id <= 0:
        return False
    cat = categories.get(obj_id)
    return cat is not None and cat.is_probability_set


def resolve_prob_set(
    obj_id: int,
    categories: Mapping[int, CategoryDef],
    rng: random.Random,
) -> int:
    """Resolve `obj_id` through a probSet, consuming `rng.random()` ONLY if `is_probability_set`."""
    if _is_prob_set(obj_id, categories):
        return pick_from_prob_set(obj_id, categories, rng.random())
    return obj_id


def is_var_serial_parent(obj: ServerObjectDef | None) -> bool:
    """Return True if object has `variable_dummy_ids` and `+varSerialNumber` semantics."""
    if obj is None or not obj.variable_dummy_ids:
        return False
    if obj.use_var_serial_numbers:
        return True
    return "+varSerialNumber" in obj.raw_description


def resolve_var_serial_dummy(
    obj_id: int,
    objects: Mapping[int, ServerObjectDef],
    *,
    serial_counters: dict[int, int] | None = None,
) -> int:
    """Instantiate a `+varSerialNumber` parent object into `variable_dummy_ids[idx]`."""
    if obj_id <= 0:
        return obj_id
    obj = objects.get(obj_id)
    if not is_var_serial_parent(obj) or obj is None:
        return obj_id
    dummies = obj.variable_dummy_ids
    if serial_counters is not None:
        idx = serial_counters.get(obj_id, 0) % len(dummies)
        serial_counters[obj_id] = idx + 1
        return dummies[idx]
    return dummies[0]


def pick_from_prob_set(
    parent_id: int,
    categories: Mapping[int, CategoryDef],
    rand_float: float,
) -> int:
    """Deterministic `pickFromProbSet` matching `../OneLife/gameSource/categoryBank.cpp:977-994`."""
    cat = categories.get(parent_id)
    if cat is None or not cat.is_probability_set:
        return parent_id

    pairs = list(zip(cat.object_ids, cat.object_weights, strict=False))
    if not pairs:
        return 0

    valid_pairs = [(oid, w) for oid, w in pairs if math.isfinite(w) and w > 0.0]
    total_weight = sum(w for _, w in valid_pairs)
    if not valid_pairs or not math.isfinite(total_weight) or total_weight <= 0.0:
        return cat.parent_id

    safe_rand = max(0.0, min(1.0, rand_float if math.isfinite(rand_float) else 0.0))
    target = safe_rand * total_weight if total_weight > 1.0 else safe_rand
    weight_sum = 0.0
    last_valid_oid = valid_pairs[-1][0]
    for oid, weight in valid_pairs:
        last_valid_oid = oid
        weight_sum += weight
        if weight_sum >= target:
            return oid
    if total_weight >= 1.0 - 1e-6:
        return last_valid_oid
    return cat.parent_id


def _meets_min_use_fraction(
    obj: ServerObjectDef | None,
    min_fraction: float,
    objects: Mapping[int, ServerObjectDef],
) -> bool:
    if not math.isfinite(min_fraction) or min_fraction <= 0.0 or obj is None:
        return True
    if obj.is_use_dummy and obj.use_dummy_parent > 0:
        parent = objects.get(obj.use_dummy_parent)
        total_uses = parent.num_uses if parent is not None and parent.num_uses > 0 else obj.num_uses
        remaining_uses = max(0, obj.use_dummy_index + 1)
    else:
        total_uses = obj.num_uses
        remaining_uses = obj.num_uses
    if total_uses <= 0:
        return True
    return (float(remaining_uses) / float(total_uses)) + 1e-9 >= min_fraction


def evaluate_transition(
    index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    *,
    actor_id: int,
    target_id: int,
    rng: random.Random,
    player_age: float = 20.0,
    last_use_actor: bool = False,
    last_use_target: bool = False,
    allow_person_target: bool = False,
    var_serial_counters: dict[int, int] | None = None,
) -> TransitionOutcome:
    """Purely evaluate a transition between `actor_id` and `target_id`."""
    if not math.isfinite(player_age) or player_age < 0.0:
        return TransitionOutcome(
            matched=False,
            actor_id=actor_id,
            target_id=target_id,
            new_actor=actor_id,
            new_target=target_id,
            blocked_by_age=True,
        )
    actor_obj = world_bundle.objects.get(actor_id) if actor_id > 0 else None
    target_obj = world_bundle.objects.get(target_id) if target_id > 0 else None
    rule, is_default = lookup_transition(
        index,
        actor_id,
        target_id,
        last_use_actor=last_use_actor,
        last_use_target=last_use_target,
        actor_obj=actor_obj,
        target_obj=target_obj,
        allow_person_target=allow_person_target,
    )
    if rule is None:
        return TransitionOutcome(
            matched=False,
            actor_id=actor_id,
            target_id=target_id,
            new_actor=actor_id,
            new_target=target_id,
        )

    if (
        not rule.last_use_actor
        and not _meets_min_use_fraction(
            actor_obj, rule.actor_min_use_fraction, world_bundle.objects
        )
    ) or (
        not rule.last_use_target
        and not _meets_min_use_fraction(
            target_obj, rule.target_min_use_fraction, world_bundle.objects
        )
    ):
        return TransitionOutcome(
            matched=False,
            actor_id=actor_id,
            target_id=target_id,
            new_actor=actor_id,
            new_target=target_id,
            rule_source_kind=rule.source_kind,
        )

    # Pre-check deterministic `new_actor == 0` before consuming rng
    deterministic_new_actor_zero = (is_default and actor_id == 0) or (
        not is_default
        and (
            (rule.actor_change_chance >= 1.0 and rule.new_actor == 0)
            or (
                rule.actor_change_chance <= 0.0
                and (
                    rule.new_actor_no_change == 0
                    or (rule.new_actor_no_change < 0 and actor_id == 0)
                )
            )
        )
    )
    if (is_default or deterministic_new_actor_zero) and player_age < DEFAULT_ACTION_AGE:
        return TransitionOutcome(
            matched=False,
            actor_id=actor_id,
            target_id=target_id,
            new_actor=actor_id,
            new_target=target_id,
            blocked_by_age=True,
            rule_source_kind=rule.source_kind,
        )
    if not is_default:
        det_actor: int | None = None
        if rule.actor_change_chance >= 1.0:
            det_actor = rule.new_actor
        elif rule.actor_change_chance <= 0.0:
            det_actor = rule.new_actor_no_change if rule.new_actor_no_change >= 0 else actor_id
        if (
            det_actor is not None
            and det_actor > 0
            and not _is_prob_set(det_actor, world_bundle.categories)
            and not can_pickup_age(det_actor, player_age, world_bundle.objects)
        ):
            return TransitionOutcome(
                matched=False,
                actor_id=actor_id,
                target_id=target_id,
                new_actor=actor_id,
                new_target=target_id,
                blocked_by_age=True,
                rule_source_kind=rule.source_kind,
            )

    new_actor = actor_id if is_default else rule.new_actor
    new_target = rule.new_target

    if not is_default and rule.actor_change_chance < 1.0:
        if rule.actor_change_chance <= 0.0 or rng.random() >= rule.actor_change_chance:
            new_actor = rule.new_actor_no_change if rule.new_actor_no_change >= 0 else actor_id

    if rule.target_change_chance < 1.0:
        if rule.target_change_chance <= 0.0 or rng.random() >= rule.target_change_chance:
            new_target = rule.new_target_no_change if rule.new_target_no_change >= 0 else target_id

    # Consume rng.random() ONLY when confirmed probSet (`transitionBank.cpp:2087-2125`)
    new_actor = resolve_prob_set(new_actor, world_bundle.categories, rng)
    new_target = resolve_prob_set(new_target, world_bundle.categories, rng)
    new_actor = resolve_var_serial_dummy(
        new_actor, world_bundle.objects, serial_counters=var_serial_counters
    )
    new_target = resolve_var_serial_dummy(
        new_target, world_bundle.objects, serial_counters=var_serial_counters
    )

    # Age gate (`server.cpp:27486-27490`):
    # final new_actor == 0 requires player_age >= DEFAULT_ACTION_AGE (3.0);
    # non-default new_actor > 0 requires can_pickup_age(new_actor, player_age).
    if new_actor == 0 and player_age < DEFAULT_ACTION_AGE:
        return TransitionOutcome(
            matched=False,
            actor_id=actor_id,
            target_id=target_id,
            new_actor=actor_id,
            new_target=target_id,
            blocked_by_age=True,
            rule_source_kind=rule.source_kind,
        )
    if (
        not is_default
        and new_actor > 0
        and not can_pickup_age(new_actor, player_age, world_bundle.objects)
    ):
        return TransitionOutcome(
            matched=False,
            actor_id=actor_id,
            target_id=target_id,
            new_actor=actor_id,
            new_target=target_id,
            blocked_by_age=True,
            rule_source_kind=rule.source_kind,
        )

    return TransitionOutcome(
        matched=True,
        actor_id=actor_id,
        target_id=target_id,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=rule.auto_decay_seconds,
        epoch_auto_decay=rule.epoch_auto_decay,
        is_default_trans=is_default,
        move=rule.move,
        desired_move_dist=rule.desired_move_dist,
        blocked_by_age=False,
        rule_source_kind=rule.source_kind,
    )


__all__ = [
    "DEFAULT_ACTION_AGE",
    "TransitionIndex",
    "TransitionKey",
    "TransitionOutcome",
    "build_transition_index",
    "can_pickup_age",
    "can_pickup_ground_object",
    "evaluate_transition",
    "is_var_serial_parent",
    "lookup_auto_decay",
    "lookup_transition",
    "pick_from_prob_set",
    "resolve_prob_set",
    "resolve_var_serial_dummy",
]
