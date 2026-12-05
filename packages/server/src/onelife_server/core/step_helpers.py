"""Shared geometry, container-overflow, metadata, and food-consumption helpers for step_kernel."""

from __future__ import annotations

import math
import random
from collections.abc import Mapping

from onelife_schema import ServerObjectDef, ServerWorldBundle, TransitionRule

from onelife_server.core._r5_helpers import is_property_barrier_object
from onelife_server.core.containers import stretch_eta_on_put, stretch_eta_tuple
from onelife_server.core.movement import is_tile_blocked, iter_line_steps
from onelife_server.core.step_types import (
    DEFAULT_EPOCH_SECONDS,
    OverflowDropEntry,
    PlayerSnapshot,
    TileSnapshot,
)
from onelife_server.core.transition_engine import (
    TransitionIndex,
    evaluate_transition,
    lookup_auto_decay,
)

DEFAULT_INTERACT_DISTANCE: int = 1
MAX_RANGED_WEAPON_DISTANCE: int = 3


def effective_deadly_distance(obj: ServerObjectDef | None) -> int:
    """Return capped deadly weapon range (0 if non-deadly, max 3 tiles for ranged weapons)."""
    if obj is None or obj.deadly_distance <= 0:
        return 0
    return min(MAX_RANGED_WEAPON_DISTANCE, obj.deadly_distance)


def effective_ranged_use_distance(obj: ServerObjectDef | None) -> int:
    """Return capped ranged `use` distance (<= 3 for ranged weapons, 1 for normal items)."""
    deadly = effective_deadly_distance(obj)
    if deadly > DEFAULT_INTERACT_DISTANCE:
        return deadly
    return DEFAULT_INTERACT_DISTANCE


def side_access_interact_distance(
    p: PlayerSnapshot, target_y: int, target_obj: ServerObjectDef | None
) -> int:
    """Return side-access reach on same row (0 if target is not side-access or wrong row)."""
    if target_obj is not None and getattr(target_obj, "side_access", False) and p.y == target_y:
        return 1 + max(0, target_obj.left_blocking_radius, target_obj.right_blocking_radius)
    return 0


