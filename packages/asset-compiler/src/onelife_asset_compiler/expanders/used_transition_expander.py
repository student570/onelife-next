"""Used-object transition expander replicating transitionBank.cpp lines 861-1496."""

from __future__ import annotations

import logging

import msgspec
from onelife_schema.assets import ObjectDef, TransitionRule

from onelife_asset_compiler.expanders._used_transition_helpers import (
    build_steps,
    eligible_dummies_with_self,
    resolve_last_use_no_change,
    round_half_up_c,
)

MAX_EXPANSIONS_PER_RULE = 4096

logger = logging.getLogger(__name__)


def expand_used_object_transitions(
    rules: list[TransitionRule],
    objects: dict[int, ObjectDef],
    allowed_legacy_last_use: frozenset[tuple[int, int]] = frozenset(),
) -> tuple[list[tuple[int, int, bool, bool]], list[TransitionRule]]:
    """Expand numUses > 1 dummy transitions matching transitionBank.cpp lines 861-1496.

    Returns (keys_to_delete, rules_to_upsert).
    """
    authored_keys: set[tuple[int, int, bool, bool]] = {
        (r.actor, r.target, r.last_use_actor, r.last_use_target)
        for r in rules
        if r.source_kind == "authored"
    }
    la_keys: set[tuple[int, int]] = {(r.actor, r.target) for r in rules if r.last_use_actor}
    lt_keys: set[tuple[int, int]] = {(r.actor, r.target) for r in rules if r.last_use_target}
    non_lt_by_key: dict[tuple[int, int, bool], TransitionRule] = {
        (r.actor, r.target, r.last_use_actor): r for r in rules if not r.last_use_target
    }
    non_la_by_key: dict[tuple[int, int, bool], TransitionRule] = {
        (r.actor, r.target, r.last_use_target): r for r in rules if not r.last_use_actor
    }

    to_delete: list[tuple[int, int, bool, bool]] = []
    deleted_keys: set[tuple[int, int, bool, bool]] = set()
    normal_additions: list[TransitionRule] = []
    last_use_additions: list[TransitionRule] = []

    # Process normal rules before last_use rules so reverseUse deletions of (False, False)
    # keys are recorded before reverseUse + _LA/_LT terminal rules emit their replacements.
    ordered_rules = sorted(rules, key=lambda r: r.last_use_actor or r.last_use_target)

    for tr in ordered_rules:
        orig_key = (tr.actor, tr.target, tr.last_use_actor, tr.last_use_target)
        rule_additions: list[TransitionRule] = []

        def _append_rule(
            cand: TransitionRule,
            _orig: tuple[int, int, bool, bool] = orig_key,
            _bucket: list[TransitionRule] = rule_additions,
            _tr: TransitionRule = tr,
        ) -> None:
            cand_key = (cand.actor, cand.target, cand.last_use_actor, cand.last_use_target)
            if cand_key != _orig and cand_key in authored_keys and cand_key not in deleted_keys:
                return
            if len(_bucket) >= MAX_EXPANSIONS_PER_RULE:
                raise ValueError(
                    f"Used-object transition expansion for ({_tr.actor}, {_tr.target}) "
                    f"exceeded limit {MAX_EXPANSIONS_PER_RULE}"
                )
            _bucket.append(cand)

        actor = objects.get(tr.actor) if tr.actor > 0 else None
        target = objects.get(tr.target) if tr.target > 0 else None
        new_actor = objects.get(tr.new_actor) if tr.new_actor > 0 else None
        new_target = objects.get(tr.new_target) if tr.new_target > 0 else None

        actor_use_chance = (
            actor.use_chance
            if (actor is not None and actor.num_uses > 1 and not tr.no_use_actor)
            else 1.0
        )
        target_use_chance = (
            target.use_chance
            if (target is not None and target.num_uses > 1 and not tr.no_use_target)
            else 1.0
        )

        base = msgspec.structs.replace(
            tr,
            last_use_actor=False,
            last_use_target=False,
            reverse_use_actor=False,
            reverse_use_target=False,
            no_use_actor=False,
            no_use_target=False,
            comment="",
            source_kind="used_object",
        )

        target_use_tag_processed = False
        if (
            target is not None
            and new_target is not None
            and target.num_uses <= 1
            and new_target.num_uses > 1
        ):
            use_target = target.tags.become_use_target
            if 0 < use_target < new_target.num_uses:
                base = msgspec.structs.replace(
                    base, new_target=new_target.use_dummy_ids[use_target - 1]
                )
                target_use_tag_processed = True

        pair_key = (tr.actor, tr.target)
        has_la = pair_key in la_keys
        has_lt = pair_key in lt_keys
        processed = False

        if not tr.last_use_target and not tr.last_use_actor:
            actor_dec, actor_mapped, actor_steps = build_steps(
                actor,
                new_actor,
                base.actor,
                base.new_actor,
                tr.reverse_use_actor,
                tr.no_use_actor,
                tr.actor_min_use_fraction,
                has_last_use=has_la,
            )
            target_dec, target_mapped, target_steps = build_steps(
                target,
                new_target,
                base.target,
                base.new_target,
                tr.reverse_use_target,
                tr.no_use_target,
                tr.target_min_use_fraction,
                has_last_use=has_lt,
            )

            if actor_dec or target_dec or actor_mapped or target_mapped:
                if len(actor_steps) * len(target_steps) > MAX_EXPANSIONS_PER_RULE:
                    raise ValueError(
                        f"Used-object transition Cartesian product for ({tr.actor}, {tr.target}) "
                        f"exceeds limit {MAX_EXPANSIONS_PER_RULE}"
                    )
                for a_from, a_to, a_no_chg in actor_steps:
                    for t_from, t_to, t_no_chg in target_steps:
                        _append_rule(
                            msgspec.structs.replace(
                                base,
                                actor=a_from,
                                new_actor=a_to,
                                target=t_from,
                                new_target=t_to,
                                actor_change_chance=actor_use_chance if actor_dec else 1.0,
                                target_change_chance=target_use_chance if target_dec else 1.0,
                                new_actor_no_change=a_no_chg,
                                new_target_no_change=t_no_chg,
                            )
                        )
                if (actor_dec and tr.reverse_use_actor and not tr.no_use_actor) or (
                    target_dec and tr.reverse_use_target and not tr.no_use_target
                ):
                    to_delete.append(orig_key)
                    deleted_keys.add(orig_key)
                processed = True
            else:
                if (
                    target is not None
                    and new_actor is not None
                    and target.num_uses > 1
                    and target.num_uses == new_actor.num_uses
                    and target.use_chance == new_actor.use_chance
                ):
                    actor_cands = eligible_dummies_with_self(
                        actor, base.actor, tr.actor_min_use_fraction
                    )
                    for u in range(target.num_uses - 1):
                        if (u + 1) / float(target.num_uses) < tr.target_min_use_fraction:
                            continue
                        for a_id in actor_cands:
                            _append_rule(
                                msgspec.structs.replace(
                                    base,
                                    actor=a_id,
                                    target=target.use_dummy_ids[u],
                                    new_actor=new_actor.use_dummy_ids[u],
                                )
                            )
                    for a_id in actor_cands:
                        if a_id != base.actor:
                            _append_rule(msgspec.structs.replace(base, actor=a_id))
                    processed = True
                elif (
                    actor is not None
                    and new_target is not None
                    and actor.num_uses > 1
                    and actor.num_uses == new_target.num_uses
                    and actor.use_chance == new_target.use_chance
                ):
                    target_cands = eligible_dummies_with_self(
                        target, base.target, tr.target_min_use_fraction
                    )
                    for u in range(actor.num_uses - 1):
                        if (u + 1) / float(actor.num_uses) < tr.actor_min_use_fraction:
                            continue
                        for t_id in target_cands:
                            _append_rule(
                                msgspec.structs.replace(
                                    base,
                                    actor=actor.use_dummy_ids[u],
                                    target=t_id,
                                    new_target=new_target.use_dummy_ids[u],
                                )
                            )
                    for t_id in target_cands:
                        if t_id != base.target:
                            _append_rule(msgspec.structs.replace(base, target=t_id))
                    processed = True
                elif (
                    target is not None
                    and new_target is not None
                    and target.num_uses > 1
                    and new_target.num_uses > 1
                ):
                    actor_cands = eligible_dummies_with_self(
                        actor, base.actor, tr.actor_min_use_fraction
                    )
                    for u in range(target.num_uses - 1):
                        if (u + 1) / float(target.num_uses) < tr.target_min_use_fraction:
                            continue
                        use_fraction = (u + 1) / float(target.num_uses)
                        uses_left = round_half_up_c(use_fraction * new_target.num_uses) - 1
                        uses_left = max(0, min(uses_left, new_target.num_uses - 2))
                        for a_id in actor_cands:
                            _append_rule(
                                msgspec.structs.replace(
                                    base,
                                    actor=a_id,
                                    target=target.use_dummy_ids[u],
                                    new_target=new_target.use_dummy_ids[uses_left],
                                )
                            )
                    for a_id in actor_cands:
                        if a_id != base.actor:
                            _append_rule(msgspec.structs.replace(base, actor=a_id))
                    processed = True

        preserve_pvp_last_use = False
        if not processed:
            if tr.last_use_actor or tr.last_use_target:
                actor_valid = not tr.last_use_actor or (
                    actor is not None and actor.num_uses > 1 and bool(actor.use_dummy_ids)
                )
                target_valid = not tr.last_use_target or (
                    target is not None and target.num_uses > 1 and bool(target.use_dummy_ids)
                )
                if not (actor_valid and target_valid):
                    if (
                        tr.last_use_actor
                        and not tr.last_use_target
                        and tr.target == 0
                        and actor is not None
                        and actor.deadly_distance > 0
                        and not actor.tags.permanent
                    ):
                        preserve_pvp_last_use = True
                    elif (tr.actor, tr.target) in allowed_legacy_last_use:
                        logger.debug(
                            "Ignoring allowlisted legacy last_use transition (%d, %d) "
                            "targeting object with num_uses <= 1",
                            tr.actor,
                            tr.target,
                        )
                    else:
                        logger.warning(
                            "Ignoring last_use transition (%d, %d) "
                            "targeting object with num_uses <= 1",
                            tr.actor,
                            tr.target,
                        )
                elif (
                    tr.last_use_actor
                    and tr.last_use_target
                    and actor is not None
                    and target is not None
                ):
                    # Exempt both last_use sides from min_use_fraction so terminal transitions fire.
                    cur_a = actor.use_dummy_ids[0] if not tr.reverse_use_actor else base.actor
                    cur_t = target.use_dummy_ids[0] if not tr.reverse_use_target else base.target
                    norm_a = non_la_by_key.get(
                        (tr.actor, tr.target, tr.last_use_target)
                    ) or non_la_by_key.get((tr.actor, tr.target, False))
                    norm_t = non_lt_by_key.get(
                        (tr.actor, tr.target, tr.last_use_actor)
                    ) or non_lt_by_key.get((tr.actor, tr.target, False))
                    no_chg_a = resolve_last_use_no_change(
                        actor,
                        cur_a,
                        tr.reverse_use_actor,
                        norm_a.new_actor if norm_a is not None else None,
                        objects,
                    )
                    no_chg_t = resolve_last_use_no_change(
                        target,
                        cur_t,
                        tr.reverse_use_target,
                        norm_t.new_target if norm_t is not None else None,
                        objects,
                    )
                    _append_rule(
                        msgspec.structs.replace(
                            base,
                            actor=cur_a,
                            target=cur_t,
                            actor_min_use_fraction=0.0,
                            target_min_use_fraction=0.0,
                            actor_change_chance=actor_use_chance,
                            target_change_chance=target_use_chance,
                            new_actor_no_change=no_chg_a,
                            new_target_no_change=no_chg_t,
                        )
                    )
                elif tr.last_use_actor and actor is not None:
                    # Exempt last_use actor side from actor_min_use_fraction.
                    cur_a = actor.use_dummy_ids[0] if not tr.reverse_use_actor else base.actor
                    norm_a = non_la_by_key.get((tr.actor, tr.target, False))
                    no_chg_a = resolve_last_use_no_change(
                        actor,
                        cur_a,
                        tr.reverse_use_actor,
                        norm_a.new_actor if norm_a is not None else None,
                        objects,
                    )
                    step_base = msgspec.structs.replace(
                        base,
                        actor=cur_a,
                        actor_min_use_fraction=0.0,
                        actor_change_chance=actor_use_chance,
                        new_actor_no_change=no_chg_a,
                    )
                    target_dec, _, target_steps = build_steps(
                        target,
                        new_target,
                        step_base.target,
                        step_base.new_target,
                        tr.reverse_use_target,
                        tr.no_use_target,
                        tr.target_min_use_fraction,
                        has_last_use=has_lt,
                    )
                    for t_from, t_to, t_no_chg in target_steps:
                        _append_rule(
                            msgspec.structs.replace(
                                step_base,
                                target=t_from,
                                new_target=t_to,
                                target_change_chance=target_use_chance if target_dec else 1.0,
                                new_target_no_change=t_no_chg if target_dec else -1,
                            )
                        )
                elif tr.last_use_target and target is not None:
                    # Exempt last_use target side from target_min_use_fraction.
                    cur_t = target.use_dummy_ids[0] if not tr.reverse_use_target else base.target
                    norm_t = non_lt_by_key.get((tr.actor, tr.target, False))
                    no_chg_t = resolve_last_use_no_change(
                        target,
                        cur_t,
                        tr.reverse_use_target,
                        norm_t.new_target if norm_t is not None else None,
                        objects,
                    )
                    step_base = msgspec.structs.replace(
                        base,
                        target=cur_t,
                        target_min_use_fraction=0.0,
                        target_change_chance=target_use_chance,
                        new_target_no_change=no_chg_t,
                    )
                    actor_dec, _, actor_steps = build_steps(
                        actor,
                        new_actor,
                        step_base.actor,
                        step_base.new_actor,
                        tr.reverse_use_actor,
                        tr.no_use_actor,
                        tr.actor_min_use_fraction,
                        has_last_use=has_la,
                    )
                    for a_from, a_to, a_no_chg in actor_steps:
                        _append_rule(
                            msgspec.structs.replace(
                                step_base,
                                actor=a_from,
                                new_actor=a_to,
                                actor_change_chance=actor_use_chance if actor_dec else 1.0,
                                new_actor_no_change=a_no_chg if actor_dec else -1,
                            )
                        )
            elif tr.reverse_use_actor and new_actor is not None and new_actor.num_uses > 1:
                step_base = msgspec.structs.replace(base, new_actor=new_actor.use_dummy_ids[0])
                _append_rule(step_base)
                if target is not None and target.num_uses > 1:
                    map_new_target = new_target is not None and (
                        target.num_uses == new_target.num_uses
                    )
                    for u in range(target.num_uses - 1):
                        if (u + 1) / float(target.num_uses) >= tr.target_min_use_fraction:
                            nt_id = (
                                new_target.use_dummy_ids[u]
                                if (map_new_target and new_target is not None)
                                else step_base.new_target
                            )
                            _append_rule(
                                msgspec.structs.replace(
                                    step_base,
                                    target=target.use_dummy_ids[u],
                                    new_target=nt_id,
                                )
                            )
            elif tr.reverse_use_target and new_target is not None and new_target.num_uses > 1:
                step_base = msgspec.structs.replace(base, new_target=new_target.use_dummy_ids[0])
                _append_rule(step_base)
                if actor is not None and actor.num_uses > 1:
                    map_new_actor = new_actor is not None and (actor.num_uses == new_actor.num_uses)
                    for u in range(actor.num_uses - 1):
                        if (u + 1) / float(actor.num_uses) >= tr.actor_min_use_fraction:
                            na_id = (
                                new_actor.use_dummy_ids[u]
                                if (map_new_actor and new_actor is not None)
                                else step_base.new_actor
                            )
                            _append_rule(
                                msgspec.structs.replace(
                                    step_base,
                                    actor=actor.use_dummy_ids[u],
                                    new_actor=na_id,
                                )
                            )
            else:
                actor_dummies = eligible_dummies_with_self(
                    actor, tr.actor, tr.actor_min_use_fraction
                )
                target_dummies = eligible_dummies_with_self(
                    target, tr.target, tr.target_min_use_fraction
                )

                if len(actor_dummies) > 1 or len(target_dummies) > 1:
                    if len(actor_dummies) * len(target_dummies) > MAX_EXPANSIONS_PER_RULE:
                        raise ValueError(
                            f"Used-object transition expansion for ({tr.actor}, {tr.target}) "
                            f"exceeds limit {MAX_EXPANSIONS_PER_RULE}"
                        )
                    for ad in actor_dummies:
                        for td in target_dummies:
                            _append_rule(msgspec.structs.replace(base, actor=ad, target=td))

        if not rule_additions and target_use_tag_processed:
            _append_rule(base)

        if (tr.last_use_actor or tr.last_use_target) and not preserve_pvp_last_use:
            to_delete.append(orig_key)
            deleted_keys.add(orig_key)
            last_use_additions.extend(rule_additions)
        else:
            normal_additions.extend(rule_additions)

    return to_delete, normal_additions + last_use_additions
