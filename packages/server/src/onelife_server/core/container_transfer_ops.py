"""Ground and held container put/take transfer action handlers."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping

import msgspec
from onelife_schema import ServerObjectDef, ServerWorldBundle, TileAction

from onelife_server.core import containers as _ct
from onelife_server.core._r5_helpers import reject_back_access
from onelife_server.core.container_mount_ops import try_put_mounted, try_take_mounted
from onelife_server.core.container_wear_ops import (
    align_etas,
    align_subs,
    try_put_worn,
    try_take_worn,
)
from onelife_server.core.containers import (
    can_put_in_container,
    compute_effective_speed_mult,
    is_never_drop,
    stretch_eta_on_put,
    stretch_eta_tuple,
    transform_container_contents_with_subs,
    unstretch_eta_on_remove,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_helpers import lookup_generic_drop_rule, would_trap_player
from onelife_server.core.step_types import (
    AuditEventDelta,
    ClothingChangedDelta,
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
    can_pickup_ground_object,
    evaluate_transition,
)

_Sub = tuple[tuple[int, ...], ...]
_I = tuple[int, ...]


def _append_subs(
    ids: _I, sids: _Sub, setas: _Sub, isids: _I, isetas: _I, now_ms: int, stretch: float
) -> tuple[_Sub, _Sub]:
    ns = [*align_subs(ids, sids), isids]
    ne = [*align_subs(ids, setas), stretch_eta_tuple(isetas, now_ms, stretch)]
    return (tuple(ns), tuple(ne)) if any(ns) else ((), ())


def _pop_slot(
    ids: _I, etas: _I, sids: _Sub, setas: _Sub, slot_idx: int, now_ms: int, stretch: float
) -> tuple[int, int, _I, _I, _I, _I, _Sub, _Sub]:
    i = slot_idx if 0 <= slot_idx < len(ids) else len(ids) - 1
    ae, as_, ase = align_etas(ids, etas), align_subs(ids, sids), align_subs(ids, setas)
    rs, rse = as_[:i] + as_[i + 1 :], ase[:i] + ase[i + 1 :]
    u_sub = stretch_eta_tuple(ase[i], now_ms, stretch, unstretch=True)
    rem_ids, rem_etas = ids[:i] + ids[i + 1 :], tuple(ae[:i] + ae[i + 1 :])
    ns, ne = (tuple(rs), tuple(rse)) if any(rs) else ((), ())
    return ids[i], ae[i], as_[i], u_sub, rem_ids, rem_etas, ns, ne


def _resolve_unload_target(
    taken_id: int,
    p: PlayerSnapshot,
    world_objects: Mapping[int, ServerObjectDef],
    transition_index: TransitionIndex | None,
    world_bundle: ServerWorldBundle | None,
    sim_rng: random.Random | None,
) -> tuple[int | None, int, int]:
    if transition_index is None:
        return taken_id, 0, 0
    rule, eff_last_use = lookup_generic_drop_rule(
        transition_index, taken_id, world_objects.get(taken_id)
    )
    if rule is None or rule.new_target <= 0:
        return taken_id, 0, 0
    if rule.new_actor == 0 and rule.new_target == taken_id:
        return taken_id, rule.move, rule.desired_move_dist
    if rule.new_actor > 0:
        return None, 0, 0
    if world_bundle is not None and sim_rng is not None:
        out = evaluate_transition(
            transition_index,
            world_bundle,
            actor_id=taken_id,
            target_id=-1,
            rng=sim_rng,
            player_age=p.age,
            last_use_actor=eff_last_use,
        )
        if out.matched and out.new_actor == 0 and out.new_target > 0:
            return out.new_target, out.move, out.desired_move_dist
        return None, 0, 0
    return rule.new_target, rule.move, rule.desired_move_dist


def _replace_held(
    p: PlayerSnapshot,
    objs: Mapping[int, ServerObjectDef],
    oid: int,
    c_ids: _I = (),
    c_etas: _I = (),
    eta: int = 0,
    meta_id: int = 0,
) -> PlayerSnapshot:
    spd = compute_effective_speed_mult(objs, dict(p.clothing_slots), p.mounted_object_id, oid)
    return msgspec.structs.replace(
        p,
        held_object_id=oid,
        held_contained_ids=c_ids,
        held_contained_etas_ms=c_etas,
        held_decay_eta_ms=eta,
        held_decay_time_stretch=1.0,
        held_metadata_id=meta_id,
        held_contained_sub_ids=(),
        held_contained_sub_etas_ms=(),
        speed_mult=spd,
    )


def _set_held_box(
    p: PlayerSnapshot,
    ids: _I,
    etas: _I,
    sids: _Sub,
    setas: _Sub,
    players: dict[int, PlayerSnapshot],
    deltas: list[HeldChangedDelta],
) -> None:
    players[p.entity_id] = msgspec.structs.replace(
        p,
        held_contained_ids=ids,
        held_contained_etas_ms=etas,
        held_contained_sub_ids=sids,
        held_contained_sub_etas_ms=setas,
    )
    h_args = (p.entity_id, p.held_object_id, ids, etas, p.held_decay_eta_ms)
    deltas.append(
        HeldChangedDelta(*h_args, p.held_decay_time_stretch, (), p.held_metadata_id, sids, setas)
    )


def _set_ground_box(
    coord: tuple[int, int],
    t: TileSnapshot,
    oid: int,
    ids: _I,
    etas: _I,
    sids: _Sub,
    setas: _Sub,
    tiles: dict[tuple[int, int], TileSnapshot],
    deltas: list[TileChangedDelta],
) -> None:
    tiles[coord] = TileSnapshot(
        oid, ids, etas, t.decay_eta_ms, t.metadata_id, t.decay_time_stretch, t.floor_id, sids, setas
    )
    a = (coord[0], coord[1], oid, t.decay_eta_ms, t.decay_time_stretch, ids, etas, t.metadata_id)
    deltas.append(
        TileChangedDelta(
            *a, floor_id=t.floor_id, contained_sub_ids=sids, contained_sub_etas_ms=setas
        )
    )


def _check_deny(
    guard: PropertyAccessGuard | None,
    p: PlayerSnapshot,
    action: str,
    msg: TileAction,
    tiles: dict[tuple[int, int], TileSnapshot],
    hints: list[tuple[int, str]] | None,
) -> tuple[bool, str | None]:
    deny = guard.check_tile_action(p.entity_id, action, msg.x, msg.y, tiles) if guard else None
    if deny is not None and (msg.x, msg.y) != (p.x, p.y):
        if hints is not None:
            hints.append((p.entity_id, deny))
        return True, deny
    return False, deny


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
    transition_index: TransitionIndex | None = None,
    world_bundle: ServerWorldBundle | None = None,
    sim_rng: random.Random | None = None,
) -> bool:
    cur_obj = tile.object_id
    i_obj = world_objects.get(p.held_object_id)
    if i_obj is None or is_never_drop(i_obj):
        return False
    has_sub = any(bool(sub) for sub in p.held_contained_sub_ids)
    ground_deny: str | None = None

    # 1. Try ground tile container first (supports nesting non-empty baskets into larger carts)
    if cur_obj > 0:
        blocked, ground_deny = _check_deny(property_guard, p, "put", msg, local_tiles, system_hints)
        if blocked:
            return False
        c_obj = world_objects.get(cur_obj) if ground_deny is None else None
        if reject_back_access(c_obj, p.entity_id, p.y, msg.y, system_hints):
            return False
        if c_obj is not None and can_put_in_container(
            c_obj,
            i_obj,
            tile.contained_ids,
            container_id=cur_obj,
            item_id=p.held_object_id,
            has_sub_contained=has_sub,
        ):
            raw_eta = p.held_decay_eta_ms or auto_decay_eta_fn(p.held_object_id)
            st_eta = stretch_eta_on_put(raw_eta, now_ms, c_obj.slot_time_stretch)
            nc_ids = (*tile.contained_ids, p.held_object_id)
            nc_etas = (*align_etas(tile.contained_ids, tile.contained_decay_etas_ms), st_eta)
            sub_a = (tile.contained_ids, tile.contained_sub_ids, tile.contained_sub_etas_ms)
            sub_b = (
                p.held_contained_ids,
                p.held_contained_etas_ms,
                now_ms,
                c_obj.slot_time_stretch,
            )
            n_sids, n_setas = _append_subs(*sub_a, *sub_b)
            gk = ("ground", coord[0], coord[1])
            _ct.append_contained_metadata_id(
                gk, cur_obj, tile.contained_ids, p.held_object_id, p.held_metadata_id
            )
            box = (coord, tile, cur_obj, nc_ids, nc_etas, n_sids, n_setas)
            _set_ground_box(*box, local_tiles, tile_changes)
            local_players[p.entity_id] = _replace_held(p, world_objects, 0)
            held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
            audit_events.append(
                AuditEventDelta(
                    "container_put", now_ms, p.entity_id, msg.x, msg.y, p.held_object_id
                )
            )
            return True

        # 2. Load a pickupable ground item into the player's held container
        tile_sub = any(bool(s) for s in tile.contained_sub_ids)
        if (
            ground_deny is None
            and i_obj.num_slots > 0
            and c_obj is not None
            and can_pickup_ground_object(cur_obj, p.age, world_objects)
            and can_put_in_container(
                i_obj,
                c_obj,
                p.held_contained_ids,
                container_id=p.held_object_id,
                item_id=cur_obj,
                has_sub_contained=tile_sub,
            )
        ):
            raw_eta = tile.decay_eta_ms or auto_decay_eta_fn(cur_obj)
            st_eta = stretch_eta_on_put(raw_eta, now_ms, i_obj.slot_time_stretch)
            nh_ids = (*p.held_contained_ids, cur_obj)
            nh_etas = (*align_etas(p.held_contained_ids, p.held_contained_etas_ms), st_eta)
            h_a = (p.held_contained_ids, p.held_contained_sub_ids, p.held_contained_sub_etas_ms)
            h_b = (
                tile.contained_ids,
                tile.contained_decay_etas_ms,
                now_ms,
                i_obj.slot_time_stretch,
            )
            nh_sids, nh_setas = _append_subs(*h_a, *h_b)
            hk = ("held", p.entity_id, 0)
            _ct.append_contained_metadata_id(
                hk, p.held_object_id, p.held_contained_ids, cur_obj, tile.metadata_id
            )
            local_tiles[coord] = TileSnapshot(object_id=0, floor_id=tile.floor_id)
            tile_changes.append(TileChangedDelta(msg.x, msg.y, 0, floor_id=tile.floor_id))
            _set_held_box(p, nh_ids, nh_etas, nh_sids, nh_setas, local_players, held_changes)
            audit_events.append(
                AuditEventDelta("held_container_put", now_ms, p.entity_id, msg.x, msg.y, cur_obj)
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
        ) or try_put_worn(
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
            transition_index=transition_index,
            world_bundle=world_bundle,
            sim_rng=sim_rng,
        ):
            return True
    if ground_deny is not None and system_hints is not None:
        system_hints.append((p.entity_id, ground_deny))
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
        if property_guard and (
            deny := property_guard.check_tile_action(p.entity_id, "take", msg.x, msg.y, local_tiles)
        ):
            if system_hints is not None:
                system_hints.append((p.entity_id, deny))
            return False
        held_obj = world_objects.get(p.held_object_id)
        if held_obj is None or held_obj.slots_locked or cur_obj != 0:
            return False
        if is_tile_blocked(msg.x, msg.y, local_tiles, world_objects):
            return False
        hp = (p.held_contained_ids, p.held_contained_etas_ms, p.held_contained_sub_ids)
        hp = (*hp, p.held_contained_sub_etas_ms)
        t_id, t_eta, t_sids, t_setas, nh_ids, nh_etas, nh_sids, nh_setas = _pop_slot(
            *hp, msg.slot_index, now_ms, held_obj.slot_time_stretch
        )
        placed_id, move_mode, desired_move_dist = _resolve_unload_target(
            t_id, p, world_objects, transition_index, world_bundle, sim_rng
        )
        if placed_id is None:
            return False
        placed_obj = world_objects.get(placed_id)
        if (placed_obj and placed_obj.floor) or would_trap_player(
            msg.x, msg.y, placed_obj, local_players
        ):
            return False
        raw_u = (
            0
            if placed_id != t_id
            else unstretch_eta_on_remove(t_eta, now_ms, held_obj.slot_time_stretch)
        )
        u_eta = raw_u or auto_decay_eta_fn(placed_id)
        placed_ov: tuple[OverflowDropEntry, ...] = ()
        if placed_id != t_id:
            t_sids, t_setas, _, _, placed_ov = transform_container_contents_with_subs(
                world_objects, t_id, placed_id, t_sids, t_setas, (), (), now_ms
            )
        hk = ("held", p.entity_id, 0)
        tm = _ct.pop_contained_metadata_id(
            hk, p.held_object_id, p.held_contained_ids, msg.slot_index
        )
        pm = tm if placed_id == t_id else 0
        local_tiles[coord] = TileSnapshot(placed_id, t_sids, t_setas, u_eta, pm, 1.0, tile.floor_id)
        a = (msg.x, msg.y, placed_id, u_eta, 1.0, t_sids, t_setas, pm, placed_ov, tile.floor_id)
        td = TileChangedDelta(*a, move_mode, desired_move_dist, actor_entity_id=p.entity_id)
        tile_changes.append(td)
        _set_held_box(p, nh_ids, nh_etas, nh_sids, nh_setas, local_players, held_changes)
        audit_events.append(
            AuditEventDelta("held_container_take", now_ms, p.entity_id, msg.x, msg.y, placed_id)
        )
        return True

    if p.held_object_id != 0:
        return False

    ground_deny: str | None = None
    # 2. Ground container take (restores nested container sub-contents if any)
    if cur_obj > 0 and tile.contained_ids:
        blocked, ground_deny = _check_deny(
            property_guard, p, "take", msg, local_tiles, system_hints
        )
        if blocked:
            return False
        c_obj = world_objects.get(cur_obj) if ground_deny is None else None
        if reject_back_access(c_obj, p.entity_id, p.y, msg.y, system_hints):
            return False
        if c_obj is not None and not c_obj.slots_locked:
            tp = (tile.contained_ids, tile.contained_decay_etas_ms, tile.contained_sub_ids)
            tp = (*tp, tile.contained_sub_etas_ms)
            t_id, t_eta, t_sids, t_setas, nc_ids, nc_etas, n_sids, n_setas = _pop_slot(
                *tp, msg.slot_index, now_ms, c_obj.slot_time_stretch
            )
            if can_pickup_ground_object(t_id, p.age, world_objects):
                gk = ("ground", coord[0], coord[1])
                tm = _ct.pop_contained_metadata_id(gk, cur_obj, tile.contained_ids, msg.slot_index)
                u_eta = unstretch_eta_on_remove(
                    t_eta, now_ms, c_obj.slot_time_stretch
                ) or auto_decay_eta_fn(t_id)
                args = (coord, tile, cur_obj, nc_ids, nc_etas, n_sids, n_setas)
                _set_ground_box(*args, local_tiles, tile_changes)
                local_players[p.entity_id] = _replace_held(
                    p, world_objects, t_id, t_sids, t_setas, u_eta, tm
                )
                held_changes.append(
                    HeldChangedDelta(p.entity_id, t_id, t_sids, t_setas, u_eta, held_metadata_id=tm)
                )
                audit_events.append(
                    AuditEventDelta("container_take", now_ms, p.entity_id, msg.x, msg.y, t_id)
                )
                return True
        if ground_deny is None and (msg.x, msg.y) != (p.x, p.y):
            return False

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
        ) or try_take_worn(
            msg=msg,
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
        ):
            return True
    if ground_deny is not None and system_hints is not None:
        system_hints.append((p.entity_id, ground_deny))
    return False
