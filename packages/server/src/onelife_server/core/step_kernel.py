"""Functional Core for Phase 2A/2B commands (Move/Pickup/Drop/Use/Eat/Feed/Container/Wear/Mount)."""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Mapping
from typing import Protocol

import msgspec
from onelife_schema import ClientMsg, PlayerMove, ServerObjectDef, ServerWorldBundle, TileAction

from onelife_server.core.containers import (
    stretch_eta_on_put,
    transform_container_contents_with_subs,
)
from onelife_server.core.movement import (
    is_path_blocked,
    is_path_blocked_by_gate,
    is_tile_blocked,
    iter_line_steps,
    validate_player_move,
)
from onelife_server.core.physiology import evaluate_eat
from onelife_server.core.transition_engine import (
    DEFAULT_ACTION_AGE,
    TransitionIndex,
    TransitionOutcome,
    can_pickup_ground_object,
    evaluate_transition,
    lookup_auto_decay,
)

DEFAULT_EPOCH_SECONDS: int = 3600
OverflowDropEntry = tuple[int, int, tuple[int, ...], tuple[int, ...]]


class TileSnapshot(msgspec.Struct, frozen=True):
    object_id: int
    contained_ids: tuple[int, ...] = ()
    contained_decay_etas_ms: tuple[int, ...] = ()
    decay_eta_ms: int = 0
    metadata_id: int = 0
    decay_time_stretch: float = 1.0
    floor_id: int = 0
    contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()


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
    held_metadata_id: int = 0
    clothing_decay_etas_ms: tuple[tuple[str, int], ...] = ()
    mounted_decay_time_stretch: float = 1.0
    clothing_contained_ids: tuple[tuple[str, tuple[int, ...]], ...] = ()
    clothing_contained_etas_ms: tuple[tuple[str, tuple[int, ...]], ...] = ()
    held_contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    held_contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()
    yum_chain: int = 0
    mounted_contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    mounted_contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()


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
    cmd_seq: int = 0


class TileChangedDelta(msgspec.Struct, frozen=True):
    x: int
    y: int
    new_object_id: int
    decay_eta_ms: int = 0
    decay_time_stretch: float = 1.0
    contained_ids: tuple[int, ...] = ()
    contained_decay_etas_ms: tuple[int, ...] = ()
    metadata_id: int = 0
    overflow_drops: tuple[OverflowDropEntry, ...] = ()
    floor_id: int = 0
    move_mode: int = 0
    desired_move_dist: int = 0
    floor_decay_eta_ms: int = 0
    contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()
    actor_entity_id: int = 0


class HeldChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_held_object_id: int
    new_held_contained_ids: tuple[int, ...] = ()
    new_held_contained_etas_ms: tuple[int, ...] = ()
    new_held_decay_eta_ms: int = 0
    new_held_decay_time_stretch: float = 1.0
    overflow_drops: tuple[OverflowDropEntry, ...] = ()
    held_metadata_id: int = 0
    new_held_contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    new_held_contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()


class FoodChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_food: int
    new_yum_bonus: int
    last_ate_id: int
    new_eaten_food_ids: frozenset[int]
    alcohol_value: int = 0
    satisfied_craving: bool = False
    new_yum_chain: int = 0


class ClothingChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_clothing_slots: tuple[tuple[str, int], ...]
    new_speed_mult: float
    new_clothing_decay_etas_ms: tuple[tuple[str, int], ...] = ()
    new_clothing_contained_ids: tuple[tuple[str, tuple[int, ...]], ...] = ()
    new_clothing_contained_etas_ms: tuple[tuple[str, tuple[int, ...]], ...] = ()


class MountChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_mounted_object_id: int
    new_speed_mult: float
    new_mounted_contained_ids: tuple[int, ...] = ()
    new_mounted_contained_etas_ms: tuple[int, ...] = ()
    new_mounted_decay_eta_ms: int = 0
    new_mounted_metadata_id: int = 0
    new_mounted_decay_time_stretch: float = 1.0
    mounted_contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    mounted_contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()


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
    cmd_seq: int = 0


class CombatInjuryDelta(msgspec.Struct, frozen=True):
    attacker_entity_id: int
    victim_entity_id: int
    weapon_object_id: int
    wound_object_id: int = 0
    x: int = 0
    y: int = 0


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
    system_hints: tuple[tuple[int, str], ...] = ()
    combat_injuries: tuple[CombatInjuryDelta, ...] = ()


