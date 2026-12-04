"""Held-food eat, ground-food eat, and player feed action handlers for step_kernel."""

from __future__ import annotations

import msgspec
from onelife_schema import TileAction

from onelife_server.core.containers import (
    compute_effective_speed_mult,
    transform_container_contents_with_subs,
)
from onelife_server.core.physiology import evaluate_eat
from onelife_server.core.step_eat_contained import try_eat_contained_on_ground
from onelife_server.core.step_helpers import (
    auto_decay_eta,
    consume_held_food_id,
    has_wall_between,
    normalize_sub_contents,
)
from onelife_server.core.step_types import (
    AuditEventDelta,
    FoodChangedDelta,
    HeldChangedDelta,
    PlayerSnapshot,
    StepContext,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.transition_engine import DEFAULT_ACTION_AGE


def handle_eat_held(ctx: StepContext, p: PlayerSnapshot) -> None:
    """Handle eating the player's currently held food item."""
    food_obj = ctx.world_objects.get(p.held_object_id)
    if food_obj is None or food_obj.food_value <= 0:
        return
    eat_res = evaluate_eat(
        food_obj,
        current_food=p.food,
        max_food=p.max_food,
        yum_bonus=p.yum_bonus,
        eaten_food_ids=p.eaten_food_ids,
        craving_id=p.craving_id,
        yum_chain=p.yum_chain,
    )
    if not eat_res.ate:
        return
    new_held, blocked_drops = consume_held_food_id(
        p.held_object_id,
        ctx.transition_index,
        ctx.world_bundle,
        ctx.sim_rng,
        p.age,
        now_ms=ctx.now_ms,
        epoch_seconds=ctx.epoch_seconds,
    )
    (
        kept_h_ids,
        kept_h_etas,
        kept_h_sub_ids,
        kept_h_sub_etas,
        h_overflow,
    ) = transform_container_contents_with_subs(
        ctx.world_objects,
        p.held_object_id,
        new_held,
        p.held_contained_ids,
        p.held_contained_etas_ms,
        p.held_contained_sub_ids,
        p.held_contained_sub_etas_ms,
        ctx.now_ms,
    )
    norm_h_sub_ids, norm_h_sub_etas = normalize_sub_contents(kept_h_sub_ids, kept_h_sub_etas)
    if blocked_drops:
        h_overflow = (*h_overflow, *blocked_drops)
    held_changed = new_held != p.held_object_id or bool(h_overflow)
    new_held_eta = (
        auto_decay_eta(new_held, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
        if held_changed
        else p.held_decay_eta_ms
    )
    new_held_stretch = 1.0 if held_changed else p.held_decay_time_stretch
    new_held_meta = 0 if held_changed else p.held_metadata_id
    new_craving = 0 if eat_res.satisfied_craving else p.craving_id
    new_speed = compute_effective_speed_mult(
        ctx.world_objects, dict(p.clothing_slots), p.mounted_object_id, held_object_id=new_held
    )
    ctx.local_players[p.entity_id] = msgspec.structs.replace(
        p,
        held_object_id=new_held,
        held_contained_ids=kept_h_ids,
        held_contained_etas_ms=kept_h_etas,
        held_decay_eta_ms=new_held_eta,
        held_decay_time_stretch=new_held_stretch,
        held_metadata_id=new_held_meta,
        held_contained_sub_ids=norm_h_sub_ids,
        held_contained_sub_etas_ms=norm_h_sub_etas,
        food=eat_res.new_food,
        yum_bonus=eat_res.new_yum_bonus,
        eaten_food_ids=eat_res.new_eaten_food_ids,
        craving_id=new_craving,
        yum_chain=eat_res.new_yum_chain,
        speed_mult=new_speed,
    )
    if new_held != p.held_object_id or h_overflow:
        ctx.held_changes.append(
            HeldChangedDelta(
                p.entity_id,
                new_held,
                kept_h_ids,
                kept_h_etas,
                new_held_decay_eta_ms=new_held_eta,
                new_held_decay_time_stretch=1.0,
                overflow_drops=h_overflow,
                held_metadata_id=0,
                new_held_contained_sub_ids=norm_h_sub_ids,
                new_held_contained_sub_etas_ms=norm_h_sub_etas,
            )
        )
    ctx.food_changes.append(
        FoodChangedDelta(
            p.entity_id,
            eat_res.new_food,
            eat_res.new_yum_bonus,
            food_obj.id,
            eat_res.new_eaten_food_ids,
            alcohol_value=food_obj.alcohol,
            satisfied_craving=eat_res.satisfied_craving,
            new_yum_chain=eat_res.new_yum_chain,
        )
    )
    ctx.audit_events.append(
        AuditEventDelta("player_eat", ctx.now_ms, p.entity_id, p.x, p.y, food_obj.id)
    )


def handle_eat_ground(
    ctx: StepContext,
    p: PlayerSnapshot,
    msg: TileAction,
    coord: tuple[int, int],
    tile: TileSnapshot,
    is_side_access: bool,
) -> None:
    """Handle eating a food object directly from an adjacent ground tile."""
    cur_obj = tile.object_id
    if ctx.property_guard is not None:
        deny_hint = ctx.property_guard.check_tile_action(
            p.entity_id, "pickup", msg.x, msg.y, ctx.local_tiles
        )
        if deny_hint is not None:
            ctx.system_hints.append((p.entity_id, deny_hint))
            return
    food_obj = ctx.world_objects.get(cur_obj)
    if food_obj is None or (is_side_access and p.y != msg.y):
        return
    if food_obj.food_value <= 0:
        try_eat_contained_on_ground(ctx, p, msg, coord, tile, food_obj)
        return
    eat_res = evaluate_eat(
        food_obj,
        current_food=p.food,
        max_food=p.max_food,
        yum_bonus=p.yum_bonus,
        eaten_food_ids=p.eaten_food_ids,
        craving_id=p.craving_id,
        yum_chain=p.yum_chain,
    )
    if not eat_res.ate:
        return
    new_ground_oid, blocked_drops = consume_held_food_id(
        cur_obj,
        ctx.transition_index,
        ctx.world_bundle,
        ctx.sim_rng,
        p.age,
        now_ms=ctx.now_ms,
        epoch_seconds=ctx.epoch_seconds,
    )
    if new_ground_oid == 0 and blocked_drops:
        new_ground_oid = blocked_drops[0][0]
    if food_obj.permanent and new_ground_oid == 0:
        return
    (
        kept_t_ids,
        kept_t_etas,
        kept_t_sub_ids,
        kept_t_sub_etas,
        t_overflow,
    ) = transform_container_contents_with_subs(
        ctx.world_objects,
        cur_obj,
        new_ground_oid,
        tile.contained_ids,
        tile.contained_decay_etas_ms,
        tile.contained_sub_ids,
        tile.contained_sub_etas_ms,
        ctx.now_ms,
    )
    norm_t_sub_ids, norm_t_sub_etas = normalize_sub_contents(kept_t_sub_ids, kept_t_sub_etas)
    new_ground_eta = auto_decay_eta(
        new_ground_oid, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds
    )
    new_ground_meta = tile.metadata_id if new_ground_oid > 0 else 0
    ctx.local_tiles[coord] = TileSnapshot(
        object_id=new_ground_oid,
        contained_ids=kept_t_ids,
        contained_decay_etas_ms=kept_t_etas,
        decay_eta_ms=new_ground_eta,
        metadata_id=new_ground_meta,
        decay_time_stretch=1.0,
        floor_id=tile.floor_id,
        contained_sub_ids=norm_t_sub_ids,
        contained_sub_etas_ms=norm_t_sub_etas,
    )
    ctx.tile_changes.append(
        TileChangedDelta(
            msg.x,
            msg.y,
            new_ground_oid,
            decay_eta_ms=new_ground_eta,
            decay_time_stretch=1.0,
            contained_ids=kept_t_ids,
            contained_decay_etas_ms=kept_t_etas,
            metadata_id=new_ground_meta,
            overflow_drops=t_overflow,
            floor_id=tile.floor_id,
            contained_sub_ids=norm_t_sub_ids,
            contained_sub_etas_ms=norm_t_sub_etas,
            actor_entity_id=p.entity_id,
        )
    )
    new_craving = 0 if eat_res.satisfied_craving else p.craving_id
    ctx.local_players[p.entity_id] = msgspec.structs.replace(
        p,
        food=eat_res.new_food,
        yum_bonus=eat_res.new_yum_bonus,
        eaten_food_ids=eat_res.new_eaten_food_ids,
        craving_id=new_craving,
        yum_chain=eat_res.new_yum_chain,
    )
    ctx.food_changes.append(
        FoodChangedDelta(
            p.entity_id,
            eat_res.new_food,
            eat_res.new_yum_bonus,
            food_obj.id,
            eat_res.new_eaten_food_ids,
            alcohol_value=food_obj.alcohol,
            satisfied_craving=eat_res.satisfied_craving,
            new_yum_chain=eat_res.new_yum_chain,
        )
    )
    ctx.audit_events.append(
        AuditEventDelta("player_eat_ground", ctx.now_ms, p.entity_id, msg.x, msg.y, food_obj.id)
    )


def handle_feed(ctx: StepContext, p: PlayerSnapshot, msg: TileAction) -> None:
    """Handle feeding a held food item to a carried baby or nearby hungry player."""
    food_obj = ctx.world_objects.get(p.held_object_id)
    if food_obj is None or food_obj.food_value <= 0:
        return
    candidates = [
        o
        for o in ctx.local_players.values()
        if o.entity_id != p.entity_id
        and o.disconnected_at_ms <= 0
        and o.food < o.max_food
        and (
            (p.held_player_id > 0 and o.entity_id == p.held_player_id)
            or (
                o.x == msg.x
                and o.y == msg.y
                and (
                    (o.x, o.y) == (p.x, p.y)
                    or not has_wall_between(p.x, p.y, o.x, o.y, ctx.local_tiles, ctx.world_objects)
                )
            )
        )
    ]
    if not candidates:
        return
    held_pid = p.held_player_id
    candidates.sort(
        key=lambda o: (
            0
            if (held_pid > 0 and o.entity_id == held_pid)
            else (1 if o.age < DEFAULT_ACTION_AGE else 2),
            o.food / max(1, o.max_food),
            o.entity_id,
        )
    )
    recipient = candidates[0]
    eat_res = evaluate_eat(
        food_obj,
        current_food=recipient.food,
        max_food=recipient.max_food,
        yum_bonus=recipient.yum_bonus,
        eaten_food_ids=recipient.eaten_food_ids,
        craving_id=recipient.craving_id,
        yum_chain=recipient.yum_chain,
    )
    if not eat_res.ate:
        return
    new_held, blocked_drops = consume_held_food_id(
        p.held_object_id,
        ctx.transition_index,
        ctx.world_bundle,
        ctx.sim_rng,
        p.age,
        now_ms=ctx.now_ms,
        epoch_seconds=ctx.epoch_seconds,
    )
    (
        kept_h_ids,
        kept_h_etas,
        kept_h_sub_ids,
        kept_h_sub_etas,
        h_overflow,
    ) = transform_container_contents_with_subs(
        ctx.world_objects,
        p.held_object_id,
        new_held,
        p.held_contained_ids,
        p.held_contained_etas_ms,
        p.held_contained_sub_ids,
        p.held_contained_sub_etas_ms,
        ctx.now_ms,
    )
    norm_h_sub_ids, norm_h_sub_etas = normalize_sub_contents(kept_h_sub_ids, kept_h_sub_etas)
    if blocked_drops:
        h_overflow = (*h_overflow, *blocked_drops)
    held_changed = new_held != p.held_object_id or bool(h_overflow)
    new_held_eta = (
        auto_decay_eta(new_held, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
        if held_changed
        else p.held_decay_eta_ms
    )
    new_held_stretch = 1.0 if held_changed else p.held_decay_time_stretch
    new_held_meta = 0 if held_changed else p.held_metadata_id
    new_speed = compute_effective_speed_mult(
        ctx.world_objects, dict(p.clothing_slots), p.mounted_object_id, held_object_id=new_held
    )
    ctx.local_players[p.entity_id] = msgspec.structs.replace(
        p,
        held_object_id=new_held,
        held_contained_ids=kept_h_ids,
        held_contained_etas_ms=kept_h_etas,
        held_decay_eta_ms=new_held_eta,
        held_decay_time_stretch=new_held_stretch,
        held_metadata_id=new_held_meta,
        held_contained_sub_ids=norm_h_sub_ids,
        held_contained_sub_etas_ms=norm_h_sub_etas,
        speed_mult=new_speed,
    )
    ctx.local_players[recipient.entity_id] = msgspec.structs.replace(
        recipient,
        food=eat_res.new_food,
        yum_bonus=eat_res.new_yum_bonus,
        eaten_food_ids=eat_res.new_eaten_food_ids,
        craving_id=(0 if eat_res.satisfied_craving else recipient.craving_id),
        yum_chain=eat_res.new_yum_chain,
    )
    if new_held != p.held_object_id or h_overflow:
        ctx.held_changes.append(
            HeldChangedDelta(
                p.entity_id,
                new_held,
                kept_h_ids,
                kept_h_etas,
                new_held_decay_eta_ms=new_held_eta,
                new_held_decay_time_stretch=1.0,
                overflow_drops=h_overflow,
                held_metadata_id=0,
                new_held_contained_sub_ids=norm_h_sub_ids,
                new_held_contained_sub_etas_ms=norm_h_sub_etas,
            )
        )
    ctx.food_changes.append(
        FoodChangedDelta(
            recipient.entity_id,
            eat_res.new_food,
            eat_res.new_yum_bonus,
            food_obj.id,
            eat_res.new_eaten_food_ids,
            alcohol_value=food_obj.alcohol,
            satisfied_craving=eat_res.satisfied_craving,
            new_yum_chain=eat_res.new_yum_chain,
        )
    )
    ctx.audit_events.append(
        AuditEventDelta(
            "player_feed",
            ctx.now_ms,
            p.entity_id,
            recipient.x,
            recipient.y,
            food_obj.id,
        )
    )
