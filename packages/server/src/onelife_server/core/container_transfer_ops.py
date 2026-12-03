"""Ground and held container put/take transfer action handlers."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping

import msgspec
from onelife_schema import ServerObjectDef, ServerWorldBundle, TileAction

from onelife_server.core.container_mount_ops import try_put_mounted, try_take_mounted
from onelife_server.core.container_wear_ops import (
    align_etas,
    align_subs,
    try_put_worn,
    try_take_worn,
)
from onelife_server.core.containers import (
    can_put_in_container,
    stretch_eta_on_put,
    unstretch_eta_on_remove,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_helpers import would_trap_player
from onelife_server.core.step_types import (
    AuditEventDelta,
    ClothingChangedDelta,
    HeldChangedDelta,
    MountChangedDelta,
    PlayerSnapshot,
    PropertyAccessGuard,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.transition_engine import (
    TransitionIndex,
    can_pickup_ground_object,
    evaluate_transition,
)


def handle_put(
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
    cur_obj = tile.object_id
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
                *align_etas(tile.contained_ids, tile.contained_decay_etas_ms),
                stretched_eta,
            )
            sub_ids_list = align_subs(tile.contained_ids, tile.contained_sub_ids)
            sub_etas_list = align_subs(tile.contained_ids, tile.contained_sub_etas_ms)
            sub_ids_list.append(p.held_contained_ids)
            sub_etas_list.append(p.held_contained_etas_ms)
            new_sub_ids = tuple(sub_ids_list) if any(sub_ids_list) else ()
            new_sub_etas = tuple(sub_etas_list) if any(sub_ids_list) else ()

            local_tiles[coord] = TileSnapshot(
                cur_obj,
                new_c_ids,
                new_c_etas,
                tile.decay_eta_ms,
                tile.metadata_id,
                tile.decay_time_stretch,
                tile.floor_id,
                new_sub_ids,
                new_sub_etas,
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
                raw_eta = tile.decay_eta_ms if tile.decay_eta_ms > 0 else auto_decay_eta_fn(cur_obj)
                stretched_eta = stretch_eta_on_put(raw_eta, now_ms, i_obj.slot_time_stretch)
                new_h_ids = (*p.held_contained_ids, cur_obj)
                new_h_etas = (
                    *align_etas(p.held_contained_ids, p.held_contained_etas_ms),
                    stretched_eta,
                )
                h_sub_ids_list = align_subs(p.held_contained_ids, p.held_contained_sub_ids)
                h_sub_etas_list = align_subs(p.held_contained_ids, p.held_contained_sub_etas_ms)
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
        if try_put_mounted(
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
        return try_put_worn(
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


def handle_take(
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
    transition_index: TransitionIndex | None = None,
    world_bundle: ServerWorldBundle | None = None,
    sim_rng: random.Random | None = None,
) -> bool:
    cur_obj = tile.object_id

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
        placed_id = taken_id
        if transition_index is not None:
            drop_rule = transition_index.by_key.get((taken_id, -1, False, False))
            if drop_rule is not None and (
                drop_rule.new_actor != 0 or drop_rule.new_target != taken_id
            ):
                if drop_rule.new_actor > 0:
                    return False
                if drop_rule.new_target > 0:
                    if world_bundle is not None and sim_rng is not None:
                        out = evaluate_transition(
                            transition_index,
                            world_bundle,
                            actor_id=taken_id,
                            target_id=-1,
                            rng=sim_rng,
                            player_age=p.age,
                        )
                        if out.matched and out.new_actor > 0:
                            return False
                        if out.matched and out.new_target > 0:
                            placed_id = out.new_target
                    else:
                        placed_id = drop_rule.new_target
        placed_obj = world_objects.get(placed_id)
        if (placed_obj is not None and placed_obj.floor) or would_trap_player(
            msg.x, msg.y, placed_obj, local_players
        ):
            return False
        aligned_etas = align_etas(p.held_contained_ids, p.held_contained_etas_ms)
        aligned_sub_ids = align_subs(p.held_contained_ids, p.held_contained_sub_ids)
        aligned_sub_etas = align_subs(p.held_contained_ids, p.held_contained_sub_etas_ms)
        unstretched_eta = (
            auto_decay_eta_fn(placed_id)
            if placed_id != taken_id
            else (
                unstretch_eta_on_remove(aligned_etas[idx], now_ms, held_obj.slot_time_stretch)
                or auto_decay_eta_fn(taken_id)
            )
        )
        taken_sub_ids = aligned_sub_ids[idx]
        taken_sub_etas = aligned_sub_etas[idx]
        new_h_ids = p.held_contained_ids[:idx] + p.held_contained_ids[idx + 1 :]
        new_h_etas = tuple(aligned_etas[:idx] + aligned_etas[idx + 1 :])
        rem_sub_ids = aligned_sub_ids[:idx] + aligned_sub_ids[idx + 1 :]
        rem_sub_etas = aligned_sub_etas[:idx] + aligned_sub_etas[idx + 1 :]
        new_h_sub_ids = tuple(rem_sub_ids) if any(rem_sub_ids) else ()
        new_h_sub_etas = tuple(rem_sub_etas) if any(rem_sub_ids) else ()

        local_tiles[coord] = TileSnapshot(
            placed_id, taken_sub_ids, taken_sub_etas, unstretched_eta, 0, 1.0, tile.floor_id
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
                placed_id,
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
            AuditEventDelta("held_container_take", now_ms, p.entity_id, msg.x, msg.y, placed_id)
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
        aligned_etas = align_etas(tile.contained_ids, tile.contained_decay_etas_ms)
        aligned_sub_ids = align_subs(tile.contained_ids, tile.contained_sub_ids)
        aligned_sub_etas = align_subs(tile.contained_ids, tile.contained_sub_etas_ms)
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
            tile.decay_eta_ms,
            tile.metadata_id,
            tile.decay_time_stretch,
            tile.floor_id,
            new_sub_ids,
            new_sub_etas,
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
        if try_take_mounted(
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
        return try_take_worn(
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
