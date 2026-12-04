"""Transition semantic expander replicating transitionBank.cpp lines 388-1674."""

from __future__ import annotations

from collections import defaultdict

import msgspec
from onelife_schema.assets import CategoryDef, ObjectDef, TransitionRule

from onelife_asset_compiler.expanders.used_transition_expander import (
    expand_used_object_transitions,
)

TransKey = tuple[int, int, bool, bool]


class TransitionBank:
    """Indexed transition table matching transitionBank.cpp getTrans/addTrans semantics."""

    def __init__(self, initial_rules: list[TransitionRule]) -> None:
        self._records: list[TransitionRule] = []
        self._by_key: dict[TransKey, int] = {}
        self._uses_map: dict[int, list[int]] = defaultdict(list)

        for rule in initial_rules:
            self.upsert(rule)

    @property
    def rules(self) -> tuple[TransitionRule, ...]:
        return tuple(r for r in self._records if r.source_kind != "__deleted__")

    def get_trans(
        self,
        actor: int,
        target: int,
        last_use_actor: bool = False,
        last_use_target: bool = False,
    ) -> TransitionRule | None:
        idx = self._by_key.get((actor, target, last_use_actor, last_use_target))
        return self._records[idx] if idx is not None else None

    def upsert(self, rule: TransitionRule) -> None:
        key: TransKey = (rule.actor, rule.target, rule.last_use_actor, rule.last_use_target)
        existing_idx = self._by_key.get(key)
        if existing_idx is not None:
            self._records[existing_idx] = rule
            return
        idx = len(self._records)
        self._records.append(rule)
        self._by_key[key] = idx
        if rule.actor > 0:
            self._uses_map[rule.actor].append(idx)
        if rule.target >= 0 and rule.target != rule.actor:
            self._uses_map[rule.target].append(idx)

    def delete_key(self, key: TransKey) -> None:
        idx = self._by_key.pop(key, None)
        if idx is None:
            return
        rule = self._records[idx]
        if rule.actor > 0 and idx in self._uses_map.get(rule.actor, []):
            self._uses_map[rule.actor].remove(idx)
        if (
            rule.target >= 0
            and rule.target != rule.actor
            and idx in self._uses_map.get(rule.target, [])
        ):
            self._uses_map[rule.target].remove(idx)
        # Keep index alignment; filter on rebuild
        self._records[idx] = msgspec.structs.replace(rule, source_kind="__deleted__")

    def compact(self) -> list[TransitionRule]:
        return [r for r in self._records if r.source_kind != "__deleted__"]

    def get_uses_indices(self, obj_id: int) -> list[int]:
        return list(self._uses_map.get(obj_id, []))

    def get_record(self, idx: int) -> TransitionRule:
        return self._records[idx]

    def replace_record(self, idx: int, rule: TransitionRule) -> None:
        old = self._records[idx]
        old_key: TransKey = (old.actor, old.target, old.last_use_actor, old.last_use_target)
        new_key: TransKey = (rule.actor, rule.target, rule.last_use_actor, rule.last_use_target)
        if old_key != new_key:
            raise ValueError(f"replace_record cannot change key from {old_key} to {new_key}")
        self._records[idx] = rule


