"""Pure Functional Core for deterministic OneLife transition matching & probSet evaluation.

Strictly matches `../OneLife/gameSource/transitionBank.cpp`, `../OneLife/gameSource/objectBank.cpp`,
`../OneLife/gameSource/categoryBank.cpp`, and `../OneLife/server/server.cpp`:
1. Consumes pre-expanded `ServerWorldBundle.transitions` directly (never re-expands categories).
2. Dual last-use fallback order: `(True, True) -> (True, False) -> (False, True) -> (False, False)`.
3. Default `-2` and bare-hand `0` fallbacks also respect `last_use_target` (`0_*_LT.txt`).
4. `actor_change_chance` / `target_change_chance`: `chance <= 0.0 or rng.random() >= chance`.
5. `probSet`: `rng.random()` is consumed ONLY when target/actor is a confirmed `is_probability_set`.
6. Splits `can_pickup_age()` (held transitions) from `can_pickup_ground_object()` (ground pickup)
   and enforces `DEFAULT_ACTION_AGE (3.0)` when `new_actor == 0` (`server.cpp:27486-27490`).
"""

from __future__ import annotations

import random
from collections.abc import Mapping

import msgspec
from onelife_schema import CategoryDef, ServerObjectDef, ServerWorldBundle, TransitionRule

TransitionKey = tuple[int, int, bool, bool]
DEFAULT_ACTION_AGE: float = 3.0


class TransitionIndex(msgspec.Struct, frozen=True):
    """Immutable O(1) lookup index built from pre-expanded ServerWorldBundle.transitions."""

    by_key: dict[TransitionKey, TransitionRule]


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


def build_transition_index(transitions: tuple[TransitionRule, ...]) -> TransitionIndex:
    """Build O(1) transition lookup index preserving first-rule precedence."""
    by_key: dict[TransitionKey, TransitionRule] = {}
    for tr in transitions:
        key = (tr.actor, tr.target, tr.last_use_actor, tr.last_use_target)
        if key not in by_key:
            by_key[key] = tr
    return TransitionIndex(by_key=by_key)


def can_pickup_age(
    obj_id: int,
    player_age: float,
    objects: Mapping[int, ServerObjectDef],
) -> bool:
    """Check `min_pickup_age` / `max_pickup_age` only (`objectBank.cpp:6998-7010`).

    Does NOT reject `permanent=True` so held permanent transitions (`server.cpp:27165-27167`)
    remain valid.
    """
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


def pick_from_prob_set(
    parent_id: int,
    categories: Mapping[int, CategoryDef],
    rand_float: float,
) -> int:
    """Deterministic `pickFromProbSet` matching `../OneLife/gameSource/categoryBank.cpp:977-994`."""
    cat = categories.get(parent_id)
    if cat is None or not cat.is_probability_set:
        return parent_id

    weight_sum = 0.0
    for oid, weight in zip(cat.object_ids, cat.object_weights, strict=True):
        weight_sum += weight
        if weight_sum >= rand_float:
            return oid
    return parent_id


def _lookup_with_last_use_fallback(
    by_key: Mapping[TransitionKey, TransitionRule],
    actor_id: int,
    target_id: int,
    last_use_actor: bool,
    last_use_target: bool,
) -> TransitionRule | None:
    if last_use_actor and last_use_target:
        candidates = (
            (actor_id, target_id, True, True),
            (actor_id, target_id, True, False),
            (actor_id, target_id, False, True),
            (actor_id, target_id, False, False),
        )
    elif last_use_actor:
        candidates = (
            (actor_id, target_id, True, False),
            (actor_id, target_id, False, False),
        )
    elif last_use_target:
        candidates = (
            (actor_id, target_id, False, True),
            (actor_id, target_id, False, False),
        )
    else:
        candidates = ((actor_id, target_id, False, False),)

    for key in candidates:
        rule = by_key.get(key)
        if rule is not None:
            return rule
    return None


def lookup_transition(
    index: TransitionIndex,
    actor_id: int,
    target_id: int,
    *,
    last_use_actor: bool = False,
    last_use_target: bool = False,
    target_obj: ServerObjectDef | None = None,
) -> tuple[TransitionRule | None, bool]:
    """Lookup transition rule matching `server.cpp` & `transitionBank.cpp` priority.

    Returns `(rule, is_default_trans)`.
    """
    rule = _lookup_with_last_use_fallback(
        index.by_key, actor_id, target_id, last_use_actor, last_use_target
    )
    if rule is not None:
        return rule, False

    # Generic empty-ground use: (actor, -1) when target_id == 0
    if target_id == 0 and actor_id > 0:
        generic_ground = _lookup_with_last_use_fallback(
            index.by_key, actor_id, -1, last_use_actor, False
        )
        if generic_ground is not None:
            return generic_ground, False

    # Default `-2` / bare-hand `0` fallback (`../OneLife/server/server.cpp:27350-27394`)
    # Both branches also respect `last_use_target` (matching 78 real `0_*_LT.txt` rules).
    if target_id > 0 and (actor_id != 0 or (target_obj is not None and target_obj.permanent)):
        default_rule = _lookup_with_last_use_fallback(
            index.by_key, -2, target_id, False, last_use_target
        )
        if default_rule is not None:
            return default_rule, True
        if actor_id <= 0 or (target_obj is not None and target_obj.num_slots == 0):
            bare_rule = _lookup_with_last_use_fallback(
                index.by_key, 0, target_id, False, last_use_target
            )
            if bare_rule is not None and bare_rule.new_actor == 0:
                return bare_rule, True

    return None, False


def lookup_auto_decay(index: TransitionIndex, target_id: int) -> TransitionRule | None:
    """Lookup auto-decay transition `(-1, target_id)`."""
    if target_id <= 0:
        return None
    rule = index.by_key.get((-1, target_id, False, False))
    if rule is None:
        return None
    if rule.auto_decay_seconds != 0 or rule.epoch_auto_decay > 0:
        return rule
    return None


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
) -> TransitionOutcome:
    """Purely evaluate a transition between `actor_id` and `target_id`."""
    target_obj = world_bundle.objects.get(target_id) if target_id > 0 else None
    rule, is_default = lookup_transition(
        index,
        actor_id,
        target_id,
        last_use_actor=last_use_actor,
        last_use_target=last_use_target,
        target_obj=target_obj,
    )
    if rule is None:
        return TransitionOutcome(
            matched=False,
            actor_id=actor_id,
            target_id=target_id,
            new_actor=actor_id,
            new_target=target_id,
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

    # Age gate (`server.cpp:27486-27490`):
    # rule.new_actor == 0 requires player_age >= DEFAULT_ACTION_AGE (3.0);
    # non-default new_actor > 0 requires can_pickup_age(new_actor, player_age).
    if rule.new_actor == 0 and player_age < DEFAULT_ACTION_AGE:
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
