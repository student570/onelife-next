"""Functional Core for Phase 2A/2B commands (Move/Pickup/Drop/Use/Eat/Feed/Container/Wear/Mount)."""

from __future__ import annotations

import random
from collections.abc import Mapping

import msgspec
from onelife_schema import ClientMsg, PlayerMove, ServerObjectDef, ServerWorldBundle, TileAction

from onelife_server.core.containers import transform_container_contents
from onelife_server.core.movement import (
    is_tile_blocked,
    iter_line_steps,
    validate_player_move,
)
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
    held_decay_time_stretch: float = 1.0
    clothing_slots: tuple[tuple[str, int], ...] = ()
    mounted_object_id: int = 0
    mounted_contained_ids: tuple[int, ...] = ()
    mounted_contained_etas_ms: tuple[int, ...] = ()
    mounted_decay_eta_ms: int = 0
    mounted_metadata_id: int = 0
    speed_mult: float = 1.0
    social_speed_bonus: float = 0.0
    last_move_ms: int = 0
    move_budget_tiles: float = 8.0
    craving_id: int = 0
    held_player_id: int = 0
    carried_by_entity_id: int = 0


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
    move_mode: int = 0
    desired_move_dist: int = 0


class HeldChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_held_object_id: int
    new_held_contained_ids: tuple[int, ...] = ()
    new_held_contained_etas_ms: tuple[int, ...] = ()
    new_held_decay_eta_ms: int = 0
    new_held_decay_time_stretch: float = 1.0
    overflow_drops: tuple[tuple[int, int], ...] = ()


class FoodChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_food: int
    new_yum_bonus: int
    last_ate_id: int
    new_eaten_food_ids: frozenset[int]
    alcohol_value: int = 0


class ClothingChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_clothing_slots: tuple[tuple[str, int], ...]
    new_speed_mult: float


class MountChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_mounted_object_id: int
    new_speed_mult: float
    new_mounted_contained_ids: tuple[int, ...] = ()
    new_mounted_contained_etas_ms: tuple[int, ...] = ()
    new_mounted_decay_eta_ms: int = 0
    new_mounted_metadata_id: int = 0


class HomeChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    home_x: int
    home_y: int


class CarryChangedDelta(msgspec.Struct, frozen=True):
    carrier_entity_id: int
    baby_entity_id: int
    carrying: bool
    drop_x: int = 0
    drop_y: int = 0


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
    home_changes: tuple[HomeChangedDelta, ...] = ()
    carry_changes: tuple[CarryChangedDelta, ...] = ()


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