def _expand_categories(
    bank: TransitionBank,
    objects: dict[int, ObjectDef],
    categories: dict[int, CategoryDef],
    reverse_cat_map: dict[int, list[int]],
) -> None:
    """Replicate transitionBank.cpp lines 388-586 without iteration-order cross-talk."""
    initial_uses: dict[int, list[TransitionRule]] = {}
    for parent_id, cat in categories.items():
        if cat.is_pattern or cat.is_probability_set:
            continue
        initial_uses[parent_id] = [
            tr
            for idx in bank.get_uses_indices(parent_id)
            if (tr := bank.get_record(idx)).source_kind != "__deleted__"
        ]

    for o_id in sorted(objects):
        for parent_id in reverse_cat_map.get(o_id, []):
            parent_rules = initial_uses.get(parent_id)
            if not parent_rules:
                continue
            for tr in parent_rules:
                if tr.actor == parent_id:
                    if (
                        bank.get_trans(o_id, tr.target, tr.last_use_actor, tr.last_use_target)
                        is None
                    ):
                        new_actor = o_id if tr.new_actor == parent_id else tr.new_actor
                        new_target = (
                            o_id
                            if (tr.new_target == parent_id and tr.target != parent_id)
                            else tr.new_target
                        )
                        bank.upsert(
                            msgspec.structs.replace(
                                tr,
                                actor=o_id,
                                new_actor=new_actor,
                                new_target=new_target,
                                comment="",
                                source_kind="category",
                            )
                        )
                if tr.target == parent_id:
                    if (
                        bank.get_trans(tr.actor, o_id, tr.last_use_actor, tr.last_use_target)
                        is None
                    ):
                        new_target = o_id if tr.new_target == parent_id else tr.new_target
                        new_actor = (
                            o_id
                            if (tr.new_actor == parent_id and tr.actor != parent_id)
                            else tr.new_actor
                        )
                        bank.upsert(
                            msgspec.structs.replace(
                                tr,
                                target=o_id,
                                new_actor=new_actor,
                                new_target=new_target,
                                comment="",
                                source_kind="category",
                            )
                        )
                if tr.actor == parent_id and tr.target == parent_id:
                    if bank.get_trans(o_id, o_id, tr.last_use_actor, tr.last_use_target) is None:
                        new_actor = o_id if tr.new_actor == parent_id else tr.new_actor
                        new_target = o_id if tr.new_target == parent_id else tr.new_target
                        bank.upsert(
                            msgspec.structs.replace(
                                tr,
                                actor=o_id,
                                target=o_id,
                                new_actor=new_actor,
                                new_target=new_target,
                                comment="",
                                source_kind="category",
                            )
                        )

    # Pass 2: expand (member_A, cat_T) category-expanded rules across cat_T members
    # to produce the full Cartesian product for dual-normal-category transitions.
    pass2_target_uses: dict[int, list[TransitionRule]] = {}
    for parent_id, cat in categories.items():
        if cat.is_pattern or cat.is_probability_set:
            continue
        pass2_target_uses[parent_id] = [
            tr
            for idx in bank.get_uses_indices(parent_id)
            if (tr := bank.get_record(idx)).source_kind == "category"
            and tr.target == parent_id
            and tr.actor != parent_id
        ]

    for o_id in sorted(objects):
        for parent_id in reverse_cat_map.get(o_id, []):
            target_rules = pass2_target_uses.get(parent_id)
            if not target_rules:
                continue
            for tr in target_rules:
                if bank.get_trans(tr.actor, o_id, tr.last_use_actor, tr.last_use_target) is None:
                    new_target = o_id if tr.new_target == parent_id else tr.new_target
                    new_actor = o_id if tr.new_actor == parent_id else tr.new_actor
                    bank.upsert(
                        msgspec.structs.replace(
                            tr,
                            target=o_id,
                            new_actor=new_actor,
                            new_target=new_target,
                            comment="",
                            source_kind="category",
                        )
                    )


def _expand_patterns(
    bank: TransitionBank,
    categories: dict[int, CategoryDef],
) -> None:
    """Replicate transitionBank.cpp lines 595-708."""
    snapshot = bank.compact()
    for tr in snapshot:
        trans_ids = [tr.actor, tr.target, tr.new_actor, tr.new_target]
        trans_cats: list[CategoryDef | None] = [None, None, None, None]
        pattern_size = -1
        num_patterns = 0
        for n in range(4):
            tid = trans_ids[n]
            if tid > 0:
                cat = categories.get(tid)
                if cat is not None and cat.is_pattern:
                    if pattern_size != -1 and len(cat.object_ids) != pattern_size:
                        cat = None
                    elif pattern_size == -1:
                        pattern_size = len(cat.object_ids)
                    if cat is not None:
                        trans_cats[n] = cat
                        num_patterns += 1

        if num_patterns > 0 and (trans_cats[0] is not None or trans_cats[1] is not None):
            for p in range(pattern_size):
                new_ids = list(trans_ids)
                for n in range(4):
                    cat_n = trans_cats[n]
                    if cat_n is not None:
                        new_ids[n] = cat_n.object_ids[p]
                if (
                    bank.get_trans(new_ids[0], new_ids[1], tr.last_use_actor, tr.last_use_target)
                    is None
                ):
                    bank.upsert(
                        msgspec.structs.replace(
                            tr,
                            actor=new_ids[0],
                            target=new_ids[1],
                            new_actor=new_ids[2],
                            new_target=new_ids[3],
                            comment="",
                            source_kind="pattern",
                        )
                    )