class PropertyAccessGuard(Protocol):
    """Read-only per-tick property access callback interface for step_kernel."""

    def can_pass_gate(
        self,
        entity_id: int,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> bool | None: ...

    def check_tile_action(
        self,
        entity_id: int,
        action: str,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> str | None: ...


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
    from onelife_server.world.timing_wheel import compute_decay_duration_ms

    dur = compute_decay_duration_ms(rule, epoch_seconds=epoch_seconds)
    return (now_ms + dur) if dur > 0 else 0


def _is_wall_tile(
    x: int,
    y: int,
    tiles: Mapping[tuple[int, int], TileSnapshot],
    world_objects: Mapping[int, ServerObjectDef],
) -> bool:
    mt = tiles.get((x, y))
    if mt is None or mt.object_id <= 0:
        return False
    mobj = world_objects.get(mt.object_id)
    return mobj is not None and mobj.wall_layer and mobj.blocks_walking


def _has_wall_between(
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    tiles: Mapping[tuple[int, int], TileSnapshot],
    world_objects: Mapping[int, ServerObjectDef],
) -> bool:
    if max(abs(x1 - x0), abs(y1 - y0)) <= 1:
        return False
    steps = iter_line_steps(x0, y0, x1, y1)
    if not steps or steps[-1] != (x1, y1):
        return True
    prev_x, prev_y = x0, y0
    for idx, (sx, sy) in enumerate(steps):
        if sx != prev_x and sy != prev_y:
            if _is_wall_tile(sx, prev_y, tiles, world_objects) and _is_wall_tile(
                prev_x, sy, tiles, world_objects
            ):
                return True
        if idx < len(steps) - 1 and _is_wall_tile(sx, sy, tiles, world_objects):
            return True
        prev_x, prev_y = sx, sy
    return False


def would_trap_player(
    tx: int,
    ty: int,
    obj: ServerObjectDef | None,
    players: Mapping[int, PlayerSnapshot],
) -> bool:
    """Return True if placing blocking `obj` at `(tx, ty)` overlaps any player's tile."""
    if obj is None or not obj.blocks_walking:
        return False
    min_x = tx - max(0, obj.left_blocking_radius)
    max_x = tx + max(0, obj.right_blocking_radius)
    for other in players.values():
        if other.y == ty and min_x <= other.x <= max_x:
            return True
    return False


def _find_adjacent_empty_placement(
    target_x: int,
    target_y: int,
    player: PlayerSnapshot,
    placed_obj: ServerObjectDef | None,
    placed_is_floor: bool,
    local_tiles: Mapping[tuple[int, int], TileSnapshot],
    world_objects: Mapping[int, ServerObjectDef],
    local_players: Mapping[int, PlayerSnapshot],
) -> tuple[int, int] | None:
    """Find an adjacent empty unblocked non-trapping tile in the 3x3 neighborhood of target."""
    for dy in (0, 1, -1):
        for dx in (0, 1, -1):
            cand = (target_x + dx, target_y + dy)
            cand_dist = max(abs(cand[0] - player.x), abs(cand[1] - player.y))
            if cand_dist > 2:
                continue
            if cand_dist > 1 and _has_wall_between(
                player.x, player.y, cand[0], cand[1], local_tiles, world_objects
            ):
                continue
            cand_tile = local_tiles.get(cand, TileSnapshot(object_id=0))
            if (
                cand_tile.object_id == 0
                and (not placed_is_floor or cand_tile.floor_id == 0)
                and not is_tile_blocked(cand[0], cand[1], local_tiles, world_objects)
                and not would_trap_player(cand[0], cand[1], placed_obj, local_players)
            ):
                return cand
    return None


def _is_single_or_last_use(obj: ServerObjectDef | None) -> bool:
    if obj is None:
        return False
    if obj.is_use_dummy:
        return obj.use_dummy_index == 0
    return obj.num_uses <= 1


def _normalize_sub_contents(
    sub_ids: tuple[tuple[int, ...], ...],
    sub_etas: tuple[tuple[int, ...], ...],
) -> tuple[tuple[tuple[int, ...], ...], tuple[tuple[int, ...], ...]]:
    if any(sub_ids):
        return sub_ids, sub_etas
    return (), ()


def _absorb_overflow_into_container_with_subs(
    *,
    world_objects: Mapping[int, ServerObjectDef],
    dest_obj_id: int,
    dest_ids: tuple[int, ...],
    dest_etas: tuple[int, ...],
    dest_sub_ids: tuple[tuple[int, ...], ...],
    dest_sub_etas: tuple[tuple[int, ...], ...],
    incoming_overflow: tuple[tuple[int, int, tuple[int, ...], tuple[int, ...]], ...],
    now_ms: int,
) -> tuple[
    tuple[int, ...],
    tuple[int, ...],
    tuple[tuple[int, ...], ...],
    tuple[tuple[int, ...], ...],
    tuple[tuple[int, int, tuple[int, ...], tuple[int, ...]], ...],
]:
    """Migrate overflow items (with nested sub-containers) into `dest_obj_id` if slots permit."""
    if not incoming_overflow or dest_obj_id <= 0:
        return dest_ids, dest_etas, dest_sub_ids, dest_sub_etas, incoming_overflow
    dest_obj = world_objects.get(dest_obj_id)
    if dest_obj is None or dest_obj.num_slots <= 0:
        return dest_ids, dest_etas, dest_sub_ids, dest_sub_etas, incoming_overflow
    out_ids = list(dest_ids)
    out_etas = list(dest_etas[: len(out_ids)])
    while len(out_etas) < len(out_ids):
        out_etas.append(0)
    out_sub_ids = list(dest_sub_ids[: len(out_ids)])
    while len(out_sub_ids) < len(out_ids):
        out_sub_ids.append(())
    out_sub_etas = list(dest_sub_etas[: len(out_ids)])
    while len(out_sub_etas) < len(out_ids):
        out_sub_etas.append(())
    remaining: list[tuple[int, int, tuple[int, ...], tuple[int, ...]]] = []
    for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in incoming_overflow:
        c_obj = world_objects.get(ov_oid)
        fits_size = c_obj is None or (
            c_obj.containable and c_obj.contain_size <= dest_obj.slot_size
        )
        if len(out_ids) < dest_obj.num_slots and fits_size:
            out_ids.append(ov_oid)
            out_etas.append(stretch_eta_on_put(ov_eta, now_ms, dest_obj.slot_time_stretch))
            out_sub_ids.append(ov_sub_ids)
            out_sub_etas.append(ov_sub_etas)
        else:
            remaining.append((ov_oid, ov_eta, ov_sub_ids, ov_sub_etas))
    return (
        tuple(out_ids),
        tuple(out_etas),
        tuple(out_sub_ids),
        tuple(out_sub_etas),
        tuple(remaining),
    )


def _tile_floor_speed_mult(
    tile: TileSnapshot | None,
    world_objects: Mapping[int, ServerObjectDef],
) -> float:
    mult = 1.0
    if tile is None:
        return mult
    if (
        tile.floor_id > 0
        and (fl_obj := world_objects.get(tile.floor_id)) is not None
        and math.isfinite(fl_obj.speed_mult)
        and fl_obj.speed_mult > 0.0
    ):
        mult = max(0.5, fl_obj.speed_mult)
    return mult


def _resolve_cross_end_metadata(
    *,
    world_objects: Mapping[int, ServerObjectDef],
    old_actor: int,
    new_actor: int,
    old_target: int,
    new_target: int,
    new_floor_id: int,
    held_meta: int,
    tile_meta: int,
    held_moved_to_tile: bool,
    tile_moved_to_held: bool,
) -> tuple[int, int]:
    """Preserve or migrate `(held_meta, tile_meta)` across actor/target crafting transitions."""
    del old_actor, old_target
    new_actor_obj = world_objects.get(new_actor) if new_actor > 0 else None
    new_target_obj = world_objects.get(new_target) if new_target > 0 else None

    out_held_meta = held_meta if new_actor > 0 else 0
    out_tile_meta = tile_meta if (new_target > 0 or new_floor_id > 0) else 0

    # Held -> Tile migration (e.g., hitching cart / placing tagged container onto ground)
    if held_meta > 0 and out_tile_meta == 0 and (new_target > 0 or new_floor_id > 0):
        actor_accepts = new_actor_obj is not None and new_actor_obj.may_have_metadata
        target_accepts = new_target_obj is not None and new_target_obj.may_have_metadata
        if new_actor == 0 or held_moved_to_tile or (target_accepts and not actor_accepts):
            out_tile_meta = held_meta
            if new_actor == 0 or held_moved_to_tile or not actor_accepts:
                out_held_meta = 0

    # Tile -> Held migration (e.g., unhitching cart / catching animal / picking up tagged item)
    if tile_meta > 0 and out_held_meta == 0 and new_actor > 0:
        actor_accepts = new_actor_obj is not None and new_actor_obj.may_have_metadata
        target_accepts = new_target_obj is not None and new_target_obj.may_have_metadata
        if (
            (new_target == 0 and new_floor_id == 0)
            or tile_moved_to_held
            or (actor_accepts and not target_accepts)
        ):
            out_held_meta = tile_meta
            if (new_target == 0 and new_floor_id == 0) or tile_moved_to_held or not target_accepts:
                out_tile_meta = 0

    return out_held_meta, out_tile_meta


def _consume_held_food_id(
    held_id: int,
    transition_index: TransitionIndex | None,
    world_bundle: ServerWorldBundle | None,
    rng: random.Random,
    age: float,
    *,
    now_ms: int = 0,
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
) -> tuple[int, tuple[OverflowDropEntry, ...]]:
    if transition_index is not None and world_bundle is not None:
        held_obj = world_bundle.objects.get(held_id)
        last_use = _is_single_or_last_use(held_obj)
        outcome = evaluate_transition(
            transition_index,
            world_bundle,
            actor_id=held_id,
            target_id=-1,
            rng=rng,
            player_age=age,
            last_use_actor=last_use,
        )
        if outcome.matched and outcome.new_target == 0:
            return outcome.new_actor, ()
        if outcome.blocked_by_age:
            # Residue item cannot be held at this age -> drop residue to ground as overflow
            adult_outcome = evaluate_transition(
                transition_index,
                world_bundle,
                actor_id=held_id,
                target_id=-1,
                rng=rng,
                player_age=100.0,
                last_use_actor=last_use,
            )
            if (
                adult_outcome.matched
                and adult_outcome.new_target == 0
                and adult_outcome.new_actor > 0
            ):
                drop_eta = _auto_decay_eta(
                    adult_outcome.new_actor, now_ms, transition_index, epoch_seconds
                )
                return 0, ((adult_outcome.new_actor, drop_eta, (), ()),)
    return 0, ()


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
    system_hints: list[tuple[int, str]] = []
    combat_injuries: list[CombatInjuryDelta] = []

    for cmd_seq, cmd in enumerate(commands):
        p = local_players.get(cmd.entity_id)
        if p is None:
            continue

        msg = cmd.msg
        if isinstance(msg, PlayerMove):
            if p.carried_by_entity_id > 0 or p.speed_mult <= 0.0:
                continue
            gate_fn: Callable[[int, int], bool | None] | None = None
            if property_guard is not None:

                def _check_gate(
                    gx: int,
                    gy: int,
                    _pg: PropertyAccessGuard = property_guard,
                    _peid: int = p.entity_id,
                ) -> bool | None:
                    return _pg.can_pass_gate(_peid, gx, gy, local_tiles)

                gate_fn = _check_gate
            if is_path_blocked(
                p.x,
                p.y,
                msg.target_x,
                msg.target_y,
                local_tiles,
                world_objects,
                gate_passable_fn=gate_fn,
            ):
                if gate_fn is not None and is_path_blocked_by_gate(
                    p.x, p.y, msg.target_x, msg.target_y, gate_fn
                ):
                    system_hints.append((p.entity_id, "该领地大门已锁定，你没有通行权限"))
                continue
            start_floor_mult = _tile_floor_speed_mult(local_tiles.get((p.x, p.y)), world_objects)
            end_floor_mult = _tile_floor_speed_mult(
                local_tiles.get((msg.target_x, msg.target_y)), world_objects
            )
            floor_mult = max(start_floor_mult, end_floor_mult)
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
                        cmd_seq=cmd_seq,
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
                            baby.last_move_ms,
                            cmd_seq=cmd_seq,
                        )
                    )
            continue

        if not isinstance(msg, TileAction):
            continue
        if p.carried_by_entity_id > 0:
            continue
        coord = (msg.x, msg.y)
        tile = local_tiles.get(coord, TileSnapshot(object_id=0))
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
        if msg.action not in ("eat", "wear", "unwear", "put_worn", "take_worn"):
            if cheb_dist > max_dist:
                continue
            if (
                is_side_access
                and msg.action in ("pickup", "swap", "put", "take", "mount", "use")
                and p.y != msg.y
            ):
                continue
            if cheb_dist > 1 and _has_wall_between(
                p.x, p.y, msg.x, msg.y, local_tiles, world_objects
            ):
                continue
        if property_guard is not None and msg.action in ("pickup", "swap", "use"):
            deny_hint = property_guard.check_tile_action(
                p.entity_id, msg.action, msg.x, msg.y, local_tiles
            )
            if deny_hint is not None:
                system_hints.append((p.entity_id, deny_hint))
                continue

        if msg.action == "pickup" and p.held_object_id == 0 and p.held_player_id == 0:
            # Check for picking up a baby (< 3 years old) standing on the target tile
            baby_target = (
                next(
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
                if p.age >= DEFAULT_ACTION_AGE
                else None
            )
            if baby_target is not None:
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
                    CarryChangedDelta(
                        p.entity_id, baby_target.entity_id, True, p.x, p.y, cmd_seq=cmd_seq
                    )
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
                    object_id=0, metadata_id=0, floor_id=tile.floor_id
                )
                local_players[p.entity_id] = msgspec.structs.replace(
                    p,
                    held_object_id=cur_obj,
                    held_contained_ids=tile.contained_ids,
                    held_contained_etas_ms=tile.contained_decay_etas_ms,
                    held_decay_eta_ms=held_eta,
                    held_decay_time_stretch=tile.decay_time_stretch,
                    held_metadata_id=tile.metadata_id,
                    held_contained_sub_ids=tile.contained_sub_ids,
                    held_contained_sub_etas_ms=tile.contained_sub_etas_ms,
                )
                tile_changes.append(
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
                held_changes.append(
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
                audit_events.append(
                    AuditEventDelta("tile_pickup", now_ms, p.entity_id, msg.x, msg.y, cur_obj)
                )

        elif (
            msg.action == "swap" and p.held_object_id > 0 and p.held_player_id == 0 and cur_obj > 0
        ):
            old_held = p.held_object_id
            old_held_obj = world_objects.get(old_held)
            if not can_pickup_ground_object(cur_obj, p.age, world_objects) or (
                old_held_obj is not None and old_held_obj.floor
            ):
                continue
            if would_trap_player(msg.x, msg.y, old_held_obj, local_players):
                system_hints.append((p.entity_id, "物体过大或会阻挡附近玩家，请先后退一格再放置"))
                continue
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
                metadata_id=p.held_metadata_id,
                decay_time_stretch=p.held_decay_time_stretch,
                floor_id=tile.floor_id,
                contained_sub_ids=p.held_contained_sub_ids,
                contained_sub_etas_ms=p.held_contained_sub_etas_ms,
            )
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=cur_obj,
                held_contained_ids=tile.contained_ids,
                held_contained_etas_ms=tile.contained_decay_etas_ms,
                held_decay_eta_ms=new_held_eta,
                held_decay_time_stretch=tile.decay_time_stretch,
                held_metadata_id=tile.metadata_id,
                held_contained_sub_ids=tile.contained_sub_ids,
                held_contained_sub_etas_ms=tile.contained_sub_etas_ms,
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
                    metadata_id=p.held_metadata_id,
                    floor_id=tile.floor_id,
                    contained_sub_ids=p.held_contained_sub_ids,
                    contained_sub_etas_ms=p.held_contained_sub_etas_ms,
                    actor_entity_id=p.entity_id,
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
                    held_metadata_id=tile.metadata_id,
                    new_held_contained_sub_ids=tile.contained_sub_ids,
                    new_held_contained_sub_etas_ms=tile.contained_sub_etas_ms,
                )
            )
            if old_held_obj is not None and old_held_obj.home_marker:
                home_changes.append(HomeChangedDelta(p.entity_id, msg.x, msg.y))
            audit_events.append(
                AuditEventDelta("tile_swap", now_ms, p.entity_id, msg.x, msg.y, cur_obj)
            )

        elif msg.action == "drop" and p.held_player_id > 0:
            baby_id = p.held_player_id
            baby = local_players.get(baby_id)
            drop_x, drop_y = msg.x, msg.y
            if is_tile_blocked(drop_x, drop_y, local_tiles, world_objects):
                drop_x, drop_y = p.x, p.y
            local_players[p.entity_id] = msgspec.structs.replace(p, held_player_id=0)
            if baby is not None:
                local_players[baby.entity_id] = msgspec.structs.replace(
                    baby, carried_by_entity_id=0, x=drop_x, y=drop_y
                )
            carry_changes.append(
                CarryChangedDelta(p.entity_id, baby_id, False, drop_x, drop_y, cmd_seq=cmd_seq)
            )
            audit_events.append(
                AuditEventDelta("baby_drop", now_ms, p.entity_id, drop_x, drop_y, 0)
            )

        elif msg.action == "drop" and p.held_object_id > 0:
            dropped_id = p.held_object_id
            dropped_obj = world_objects.get(dropped_id)
            # Floor objects always place onto `floor_id` (even when `tile.object_id > 0`),
            # and are rejected if a floor already exists rather than becoming a ground object.
            if dropped_obj is not None and dropped_obj.floor:
                if tile.floor_id != 0 or is_tile_blocked(msg.x, msg.y, local_tiles, world_objects):
                    continue
                placed_meta = p.held_metadata_id if p.held_metadata_id > 0 else tile.metadata_id
                floor_eta = (
                    p.held_decay_eta_ms
                    if p.held_decay_eta_ms > 0
                    else _auto_decay_eta(dropped_id, now_ms, transition_index, epoch_seconds)
                )
                local_tiles[coord] = TileSnapshot(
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
                held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
                audit_events.append(
                    AuditEventDelta("floor_place", now_ms, p.entity_id, msg.x, msg.y, dropped_id)
                )
                continue

            drop_outcome: TransitionOutcome | None = None
            if transition_index is not None and world_bundle is not None:
                generic_drop_rule = transition_index.by_key.get((dropped_id, -1, False, False))
                if (
                    generic_drop_rule is not None
                    and generic_drop_rule.new_target > 0
                    and not (
                        generic_drop_rule.new_actor == 0
                        and generic_drop_rule.new_target == dropped_id
                    )
                ):
                    cand_outcome = evaluate_transition(
                        transition_index,
                        world_bundle,
                        actor_id=dropped_id,
                        target_id=-1,
                        rng=sim_rng,
                        player_age=p.age,
                        last_use_actor=False,
                        last_use_target=False,
                    )
                    if (
                        cand_outcome.matched
                        and cand_outcome.new_target > 0
                        and not (
                            cand_outcome.new_actor == 0 and cand_outcome.new_target == dropped_id
                        )
                    ):
                        drop_outcome = cand_outcome

            if drop_outcome is not None:
                placed_id = drop_outcome.new_target
                new_actor = drop_outcome.new_actor
                placed_obj = world_objects.get(placed_id)
                placed_is_floor = placed_obj is not None and placed_obj.floor
                t_drop_coord: tuple[int, int] | None = (
                    coord
                    if cur_obj == 0
                    and (not placed_is_floor or tile.floor_id == 0)
                    and not is_tile_blocked(coord[0], coord[1], local_tiles, world_objects)
                    and not would_trap_player(coord[0], coord[1], placed_obj, local_players)
                    else None
                )
                if t_drop_coord is None:
                    for dy in (0, 1, -1):
                        for dx in (0, 1, -1):
                            cand = (msg.x + dx, msg.y + dy)
                            cand_dist = max(abs(cand[0] - p.x), abs(cand[1] - p.y))
                            if cand_dist > 2:
                                continue
                            if cand_dist > 1 and _has_wall_between(
                                p.x, p.y, cand[0], cand[1], local_tiles, world_objects
                            ):
                                continue
                            cand_tile = local_tiles.get(cand, TileSnapshot(object_id=0))
                            if (
                                cand_tile.object_id == 0
                                and (not placed_is_floor or cand_tile.floor_id == 0)
                                and not is_tile_blocked(
                                    cand[0], cand[1], local_tiles, world_objects
                                )
                                and not would_trap_player(
                                    cand[0], cand[1], placed_obj, local_players
                                )
                            ):
                                t_drop_coord = cand
                                break
                        if t_drop_coord is not None:
                            break
                if t_drop_coord is None:
                    if would_trap_player(msg.x, msg.y, placed_obj, local_players):
                        system_hints.append(
                            (p.entity_id, "物体过大或会阻挡附近玩家，请先后退一格再放置")
                        )
                    continue
                drop_tile = local_tiles.get(t_drop_coord, TileSnapshot(object_id=0))
                new_floor_id = placed_id if placed_is_floor else drop_tile.floor_id
                new_obj_id = 0 if placed_is_floor else placed_id
                floor_decay_eta = (
                    _auto_decay_eta(new_floor_id, now_ms, transition_index, epoch_seconds)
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
                    world_objects,
                    dropped_id,
                    new_actor,
                    p.held_contained_ids,
                    p.held_contained_etas_ms,
                    p.held_contained_sub_ids,
                    p.held_contained_sub_etas_ms,
                    now_ms,
                )
                (
                    kept_t_ids,
                    kept_t_etas,
                    kept_t_sub_ids,
                    kept_t_sub_etas,
                    rem_h_ov_entries,
                ) = _absorb_overflow_into_container_with_subs(
                    world_objects=world_objects,
                    dest_obj_id=new_obj_id,
                    dest_ids=(),
                    dest_etas=(),
                    dest_sub_ids=(),
                    dest_sub_etas=(),
                    incoming_overflow=h_ov_entries,
                    now_ms=now_ms,
                )
                h_overflow = rem_h_ov_entries
                norm_t_sub_ids, norm_t_sub_etas = _normalize_sub_contents(
                    kept_t_sub_ids, kept_t_sub_etas
                )
                norm_h_sub_ids, norm_h_sub_etas = _normalize_sub_contents(
                    kept_h_sub_ids, kept_h_sub_etas
                )
                new_held_meta, new_tile_meta = _resolve_cross_end_metadata(
                    world_objects=world_objects,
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
                    else _auto_decay_eta(new_obj_id, now_ms, transition_index, epoch_seconds)
                )
                new_actor_eta = (
                    p.held_decay_eta_ms
                    if (new_actor == dropped_id and new_actor > 0 and p.held_decay_eta_ms > 0)
                    else _auto_decay_eta(new_actor, now_ms, transition_index, epoch_seconds)
                )
                new_actor_stretch = 1.0 if new_actor != dropped_id else p.held_decay_time_stretch
                local_tiles[t_drop_coord] = TileSnapshot(
                    object_id=new_obj_id,
                    contained_ids=kept_t_ids,
                    contained_decay_etas_ms=kept_t_etas,
                    decay_eta_ms=eta_ms,
                    metadata_id=new_tile_meta,
                    decay_time_stretch=1.0,
                    floor_id=new_floor_id,
                    contained_sub_ids=norm_t_sub_ids,
                    contained_sub_etas_ms=norm_t_sub_etas,
                )
                local_players[p.entity_id] = msgspec.structs.replace(
                    p,
                    held_object_id=new_actor,
                    held_contained_ids=kept_h_ids,
                    held_contained_etas_ms=kept_h_etas,
                    held_decay_eta_ms=new_actor_eta,
                    held_decay_time_stretch=new_actor_stretch,
                    held_metadata_id=new_held_meta,
                    held_contained_sub_ids=norm_h_sub_ids,
                    held_contained_sub_etas_ms=norm_h_sub_etas,
                )
                tile_changes.append(
                    TileChangedDelta(
                        t_drop_coord[0],
                        t_drop_coord[1],
                        new_obj_id,
                        decay_eta_ms=eta_ms,
                        decay_time_stretch=1.0,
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
                held_changes.append(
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
                    home_changes.append(
                        HomeChangedDelta(p.entity_id, t_drop_coord[0], t_drop_coord[1])
                    )
                audit_events.append(
                    AuditEventDelta(
                        "tile_drop",
                        now_ms,
                        p.entity_id,
                        t_drop_coord[0],
                        t_drop_coord[1],
                        placed_id,
                    )
                )
                continue

            drop_coord: tuple[int, int] | None = (
                coord
                if cur_obj == 0
                and not is_tile_blocked(coord[0], coord[1], local_tiles, world_objects)
                and not would_trap_player(coord[0], coord[1], dropped_obj, local_players)
                else None
            )
            if drop_coord is None:
                for dy in (0, 1, -1):
                    for dx in (0, 1, -1):
                        cand = (msg.x + dx, msg.y + dy)
                        cand_dist = max(abs(cand[0] - p.x), abs(cand[1] - p.y))
                        if cand_dist > 2:
                            continue
                        if cand_dist > 1 and _has_wall_between(
                            p.x, p.y, cand[0], cand[1], local_tiles, world_objects
                        ):
                            continue
                        if (
                            local_tiles.get(cand, TileSnapshot(object_id=0)).object_id == 0
                            and not is_tile_blocked(cand[0], cand[1], local_tiles, world_objects)
                            and not would_trap_player(cand[0], cand[1], dropped_obj, local_players)
                        ):
                            drop_coord = cand
                            break
                    if drop_coord is not None:
                        break
            if drop_coord is None:
                if would_trap_player(msg.x, msg.y, dropped_obj, local_players):
                    system_hints.append(
                        (p.entity_id, "物体过大或会阻挡附近玩家，请先后退一格再放置")
                    )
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
                metadata_id=p.held_metadata_id,
                decay_time_stretch=p.held_decay_time_stretch,
                floor_id=drop_tile.floor_id,
                contained_sub_ids=p.held_contained_sub_ids,
                contained_sub_etas_ms=p.held_contained_sub_etas_ms,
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
            held_changes.append(HeldChangedDelta(p.entity_id, 0, held_metadata_id=0))
            if dropped_obj is not None and dropped_obj.home_marker:
                home_changes.append(HomeChangedDelta(p.entity_id, drop_coord[0], drop_coord[1]))
            audit_events.append(
                AuditEventDelta(
                    "tile_drop", now_ms, p.entity_id, drop_coord[0], drop_coord[1], dropped_id
                )
            )

        elif msg.action in (
            "put",
            "take",
            "put_worn",
            "take_worn",
            "wear",
            "unwear",
            "mount",
            "dismount",
        ):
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
                property_guard=property_guard,
                system_hints=system_hints,
            )

        elif msg.action == "use" and transition_index is not None and world_bundle is not None:
            if p.held_player_id > 0:
                continue
            actor_obj = world_objects.get(p.held_object_id)
            target_obj = world_objects.get(cur_obj)

            # PvP weapon attack: clicking another player within deadly_distance & clear LOS
            if (
                p.held_object_id > 0
                and actor_obj is not None
                and actor_obj.deadly_distance > 0
                and p.age >= DEFAULT_ACTION_AGE
                and cheb_dist <= actor_obj.deadly_distance
            ):
                pvp_victim = next(
                    (
                        o
                        for o in local_players.values()
                        if o.entity_id != p.entity_id
                        and o.x == msg.x
                        and o.y == msg.y
                        and o.carried_by_entity_id == 0
                    ),
                    None,
                )
                if pvp_victim is not None:
                    pvp_outcome = evaluate_transition(
                        transition_index,
                        world_bundle,
                        actor_id=p.held_object_id,
                        target_id=0,
                        rng=sim_rng,
                        player_age=p.age,
                        last_use_actor=True,
                        last_use_target=False,
                        allow_person_target=True,
                    )
                    if pvp_outcome.matched:
                        (
                            kept_h_ids,
                            kept_h_etas,
                            kept_h_sub_ids,
                            kept_h_sub_etas,
                            h_ov_pvp,
                        ) = transform_container_contents_with_subs(
                            world_objects,
                            p.held_object_id,
                            pvp_outcome.new_actor,
                            p.held_contained_ids,
                            p.held_contained_etas_ms,
                            p.held_contained_sub_ids,
                            p.held_contained_sub_etas_ms,
                            now_ms,
                        )
                        norm_h_sub_ids, norm_h_sub_etas = _normalize_sub_contents(
                            kept_h_sub_ids, kept_h_sub_etas
                        )
                        new_actor_eta = (
                            p.held_decay_eta_ms
                            if (
                                pvp_outcome.new_actor == p.held_object_id
                                and pvp_outcome.new_actor > 0
                                and p.held_decay_eta_ms > 0
                            )
                            else _auto_decay_eta(
                                pvp_outcome.new_actor, now_ms, transition_index, epoch_seconds
                            )
                        )
                        new_actor_stretch = (
                            1.0
                            if pvp_outcome.new_actor != p.held_object_id
                            else p.held_decay_time_stretch
                        )
                        new_held_meta = p.held_metadata_id if pvp_outcome.new_actor > 0 else 0
                        local_players[p.entity_id] = msgspec.structs.replace(
                            p,
                            held_object_id=pvp_outcome.new_actor,
                            held_contained_ids=kept_h_ids,
                            held_contained_etas_ms=kept_h_etas,
                            held_decay_eta_ms=new_actor_eta,
                            held_decay_time_stretch=new_actor_stretch,
                            held_metadata_id=new_held_meta,
                            held_contained_sub_ids=norm_h_sub_ids,
                            held_contained_sub_etas_ms=norm_h_sub_etas,
                        )
                        if (
                            pvp_outcome.new_actor != p.held_object_id
                            or kept_h_ids != p.held_contained_ids
                            or bool(h_ov_pvp)
                        ):
                            held_changes.append(
                                HeldChangedDelta(
                                    p.entity_id,
                                    pvp_outcome.new_actor,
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
                        combat_injuries.append(
                            CombatInjuryDelta(
                                attacker_entity_id=p.entity_id,
                                victim_entity_id=pvp_victim.entity_id,
                                weapon_object_id=p.held_object_id,
                                wound_object_id=pvp_outcome.new_target,
                                x=msg.x,
                                y=msg.y,
                            )
                        )
                        weapon_label = actor_obj.base_name or "武器"
                        system_hints.append((p.entity_id, f"你使用 {weapon_label} 击中了目标玩家"))
                        system_hints.append(
                            (pvp_victim.entity_id, "你受到武器攻击正在流血，请尽快包扎！")
                        )
                        audit_events.append(
                            AuditEventDelta(
                                "pvp_attack",
                                now_ms,
                                p.entity_id,
                                msg.x,
                                msg.y,
                                p.held_object_id,
                            )
                        )
                        continue
            used_floor_target = False
            if cur_obj == 0 and tile.floor_id > 0:
                # Prioritize floor interaction over empty ground when tile has a floor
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
                    outcome = evaluate_transition(
                        transition_index,
                        world_bundle,
                        actor_id=p.held_object_id,
                        target_id=0,
                        rng=sim_rng,
                        player_age=p.age,
                        last_use_actor=False,
                        last_use_target=False,
                    )
            else:
                outcome = evaluate_transition(
                    transition_index,
                    world_bundle,
                    actor_id=p.held_object_id,
                    target_id=cur_obj,
                    rng=sim_rng,
                    player_age=p.age,
                    last_use_actor=False if cur_obj == 0 else _is_single_or_last_use(actor_obj),
                    last_use_target=False if cur_obj == 0 else _is_single_or_last_use(target_obj),
                )

            if not outcome.matched:
                if (
                    p.held_object_id == 0
                    and target_obj is not None
                    and target_obj.permanent
                    and not used_floor_target
                ):
                    auto_rule = lookup_auto_decay(transition_index, cur_obj)
                    is_animal = (auto_rule is not None and auto_rule.move != 0) or (
                        target_obj.deadly_distance > 0
                        and "+tool" not in target_obj.raw_description.lower()
                        and "tattoo needle" not in target_obj.base_name.lower()
                    )
                    if is_animal:
                        label = target_obj.base_name or "动物"
                        system_hints.append(
                            (
                                p.entity_id,
                                f"无法空手猎杀 {label}，请手持弓箭、小刀或套索等工具进行互动",
                            )
                        )
                continue

            new_t_obj = world_objects.get(outcome.new_target) if outcome.new_target > 0 else None
            use_coord = coord
            use_tile = tile
            # Guard against closing doors / walls / wide blockers onto an occupied player tile
            if (
                new_t_obj is not None
                and new_t_obj.blocks_walking
                and not new_t_obj.floor
                and (outcome.new_target != cur_obj or used_floor_target)
                and would_trap_player(msg.x, msg.y, new_t_obj, local_players)
            ):
                if cur_obj == 0 and not used_floor_target:
                    alt_coord = _find_adjacent_empty_placement(
                        msg.x,
                        msg.y,
                        p,
                        new_t_obj,
                        False,
                        local_tiles,
                        world_objects,
                        local_players,
                    )
                    if alt_coord is not None:
                        use_coord = alt_coord
                        use_tile = local_tiles.get(alt_coord, TileSnapshot(object_id=0))
                    else:
                        system_hints.append(
                            (p.entity_id, "该放置物体会阻挡你或附近玩家，请先后退一格再放置")
                        )
                        continue
                else:
                    system_hints.append(
                        (p.entity_id, "该建造物体会阻挡你或附近玩家，请先后退一格再操作")
                    )
                    continue

            if used_floor_target:
                new_floor_id = outcome.new_target if (new_t_obj and new_t_obj.floor) else 0
                new_obj_id = 0 if (new_t_obj and new_t_obj.floor) else outcome.new_target
                old_t_src = tile.floor_id
                floor_decay_eta = (
                    _auto_decay_eta(new_floor_id, now_ms, transition_index, epoch_seconds)
                    if new_floor_id > 0
                    else 0
                )
            elif new_t_obj is not None and new_t_obj.floor:
                if use_tile.floor_id != 0:
                    continue
                new_floor_id = outcome.new_target
                new_obj_id = 0
                old_t_src = cur_obj
                floor_decay_eta = _auto_decay_eta(
                    new_floor_id, now_ms, transition_index, epoch_seconds
                )
            else:
                new_floor_id = use_tile.floor_id
                new_obj_id = outcome.new_target
                old_t_src = cur_obj
                floor_decay_eta = 0

            # Same-side container retention (preserving 2-level nested sub-containers)
            (
                kept_t_ids,
                kept_t_etas,
                kept_t_sub_ids,
                kept_t_sub_etas,
                t_ov_entries,
            ) = transform_container_contents_with_subs(
                world_objects,
                old_t_src,
                new_obj_id,
                use_tile.contained_ids,
                use_tile.contained_decay_etas_ms,
                use_tile.contained_sub_ids,
                use_tile.contained_sub_etas_ms,
                now_ms,
            )
            (
                kept_h_ids,
                kept_h_etas,
                kept_h_sub_ids,
                kept_h_sub_etas,
                h_ov_entries,
            ) = transform_container_contents_with_subs(
                world_objects,
                p.held_object_id,
                outcome.new_actor,
                p.held_contained_ids,
                p.held_contained_etas_ms,
                p.held_contained_sub_ids,
                p.held_contained_sub_etas_ms,
                now_ms,
            )

            # Cross-end container migration (held <-> tile) before spilling to ground
            prev_t_len = len(kept_t_ids)
            prev_h_len = len(kept_h_ids)
            (
                kept_t_ids,
                kept_t_etas,
                kept_t_sub_ids,
                kept_t_sub_etas,
                rem_h_ov_entries,
            ) = _absorb_overflow_into_container_with_subs(
                world_objects=world_objects,
                dest_obj_id=new_obj_id,
                dest_ids=kept_t_ids,
                dest_etas=kept_t_etas,
                dest_sub_ids=kept_t_sub_ids,
                dest_sub_etas=kept_t_sub_etas,
                incoming_overflow=h_ov_entries,
                now_ms=now_ms,
            )
            (
                kept_h_ids,
                kept_h_etas,
                kept_h_sub_ids,
                kept_h_sub_etas,
                rem_t_ov_entries,
            ) = _absorb_overflow_into_container_with_subs(
                world_objects=world_objects,
                dest_obj_id=outcome.new_actor,
                dest_ids=kept_h_ids,
                dest_etas=kept_h_etas,
                dest_sub_ids=kept_h_sub_ids,
                dest_sub_etas=kept_h_sub_etas,
                incoming_overflow=t_ov_entries,
                now_ms=now_ms,
            )
            t_overflow = rem_t_ov_entries
            h_overflow = rem_h_ov_entries
            norm_t_sub_ids, norm_t_sub_etas = _normalize_sub_contents(
                kept_t_sub_ids, kept_t_sub_etas
            )
            norm_h_sub_ids, norm_h_sub_etas = _normalize_sub_contents(
                kept_h_sub_ids, kept_h_sub_etas
            )
            held_moved_to_tile = len(kept_t_ids) > prev_t_len
            tile_moved_to_held = len(kept_h_ids) > prev_h_len

            new_held_meta, new_tile_meta = _resolve_cross_end_metadata(
                world_objects=world_objects,
                old_actor=p.held_object_id,
                new_actor=outcome.new_actor,
                old_target=old_t_src,
                new_target=new_obj_id,
                new_floor_id=new_floor_id,
                held_meta=p.held_metadata_id,
                tile_meta=tile.metadata_id,
                held_moved_to_tile=held_moved_to_tile,
                tile_moved_to_held=tile_moved_to_held,
            )

            tile_changed = (
                used_floor_target
                or new_obj_id != cur_obj
                or new_floor_id != tile.floor_id
                or outcome.move > 0
                or kept_t_ids != tile.contained_ids
                or norm_t_sub_ids != tile.contained_sub_ids
                or new_tile_meta != tile.metadata_id
                or bool(t_overflow)
            )
            if tile_changed:
                new_stretch = 1.0 if new_obj_id != cur_obj else tile.decay_time_stretch
                eta_ms = (
                    tile.decay_eta_ms
                    if (new_obj_id == cur_obj and new_obj_id > 0 and tile.decay_eta_ms > 0)
                    else _auto_decay_eta(new_obj_id, now_ms, transition_index, epoch_seconds)
                )
                local_tiles[use_coord] = TileSnapshot(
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
                tile_changes.append(
                    TileChangedDelta(
                        use_coord[0],
                        use_coord[1],
                        new_obj_id,
                        decay_eta_ms=eta_ms,
                        decay_time_stretch=new_stretch,
                        contained_ids=kept_t_ids,
                        contained_decay_etas_ms=kept_t_etas,
                        metadata_id=new_tile_meta,
                        overflow_drops=t_overflow,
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
                home_changes.append(HomeChangedDelta(p.entity_id, use_coord[0], use_coord[1]))

            held_changed = (
                outcome.new_actor != p.held_object_id
                or kept_h_ids != p.held_contained_ids
                or norm_h_sub_ids != p.held_contained_sub_ids
                or new_held_meta != p.held_metadata_id
                or bool(h_overflow)
            )
            if held_changed:
                new_actor_eta = (
                    p.held_decay_eta_ms
                    if (
                        outcome.new_actor == p.held_object_id
                        and outcome.new_actor > 0
                        and p.held_decay_eta_ms > 0
                    )
                    else _auto_decay_eta(outcome.new_actor, now_ms, transition_index, epoch_seconds)
                )
                new_actor_stretch = (
                    1.0 if outcome.new_actor != p.held_object_id else p.held_decay_time_stretch
                )
                local_players[p.entity_id] = msgspec.structs.replace(
                    p,
                    held_object_id=outcome.new_actor,
                    held_contained_ids=kept_h_ids,
                    held_contained_etas_ms=kept_h_etas,
                    held_decay_eta_ms=new_actor_eta,
                    held_decay_time_stretch=new_actor_stretch,
                    held_metadata_id=new_held_meta,
                    held_contained_sub_ids=norm_h_sub_ids,
                    held_contained_sub_etas_ms=norm_h_sub_etas,
                )
                held_changes.append(
                    HeldChangedDelta(
                        p.entity_id,
                        outcome.new_actor,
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
                yum_chain=p.yum_chain,
            )
            if not eat_res.ate:
                continue
            new_held, blocked_drops = _consume_held_food_id(
                p.held_object_id,
                transition_index,
                world_bundle,
                sim_rng,
                p.age,
                now_ms=now_ms,
                epoch_seconds=epoch_seconds,
            )
            (
                kept_h_ids,
                kept_h_etas,
                kept_h_sub_ids,
                kept_h_sub_etas,
                h_overflow,
            ) = transform_container_contents_with_subs(
                world_objects,
                p.held_object_id,
                new_held,
                p.held_contained_ids,
                p.held_contained_etas_ms,
                p.held_contained_sub_ids,
                p.held_contained_sub_etas_ms,
                now_ms,
            )
            norm_h_sub_ids, norm_h_sub_etas = _normalize_sub_contents(
                kept_h_sub_ids, kept_h_sub_etas
            )
            if blocked_drops:
                h_overflow = (*h_overflow, *blocked_drops)
            held_changed = new_held != p.held_object_id or bool(h_overflow)
            new_held_eta = (
                _auto_decay_eta(new_held, now_ms, transition_index, epoch_seconds)
                if held_changed
                else p.held_decay_eta_ms
            )
            new_held_stretch = 1.0 if held_changed else p.held_decay_time_stretch
            new_held_meta = 0 if held_changed else p.held_metadata_id
            new_craving = 0 if eat_res.satisfied_craving else p.craving_id
            local_players[p.entity_id] = msgspec.structs.replace(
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
            )
            if new_held != p.held_object_id or h_overflow:
                held_changes.append(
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
            food_changes.append(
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
            audit_events.append(
                AuditEventDelta("player_eat", now_ms, p.entity_id, p.x, p.y, food_obj.id)
            )

        elif (
            msg.action == "eat"
            and p.held_object_id == 0
            and p.held_player_id == 0
            and p.age >= DEFAULT_ACTION_AGE
            and cur_obj > 0
            and cheb_dist <= 1
        ):
            if property_guard is not None:
                deny_hint = property_guard.check_tile_action(
                    p.entity_id, "pickup", msg.x, msg.y, local_tiles
                )
                if deny_hint is not None:
                    system_hints.append((p.entity_id, deny_hint))
                    continue
            food_obj = world_objects.get(cur_obj)
            if food_obj is None or food_obj.food_value <= 0 or (is_side_access and p.y != msg.y):
                continue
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
                continue
            new_ground_oid, blocked_drops = _consume_held_food_id(
                cur_obj,
                transition_index,
                world_bundle,
                sim_rng,
                p.age,
                now_ms=now_ms,
                epoch_seconds=epoch_seconds,
            )
            if new_ground_oid == 0 and blocked_drops:
                new_ground_oid = blocked_drops[0][0]
            (
                kept_t_ids,
                kept_t_etas,
                kept_t_sub_ids,
                kept_t_sub_etas,
                t_overflow,
            ) = transform_container_contents_with_subs(
                world_objects,
                cur_obj,
                new_ground_oid,
                tile.contained_ids,
                tile.contained_decay_etas_ms,
                tile.contained_sub_ids,
                tile.contained_sub_etas_ms,
                now_ms,
            )
            norm_t_sub_ids, norm_t_sub_etas = _normalize_sub_contents(
                kept_t_sub_ids, kept_t_sub_etas
            )
            new_ground_eta = _auto_decay_eta(
                new_ground_oid, now_ms, transition_index, epoch_seconds
            )
            new_ground_meta = tile.metadata_id if new_ground_oid > 0 else 0
            local_tiles[coord] = TileSnapshot(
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
            tile_changes.append(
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
                )
            )
            new_craving = 0 if eat_res.satisfied_craving else p.craving_id
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                food=eat_res.new_food,
                yum_bonus=eat_res.new_yum_bonus,
                eaten_food_ids=eat_res.new_eaten_food_ids,
                craving_id=new_craving,
                yum_chain=eat_res.new_yum_chain,
            )
            food_changes.append(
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
            audit_events.append(
                AuditEventDelta("player_eat_ground", now_ms, p.entity_id, msg.x, msg.y, food_obj.id)
            )

        elif msg.action == "feed" and p.held_object_id > 0 and p.age >= DEFAULT_ACTION_AGE:
            food_obj = world_objects.get(p.held_object_id)
            if food_obj is None or food_obj.food_value <= 0:
                continue
            candidates = [
                o
                for o in local_players.values()
                if o.entity_id != p.entity_id
                and o.food < o.max_food
                and (
                    (p.held_player_id > 0 and o.entity_id == p.held_player_id)
                    or (o.x == msg.x and o.y == msg.y)
                )
            ]
            if not candidates:
                continue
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
                continue
            new_held, blocked_drops = _consume_held_food_id(
                p.held_object_id,
                transition_index,
                world_bundle,
                sim_rng,
                p.age,
                now_ms=now_ms,
                epoch_seconds=epoch_seconds,
            )
            (
                kept_h_ids,
                kept_h_etas,
                kept_h_sub_ids,
                kept_h_sub_etas,
                h_overflow,
            ) = transform_container_contents_with_subs(
                world_objects,
                p.held_object_id,
                new_held,
                p.held_contained_ids,
                p.held_contained_etas_ms,
                p.held_contained_sub_ids,
                p.held_contained_sub_etas_ms,
                now_ms,
            )
            norm_h_sub_ids, norm_h_sub_etas = _normalize_sub_contents(
                kept_h_sub_ids, kept_h_sub_etas
            )
            if blocked_drops:
                h_overflow = (*h_overflow, *blocked_drops)
            held_changed = new_held != p.held_object_id or bool(h_overflow)
            new_held_eta = (
                _auto_decay_eta(new_held, now_ms, transition_index, epoch_seconds)
                if held_changed
                else p.held_decay_eta_ms
            )
            new_held_stretch = 1.0 if held_changed else p.held_decay_time_stretch
            new_held_meta = 0 if held_changed else p.held_metadata_id
            local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=new_held,
                held_contained_ids=kept_h_ids,
                held_contained_etas_ms=kept_h_etas,
                held_decay_eta_ms=new_held_eta,
                held_decay_time_stretch=new_held_stretch,
                held_metadata_id=new_held_meta,
                held_contained_sub_ids=norm_h_sub_ids,
                held_contained_sub_etas_ms=norm_h_sub_etas,
            )
            local_players[recipient.entity_id] = msgspec.structs.replace(
                recipient,
                food=eat_res.new_food,
                yum_bonus=eat_res.new_yum_bonus,
                eaten_food_ids=eat_res.new_eaten_food_ids,
                craving_id=(0 if eat_res.satisfied_craving else recipient.craving_id),
                yum_chain=eat_res.new_yum_chain,
            )
            if new_held != p.held_object_id or h_overflow:
                held_changes.append(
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
            food_changes.append(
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
            audit_events.append(
                AuditEventDelta(
                    "player_feed",
                    now_ms,
                    p.entity_id,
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
        system_hints=tuple(system_hints),
        combat_injuries=tuple(combat_injuries),
    )
