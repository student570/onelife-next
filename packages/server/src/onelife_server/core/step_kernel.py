"""Functional Core for Phase 2A/2B commands (Move/Pickup/Drop/Use/Eat/Feed/Container/Wear/Mount)."""

from __future__ import annotations

import random
from collections.abc import Mapping

import msgspec
from onelife_schema import ClientMsg, PlayerMove, ServerObjectDef, ServerWorldBundle, TileAction

from onelife_server.core.containers import transform_container_contents
from onelife_server.core.movement import validate_player_move
from onelife_server.core.physiology import evaluate_eat
from onelife_server.core.transition_engine import (
    DEFAULT_ACTION_AGE,
    TransitionIndex,
    can_pickup_ground_object,
    evaluate_transition,
    lookup_auto_decay,
)
from onelife_server.world.timing_wheel import DEFAULT_EPOCH_SECONDS, compute_decay_duration_ms


class TileSnapshot(msgspec.Struct, frozen=True):
    object_id: int
    contained_ids: tuple[int, ...] = ()
    contained_decay_etas_ms: tuple[int, ...] = ()
    decay_eta_ms: int = 0
    metadata_id: int = 0
    decay_time_stretch: float = 1.0
    floor_id: int = 0


class PlayerSnapshot(msgspec.Struct, frozen=True):
    entity_id: int
    x: int
    y: int
    facing: int
    held_object_id: int
    age: float = 20.0
    food: int = 18
    max_food: int = 18
    yum_bonus: int = 0
    eaten_food_ids: frozenset[int] = frozenset()
    held_contained_ids: tuple[int, ...] = ()
    held_contained_etas_ms: tuple[int, ...] = ()
    held_decay_eta_ms: int = 0
    clothing_slots: tuple[tuple[str, int], ...] = ()
    mounted_object_id: int = 0
    speed_mult: float = 1.0
    social_speed_bonus: float = 0.0
    last_move_ms: int = 0
    move_budget_tiles: float = 8.0


class SimInputCommand(msgspec.Struct, frozen=True):
    session_id: int
    entity_id: int
    msg: ClientMsg


class MoveDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_x: int
    new_y: int
    new_facing: int
    new_move_budget_tiles: float = 8.0
    new_last_move_ms: int = 0


class TileChangedDelta(msgspec.Struct, frozen=True):
    x: int
    y: int
    new_object_id: int
    decay_eta_ms: int = 0
    decay_time_stretch: float = 1.0
    contained_ids: tuple[int, ...] = ()
    contained_decay_etas_ms: tuple[int, ...] = ()
    metadata_id: int = 0
    overflow_drops: tuple[tuple[int, int], ...] = ()
    floor_id: int = 0


class HeldChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_held_object_id: int
    new_held_contained_ids: tuple[int, ...] = ()
    new_held_contained_etas_ms: tuple[int, ...] = ()
    new_held_decay_eta_ms: int = 0


class FoodChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_food: int
    new_yum_bonus: int
    last_ate_id: int
    new_eaten_food_ids: frozenset[int]


class ClothingChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_clothing_slots: tuple[tuple[str, int], ...]
    new_speed_mult: float


class MountChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_mounted_object_id: int
    new_speed_mult: float


class AuditEventDelta(msgspec.Struct, frozen=True):
    event_type: str
    ts_ms: int
    entity_id: int
    x: int
    y: int
    object_id: int


class StepDeltas(msgspec.Struct, frozen=True):
    moves: tuple[MoveDelta, ...]
    tile_changes: tuple[TileChangedDelta, ...]
    held_changes: tuple[HeldChangedDelta, ...]
    food_changes: tuple[FoodChangedDelta, ...]
    clothing_changes: tuple[ClothingChangedDelta, ...]
    mount_changes: tuple[MountChangedDelta, ...]
    audit_events: tuple[AuditEventDelta, ...]


def _auto_decay_eta(
    obj_id: int,
    now_ms: int,
    transition_index: TransitionIndex | None,
    epoch_seconds: int,
) -> int:
    if obj_id <= 0 or transition_index is None:
        return 0
    rule = lookup_auto_decay(transition_index, obj_id)
    if rule is None:
        return 0
    dur = compute_decay_duration_ms(rule, epoch_seconds=epoch_seconds)
    return (now_ms + dur) if dur > 0 else 0