def _expand_generic_use(bank: TransitionBank, objects: dict[int, ObjectDef]) -> None:
    """Replicate transitionBank.cpp lines 716-856 (2 passes)."""
    for _ in range(2):
        to_add: list[TransitionRule] = []
        for o_id in sorted(objects):
            obj = objects[o_id]
            if obj.food_value != 0:
                continue
            for generic in (
                bank.get_trans(o_id, -1, False, False),
                bank.get_trans(o_id, -1, True, False),
            ):
                if generic is None or generic.new_target != 0:
                    continue
                for idx in bank.get_uses_indices(o_id):
                    tr = bank.get_record(idx)
                    if tr.source_kind == "__deleted__" or tr.target == -1:
                        continue
                    new_actor_obj = objects.get(tr.new_actor) if tr.new_actor > 0 else None
                    same_uses_actor_variant = (
                        generic.last_use_actor
                        and not tr.reverse_use_actor
                        and obj.num_uses > 1
                        and new_actor_obj is not None
                        and new_actor_obj.num_uses == obj.num_uses
                    )
                    if (
                        tr.actor == o_id
                        and (tr.new_actor == o_id or same_uses_actor_variant)
                        and not tr.last_use_actor
                        and not tr.no_use_actor
                    ):
                        if generic.last_use_actor:
                            last_use_allowed = (
                                tr.reverse_use_actor
                                or obj.num_uses <= 1
                                or (1.0 / float(obj.num_uses) >= tr.actor_min_use_fraction)
                            )
                            if (
                                last_use_allowed
                                and bank.get_trans(tr.actor, tr.target, True, tr.last_use_target)
                                is None
                            ):
                                to_add.append(
                                    msgspec.structs.replace(
                                        tr,
                                        last_use_actor=True,
                                        new_actor=generic.new_actor,
                                        comment="",
                                        source_kind="generic_use",
                                    )
                                )
                        else:
                            tr = msgspec.structs.replace(tr, new_actor=generic.new_actor)
                            bank.replace_record(idx, tr)
                    if (
                        tr.target == o_id
                        and tr.new_target == o_id
                        and not tr.last_use_target
                        and not tr.no_use_target
                    ):
                        if generic.last_use_actor:
                            last_use_allowed = (
                                tr.reverse_use_target
                                or obj.num_uses <= 1
                                or (1.0 / float(obj.num_uses) >= tr.target_min_use_fraction)
                            )
                            if (
                                last_use_allowed
                                and bank.get_trans(tr.actor, tr.target, tr.last_use_actor, True)
                                is None
                            ):
                                to_add.append(
                                    msgspec.structs.replace(
                                        tr,
                                        last_use_target=True,
                                        new_target=generic.new_actor,
                                        comment="",
                                        source_kind="generic_use",
                                    )
                                )
                        else:
                            tr = msgspec.structs.replace(tr, new_target=generic.new_actor)
                            bank.replace_record(idx, tr)
        for item in to_add:
            if (
                bank.get_trans(item.actor, item.target, item.last_use_actor, item.last_use_target)
                is None
            ):
                bank.upsert(item)


