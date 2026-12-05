"""Mount, dismount, and mounted-vehicle container put/take action handlers."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping

import msgspec
from onelife_schema import ServerObjectDef, ServerWorldBundle, TileAction

from onelife_server.core import containers as _ct
from onelife_server.core._r5_helpers import preserve_vehicle_fuel_decay_eta
from onelife_server.core.container_wear_ops import align_etas, align_subs
from onelife_server.core.containers import (
    can_mount_object,
    can_put_in_container,
    compute_effective_speed_mult,
    stretch_eta_on_put,
    stretch_eta_tuple,
    transform_container_contents_with_subs,
    unstretch_eta_on_remove,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_helpers import (
    has_wall_between,
    normalize_sub_contents,
    resolve_dismount_drop_transition,
    would_trap_player,
)
from onelife_server.core.step_types import (
    AuditEventDelta,
    HeldChangedDelta,
    MountChangedDelta,
    OverflowDropEntry,
    PlayerSnapshot,
    PropertyAccessGuard,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.transition_engine import (
    TransitionIndex,
    can_pickup_age,
    can_pickup_ground_object,
)


def _m_delta(
    p: PlayerSnapshot,
    mult: float,
    ids: tuple[int, ...],
    etas: tuple[int, ...],
    sids: tuple[tuple[int, ...], ...],
    setas: tuple[tuple[int, ...], ...],
) -> MountChangedDelta:
    a = (p.entity_id, p.mounted_object_id, mult, ids, etas, p.mounted_decay_eta_ms)
    return MountChangedDelta(*a, p.mounted_metadata_id, p.mounted_decay_time_stretch, sids, setas)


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
    new_m_etas = (*align_etas(p.mounted_contained_ids, p.mounted_contained_etas_ms), stretched_eta)
    m_sub_ids_list = align_subs(p.mounted_contained_ids, p.mounted_contained_sub_ids)
    m_sub_etas_list = align_subs(p.mounted_contained_ids, p.mounted_contained_sub_etas_ms)
    m_sub_ids_list.append(p.held_contained_ids)
    m_sub_etas_list.append(
        stretch_eta_tuple(p.held_contained_etas_ms, now_ms, mount_obj.slot_time_stretch)
    )
    new_m_sub_ids = tuple(m_sub_ids_list) if any(m_sub_ids_list) else ()
    new_m_sub_etas = tuple(m_sub_etas_list) if any(m_sub_ids_list) else ()
    mk = ("mounted", p.entity_id, 0)
    _ct.append_contained_metadata_id(
        mk, p.mounted_object_id, p.mounted_contained_ids, p.held_object_id, p.held_metadata_id
    )
    new_mult = compute_effective_speed_mult(
        world_objects, dict(p.clothing_slots), p.mounted_object_id, held_object_id=0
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
        mounted_contained_ids=new_m_ids,
        mounted_contained_etas_ms=new_m_etas,
        mounted_contained_sub_ids=new_m_sub_ids,
        mounted_contained_sub_etas_ms=new_m_sub_etas,
        speed_mult=new_mult,
    )
    held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
    mount_changes.append(
        _m_delta(p, new_mult, new_m_ids, new_m_etas, new_m_sub_ids, new_m_sub_etas)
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
    n_m = len(p.mounted_contained_ids)
    idx = msg.slot_index if 0 <= msg.slot_index < n_m else n_m - 1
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
    taken_sub_etas = stretch_eta_tuple(
        aligned_sub_etas[idx], now_ms, mount_obj.slot_time_stretch, unstretch=True
    )
    new_m_ids = p.mounted_contained_ids[:idx] + p.mounted_contained_ids[idx + 1 :]
    new_m_etas = tuple(aligned_etas[:idx] + aligned_etas[idx + 1 :])
    rem_sub_ids = aligned_sub_ids[:idx] + aligned_sub_ids[idx + 1 :]
    rem_sub_etas = aligned_sub_etas[:idx] + aligned_sub_etas[idx + 1 :]
    new_m_sub_ids = tuple(rem_sub_ids) if any(rem_sub_ids) else ()
    new_m_sub_etas = tuple(rem_sub_etas) if any(rem_sub_ids) else ()
    mk = ("mounted", p.entity_id, 0)
    t_meta = _ct.pop_contained_metadata_id(
        mk, p.mounted_object_id, p.mounted_contained_ids, msg.slot_index
    )
    new_mult = compute_effective_speed_mult(
        world_objects, dict(p.clothing_slots), p.mounted_object_id, held_object_id=taken_id
    )
    local_players[p.entity_id] = msgspec.structs.replace(
        p,
        held_object_id=taken_id,
        held_contained_ids=taken_sub_ids,
        held_contained_etas_ms=taken_sub_etas,
        held_decay_eta_ms=unstretched_eta,
        held_decay_time_stretch=1.0,
        held_metadata_id=t_meta,
        held_contained_sub_ids=(),
        held_contained_sub_etas_ms=(),
        mounted_contained_ids=new_m_ids,
        mounted_contained_etas_ms=new_m_etas,
        mounted_contained_sub_ids=new_m_sub_ids,
        mounted_contained_sub_etas_ms=new_m_sub_etas,
        speed_mult=new_mult,
    )
    held_changes.append(
        HeldChangedDelta(
            p.entity_id,
            taken_id,
            taken_sub_ids,
            taken_sub_etas,
            unstretched_eta,
            1.0,
            held_metadata_id=t_meta,
        )
    )
    mount_changes.append(
        _m_delta(p, new_mult, new_m_ids, new_m_etas, new_m_sub_ids, new_m_sub_etas)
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
    gk, mk = ("ground", coord[0], coord[1]), ("mounted", p.entity_id, 0)
    _ct.move_contained_metadata_ids(gk, cur_obj, mk, cur_obj, tile.contained_ids)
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


def _find_adjacent_dismount_coord(
    *,
    target_x: int,
    target_y: int,
    p: PlayerSnapshot,
    dismount_obj: ServerObjectDef | None,
    local_tiles: Mapping[tuple[int, int], TileSnapshot],
    world_objects: Mapping[int, ServerObjectDef],
    local_players: Mapping[int, PlayerSnapshot],
    property_guard: PropertyAccessGuard | None,
) -> tuple[tuple[int, int] | None, str | None]:
    first_deny: str | None = None
    for dy in (0, 1, -1):
        for dx in (0, 1, -1):
            if dx == 0 and dy == 0:
                continue
            cand = (target_x + dx, target_y + dy)
            cand_dist = max(abs(cand[0] - p.x), abs(cand[1] - p.y))
            if cand_dist > 1:
                continue
            if cand_dist >= 1 and has_wall_between(
                p.x, p.y, cand[0], cand[1], local_tiles, world_objects
            ):
                continue
            cand_tile = local_tiles.get(cand, TileSnapshot(object_id=0))
            if not (
                cand_tile.object_id == 0
                and not is_tile_blocked(cand[0], cand[1], local_tiles, world_objects)
                and not would_trap_player(cand[0], cand[1], dismount_obj, local_players)
            ):
                continue
            if property_guard is not None:
                deny_hint = property_guard.check_tile_action(
                    p.entity_id, "dismount", cand[0], cand[1], local_tiles
                )
                if deny_hint is not None:
                    if first_deny is None:
                        first_deny = deny_hint
                    continue
            return cand, None
    return None, first_deny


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
    transition_index: TransitionIndex | None = None,
    world_bundle: ServerWorldBundle | None = None,
    sim_rng: random.Random | None = None,
) -> bool:
    if property_guard is not None:
        deny_hint = property_guard.check_tile_action(
            p.entity_id, "dismount", msg.x, msg.y, local_tiles
        )
        if deny_hint is not None:
            if system_hints is not None:
                system_hints.append((p.entity_id, deny_hint))
            return False
    orig_mount_id = p.mounted_object_id
    dismount_id, dismount_move_mode, dismount_move_dist = resolve_dismount_drop_transition(
        orig_mount_id=orig_mount_id,
        player_age=p.age,
        world_objects=world_objects,
        transition_index=transition_index,
        world_bundle=world_bundle,
        sim_rng=sim_rng,
    )
    dismount_obj = world_objects.get(dismount_id)
    dismount_coord = coord
    dismount_tile = tile
    traps = would_trap_player(msg.x, msg.y, dismount_obj, local_players)
    if tile.object_id != 0 or is_tile_blocked(msg.x, msg.y, local_tiles, world_objects) or traps:
        if (msg.x, msg.y) != (p.x, p.y):
            if traps and system_hints is not None:
                system_hints.append((p.entity_id, "目标格有玩家站立，无法在此下马"))
            return False
        alt_coord, alt_deny = _find_adjacent_dismount_coord(
            target_x=msg.x,
            target_y=msg.y,
            p=p,
            dismount_obj=dismount_obj,
            local_tiles=local_tiles,
            world_objects=world_objects,
            local_players=local_players,
            property_guard=property_guard,
        )
        if alt_coord is None:
            if system_hints is not None:
                system_hints.append(
                    (
                        p.entity_id,
                        alt_deny or "该坐骑下马后会阻挡你或附近玩家，请移动到空旷处再下马",
                    )
                )
            return False
        dismount_coord = alt_coord
        dismount_tile = local_tiles.get(alt_coord, TileSnapshot(object_id=0))
    c_map = dict(p.clothing_slots)
    new_mult = compute_effective_speed_mult(
        world_objects, c_map, 0, held_object_id=p.held_object_id
    )
    transformed = dismount_id != orig_mount_id
    d_overflow: tuple[OverflowDropEntry, ...] = ()
    if transformed and p.mounted_contained_ids:
        d_c_ids, d_c_etas, raw_sub_ids, raw_sub_etas, d_overflow = (
            transform_container_contents_with_subs(
                world_objects,
                orig_mount_id,
                dismount_id,
                p.mounted_contained_ids,
                p.mounted_contained_etas_ms,
                p.mounted_contained_sub_ids,
                p.mounted_contained_sub_etas_ms,
                now_ms,
            )
        )
        d_sub_ids, d_sub_etas = normalize_sub_contents(raw_sub_ids, raw_sub_etas)
    else:
        d_c_ids = p.mounted_contained_ids
        d_c_etas = p.mounted_contained_etas_ms
        d_sub_ids = p.mounted_contained_sub_ids
        d_sub_etas = p.mounted_contained_sub_etas_ms
    d_eta = (
        preserve_vehicle_fuel_decay_eta(
            src_obj_id=orig_mount_id,
            dst_obj_id=dismount_id,
            src_eta_ms=p.mounted_decay_eta_ms,
            now_ms=now_ms,
            transition_index=transition_index,
            fallback_eta_fn=auto_decay_eta_fn,
        )
        if transformed
        else (p.mounted_decay_eta_ms or auto_decay_eta_fn(dismount_id))
    )
    d_stretch = 1.0 if transformed else p.mounted_decay_time_stretch
    mk, gk = ("mounted", p.entity_id, 0), ("ground", dismount_coord[0], dismount_coord[1])
    _ct.move_contained_metadata_ids(
        mk, orig_mount_id, gk, dismount_id, d_c_ids, src_contained_ids=p.mounted_contained_ids
    )
    local_tiles[dismount_coord] = TileSnapshot(
        object_id=dismount_id,
        contained_ids=d_c_ids,
        contained_decay_etas_ms=d_c_etas,
        decay_eta_ms=d_eta,
        metadata_id=p.mounted_metadata_id,
        decay_time_stretch=d_stretch,
        floor_id=dismount_tile.floor_id,
        contained_sub_ids=d_sub_ids,
        contained_sub_etas_ms=d_sub_etas,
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
            dismount_coord[0],
            dismount_coord[1],
            dismount_id,
            decay_eta_ms=d_eta,
            decay_time_stretch=d_stretch,
            contained_ids=d_c_ids,
            contained_decay_etas_ms=d_c_etas,
            metadata_id=p.mounted_metadata_id,
            overflow_drops=d_overflow,
            floor_id=dismount_tile.floor_id,
            move_mode=dismount_move_mode,
            desired_move_dist=dismount_move_dist,
            contained_sub_ids=d_sub_ids,
            contained_sub_etas_ms=d_sub_etas,
            actor_entity_id=p.entity_id,
        )
    )
    mount_changes.append(
        MountChangedDelta(p.entity_id, 0, new_mult, new_mounted_decay_time_stretch=1.0)
    )
    audit_events.append(
        AuditEventDelta(
            "player_dismount",
            now_ms,
            p.entity_id,
            dismount_coord[0],
            dismount_coord[1],
            dismount_id,
        )
    )
    return True
