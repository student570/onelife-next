"""Worn-clothing transition handler (quivers, bow-sheathing, backpack-with-bow, etc.)."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping

import msgspec
from onelife_schema import ServerObjectDef, ServerWorldBundle

from onelife_server.core.containers import (
    compute_effective_speed_mult,
    transform_container_contents,
)
from onelife_server.core.step_helpers import is_single_or_last_use
from onelife_server.core.step_types import (
    AuditEventDelta,
    ClothingChangedDelta,
    HeldChangedDelta,
    PlayerSnapshot,
    StepContext,
    TileSnapshot,
)
from onelife_server.core.transition_engine import (
    TransitionIndex,
    TransitionOutcome,
    evaluate_transition,
)

# Kept in sync with onelife_server.world.entities.CLOTHING_SLOT_ORDER (avoids circular import)
CLOTHING_SLOT_ORDER: tuple[str, ...] = ("h", "t", "b", "s", "s2", "p")
YEW_BOW_JUST_SHOT_ID: int = 493
YEW_BOW_ID: int = 151


def _align_etas(contained_ids: tuple[int, ...], etas: tuple[int, ...]) -> tuple[int, ...]:
    out = list(etas[: len(contained_ids)])
    while len(out) < len(contained_ids):
        out.append(0)
    return tuple(out)


def _ordered_clothing_contained(
    c_map: Mapping[str, int],
    contained_map: Mapping[str, tuple[int, ...]],
    etas_map: Mapping[str, tuple[int, ...]],
) -> tuple[
    tuple[tuple[str, tuple[int, ...]], ...],
    tuple[tuple[str, tuple[int, ...]], ...],
]:
    ordered_ids = tuple(
        (k, contained_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map and contained_map.get(k)
    )
    ordered_etas = tuple(
        (k, etas_map.get(k, ())) for k in CLOTHING_SLOT_ORDER if k in c_map and contained_map.get(k)
    )
    return ordered_ids, ordered_etas


def try_worn_clothing_transition(
    *,
    p: PlayerSnapshot,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    auto_decay_eta_fn: Callable[[int], int],
    local_players: dict[int, PlayerSnapshot],
    held_changes: list[HeldChangedDelta],
    clothing_changes: list[ClothingChangedDelta],
    audit_events: list[AuditEventDelta],
    transition_index: TransitionIndex | None,
    world_bundle: ServerWorldBundle | None,
    sim_rng: random.Random | None,
    preferred_slot_index: int = -1,
    only_preferred_slot: bool = False,
) -> bool:
    """Apply an authored `(held_or_bare, worn_clothing)` transition preserving the clothing slot."""
    if (
        not p.clothing_slots
        or p.held_player_id > 0
        or p.held_contained_ids
        or transition_index is None
        or world_bundle is None
        or sim_rng is None
    ):
        return False
    c_map = dict(p.clothing_slots)
    c_etas = dict(p.clothing_decay_etas_ms)
    cc_map = dict(p.clothing_contained_ids)
    cc_etas_map = dict(p.clothing_contained_etas_ms)
    slots: list[str] = []
    if 0 <= preferred_slot_index < len(CLOTHING_SLOT_ORDER):
        pref = CLOTHING_SLOT_ORDER[preferred_slot_index]
        if pref in c_map:
            slots.append(pref)
    if not only_preferred_slot:
        for k in CLOTHING_SLOT_ORDER:
            if k in c_map and k not in slots:
                slots.append(k)
    actor_cands = (
        (p.held_object_id, YEW_BOW_ID)
        if p.held_object_id == YEW_BOW_JUST_SHOT_ID
        else (p.held_object_id,)
    )
    for slot_key in slots:
        worn_oid = c_map[slot_key]
        worn_obj = world_objects.get(worn_oid)
        if worn_obj is None:
            continue
        outcome = None
        for aid in actor_cands:
            a_obj = world_objects.get(aid) if aid > 0 else None
            cand = evaluate_transition(
                transition_index,
                world_bundle,
                actor_id=aid,
                target_id=worn_oid,
                rng=sim_rng,
                player_age=p.age,
                last_use_actor=is_single_or_last_use(a_obj),
                last_use_target=is_single_or_last_use(worn_obj),
            )
            if cand.matched:
                outcome = cand
                break
        if outcome is None or outcome.new_target <= 0:
            continue
        new_worn_obj = world_objects.get(outcome.new_target)
        if new_worn_obj is None or new_worn_obj.clothing != worn_obj.clothing:
            continue
        old_cc = cc_map.get(slot_key, ())
        old_cc_etas = _align_etas(old_cc, cc_etas_map.get(slot_key, ()))
        kept_cc, kept_cc_etas, ov = transform_container_contents(
            world_objects, worn_oid, outcome.new_target, old_cc, old_cc_etas, now_ms
        )
        if ov:
            continue
        c_map[slot_key] = outcome.new_target
        if outcome.new_target != worn_oid:
            c_etas[slot_key] = auto_decay_eta_fn(outcome.new_target)
        if kept_cc:
            cc_map[slot_key] = kept_cc
            cc_etas_map[slot_key] = kept_cc_etas
        else:
            cc_map.pop(slot_key, None)
            cc_etas_map.pop(slot_key, None)
        ordered_c = tuple((k, c_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map)
        ordered_etas = tuple(
            (k, c_etas[k]) for k in CLOTHING_SLOT_ORDER if k in c_map and c_etas.get(k, 0) > 0
        )
        ordered_cc, ordered_cc_etas = _ordered_clothing_contained(c_map, cc_map, cc_etas_map)
        new_held = outcome.new_actor
        new_held_eta = (
            p.held_decay_eta_ms
            if (new_held == p.held_object_id and new_held > 0 and p.held_decay_eta_ms > 0)
            else (auto_decay_eta_fn(new_held) if new_held > 0 else 0)
        )
        new_mult = compute_effective_speed_mult(
            world_objects, c_map, p.mounted_object_id, held_object_id=new_held
        )
        local_players[p.entity_id] = msgspec.structs.replace(
            p,
            held_object_id=new_held,
            held_contained_ids=(),
            held_contained_etas_ms=(),
            held_decay_eta_ms=new_held_eta,
            held_decay_time_stretch=1.0,
            held_metadata_id=0,
            held_contained_sub_ids=(),
            held_contained_sub_etas_ms=(),
            clothing_slots=ordered_c,
            clothing_decay_etas_ms=ordered_etas,
            clothing_contained_ids=ordered_cc,
            clothing_contained_etas_ms=ordered_cc_etas,
            speed_mult=new_mult,
        )
        held_changes.append(
            HeldChangedDelta(
                p.entity_id,
                new_held,
                new_held_decay_eta_ms=new_held_eta,
                new_held_decay_time_stretch=1.0,
                held_metadata_id=0,
            )
        )
        clothing_changes.append(
            ClothingChangedDelta(
                p.entity_id,
                ordered_c,
                new_mult,
                ordered_etas,
                new_clothing_contained_ids=ordered_cc,
                new_clothing_contained_etas_ms=ordered_cc_etas,
            )
        )
        audit_events.append(
            AuditEventDelta(
                "clothing_use", now_ms, p.entity_id, p.x, p.y, new_held or outcome.new_target
            )
        )
        return True
    return False


def try_self_tile_worn_use(
    *,
    p: PlayerSnapshot,
    msg_x: int,
    msg_y: int,
    cur_obj: int,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    auto_decay_eta_fn: Callable[[int], int],
    local_players: dict[int, PlayerSnapshot],
    held_changes: list[HeldChangedDelta],
    clothing_changes: list[ClothingChangedDelta],
    audit_events: list[AuditEventDelta],
    transition_index: TransitionIndex | None,
    world_bundle: ServerWorldBundle | None,
    sim_rng: random.Random | None,
) -> bool:
    if (msg_x, msg_y) != (p.x, p.y) or cur_obj != 0 or not p.clothing_slots:
        return False
    return try_worn_clothing_transition(
        p=p,
        world_objects=world_objects,
        now_ms=now_ms,
        auto_decay_eta_fn=auto_decay_eta_fn,
        local_players=local_players,
        held_changes=held_changes,
        clothing_changes=clothing_changes,
        audit_events=audit_events,
        transition_index=transition_index,
        world_bundle=world_bundle,
        sim_rng=sim_rng,
    )


def evaluate_use_for_actor(
    ctx: StepContext,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    p: PlayerSnapshot,
    actor_id: int,
    actor_obj: ServerObjectDef | None,
    cur_obj: int,
    target_obj: ServerObjectDef | None,
    tile: TileSnapshot,
) -> tuple[TransitionOutcome, bool]:
    """Evaluate `use` transition for a specific actor (held or mounted) against tile/floor."""
    if cur_obj == 0 and tile.floor_id > 0:
        floor_obj = ctx.world_objects.get(tile.floor_id)
        outcome = evaluate_transition(
            transition_index,
            world_bundle,
            actor_id=actor_id,
            target_id=tile.floor_id,
            rng=ctx.sim_rng,
            player_age=p.age,
            last_use_actor=is_single_or_last_use(actor_obj),
            last_use_target=is_single_or_last_use(floor_obj),
            var_serial_counters=ctx.var_serial_counters,
        )
        if outcome.matched:
            return outcome, True
        outcome = evaluate_transition(
            transition_index,
            world_bundle,
            actor_id=actor_id,
            target_id=0,
            rng=ctx.sim_rng,
            player_age=p.age,
            last_use_actor=False,
            last_use_target=False,
            var_serial_counters=ctx.var_serial_counters,
        )
        return outcome, False
    outcome = evaluate_transition(
        transition_index,
        world_bundle,
        actor_id=actor_id,
        target_id=cur_obj,
        rng=ctx.sim_rng,
        player_age=p.age,
        last_use_actor=False if cur_obj == 0 else is_single_or_last_use(actor_obj),
        last_use_target=False if cur_obj == 0 else is_single_or_last_use(target_obj),
        var_serial_counters=ctx.var_serial_counters,
    )
    if not outcome.matched and actor_id == YEW_BOW_JUST_SHOT_ID and cur_obj > 0:
        outcome = evaluate_transition(
            transition_index,
            world_bundle,
            actor_id=YEW_BOW_ID,
            target_id=cur_obj,
            rng=ctx.sim_rng,
            player_age=p.age,
            last_use_actor=is_single_or_last_use(ctx.world_objects.get(YEW_BOW_ID)),
            last_use_target=is_single_or_last_use(target_obj),
            var_serial_counters=ctx.var_serial_counters,
        )
    return outcome, False