def _expand_variables(bank: TransitionBank, objects: dict[int, ObjectDef]) -> None:
    """Replicate transitionBank.cpp lines 1502-1664."""
    to_add: list[TransitionRule] = []
    for tr in bank.compact():
        actor = objects.get(tr.actor) if tr.actor > 0 else None
        target = objects.get(tr.target) if tr.target > 0 else None
        new_actor = objects.get(tr.new_actor) if tr.new_actor > 0 else None
        new_target = objects.get(tr.new_target) if tr.new_target > 0 else None

        lead: ObjectDef | None = None
        follow: ObjectDef | None = None
        if actor is not None and actor.variable_dummy_ids:
            lead = actor
        elif target is not None and target.variable_dummy_ids:
            lead = target
        if new_target is not None and new_target.variable_dummy_ids:
            follow = new_target
        elif new_actor is not None and new_actor.variable_dummy_ids:
            follow = new_actor

        if lead is not None and (
            follow is None
            or lead.id != follow.id
            or lead.tags.use_var_serial_numbers
            or lead.tags.var_is_numeral
        ):
            num = len(lead.variable_dummy_ids)
            for k in range(num):
                to_add.append(
                    msgspec.structs.replace(
                        tr,
                        actor=(
                            actor.variable_dummy_ids[k]
                            if (actor is not None and len(actor.variable_dummy_ids) == num)
                            else tr.actor
                        ),
                        target=(
                            target.variable_dummy_ids[k]
                            if (target is not None and len(target.variable_dummy_ids) == num)
                            else tr.target
                        ),
                        new_actor=(
                            new_actor.variable_dummy_ids[k]
                            if (new_actor is not None and len(new_actor.variable_dummy_ids) == num)
                            else tr.new_actor
                        ),
                        new_target=(
                            new_target.variable_dummy_ids[k]
                            if (
                                new_target is not None and len(new_target.variable_dummy_ids) == num
                            )
                            else tr.new_target
                        ),
                        comment="",
                        source_kind="variable",
                    )
                )
        elif lead is None and follow is not None:
            to_add.append(
                msgspec.structs.replace(
                    tr,
                    actor=(
                        actor.variable_dummy_ids[0]
                        if (actor is not None and actor.variable_dummy_ids)
                        else tr.actor
                    ),
                    target=(
                        target.variable_dummy_ids[0]
                        if (target is not None and target.variable_dummy_ids)
                        else tr.target
                    ),
                    new_actor=(
                        new_actor.variable_dummy_ids[0]
                        if (new_actor is not None and new_actor.variable_dummy_ids)
                        else tr.new_actor
                    ),
                    new_target=(
                        new_target.variable_dummy_ids[0]
                        if (new_target is not None and new_target.variable_dummy_ids)
                        else tr.new_target
                    ),
                    comment="",
                    source_kind="variable",
                )
            )
        elif lead is not None and follow is not None and lead.id == follow.id:
            num = len(lead.variable_dummy_ids)
            for k in range(num - 1):
                to_add.append(
                    msgspec.structs.replace(
                        tr,
                        actor=(
                            actor.variable_dummy_ids[k]
                            if (actor is not None and len(actor.variable_dummy_ids) == num)
                            else tr.actor
                        ),
                        target=(
                            target.variable_dummy_ids[k]
                            if (target is not None and len(target.variable_dummy_ids) == num)
                            else tr.target
                        ),
                        new_actor=(
                            new_actor.variable_dummy_ids[k + 1]
                            if (new_actor is not None and len(new_actor.variable_dummy_ids) == num)
                            else tr.new_actor
                        ),
                        new_target=(
                            new_target.variable_dummy_ids[k + 1]
                            if (
                                new_target is not None and len(new_target.variable_dummy_ids) == num
                            )
                            else tr.new_target
                        ),
                        comment="",
                        source_kind="variable",
                    )
                )

    for item in to_add:
        existing = bank.get_trans(
            item.actor, item.target, item.last_use_actor, item.last_use_target
        )
        if existing is not None and existing.source_kind == "authored":
            continue
        bank.upsert(item)


def expand_transitions(
    authored: list[TransitionRule],
    objects: dict[int, ObjectDef],
    categories: dict[int, CategoryDef],
    reverse_cat_map: dict[int, list[int]],
    allowed_legacy_last_use: frozenset[tuple[int, int]] = frozenset(),
) -> TransitionBank:
    """Run full 5-stage transitionBank.cpp expansion pipeline."""
    bank = TransitionBank(authored)
    _expand_categories(bank, objects, categories, reverse_cat_map)
    _expand_patterns(bank, categories)
    _expand_generic_use(bank, objects)

    to_delete, to_add = expand_used_object_transitions(
        bank.compact(), objects, allowed_legacy_last_use=allowed_legacy_last_use
    )
    for key in to_delete:
        bank.delete_key(key)
    for item in to_add:
        bank.upsert(item)

    _expand_variables(bank, objects)
    return TransitionBank(bank.compact())
