"""AnimalMotionTask model and single-step 20Hz execution logic."""

from __future__ import annotations

import random
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ServerObjectDef, ServerWorldBundle, TileDelta, TransitionRule

from onelife_server.core.containers import (
    move_contained_metadata_ids,
    transform_container_contents_with_subs,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import (
    TransitionIndex,
    lookup_auto_decay,
    resolve_prob_set,
)
from onelife_server.world.advanced_ops import GridTileView
from onelife_server.world.animal_motion_path import (
    FLOOR_DECAY_SLOT_INDEX,
    compute_fallback_decay_eta,
    is_cyclic_natural_decay,
    is_passable_doorway,
    lookup_moving_object_transition,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.timing_wheel import (
    DecayTimingWheel,
    compute_decay_duration_ms,
    encode_sub_slot_index,
)

if TYPE_CHECKING:
    from onelife_server.world.property_ops import PropertyManager

DOMESTIC_ANIMAL_OBJECT_IDS: frozenset[int] = frozenset({575})
DOMESTIC_ANIMAL_KEYWORDS: tuple[str, ...] = (
    "domestic",
    "tame",
    "sheared",
    "shorn",
    "milked",
    "saddled",
    "harnessed",
    "penned",
)


def is_domestic_or_persistent_animal(obj: ServerObjectDef | None) -> bool:
    """Return True for domestic/livestock animals whose coordinates should persist."""
    if obj is None:
        return False
    if obj.id in DOMESTIC_ANIMAL_OBJECT_IDS:
        return True
    low = f"{obj.base_name} {obj.raw_description}".lower()
    return any(kw in low for kw in DOMESTIC_ANIMAL_KEYWORDS)


@dataclass
class AnimalMotionTask:
    """In-flight tile-by-tile animal movement task executed at 20Hz."""

    x: int
    y: int
    object_id: int
    path: list[tuple[int, int]]
    step_duration_ms: int
    next_step_at_ms: int
    time_stretch: float = 1.0
    ephemeral: bool = True
    facing: int = 1
    source_object_id: int = 0


def schedule_post_motion_decay(
    *,
    x: int,
    y: int,
    oid: int,
    time_stretch: float,
    now_ms: int,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    epoch_seconds: int,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
) -> None:
    cur = grid.get_tile(x, y)
    if cur.object_id != oid:
        return
    next_rule = lookup_auto_decay(transition_index, oid)
    if next_rule is None:
        return
    dur_ms = compute_decay_duration_ms(
        next_rule, epoch_seconds=epoch_seconds, time_stretch=time_stretch
    )
    if dur_ms <= 0:
        return
    next_eta = now_ms + dur_ms
    ephemeral = (
        not cur.contained_ids
        and cur.metadata_id <= 0
        and is_cyclic_natural_decay(oid, next_rule, transition_index, world_objects=world_objects)
    )
    grid.set_tile(
        x,
        y,
        msgspec.structs.replace(cur, decay_eta_ms=next_eta, decay_time_stretch=time_stretch),
        mark_dirty=not ephemeral,
    )
    timing_wheel.schedule_tile(
        x,
        y,
        oid,
        next_eta,
        slot_index=-1,
        time_stretch=time_stretch,
        ephemeral=ephemeral,
    )


def execute_one_step(
    task: AnimalMotionTask,
    *,
    now_ms: int,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    decay_events: list[AuditEventDelta],
    deferred_dirty_chunks: set[ChunkCoord] | None = None,
    property_manager: PropertyManager | None = None,
) -> bool:
    """Advance `task` by one tile. Returns True if task should remain active."""

    def _sched_post(px: int, py: int, p_oid: int) -> None:
        schedule_post_motion_decay(
            x=px,
            y=py,
            oid=p_oid,
            time_stretch=task.time_stretch,
            now_ms=now_ms,
            grid=grid,
            timing_wheel=timing_wheel,
            transition_index=transition_index,
            epoch_seconds=epoch_seconds,
            world_objects=world_bundle.objects,
        )

    cur = grid.get_tile(task.x, task.y)
    if cur.object_id != task.object_id:
        return False
    if not task.path:
        _sched_post(task.x, task.y, task.object_id)
        return False

    nx, ny = task.path.pop(0)
    dest_cc, _ = world_to_chunk(nx, ny)
    tile_view = GridTileView(grid)
    mid_door_closed = False
    if abs(nx - task.x) + abs(ny - task.y) == 2 and (nx == task.x or ny == task.y):
        mid_x, mid_y = (task.x + nx) // 2, (task.y + ny) // 2
        mid_cc, _ = world_to_chunk(mid_x, mid_y)
        mid_tile = grid.get_tile(mid_x, mid_y) if grid.has_chunk(mid_cc) else None
        mid_door_closed = mid_tile is None or (
            mid_tile.object_id > 0
            and not is_passable_doorway(mid_x, mid_y, grid, world_bundle.objects)
        )
    dest_existing = grid.get_tile(nx, ny) if grid.has_chunk(dest_cc) else TileState(object_id=0)
    move_rule: TransitionRule | None = None
    if grid.has_chunk(dest_cc):
        if task.source_object_id > 0 and task.source_object_id != task.object_id:
            move_rule = lookup_moving_object_transition(
                transition_index,
                task.source_object_id,
                dest_existing.object_id,
                dest_existing.floor_id,
            )
        if move_rule is None:
            move_rule = lookup_moving_object_transition(
                transition_index,
                task.object_id,
                dest_existing.object_id,
                dest_existing.floor_id,
            )
    has_collision_rule = dest_existing.object_id != 0 and move_rule is not None
    if (
        mid_door_closed
        or not grid.has_chunk(dest_cc)
        or (dest_existing.object_id != 0 and not has_collision_rule)
        or (not has_collision_rule and is_tile_blocked(nx, ny, tile_view, world_bundle.objects))
    ):
        _sched_post(task.x, task.y, task.object_id)
        return False

    orig_x, orig_y = task.x, task.y
    orig_cc, _ = world_to_chunk(orig_x, orig_y)
    cross_chunk = orig_cc != dest_cc
    facing = 1 if nx > orig_x else (-1 if nx < orig_x else task.facing)
    task.facing = facing
    orig_source_oid = task.source_object_id
    task.source_object_id = 0

    orig_new_oid = 0
    orig_new_eta = 0
    orig_new_floor = cur.floor_id
    orig_new_floor_eta = cur.floor_decay_eta_ms
    dest_new_oid = task.object_id
    dest_new_floor = dest_existing.floor_id
    dest_new_floor_eta = dest_existing.floor_decay_eta_ms

    if move_rule is not None:
        step_rng = random.Random(now_ms ^ (orig_x * 73856093) ^ (orig_y * 19349663))  # noqa: S311
        new_actor = move_rule.new_actor
        if move_rule.actor_change_chance < 1.0 and (
            move_rule.actor_change_chance <= 0.0
            or step_rng.random() >= move_rule.actor_change_chance
        ):
            new_actor = move_rule.new_actor_no_change if move_rule.new_actor_no_change >= 0 else 0
        new_actor = resolve_prob_set(new_actor, world_bundle.categories, step_rng)
        if has_collision_rule and move_rule.new_actor == 0 and new_actor == 0:
            leave_rule: TransitionRule | None = None
            if orig_source_oid > 0:
                leave_rule = transition_index.by_key.get((orig_source_oid, -1, False, False))
                if leave_rule is None and (
                    task.object_id != orig_source_oid or task.object_id == 4425
                ):
                    leave_rule = transition_index.by_key.get((task.object_id, -1, False, False))
            elif task.object_id == 4425:
                leave_rule = transition_index.by_key.get((task.object_id, -1, False, False))
            if leave_rule is not None:
                leave_actor = leave_rule.new_actor
                if leave_rule.actor_change_chance < 1.0 and (
                    leave_rule.actor_change_chance <= 0.0
                    or step_rng.random() >= leave_rule.actor_change_chance
                ):
                    leave_actor = (
                        leave_rule.new_actor_no_change if leave_rule.new_actor_no_change >= 0 else 0
                    )
                new_actor = resolve_prob_set(leave_actor, world_bundle.categories, step_rng)
        new_target = move_rule.new_target
        if move_rule.target_change_chance < 1.0 and (
            move_rule.target_change_chance <= 0.0
            or step_rng.random() >= move_rule.target_change_chance
        ):
            new_target = (
                move_rule.new_target_no_change
                if move_rule.new_target_no_change >= 0
                else task.object_id
            )
        new_target = resolve_prob_set(new_target, world_bundle.categories, step_rng)

        if new_actor > 0:
            na_obj = world_bundle.objects.get(new_actor)
            if na_obj is not None and na_obj.floor:
                orig_new_oid = 0
                orig_new_floor = new_actor
                orig_new_floor_eta = compute_fallback_decay_eta(
                    new_actor, 1.0, now_ms, transition_index, epoch_seconds
                )
            else:
                orig_new_oid = new_actor
                orig_new_eta = compute_fallback_decay_eta(
                    new_actor, 1.0, now_ms, transition_index, epoch_seconds
                )
        if new_target > 0:
            nt_obj = world_bundle.objects.get(new_target)
            if nt_obj is not None and nt_obj.floor:
                dest_new_oid = 0
                dest_new_floor = new_target
                dest_new_floor_eta = compute_fallback_decay_eta(
                    new_target, 1.0, now_ms, transition_index, epoch_seconds
                )
            else:
                dest_new_oid = new_target
        else:
            dest_new_oid = 0

    # Mark chunks dirty immediately for non-ephemeral/domestic/carried animals, cross-chunk
    # moves, or terrain-mutating transitions; defer wild intra-chunk moves until eviction.
    is_domestic = (
        is_domestic_or_persistent_animal(world_bundle.objects.get(task.object_id))
        or is_domestic_or_persistent_animal(world_bundle.objects.get(dest_new_oid))
        or cur.metadata_id > 0
        or bool(cur.contained_ids)
    )
    mark_dirty = (not task.ephemeral) or is_domestic or cross_chunk or (move_rule is not None)
    fallback_eta = (
        compute_fallback_decay_eta(
            dest_new_oid, task.time_stretch, now_ms, transition_index, epoch_seconds
        )
        if dest_new_oid > 0
        else 0
    )

    # Update origin tile (either cleared or left behind by leave/collision transition)
    grid.set_tile(
        orig_x,
        orig_y,
        TileState(
            object_id=orig_new_oid,
            decay_eta_ms=orig_new_eta,
            floor_id=orig_new_floor,
            floor_decay_eta_ms=orig_new_floor_eta,
        ),
        mark_dirty=mark_dirty,
    )
    timing_wheel.cancel_all_slots(orig_x, orig_y)
    if orig_new_oid > 0 and orig_new_eta > 0:
        orule = lookup_auto_decay(transition_index, orig_new_oid)
        oeph = bool(
            orule
            and is_cyclic_natural_decay(
                orig_new_oid, orule, transition_index, world_objects=world_bundle.objects
            )
        )
        timing_wheel.schedule_tile(
            orig_x, orig_y, orig_new_oid, orig_new_eta, slot_index=-1, ephemeral=oeph
        )
    else:
        timing_wheel.cancel_tile(orig_x, orig_y, slot_index=-1)
    if orig_new_floor != cur.floor_id:
        if orig_new_floor > 0 and orig_new_floor_eta > 0:
            timing_wheel.schedule_tile(
                orig_x,
                orig_y,
                orig_new_floor,
                orig_new_floor_eta,
                slot_index=FLOOR_DECAY_SLOT_INDEX,
            )
        else:
            timing_wheel.cancel_tile(orig_x, orig_y, slot_index=FLOOR_DECAY_SLOT_INDEX)
    if property_manager is not None and cur.object_id != orig_new_oid:
        property_manager.on_tile_changed(
            orig_x,
            orig_y,
            old_oid=cur.object_id,
            new_oid=orig_new_oid,
            actor=None,
            world_objects=world_bundle.objects,
            now_ms=now_ms,
        )
    changed_tiles_by_chunk.setdefault(orig_cc, []).append(
        TileDelta(x=orig_x, y=orig_y, object_id=orig_new_oid, floor_id=orig_new_floor)
    )

    # Place moving object (or transformed result) on destination tile
    overflow_items: tuple[tuple[int, int, tuple[int, ...], tuple[int, ...]], ...] = ()
    if dest_new_oid == task.object_id:
        dest_contained_ids = cur.contained_ids
        dest_contained_etas = cur.contained_decay_etas_ms
        dest_sub_ids = cur.contained_sub_ids
        dest_sub_etas = cur.contained_sub_etas_ms
    else:
        (
            dest_contained_ids,
            dest_contained_etas,
            raw_sub_ids,
            raw_sub_etas,
            overflow_items,
        ) = transform_container_contents_with_subs(
            world_bundle.objects,
            task.object_id,
            dest_new_oid,
            cur.contained_ids,
            cur.contained_decay_etas_ms,
            cur.contained_sub_ids,
            cur.contained_sub_etas_ms,
            now_ms,
        )
        dest_sub_ids = raw_sub_ids if any(raw_sub_ids) else ()
        dest_sub_etas = raw_sub_etas if dest_sub_ids else ()
    if cur.contained_ids:
        move_contained_metadata_ids(
            ("ground", orig_x, orig_y),
            task.object_id,
            ("ground", nx, ny),
            dest_new_oid,
            dest_contained_ids if dest_new_oid > 0 else (),
            src_contained_ids=cur.contained_ids,
        )
    dest_meta = 0 if dest_new_oid == 0 else (cur.metadata_id or dest_existing.metadata_id)
    grid.set_tile(
        nx,
        ny,
        TileState(
            object_id=dest_new_oid,
            contained_ids=dest_contained_ids,
            metadata_id=dest_meta,
            decay_eta_ms=fallback_eta,
            decay_time_stretch=task.time_stretch if dest_new_oid > 0 else 1.0,
            contained_decay_etas_ms=dest_contained_etas,
            floor_id=dest_new_floor,
            contained_sub_ids=dest_sub_ids,
            contained_sub_etas_ms=dest_sub_etas,
            floor_decay_eta_ms=dest_new_floor_eta,
        ),
        mark_dirty=mark_dirty,
    )
    if cross_chunk:
        grid.touch_chunk(dest_cc, now_ms)
    timing_wheel.cancel_all_slots(nx, ny)
    timing_wheel.cancel_tile(nx, ny, slot_index=-1)
    if overflow_items:
        from onelife_server.world.decay_ops import drop_item_to_world

        for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in overflow_items:
            drop_item_to_world(
                grid=grid,
                timing_wheel=timing_wheel,
                transition_index=transition_index,
                epoch_seconds=epoch_seconds,
                cx=nx,
                cy=ny,
                oid=ov_oid,
                eta_ms=ov_eta,
                contained_ids=ov_sub_ids,
                contained_etas_ms=ov_sub_etas,
                world_objects=world_bundle.objects,
                now_ms=now_ms,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
            )
    if dest_new_floor != dest_existing.floor_id:
        if dest_new_floor > 0 and dest_new_floor_eta > 0:
            timing_wheel.schedule_tile(
                nx, ny, dest_new_floor, dest_new_floor_eta, slot_index=FLOOR_DECAY_SLOT_INDEX
            )
        else:
            timing_wheel.cancel_tile(nx, ny, slot_index=FLOOR_DECAY_SLOT_INDEX)
    for idx, (c_oid, c_eta) in enumerate(
        zip(dest_contained_ids, dest_contained_etas, strict=False)
    ):
        if c_oid > 0 and c_eta > 0:
            timing_wheel.schedule_tile(nx, ny, c_oid, c_eta, slot_index=idx)
    for p_idx, (s_ids, s_etas) in enumerate(zip(dest_sub_ids, dest_sub_etas, strict=False)):
        for s_idx, (s_oid, s_eta) in enumerate(zip(s_ids, s_etas, strict=False)):
            if s_oid > 0 and s_eta > 0:
                timing_wheel.schedule_tile(
                    nx, ny, s_oid, s_eta, slot_index=encode_sub_slot_index(p_idx, s_idx)
                )

    if property_manager is not None and dest_existing.object_id != dest_new_oid:
        property_manager.on_tile_changed(
            nx,
            ny,
            old_oid=dest_existing.object_id,
            new_oid=dest_new_oid,
            actor=None,
            world_objects=world_bundle.objects,
            now_ms=now_ms,
        )
    changed_tiles_by_chunk.setdefault(dest_cc, []).append(
        TileDelta(
            x=nx,
            y=ny,
            object_id=dest_new_oid,
            contained_ids=dest_contained_ids,
            metadata_id=dest_meta,
            floor_id=dest_new_floor,
            from_x=orig_x,
            from_y=orig_y,
            move_duration_ms=task.step_duration_ms,
            facing=facing,
            contained_sub_ids=dest_sub_ids,
        )
    )
    _ = decay_events
    if deferred_dirty_chunks is not None:
        if mark_dirty:
            deferred_dirty_chunks.discard(orig_cc)
            deferred_dirty_chunks.discard(dest_cc)
        else:
            deferred_dirty_chunks.add(orig_cc)

    transformed = dest_new_oid != task.object_id
    task.object_id = dest_new_oid
    task.x, task.y = nx, ny
    task.next_step_at_ms = now_ms + task.step_duration_ms
    if transformed:
        task.path.clear()

    if dest_new_oid <= 0:
        return False

    if not task.path:
        _sched_post(nx, ny, dest_new_oid)
        return False
    return True
