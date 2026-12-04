"""Functional Core for Phase 2A/2B commands (Move/Pickup/Drop/Use/Eat/Feed/Container/Wear/Mount)."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping

from onelife_schema import PlayerMove, ServerObjectDef, ServerWorldBundle, TileAction

from onelife_server.core.step_drop_actions import handle_drop_baby, handle_drop_object
from onelife_server.core.step_food_actions import handle_eat_ground, handle_eat_held, handle_feed
from onelife_server.core.step_helpers import (
    absorb_overflow_into_container_with_subs,
    auto_decay_eta,
    consume_held_food_id,
    find_adjacent_empty_placement,
    has_wall_between,
    is_single_or_last_use,
    is_wall_tile,
    normalize_sub_contents,
    resolve_cross_end_metadata,
    tile_floor_speed_mult,
    would_trap_player,
)
from onelife_server.core.step_movement import handle_player_move
from onelife_server.core.step_pickup_swap import handle_pickup, handle_swap
from onelife_server.core.step_types import (
    DEFAULT_EPOCH_SECONDS,
    AuditEventDelta,
    CarryChangedDelta,
    ClothingChangedDelta,
    CombatInjuryDelta,
    FoodChangedDelta,
    HeldChangedDelta,
    HomeChangedDelta,
    MountChangedDelta,
    MoveDelta,
    OverflowDropEntry,
    PlayerSnapshot,
    PropertyAccessGuard,
    SimInputCommand,
    StepContext,
    StepDeltas,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.step_use_actions import handle_use
from onelife_server.core.transition_engine import DEFAULT_ACTION_AGE, TransitionIndex

_CONTAINER_ACTIONS = frozenset(
    ("put", "take", "put_worn", "take_worn", "take_mounted", "wear", "unwear", "mount", "dismount")
)
_SELF_ONLY_ACTIONS = frozenset(("eat", "wear", "unwear", "put_worn", "take_worn"))
_SIDE_ACCESS_ACTIONS = frozenset(("pickup", "swap", "put", "take", "mount", "use"))
_GUARDED_TILE_ACTIONS = frozenset(("pickup", "swap", "drop", "use", "mount", "dismount"))


def evaluate_tick_commands(
    *,
    commands: tuple[SimInputCommand, ...],
    players: Mapping[int, PlayerSnapshot],
    tiles: Mapping[tuple[int, int], TileSnapshot],
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    transition_index: TransitionIndex | None = None,
    world_bundle: ServerWorldBundle | None = None,
    rng: random.Random | None = None,
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
    property_guard: PropertyAccessGuard | None = None,
    var_serial_counters: dict[int, int] | None = None,
    tile_biome_fn: Callable[[int, int], int | None] | None = None,
) -> StepDeltas:
    """Purely evaluate a tick batch of input commands into immutable StateDeltas."""
    ctx = StepContext(
        players=players,
        tiles=tiles,
        world_objects=world_objects,
        now_ms=now_ms,
        transition_index=transition_index,
        world_bundle=world_bundle,
        sim_rng=rng if rng is not None else random.Random(0),  # noqa: S311
        epoch_seconds=epoch_seconds,
        property_guard=property_guard,
        var_serial_counters=var_serial_counters,
        tile_biome_fn=tile_biome_fn,
    )

    for cmd_seq, cmd in enumerate(commands):
        p = ctx.local_players.get(cmd.entity_id)
        if p is None:
            continue

        msg = cmd.msg
        if isinstance(msg, PlayerMove):
            handle_player_move(ctx, cmd_seq, p, msg)
            continue

        if not isinstance(msg, TileAction):
            continue
        if p.carried_by_entity_id > 0:
            continue

        coord = (msg.x, msg.y)
        tile = ctx.local_tiles.get(coord, TileSnapshot(object_id=0))
        cur_obj = tile.object_id
        target_obj_pre = world_objects.get(cur_obj) if cur_obj > 0 else None
        is_side_access = target_obj_pre is not None and bool(
            getattr(target_obj_pre, "side_access", False)
        )

        max_dist = 2
        if msg.action == "use":
            if p.held_object_id in world_objects:
                held_pre = world_objects[p.held_object_id]
                max_dist = max(max_dist, held_pre.use_distance, held_pre.deadly_distance)
            if target_obj_pre is not None:
                max_dist = max(max_dist, target_obj_pre.use_distance)
        if is_side_access and target_obj_pre is not None and p.y == msg.y:
            max_dist = max(
                max_dist,
                1
                + max(
                    0,
                    target_obj_pre.left_blocking_radius,
                    target_obj_pre.right_blocking_radius,
                ),
            )
        cheb_dist = max(abs(msg.x - p.x), abs(msg.y - p.y))
        if msg.action not in _SELF_ONLY_ACTIONS:
            if cheb_dist > max_dist:
                continue
            if is_side_access and msg.action in _SIDE_ACCESS_ACTIONS and p.y != msg.y:
                continue
            if cheb_dist >= 1 and has_wall_between(
                p.x, p.y, msg.x, msg.y, ctx.local_tiles, world_objects
            ):
                continue
        if (
            property_guard is not None
            and msg.action in _GUARDED_TILE_ACTIONS
            and not (msg.action == "drop" and p.held_player_id > 0 and (msg.x, msg.y) == (p.x, p.y))
        ):
            deny_hint = property_guard.check_tile_action(
                p.entity_id, msg.action, msg.x, msg.y, ctx.local_tiles
            )
            if deny_hint is not None:
                ctx.system_hints.append((p.entity_id, deny_hint))
                continue

        if msg.action == "pickup" and p.held_object_id == 0 and p.held_player_id == 0:
            handle_pickup(ctx, cmd_seq, p, msg, coord, tile)
        elif (
            msg.action == "swap" and p.held_object_id > 0 and p.held_player_id == 0 and cur_obj > 0
        ):
            handle_swap(ctx, p, msg, coord, tile)
        elif msg.action == "drop" and p.held_player_id > 0:
            handle_drop_baby(ctx, cmd_seq, p, msg)
        elif msg.action == "drop" and p.held_object_id > 0:
            handle_drop_object(ctx, p, msg, coord, tile)
        elif msg.action in _CONTAINER_ACTIONS:
            from onelife_server.core.container_actions import apply_container_wear_mount_action

            apply_container_wear_mount_action(
                msg=msg,
                p=p,
                coord=coord,
                tile=tile,
                world_objects=world_objects,
                now_ms=now_ms,
                auto_decay_eta_fn=lambda oid: auto_decay_eta(
                    oid, now_ms, transition_index, epoch_seconds
                ),
                local_players=ctx.local_players,
                local_tiles=ctx.local_tiles,
                tile_changes=ctx.tile_changes,
                held_changes=ctx.held_changes,
                clothing_changes=ctx.clothing_changes,
                mount_changes=ctx.mount_changes,
                audit_events=ctx.audit_events,
                property_guard=property_guard,
                system_hints=ctx.system_hints,
                transition_index=transition_index,
                world_bundle=world_bundle,
                sim_rng=ctx.sim_rng,
            )
        elif msg.action == "use" and transition_index is not None and world_bundle is not None:
            handle_use(ctx, p, msg, coord, tile, cheb_dist)
        elif msg.action == "eat" and p.held_object_id > 0 and p.age >= DEFAULT_ACTION_AGE:
            handle_eat_held(ctx, p)
        elif (
            msg.action == "eat"
            and p.held_object_id == 0
            and p.held_player_id == 0
            and p.age >= DEFAULT_ACTION_AGE
            and cur_obj > 0
            and cheb_dist <= 1
        ):
            if cheb_dist >= 1 and has_wall_between(
                p.x, p.y, msg.x, msg.y, ctx.local_tiles, world_objects
            ):
                continue
            handle_eat_ground(ctx, p, msg, coord, tile, is_side_access)
        elif msg.action == "feed" and p.held_object_id > 0 and p.age >= DEFAULT_ACTION_AGE:
            handle_feed(ctx, p, msg)

    return ctx.to_deltas()


__all__ = [
    "DEFAULT_EPOCH_SECONDS",
    "AuditEventDelta",
    "CarryChangedDelta",
    "ClothingChangedDelta",
    "CombatInjuryDelta",
    "FoodChangedDelta",
    "HeldChangedDelta",
    "HomeChangedDelta",
    "MountChangedDelta",
    "MoveDelta",
    "OverflowDropEntry",
    "PlayerSnapshot",
    "PropertyAccessGuard",
    "SimInputCommand",
    "StepDeltas",
    "TileChangedDelta",
    "TileSnapshot",
    "absorb_overflow_into_container_with_subs",
    "auto_decay_eta",
    "consume_held_food_id",
    "evaluate_tick_commands",
    "find_adjacent_empty_placement",
    "has_wall_between",
    "is_single_or_last_use",
    "is_wall_tile",
    "normalize_sub_contents",
    "resolve_cross_end_metadata",
    "tile_floor_speed_mult",
    "would_trap_player",
]
