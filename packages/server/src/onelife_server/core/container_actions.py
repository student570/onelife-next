"""Pure action handlers for put, take, wear, unwear, mount, and dismount."""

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
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.transition_engine import DEFAULT_ACTION_AGE, can_pickup_ground_object
from onelife_server.world.entities import CLOTHING_SLOT_ORDER


def _aligned_etas(contained_ids: tuple[int, ...], etas: tuple[int, ...]) -> list[int]:
    out = list(etas[: len(contained_ids)])
    while len(out) < len(contained_ids):
        out.append(0)
    return out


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
) -> bool:
    """Handle `put`/`take`/`wear`/`unwear`/`mount`/`dismount`; True iff delta emitted."""
    cur_obj = tile.object_id
    if (
        msg.action == "put"
        and p.held_object_id > 0
        and p.held_player_id == 0
        and not p.held_contained_ids
        and cur_obj > 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
        c_obj = world_objects.get(cur_obj)
        i_obj = world_objects.get(p.held_object_id)
        if c_obj is None or i_obj is None:
            return False
        if not can_put_in_container(
            c_obj, i_obj, tile.contained_ids, container_id=cur_obj, item_id=p.held_object_id
        ):
            return False
        raw_eta = (
            p.held_decay_eta_ms if p.held_decay_eta_ms > 0 else auto_decay_eta_fn(p.held_object_id)
        )
        stretched_eta = stretch_eta_on_put(raw_eta, now_ms, c_obj.slot_time_stretch)
        new_c_ids = (*tile.contained_ids, p.held_object_id)
        new_c_etas = (
            *_aligned_etas(tile.contained_ids, tile.contained_decay_etas_ms),
            stretched_eta,
        )
        local_tiles[coord] = TileSnapshot(
            cur_obj,
            new_c_ids,
            new_c_etas,
            decay_eta_ms=tile.decay_eta_ms,
            metadata_id=tile.metadata_id,
            decay_time_stretch=tile.decay_time_stretch,
            floor_id=tile.floor_id,
        )
        local_players[p.entity_id] = msgspec.structs.replace(
            p,
            held_object_id=0,
            held_contained_ids=(),
            held_contained_etas_ms=(),
            held_decay_eta_ms=0,
            held_decay_time_stretch=1.0,
            held_metadata_id=0,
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
            )
        )
        held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
        audit_events.append(
            AuditEventDelta("container_put", now_ms, p.entity_id, msg.x, msg.y, p.held_object_id)
        )
        return True

    if (
        msg.action == "take"
        and p.held_object_id == 0
        and p.held_player_id == 0
        and cur_obj > 0
        and tile.contained_ids
    ):
        c_obj = world_objects.get(cur_obj)
        if c_obj is None or c_obj.slots_locked or p.age < DEFAULT_ACTION_AGE:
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
        unstretched_eta = unstretch_eta_on_remove(
            aligned_etas[idx], now_ms, c_obj.slot_time_stretch
        )
        if unstretched_eta <= 0:
            unstretched_eta = auto_decay_eta_fn(taken_id)
        new_c_ids = tile.contained_ids[:idx] + tile.contained_ids[idx + 1 :]
        new_c_etas = tuple(aligned_etas[:idx] + aligned_etas[idx + 1 :])
        local_tiles[coord] = TileSnapshot(
            cur_obj,
            new_c_ids,
            new_c_etas,
            decay_eta_ms=tile.decay_eta_ms,
            metadata_id=tile.metadata_id,
            decay_time_stretch=tile.decay_time_stretch,
            floor_id=tile.floor_id,
        )
        local_players[p.entity_id] = msgspec.structs.replace(
            p,
            held_object_id=taken_id,
            held_contained_ids=(),
            held_contained_etas_ms=(),
            held_decay_eta_ms=unstretched_eta,
            held_decay_time_stretch=1.0,
            held_metadata_id=0,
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
            )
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
        audit_events.append(
            AuditEventDelta("container_take", now_ms, p.entity_id, msg.x, msg.y, taken_id)
        )
        return True

    if (
        msg.action == "wear"
        and p.held_object_id > 0
        and p.held_player_id == 0
        and not p.held_contained_ids
        and p.age >= DEFAULT_ACTION_AGE
    ):
        item_obj = world_objects.get(p.held_object_id)
        if item_obj is None:
            return False
        c_map = dict(p.clothing_slots)
        eta_map = dict(p.clothing_decay_etas_ms)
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
        ordered = tuple((k, c_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map)
        ordered_etas = tuple(
            (k, eta_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map and eta_map.get(k, 0) > 0
        )
        new_mult = compute_effective_speed_mult(world_objects, c_map, p.mounted_object_id)
        local_players[p.entity_id] = msgspec.structs.replace(
            p,
            held_object_id=prev_worn,
            held_contained_ids=(),
            held_contained_etas_ms=(),
            held_decay_eta_ms=prev_worn_eta,
            held_decay_time_stretch=1.0,
            held_metadata_id=0,
            clothing_slots=ordered,
            clothing_decay_etas_ms=ordered_etas,
            speed_mult=new_mult,
        )
        held_changes.append(
            HeldChangedDelta(
                p.entity_id,
                prev_worn,
                new_held_decay_eta_ms=prev_worn_eta,
                new_held_decay_time_stretch=1.0,
                held_metadata_id=0,
            )
        )
        clothing_changes.append(ClothingChangedDelta(p.entity_id, ordered, new_mult, ordered_etas))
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
        slot_key = (
            CLOTHING_SLOT_ORDER[msg.slot_index]
            if 0 <= msg.slot_index < len(CLOTHING_SLOT_ORDER)
            else next((k for k in CLOTHING_SLOT_ORDER if k in c_map), "")
        )
        if slot_key not in c_map:
            return False
        removed_oid = c_map.pop(slot_key)
        removed_eta = eta_map.pop(slot_key, 0)
        if removed_eta <= 0:
            removed_eta = auto_decay_eta_fn(removed_oid)
        ordered = tuple((k, c_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map)
        ordered_etas = tuple(
            (k, eta_map[k]) for k in CLOTHING_SLOT_ORDER if k in c_map and eta_map.get(k, 0) > 0
        )
        new_mult = compute_effective_speed_mult(world_objects, c_map, p.mounted_object_id)
        local_players[p.entity_id] = msgspec.structs.replace(
            p,
            held_object_id=removed_oid,
            held_contained_ids=(),
            held_contained_etas_ms=(),
            held_decay_eta_ms=removed_eta,
            held_decay_time_stretch=1.0,
            held_metadata_id=0,
            clothing_slots=ordered,
            clothing_decay_etas_ms=ordered_etas,
            speed_mult=new_mult,
        )
        held_changes.append(
            HeldChangedDelta(
                p.entity_id,
                removed_oid,
                new_held_decay_eta_ms=removed_eta,
                new_held_decay_time_stretch=1.0,
                held_metadata_id=0,
            )
        )
        clothing_changes.append(ClothingChangedDelta(p.entity_id, ordered, new_mult, ordered_etas))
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
            or p.age < max(DEFAULT_ACTION_AGE, float(m_obj.min_pickup_age))
        ):
            return False
        c_map = dict(p.clothing_slots)
        new_mult = compute_effective_speed_mult(world_objects, c_map, cur_obj)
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
            )
        )
        audit_events.append(
            AuditEventDelta("player_mount", now_ms, p.entity_id, msg.x, msg.y, cur_obj)
        )
        return True

    if msg.action == "dismount" and p.mounted_object_id > 0 and cur_obj == 0:
        if is_tile_blocked(msg.x, msg.y, local_tiles, world_objects):
            return False
        dismount_id = p.mounted_object_id
        c_map = dict(p.clothing_slots)
        new_mult = compute_effective_speed_mult(world_objects, c_map, 0)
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
        )
        local_players[p.entity_id] = msgspec.structs.replace(
            p,
            mounted_object_id=0,
            mounted_contained_ids=(),
            mounted_contained_etas_ms=(),
            mounted_decay_eta_ms=0,
            mounted_metadata_id=0,
            mounted_decay_time_stretch=1.0,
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
