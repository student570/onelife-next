"""Tile delta application, overflow drop retry, and use-triggered animal motion."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from onelife_schema import ServerObjectDef, ServerWorldBundle, TileDelta, TransitionRule

from onelife_server.core.step_kernel import AuditEventDelta, StepDeltas
from onelife_server.core.transition_engine import TransitionIndex
from onelife_server.observability.logging import get_logger
from onelife_server.world.biome_gen import generate_chunk_if_absent
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.decay_ops import FLOOR_DECAY_SLOT_INDEX, drop_item_to_world
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel, encode_sub_slot_index

if TYPE_CHECKING:
    from onelife_server.world.animal_motion import AnimalMotionManager
    from onelife_server.world.property_ops import PropertyManager

_log = get_logger("delta_applier")

PendingOverflowDrop = tuple[int, int, int, int, tuple[int, ...], tuple[int, ...]]


def drop_overflow_with_retry(
    *,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    epoch_seconds: int,
    cx: int,
    cy: int,
    oid: int,
    eta_ms: int,
    now_ms: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
    contained_ids: tuple[int, ...] = (),
    contained_etas_ms: tuple[int, ...] = (),
) -> None:
    spot = drop_item_to_world(
        grid=grid,
        timing_wheel=timing_wheel,
        transition_index=transition_index,
        epoch_seconds=epoch_seconds,
        cx=cx,
        cy=cy,
        oid=oid,
        eta_ms=eta_ms,
        contained_ids=contained_ids,
        contained_etas_ms=contained_etas_ms,
        max_radius=8,
        ensure_chunk_fn=ensure_chunk_fn,
        world_objects=world_objects,
        now_ms=now_ms,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
    )
    if spot is None:
        spot = drop_item_to_world(
            grid=grid,
            timing_wheel=timing_wheel,
            transition_index=transition_index,
            epoch_seconds=epoch_seconds,
            cx=cx,
            cy=cy,
            oid=oid,
            eta_ms=eta_ms,
            contained_ids=contained_ids,
            contained_etas_ms=contained_etas_ms,
            max_radius=16,
            ensure_chunk_fn=ensure_chunk_fn,
            world_objects=world_objects,
            now_ms=now_ms,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
        )
    if spot is None:
        _log.warning("overflow_drop_failed", cx=cx, cy=cy, object_id=oid)


def apply_tile_changes(
    *,
    deltas: StepDeltas,
    entities: EntityTable,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    rng_seed: int,
    epoch_seconds: int,
    now_ms: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    tick_rng: random.Random | None = None,
    animal_motion: AnimalMotionManager | None = None,
    property_manager: PropertyManager | None = None,
    audit_events_out: list[AuditEventDelta] | None = None,
    pending_overflows: list[PendingOverflowDrop] | None = None,
) -> dict[tuple[int, int], tuple[int, int]]:
    """Apply all tile changes from a tick and return `(src -> dest)` moved tile coords."""
    moved_coords: dict[tuple[int, int], tuple[int, int]] = {}
    deferred_overflows: list[PendingOverflowDrop] = (
        pending_overflows if pending_overflows is not None else []
    )
    for tc in deltas.tile_changes:
        prev_tile = grid.get_tile(tc.x, tc.y)
        tc_sub_ids = tc.contained_sub_ids if tc.contained_ids else ()
        tc_sub_etas = tc.contained_sub_etas_ms if tc.contained_ids else ()
        floor_changed = tc.floor_id != prev_tile.floor_id
        if tc.floor_id <= 0:
            next_floor_decay_eta = 0
        elif tc.floor_decay_eta_ms > 0:
            next_floor_decay_eta = tc.floor_decay_eta_ms
        elif not floor_changed:
            next_floor_decay_eta = prev_tile.floor_decay_eta_ms
        else:
            next_floor_decay_eta = 0
        st = TileState(
            tc.new_object_id,
            tc.contained_ids,
            tc.metadata_id,
            tc.decay_eta_ms,
            tc.decay_time_stretch,
            tc.contained_decay_etas_ms,
            tc.floor_id,
            tc_sub_ids,
            tc_sub_etas,
            next_floor_decay_eta,
        )
        dest_x, dest_y = tc.x, tc.y
        dest_floor = tc.floor_id
        dest_meta = tc.metadata_id
        dest_prev_oid = prev_tile.object_id
        moved = False
        if animal_motion is not None:
            animal_motion.cancel_at(tc.x, tc.y)
        grid.set_tile(tc.x, tc.y, st)

        if tc.floor_id > 0 and tc.floor_decay_eta_ms > 0:
            timing_wheel.schedule_tile(
                tc.x,
                tc.y,
                tc.floor_id,
                tc.floor_decay_eta_ms,
                slot_index=FLOOR_DECAY_SLOT_INDEX,
            )
        elif tc.floor_id == 0 or (floor_changed and tc.floor_decay_eta_ms <= 0):
            timing_wheel.cancel_tile(tc.x, tc.y, slot_index=FLOOR_DECAY_SLOT_INDEX)

        if tc.move_mode > 0 and tc.new_object_id > 0:
            move_rule = TransitionRule(
                actor=0,
                target=tc.new_object_id,
                new_actor=0,
                new_target=tc.new_object_id,
                auto_decay_seconds=0,
                epoch_auto_decay=0,
                last_use_actor=False,
                last_use_target=False,
                reverse_use_actor=False,
                reverse_use_target=False,
                no_use_actor=False,
                no_use_target=False,
                move=tc.move_mode,
                desired_move_dist=tc.desired_move_dist,
                actor_min_use_fraction=0.0,
                target_min_use_fraction=0.0,
                actor_change_chance=1.0,
                target_change_chance=1.0,
                new_actor_no_change=-1,
                new_target_no_change=-1,
                source_kind="use_move",
            )
            step_rng = (
                tick_rng if tick_rng is not None else random.Random(rng_seed ^ now_ms ^ tc.x ^ tc.y)  # noqa: S311
            )
            if animal_motion is not None:
                from onelife_server.world.animal_motion import plan_animal_path

                path = plan_animal_path(
                    x=tc.x,
                    y=tc.y,
                    rule=move_rule,
                    players=entities.all_entities(),
                    grid=grid,
                    world_objects=world_bundle.objects,
                    rng=step_rng,
                    moving_oid=tc.new_object_id,
                    source_oid=prev_tile.object_id,
                    transition_index=transition_index,
                )
                if path:
                    first_step = path[0]
                    dest_prev_oid = grid.get_tile(first_step[0], first_step[1]).object_id
                    motion_events: list[AuditEventDelta] = []
                    moved_first = animal_motion.start_motion(
                        x=tc.x,
                        y=tc.y,
                        object_id=tc.new_object_id,
                        path=path,
                        now_ms=now_ms,
                        time_stretch=tc.decay_time_stretch,
                        ephemeral=False,
                        grid=grid,
                        timing_wheel=timing_wheel,
                        transition_index=transition_index,
                        world_bundle=world_bundle,
                        epoch_seconds=epoch_seconds,
                        changed_tiles_by_chunk=changed_tiles_by_chunk,
                        decay_events=motion_events,
                        source_object_id=prev_tile.object_id,
                    )
                    if moved_first:
                        moved_coords[(tc.x, tc.y)] = first_step
                    else:
                        first_step = (tc.x, tc.y)
                        stay_cc, _ = world_to_chunk(tc.x, tc.y)
                        changed_tiles_by_chunk.setdefault(stay_cc, []).append(
                            TileDelta(
                                x=tc.x,
                                y=tc.y,
                                object_id=tc.new_object_id,
                                contained_ids=tc.contained_ids,
                                metadata_id=tc.metadata_id,
                                floor_id=tc.floor_id,
                                contained_sub_ids=tc_sub_ids,
                            )
                        )
                    if audit_events_out is not None and motion_events:
                        audit_events_out.extend(motion_events)
                    if property_manager is not None:
                        actor_ent = (
                            entities.get_by_entity_id(tc.actor_entity_id)
                            if tc.actor_entity_id > 0
                            else None
                        )
                        property_manager.on_tile_changed(
                            tc.x,
                            tc.y,
                            old_oid=prev_tile.object_id,
                            new_oid=grid.get_tile(tc.x, tc.y).object_id,
                            actor=actor_ent,
                            world_objects=world_bundle.objects,
                            now_ms=now_ms,
                            grid=grid,
                        )
                        if first_step != (tc.x, tc.y):
                            property_manager.on_tile_changed(
                                first_step[0],
                                first_step[1],
                                old_oid=dest_prev_oid,
                                new_oid=grid.get_tile(first_step[0], first_step[1]).object_id,
                                actor=actor_ent,
                                world_objects=world_bundle.objects,
                                now_ms=now_ms,
                                grid=grid,
                            )
                    for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in tc.overflow_drops:
                        deferred_overflows.append(
                            (first_step[0], first_step[1], ov_oid, ov_eta, ov_sub_ids, ov_sub_etas)
                        )
                    continue
            else:
                from onelife_server.world.advanced_ops import compute_animal_step

                step = compute_animal_step(
                    x=tc.x,
                    y=tc.y,
                    rule=move_rule,
                    players=entities.all_entities(),
                    grid=grid,
                    world_objects=world_bundle.objects,
                    rng=step_rng,
                    ensure_chunk_fn=(
                        ensure_chunk_fn
                        if ensure_chunk_fn is not None
                        else (lambda cc: generate_chunk_if_absent(grid, cc, world_bundle, rng_seed))
                    ),
                )
                if step != (tc.x, tc.y):
                    dest_x, dest_y = step
                    moved = True
                    moved_coords[(tc.x, tc.y)] = (dest_x, dest_y)
                    grid.set_tile(
                        tc.x,
                        tc.y,
                        TileState(
                            object_id=0,
                            floor_id=tc.floor_id,
                            floor_decay_eta_ms=next_floor_decay_eta,
                        ),
                    )
                    timing_wheel.cancel_tile(tc.x, tc.y, slot_index=-1)
                    timing_wheel.cancel_all_slots(tc.x, tc.y)
                    orig_cc, _ = world_to_chunk(tc.x, tc.y)
                    changed_tiles_by_chunk.setdefault(orig_cc, []).append(
                        TileDelta(tc.x, tc.y, 0, floor_id=tc.floor_id)
                    )
                    dest_existing = grid.get_tile(dest_x, dest_y)
                    dest_prev_oid = dest_existing.object_id
                    dest_floor = dest_existing.floor_id
                    dest_meta = tc.metadata_id if tc.metadata_id > 0 else dest_existing.metadata_id
                    st = TileState(
                        tc.new_object_id,
                        tc.contained_ids,
                        dest_meta,
                        tc.decay_eta_ms,
                        tc.decay_time_stretch,
                        tc.contained_decay_etas_ms,
                        dest_floor,
                        tc_sub_ids,
                        tc_sub_etas,
                        dest_existing.floor_decay_eta_ms,
                    )
                    grid.set_tile(dest_x, dest_y, st)

        if tc.decay_eta_ms > 0:
            timing_wheel.schedule_tile(
                dest_x,
                dest_y,
                tc.new_object_id,
                tc.decay_eta_ms,
                slot_index=-1,
                time_stretch=tc.decay_time_stretch,
            )
        else:
            timing_wheel.cancel_tile(dest_x, dest_y, slot_index=-1)
        timing_wheel.cancel_all_slots(dest_x, dest_y)
        for idx, (c_oid, c_eta) in enumerate(
            zip(tc.contained_ids, tc.contained_decay_etas_ms, strict=False)
        ):
            if c_oid > 0 and c_eta > 0:
                timing_wheel.schedule_tile(dest_x, dest_y, c_oid, c_eta, slot_index=idx)
        for p_idx, (s_ids, s_etas) in enumerate(zip(tc_sub_ids, tc_sub_etas, strict=False)):
            for s_idx, (s_oid, s_eta) in enumerate(zip(s_ids, s_etas, strict=False)):
                if s_oid > 0 and s_eta > 0:
                    timing_wheel.schedule_tile(
                        dest_x,
                        dest_y,
                        s_oid,
                        s_eta,
                        slot_index=encode_sub_slot_index(p_idx, s_idx),
                    )
        c_coord, _ = world_to_chunk(dest_x, dest_y)
        td = TileDelta(
            dest_x,
            dest_y,
            tc.new_object_id,
            contained_ids=tc.contained_ids,
            metadata_id=dest_meta,
            floor_id=dest_floor,
            contained_sub_ids=tc_sub_ids,
        )
        if property_manager is not None:
            actor_ent = (
                entities.get_by_entity_id(tc.actor_entity_id) if tc.actor_entity_id > 0 else None
            )
            if moved:
                property_manager.on_tile_changed(
                    tc.x,
                    tc.y,
                    old_oid=prev_tile.object_id,
                    new_oid=0,
                    actor=actor_ent,
                    world_objects=world_bundle.objects,
                    now_ms=now_ms,
                    grid=grid,
                )
            property_manager.on_tile_changed(
                dest_x,
                dest_y,
                old_oid=dest_prev_oid,
                new_oid=tc.new_object_id,
                actor=actor_ent,
                world_objects=world_bundle.objects,
                now_ms=now_ms,
                grid=grid,
            )
        changed_tiles_by_chunk.setdefault(c_coord, []).append(td)
        for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in tc.overflow_drops:
            deferred_overflows.append((dest_x, dest_y, ov_oid, ov_eta, ov_sub_ids, ov_sub_etas))

    if pending_overflows is None:
        for cx, cy, ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in deferred_overflows:
            drop_overflow_with_retry(
                grid=grid,
                timing_wheel=timing_wheel,
                transition_index=transition_index,
                epoch_seconds=epoch_seconds,
                cx=cx,
                cy=cy,
                oid=ov_oid,
                eta_ms=ov_eta,
                now_ms=now_ms,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
                ensure_chunk_fn=ensure_chunk_fn,
                world_objects=world_bundle.objects,
                contained_ids=ov_sub_ids,
                contained_etas_ms=ov_sub_etas,
            )

    return moved_coords