def _is_single_or_last_use(obj: ServerObjectDef | None) -> bool:
    return obj is not None and obj.num_uses <= 1 and not obj.is_use_dummy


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
    home_changes: list[HomeChangedDelta] = []
    carry_changes: list[CarryChangedDelta] = []

    for cmd in commands:
        p = local_players.get(cmd.entity_id)
        if p is None:
            continue

        msg = cmd.msg
        if isinstance(msg, PlayerMove):
            if p.carried_by_entity_id > 0:
                continue
            path_steps = iter_line_steps(p.x, p.y, msg.target_x, msg.target_y)
            if any(is_tile_blocked(sx, sy, local_tiles, world_objects) for sx, sy in path_steps):
                continue
            cur_tile = local_tiles.get((p.x, p.y))
            floor_mult = 1.0
            if cur_tile is not None:
                if (
                    cur_tile.floor_id > 0
                    and (fl_obj := world_objects.get(cur_tile.floor_id)) is not None
                ):
                    floor_mult = max(0.5, fl_obj.speed_mult)
                elif (
                    cur_tile.object_id > 0
                    and (road_obj := world_objects.get(cur_tile.object_id)) is not None
                    and road_obj.road_parent_id >= 0
                ):
                    floor_mult = max(floor_mult, road_obj.speed_mult)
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
                age=p.age,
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
                if p.held_player_id > 0 and (baby := local_players.get(p.held_player_id)):
                    local_players[baby.entity_id] = msgspec.structs.replace(
                        baby,
                        x=mv_res.new_x,
                        y=mv_res.new_y,
                        facing=mv_res.new_facing,
                    )
                    moves.append(
                        MoveDelta(
                            baby.entity_id,
                            mv_res.new_x,
                            mv_res.new_y,
                            mv_res.new_facing,
                            baby.move_budget_tiles,
                            now_ms,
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

        if msg.action == "pickup" and p.held_object_id == 0 and p.held_player_id == 0:
            if p.age < DEFAULT_ACTION_AGE:
                continue
            # Check for picking up a baby (< 3 years old) standing on the target tile
            baby_target = next(
                (
                    o
                    for o in local_players.values()
                    if o.entity_id != p.entity_id
                    and o.x == msg.x
                    and o.y == msg.y
                    and o.age < DEFAULT_ACTION_AGE
                    and o.carried_by_entity_id == 0
                ),
                None,
            )
            if baby_target is not None and cur_obj == 0:
                local_players[p.entity_id] = msgspec.structs.replace(
                    p, held_player_id=baby_target.entity_id
                )
                local_players[baby_target.entity_id] = msgspec.structs.replace(
                    baby_target,
                    carried_by_entity_id=p.entity_id,
                    x=p.x,
                    y=p.y,
                )
                carry_changes.append(
                    CarryChangedDelta(p.entity_id, baby_target.entity_id, True, p.x, p.y)
                )
                audit_events.append(
                    AuditEventDelta("baby_pickup", now_ms, p.entity_id, msg.x, msg.y, 0)
                )
                continue

            if cur_obj > 0:
                if not can_pickup_ground_object(cur_obj, p.age, world_objects):
                    continue
                held_eta = (
                    tile.decay_eta_ms
                    if tile.decay_eta_ms > 0
                    else _auto_decay_eta(cur_obj, now_ms, transition_index, epoch_seconds)
                )
                local_tiles[coord] = TileSnapshot(
                    object_id=0, metadata_id=tile.metadata_id, floor_id=tile.floor_id
                )
                local_players[p.entity_id] = msgspec.structs.replace(
                    p,
                    held_object_id=cur_obj,
                    held_contained_ids=tile.contained_ids,
                    held_contained_etas_ms=tile.contained_decay_etas_ms,
                    held_decay_eta_ms=held_eta,
                    held_decay_time_stretch=tile.decay_time_stretch,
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
                        held_eta,
                        tile.decay_time_stretch,
                    )
                )
                audit_events.append(
                    AuditEventDelta("tile_pickup", now_ms, p.entity_id, msg.x, msg.y, cur_obj)
                )
            elif tile.floor_id > 0 and can_pickup_ground_object(
                tile.floor_id, p.age, world_objects
            ):
                picked_floor = tile.floor_id
                held_eta = _auto_decay_eta(picked_floor, now_ms, transition_index, epoch_seconds)
                local_tiles[coord] = TileSnapshot(
                    object_id=0, metadata_id=tile.metadata_id, floor_id=0
                )
                local_players[p.entity_id] = msgspec.structs.replace(
                    p,
                    held_object_id=picked_floor,
                    held_contained_ids=(),
                    held_contained_etas_ms=(),
                    held_decay_eta_ms=held_eta,
                )
                tile_changes.append(
                    TileChangedDelta(
                        msg.x,
                        msg.y,
                        0,
                        decay_eta_ms=0,
                        metadata_id=tile.metadata_id,
                        floor_id=0,
                    )
                )
                held_changes.append(
                    HeldChangedDelta(p.entity_id, picked_floor, new_held_decay_eta_ms=held_eta)
                )
                audit_events.append(
                    AuditEventDelta(
                        "floor_pickup", now_ms, p.entity_id, msg.x, msg.y, picked_floor
                    )
                )

        elif msg.action == "swap" and p.held_object_id > 0 and cur_obj > 0:
            if p.age < DEFAULT_ACTION_AGE or not can_pickup_ground_object(
                cur_obj, p.age, world_objects
            ):
                continue
            old_held = p.held_object_id
            old_eta = (
                p.held_decay_eta_ms
                if p.held_decay_eta_ms > 0
                else _auto_decay_eta(old_held, now_ms, transition_index, epoch_seconds)
            )
            new_held_eta = (
                tile.decay_eta_ms
                if tile.decay_eta_ms > 0
                else _auto_decay_eta(cur_obj, now_ms, transition_index, epoch_seconds)
            )
            local_tiles[coord] = TileSnapshot(
                object_id=old_held,
                contained_ids=p.held_contained_ids,
                contained_decay_etas_ms=p.held_contained_etas_ms,
                decay_eta_ms=old_eta,
                metadata_id=tile.metadata_id,
                decay_time_stretch=p.held_decay_time_stretch,
                floor_id=tile.floor_id,
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=cur_obj,
                held_contained_ids=tile.contained_ids,
                held_contained_etas_ms=tile.contained_decay_etas_ms,
                held_decay_eta_ms=new_held_eta,
                held_decay_time_stretch=tile.decay_time_stretch,
            )
            tile_changes.append(
                TileChangedDelta(
                    msg.x,
                    msg.y,
                    old_held,
                    decay_eta_ms=old_eta,
                    decay_time_stretch=p.held_decay_time_stretch,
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
                    new_held_eta,
                    tile.decay_time_stretch,
                )
            )
            audit_events.append(
                AuditEventDelta("tile_swap", now_ms, p.entity_id, msg.x, msg.y, cur_obj)
            )

        elif msg.action == "drop" and p.held_player_id > 0:
            baby = local_players.get(p.held_player_id)
            local_players[p.entity_id] = msgspec.structs.replace(p, held_player_id=0)
            if baby is not None:
                local_players[baby.entity_id] = msgspec.structs.replace(
                    baby, carried_by_entity_id=0, x=msg.x, y=msg.y
                )
                carry_changes.append(
                    CarryChangedDelta(p.entity_id, baby.entity_id, False, msg.x, msg.y)
                )
                audit_events.append(
                    AuditEventDelta("baby_drop", now_ms, p.entity_id, msg.x, msg.y, 0)
                )

        elif msg.action == "drop" and p.held_object_id > 0:
            dropped_id = p.held_object_id
            dropped_obj = world_objects.get(dropped_id)
            # Floor objects place onto TileState.floor_id rather than object_id when floor is empty
            if (
                dropped_obj is not None
                and dropped_obj.floor
                and tile.floor_id == 0
                and tile.object_id == 0
            ):
                local_tiles[coord] = TileSnapshot(
                    object_id=tile.object_id,
                    contained_ids=tile.contained_ids,
                    contained_decay_etas_ms=tile.contained_decay_etas_ms,
                    decay_eta_ms=tile.decay_eta_ms,
                    metadata_id=tile.metadata_id,
                    decay_time_stretch=tile.decay_time_stretch,
                    floor_id=dropped_id,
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
                        msg.x,
                        msg.y,
                        tile.object_id,
                        decay_eta_ms=tile.decay_eta_ms,
                        decay_time_stretch=tile.decay_time_stretch,
                        contained_ids=tile.contained_ids,
                        contained_decay_etas_ms=tile.contained_decay_etas_ms,
                        metadata_id=tile.metadata_id,
                        floor_id=dropped_id,
                    )
                )
                held_changes.append(HeldChangedDelta(p.entity_id, 0))
                audit_events.append(
                    AuditEventDelta("floor_place", now_ms, p.entity_id, msg.x, msg.y, dropped_id)
                )
                continue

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
                decay_time_stretch=p.held_decay_time_stretch,
                floor_id=drop_tile.floor_id,
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=0,
                held_contained_ids=(),
                held_contained_etas_ms=(),
                held_decay_eta_ms=0,
                held_decay_time_stretch=1.0,
            )
            tile_changes.append(
                TileChangedDelta(
                    drop_coord[0],
                    drop_coord[1],
                    dropped_id,
                    decay_eta_ms=eta_ms,
                    decay_time_stretch=p.held_decay_time_stretch,
                    contained_ids=p.held_contained_ids,
                    contained_decay_etas_ms=p.held_contained_etas_ms,
                    metadata_id=drop_tile.metadata_id,
                    floor_id=drop_tile.floor_id,
                )
            )
            held_changes.append(HeldChangedDelta(p.entity_id, 0))
            if dropped_obj is not None and dropped_obj.home_marker:
                home_changes.append(HomeChangedDelta(p.entity_id, drop_coord[0], drop_coord[1]))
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
            actor_obj = world_objects.get(p.held_object_id)
            target_obj = world_objects.get(cur_obj)
            used_floor_target = False
            outcome = evaluate_transition(
                transition_index,
                world_bundle,
                actor_id=p.held_object_id,
                target_id=cur_obj,
                rng=sim_rng,
                player_age=p.age,
                last_use_actor=_is_single_or_last_use(actor_obj),
                last_use_target=_is_single_or_last_use(target_obj),
            )
            if not outcome.matched and cur_obj == 0 and tile.floor_id > 0:
                floor_obj = world_objects.get(tile.floor_id)
                outcome = evaluate_transition(
                    transition_index,
                    world_bundle,
                    actor_id=p.held_object_id,
                    target_id=tile.floor_id,
                    rng=sim_rng,
                    player_age=p.age,
                    last_use_actor=_is_single_or_last_use(actor_obj),
                    last_use_target=_is_single_or_last_use(floor_obj),
                )
                used_floor_target = outcome.matched
            if not outcome.matched:
                continue

            new_t_obj = world_objects.get(outcome.new_target) if outcome.new_target > 0 else None
            if used_floor_target:
                new_floor_id = outcome.new_target if (new_t_obj and new_t_obj.floor) else 0
                new_obj_id = 0 if (new_t_obj and new_t_obj.floor) else outcome.new_target
                eta_ms = _auto_decay_eta(new_obj_id, now_ms, transition_index, epoch_seconds)
                local_tiles[coord] = TileSnapshot(
                    object_id=new_obj_id,
                    contained_ids=tile.contained_ids,
                    contained_decay_etas_ms=tile.contained_decay_etas_ms,
                    decay_eta_ms=eta_ms,
                    metadata_id=tile.metadata_id,
                    decay_time_stretch=tile.decay_time_stretch,
                    floor_id=new_floor_id,
                )
                tile_changes.append(
                    TileChangedDelta(
                        msg.x,
                        msg.y,
                        new_obj_id,
                        decay_eta_ms=eta_ms,
                        decay_time_stretch=tile.decay_time_stretch,
                        contained_ids=tile.contained_ids,
                        contained_decay_etas_ms=tile.contained_decay_etas_ms,
                        metadata_id=tile.metadata_id,
                        floor_id=new_floor_id,
                    )
                )
            elif outcome.new_target != cur_obj or outcome.move > 0:
                if new_t_obj is not None and new_t_obj.floor:
                    _, _, fl_overflow = transform_container_contents(
                        world_objects,
                        cur_obj,
                        0,
                        tile.contained_ids,
                        tile.contained_decay_etas_ms,
                        now_ms,
                    )
                    local_tiles[coord] = TileSnapshot(
                        object_id=0,
                        contained_ids=(),
                        contained_decay_etas_ms=(),
                        decay_eta_ms=0,
                        metadata_id=tile.metadata_id,
                        decay_time_stretch=tile.decay_time_stretch,
                        floor_id=outcome.new_target,
                    )
                    tile_changes.append(
                        TileChangedDelta(
                            msg.x,
                            msg.y,
                            0,
                            decay_eta_ms=0,
                            decay_time_stretch=tile.decay_time_stretch,
                            metadata_id=tile.metadata_id,
                            overflow_drops=fl_overflow,
                            floor_id=outcome.new_target,
                        )
                    )
                else:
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
                            move_mode=outcome.move,
                            desired_move_dist=outcome.desired_move_dist,
                        )
                    )
            if new_t_obj is not None and new_t_obj.home_marker:
                home_changes.append(HomeChangedDelta(p.entity_id, msg.x, msg.y))
            if outcome.new_actor != p.held_object_id:
                kept_h_ids, kept_h_etas, h_overflow = transform_container_contents(
                    world_objects,
                    p.held_object_id,
                    outcome.new_actor,
                    p.held_contained_ids,
                    p.held_contained_etas_ms,
                    now_ms,
                )
                new_actor_eta = _auto_decay_eta(
                    outcome.new_actor, now_ms, transition_index, epoch_seconds
                )
                local_players[p.entity_id] = msgspec.structs.replace(
                    p,
                    held_object_id=outcome.new_actor,
                    held_contained_ids=kept_h_ids,
                    held_contained_etas_ms=kept_h_etas,
                    held_decay_eta_ms=new_actor_eta,
                )
                held_changes.append(
                    HeldChangedDelta(
                        p.entity_id,
                        outcome.new_actor,
                        kept_h_ids,
                        kept_h_etas,
                        new_held_decay_eta_ms=new_actor_eta,
                        overflow_drops=h_overflow,
                    )
                )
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
                craving_id=p.craving_id,
            )
            if not eat_res.ate:
                continue
            new_held = _consume_held_food_id(
                p.held_object_id, transition_index, world_bundle, sim_rng, p.age
            )
            kept_h_ids, kept_h_etas, h_overflow = transform_container_contents(
                world_objects,
                p.held_object_id,
                new_held,
                p.held_contained_ids,
                p.held_contained_etas_ms,
                now_ms,
            )
            new_held_eta = _auto_decay_eta(new_held, now_ms, transition_index, epoch_seconds)
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=new_held,
                held_contained_ids=kept_h_ids,
                held_contained_etas_ms=kept_h_etas,
                held_decay_eta_ms=new_held_eta,
                food=eat_res.new_food,
                yum_bonus=eat_res.new_yum_bonus,
                eaten_food_ids=eat_res.new_eaten_food_ids,
            )
            if new_held != p.held_object_id or h_overflow:
                held_changes.append(
                    HeldChangedDelta(
                        p.entity_id,
                        new_held,
                        kept_h_ids,
                        kept_h_etas,
                        new_held_decay_eta_ms=new_held_eta,
                        overflow_drops=h_overflow,
                    )
                )
            food_changes.append(
                FoodChangedDelta(
                    p.entity_id,
                    eat_res.new_food,
                    eat_res.new_yum_bonus,
                    food_obj.id,
                    eat_res.new_eaten_food_ids,
                    alcohol_value=food_obj.alcohol,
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
                craving_id=recipient.craving_id,
            )
            if not eat_res.ate:
                continue
            new_held = _consume_held_food_id(
                p.held_object_id, transition_index, world_bundle, sim_rng, p.age
            )
            kept_h_ids, kept_h_etas, h_overflow = transform_container_contents(
                world_objects,
                p.held_object_id,
                new_held,
                p.held_contained_ids,
                p.held_contained_etas_ms,
                now_ms,
            )
            new_held_eta = _auto_decay_eta(new_held, now_ms, transition_index, epoch_seconds)
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=new_held,
                held_contained_ids=kept_h_ids,
                held_contained_etas_ms=kept_h_etas,
                held_decay_eta_ms=new_held_eta,
            )
            local_players[recipient.entity_id] = msgspec.structs.replace(
                recipient,
                food=eat_res.new_food,
                yum_bonus=eat_res.new_yum_bonus,
                eaten_food_ids=eat_res.new_eaten_food_ids,
            )
            if new_held != p.held_object_id or h_overflow:
                held_changes.append(
                    HeldChangedDelta(
                        p.entity_id,
                        new_held,
                        kept_h_ids,
                        kept_h_etas,
                        new_held_decay_eta_ms=new_held_eta,
                        overflow_drops=h_overflow,
                    )
                )
            food_changes.append(
                FoodChangedDelta(
                    recipient.entity_id,
                    eat_res.new_food,
                    eat_res.new_yum_bonus,
                    food_obj.id,
                    eat_res.new_eaten_food_ids,
                    alcohol_value=food_obj.alcohol,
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
        home_changes=tuple(home_changes),
        carry_changes=tuple(carry_changes),
    )
