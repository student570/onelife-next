"""Pure action handlers for put, take, put_worn, take_worn, wear, unwear, mount, and dismount."""

from __future__ import annotations

from collections.abc import Callable, Mapping

import msgspec
from onelife_schema import ServerObjectDef, TileAction

from onelife_server.core.containers import (
    can_mount_object,
    can_put_in_container,
    compute_effective_speed_mult,
    resolve_wear_slot,
    stretch_eta_on_put,
    unstretch_eta_on_remove,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    ClothingChangedDelta,
    HeldChangedDelta,
    MountChangedDelta,
    PlayerSnapshot,
    PropertyAccessGuard,
    TileChangedDelta,
    TileSnapshot,
    would_trap_player,
)
from onelife_server.core.transition_engine import (
    DEFAULT_ACTION_AGE,
    can_pickup_age,
    can_pickup_ground_object,
)
from onelife_server.world.entities import CLOTHING_SLOT_ORDER


def _aligned_etas(contained_ids: tuple[int, ...], etas: tuple[int, ...]) -> list[int]:
    out = list(etas[: len(contained_ids)])
    while len(out) < len(contained_ids):
        out.append(0)
    return out


def _aligned_subs(
    contained_ids: tuple[int, ...], subs: tuple[tuple[int, ...], ...]
) -> list[tuple[int, ...]]:
    out = list(subs[: len(contained_ids)])
    while len(out) < len(contained_ids):
        out.append(())
    return out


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


def _try_put_mounted(
    *,
    p: PlayerSnapshot,
    i_obj: ServerObjectDef,
    has_sub: bool,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    auto_decay_eta_fn: Callable[[int], int],
    local_players: dict[int, PlayerSnapshot],
    held_changes: list[HeldChangedDelta],
    mount_changes: list[MountChangedDelta],
    audit_events: list[AuditEventDelta],
) -> bool:
    if p.mounted_object_id <= 0:
        return False
    mount_obj = world_objects.get(p.mounted_object_id)
    if mount_obj is None or mount_obj.num_slots <= 0 or mount_obj.slots_locked:
        return False
    if not can_put_in_container(
        mount_obj,
        i_obj,
        p.mounted_contained_ids,
        container_id=p.mounted_object_id,
        item_id=p.held_object_id,
        has_sub_contained=has_sub,
    ):
        return False
    raw_eta = (
        p.held_decay_eta_ms if p.held_decay_eta_ms > 0 else auto_decay_eta_fn(p.held_object_id)
    )
    stretched_eta = stretch_eta_on_put(raw_eta, now_ms, mount_obj.slot_time_stretch)
    new_m_ids = (*p.mounted_contained_ids, p.held_object_id)
    new_m_etas = (
        *_aligned_etas(p.mounted_contained_ids, p.mounted_contained_etas_ms),
        stretched_eta,
    )
    m_sub_ids_list = _aligned_subs(p.mounted_contained_ids, p.mounted_contained_sub_ids)
    m_sub_etas_list = _aligned_subs(p.mounted_contained_ids, p.mounted_contained_sub_etas_ms)
    m_sub_ids_list.append(p.held_contained_ids)
    m_sub_etas_list.append(p.held_contained_etas_ms)
    new_m_sub_ids = tuple(m_sub_ids_list) if any(m_sub_ids_list) else ()
    new_m_sub_etas = tuple(m_sub_etas_list) if any(m_sub_ids_list) else ()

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
        mounted_contained_ids=new_m_ids,
        mounted_contained_etas_ms=new_m_etas,
        mounted_contained_sub_ids=new_m_sub_ids,
        mounted_contained_sub_etas_ms=new_m_sub_etas,
    )
    held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
    mount_changes.append(
        MountChangedDelta(
            p.entity_id,
            p.mounted_object_id,
            p.speed_mult,
            new_mounted_contained_ids=new_m_ids,
            new_mounted_contained_etas_ms=new_m_etas,
            new_mounted_decay_eta_ms=p.mounted_decay_eta_ms,
            new_mounted_metadata_id=p.mounted_metadata_id,
            new_mounted_decay_time_stretch=p.mounted_decay_time_stretch,
            mounted_contained_sub_ids=new_m_sub_ids,
            mounted_contained_sub_etas_ms=new_m_sub_etas,
        )
    )
    audit_events.append(
        AuditEventDelta("mount_container_put", now_ms, p.entity_id, p.x, p.y, p.held_object_id)
    )
    return True


