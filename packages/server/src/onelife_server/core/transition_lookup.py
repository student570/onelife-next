"""O(1) transition index construction and rule-priority lookup helpers."""

from __future__ import annotations

from collections.abc import Mapping

import msgspec
from onelife_schema import ServerObjectDef, TransitionRule

TransitionKey = tuple[int, int, bool, bool]


class TransitionIndex(msgspec.Struct, frozen=True):
    """Immutable O(1) lookup index built from pre-expanded ServerWorldBundle.transitions."""

    by_key: dict[TransitionKey, TransitionRule]


def build_transition_index(transitions: tuple[TransitionRule, ...]) -> TransitionIndex:
    """Build O(1) transition lookup index preserving first-rule precedence."""
    by_key: dict[TransitionKey, TransitionRule] = {}
    for tr in transitions:
        key = (tr.actor, tr.target, tr.last_use_actor, tr.last_use_target)
        if key not in by_key:
            by_key[key] = tr
    return TransitionIndex(by_key=by_key)


def _is_full_multi_use_base(obj: ServerObjectDef | None) -> bool:
    """Return True if `obj` is a full-state base object with `num_uses > 1`."""
    return obj is not None and not obj.is_use_dummy and obj.num_uses > 1


def _is_single_or_last_use(obj: ServerObjectDef | None) -> bool:
    if obj is None:
        return False
    if obj.is_use_dummy:
        return obj.use_dummy_index == 0
    return obj.num_uses <= 1


def _lookup_with_last_use_fallback(
    by_key: Mapping[TransitionKey, TransitionRule],
    actor_id: int,
    target_id: int,
    last_use_actor: bool,
    last_use_target: bool,
) -> TransitionRule | None:
    if last_use_actor and last_use_target:
        candidates: tuple[TransitionKey, ...] = (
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


def _lookup_full_base_lt_fallback(
    by_key: Mapping[TransitionKey, TransitionRule],
    actor_id: int,
    target_id: int,
    *,
    last_use_actor: bool,
    last_use_target: bool,
    actor_full_base: bool,
    target_full_base: bool,
) -> TransitionRule | None:
    """Fallback lookup for `reverseUse + _LT/_LA` terminal rules on `num_uses > 1` base objects.

    Only applies to concrete targets (`target_id > 0`) so empty-ground / weapon rules are never
    inadvertently matched.
    """
    if target_id <= 0:
        return None

    if not last_use_target:
        lt_keys: tuple[TransitionKey, ...] = (
            ((actor_id, target_id, True, True), (actor_id, target_id, False, True))
            if last_use_actor
            else ((actor_id, target_id, False, True),)
        )
        for key in lt_keys:
            cand = by_key.get(key)
            if cand is not None and (target_full_base or cand.reverse_use_target):
                return cand

    if actor_id > 0 and not last_use_actor and actor_full_base:
        la_keys: list[TransitionKey] = []
        if last_use_target:
            la_keys.append((actor_id, target_id, True, True))
        la_keys.append((actor_id, target_id, True, False))
        if not last_use_target and target_full_base:
            la_keys.append((actor_id, target_id, True, True))
        for key in la_keys:
            cand = by_key.get(key)
            if cand is not None and cand.reverse_use_actor:
                return cand

    return None


def lookup_transition(
    index: TransitionIndex,
    actor_id: int,
    target_id: int,
    *,
    last_use_actor: bool = False,
    last_use_target: bool = False,
    actor_obj: ServerObjectDef | None = None,
    target_obj: ServerObjectDef | None = None,
    allow_person_target: bool = False,
) -> tuple[TransitionRule | None, bool]:
    """Lookup transition rule matching `server.cpp` & `transitionBank.cpp` priority.

    Returns `(rule, is_default_trans)`.
    """
    if actor_id < -1 or target_id < -1:
        return None, False

    # Empty ground (`target_id == 0`) must never match `(actor, 0, LA=True)` PvP weapon/wound rules
    eff_last_use_actor = False if (target_id == 0 and not allow_person_target) else last_use_actor
    eff_last_use_target = False if target_id == 0 else last_use_target

    rule = _lookup_with_last_use_fallback(
        index.by_key, actor_id, target_id, eff_last_use_actor, eff_last_use_target
    )
    if (
        rule is not None
        and target_id == 0
        and not allow_person_target
        and rule.actor > 0
        and rule.new_target == 0
    ):
        rule = None
    if rule is not None:
        return rule, False

    target_full_base = _is_full_multi_use_base(target_obj)
    actor_full_base = _is_full_multi_use_base(actor_obj)

    if target_id > 0:
        fb_rule = _lookup_full_base_lt_fallback(
            index.by_key,
            actor_id,
            target_id,
            last_use_actor=eff_last_use_actor,
            last_use_target=eff_last_use_target,
            actor_full_base=actor_full_base,
            target_full_base=target_full_base,
        )
        if fb_rule is not None:
            return fb_rule, False

    if actor_id < 0:
        return None, False

    # Empty-ground placement fallback `(actor, -1, LA?, False)` ONLY when `new_target > 0`.
    # Never fall back to generic consume / water-refill / tool-break `(actor, -1) -> (_, 0)` rules.
    if target_id == 0 and actor_id > 0:
        check_last = last_use_actor or _is_single_or_last_use(actor_obj)
        generic_ground = index.by_key.get((actor_id, -1, True, False)) if check_last else None
        if generic_ground is None or generic_ground.new_target <= 0:
            generic_ground = index.by_key.get((actor_id, -1, False, False))
        if generic_ground is not None and generic_ground.new_target > 0:
            return generic_ground, False

    # Default `-2` / bare-hand `0` fallback (`../OneLife/server/server.cpp:27350-27394`)
    # Both branches also respect `last_use_target` (matching 78 real `0_*_LT.txt` rules)
    # and full-state `num_uses > 1` base-object `LT=True` fallback.
    if target_id > 0 and (actor_id != 0 or (target_obj is not None and target_obj.permanent)):
        default_rule = _lookup_with_last_use_fallback(
            index.by_key, -2, target_id, False, eff_last_use_target
        )
        if default_rule is None and not eff_last_use_target:
            cand_def = index.by_key.get((-2, target_id, False, True))
            if cand_def is not None and (target_full_base or cand_def.reverse_use_target):
                default_rule = cand_def
        if default_rule is not None:
            return default_rule, True
        if actor_id <= 0 or (target_obj is not None and target_obj.num_slots == 0):
            bare_rule = _lookup_with_last_use_fallback(
                index.by_key, 0, target_id, False, eff_last_use_target
            )
            if bare_rule is None and not eff_last_use_target:
                cand_bare = index.by_key.get((0, target_id, False, True))
                if cand_bare is not None and (target_full_base or cand_bare.reverse_use_target):
                    bare_rule = cand_bare
            if bare_rule is not None and bare_rule.new_actor == 0:
                return bare_rule, True

    return None, False


def lookup_auto_decay(index: TransitionIndex, target_id: int) -> TransitionRule | None:
    """Lookup auto-decay transition `(-1, target_id)` with `LT=True` terminal fallback."""
    if target_id <= 0:
        return None
    rule = index.by_key.get((-1, target_id, False, False))
    if rule is None:
        rule = index.by_key.get((-1, target_id, False, True))
    if rule is None:
        return None
    if rule.auto_decay_seconds > 0 or rule.epoch_auto_decay > 0:
        return rule
    return None
