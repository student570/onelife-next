"""PvP weapon combat handler for step_kernel `use` actions."""

from __future__ import annotations

import msgspec
from onelife_schema import ServerObjectDef, TileAction

from onelife_server.core._r5_helpers import resolve_pvp_metadata
from onelife_server.core.containers import (
    compute_effective_speed_mult,
    transform_container_contents_with_subs,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_helpers import (
    DEFAULT_INTERACT_DISTANCE,
    auto_decay_eta,
    effective_deadly_distance,
    find_adjacent_empty_placement,
    has_wall_between,
    is_single_or_last_use,
    normalize_sub_contents,
    would_trap_player,
)
from onelife_server.core.step_types import (
    AuditEventDelta,
    CombatInjuryDelta,
    HeldChangedDelta,
    PlayerSnapshot,
    StepContext,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.transition_engine import DEFAULT_ACTION_AGE, evaluate_transition

_NON_LETHAL_WEAPON_IDS: frozenset[int] = frozenset({2407})
_PVP_HIT_IMMUNITY_MS: int = 3_000
_BLOODY_WEAPON_MAP: dict[int, int] = {
    560: 750,  # Knife -> Bloody Knife
    3047: 3048,  # War Sword -> Bloody War Sword
}


def find_guarded_adjacent_empty_placement(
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
            if cand_dist > DEFAULT_INTERACT_DISTANCE:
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


def _is_non_lethal_weapon(actor_obj: ServerObjectDef) -> bool:
    lower_name = actor_obj.base_name.lower()
    return (
        actor_obj.id in _NON_LETHAL_WEAPON_IDS
        or "snowball" in lower_name
        or "tattoo needle" in lower_name
    )


def _place_pvp_projectile_drop(
    ctx: StepContext,
    p: PlayerSnapshot,
    target_x: int,
    target_y: int,
    drop_oid: int,
    *,
    metadata_id: int = 0,
) -> None:
    """Safely drop a PvP transition projectile (e.g. Arrow 148) without overwriting objects."""
    drop_obj = ctx.world_objects.get(drop_oid)
    if drop_obj is None or drop_obj.permanent or drop_obj.floor:
        return
    coord = (target_x, target_y)
    tile = ctx.local_tiles.get(coord, TileSnapshot(object_id=0))
    drop_coord: tuple[int, int] | None = None
    if tile.object_id == 0 and not is_tile_blocked(
        target_x, target_y, ctx.local_tiles, ctx.world_objects
    ):
        deny_hint = (
            ctx.property_guard.check_tile_action(
                p.entity_id, "drop", target_x, target_y, ctx.local_tiles
            )
            if ctx.property_guard is not None
            else None
        )
        if deny_hint is None:
            drop_coord = coord
    if drop_coord is None:
        for dy in (0, 1, -1):
            for dx in (0, 1, -1):
                if dx == 0 and dy == 0:
                    continue
                cand = (target_x + dx, target_y + dy)
                cand_tile = ctx.local_tiles.get(cand, TileSnapshot(object_id=0))
                if (
                    cand_tile.object_id != 0
                    or is_tile_blocked(cand[0], cand[1], ctx.local_tiles, ctx.world_objects)
                    or would_trap_player(cand[0], cand[1], drop_obj, ctx.local_players)
                    or has_wall_between(
                        target_x, target_y, cand[0], cand[1], ctx.local_tiles, ctx.world_objects
                    )
                ):
                    continue
                if ctx.property_guard is not None:
                    deny_hint = ctx.property_guard.check_tile_action(
                        p.entity_id, "drop", cand[0], cand[1], ctx.local_tiles
                    )
                    if deny_hint is not None:
                        continue
                drop_coord = cand
                break
            if drop_coord is not None:
                break
    if drop_coord is None:
        return
    drop_tile = ctx.local_tiles.get(drop_coord, TileSnapshot(object_id=0))
    drop_eta = auto_decay_eta(drop_oid, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
    ctx.local_tiles[drop_coord] = TileSnapshot(
        object_id=drop_oid,
        decay_eta_ms=drop_eta,
        metadata_id=metadata_id,
        decay_time_stretch=1.0,
        floor_id=drop_tile.floor_id,
    )
    ctx.tile_changes.append(
        TileChangedDelta(
            drop_coord[0],
            drop_coord[1],
            drop_oid,
            decay_eta_ms=drop_eta,
            decay_time_stretch=1.0,
            metadata_id=metadata_id,
            floor_id=drop_tile.floor_id,
            actor_entity_id=p.entity_id,
        )
    )


def try_pvp_attack(
    ctx: StepContext,
    p: PlayerSnapshot,
    msg: TileAction,
    actor_obj: ServerObjectDef | None,
    cheb_dist: int,
) -> bool:
    """Attempt a PvP weapon attack against another player at `(msg.x, msg.y)`."""
    if ctx.transition_index is None or ctx.world_bundle is None:
        return False
    if not (
        p.held_object_id > 0
        and actor_obj is not None
        and effective_deadly_distance(actor_obj) > 0
        and not _is_non_lethal_weapon(actor_obj)
        and p.age >= DEFAULT_ACTION_AGE
        and cheb_dist <= effective_deadly_distance(actor_obj)
    ):
        return False

    pvp_victim = next(
        (
            o
            for o in ctx.local_players.values()
            if o.entity_id != p.entity_id
            and o.x == msg.x
            and o.y == msg.y
            and o.carried_by_entity_id == 0
            and o.age >= DEFAULT_ACTION_AGE
            and o.hazard_immune_until_ms <= ctx.now_ms
            and o.disconnected_at_ms <= 0
        ),
        None,
    )
    if pvp_victim is None:
        return False

    pvp_outcome = evaluate_transition(
        ctx.transition_index,
        ctx.world_bundle,
        actor_id=p.held_object_id,
        target_id=0,
        rng=ctx.sim_rng,
        player_age=p.age,
        last_use_actor=is_single_or_last_use(actor_obj),
        last_use_target=False,
        allow_person_target=True,
    )
    if pvp_outcome.blocked_by_age:
        return False
    if pvp_outcome.matched:
        new_actor = pvp_outcome.new_actor
        new_target = pvp_outcome.new_target
    elif actor_obj.deadly_distance == 1:
        # Legitimate melee deadly weapons without an explicit (actor, 0) rule (e.g. 3047:War Sword)
        new_actor = p.held_object_id
        new_target = 0
    else:
        return False

    bloody_id = _BLOODY_WEAPON_MAP.get(p.held_object_id)
    if bloody_id is not None and bloody_id in ctx.world_objects and new_actor == p.held_object_id:
        new_actor = bloody_id

    (
        kept_h_ids,
        kept_h_etas,
        kept_h_sub_ids,
        kept_h_sub_etas,
        h_ov_pvp,
    ) = transform_container_contents_with_subs(
        ctx.world_objects,
        p.held_object_id,
        new_actor,
        p.held_contained_ids,
        p.held_contained_etas_ms,
        p.held_contained_sub_ids,
        p.held_contained_sub_etas_ms,
        ctx.now_ms,
    )
    norm_h_sub_ids, norm_h_sub_etas = normalize_sub_contents(kept_h_sub_ids, kept_h_sub_etas)
    new_actor_eta = (
        p.held_decay_eta_ms
        if (new_actor == p.held_object_id and new_actor > 0 and p.held_decay_eta_ms > 0)
        else auto_decay_eta(new_actor, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)
    )
    new_actor_stretch = 1.0 if new_actor != p.held_object_id else p.held_decay_time_stretch
    new_held_meta, wound_meta = resolve_pvp_metadata(
        ctx.world_objects, new_actor, new_target, p.held_metadata_id
    )
    new_speed = compute_effective_speed_mult(
        ctx.world_objects, dict(p.clothing_slots), p.mounted_object_id, held_object_id=new_actor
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
    if (
        new_actor != p.held_object_id
        or kept_h_ids != p.held_contained_ids
        or new_held_meta != p.held_metadata_id
        or bool(h_ov_pvp)
    ):
        ctx.held_changes.append(
            HeldChangedDelta(
                p.entity_id,
                new_actor,
                kept_h_ids,
                kept_h_etas,
                new_held_decay_eta_ms=new_actor_eta,
                new_held_decay_time_stretch=new_actor_stretch,
                overflow_drops=h_ov_pvp,
                held_metadata_id=new_held_meta,
                new_held_contained_sub_ids=norm_h_sub_ids,
                new_held_contained_sub_etas_ms=norm_h_sub_etas,
            )
        )
    if new_target > 0:
        _place_pvp_projectile_drop(ctx, p, msg.x, msg.y, new_target, metadata_id=wound_meta)
    ctx.local_players[pvp_victim.entity_id] = msgspec.structs.replace(
        pvp_victim,
        hazard_immune_until_ms=max(
            pvp_victim.hazard_immune_until_ms, ctx.now_ms + _PVP_HIT_IMMUNITY_MS
        ),
    )
    ctx.combat_injuries.append(
        CombatInjuryDelta(
            attacker_entity_id=p.entity_id,
            victim_entity_id=pvp_victim.entity_id,
            weapon_object_id=p.held_object_id,
            wound_object_id=new_target,
            x=msg.x,
            y=msg.y,
            metadata_id=wound_meta,
        )
    )
    weapon_label = actor_obj.base_name or "武器"
    ctx.system_hints.append((p.entity_id, f"你使用 {weapon_label} 击中了目标玩家"))
    ctx.system_hints.append((pvp_victim.entity_id, "你受到武器攻击正在流血，请尽快包扎！"))
    ctx.audit_events.append(
        AuditEventDelta(
            "pvp_attack",
            ctx.now_ms,
            p.entity_id,
            msg.x,
            msg.y,
            p.held_object_id,
        )
    )
    return True
