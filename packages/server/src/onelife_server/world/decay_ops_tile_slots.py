"""Ground floor and contained-slot (level 1 & 2) auto-decay processors."""

from __future__ import annotations

import random
from collections.abc import Callable

from onelife_schema import ServerWorldBundle, TileDelta

from onelife_server.core.containers import unstretch_eta_on_remove
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import (
    TransitionIndex,
    lookup_auto_decay,
    resolve_prob_set,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.decay_ops_drop import (
    FLOOR_DECAY_SLOT_INDEX,
    drop_item_to_world,
    normalize_sub_tuples,
    schedule_tile_slot_timers,
)
from onelife_server.world.timing_wheel import (
    DecayTimingWheel,
    compute_decay_duration_ms,
    encode_sub_slot_index,
)


def process_floor_decay(
    *,
    timing_wheel: DecayTimingWheel,
    grid: ChunkGrid,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    x: int,
    y: int,
    expected_floor_id: int,
    expected_eta_ms: int,
    now_ms: int,
    rng: random.Random,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    decay_events: list[AuditEventDelta],
) -> None:
    """Advance due auto-decay timer for `TileState.floor_id` (`slot_index == -2`)."""
    cur = grid.get_tile(x, y)
    if (
        cur.floor_id <= 0
        or cur.floor_id != expected_floor_id
        or cur.floor_decay_eta_ms != expected_eta_ms
    ):
        return
    rule = lookup_auto_decay(transition_index, cur.floor_id)
    if rule is None:
        return
    new_floor = rule.new_target
    if rule.target_change_chance < 1.0 and (
        rule.target_change_chance <= 0.0 or rng.random() >= rule.target_change_chance
    ):
        new_floor = rule.new_target_no_change if rule.new_target_no_change >= 0 else cur.floor_id
    new_floor = resolve_prob_set(new_floor, world_bundle.categories, rng)

    new_floor_obj = world_bundle.objects.get(new_floor) if new_floor > 0 else None
    final_floor = (
        new_floor if (new_floor > 0 and (new_floor_obj is None or new_floor_obj.floor)) else 0
    )
    next_floor_eta = 0
    if final_floor > 0:
        next_rule = lookup_auto_decay(transition_index, final_floor)
        if next_rule is not None:
            dur = compute_decay_duration_ms(next_rule, epoch_seconds=epoch_seconds)
            if dur > 0:
                next_floor_eta = now_ms + dur
                timing_wheel.schedule_tile(
                    x, y, final_floor, next_floor_eta, slot_index=FLOOR_DECAY_SLOT_INDEX
                )

    next_meta = 0 if (cur.object_id == 0 and final_floor == 0) else cur.metadata_id
    grid.set_tile(
        x,
        y,
        TileState(
            object_id=cur.object_id,
            contained_ids=cur.contained_ids,
            metadata_id=next_meta,
            decay_eta_ms=cur.decay_eta_ms,
            decay_time_stretch=cur.decay_time_stretch,
            contained_decay_etas_ms=cur.contained_decay_etas_ms,
            floor_id=final_floor,
            contained_sub_ids=cur.contained_sub_ids,
            contained_sub_etas_ms=cur.contained_sub_etas_ms,
            floor_decay_eta_ms=next_floor_eta,
        ),
    )
    c_coord, _ = world_to_chunk(x, y)
    changed_tiles_by_chunk.setdefault(c_coord, []).append(
        TileDelta(
            x=x,
            y=y,
            object_id=cur.object_id,
            contained_ids=cur.contained_ids,
            metadata_id=next_meta,
            floor_id=final_floor,
            contained_sub_ids=cur.contained_sub_ids,
        )
    )
    decay_events.append(AuditEventDelta("floor_decay", now_ms, 0, x, y, final_floor))


def process_contained_slot_decay(
    *,
    timing_wheel: DecayTimingWheel,
    grid: ChunkGrid,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    x: int,
    y: int,
    slot_idx: int,
    expected_oid: int,
    expected_eta_ms: int,
    now_ms: int,
    rng: random.Random,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    decay_events: list[AuditEventDelta],
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
) -> None:
    cur = grid.get_tile(x, y)
    if cur.object_id <= 0 or slot_idx >= len(cur.contained_ids):
        return
    if cur.contained_ids[slot_idx] != expected_oid:
        return
    if (
        slot_idx >= len(cur.contained_decay_etas_ms)
        or cur.contained_decay_etas_ms[slot_idx] != expected_eta_ms
    ):
        return
    rule = lookup_auto_decay(transition_index, expected_oid)
    if rule is None:
        cleared_etas = list(cur.contained_decay_etas_ms)
        if slot_idx < len(cleared_etas):
            cleared_etas[slot_idx] = 0
        grid.set_tile(
            x,
            y,
            TileState(
                object_id=cur.object_id,
                contained_ids=cur.contained_ids,
                metadata_id=cur.metadata_id,
                decay_eta_ms=cur.decay_eta_ms,
                decay_time_stretch=cur.decay_time_stretch,
                contained_decay_etas_ms=tuple(cleared_etas),
                floor_id=cur.floor_id,
                contained_sub_ids=cur.contained_sub_ids,
                contained_sub_etas_ms=cur.contained_sub_etas_ms,
                floor_decay_eta_ms=cur.floor_decay_eta_ms,
            ),
        )
        return

    new_oid = rule.new_target
    if rule.target_change_chance < 1.0 and (
        rule.target_change_chance <= 0.0 or rng.random() >= rule.target_change_chance
    ):
        new_oid = rule.new_target_no_change if rule.new_target_no_change >= 0 else expected_oid
    new_oid = resolve_prob_set(new_oid, world_bundle.categories, rng)

    cont_obj = world_bundle.objects.get(cur.object_id)
    stretch = cont_obj.slot_time_stretch if cont_obj is not None else 1.0

    new_ids = list(cur.contained_ids)
    new_etas = list(cur.contained_decay_etas_ms)
    while len(new_etas) < len(new_ids):
        new_etas.append(0)
    new_etas = new_etas[: len(new_ids)]

    new_sub_ids = list(cur.contained_sub_ids)
    new_sub_etas = list(cur.contained_sub_etas_ms)

    spilled_sub_items: list[tuple[int, int]] = []
    old_slot_obj = world_bundle.objects.get(expected_oid)
    old_slot_stretch = old_slot_obj.slot_time_stretch if old_slot_obj is not None else 1.0

    if new_oid <= 0:
        new_ids.pop(slot_idx)
        new_etas.pop(slot_idx)
        popped_subs = new_sub_ids.pop(slot_idx) if slot_idx < len(new_sub_ids) else ()
        popped_sub_etas = new_sub_etas.pop(slot_idx) if slot_idx < len(new_sub_etas) else ()
        for s_idx, s_oid in enumerate(popped_subs):
            if s_oid > 0:
                s_eta = popped_sub_etas[s_idx] if s_idx < len(popped_sub_etas) else 0
                spilled_sub_items.append(
                    (s_oid, unstretch_eta_on_remove(s_eta, now_ms, old_slot_stretch))
                )
        timing_wheel.cancel_all_slots(x, y)
        norm_ids_tmp, norm_etas_tmp = normalize_sub_tuples(new_sub_ids, new_sub_etas)
        schedule_tile_slot_timers(
            timing_wheel, x, y, tuple(new_ids), tuple(new_etas), norm_ids_tmp, norm_etas_tmp
        )
    else:
        next_eta = 0
        next_rule = lookup_auto_decay(transition_index, new_oid)
        if next_rule is not None:
            dur = compute_decay_duration_ms(
                next_rule, epoch_seconds=epoch_seconds, time_stretch=stretch
            )
            if dur > 0:
                next_eta = now_ms + dur
                timing_wheel.schedule_tile(x, y, new_oid, next_eta, slot_index=slot_idx)
        new_ids[slot_idx] = new_oid
        new_etas[slot_idx] = next_eta
        if new_oid != expected_oid:
            new_slot_obj = world_bundle.objects.get(new_oid)
            if new_slot_obj is not None and slot_idx < len(new_sub_ids):
                old_subs = new_sub_ids[slot_idx]
                old_sub_etas = new_sub_etas[slot_idx] if slot_idx < len(new_sub_etas) else ()
                keep_n = max(0, new_slot_obj.num_slots)
                if len(old_subs) > keep_n:
                    for s_idx in range(keep_n, len(old_subs)):
                        timing_wheel.cancel_tile(
                            x, y, slot_index=encode_sub_slot_index(slot_idx, s_idx)
                        )
                        s_oid = old_subs[s_idx]
                        if s_oid > 0:
                            s_eta = old_sub_etas[s_idx] if s_idx < len(old_sub_etas) else 0
                            spilled_sub_items.append(
                                (s_oid, unstretch_eta_on_remove(s_eta, now_ms, old_slot_stretch))
                            )
                    new_sub_ids[slot_idx] = old_subs[:keep_n]
                    if slot_idx < len(new_sub_etas):
                        new_sub_etas[slot_idx] = old_sub_etas[:keep_n]

    final_sub_ids, final_sub_etas = normalize_sub_tuples(
        new_sub_ids[: len(new_ids)], new_sub_etas[: len(new_ids)]
    )

    grid.set_tile(
        x,
        y,
        TileState(
            object_id=cur.object_id,
            contained_ids=tuple(new_ids),
            metadata_id=cur.metadata_id,
            decay_eta_ms=cur.decay_eta_ms,
            decay_time_stretch=cur.decay_time_stretch,
            contained_decay_etas_ms=tuple(new_etas),
            floor_id=cur.floor_id,
            contained_sub_ids=final_sub_ids,
            contained_sub_etas_ms=final_sub_etas,
            floor_decay_eta_ms=cur.floor_decay_eta_ms,
        ),
    )
    c_coord, _ = world_to_chunk(x, y)
    changed_tiles_by_chunk.setdefault(c_coord, []).append(
        TileDelta(
            x=x,
            y=y,
            object_id=cur.object_id,
            contained_ids=tuple(new_ids),
            metadata_id=cur.metadata_id,
            floor_id=cur.floor_id,
            contained_sub_ids=final_sub_ids,
        )
    )
    decay_events.append(AuditEventDelta("slot_decay", now_ms, 0, x, y, new_oid))
    for sp_oid, sp_eta in spilled_sub_items:
        drop_item_to_world(
            grid=grid,
            timing_wheel=timing_wheel,
            transition_index=transition_index,
            epoch_seconds=epoch_seconds,
            cx=x,
            cy=y,
            oid=sp_oid,
            eta_ms=sp_eta,
            ensure_chunk_fn=ensure_chunk_fn,
            world_objects=world_bundle.objects,
            now_ms=now_ms,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
        )


def process_contained_sub_slot_decay(
    *,
    timing_wheel: DecayTimingWheel,
    grid: ChunkGrid,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    x: int,
    y: int,
    parent_idx: int,
    sub_idx: int,
    expected_oid: int,
    expected_eta_ms: int,
    now_ms: int,
    rng: random.Random,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    decay_events: list[AuditEventDelta],
) -> None:
    """Advance due auto-decay timer for a level-2 nested item in a ground container."""
    cur = grid.get_tile(x, y)
    if (
        cur.object_id <= 0
        or parent_idx < 0
        or parent_idx >= len(cur.contained_ids)
        or parent_idx >= len(cur.contained_sub_ids)
        or sub_idx < 0
        or sub_idx >= len(cur.contained_sub_ids[parent_idx])
    ):
        return
    if cur.contained_sub_ids[parent_idx][sub_idx] != expected_oid:
        return
    if (
        parent_idx >= len(cur.contained_sub_etas_ms)
        or sub_idx >= len(cur.contained_sub_etas_ms[parent_idx])
        or cur.contained_sub_etas_ms[parent_idx][sub_idx] != expected_eta_ms
    ):
        return
    rule = lookup_auto_decay(transition_index, expected_oid)
    all_sub_ids = [list(s) for s in cur.contained_sub_ids]
    all_sub_etas = [list(s) for s in cur.contained_sub_etas_ms]
    while len(all_sub_etas) < len(all_sub_ids):
        all_sub_etas.append([])
    while len(all_sub_etas[parent_idx]) < len(all_sub_ids[parent_idx]):
        all_sub_etas[parent_idx].append(0)

    if rule is None:
        all_sub_etas[parent_idx][sub_idx] = 0
        final_sub_ids, final_sub_etas = normalize_sub_tuples(
            [tuple(s) for s in all_sub_ids], [tuple(s) for s in all_sub_etas]
        )
        grid.set_tile(
            x,
            y,
            TileState(
                object_id=cur.object_id,
                contained_ids=cur.contained_ids,
                metadata_id=cur.metadata_id,
                decay_eta_ms=cur.decay_eta_ms,
                decay_time_stretch=cur.decay_time_stretch,
                contained_decay_etas_ms=cur.contained_decay_etas_ms,
                floor_id=cur.floor_id,
                contained_sub_ids=final_sub_ids,
                contained_sub_etas_ms=final_sub_etas,
                floor_decay_eta_ms=cur.floor_decay_eta_ms,
            ),
        )
        return

    new_oid = rule.new_target
    if rule.target_change_chance < 1.0 and (
        rule.target_change_chance <= 0.0 or rng.random() >= rule.target_change_chance
    ):
        new_oid = rule.new_target_no_change if rule.new_target_no_change >= 0 else expected_oid
    new_oid = resolve_prob_set(new_oid, world_bundle.categories, rng)

    inner_cont_obj = world_bundle.objects.get(cur.contained_ids[parent_idx])
    stretch = inner_cont_obj.slot_time_stretch if inner_cont_obj is not None else 1.0

    if new_oid <= 0:
        all_sub_ids[parent_idx].pop(sub_idx)
        all_sub_etas[parent_idx].pop(sub_idx)
        final_sub_ids, final_sub_etas = normalize_sub_tuples(
            [tuple(s) for s in all_sub_ids], [tuple(s) for s in all_sub_etas]
        )
        timing_wheel.cancel_all_slots(x, y)
        schedule_tile_slot_timers(
            timing_wheel,
            x,
            y,
            cur.contained_ids,
            cur.contained_decay_etas_ms,
            final_sub_ids,
            final_sub_etas,
        )
    else:
        next_eta = 0
        next_rule = lookup_auto_decay(transition_index, new_oid)
        if next_rule is not None:
            dur = compute_decay_duration_ms(
                next_rule, epoch_seconds=epoch_seconds, time_stretch=stretch
            )
            if dur > 0:
                next_eta = now_ms + dur
                timing_wheel.schedule_tile(
                    x,
                    y,
                    new_oid,
                    next_eta,
                    slot_index=encode_sub_slot_index(parent_idx, sub_idx),
                )
        all_sub_ids[parent_idx][sub_idx] = new_oid
        all_sub_etas[parent_idx][sub_idx] = next_eta
        final_sub_ids, final_sub_etas = normalize_sub_tuples(
            [tuple(s) for s in all_sub_ids], [tuple(s) for s in all_sub_etas]
        )

    grid.set_tile(
        x,
        y,
        TileState(
            object_id=cur.object_id,
            contained_ids=cur.contained_ids,
            metadata_id=cur.metadata_id,
            decay_eta_ms=cur.decay_eta_ms,
            decay_time_stretch=cur.decay_time_stretch,
            contained_decay_etas_ms=cur.contained_decay_etas_ms,
            floor_id=cur.floor_id,
            contained_sub_ids=final_sub_ids,
            contained_sub_etas_ms=final_sub_etas,
            floor_decay_eta_ms=cur.floor_decay_eta_ms,
        ),
    )
    c_coord, _ = world_to_chunk(x, y)
    changed_tiles_by_chunk.setdefault(c_coord, []).append(
        TileDelta(
            x=x,
            y=y,
            object_id=cur.object_id,
            contained_ids=cur.contained_ids,
            metadata_id=cur.metadata_id,
            floor_id=cur.floor_id,
            contained_sub_ids=final_sub_ids,
        )
    )
    decay_events.append(AuditEventDelta("sub_slot_decay", now_ms, 0, x, y, new_oid))
