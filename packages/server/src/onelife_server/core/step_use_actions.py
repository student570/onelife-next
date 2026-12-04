"""Tile/object `use` transition handler for step_kernel."""

from __future__ import annotations

import msgspec
from onelife_schema import TileAction

from onelife_server.core._r5_helpers import (
    check_biome_requirement,
    extract_use_actor_state,
    resolve_use_actor_decay_eta,
)
from onelife_server.core.container_worn_transitions import (
    evaluate_use_for_actor,
    try_self_tile_worn_use,
)
from onelife_server.core.containers import (
    can_mount_object,
    compute_effective_speed_mult,
    transform_container_contents_with_subs,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_combat_actions import (
    find_guarded_adjacent_empty_placement,
    try_pvp_attack,
)
from onelife_server.core.step_helpers import (
    absorb_overflow_into_container_with_subs,
    auto_decay_eta,
    normalize_sub_contents,
    resolve_cross_end_metadata,
    would_trap_player,
)
from onelife_server.core.step_types import (
    AuditEventDelta,
    HeldChangedDelta,
    HomeChangedDelta,
    MountChangedDelta,
    PlayerSnapshot,
    StepContext,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.step_use_extras import (
    apply_hungry_work_cost,
    check_hungry_work_cost,
    is_animal_target,
    maybe_append_bare_hand_animal_hint,
    should_reject_container_shrink,
    try_use_on_contained,
)


def handle_use(
    ctx: StepContext,
    p: PlayerSnapshot,
    msg: TileAction,
    coord: tuple[int, int],
    tile: TileSnapshot,
    cheb_dist: int,
) -> None:
    """Evaluate a `use` command (PvP, floor/object transition, mount & container migration)."""
    if ctx.transition_index is None or ctx.world_bundle is None or p.held_player_id > 0:
        return

    cur_obj = tile.object_id
    actor_obj = ctx.world_objects.get(p.held_object_id)
    target_obj = ctx.world_objects.get(cur_obj)

    if try_pvp_attack(ctx, p, msg, actor_obj, cheb_dist):
        return
    if try_self_tile_worn_use(
        p=p,
        msg_x=msg.x,
        msg_y=msg.y,
        cur_obj=cur_obj,
        world_objects=ctx.world_objects,
        now_ms=ctx.now_ms,
        auto_decay_eta_fn=lambda oid: auto_decay_eta(
            oid, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds
        ),
        local_players=ctx.local_players,
        held_changes=ctx.held_changes,
        clothing_changes=ctx.clothing_changes,
        audit_events=ctx.audit_events,
        transition_index=ctx.transition_index,
        world_bundle=ctx.world_bundle,
        sim_rng=ctx.sim_rng,
    ):
        return

    transition_index = ctx.transition_index
    world_bundle = ctx.world_bundle
    used_mount_actor = False
    outcome, used_floor_target = evaluate_use_for_actor(
        ctx,
        transition_index,
        world_bundle,
        p,
        p.held_object_id,
        actor_obj,
        cur_obj,
        target_obj,
        tile,
    )
    if not outcome.matched and p.held_object_id == 0 and p.mounted_object_id > 0:
        m_obj = ctx.world_objects.get(p.mounted_object_id)
        m_out, m_floor = evaluate_use_for_actor(
            ctx,
            transition_index,
            world_bundle,
            p,
            p.mounted_object_id,
            m_obj,
            cur_obj,
            target_obj,
            tile,
        )
        if m_out.matched:
            outcome, used_floor_target, used_mount_actor = m_out, m_floor, True

    if not outcome.matched:
        if not try_use_on_contained(ctx, p, msg, coord, tile, actor_obj, target_obj, cheb_dist):
            maybe_append_bare_hand_animal_hint(ctx, p, cur_obj, target_obj, used_floor_target)
        return

    eff_target_obj = ctx.world_objects.get(tile.floor_id) if used_floor_target else target_obj
    target_use_dist = eff_target_obj.use_distance if eff_target_obj is not None else 0
    side_access_dist = (
        1 + max(0, eff_target_obj.left_blocking_radius, eff_target_obj.right_blocking_radius)
        if (eff_target_obj is not None and eff_target_obj.side_access and p.y == msg.y)
        else 0
    )
    if outcome.is_default_trans:
        if cheb_dist > max(2, target_use_dist, side_access_dist):
            return
    else:
        is_animal_use = not used_floor_target and (
            is_animal_target(ctx.transition_index, cur_obj, target_obj) or outcome.move != 0
        )
        if not is_animal_use:
            eff_actor_obj = (
                ctx.world_objects.get(p.mounted_object_id) if used_mount_actor else actor_obj
            )
            actor_use_dist = eff_actor_obj.use_distance if eff_actor_obj is not None else 0
            if cheb_dist > max(2, actor_use_dist, target_use_dist, side_access_dist):
                return

    new_actor_obj = ctx.world_objects.get(outcome.new_actor) if outcome.new_actor > 0 else None
    new_actor_is_mount = new_actor_obj is not None and can_mount_object(
        new_actor_obj, allow_permanent=True
    )
    if new_actor_is_mount and not used_mount_actor and p.mounted_object_id > 0:
        ctx.system_hints.append((p.entity_id, "你已处于骑乘状态，请先下马或栓好当前坐骑"))
        return

    new_t_obj = ctx.world_objects.get(outcome.new_target) if outcome.new_target > 0 else None
    use_coord = coord
    use_tile = tile
    # Guard empty-tile placement (blocked or trapping) and in-place blocking builds
    if cur_obj == 0 and not used_floor_target and new_t_obj is not None and not new_t_obj.floor:
        traps = new_t_obj.blocks_walking and would_trap_player(
            msg.x, msg.y, new_t_obj, ctx.local_players
        )
        if traps or is_tile_blocked(msg.x, msg.y, ctx.local_tiles, ctx.world_objects):
            alt_coord, deny_hint = find_guarded_adjacent_empty_placement(
                ctx, msg.x, msg.y, p, new_t_obj, False
            )
            if alt_coord is not None:
                use_coord = alt_coord
                use_tile = ctx.local_tiles.get(alt_coord, TileSnapshot(object_id=0))
            else:
                if deny_hint or traps:
                    ctx.system_hints.append(
                        (
                            p.entity_id,
                            deny_hint or "该放置物体会阻挡你或附近玩家，请先后退一格再放置",
                        )
                    )
                return
    elif (
        new_t_obj is not None
        and new_t_obj.blocks_walking
        and not new_t_obj.floor
        and (outcome.new_target != cur_obj or used_floor_target)
        and would_trap_player(msg.x, msg.y, new_t_obj, ctx.local_players)
    ):
        ctx.system_hints.append((p.entity_id, "该建造物体会阻挡你或附近玩家，请先后退一格再操作"))
        return

    biome_deny = check_biome_requirement(ctx, use_coord[0], use_coord[1], use_tile, new_t_obj)
    if biome_deny is not None:
        ctx.system_hints.append((p.entity_id, biome_deny))
        return

    if used_floor_target:
        new_floor_id = outcome.new_target if (new_t_obj and new_t_obj.floor) else 0
        new_obj_id = 0 if (new_t_obj and new_t_obj.floor) else outcome.new_target
        old_t_src = use_tile.floor_id
        floor_decay_eta = (
            auto_decay_eta(new_floor_id, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
            if new_floor_id > 0
            else 0
        )
    elif new_t_obj is not None and new_t_obj.floor:
        if use_tile.floor_id != 0 or (
            cur_obj == 0
            and is_tile_blocked(use_coord[0], use_coord[1], ctx.local_tiles, ctx.world_objects)
        ):
            return
        new_floor_id = outcome.new_target
        new_obj_id = 0
        old_t_src = cur_obj
        floor_decay_eta = auto_decay_eta(
            new_floor_id, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds
        )
    else:
        new_floor_id = use_tile.floor_id
        new_obj_id = outcome.new_target
        old_t_src = cur_obj
        floor_decay_eta = 0

    src_actor_id = p.mounted_object_id if used_mount_actor else p.held_object_id
    eff_actor_pre = ctx.world_objects.get(src_actor_id) if src_actor_id > 0 else None
    if should_reject_container_shrink(
        use_tile=use_tile,
        actor_obj=eff_actor_pre,
        src_actor_id=src_actor_id,
        new_actor_id=outcome.new_actor,
        new_actor_obj=new_actor_obj,
        new_obj_id=new_obj_id,
        new_target_obj=new_t_obj,
        used_floor_target=used_floor_target,
    ):
        ctx.system_hints.append((p.entity_id, "容器内仍有物品，请先取出后再进行该操作"))
        return
    hw_ok, hw_cost = check_hungry_work_cost(ctx, p, new_actor_obj, new_t_obj)
    if not hw_ok:
        return
    (
        src_actor_c_ids,
        src_actor_c_etas,
        src_actor_sub_ids,
        src_actor_sub_etas,
        src_actor_meta,
        _,
        src_actor_stretch,
    ) = extract_use_actor_state(p, used_mount_actor)

    # Same-side container retention (preserving 2-level nested sub-containers)
    kept_t_ids, kept_t_etas, kept_t_sub_ids, kept_t_sub_etas, t_ov_entries = (
        transform_container_contents_with_subs(
            ctx.world_objects,
            old_t_src,
            new_obj_id,
            use_tile.contained_ids,
            use_tile.contained_decay_etas_ms,
            use_tile.contained_sub_ids,
            use_tile.contained_sub_etas_ms,
            ctx.now_ms,
        )
    )
    kept_h_ids, kept_h_etas, kept_h_sub_ids, kept_h_sub_etas, h_ov_entries = (
        transform_container_contents_with_subs(
            ctx.world_objects,
            src_actor_id,
            outcome.new_actor,
            src_actor_c_ids,
            src_actor_c_etas,
            src_actor_sub_ids,
            src_actor_sub_etas,
            ctx.now_ms,
        )
    )

    # Cross-end container migration (actor <-> tile) before spilling to ground
    prev_t_len = len(kept_t_ids)
    prev_h_len = len(kept_h_ids)
    kept_t_ids, kept_t_etas, kept_t_sub_ids, kept_t_sub_etas, h_overflow = (
        absorb_overflow_into_container_with_subs(
            world_objects=ctx.world_objects,
            dest_obj_id=new_obj_id,
            dest_ids=kept_t_ids,
            dest_etas=kept_t_etas,
            dest_sub_ids=kept_t_sub_ids,
            dest_sub_etas=kept_t_sub_etas,
            incoming_overflow=h_ov_entries,
            now_ms=ctx.now_ms,
        )
    )
    kept_h_ids, kept_h_etas, kept_h_sub_ids, kept_h_sub_etas, t_overflow = (
        absorb_overflow_into_container_with_subs(
            world_objects=ctx.world_objects,
            dest_obj_id=outcome.new_actor,
            dest_ids=kept_h_ids,
            dest_etas=kept_h_etas,
            dest_sub_ids=kept_h_sub_ids,
            dest_sub_etas=kept_h_sub_etas,
            incoming_overflow=t_ov_entries,
            now_ms=ctx.now_ms,
        )
    )
    norm_t_sub_ids, norm_t_sub_etas = normalize_sub_contents(kept_t_sub_ids, kept_t_sub_etas)
    norm_h_sub_ids, norm_h_sub_etas = normalize_sub_contents(kept_h_sub_ids, kept_h_sub_etas)
    held_moved_to_tile = len(kept_t_ids) > prev_t_len
    tile_moved_to_held = len(kept_h_ids) > prev_h_len

    new_actor_meta, new_tile_meta = resolve_cross_end_metadata(
        world_objects=ctx.world_objects,
        old_actor=src_actor_id,
        new_actor=outcome.new_actor,
        old_target=old_t_src,
        new_target=new_obj_id,
        new_floor_id=new_floor_id,
        held_meta=src_actor_meta,
        tile_meta=use_tile.metadata_id,
        held_moved_to_tile=held_moved_to_tile,
        tile_moved_to_held=tile_moved_to_held,
    )

    route_to_mount = new_actor_is_mount or (used_mount_actor and outcome.new_actor == 0)
    tile_overflow = (*t_overflow, *h_overflow) if (route_to_mount and h_overflow) else t_overflow

    tile_changed = (
        used_floor_target
        or new_obj_id != use_tile.object_id
        or new_floor_id != use_tile.floor_id
        or outcome.move > 0
        or kept_t_ids != use_tile.contained_ids
        or norm_t_sub_ids != use_tile.contained_sub_ids
        or new_tile_meta != use_tile.metadata_id
        or bool(tile_overflow)
    )
    if tile_changed:
        new_stretch = 1.0 if new_obj_id != use_tile.object_id else use_tile.decay_time_stretch
        eta_ms = (
            use_tile.decay_eta_ms
            if (new_obj_id == use_tile.object_id and new_obj_id > 0 and use_tile.decay_eta_ms > 0)
            else auto_decay_eta(new_obj_id, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
        )
        ctx.local_tiles[use_coord] = TileSnapshot(
            object_id=new_obj_id,
            contained_ids=kept_t_ids,
            contained_decay_etas_ms=kept_t_etas,
            decay_eta_ms=eta_ms,
            metadata_id=new_tile_meta,
            decay_time_stretch=new_stretch,
            floor_id=new_floor_id,
            contained_sub_ids=norm_t_sub_ids,
            contained_sub_etas_ms=norm_t_sub_etas,
        )
        ctx.tile_changes.append(
            TileChangedDelta(
                use_coord[0],
                use_coord[1],
                new_obj_id,
                decay_eta_ms=eta_ms,
                decay_time_stretch=new_stretch,
                contained_ids=kept_t_ids,
                contained_decay_etas_ms=kept_t_etas,
                metadata_id=new_tile_meta,
                overflow_drops=tile_overflow,
                floor_id=new_floor_id,
                move_mode=outcome.move,
                desired_move_dist=outcome.desired_move_dist,
                floor_decay_eta_ms=floor_decay_eta,
                contained_sub_ids=norm_t_sub_ids,
                contained_sub_etas_ms=norm_t_sub_etas,
                actor_entity_id=p.entity_id,
            )
        )

    if new_t_obj is not None and new_t_obj.home_marker:
        ctx.home_changes.append(HomeChangedDelta(p.entity_id, use_coord[0], use_coord[1]))

    new_actor_eta = resolve_use_actor_decay_eta(
        ctx, p, use_tile, route_to_mount, used_mount_actor, old_t_src, new_obj_id, outcome.new_actor
    )
    new_actor_stretch = 1.0 if outcome.new_actor != src_actor_id else src_actor_stretch

    if route_to_mount:
        new_held_after = 0 if (not used_mount_actor and p.held_object_id > 0) else p.held_object_id
        new_speed = compute_effective_speed_mult(
            ctx.world_objects, dict(p.clothing_slots), outcome.new_actor, new_held_after
        )
        updated_p = msgspec.structs.replace(
            p,
            mounted_object_id=outcome.new_actor,
            mounted_contained_ids=kept_h_ids,
            mounted_contained_etas_ms=kept_h_etas,
            mounted_decay_eta_ms=new_actor_eta,
            mounted_metadata_id=new_actor_meta,
            mounted_decay_time_stretch=new_actor_stretch,
            mounted_contained_sub_ids=norm_h_sub_ids,
            mounted_contained_sub_etas_ms=norm_h_sub_etas,
            speed_mult=new_speed,
        )
        if not used_mount_actor and p.held_object_id > 0:
            updated_p = msgspec.structs.replace(
                updated_p,
                held_object_id=0,
                held_contained_ids=(),
                held_contained_etas_ms=(),
                held_decay_eta_ms=0,
                held_decay_time_stretch=1.0,
                held_metadata_id=0,
                held_contained_sub_ids=(),
                held_contained_sub_etas_ms=(),
            )
            ctx.held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
        ctx.local_players[p.entity_id] = updated_p
        ctx.mount_changes.append(
            MountChangedDelta(
                entity_id=p.entity_id,
                new_mounted_object_id=outcome.new_actor,
                new_speed_mult=new_speed,
                new_mounted_contained_ids=kept_h_ids,
                new_mounted_contained_etas_ms=kept_h_etas,
                new_mounted_decay_eta_ms=new_actor_eta,
                new_mounted_metadata_id=new_actor_meta,
                new_mounted_decay_time_stretch=new_actor_stretch,
                mounted_contained_sub_ids=norm_h_sub_ids,
                mounted_contained_sub_etas_ms=norm_h_sub_etas,
            )
        )
    else:
        updated_p = p
        if used_mount_actor:
            new_speed = compute_effective_speed_mult(
                ctx.world_objects, dict(p.clothing_slots), 0, outcome.new_actor
            )
            updated_p = msgspec.structs.replace(
                updated_p,
                mounted_object_id=0,
                mounted_contained_ids=(),
                mounted_contained_etas_ms=(),
                mounted_decay_eta_ms=0,
                mounted_metadata_id=0,
                mounted_decay_time_stretch=1.0,
                mounted_contained_sub_ids=(),
                mounted_contained_sub_etas_ms=(),
                speed_mult=new_speed,
            )
            ctx.mount_changes.append(MountChangedDelta(p.entity_id, 0, new_speed))
        held_changed = (
            used_mount_actor
            or outcome.new_actor != p.held_object_id
            or kept_h_ids != p.held_contained_ids
            or norm_h_sub_ids != p.held_contained_sub_ids
            or new_actor_meta != p.held_metadata_id
            or bool(h_overflow)
        )
        if held_changed:
            new_held_speed = compute_effective_speed_mult(
                ctx.world_objects,
                dict(updated_p.clothing_slots),
                updated_p.mounted_object_id,
                held_object_id=outcome.new_actor,
            )
            ctx.local_players[p.entity_id] = msgspec.structs.replace(
                updated_p,
                held_object_id=outcome.new_actor,
                held_contained_ids=kept_h_ids,
                held_contained_etas_ms=kept_h_etas,
                held_decay_eta_ms=new_actor_eta,
                held_decay_time_stretch=new_actor_stretch,
                held_metadata_id=new_actor_meta,
                held_contained_sub_ids=norm_h_sub_ids,
                held_contained_sub_etas_ms=norm_h_sub_etas,
                speed_mult=new_held_speed,
            )
            ctx.held_changes.append(
                HeldChangedDelta(
                    p.entity_id,
                    outcome.new_actor,
                    kept_h_ids,
                    kept_h_etas,
                    new_held_decay_eta_ms=new_actor_eta,
                    new_held_decay_time_stretch=new_actor_stretch,
                    overflow_drops=h_overflow,
                    held_metadata_id=new_actor_meta,
                    new_held_contained_sub_ids=norm_h_sub_ids,
                    new_held_contained_sub_etas_ms=norm_h_sub_etas,
                )
            )
    if hw_cost > 0:
        apply_hungry_work_cost(
            ctx, p.entity_id, hw_cost, use_coord, outcome.new_target or outcome.new_actor
        )
    ctx.audit_events.append(
        AuditEventDelta(
            "tile_use", ctx.now_ms, p.entity_id, use_coord[0], use_coord[1], outcome.new_target
        )
    )