def _consume_held_food_id(
    held_id: int,
    transition_index: TransitionIndex | None,
    world_bundle: ServerWorldBundle | None,
    rng: random.Random,
    age: float,
) -> int:
    if transition_index is not None and world_bundle is not None:
        outcome = evaluate_transition(
            transition_index,
            world_bundle,
            actor_id=held_id,
            target_id=-1,
            rng=rng,
            player_age=age,
        )
        if outcome.matched and outcome.new_target == 0:
            return outcome.new_actor
    return 0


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
) -> StepDeltas:
    """Purely evaluate a tick batch of input commands into immutable StateDeltas."""
    local_players = dict(players)
    local_tiles = dict(tiles)
    sim_rng = rng if rng is not None else random.Random(0)  # noqa: S311

    moves: list[MoveDelta] = []
    tile_changes: list[TileChangedDelta] = []
    held_changes: list[HeldChangedDelta] = []
    food_changes: list[FoodChangedDelta] = []
    clothing_changes: list[ClothingChangedDelta] = []
    mount_changes: list[MountChangedDelta] = []
    audit_events: list[AuditEventDelta] = []

    for cmd in commands:
        p = local_players.get(cmd.entity_id)
        if p is None:
            continue

        msg = cmd.msg
        if isinstance(msg, PlayerMove):
            tgt_tile = local_tiles.get((msg.target_x, msg.target_y))
            if (
                tgt_tile is not None
                and tgt_tile.object_id > 0
                and (t_obj := world_objects.get(tgt_tile.object_id)) is not None
                and t_obj.blocks_walking
            ):
                continue
            cur_tile = local_tiles.get((p.x, p.y))
            floor_mult = 1.0
            if (
                cur_tile is not None
                and cur_tile.floor_id > 0
                and (fl_obj := world_objects.get(cur_tile.floor_id)) is not None
            ):
                floor_mult = max(0.5, fl_obj.speed_mult)
            mv_res = validate_player_move(
                cur_x=p.x,
                cur_y=p.y,
                cur_facing=p.facing,
                target_x=msg.target_x,
                target_y=msg.target_y,
                now_ms=now_ms,
                speed_mult=p.speed_mult * floor_mult,
                social_speed_bonus=p.social_speed_bonus,
                last_move_ms=p.last_move_ms,
                move_budget_tiles=p.move_budget_tiles,
            )
            if mv_res.allowed:
                local_players[p.entity_id] = msgspec.structs.replace(
                    p,
                    x=mv_res.new_x,
                    y=mv_res.new_y,
                    facing=mv_res.new_facing,
                    move_budget_tiles=mv_res.new_budget_tiles,
                    last_move_ms=mv_res.new_last_move_ms,
                )
                moves.append(
                    MoveDelta(
                        p.entity_id,
                        mv_res.new_x,
                        mv_res.new_y,
                        mv_res.new_facing,
                        mv_res.new_budget_tiles,
                        mv_res.new_last_move_ms,
                    )
                )
            continue

        if not isinstance(msg, TileAction):
            continue
        max_dist = 2
        if msg.action == "use" and p.held_object_id in world_objects:
            max_dist = max(2, world_objects[p.held_object_id].use_distance)
        if msg.action not in ("eat", "wear", "unwear") and (
            abs(msg.x - p.x) > max_dist or abs(msg.y - p.y) > max_dist
        ):
            continue
        coord = (msg.x, msg.y)
        tile = local_tiles.get(coord, TileSnapshot(object_id=0))
        cur_obj = tile.object_id

        if msg.action == "pickup" and p.held_object_id == 0 and cur_obj > 0:
            if not can_pickup_ground_object(cur_obj, p.age, world_objects):
                continue
            local_tiles[coord] = TileSnapshot(
                object_id=0, metadata_id=tile.metadata_id, floor_id=tile.floor_id
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=cur_obj,
                held_contained_ids=tile.contained_ids,
                held_contained_etas_ms=tile.contained_decay_etas_ms,
                held_decay_eta_ms=tile.decay_eta_ms,
            )
            tile_changes.append(
                TileChangedDelta(
                    msg.x,
                    msg.y,
                    0,
                    decay_eta_ms=0,
                    metadata_id=tile.metadata_id,
                    floor_id=tile.floor_id,
                )
            )
            held_changes.append(
                HeldChangedDelta(
                    p.entity_id,
                    cur_obj,
                    tile.contained_ids,
                    tile.contained_decay_etas_ms,
                    tile.decay_eta_ms,
                )
            )
            audit_events.append(
                AuditEventDelta("tile_pickup", now_ms, p.entity_id, msg.x, msg.y, cur_obj)
            )

        elif msg.action == "swap" and p.held_object_id > 0 and cur_obj > 0:
            if not can_pickup_ground_object(cur_obj, p.age, world_objects):
                continue
            old_held = p.held_object_id
            old_eta = (
                p.held_decay_eta_ms
                if p.held_decay_eta_ms > 0
                else _auto_decay_eta(old_held, now_ms, transition_index, epoch_seconds)
            )
            local_tiles[coord] = TileSnapshot(
                object_id=old_held,
                contained_ids=p.held_contained_ids,
                contained_decay_etas_ms=p.held_contained_etas_ms,
                decay_eta_ms=old_eta,
                metadata_id=tile.metadata_id,
                floor_id=tile.floor_id,
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=cur_obj,
                held_contained_ids=tile.contained_ids,
                held_contained_etas_ms=tile.contained_decay_etas_ms,
                held_decay_eta_ms=tile.decay_eta_ms,
            )
            tile_changes.append(
                TileChangedDelta(
                    msg.x,
                    msg.y,
                    old_held,
                    decay_eta_ms=old_eta,
                    contained_ids=p.held_contained_ids,
                    contained_decay_etas_ms=p.held_contained_etas_ms,
                    metadata_id=tile.metadata_id,
                    floor_id=tile.floor_id,
                )
            )
            held_changes.append(
                HeldChangedDelta(
                    p.entity_id,
                    cur_obj,
                    tile.contained_ids,
                    tile.contained_decay_etas_ms,
                    tile.decay_eta_ms,
                )
            )
            audit_events.append(
                AuditEventDelta("tile_swap", now_ms, p.entity_id, msg.x, msg.y, cur_obj)
            )

        elif msg.action == "drop" and p.held_object_id > 0:
            drop_coord: tuple[int, int] | None = coord if cur_obj == 0 else None
            if drop_coord is None:
                for dy in (0, 1, -1):
                    for dx in (0, 1, -1):
                        cand = (msg.x + dx, msg.y + dy)
                        if local_tiles.get(cand, TileSnapshot(object_id=0)).object_id == 0:
                            drop_coord = cand
                            break
                    if drop_coord is not None:
                        break
            if drop_coord is None:
                continue
            drop_tile = local_tiles.get(drop_coord, TileSnapshot(object_id=0))
            dropped_id = p.held_object_id
            eta_ms = (
                p.held_decay_eta_ms
                if p.held_decay_eta_ms > 0
                else _auto_decay_eta(dropped_id, now_ms, transition_index, epoch_seconds)
            )
            local_tiles[drop_coord] = TileSnapshot(
                object_id=dropped_id,
                contained_ids=p.held_contained_ids,
                contained_decay_etas_ms=p.held_contained_etas_ms,
                decay_eta_ms=eta_ms,
                metadata_id=drop_tile.metadata_id,
                floor_id=drop_tile.floor_id,
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=0,
                held_contained_ids=(),
                held_contained_etas_ms=(),
                held_decay_eta_ms=0,
            )
            tile_changes.append(
                TileChangedDelta(
                    drop_coord[0],
                    drop_coord[1],
                    dropped_id,
                    decay_eta_ms=eta_ms,
                    contained_ids=p.held_contained_ids,
                    contained_decay_etas_ms=p.held_contained_etas_ms,
                    metadata_id=drop_tile.metadata_id,
                    floor_id=drop_tile.floor_id,
                )
            )
            held_changes.append(HeldChangedDelta(p.entity_id, 0))
            audit_events.append(
                AuditEventDelta(
                    "tile_drop", now_ms, p.entity_id, drop_coord[0], drop_coord[1], dropped_id
                )
            )

        elif msg.action in ("put", "take", "wear", "unwear", "mount", "dismount"):
            from onelife_server.core.container_actions import apply_container_wear_mount_action

            apply_container_wear_mount_action(
                msg=msg,
                p=p,
                coord=coord,
                tile=tile,
                world_objects=world_objects,
                now_ms=now_ms,
                auto_decay_eta_fn=lambda oid: _auto_decay_eta(
                    oid, now_ms, transition_index, epoch_seconds
                ),
                local_players=local_players,
                local_tiles=local_tiles,
                tile_changes=tile_changes,
                held_changes=held_changes,
                clothing_changes=clothing_changes,
                mount_changes=mount_changes,
                audit_events=audit_events,
            )

        elif msg.action == "use" and transition_index is not None and world_bundle is not None:
            outcome = evaluate_transition(
                transition_index,
                world_bundle,
                actor_id=p.held_object_id,
                target_id=cur_obj,
                rng=sim_rng,
                player_age=p.age,
            )
            if not outcome.matched:
                continue
            if outcome.new_target != cur_obj:
                eta_ms = _auto_decay_eta(
                    outcome.new_target, now_ms, transition_index, epoch_seconds
                )
                kept_ids, kept_etas, overflow = transform_container_contents(
                    world_objects,
                    cur_obj,
                    outcome.new_target,
                    tile.contained_ids,
                    tile.contained_decay_etas_ms,
                    now_ms,
                )
                local_tiles[coord] = TileSnapshot(
                    object_id=outcome.new_target,
                    contained_ids=kept_ids,
                    contained_decay_etas_ms=kept_etas,
                    decay_eta_ms=eta_ms,
                    metadata_id=tile.metadata_id,
                    decay_time_stretch=tile.decay_time_stretch,
                    floor_id=tile.floor_id,
                )
                tile_changes.append(
                    TileChangedDelta(
                        msg.x,
                        msg.y,
                        outcome.new_target,
                        decay_eta_ms=eta_ms,
                        decay_time_stretch=tile.decay_time_stretch,
                        contained_ids=kept_ids,
                        contained_decay_etas_ms=kept_etas,
                        metadata_id=tile.metadata_id,
                        overflow_drops=overflow,
                        floor_id=tile.floor_id,
                    )
                )
            if outcome.new_actor != p.held_object_id:
                local_players[p.entity_id] = msgspec.structs.replace(
                    p,
                    held_object_id=outcome.new_actor,
                    held_contained_ids=(),
                    held_contained_etas_ms=(),
                    held_decay_eta_ms=0,
                )
                held_changes.append(HeldChangedDelta(p.entity_id, outcome.new_actor))
            audit_events.append(
                AuditEventDelta("tile_use", now_ms, p.entity_id, msg.x, msg.y, outcome.new_target)
            )

        elif msg.action == "eat" and p.held_object_id > 0 and p.age >= DEFAULT_ACTION_AGE:
            food_obj = world_objects.get(p.held_object_id)
            if food_obj is None or food_obj.food_value <= 0:
                continue
            eat_res = evaluate_eat(
                food_obj,
                current_food=p.food,
                max_food=p.max_food,
                yum_bonus=p.yum_bonus,
                eaten_food_ids=p.eaten_food_ids,
            )
            if not eat_res.ate:
                continue
            new_held = _consume_held_food_id(
                p.held_object_id, transition_index, world_bundle, sim_rng, p.age
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=new_held,
                held_contained_ids=(),
                held_contained_etas_ms=(),
                held_decay_eta_ms=0,
                food=eat_res.new_food,
                yum_bonus=eat_res.new_yum_bonus,
                eaten_food_ids=eat_res.new_eaten_food_ids,
            )
            if new_held != p.held_object_id:
                held_changes.append(HeldChangedDelta(p.entity_id, new_held))
            food_changes.append(
                FoodChangedDelta(
                    p.entity_id,
                    eat_res.new_food,
                    eat_res.new_yum_bonus,
                    food_obj.id,
                    eat_res.new_eaten_food_ids,
                )
            )
            audit_events.append(
                AuditEventDelta("player_eat", now_ms, p.entity_id, p.x, p.y, food_obj.id)
            )

        elif msg.action == "feed" and p.held_object_id > 0 and p.age >= DEFAULT_ACTION_AGE:
            food_obj = world_objects.get(p.held_object_id)
            if food_obj is None or food_obj.food_value <= 0:
                continue
            recipient = next(
                (
                    o
                    for o in local_players.values()
                    if o.entity_id != p.entity_id and o.x == msg.x and o.y == msg.y
                ),
                None,
            )
            if recipient is None:
                continue
            eat_res = evaluate_eat(
                food_obj,
                current_food=recipient.food,
                max_food=recipient.max_food,
                yum_bonus=recipient.yum_bonus,
                eaten_food_ids=recipient.eaten_food_ids,
            )
            if not eat_res.ate:
                continue
            new_held = _consume_held_food_id(
                p.held_object_id, transition_index, world_bundle, sim_rng, p.age
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=new_held,
                held_contained_ids=(),
                held_contained_etas_ms=(),
                held_decay_eta_ms=0,
            )
            local_players[recipient.entity_id] = msgspec.structs.replace(
                recipient,
                food=eat_res.new_food,
                yum_bonus=eat_res.new_yum_bonus,
                eaten_food_ids=eat_res.new_eaten_food_ids,
            )
            if new_held != p.held_object_id:
                held_changes.append(HeldChangedDelta(p.entity_id, new_held))
            food_changes.append(
                FoodChangedDelta(
                    recipient.entity_id,
                    eat_res.new_food,
                    eat_res.new_yum_bonus,
                    food_obj.id,
                    eat_res.new_eaten_food_ids,
                )
            )
            audit_events.append(
                AuditEventDelta(
                    "player_feed",
                    now_ms,
                    recipient.entity_id,
                    recipient.x,
                    recipient.y,
                    food_obj.id,
                )
            )

    return StepDeltas(
        moves=tuple(moves),
        tile_changes=tuple(tile_changes),
        held_changes=tuple(held_changes),
        food_changes=tuple(food_changes),
        clothing_changes=tuple(clothing_changes),
        mount_changes=tuple(mount_changes),
        audit_events=tuple(audit_events),
    )
