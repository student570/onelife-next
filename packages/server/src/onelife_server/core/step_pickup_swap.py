"""Pickup (baby & ground object) and swap action handlers for step_kernel."""

from __future__ import annotations

import msgspec
from onelife_schema import TileAction

from onelife_server.core.containers import (
    compute_effective_speed_mult,
    is_never_drop,
    move_contained_metadata_ids,
    swap_contained_metadata_ids,
)
from onelife_server.core.step_helpers import (
    DEFAULT_INTERACT_DISTANCE,
    auto_decay_eta,
    lookup_generic_drop_rule,
    side_access_interact_distance,
    would_trap_player,
)
from onelife_server.core.step_types import (
    AuditEventDelta,
    CarryChangedDelta,
    HeldChangedDelta,
    HomeChangedDelta,
    PlayerSnapshot,
    StepContext,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.transition_engine import DEFAULT_ACTION_AGE, can_pickup_ground_object


def handle_pickup(
    ctx: StepContext,
    cmd_seq: int,
    p: PlayerSnapshot,
    msg: TileAction,
    coord: tuple[int, int],
    tile: TileSnapshot,
) -> None:
    """Handle picking up a baby or a ground object onto the player's hands."""
    cur_obj = tile.object_id
    target_obj = ctx.world_objects.get(cur_obj) if cur_obj > 0 else None
    max_d = max(DEFAULT_INTERACT_DISTANCE, side_access_interact_distance(p, msg.y, target_obj))
    if max(abs(msg.x - p.x), abs(msg.y - p.y)) > max_d:
        return
    # Check for picking up a baby (< 3 years old) standing on the target tile
    baby_target = (
        next(
            (
                o
                for o in ctx.local_players.values()
                if o.entity_id != p.entity_id
                and o.x == msg.x
                and o.y == msg.y
                and o.age < DEFAULT_ACTION_AGE
                and o.carried_by_entity_id == 0
                and o.disconnected_at_ms <= 0
            ),
            None,
        )
        if p.age >= DEFAULT_ACTION_AGE and p.mounted_object_id == 0
        else None
    )
    if baby_target is not None:
        ctx.local_players[p.entity_id] = msgspec.structs.replace(
            p, held_player_id=baby_target.entity_id
        )
        ctx.local_players[baby_target.entity_id] = msgspec.structs.replace(
            baby_target,
            carried_by_entity_id=p.entity_id,
            x=p.x,
            y=p.y,
        )
        ctx.carry_changes.append(
            CarryChangedDelta(p.entity_id, baby_target.entity_id, True, p.x, p.y, cmd_seq=cmd_seq)
        )
        ctx.audit_events.append(
            AuditEventDelta("baby_pickup", ctx.now_ms, p.entity_id, msg.x, msg.y, 0)
        )
        return

    if cur_obj <= 0:
        return
    if not can_pickup_ground_object(cur_obj, p.age, ctx.world_objects):
        return
    held_eta = (
        tile.decay_eta_ms
        if tile.decay_eta_ms > 0
        else auto_decay_eta(cur_obj, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
    )
    new_speed = compute_effective_speed_mult(
        ctx.world_objects, dict(p.clothing_slots), p.mounted_object_id, held_object_id=cur_obj
    )
    move_contained_metadata_ids(
        ("ground", msg.x, msg.y), cur_obj, ("held", p.entity_id, 0), cur_obj, tile.contained_ids
    )
    ctx.local_tiles[coord] = TileSnapshot(object_id=0, metadata_id=0, floor_id=tile.floor_id)
    ctx.local_players[p.entity_id] = msgspec.structs.replace(
        p,
        held_object_id=cur_obj,
        held_contained_ids=tile.contained_ids,
        held_contained_etas_ms=tile.contained_decay_etas_ms,
        held_decay_eta_ms=held_eta,
        held_decay_time_stretch=tile.decay_time_stretch,
        held_metadata_id=tile.metadata_id,
        held_contained_sub_ids=tile.contained_sub_ids,
        held_contained_sub_etas_ms=tile.contained_sub_etas_ms,
        speed_mult=new_speed,
    )
    ctx.tile_changes.append(
        TileChangedDelta(
            msg.x,
            msg.y,
            0,
            decay_eta_ms=0,
            metadata_id=0,
            floor_id=tile.floor_id,
            actor_entity_id=p.entity_id,
        )
    )
    ctx.held_changes.append(
        HeldChangedDelta(
            p.entity_id,
            cur_obj,
            tile.contained_ids,
            tile.contained_decay_etas_ms,
            held_eta,
            tile.decay_time_stretch,
            held_metadata_id=tile.metadata_id,
            new_held_contained_sub_ids=tile.contained_sub_ids,
            new_held_contained_sub_etas_ms=tile.contained_sub_etas_ms,
        )
    )
    ctx.audit_events.append(
        AuditEventDelta("tile_pickup", ctx.now_ms, p.entity_id, msg.x, msg.y, cur_obj)
    )


def handle_swap(
    ctx: StepContext,
    p: PlayerSnapshot,
    msg: TileAction,
    coord: tuple[int, int],
    tile: TileSnapshot,
) -> None:
    """Handle swapping the player's held object with a pickupable ground object."""
    cur_obj = tile.object_id
    target_obj = ctx.world_objects.get(cur_obj) if cur_obj > 0 else None
    max_d = max(DEFAULT_INTERACT_DISTANCE, side_access_interact_distance(p, msg.y, target_obj))
    if max(abs(msg.x - p.x), abs(msg.y - p.y)) > max_d:
        return
    old_held = p.held_object_id
    old_held_obj = ctx.world_objects.get(old_held)
    if (
        not can_pickup_ground_object(cur_obj, p.age, ctx.world_objects)
        or old_held_obj is None
        or old_held_obj.floor
        or old_held_obj.permanent
        or is_never_drop(old_held_obj)
    ):
        return
    if ctx.transition_index is not None:
        drop_rule, _ = lookup_generic_drop_rule(ctx.transition_index, old_held, old_held_obj)
        if (
            drop_rule is not None
            and drop_rule.new_target > 0
            and not (drop_rule.new_actor == 0 and drop_rule.new_target == old_held)
        ):
            return
    if would_trap_player(msg.x, msg.y, old_held_obj, ctx.local_players):
        ctx.system_hints.append((p.entity_id, "物体过大或会阻挡附近玩家，请先后退一格再放置"))
        return
    old_eta = (
        p.held_decay_eta_ms
        if p.held_decay_eta_ms > 0
        else auto_decay_eta(old_held, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
    )
    new_held_eta = (
        tile.decay_eta_ms
        if tile.decay_eta_ms > 0
        else auto_decay_eta(cur_obj, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
    )
    new_speed = compute_effective_speed_mult(
        ctx.world_objects, dict(p.clothing_slots), p.mounted_object_id, held_object_id=cur_obj
    )
    swap_contained_metadata_ids(
        ("ground", msg.x, msg.y),
        cur_obj,
        tile.contained_ids,
        ("held", p.entity_id, 0),
        old_held,
        p.held_contained_ids,
    )
    ctx.local_tiles[coord] = TileSnapshot(
        object_id=old_held,
        contained_ids=p.held_contained_ids,
        contained_decay_etas_ms=p.held_contained_etas_ms,
        decay_eta_ms=old_eta,
        metadata_id=p.held_metadata_id,
        decay_time_stretch=p.held_decay_time_stretch,
        floor_id=tile.floor_id,
        contained_sub_ids=p.held_contained_sub_ids,
        contained_sub_etas_ms=p.held_contained_sub_etas_ms,
    )
    ctx.local_players[p.entity_id] = msgspec.structs.replace(
        p,
        held_object_id=cur_obj,
        held_contained_ids=tile.contained_ids,
        held_contained_etas_ms=tile.contained_decay_etas_ms,
        held_decay_eta_ms=new_held_eta,
        held_decay_time_stretch=tile.decay_time_stretch,
        held_metadata_id=tile.metadata_id,
        held_contained_sub_ids=tile.contained_sub_ids,
        held_contained_sub_etas_ms=tile.contained_sub_etas_ms,
        speed_mult=new_speed,
    )
    ctx.tile_changes.append(
        TileChangedDelta(
            msg.x,
            msg.y,
            old_held,
            decay_eta_ms=old_eta,
            decay_time_stretch=p.held_decay_time_stretch,
            contained_ids=p.held_contained_ids,
            contained_decay_etas_ms=p.held_contained_etas_ms,
            metadata_id=p.held_metadata_id,
            floor_id=tile.floor_id,
            contained_sub_ids=p.held_contained_sub_ids,
            contained_sub_etas_ms=p.held_contained_sub_etas_ms,
            actor_entity_id=p.entity_id,
        )
    )
    ctx.held_changes.append(
        HeldChangedDelta(
            p.entity_id,
            cur_obj,
            tile.contained_ids,
            tile.contained_decay_etas_ms,
            new_held_eta,
            tile.decay_time_stretch,
            held_metadata_id=tile.metadata_id,
            new_held_contained_sub_ids=tile.contained_sub_ids,
            new_held_contained_sub_etas_ms=tile.contained_sub_etas_ms,
        )
    )
    if old_held_obj.home_marker:
        ctx.home_changes.append(HomeChangedDelta(p.entity_id, msg.x, msg.y))
    ctx.audit_events.append(
        AuditEventDelta("tile_swap", ctx.now_ms, p.entity_id, msg.x, msg.y, cur_obj)
    )
