"""Baby drop, floor placement, transition-drop, and standard ground drop handlers."""

from __future__ import annotations

import msgspec
from onelife_schema import ServerObjectDef, TileAction

from onelife_server.core.containers import (
    compute_effective_speed_mult,
    is_never_drop,
    move_contained_metadata_ids,
    sync_transformed_container_metadata,
    transform_container_contents_with_subs,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_helpers import (
    absorb_overflow_into_container_with_subs,
    auto_decay_eta,
    find_adjacent_empty_placement,
    has_wall_between,
    lookup_generic_drop_rule,
    normalize_sub_contents,
    resolve_cross_end_metadata,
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
from onelife_server.core.transition_engine import TransitionOutcome, evaluate_transition


def _find_guarded_adjacent_empty_placement(
    ctx: StepContext,
    target_x: int,
    target_y: int,
    player: PlayerSnapshot,
    placed_obj: ServerObjectDef | None,
    placed_is_floor: bool,
) -> tuple[tuple[int, int] | None, str | None]:
    """Find adjacent empty placement skipping unauthorized protected property tiles."""
    if ctx.property_guard is None:
        return (
            find_adjacent_empty_placement(
                target_x,
                target_y,
                player,
                placed_obj,
                placed_is_floor,
                ctx.local_tiles,
                ctx.world_objects,
                ctx.local_players,
            ),
            None,
        )
    first_deny_hint: str | None = None
    for dy in (0, 1, -1):
        for dx in (0, 1, -1):
            cand = (target_x + dx, target_y + dy)
            cand_dist = max(abs(cand[0] - player.x), abs(cand[1] - player.y))
            if cand_dist > 1:
                continue
            if cand_dist >= 1 and has_wall_between(
                player.x, player.y, cand[0], cand[1], ctx.local_tiles, ctx.world_objects
            ):
                continue
            cand_tile = ctx.local_tiles.get(cand, TileSnapshot(object_id=0))
            if not (
                cand_tile.object_id == 0
                and (not placed_is_floor or cand_tile.floor_id == 0)
                and not is_tile_blocked(cand[0], cand[1], ctx.local_tiles, ctx.world_objects)
                and not would_trap_player(cand[0], cand[1], placed_obj, ctx.local_players)
            ):
                continue
            deny_hint = ctx.property_guard.check_tile_action(
                player.entity_id, "drop", cand[0], cand[1], ctx.local_tiles
            )
            if deny_hint is not None:
                if first_deny_hint is None:
                    first_deny_hint = deny_hint
                continue
            return cand, None
    return None, first_deny_hint


def handle_drop_baby(
    ctx: StepContext,
    cmd_seq: int,
    p: PlayerSnapshot,
    msg: TileAction,
) -> None:
    """Set down a carried baby onto the target tile (or carrier tile if blocked)."""
    if max(abs(msg.x - p.x), abs(msg.y - p.y)) > 1:
        return
    baby_id, drop_x, drop_y = p.held_player_id, msg.x, msg.y
    baby = ctx.local_players.get(baby_id)
    if (drop_x, drop_y) != (p.x, p.y) and has_wall_between(
        p.x, p.y, drop_x, drop_y, ctx.local_tiles, ctx.world_objects
    ):
        return
    if is_tile_blocked(drop_x, drop_y, ctx.local_tiles, ctx.world_objects):
        drop_x, drop_y = p.x, p.y
    ctx.local_players[p.entity_id] = msgspec.structs.replace(p, held_player_id=0)
    if baby is not None:
        ctx.local_players[baby.entity_id] = msgspec.structs.replace(
            baby, carried_by_entity_id=0, x=drop_x, y=drop_y
        )
    ctx.carry_changes.append(
        CarryChangedDelta(p.entity_id, baby_id, False, drop_x, drop_y, cmd_seq=cmd_seq)
    )
    ctx.audit_events.append(
        AuditEventDelta("baby_drop", ctx.now_ms, p.entity_id, drop_x, drop_y, 0)
    )


def _handle_transition_drop(
    ctx: StepContext,
    p: PlayerSnapshot,
    msg: TileAction,
    coord: tuple[int, int],
    tile: TileSnapshot,
    dropped_id: int,
    drop_outcome: TransitionOutcome,
) -> None:
    cur_obj = tile.object_id
    placed_id = drop_outcome.new_target
    new_actor = drop_outcome.new_actor
    placed_obj = ctx.world_objects.get(placed_id)
    placed_is_floor = placed_obj is not None and placed_obj.floor
    t_drop_coord: tuple[int, int] | None = (
        coord
        if cur_obj == 0
        and (not placed_is_floor or tile.floor_id == 0)
        and not is_tile_blocked(coord[0], coord[1], ctx.local_tiles, ctx.world_objects)
        and not would_trap_player(coord[0], coord[1], placed_obj, ctx.local_players)
        else None
    )
    t_deny_hint: str | None = None
    if t_drop_coord is None:
        t_drop_coord, t_deny_hint = _find_guarded_adjacent_empty_placement(
            ctx, msg.x, msg.y, p, placed_obj, placed_is_floor
        )
    if t_drop_coord is None:
        if t_deny_hint is not None:
            ctx.system_hints.append((p.entity_id, t_deny_hint))
        elif would_trap_player(msg.x, msg.y, placed_obj, ctx.local_players):
            ctx.system_hints.append((p.entity_id, "物体过大或会阻挡附近玩家，请先后退一格再放置"))
        return

    drop_tile = ctx.local_tiles.get(t_drop_coord, TileSnapshot(object_id=0))
    new_floor_id = placed_id if placed_is_floor else drop_tile.floor_id
    new_obj_id = 0 if placed_is_floor else placed_id
    floor_decay_eta = (
        auto_decay_eta(new_floor_id, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
        if placed_is_floor
        else 0
    )
    (
        kept_h_ids,
        kept_h_etas,
        kept_h_sub_ids,
        kept_h_sub_etas,
        h_ov_entries,
    ) = transform_container_contents_with_subs(
        ctx.world_objects,
        dropped_id,
        new_actor,
        p.held_contained_ids,
        p.held_contained_etas_ms,
        p.held_contained_sub_ids,
        p.held_contained_sub_etas_ms,
        ctx.now_ms,
    )
    (
        kept_t_ids,
        kept_t_etas,
        kept_t_sub_ids,
        kept_t_sub_etas,
        rem_h_ov_entries,
    ) = absorb_overflow_into_container_with_subs(
        world_objects=ctx.world_objects,
        dest_obj_id=new_obj_id,
        dest_ids=(),
        dest_etas=(),
        dest_sub_ids=(),
        dest_sub_etas=(),
        incoming_overflow=h_ov_entries,
        now_ms=ctx.now_ms,
    )
    h_overflow = rem_h_ov_entries
    norm_t_sub_ids, norm_t_sub_etas = normalize_sub_contents(kept_t_sub_ids, kept_t_sub_etas)
    norm_h_sub_ids, norm_h_sub_etas = normalize_sub_contents(kept_h_sub_ids, kept_h_sub_etas)
    new_held_meta, new_tile_meta = resolve_cross_end_metadata(
        world_objects=ctx.world_objects,
        old_actor=dropped_id,
        new_actor=new_actor,
        old_target=0,
        new_target=new_obj_id,
        new_floor_id=new_floor_id,
        held_meta=p.held_metadata_id,
        tile_meta=drop_tile.metadata_id,
        held_moved_to_tile=len(kept_t_ids) > 0,
        tile_moved_to_held=False,
    )
    eta_ms = (
        p.held_decay_eta_ms
        if (new_obj_id == dropped_id and p.held_decay_eta_ms > 0)
        else auto_decay_eta(new_obj_id, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
    )
    new_tile_stretch = p.held_decay_time_stretch if new_obj_id == dropped_id else 1.0
    new_actor_eta = (
        p.held_decay_eta_ms
        if (new_actor == dropped_id and new_actor > 0 and p.held_decay_eta_ms > 0)
        else auto_decay_eta(new_actor, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
    )
    new_actor_stretch = 1.0 if new_actor != dropped_id else p.held_decay_time_stretch
    new_speed = compute_effective_speed_mult(
        ctx.world_objects, dict(p.clothing_slots), p.mounted_object_id, held_object_id=new_actor
    )
    sync_transformed_container_metadata(
        ("held", p.entity_id, 0),
        dropped_id,
        p.held_contained_ids,
        ("held", p.entity_id, 0),
        new_actor,
        kept_h_ids,
        dst_b_key=("ground", t_drop_coord[0], t_drop_coord[1]),
        dst_b_oid=new_obj_id,
        dst_b_ids=kept_t_ids,
    )
    ctx.local_tiles[t_drop_coord] = TileSnapshot(
        object_id=new_obj_id,
        contained_ids=kept_t_ids,
        contained_decay_etas_ms=kept_t_etas,
        decay_eta_ms=eta_ms,
        metadata_id=new_tile_meta,
        decay_time_stretch=new_tile_stretch,
        floor_id=new_floor_id,
        contained_sub_ids=norm_t_sub_ids,
        contained_sub_etas_ms=norm_t_sub_etas,
    )
    ctx.local_players[p.entity_id] = msgspec.structs.replace(
        p,
        held_object_id=new_actor,
        held_contained_ids=kept_h_ids,
        held_contained_etas_ms=kept_h_etas,
        held_decay_eta_ms=new_actor_eta,
        held_decay_time_stretch=new_actor_stretch,
        held_metadata_id=new_held_meta,
        held_contained_sub_ids=norm_h_sub_ids,
        held_contained_sub_etas_ms=norm_h_sub_etas,
        speed_mult=new_speed,
    )
    ctx.tile_changes.append(
        TileChangedDelta(
            t_drop_coord[0],
            t_drop_coord[1],
            new_obj_id,
            decay_eta_ms=eta_ms,
            decay_time_stretch=new_tile_stretch,
            contained_ids=kept_t_ids,
            contained_decay_etas_ms=kept_t_etas,
            metadata_id=new_tile_meta,
            floor_id=new_floor_id,
            move_mode=drop_outcome.move,
            desired_move_dist=drop_outcome.desired_move_dist,
            floor_decay_eta_ms=floor_decay_eta,
            contained_sub_ids=norm_t_sub_ids,
            contained_sub_etas_ms=norm_t_sub_etas,
            actor_entity_id=p.entity_id,
        )
    )
    ctx.held_changes.append(
        HeldChangedDelta(
            p.entity_id,
            new_actor,
            kept_h_ids,
            kept_h_etas,
            new_held_decay_eta_ms=new_actor_eta,
            new_held_decay_time_stretch=new_actor_stretch,
            overflow_drops=h_overflow,
            held_metadata_id=new_held_meta,
            new_held_contained_sub_ids=norm_h_sub_ids,
            new_held_contained_sub_etas_ms=norm_h_sub_etas,
        )
    )
    if placed_obj is not None and placed_obj.home_marker:
        ctx.home_changes.append(HomeChangedDelta(p.entity_id, t_drop_coord[0], t_drop_coord[1]))
    ctx.audit_events.append(
        AuditEventDelta(
            "tile_drop",
            ctx.now_ms,
            p.entity_id,
            t_drop_coord[0],
            t_drop_coord[1],
            placed_id,
        )
    )


def handle_drop_object(
    ctx: StepContext,
    p: PlayerSnapshot,
    msg: TileAction,
    coord: tuple[int, int],
    tile: TileSnapshot,
) -> None:
    """Handle dropping a held object (floor, transition-drop, or standard ground drop)."""
    if max(abs(msg.x - p.x), abs(msg.y - p.y)) > 1:
        return
    cur_obj, dropped_id = tile.object_id, p.held_object_id
    dropped_obj = ctx.world_objects.get(dropped_id)
    if is_never_drop(dropped_obj):
        return

    # Floor objects always place onto `floor_id` (even when `tile.object_id > 0`),
    # and are rejected if a floor already exists rather than becoming a ground object.
    if dropped_obj is not None and dropped_obj.floor:
        if tile.floor_id != 0 or is_tile_blocked(msg.x, msg.y, ctx.local_tiles, ctx.world_objects):
            return
        placed_meta = p.held_metadata_id if p.held_metadata_id > 0 else tile.metadata_id
        floor_eta = (
            p.held_decay_eta_ms
            if p.held_decay_eta_ms > 0
            else auto_decay_eta(dropped_id, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
        )
        new_speed = compute_effective_speed_mult(
            ctx.world_objects, dict(p.clothing_slots), p.mounted_object_id, held_object_id=0
        )
        ctx.local_tiles[coord] = TileSnapshot(
            object_id=tile.object_id,
            contained_ids=tile.contained_ids,
            contained_decay_etas_ms=tile.contained_decay_etas_ms,
            decay_eta_ms=tile.decay_eta_ms,
            metadata_id=placed_meta,
            decay_time_stretch=tile.decay_time_stretch,
            floor_id=dropped_id,
            contained_sub_ids=tile.contained_sub_ids,
            contained_sub_etas_ms=tile.contained_sub_etas_ms,
        )
        ctx.local_players[p.entity_id] = msgspec.structs.replace(
            p,
            held_object_id=0,
            held_contained_ids=(),
            held_contained_etas_ms=(),
            held_decay_eta_ms=0,
            held_decay_time_stretch=1.0,
            held_metadata_id=0,
            held_contained_sub_ids=(),
            held_contained_sub_etas_ms=(),
            speed_mult=new_speed,
        )
        ctx.tile_changes.append(
            TileChangedDelta(
                msg.x,
                msg.y,
                tile.object_id,
                decay_eta_ms=tile.decay_eta_ms,
                decay_time_stretch=tile.decay_time_stretch,
                contained_ids=tile.contained_ids,
                contained_decay_etas_ms=tile.contained_decay_etas_ms,
                metadata_id=placed_meta,
                floor_id=dropped_id,
                floor_decay_eta_ms=floor_eta,
                contained_sub_ids=tile.contained_sub_ids,
                contained_sub_etas_ms=tile.contained_sub_etas_ms,
                actor_entity_id=p.entity_id,
            )
        )
        ctx.held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
        ctx.audit_events.append(
            AuditEventDelta("floor_place", ctx.now_ms, p.entity_id, msg.x, msg.y, dropped_id)
        )
        return

    drop_outcome: TransitionOutcome | None = None
    if ctx.transition_index is not None and ctx.world_bundle is not None:
        generic_drop_rule, eff_last_use = lookup_generic_drop_rule(
            ctx.transition_index, dropped_id, dropped_obj
        )
        if (
            generic_drop_rule is not None
            and generic_drop_rule.new_target > 0
            and not (
                generic_drop_rule.new_actor == 0 and generic_drop_rule.new_target == dropped_id
            )
        ):
            cand_outcome = evaluate_transition(
                ctx.transition_index,
                ctx.world_bundle,
                actor_id=dropped_id,
                target_id=-1,
                rng=ctx.sim_rng,
                player_age=p.age,
                last_use_actor=eff_last_use,
                last_use_target=False,
            )
            if cand_outcome.blocked_by_age:
                return
            if (
                cand_outcome.matched
                and cand_outcome.new_target > 0
                and not (cand_outcome.new_actor == 0 and cand_outcome.new_target == dropped_id)
            ):
                drop_outcome = cand_outcome

    if drop_outcome is not None:
        _handle_transition_drop(ctx, p, msg, coord, tile, dropped_id, drop_outcome)
        return

    drop_coord: tuple[int, int] | None = (
        coord
        if cur_obj == 0
        and not is_tile_blocked(coord[0], coord[1], ctx.local_tiles, ctx.world_objects)
        and not would_trap_player(coord[0], coord[1], dropped_obj, ctx.local_players)
        else None
    )
    deny_hint: str | None = None
    if drop_coord is None:
        drop_coord, deny_hint = _find_guarded_adjacent_empty_placement(
            ctx, msg.x, msg.y, p, dropped_obj, False
        )
    if drop_coord is None:
        if deny_hint is not None:
            ctx.system_hints.append((p.entity_id, deny_hint))
        elif would_trap_player(msg.x, msg.y, dropped_obj, ctx.local_players):
            ctx.system_hints.append((p.entity_id, "物体过大或会阻挡附近玩家，请先后退一格再放置"))
        return

    drop_tile = ctx.local_tiles.get(drop_coord, TileSnapshot(object_id=0))
    eta_ms = (
        p.held_decay_eta_ms
        if p.held_decay_eta_ms > 0
        else auto_decay_eta(dropped_id, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
    )
    new_speed = compute_effective_speed_mult(
        ctx.world_objects, dict(p.clothing_slots), p.mounted_object_id, held_object_id=0
    )
    move_contained_metadata_ids(
        ("held", p.entity_id, 0),
        dropped_id,
        ("ground", drop_coord[0], drop_coord[1]),
        dropped_id,
        p.held_contained_ids,
    )
    ctx.local_tiles[drop_coord] = TileSnapshot(
        object_id=dropped_id,
        contained_ids=p.held_contained_ids,
        contained_decay_etas_ms=p.held_contained_etas_ms,
        decay_eta_ms=eta_ms,
        metadata_id=p.held_metadata_id,
        decay_time_stretch=p.held_decay_time_stretch,
        floor_id=drop_tile.floor_id,
        contained_sub_ids=p.held_contained_sub_ids,
        contained_sub_etas_ms=p.held_contained_sub_etas_ms,
    )
    ctx.local_players[p.entity_id] = msgspec.structs.replace(
        p,
        held_object_id=0,
        held_contained_ids=(),
        held_contained_etas_ms=(),
        held_decay_eta_ms=0,
        held_decay_time_stretch=1.0,
        held_metadata_id=0,
        held_contained_sub_ids=(),
        held_contained_sub_etas_ms=(),
        speed_mult=new_speed,
    )
    ctx.tile_changes.append(
        TileChangedDelta(
            drop_coord[0],
            drop_coord[1],
            dropped_id,
            decay_eta_ms=eta_ms,
            decay_time_stretch=p.held_decay_time_stretch,
            contained_ids=p.held_contained_ids,
            contained_decay_etas_ms=p.held_contained_etas_ms,
            metadata_id=p.held_metadata_id,
            floor_id=drop_tile.floor_id,
            contained_sub_ids=p.held_contained_sub_ids,
            contained_sub_etas_ms=p.held_contained_sub_etas_ms,
            actor_entity_id=p.entity_id,
        )
    )
    ctx.held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
    if dropped_obj is not None and dropped_obj.home_marker:
        ctx.home_changes.append(HomeChangedDelta(p.entity_id, drop_coord[0], drop_coord[1]))
    ctx.audit_events.append(
        AuditEventDelta(
            "tile_drop", ctx.now_ms, p.entity_id, drop_coord[0], drop_coord[1], dropped_id
        )
    )
