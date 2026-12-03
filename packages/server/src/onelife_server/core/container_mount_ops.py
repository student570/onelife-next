"""Mount, dismount, and mounted-vehicle container put/take action handlers."""

from __future__ import annotations

from collections.abc import Callable, Mapping

import msgspec
from onelife_schema import ServerObjectDef, TileAction

from onelife_server.core.container_wear_ops import align_etas, align_subs
from onelife_server.core.containers import (
    can_mount_object,
    can_put_in_container,
    compute_effective_speed_mult,
    stretch_eta_on_put,
    unstretch_eta_on_remove,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_helpers import would_trap_player
from onelife_server.core.step_types import (
    AuditEventDelta,
    HeldChangedDelta,
    MountChangedDelta,
    PlayerSnapshot,
    PropertyAccessGuard,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.transition_engine import can_pickup_age, can_pickup_ground_object


def try_put_mounted(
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
        *align_etas(p.mounted_contained_ids, p.mounted_contained_etas_ms),
        stretched_eta,
    )
    m_sub_ids_list = align_subs(p.mounted_contained_ids, p.mounted_contained_sub_ids)
    m_sub_etas_list = align_subs(p.mounted_contained_ids, p.mounted_contained_sub_etas_ms)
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


def try_take_mounted(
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
    aligned_etas = align_etas(p.mounted_contained_ids, p.mounted_contained_etas_ms)
    aligned_sub_ids = align_subs(p.mounted_contained_ids, p.mounted_contained_sub_ids)
    aligned_sub_etas = align_subs(p.mounted_contained_ids, p.mounted_contained_sub_etas_ms)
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


def handle_mount(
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
    mount_changes: list[MountChangedDelta],
    audit_events: list[AuditEventDelta],
    property_guard: PropertyAccessGuard | None = None,
    system_hints: list[tuple[int, str]] | None = None,
) -> bool:
    cur_obj = tile.object_id
    if property_guard is not None:
        deny_hint = property_guard.check_tile_action(
            p.entity_id, "mount", msg.x, msg.y, local_tiles
        )
        if deny_hint is not None:
            if system_hints is not None:
                system_hints.append((p.entity_id, deny_hint))
            return False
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
    audit_events.append(AuditEventDelta("player_mount", now_ms, p.entity_id, msg.x, msg.y, cur_obj))
    return True


def handle_dismount(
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
    mount_changes: list[MountChangedDelta],
    audit_events: list[AuditEventDelta],
    property_guard: PropertyAccessGuard | None = None,
    system_hints: list[tuple[int, str]] | None = None,
) -> bool:
    if property_guard is not None:
        deny_hint = property_guard.check_tile_action(
            p.entity_id, "dismount", msg.x, msg.y, local_tiles
        )
        if deny_hint is not None:
            if system_hints is not None:
                system_hints.append((p.entity_id, deny_hint))
            return False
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
    d_eta = p.mounted_decay_eta_ms if p.mounted_decay_eta_ms > 0 else auto_decay_eta_fn(dismount_id)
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
