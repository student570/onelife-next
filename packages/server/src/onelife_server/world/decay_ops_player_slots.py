"""Contained-slot decay sequence advancement for held, worn, and mounted containers."""

from __future__ import annotations

import random

from onelife_schema import ServerWorldBundle

from onelife_server.core.containers import unstretch_eta_on_remove
from onelife_server.core.transition_engine import (
    TransitionIndex,
    lookup_auto_decay,
    resolve_prob_set,
)
from onelife_server.world.decay_ops_drop import (
    filter_restretch_sub_slots,
    normalize_sub_tuples,
)
from onelife_server.world.timing_wheel import compute_decay_duration_ms


def decay_slot_sequence(
    *,
    container_oid: int,
    contained_ids: tuple[int, ...],
    contained_etas_ms: tuple[int, ...],
    contained_sub_ids: tuple[tuple[int, ...], ...] = (),
    contained_sub_etas_ms: tuple[tuple[int, ...], ...] = (),
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    now_ms: int,
    rng: random.Random,
    spilled_out: list[tuple[int, int]] | None = None,
    spilled_with_subs: list[tuple[int, int, tuple[int, ...], tuple[int, ...]]] | None = None,
) -> tuple[
    bool,
    tuple[int, ...],
    tuple[int, ...],
    tuple[tuple[int, ...], ...],
    tuple[tuple[int, ...], ...],
]:
    """Advance due decay timers for level-1/2 items in a held, worn, or mounted container."""
    if not contained_ids:
        return False, contained_ids, contained_etas_ms, (), ()
    c_obj = world_bundle.objects.get(container_oid)
    stretch = c_obj.slot_time_stretch if c_obj is not None else 1.0

    def _emit_spill(
        oid: int,
        eta: int,
        c_ids: tuple[int, ...] = (),
        c_etas: tuple[int, ...] = (),
    ) -> None:
        if spilled_with_subs is not None:
            spilled_with_subs.append((oid, eta, c_ids, c_etas))
        if spilled_out is not None:
            spilled_out.append((oid, eta))
            for s_oid, s_eta in zip(c_ids, c_etas, strict=False):
                if s_oid > 0:
                    spilled_out.append((s_oid, s_eta))

    ids = list(contained_ids)
    etas = list(contained_etas_ms[: len(ids)])
    while len(etas) < len(ids):
        etas.append(0)
    sub_ids: list[tuple[int, ...]] = list(contained_sub_ids[: len(ids)])
    while len(sub_ids) < len(ids):
        sub_ids.append(())
    sub_etas: list[tuple[int, ...]] = list(contained_sub_etas_ms[: len(ids)])
    while len(sub_etas) < len(ids):
        sub_etas.append(())
    changed = False
    i = 0
    while i < len(ids):
        cid = ids[i]
        ceta = etas[i]
        if cid > 0 and 0 < ceta <= now_ms:
            rule = lookup_auto_decay(transition_index, cid)
            if rule is not None:
                changed = True
                new_oid = rule.new_target
                if rule.target_change_chance < 1.0 and (
                    rule.target_change_chance <= 0.0 or rng.random() >= rule.target_change_chance
                ):
                    new_oid = rule.new_target_no_change if rule.new_target_no_change >= 0 else cid
                new_oid = resolve_prob_set(new_oid, world_bundle.categories, rng)
                old_slot_obj = world_bundle.objects.get(cid)
                old_slot_stretch = (
                    old_slot_obj.slot_time_stretch if old_slot_obj is not None else 1.0
                )
                if new_oid <= 0:
                    if (spilled_out is not None or spilled_with_subs is not None) and sub_ids[i]:
                        for s_idx, s_oid in enumerate(sub_ids[i]):
                            if s_oid > 0:
                                s_eta = sub_etas[i][s_idx] if s_idx < len(sub_etas[i]) else 0
                                _emit_spill(
                                    s_oid,
                                    unstretch_eta_on_remove(
                                        s_eta, now_ms, stretch * old_slot_stretch
                                    ),
                                )
                    ids.pop(i)
                    etas.pop(i)
                    sub_ids.pop(i)
                    sub_etas.pop(i)
                    continue
                next_eta = 0
                next_rule = lookup_auto_decay(transition_index, new_oid)
                if next_rule is not None:
                    dur = compute_decay_duration_ms(
                        next_rule, epoch_seconds=epoch_seconds, time_stretch=stretch
                    )
                    if dur > 0:
                        next_eta = now_ms + dur
                if new_oid != cid:
                    new_slot_obj = world_bundle.objects.get(new_oid)
                    fits_container = (
                        c_obj is None
                        or new_slot_obj is None
                        or (
                            new_slot_obj.containable
                            and not new_slot_obj.permanent
                            and new_slot_obj.contain_size <= c_obj.slot_size
                        )
                    )
                    if not fits_container:
                        if spilled_out is not None or spilled_with_subs is not None:
                            spill_eta = 0
                            if next_rule is not None:
                                raw_dur = compute_decay_duration_ms(
                                    next_rule, epoch_seconds=epoch_seconds
                                )
                                if raw_dur > 0:
                                    spill_eta = now_ms + raw_dur
                            if (
                                sub_ids[i]
                                and new_slot_obj is not None
                                and new_slot_obj.num_slots > 0
                            ):
                                kept_c_ids, kept_c_etas, extra_sp = filter_restretch_sub_slots(
                                    world_bundle.objects,
                                    new_slot_obj,
                                    sub_ids[i],
                                    sub_etas[i],
                                    old_slot_stretch,
                                    now_ms,
                                    outer_stretch=stretch,
                                    new_outer_stretch=1.0,
                                )
                                _emit_spill(new_oid, spill_eta, kept_c_ids, kept_c_etas)
                                for o, e in extra_sp:
                                    _emit_spill(o, e)
                            else:
                                _emit_spill(new_oid, spill_eta)
                                for s_idx, s_oid in enumerate(sub_ids[i]):
                                    if s_oid > 0:
                                        s_eta = (
                                            sub_etas[i][s_idx] if s_idx < len(sub_etas[i]) else 0
                                        )
                                        _emit_spill(
                                            s_oid,
                                            unstretch_eta_on_remove(
                                                s_eta, now_ms, stretch * old_slot_stretch
                                            ),
                                        )
                        ids.pop(i)
                        etas.pop(i)
                        sub_ids.pop(i)
                        sub_etas.pop(i)
                        continue
                ids[i] = new_oid
                etas[i] = next_eta
                if new_oid != cid:
                    new_slot_obj = world_bundle.objects.get(new_oid)
                    if new_slot_obj is not None and sub_ids[i]:
                        kept_s_ids, kept_s_etas, spilled_s = filter_restretch_sub_slots(
                            world_bundle.objects,
                            new_slot_obj,
                            sub_ids[i],
                            sub_etas[i],
                            old_slot_stretch,
                            now_ms,
                            outer_stretch=stretch,
                        )
                        sub_ids[i] = kept_s_ids
                        sub_etas[i] = kept_s_etas
                        if (spilled_out is not None or spilled_with_subs is not None) and spilled_s:
                            for o, e in spilled_s:
                                _emit_spill(o, e)
            else:
                etas[i] = 0
                changed = True
        # Advance level-2 nested sub-container items inside slot `i`
        if sub_ids[i]:
            inner_cont_obj = world_bundle.objects.get(ids[i])
            inner_stretch = inner_cont_obj.slot_time_stretch if inner_cont_obj is not None else 1.0
            combined_stretch = stretch * inner_stretch
            s_id_list = list(sub_ids[i])
            s_eta_list = list(sub_etas[i][: len(s_id_list)])
            while len(s_eta_list) < len(s_id_list):
                s_eta_list.append(0)
            j = 0
            while j < len(s_id_list):
                sid = s_id_list[j]
                seta = s_eta_list[j]
                if sid > 0 and 0 < seta <= now_ms:
                    s_rule = lookup_auto_decay(transition_index, sid)
                    if s_rule is not None:
                        changed = True
                        new_sid = s_rule.new_target
                        if s_rule.target_change_chance < 1.0 and (
                            s_rule.target_change_chance <= 0.0
                            or rng.random() >= s_rule.target_change_chance
                        ):
                            new_sid = (
                                s_rule.new_target_no_change
                                if s_rule.new_target_no_change >= 0
                                else sid
                            )
                        new_sid = resolve_prob_set(new_sid, world_bundle.categories, rng)
                        if new_sid <= 0:
                            s_id_list.pop(j)
                            s_eta_list.pop(j)
                            continue
                        next_s_rule = lookup_auto_decay(transition_index, new_sid)
                        if new_sid != sid:
                            new_sub_obj = world_bundle.objects.get(new_sid)
                            fits_inner = (
                                inner_cont_obj is None
                                or new_sub_obj is None
                                or (
                                    new_sub_obj.containable
                                    and not new_sub_obj.permanent
                                    and new_sub_obj.contain_size <= inner_cont_obj.slot_size
                                )
                            )
                            if not fits_inner:
                                if spilled_out is not None or spilled_with_subs is not None:
                                    spill_s_eta = 0
                                    if next_s_rule is not None:
                                        raw_s_dur = compute_decay_duration_ms(
                                            next_s_rule, epoch_seconds=epoch_seconds
                                        )
                                        if raw_s_dur > 0:
                                            spill_s_eta = now_ms + raw_s_dur
                                    _emit_spill(new_sid, spill_s_eta)
                                s_id_list.pop(j)
                                s_eta_list.pop(j)
                                continue
                        next_s_eta = 0
                        if next_s_rule is not None:
                            s_dur = compute_decay_duration_ms(
                                next_s_rule,
                                epoch_seconds=epoch_seconds,
                                time_stretch=combined_stretch,
                            )
                            if s_dur > 0:
                                next_s_eta = now_ms + s_dur
                        s_id_list[j] = new_sid
                        s_eta_list[j] = next_s_eta
                    else:
                        s_eta_list[j] = 0
                        changed = True
                j += 1
            sub_ids[i] = tuple(s_id_list)
            sub_etas[i] = tuple(s_eta_list)
        i += 1
    norm_sub_ids, norm_sub_etas = normalize_sub_tuples(sub_ids, sub_etas)
    return changed, tuple(ids), tuple(etas), norm_sub_ids, norm_sub_etas
