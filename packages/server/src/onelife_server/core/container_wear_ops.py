"""Wear, unwear, put_worn, and take_worn container action handlers."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping

import msgspec
from onelife_schema import ServerObjectDef, ServerWorldBundle, TileAction

from onelife_server.core import containers as _ct
from onelife_server.core.container_worn_transitions import try_worn_clothing_transition
from onelife_server.core.containers import (
    can_put_in_container,
    compute_effective_speed_mult,
    resolve_wear_slot,
    stretch_eta_on_put,
    unstretch_eta_on_remove,
)
from onelife_server.core.step_types import (
    AuditEventDelta,
    ClothingChangedDelta,
    HeldChangedDelta,
    PlayerSnapshot,
)
from onelife_server.core.transition_engine import TransitionIndex, can_pickup_ground_object
from onelife_server.world.entities import CLOTHING_SLOT_ORDER


def align_etas(contained_ids: tuple[int, ...], etas: tuple[int, ...]) -> list[int]:
    out = list(etas[: len(contained_ids)])
    while len(out) < len(contained_ids):
        out.append(0)
    return out


def align_subs(
    contained_ids: tuple[int, ...], subs: tuple[tuple[int, ...], ...]
) -> list[tuple[int, ...]]:
    out = list(subs[: len(contained_ids)])
    while len(out) < len(contained_ids):
        out.append(())
    return out


def ordered_clothing_contained(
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


def try_put_worn(
    *,
    msg: TileAction,
    p: PlayerSnapshot,
    i_obj: ServerObjectDef,
    has_sub: bool,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    auto_decay_eta_fn: Callable[[int], int],
    local_players: dict[int, PlayerSnapshot],
    held_changes: list[HeldChangedDelta],
    clothing_changes: list[ClothingChangedDelta],
    audit_events: list[AuditEventDelta],
    transition_index: TransitionIndex | None = None,
    world_bundle: ServerWorldBundle | None = None,
    sim_rng: random.Random | None = None,
) -> bool:
    if not p.clothing_slots or p.held_contained_ids:
        return False
    c_map = dict(p.clothing_slots)
    cc_map = dict(p.clothing_contained_ids)
    cc_etas_map = dict(p.clothing_contained_etas_ms)

    def _try_put_slots(candidates: list[str]) -> bool:
        for slot_key in candidates:
            worn_oid = c_map[slot_key]
            worn_obj = world_objects.get(worn_oid)
            if worn_obj is None:
                continue
            cur_slot_ids = cc_map.get(slot_key, ())
            if not can_put_in_container(
                worn_obj,
                i_obj,
                cur_slot_ids,
                container_id=worn_oid,
                item_id=p.held_object_id,
                has_sub_contained=has_sub,
            ):
                continue
            raw_eta = (
                p.held_decay_eta_ms
                if p.held_decay_eta_ms > 0
                else auto_decay_eta_fn(p.held_object_id)
            )
            stretched_eta = stretch_eta_on_put(raw_eta, now_ms, worn_obj.slot_time_stretch)
            cur_slot_etas = align_etas(cur_slot_ids, cc_etas_map.get(slot_key, ()))
            wk = ("worn", p.entity_id, slot_key)
            _ct.append_contained_metadata_id(
                wk, worn_oid, cur_slot_ids, p.held_object_id, p.held_metadata_id
            )
            cc_map[slot_key] = (*cur_slot_ids, p.held_object_id)
            cc_etas_map[slot_key] = (*cur_slot_etas, stretched_eta)
            ordered_cc, ordered_cc_etas = ordered_clothing_contained(c_map, cc_map, cc_etas_map)
            new_mult = compute_effective_speed_mult(
                world_objects, c_map, p.mounted_object_id, held_object_id=0
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=0,
                held_contained_ids=(),
                held_contained_etas_ms=(),
                held_decay_eta_ms=0,
                held_decay_time_stretch=1.0,
                held_metadata_id=0,
                held_contained_sub_ids=(),
                held_contained_sub_etas_ms=(),
                clothing_contained_ids=ordered_cc,
                clothing_contained_etas_ms=ordered_cc_etas,
                speed_mult=new_mult,
            )
            held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
            clothing_changes.append(
                ClothingChangedDelta(
                    p.entity_id,
                    p.clothing_slots,
                    new_mult,
                    p.clothing_decay_etas_ms,
                    new_clothing_contained_ids=ordered_cc,
                    new_clothing_contained_etas_ms=ordered_cc_etas,
                )
            )
            audit_events.append(
                AuditEventDelta("clothing_put", now_ms, p.entity_id, p.x, p.y, p.held_object_id)
            )
            return True
        return False

    def _try_trans(only_pref: bool) -> bool:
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
            preferred_slot_index=msg.slot_index,
            only_preferred_slot=only_pref,
        )

    pref: str | None = None
    if 0 <= msg.slot_index < len(CLOTHING_SLOT_ORDER):
        pref = CLOTHING_SLOT_ORDER[msg.slot_index]
        if (pref in c_map and _try_put_slots([pref])) or _try_trans(True):
            return True
    rest = [k for k in CLOTHING_SLOT_ORDER if k in c_map and k != pref]
    return _try_put_slots(rest) or _try_trans(False)


def try_take_worn(
    *,
    msg: TileAction,
    p: PlayerSnapshot,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    auto_decay_eta_fn: Callable[[int], int],
    local_players: dict[int, PlayerSnapshot],
    held_changes: list[HeldChangedDelta],
    clothing_changes: list[ClothingChangedDelta],
    audit_events: list[AuditEventDelta],
    transition_index: TransitionIndex | None = None,
    world_bundle: ServerWorldBundle | None = None,
    sim_rng: random.Random | None = None,
) -> bool:
    if not p.clothing_contained_ids:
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
            preferred_slot_index=msg.slot_index,
        )
    c_map = dict(p.clothing_slots)
    cc_map = dict(p.clothing_contained_ids)
    cc_etas_map = dict(p.clothing_contained_etas_ms)

    def _try_take_slots(candidates: list[str]) -> bool:
        for slot_key in candidates:
            worn_oid = c_map.get(slot_key, 0)
            worn_obj = world_objects.get(worn_oid)
            if worn_obj is None or worn_obj.slots_locked:
                continue
            cur_slot_ids = cc_map[slot_key]
            taken_id = cur_slot_ids[-1]
            if not can_pickup_ground_object(taken_id, p.age, world_objects):
                continue
            aligned_etas = align_etas(cur_slot_ids, cc_etas_map.get(slot_key, ()))
            unstretched_eta = unstretch_eta_on_remove(
                aligned_etas[-1], now_ms, worn_obj.slot_time_stretch
            )
            if unstretched_eta <= 0:
                unstretched_eta = auto_decay_eta_fn(taken_id)
            wk = ("worn", p.entity_id, slot_key)
            t_meta = _ct.pop_contained_metadata_id(
                wk, worn_oid, cur_slot_ids, len(cur_slot_ids) - 1
            )
            rem_ids = cur_slot_ids[:-1]
            rem_etas = tuple(aligned_etas[:-1])
            if rem_ids:
                cc_map[slot_key] = rem_ids
                cc_etas_map[slot_key] = rem_etas
            else:
                cc_map.pop(slot_key, None)
                cc_etas_map.pop(slot_key, None)
            ordered_cc, ordered_cc_etas = ordered_clothing_contained(c_map, cc_map, cc_etas_map)
            new_mult = compute_effective_speed_mult(
                world_objects, c_map, p.mounted_object_id, held_object_id=taken_id
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=taken_id,
                held_contained_ids=(),
                held_contained_etas_ms=(),
                held_decay_eta_ms=unstretched_eta,
                held_decay_time_stretch=1.0,
                held_metadata_id=t_meta,
                held_contained_sub_ids=(),
                held_contained_sub_etas_ms=(),
                clothing_contained_ids=ordered_cc,
                clothing_contained_etas_ms=ordered_cc_etas,
                speed_mult=new_mult,
            )
            held_changes.append(
                HeldChangedDelta(
                    p.entity_id,
                    taken_id,
                    new_held_decay_eta_ms=unstretched_eta,
                    new_held_decay_time_stretch=1.0,
                    held_metadata_id=t_meta,
                )
            )
            clothing_changes.append(
                ClothingChangedDelta(
                    p.entity_id,
                    p.clothing_slots,
                    new_mult,
                    p.clothing_decay_etas_ms,
                    new_clothing_contained_ids=ordered_cc,
                    new_clothing_contained_etas_ms=ordered_cc_etas,
                )
            )
            audit_events.append(
                AuditEventDelta("clothing_take", now_ms, p.entity_id, p.x, p.y, taken_id)
            )
            return True
        return False

    def _try_trans(only_pref: bool) -> bool:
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
            preferred_slot_index=msg.slot_index,
            only_preferred_slot=only_pref,
        )

    pref: str | None = None
    if 0 <= msg.slot_index < len(CLOTHING_SLOT_ORDER):
        pref = CLOTHING_SLOT_ORDER[msg.slot_index]
        if (cc_map.get(pref) and _try_take_slots([pref])) or _try_trans(True):
            return True
    rest = [k for k in CLOTHING_SLOT_ORDER if cc_map.get(k) and k != pref]
    return _try_take_slots(rest) or _try_trans(False)


def handle_wear(
    *,
    msg: TileAction,
    p: PlayerSnapshot,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    auto_decay_eta_fn: Callable[[int], int],
    local_players: dict[int, PlayerSnapshot],
    held_changes: list[HeldChangedDelta],
    clothing_changes: list[ClothingChangedDelta],
    audit_events: list[AuditEventDelta],
    system_hints: list[tuple[int, str]] | None = None,
) -> bool:
    item_obj = world_objects.get(p.held_object_id)
    if item_obj is None:
        return False
    c_map = dict(p.clothing_slots)
    eta_map = dict(p.clothing_decay_etas_ms)
    cc_map = dict(p.clothing_contained_ids)
    cc_etas_map = dict(p.clothing_contained_etas_ms)
    pref_slot: str | None = None
    if 0 <= msg.slot_index < len(CLOTHING_SLOT_ORDER):
        cand_slot = CLOTHING_SLOT_ORDER[msg.slot_index]
        if cand_slot in ("s", "s2"):
            pref_slot = cand_slot
    slot_key = resolve_wear_slot(item_obj, c_map, preferred_slot=pref_slot)
    if slot_key is None:
        return False
    if any(p.held_contained_sub_ids):
        if system_hints is not None:
            system_hints.append((p.entity_id, "待穿戴容器内含有二级嵌套物品，请先取出后再穿戴"))
        return False
    prev_worn = c_map.get(slot_key, 0)
    prev_worn_eta = eta_map.get(slot_key, 0) if prev_worn > 0 else 0
    prev_worn_contained = cc_map.pop(slot_key, ()) if prev_worn > 0 else ()
    prev_worn_contained_etas = cc_etas_map.pop(slot_key, ()) if prev_worn > 0 else ()
    if prev_worn > 0 and prev_worn_eta <= 0:
        prev_worn_eta = auto_decay_eta_fn(prev_worn)
    new_worn_eta = (
        p.held_decay_eta_ms if p.held_decay_eta_ms > 0 else auto_decay_eta_fn(p.held_object_id)
    )
    c_map[slot_key] = p.held_object_id
    if new_worn_eta > 0:
        eta_map[slot_key] = new_worn_eta
    else:
        eta_map.pop(slot_key, None)
    hk, wk = ("held", p.entity_id, 0), ("worn", p.entity_id, slot_key)
    _ct.swap_contained_metadata_ids(
        hk, p.held_object_id, p.held_contained_ids, wk, prev_worn, prev_worn_contained
    )
    if p.held_contained_ids:
        cc_map[slot_key] = p.held_contained_ids
        cc_etas_map[slot_key] = tuple(align_etas(p.held_contained_ids, p.held_contained_etas_ms))
    ordered = tuple((k, c_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map)
    ordered_etas = tuple(
        (k, eta_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map and eta_map.get(k, 0) > 0
    )
    ordered_cc, ordered_cc_etas = ordered_clothing_contained(c_map, cc_map, cc_etas_map)
    new_mult = compute_effective_speed_mult(
        world_objects, c_map, p.mounted_object_id, held_object_id=prev_worn
    )
    local_players[p.entity_id] = msgspec.structs.replace(
        p,
        held_object_id=prev_worn,
        held_contained_ids=prev_worn_contained,
        held_contained_etas_ms=prev_worn_contained_etas,
        held_decay_eta_ms=prev_worn_eta,
        held_decay_time_stretch=1.0,
        held_metadata_id=0,
        held_contained_sub_ids=(),
        held_contained_sub_etas_ms=(),
        clothing_slots=ordered,
        clothing_decay_etas_ms=ordered_etas,
        clothing_contained_ids=ordered_cc,
        clothing_contained_etas_ms=ordered_cc_etas,
        speed_mult=new_mult,
    )
    held_changes.append(
        HeldChangedDelta(
            p.entity_id,
            prev_worn,
            new_held_contained_ids=prev_worn_contained,
            new_held_contained_etas_ms=prev_worn_contained_etas,
            new_held_decay_eta_ms=prev_worn_eta,
            new_held_decay_time_stretch=1.0,
            held_metadata_id=0,
        )
    )
    clothing_changes.append(
        ClothingChangedDelta(
            p.entity_id,
            ordered,
            new_mult,
            ordered_etas,
            new_clothing_contained_ids=ordered_cc,
            new_clothing_contained_etas_ms=ordered_cc_etas,
        )
    )
    audit_events.append(AuditEventDelta("player_wear", now_ms, p.entity_id, p.x, p.y, item_obj.id))
    return True


def handle_unwear(
    *,
    msg: TileAction,
    p: PlayerSnapshot,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    auto_decay_eta_fn: Callable[[int], int],
    local_players: dict[int, PlayerSnapshot],
    held_changes: list[HeldChangedDelta],
    clothing_changes: list[ClothingChangedDelta],
    audit_events: list[AuditEventDelta],
) -> bool:
    c_map = dict(p.clothing_slots)
    if not c_map:
        return False
    eta_map = dict(p.clothing_decay_etas_ms)
    cc_map = dict(p.clothing_contained_ids)
    cc_etas_map = dict(p.clothing_contained_etas_ms)
    slot_key = (
        CLOTHING_SLOT_ORDER[msg.slot_index]
        if 0 <= msg.slot_index < len(CLOTHING_SLOT_ORDER)
        else next((k for k in CLOTHING_SLOT_ORDER if k in c_map), "")
    )
    if slot_key not in c_map:
        return False
    removed_oid = c_map.pop(slot_key)
    removed_eta = eta_map.pop(slot_key, 0)
    removed_contained = cc_map.pop(slot_key, ())
    removed_contained_etas = cc_etas_map.pop(slot_key, ())
    wk, hk = ("worn", p.entity_id, slot_key), ("held", p.entity_id, 0)
    _ct.move_contained_metadata_ids(wk, removed_oid, hk, removed_oid, removed_contained)
    if removed_eta <= 0:
        removed_eta = auto_decay_eta_fn(removed_oid)
    ordered = tuple((k, c_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map)
    ordered_etas = tuple(
        (k, eta_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map and eta_map.get(k, 0) > 0
    )
    ordered_cc, ordered_cc_etas = ordered_clothing_contained(c_map, cc_map, cc_etas_map)
    new_mult = compute_effective_speed_mult(
        world_objects, c_map, p.mounted_object_id, held_object_id=removed_oid
    )
    local_players[p.entity_id] = msgspec.structs.replace(
        p,
        held_object_id=removed_oid,
        held_contained_ids=removed_contained,
        held_contained_etas_ms=removed_contained_etas,
        held_decay_eta_ms=removed_eta,
        held_decay_time_stretch=1.0,
        held_metadata_id=0,
        held_contained_sub_ids=(),
        held_contained_sub_etas_ms=(),
        clothing_slots=ordered,
        clothing_decay_etas_ms=ordered_etas,
        clothing_contained_ids=ordered_cc,
        clothing_contained_etas_ms=ordered_cc_etas,
        speed_mult=new_mult,
    )
    held_changes.append(
        HeldChangedDelta(
            p.entity_id,
            removed_oid,
            new_held_contained_ids=removed_contained,
            new_held_contained_etas_ms=removed_contained_etas,
            new_held_decay_eta_ms=removed_eta,
            new_held_decay_time_stretch=1.0,
            held_metadata_id=0,
        )
    )
    clothing_changes.append(
        ClothingChangedDelta(
            p.entity_id,
            ordered,
            new_mult,
            ordered_etas,
            new_clothing_contained_ids=ordered_cc,
            new_clothing_contained_etas_ms=ordered_cc_etas,
        )
    )
    audit_events.append(
        AuditEventDelta("player_unwear", now_ms, p.entity_id, p.x, p.y, removed_oid)
    )
    return True