def _try_take_mounted(
    *,
    msg: TileAction,
    p: PlayerSnapshot,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    auto_decay_eta_fn: Callable[[int], int],
    local_players: dict[int, PlayerSnapshot],
    held_changes: list[HeldChangedDelta],
    mount_changes: list[MountChangedDelta],
    audit_events: list[AuditEventDelta],
) -> bool:
    if p.mounted_object_id <= 0 or not p.mounted_contained_ids:
        return False
    mount_obj = world_objects.get(p.mounted_object_id)
    if mount_obj is None or mount_obj.num_slots <= 0 or mount_obj.slots_locked:
        return False
    idx = (
        msg.slot_index
        if 0 <= msg.slot_index < len(p.mounted_contained_ids)
        else len(p.mounted_contained_ids) - 1
    )
    taken_id = p.mounted_contained_ids[idx]
    if not can_pickup_ground_object(taken_id, p.age, world_objects):
        return False
    aligned_etas = _aligned_etas(p.mounted_contained_ids, p.mounted_contained_etas_ms)
    aligned_sub_ids = _aligned_subs(p.mounted_contained_ids, p.mounted_contained_sub_ids)
    aligned_sub_etas = _aligned_subs(p.mounted_contained_ids, p.mounted_contained_sub_etas_ms)
    unstretched_eta = unstretch_eta_on_remove(
        aligned_etas[idx], now_ms, mount_obj.slot_time_stretch
    )
    if unstretched_eta <= 0:
        unstretched_eta = auto_decay_eta_fn(taken_id)
    taken_sub_ids = aligned_sub_ids[idx]
    taken_sub_etas = aligned_sub_etas[idx]
    new_m_ids = p.mounted_contained_ids[:idx] + p.mounted_contained_ids[idx + 1 :]
    new_m_etas = tuple(aligned_etas[:idx] + aligned_etas[idx + 1 :])
    rem_sub_ids = aligned_sub_ids[:idx] + aligned_sub_ids[idx + 1 :]
    rem_sub_etas = aligned_sub_etas[:idx] + aligned_sub_etas[idx + 1 :]
    new_m_sub_ids = tuple(rem_sub_ids) if any(rem_sub_ids) else ()
    new_m_sub_etas = tuple(rem_sub_etas) if any(rem_sub_ids) else ()

    local_players[p.entity_id] = msgspec.structs.replace(
        p,
        held_object_id=taken_id,
        held_contained_ids=taken_sub_ids,
        held_contained_etas_ms=taken_sub_etas,
        held_decay_eta_ms=unstretched_eta,
        held_decay_time_stretch=1.0,
        held_metadata_id=0,
        held_contained_sub_ids=(),
        held_contained_sub_etas_ms=(),
        mounted_contained_ids=new_m_ids,
        mounted_contained_etas_ms=new_m_etas,
        mounted_contained_sub_ids=new_m_sub_ids,
        mounted_contained_sub_etas_ms=new_m_sub_etas,
    )
    held_changes.append(
        HeldChangedDelta(
            p.entity_id,
            taken_id,
            new_held_contained_ids=taken_sub_ids,
            new_held_contained_etas_ms=taken_sub_etas,
            new_held_decay_eta_ms=unstretched_eta,
            new_held_decay_time_stretch=1.0,
            held_metadata_id=0,
        )
    )
    mount_changes.append(
        MountChangedDelta(
            p.entity_id,
            p.mounted_object_id,
            p.speed_mult,
            new_mounted_contained_ids=new_m_ids,
            new_mounted_contained_etas_ms=new_m_etas,
            new_mounted_decay_eta_ms=p.mounted_decay_eta_ms,
            new_mounted_metadata_id=p.mounted_metadata_id,
            new_mounted_decay_time_stretch=p.mounted_decay_time_stretch,
            mounted_contained_sub_ids=new_m_sub_ids,
            mounted_contained_sub_etas_ms=new_m_sub_etas,
        )
    )
    audit_events.append(
        AuditEventDelta("mount_container_take", now_ms, p.entity_id, p.x, p.y, taken_id)
    )
    return True