def auto_decay_eta(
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


def is_wall_tile(
    x: int,
    y: int,
    tiles: Mapping[tuple[int, int], TileSnapshot],
    world_objects: Mapping[int, ServerObjectDef],
) -> bool:
    mt = tiles.get((x, y))
    if mt is None or mt.object_id <= 0:
        return False
    mobj = world_objects.get(mt.object_id)
    return (
        mobj is not None
        and mobj.blocks_walking
        and (mobj.wall_layer or is_property_barrier_object(mt.object_id, mobj))
    )


def has_wall_between(
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    tiles: Mapping[tuple[int, int], TileSnapshot],
    world_objects: Mapping[int, ServerObjectDef],
) -> bool:
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    if dx == 1 and dy == 1:
        return is_wall_tile(x1, y0, tiles, world_objects) and is_wall_tile(
            x0, y1, tiles, world_objects
        )
    if max(dx, dy) <= 1:
        return False
    steps = iter_line_steps(x0, y0, x1, y1)
    if not steps or steps[-1] != (x1, y1):
        return True
    prev_x, prev_y = x0, y0
    for idx, (sx, sy) in enumerate(steps):
        if sx != prev_x and sy != prev_y:
            if is_wall_tile(sx, prev_y, tiles, world_objects) and is_wall_tile(
                prev_x, sy, tiles, world_objects
            ):
                return True
        if idx < len(steps) - 1 and is_wall_tile(sx, sy, tiles, world_objects):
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


def find_adjacent_empty_placement(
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
            if cand_dist > DEFAULT_INTERACT_DISTANCE:
                continue
            if cand_dist >= 1 and has_wall_between(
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


def is_single_or_last_use(obj: ServerObjectDef | None) -> bool:
    if obj is None:
        return False
    if obj.is_use_dummy:
        return obj.use_dummy_index == 0
    return obj.num_uses <= 1


def lookup_generic_drop_rule(
    transition_index: TransitionIndex,
    obj_id: int,
    obj: ServerObjectDef | None,
) -> tuple[TransitionRule | None, bool]:
    """Lookup `(obj_id, -1)` drop rule, using `last_use=True` only when `new_target > 0`."""
    if is_single_or_last_use(obj):
        last_rule = transition_index.by_key.get((obj_id, -1, True, False))
        if last_rule is not None and last_rule.new_target > 0:
            return last_rule, True
    return transition_index.by_key.get((obj_id, -1, False, False)), False


def normalize_sub_contents(
    sub_ids: tuple[tuple[int, ...], ...],
    sub_etas: tuple[tuple[int, ...], ...],
) -> tuple[tuple[tuple[int, ...], ...], tuple[tuple[int, ...], ...]]:
    if any(sub_ids):
        return sub_ids, sub_etas
    return (), ()


def absorb_overflow_into_container_with_subs(
    *,
    world_objects: Mapping[int, ServerObjectDef],
    dest_obj_id: int,
    dest_ids: tuple[int, ...],
    dest_etas: tuple[int, ...],
    dest_sub_ids: tuple[tuple[int, ...], ...],
    dest_sub_etas: tuple[tuple[int, ...], ...],
    incoming_overflow: tuple[OverflowDropEntry, ...],
    now_ms: int,
) -> tuple[
    tuple[int, ...],
    tuple[int, ...],
    tuple[tuple[int, ...], ...],
    tuple[tuple[int, ...], ...],
    tuple[OverflowDropEntry, ...],
]:
    """Migrate overflow items (with nested sub-containers) into `dest_obj_id` if slots permit."""
    if not incoming_overflow or dest_obj_id <= 0:
        return dest_ids, dest_etas, dest_sub_ids, dest_sub_etas, incoming_overflow
    dest_obj = world_objects.get(dest_obj_id)
    if dest_obj is None or dest_obj.num_slots <= 0 or dest_obj.slots_locked:
        return dest_ids, dest_etas, dest_sub_ids, dest_sub_etas, incoming_overflow
    dest_base = dest_obj.use_dummy_parent if dest_obj.use_dummy_parent > 0 else dest_obj_id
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
    remaining: list[OverflowDropEntry] = []
    for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in incoming_overflow:
        c_obj = world_objects.get(ov_oid)
        item_base = (
            c_obj.use_dummy_parent if c_obj is not None and c_obj.use_dummy_parent > 0 else ov_oid
        )
        if ov_oid == dest_obj_id or (dest_base > 0 and item_base == dest_base):
            remaining.append((ov_oid, ov_eta, ov_sub_ids, ov_sub_etas))
            continue
        fits_size = c_obj is None or (
            c_obj.containable and c_obj.contain_size <= dest_obj.slot_size
        )
        if len(out_ids) < dest_obj.num_slots and fits_size:
            out_ids.append(ov_oid)
            out_etas.append(stretch_eta_on_put(ov_eta, now_ms, dest_obj.slot_time_stretch))
            out_sub_ids.append(ov_sub_ids)
            out_sub_etas.append(stretch_eta_tuple(ov_sub_etas, now_ms, dest_obj.slot_time_stretch))
        else:
            remaining.append((ov_oid, ov_eta, ov_sub_ids, ov_sub_etas))
    return (
        tuple(out_ids),
        tuple(out_etas),
        tuple(out_sub_ids),
        tuple(out_sub_etas),
        tuple(remaining),
    )


def tile_floor_speed_mult(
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


def resolve_cross_end_metadata(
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


def consume_held_food_id(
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
        last_use = is_single_or_last_use(held_obj)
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
                drop_eta = auto_decay_eta(
                    adult_outcome.new_actor, now_ms, transition_index, epoch_seconds
                )
                return 0, ((adult_outcome.new_actor, drop_eta, (), ()),)
    return 0, ()


def resolve_dismount_drop_transition(
    *,
    orig_mount_id: int,
    player_age: float,
    world_objects: Mapping[int, ServerObjectDef],
    transition_index: TransitionIndex | None,
    world_bundle: ServerWorldBundle | None,
    sim_rng: random.Random | None,
) -> tuple[int, int, int]:
    """Evaluate `(mounted_object_id, -1)` generic drop transition for dismount."""
    if transition_index is None or world_bundle is None:
        return orig_mount_id, 0, 0
    orig_mount_obj = world_objects.get(orig_mount_id)
    drop_rule, drop_last_use = lookup_generic_drop_rule(
        transition_index, orig_mount_id, orig_mount_obj
    )
    if drop_rule is None or drop_rule.new_target <= 0:
        return orig_mount_id, 0, 0
    rng = sim_rng if sim_rng is not None else random.Random(0)  # noqa: S311
    out = evaluate_transition(
        transition_index,
        world_bundle,
        actor_id=orig_mount_id,
        target_id=-1,
        rng=rng,
        player_age=player_age,
        last_use_actor=drop_last_use,
    )
    if out.matched and out.new_target > 0:
        return out.new_target, out.move, out.desired_move_dist
    return orig_mount_id, 0, 0