def _try_put_worn(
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
) -> bool:
    if not p.clothing_slots or p.held_contained_ids:
        return False
    c_map = dict(p.clothing_slots)
    cc_map = dict(p.clothing_contained_ids)
    cc_etas_map = dict(p.clothing_contained_etas_ms)
    slot_candidates: list[str] = []
    if 0 <= msg.slot_index < len(CLOTHING_SLOT_ORDER):
        pref = CLOTHING_SLOT_ORDER[msg.slot_index]
        if pref in c_map:
            slot_candidates.append(pref)
    for k in CLOTHING_SLOT_ORDER:
        if k in c_map and k not in slot_candidates:
            slot_candidates.append(k)
    for slot_key in slot_candidates:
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
            p.held_decay_eta_ms if p.held_decay_eta_ms > 0 else auto_decay_eta_fn(p.held_object_id)
        )
        stretched_eta = stretch_eta_on_put(raw_eta, now_ms, worn_obj.slot_time_stretch)
        cur_slot_etas = _aligned_etas(cur_slot_ids, cc_etas_map.get(slot_key, ()))
        cc_map[slot_key] = (*cur_slot_ids, p.held_object_id)
        cc_etas_map[slot_key] = (*cur_slot_etas, stretched_eta)
        ordered_cc, ordered_cc_etas = _ordered_clothing_contained(c_map, cc_map, cc_etas_map)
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
        )
        held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
        clothing_changes.append(
            ClothingChangedDelta(
                p.entity_id,
                p.clothing_slots,
                p.speed_mult,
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


def _try_take_worn(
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
    if not p.clothing_contained_ids:
        return False
    c_map = dict(p.clothing_slots)
    cc_map = dict(p.clothing_contained_ids)
    cc_etas_map = dict(p.clothing_contained_etas_ms)
    slot_candidates: list[str] = []
    if 0 <= msg.slot_index < len(CLOTHING_SLOT_ORDER):
        pref = CLOTHING_SLOT_ORDER[msg.slot_index]
        if cc_map.get(pref):
            slot_candidates.append(pref)
    for k in CLOTHING_SLOT_ORDER:
        if cc_map.get(k) and k not in slot_candidates:
            slot_candidates.append(k)
    for slot_key in slot_candidates:
        worn_oid = c_map.get(slot_key, 0)
        worn_obj = world_objects.get(worn_oid)
        if worn_obj is None or worn_obj.slots_locked:
            continue
        cur_slot_ids = cc_map[slot_key]
        taken_id = cur_slot_ids[-1]
        if not can_pickup_ground_object(taken_id, p.age, world_objects):
            continue
        aligned_etas = _aligned_etas(cur_slot_ids, cc_etas_map.get(slot_key, ()))
        unstretched_eta = unstretch_eta_on_remove(
            aligned_etas[-1], now_ms, worn_obj.slot_time_stretch
        )
        if unstretched_eta <= 0:
            unstretched_eta = auto_decay_eta_fn(taken_id)
        rem_ids = cur_slot_ids[:-1]
        rem_etas = tuple(aligned_etas[:-1])
        if rem_ids:
            cc_map[slot_key] = rem_ids
            cc_etas_map[slot_key] = rem_etas
        else:
            cc_map.pop(slot_key, None)
            cc_etas_map.pop(slot_key, None)
        ordered_cc, ordered_cc_etas = _ordered_clothing_contained(c_map, cc_map, cc_etas_map)
        local_players[p.entity_id] = msgspec.structs.replace(
            p,
            held_object_id=taken_id,
            held_contained_ids=(),
            held_contained_etas_ms=(),
            held_decay_eta_ms=unstretched_eta,
            held_decay_time_stretch=1.0,
            held_metadata_id=0,
            held_contained_sub_ids=(),
            held_contained_sub_etas_ms=(),
            clothing_contained_ids=ordered_cc,
            clothing_contained_etas_ms=ordered_cc_etas,
        )
        held_changes.append(
            HeldChangedDelta(
                p.entity_id,
                taken_id,
                new_held_decay_eta_ms=unstretched_eta,
                new_held_decay_time_stretch=1.0,
                held_metadata_id=0,
            )
        )
        clothing_changes.append(
            ClothingChangedDelta(
                p.entity_id,
                p.clothing_slots,
                p.speed_mult,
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


def apply_container_wear_mount_action(
    *,
    msg: TileAction,
    p: PlayerSnapshot,
    coord: tuple[int, int],
    tile: TileSnapshot,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    auto_decay_eta_fn: Callable[[int], int],
    local_players: dict[int, PlayerSnapshot],
    local_tiles: dict[tuple[int, int], TileSnapshot],
    tile_changes: list[TileChangedDelta],
    held_changes: list[HeldChangedDelta],
    clothing_changes: list[ClothingChangedDelta],
    mount_changes: list[MountChangedDelta],
    audit_events: list[AuditEventDelta],
    property_guard: PropertyAccessGuard | None = None,
    system_hints: list[tuple[int, str]] | None = None,
) -> bool:
    """Handle `put`/`take`/`put_worn`/`take_worn`/`wear`/`unwear`/`mount`/`dismount`."""
    cur_obj = tile.object_id

    if (
        msg.action == "put_worn"
        and p.held_object_id > 0
        and p.held_player_id == 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
        i_obj = world_objects.get(p.held_object_id)
        if i_obj is None:
            return False
        has_sub = any(bool(sub) for sub in p.held_contained_sub_ids)
        return _try_put_worn(
            msg=msg,
            p=p,
            i_obj=i_obj,
            has_sub=has_sub,
            world_objects=world_objects,
            now_ms=now_ms,
            auto_decay_eta_fn=auto_decay_eta_fn,
            local_players=local_players,
            held_changes=held_changes,
            clothing_changes=clothing_changes,
            audit_events=audit_events,
        )

    if (
        msg.action == "take_worn"
        and p.held_object_id == 0
        and p.held_player_id == 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
        return _try_take_worn(
            msg=msg,
            p=p,
            world_objects=world_objects,
            now_ms=now_ms,
            auto_decay_eta_fn=auto_decay_eta_fn,
            local_players=local_players,
            held_changes=held_changes,
            clothing_changes=clothing_changes,
            audit_events=audit_events,
        )

    if (
        msg.action == "put"
        and p.held_object_id > 0
        and p.held_player_id == 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
        i_obj = world_objects.get(p.held_object_id)
        if i_obj is None:
            return False
        has_sub = any(bool(sub) for sub in p.held_contained_sub_ids)

        # 1. Try ground tile container first (supports nesting non-empty baskets into larger carts)
        if cur_obj > 0:
            if property_guard is not None:
                deny_hint = property_guard.check_tile_action(
                    p.entity_id, "put", msg.x, msg.y, local_tiles
                )
                if deny_hint is not None:
                    if system_hints is not None:
                        system_hints.append((p.entity_id, deny_hint))
                    return False
            c_obj = world_objects.get(cur_obj)
            if c_obj is not None and can_put_in_container(
                c_obj,
                i_obj,
                tile.contained_ids,
                container_id=cur_obj,
                item_id=p.held_object_id,
                has_sub_contained=has_sub,
            ):
                raw_eta = (
                    p.held_decay_eta_ms
                    if p.held_decay_eta_ms > 0
                    else auto_decay_eta_fn(p.held_object_id)
                )
                stretched_eta = stretch_eta_on_put(raw_eta, now_ms, c_obj.slot_time_stretch)
                new_c_ids = (*tile.contained_ids, p.held_object_id)
                new_c_etas = (
                    *_aligned_etas(tile.contained_ids, tile.contained_decay_etas_ms),
                    stretched_eta,
                )
                sub_ids_list = _aligned_subs(tile.contained_ids, tile.contained_sub_ids)
                sub_etas_list = _aligned_subs(tile.contained_ids, tile.contained_sub_etas_ms)
                sub_ids_list.append(p.held_contained_ids)
                sub_etas_list.append(p.held_contained_etas_ms)
                new_sub_ids = tuple(sub_ids_list) if any(sub_ids_list) else ()
                new_sub_etas = tuple(sub_etas_list) if any(sub_ids_list) else ()

                local_tiles[coord] = TileSnapshot(
                    cur_obj,
                    new_c_ids,
                    new_c_etas,
                    decay_eta_ms=tile.decay_eta_ms,
                    metadata_id=tile.metadata_id,
                    decay_time_stretch=tile.decay_time_stretch,
                    floor_id=tile.floor_id,
                    contained_sub_ids=new_sub_ids,
                    contained_sub_etas_ms=new_sub_etas,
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
                )
                tile_changes.append(
                    TileChangedDelta(
                        msg.x,
                        msg.y,
                        cur_obj,
                        decay_eta_ms=tile.decay_eta_ms,
                        decay_time_stretch=tile.decay_time_stretch,
                        contained_ids=new_c_ids,
                        contained_decay_etas_ms=new_c_etas,
                        metadata_id=tile.metadata_id,
                        floor_id=tile.floor_id,
                        contained_sub_ids=new_sub_ids,
                        contained_sub_etas_ms=new_sub_etas,
                    )
                )
                held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
                audit_events.append(
                    AuditEventDelta(
                        "container_put", now_ms, p.entity_id, msg.x, msg.y, p.held_object_id
                    )
                )
                return True

            # 2. Load a pickupable ground item into the player's held container
            if i_obj.num_slots > 0 and can_pickup_ground_object(cur_obj, p.age, world_objects):
                g_obj = c_obj
                tile_has_sub = any(bool(sub) for sub in tile.contained_sub_ids)
                if g_obj is not None and can_put_in_container(
                    i_obj,
                    g_obj,
                    p.held_contained_ids,
                    container_id=p.held_object_id,
                    item_id=cur_obj,
                    has_sub_contained=tile_has_sub,
                ):
                    raw_eta = (
                        tile.decay_eta_ms if tile.decay_eta_ms > 0 else auto_decay_eta_fn(cur_obj)
                    )
                    stretched_eta = stretch_eta_on_put(raw_eta, now_ms, i_obj.slot_time_stretch)
                    new_h_ids = (*p.held_contained_ids, cur_obj)
                    new_h_etas = (
                        *_aligned_etas(p.held_contained_ids, p.held_contained_etas_ms),
                        stretched_eta,
                    )
                    h_sub_ids_list = _aligned_subs(p.held_contained_ids, p.held_contained_sub_ids)
                    h_sub_etas_list = _aligned_subs(
                        p.held_contained_ids, p.held_contained_sub_etas_ms
                    )
                    h_sub_ids_list.append(tile.contained_ids)
                    h_sub_etas_list.append(tile.contained_decay_etas_ms)
                    new_h_sub_ids = tuple(h_sub_ids_list) if any(h_sub_ids_list) else ()
                    new_h_sub_etas = tuple(h_sub_etas_list) if any(h_sub_ids_list) else ()

                    local_tiles[coord] = TileSnapshot(object_id=0, floor_id=tile.floor_id)
                    local_players[p.entity_id] = msgspec.structs.replace(
                        p,
                        held_contained_ids=new_h_ids,
                        held_contained_etas_ms=new_h_etas,
                        held_contained_sub_ids=new_h_sub_ids,
                        held_contained_sub_etas_ms=new_h_sub_etas,
                    )
                    tile_changes.append(
                        TileChangedDelta(
                            msg.x,
                            msg.y,
                            0,
                            decay_eta_ms=0,
                            metadata_id=0,
                            floor_id=tile.floor_id,
                        )
                    )
                    held_changes.append(
                        HeldChangedDelta(
                            p.entity_id,
                            p.held_object_id,
                            new_held_contained_ids=new_h_ids,
                            new_held_contained_etas_ms=new_h_etas,
                            new_held_decay_eta_ms=p.held_decay_eta_ms,
                            new_held_decay_time_stretch=p.held_decay_time_stretch,
                            held_metadata_id=p.held_metadata_id,
                            new_held_contained_sub_ids=new_h_sub_ids,
                            new_held_contained_sub_etas_ms=new_h_sub_etas,
                        )
                    )
                    audit_events.append(
                        AuditEventDelta(
                            "held_container_put", now_ms, p.entity_id, msg.x, msg.y, cur_obj
                        )
                    )
                    return True

        # 3. Direct put into mounted vehicle container or worn clothing container on self tile
        if (msg.x, msg.y) == (p.x, p.y):
            if _try_put_mounted(
                p=p,
                i_obj=i_obj,
                has_sub=has_sub,
                world_objects=world_objects,
                now_ms=now_ms,
                auto_decay_eta_fn=auto_decay_eta_fn,
                local_players=local_players,
                held_changes=held_changes,
                mount_changes=mount_changes,
                audit_events=audit_events,
            ):
                return True
            return _try_put_worn(
                msg=msg,
                p=p,
                i_obj=i_obj,
                has_sub=has_sub,
                world_objects=world_objects,
                now_ms=now_ms,
                auto_decay_eta_fn=auto_decay_eta_fn,
                local_players=local_players,
                held_changes=held_changes,
                clothing_changes=clothing_changes,
                audit_events=audit_events,
            )
        return False

    if msg.action == "take" and p.held_player_id == 0 and p.age >= DEFAULT_ACTION_AGE:
        # 1. Take an item out of the player's held non-empty container onto an empty ground tile
        if p.held_object_id > 0 and p.held_contained_ids:
            if property_guard is not None:
                deny_hint = property_guard.check_tile_action(
                    p.entity_id, "take", msg.x, msg.y, local_tiles
                )
                if deny_hint is not None:
                    if system_hints is not None:
                        system_hints.append((p.entity_id, deny_hint))
                    return False
            held_obj = world_objects.get(p.held_object_id)
            if held_obj is None or held_obj.slots_locked:
                return False
            if cur_obj != 0 or is_tile_blocked(msg.x, msg.y, local_tiles, world_objects):
                return False
            idx = (
                msg.slot_index
                if 0 <= msg.slot_index < len(p.held_contained_ids)
                else len(p.held_contained_ids) - 1
            )
            taken_id = p.held_contained_ids[idx]
            taken_obj = world_objects.get(taken_id)
            if (taken_obj is not None and taken_obj.floor) or would_trap_player(
                msg.x, msg.y, taken_obj, local_players
            ):
                return False
            aligned_etas = _aligned_etas(p.held_contained_ids, p.held_contained_etas_ms)
            aligned_sub_ids = _aligned_subs(p.held_contained_ids, p.held_contained_sub_ids)
            aligned_sub_etas = _aligned_subs(p.held_contained_ids, p.held_contained_sub_etas_ms)
            unstretched_eta = unstretch_eta_on_remove(
                aligned_etas[idx], now_ms, held_obj.slot_time_stretch
            )
            if unstretched_eta <= 0:
                unstretched_eta = auto_decay_eta_fn(taken_id)
            taken_sub_ids = aligned_sub_ids[idx]
            taken_sub_etas = aligned_sub_etas[idx]
            new_h_ids = p.held_contained_ids[:idx] + p.held_contained_ids[idx + 1 :]
            new_h_etas = tuple(aligned_etas[:idx] + aligned_etas[idx + 1 :])
            rem_sub_ids = aligned_sub_ids[:idx] + aligned_sub_ids[idx + 1 :]
            rem_sub_etas = aligned_sub_etas[:idx] + aligned_sub_etas[idx + 1 :]
            new_h_sub_ids = tuple(rem_sub_ids) if any(rem_sub_ids) else ()
            new_h_sub_etas = tuple(rem_sub_etas) if any(rem_sub_ids) else ()

            local_tiles[coord] = TileSnapshot(
                object_id=taken_id,
                contained_ids=taken_sub_ids,
                contained_decay_etas_ms=taken_sub_etas,
                decay_eta_ms=unstretched_eta,
                metadata_id=0,
                decay_time_stretch=1.0,
                floor_id=tile.floor_id,
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_contained_ids=new_h_ids,
                held_contained_etas_ms=new_h_etas,
                held_contained_sub_ids=new_h_sub_ids,
                held_contained_sub_etas_ms=new_h_sub_etas,
            )
            tile_changes.append(
                TileChangedDelta(
                    msg.x,
                    msg.y,
                    taken_id,
                    decay_eta_ms=unstretched_eta,
                    decay_time_stretch=1.0,
                    contained_ids=taken_sub_ids,
                    contained_decay_etas_ms=taken_sub_etas,
                    metadata_id=0,
                    floor_id=tile.floor_id,
                )
            )
            held_changes.append(
                HeldChangedDelta(
                    p.entity_id,
                    p.held_object_id,
                    new_held_contained_ids=new_h_ids,
                    new_held_contained_etas_ms=new_h_etas,
                    new_held_decay_eta_ms=p.held_decay_eta_ms,
                    new_held_decay_time_stretch=p.held_decay_time_stretch,
                    held_metadata_id=p.held_metadata_id,
                    new_held_contained_sub_ids=new_h_sub_ids,
                    new_held_contained_sub_etas_ms=new_h_sub_etas,
                )
            )
            audit_events.append(
                AuditEventDelta("held_container_take", now_ms, p.entity_id, msg.x, msg.y, taken_id)
            )
            return True

        if p.held_object_id != 0:
            return False

        # 2. Ground container take (restores nested container sub-contents if any)
        if cur_obj > 0 and tile.contained_ids:
            if property_guard is not None:
                deny_hint = property_guard.check_tile_action(
                    p.entity_id, "take", msg.x, msg.y, local_tiles
                )
                if deny_hint is not None:
                    if system_hints is not None:
                        system_hints.append((p.entity_id, deny_hint))
                    return False
            c_obj = world_objects.get(cur_obj)
            if c_obj is None or c_obj.slots_locked:
                return False
            idx = (
                msg.slot_index
                if 0 <= msg.slot_index < len(tile.contained_ids)
                else len(tile.contained_ids) - 1
            )
            taken_id = tile.contained_ids[idx]
            if not can_pickup_ground_object(taken_id, p.age, world_objects):
                return False
            aligned_etas = _aligned_etas(tile.contained_ids, tile.contained_decay_etas_ms)
            aligned_sub_ids = _aligned_subs(tile.contained_ids, tile.contained_sub_ids)
            aligned_sub_etas = _aligned_subs(tile.contained_ids, tile.contained_sub_etas_ms)
            unstretched_eta = unstretch_eta_on_remove(
                aligned_etas[idx], now_ms, c_obj.slot_time_stretch
            )
            if unstretched_eta <= 0:
                unstretched_eta = auto_decay_eta_fn(taken_id)
            taken_sub_ids = aligned_sub_ids[idx]
            taken_sub_etas = aligned_sub_etas[idx]
            new_c_ids = tile.contained_ids[:idx] + tile.contained_ids[idx + 1 :]
            new_c_etas = tuple(aligned_etas[:idx] + aligned_etas[idx + 1 :])
            rem_sub_ids = aligned_sub_ids[:idx] + aligned_sub_ids[idx + 1 :]
            rem_sub_etas = aligned_sub_etas[:idx] + aligned_sub_etas[idx + 1 :]
            new_sub_ids = tuple(rem_sub_ids) if any(rem_sub_ids) else ()
            new_sub_etas = tuple(rem_sub_etas) if any(rem_sub_ids) else ()

            local_tiles[coord] = TileSnapshot(
                cur_obj,
                new_c_ids,
                new_c_etas,
                decay_eta_ms=tile.decay_eta_ms,
                metadata_id=tile.metadata_id,
                decay_time_stretch=tile.decay_time_stretch,
                floor_id=tile.floor_id,
                contained_sub_ids=new_sub_ids,
                contained_sub_etas_ms=new_sub_etas,
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=taken_id,
                held_contained_ids=taken_sub_ids,
                held_contained_etas_ms=taken_sub_etas,
                held_decay_eta_ms=unstretched_eta,
                held_decay_time_stretch=1.0,
                held_metadata_id=0,
                held_contained_sub_ids=(),
                held_contained_sub_etas_ms=(),
            )
            tile_changes.append(
                TileChangedDelta(
                    msg.x,
                    msg.y,
                    cur_obj,
                    decay_eta_ms=tile.decay_eta_ms,
                    decay_time_stretch=tile.decay_time_stretch,
                    contained_ids=new_c_ids,
                    contained_decay_etas_ms=new_c_etas,
                    metadata_id=tile.metadata_id,
                    floor_id=tile.floor_id,
                    contained_sub_ids=new_sub_ids,
                    contained_sub_etas_ms=new_sub_etas,
                )
            )
            held_changes.append(
                HeldChangedDelta(
                    p.entity_id,
                    taken_id,
                    new_held_contained_ids=taken_sub_ids,
                    new_held_contained_etas_ms=taken_sub_etas,
                    new_held_decay_eta_ms=unstretched_eta,
                    new_held_decay_time_stretch=1.0,
                    held_metadata_id=0,
                )
            )
            audit_events.append(
                AuditEventDelta("container_take", now_ms, p.entity_id, msg.x, msg.y, taken_id)
            )
            return True

        # 3. Direct take from mounted vehicle container or worn clothing container on self tile
        if (msg.x, msg.y) == (p.x, p.y):
            if _try_take_mounted(
                msg=msg,
                p=p,
                world_objects=world_objects,
                now_ms=now_ms,
                auto_decay_eta_fn=auto_decay_eta_fn,
                local_players=local_players,
                held_changes=held_changes,
                mount_changes=mount_changes,
                audit_events=audit_events,
            ):
                return True
            return _try_take_worn(
                msg=msg,
                p=p,
                world_objects=world_objects,
                now_ms=now_ms,
                auto_decay_eta_fn=auto_decay_eta_fn,
                local_players=local_players,
                held_changes=held_changes,
                clothing_changes=clothing_changes,
                audit_events=audit_events,
            )
        return False

    if (
        msg.action == "wear"
        and p.held_object_id > 0
        and p.held_player_id == 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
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
        if p.held_contained_ids:
            cc_map[slot_key] = p.held_contained_ids
            cc_etas_map[slot_key] = tuple(
                _aligned_etas(p.held_contained_ids, p.held_contained_etas_ms)
            )
        ordered = tuple((k, c_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map)
        ordered_etas = tuple(
            (k, eta_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map and eta_map.get(k, 0) > 0
        )
        ordered_cc, ordered_cc_etas = _ordered_clothing_contained(c_map, cc_map, cc_etas_map)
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
        audit_events.append(
            AuditEventDelta("player_wear", now_ms, p.entity_id, p.x, p.y, item_obj.id)
        )
        return True

    if (
        msg.action == "unwear"
        and p.held_object_id == 0
        and p.held_player_id == 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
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
        if removed_eta <= 0:
            removed_eta = auto_decay_eta_fn(removed_oid)
        ordered = tuple((k, c_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map)
        ordered_etas = tuple(
            (k, eta_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map and eta_map.get(k, 0) > 0
        )
        ordered_cc, ordered_cc_etas = _ordered_clothing_contained(c_map, cc_map, cc_etas_map)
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

    if (
        msg.action == "mount"
        and p.mounted_object_id == 0
        and p.held_player_id == 0
        and cur_obj > 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
        m_obj = world_objects.get(cur_obj)
        if (
            m_obj is None
            or not can_mount_object(m_obj)
            or not can_pickup_age(cur_obj, p.age, world_objects)
        ):
            return False
        c_map = dict(p.clothing_slots)
        new_mult = compute_effective_speed_mult(
            world_objects, c_map, cur_obj, held_object_id=p.held_object_id
        )
        m_eta = tile.decay_eta_ms if tile.decay_eta_ms > 0 else auto_decay_eta_fn(cur_obj)
        local_tiles[coord] = TileSnapshot(object_id=0, floor_id=tile.floor_id)
        local_players[p.entity_id] = msgspec.structs.replace(
            p,
            mounted_object_id=cur_obj,
            mounted_contained_ids=tile.contained_ids,
            mounted_contained_etas_ms=tile.contained_decay_etas_ms,
            mounted_decay_eta_ms=m_eta,
            mounted_metadata_id=tile.metadata_id,
            mounted_decay_time_stretch=tile.decay_time_stretch,
            mounted_contained_sub_ids=tile.contained_sub_ids,
            mounted_contained_sub_etas_ms=tile.contained_sub_etas_ms,
            speed_mult=new_mult,
        )
        tile_changes.append(TileChangedDelta(msg.x, msg.y, 0, floor_id=tile.floor_id))
        mount_changes.append(
            MountChangedDelta(
                p.entity_id,
                cur_obj,
                new_mult,
                new_mounted_contained_ids=tile.contained_ids,
                new_mounted_contained_etas_ms=tile.contained_decay_etas_ms,
                new_mounted_decay_eta_ms=m_eta,
                new_mounted_metadata_id=tile.metadata_id,
                new_mounted_decay_time_stretch=tile.decay_time_stretch,
                mounted_contained_sub_ids=tile.contained_sub_ids,
                mounted_contained_sub_etas_ms=tile.contained_sub_etas_ms,
            )
        )
        audit_events.append(
            AuditEventDelta("player_mount", now_ms, p.entity_id, msg.x, msg.y, cur_obj)
        )
        return True

    if msg.action == "dismount" and p.mounted_object_id > 0 and cur_obj == 0:
        dismount_id = p.mounted_object_id
        dismount_obj = world_objects.get(dismount_id)
        if is_tile_blocked(msg.x, msg.y, local_tiles, world_objects) or would_trap_player(
            msg.x, msg.y, dismount_obj, local_players
        ):
            return False
        c_map = dict(p.clothing_slots)
        new_mult = compute_effective_speed_mult(
            world_objects, c_map, 0, held_object_id=p.held_object_id
        )
        d_eta = (
            p.mounted_decay_eta_ms if p.mounted_decay_eta_ms > 0 else auto_decay_eta_fn(dismount_id)
        )
        local_tiles[coord] = TileSnapshot(
            object_id=dismount_id,
            contained_ids=p.mounted_contained_ids,
            contained_decay_etas_ms=p.mounted_contained_etas_ms,
            decay_eta_ms=d_eta,
            metadata_id=p.mounted_metadata_id,
            decay_time_stretch=p.mounted_decay_time_stretch,
            floor_id=tile.floor_id,
            contained_sub_ids=p.mounted_contained_sub_ids,
            contained_sub_etas_ms=p.mounted_contained_sub_etas_ms,
        )
        local_players[p.entity_id] = msgspec.structs.replace(
            p,
            mounted_object_id=0,
            mounted_contained_ids=(),
            mounted_contained_etas_ms=(),
            mounted_decay_eta_ms=0,
            mounted_metadata_id=0,
            mounted_decay_time_stretch=1.0,
            mounted_contained_sub_ids=(),
            mounted_contained_sub_etas_ms=(),
            speed_mult=new_mult,
        )
        tile_changes.append(
            TileChangedDelta(
                msg.x,
                msg.y,
                dismount_id,
                decay_eta_ms=d_eta,
                decay_time_stretch=p.mounted_decay_time_stretch,
                contained_ids=p.mounted_contained_ids,
                contained_decay_etas_ms=p.mounted_contained_etas_ms,
                metadata_id=p.mounted_metadata_id,
                floor_id=tile.floor_id,
                contained_sub_ids=p.mounted_contained_sub_ids,
                contained_sub_etas_ms=p.mounted_contained_sub_etas_ms,
            )
        )
        mount_changes.append(
            MountChangedDelta(p.entity_id, 0, new_mult, new_mounted_decay_time_stretch=1.0)
        )
        audit_events.append(
            AuditEventDelta("player_dismount", now_ms, p.entity_id, msg.x, msg.y, dismount_id)
        )
        return True

    return False
