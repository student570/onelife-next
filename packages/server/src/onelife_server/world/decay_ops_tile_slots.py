"""Ground floor and contained-slot (level 1 & 2) auto-decay processors."""

from __future__ import annotations

import random
from collections.abc import Callable

import msgspec
from onelife_schema import ServerObjectDef, ServerWorldBundle, TileDelta, TransitionRule

from onelife_server.core.containers import (
    pop_contained_metadata_id,
    unstretch_eta_on_remove,
    update_slot_oid_metadata,
)
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import (
    TransitionIndex,
    lookup_auto_decay,
    resolve_prob_set,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.decay_ops_drop import (
    FLOOR_DECAY_SLOT_INDEX,
    drop_item_to_world,
    filter_restretch_sub_slots,
    normalize_sub_tuples,
    schedule_tile_slot_timers,
)
from onelife_server.world.timing_wheel import (
    DecayTimingWheel,
    compute_decay_duration_ms,
    encode_sub_slot_index,
)
from onelife_server.world.tutorial_ops import override_tutorial_fire_decay


def _fits_container(cont_obj: ServerObjectDef | None, item_obj: ServerObjectDef | None) -> bool:
    return (
        cont_obj is None
        or item_obj is None
        or (
            item_obj.containable
            and not item_obj.permanent
            and item_obj.contain_size <= cont_obj.slot_size
        )
    )


def _resolve_decay_target(
    rule: TransitionRule, cur_oid: int, world_bundle: ServerWorldBundle, rng: random.Random
) -> int:
    new_oid = rule.new_target
    if rule.target_change_chance < 1.0 and (
        rule.target_change_chance <= 0.0 or rng.random() >= rule.target_change_chance
    ):
        new_oid = rule.new_target_no_change if rule.new_target_no_change >= 0 else cur_oid
    return resolve_prob_set(new_oid, world_bundle.categories, rng)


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
        grid.set_tile(x, y, msgspec.structs.replace(cur, floor_decay_eta_ms=0))
        return
    new_floor = _resolve_decay_target(rule, cur.floor_id, world_bundle, rng)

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
        msgspec.structs.replace(
            cur,
            metadata_id=next_meta,
            floor_id=final_floor,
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
    is_tutorial: bool = False,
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
            x, y, msgspec.structs.replace(cur, contained_decay_etas_ms=tuple(cleared_etas))
        )
        return

    new_oid = override_tutorial_fire_decay(
        expected_oid,
        _resolve_decay_target(rule, expected_oid, world_bundle, rng),
        is_tutorial=is_tutorial,
    )
    cont_obj = world_bundle.objects.get(cur.object_id)
    stretch = cont_obj.slot_time_stretch if cont_obj is not None else 1.0

    new_ids = list(cur.contained_ids)
    new_etas = list(cur.contained_decay_etas_ms)
    while len(new_etas) < len(new_ids):
        new_etas.append(0)
    new_etas = new_etas[: len(new_ids)]

    new_sub_ids = list(cur.contained_sub_ids)
    new_sub_etas = list(cur.contained_sub_etas_ms)

    spilled_drops: list[tuple[int, int, tuple[int, ...], tuple[int, ...], int]] = []
    old_slot_obj = world_bundle.objects.get(expected_oid)
    old_slot_stretch = old_slot_obj.slot_time_stretch if old_slot_obj is not None else 1.0

    if new_oid <= 0:
        pop_contained_metadata_id(("ground", x, y), cur.object_id, cur.contained_ids, slot_idx)
        new_ids.pop(slot_idx)
        new_etas.pop(slot_idx)
        popped_subs = new_sub_ids.pop(slot_idx) if slot_idx < len(new_sub_ids) else ()
        popped_sub_etas = new_sub_etas.pop(slot_idx) if slot_idx < len(new_sub_etas) else ()
        for s_idx, s_oid in enumerate(popped_subs):
            if s_oid > 0:
                s_eta = popped_sub_etas[s_idx] if s_idx < len(popped_sub_etas) else 0
                s_u = unstretch_eta_on_remove(s_eta, now_ms, stretch * old_slot_stretch)
                spilled_drops.append((s_oid, s_u, (), (), 0))
        timing_wheel.cancel_all_slots(x, y)
        norm_ids_tmp, norm_etas_tmp = normalize_sub_tuples(new_sub_ids, new_sub_etas)
        schedule_tile_slot_timers(
            timing_wheel, x, y, tuple(new_ids), tuple(new_etas), norm_ids_tmp, norm_etas_tmp
        )
    else:
        next_rule = lookup_auto_decay(transition_index, new_oid)
        new_slot_obj = world_bundle.objects.get(new_oid)
        if new_oid != expected_oid and not _fits_container(cont_obj, new_slot_obj):
            spilled_meta = pop_contained_metadata_id(
                ("ground", x, y), cur.object_id, cur.contained_ids, slot_idx
            )
            spill_eta = 0
            if next_rule is not None:
                raw_dur = compute_decay_duration_ms(next_rule, epoch_seconds=epoch_seconds)
                if raw_dur > 0:
                    spill_eta = now_ms + raw_dur
            new_ids.pop(slot_idx)
            new_etas.pop(slot_idx)
            popped_subs = new_sub_ids.pop(slot_idx) if slot_idx < len(new_sub_ids) else ()
            popped_sub_etas = new_sub_etas.pop(slot_idx) if slot_idx < len(new_sub_etas) else ()
            if popped_subs and new_slot_obj is not None and new_slot_obj.num_slots > 0:
                kept_c_ids, kept_c_etas, extra_sp = filter_restretch_sub_slots(
                    world_bundle.objects,
                    new_slot_obj,
                    popped_subs,
                    popped_sub_etas,
                    old_slot_stretch,
                    now_ms,
                    outer_stretch=stretch,
                    new_outer_stretch=1.0,
                )
                spilled_drops.append((new_oid, spill_eta, kept_c_ids, kept_c_etas, spilled_meta))
                spilled_drops.extend((o, e, (), (), 0) for o, e in extra_sp)
            else:
                spilled_drops.append((new_oid, spill_eta, (), (), spilled_meta))
                for s_idx, s_oid in enumerate(popped_subs):
                    if s_oid > 0:
                        s_eta = popped_sub_etas[s_idx] if s_idx < len(popped_sub_etas) else 0
                        s_u = unstretch_eta_on_remove(s_eta, now_ms, stretch * old_slot_stretch)
                        spilled_drops.append((s_oid, s_u, (), (), 0))
            timing_wheel.cancel_all_slots(x, y)
            norm_ids_tmp, norm_etas_tmp = normalize_sub_tuples(new_sub_ids, new_sub_etas)
            schedule_tile_slot_timers(
                timing_wheel, x, y, tuple(new_ids), tuple(new_etas), norm_ids_tmp, norm_etas_tmp
            )
        else:
            next_eta = 0
            if next_rule is not None:
                dur = compute_decay_duration_ms(
                    next_rule, epoch_seconds=epoch_seconds, time_stretch=stretch
                )
                if dur > 0:
                    next_eta = now_ms + dur
                    timing_wheel.schedule_tile(x, y, new_oid, next_eta, slot_index=slot_idx)
            new_ids[slot_idx] = new_oid
            if new_oid != expected_oid:
                update_slot_oid_metadata(
                    ("ground", x, y), cur.object_id, cur.contained_ids, tuple(new_ids)
                )
            new_etas[slot_idx] = next_eta
            if new_oid != expected_oid and new_slot_obj is not None and slot_idx < len(new_sub_ids):
                old_subs = new_sub_ids[slot_idx]
                if old_subs:
                    old_sub_etas = new_sub_etas[slot_idx] if slot_idx < len(new_sub_etas) else ()
                    for s_idx in range(len(old_subs)):
                        timing_wheel.cancel_tile(
                            x, y, slot_index=encode_sub_slot_index(slot_idx, s_idx)
                        )
                    kept_s_ids, kept_s_etas, spilled_s = filter_restretch_sub_slots(
                        world_bundle.objects,
                        new_slot_obj,
                        old_subs,
                        old_sub_etas,
                        old_slot_stretch,
                        now_ms,
                        outer_stretch=stretch,
                    )
                    spilled_drops.extend((o, e, (), (), 0) for o, e in spilled_s)
                    new_sub_ids[slot_idx] = kept_s_ids
                    while len(new_sub_etas) <= slot_idx:
                        new_sub_etas.append(())
                    new_sub_etas[slot_idx] = kept_s_etas
                    for ns_idx, (s_oid, ns_eta) in enumerate(
                        zip(kept_s_ids, kept_s_etas, strict=True)
                    ):
                        if s_oid > 0 and ns_eta > 0:
                            timing_wheel.schedule_tile(
                                x,
                                y,
                                s_oid,
                                ns_eta,
                                slot_index=encode_sub_slot_index(slot_idx, ns_idx),
                            )

    final_sub_ids, final_sub_etas = normalize_sub_tuples(
        new_sub_ids[: len(new_ids)], new_sub_etas[: len(new_ids)]
    )

    grid.set_tile(
        x,
        y,
        msgspec.structs.replace(
            cur,
            contained_ids=tuple(new_ids),
            contained_decay_etas_ms=tuple(new_etas),
            contained_sub_ids=final_sub_ids,
            contained_sub_etas_ms=final_sub_etas,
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
    for sp_oid, sp_eta, sp_c_ids, sp_c_etas, sp_meta in spilled_drops:
        drop_item_to_world(
            grid=grid,
            timing_wheel=timing_wheel,
            transition_index=transition_index,
            epoch_seconds=epoch_seconds,
            cx=x,
            cy=y,
            oid=sp_oid,
            eta_ms=sp_eta,
            metadata_id=sp_meta,
            contained_ids=sp_c_ids,
            contained_etas_ms=sp_c_etas,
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
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    is_tutorial: bool = False,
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
            msgspec.structs.replace(
                cur, contained_sub_ids=final_sub_ids, contained_sub_etas_ms=final_sub_etas
            ),
        )
        return

    new_oid = override_tutorial_fire_decay(
        expected_oid,
        _resolve_decay_target(rule, expected_oid, world_bundle, rng),
        is_tutorial=is_tutorial,
    )
    outer_cont_obj = world_bundle.objects.get(cur.object_id)
    parent_stretch = outer_cont_obj.slot_time_stretch if outer_cont_obj is not None else 1.0
    inner_cont_obj = world_bundle.objects.get(cur.contained_ids[parent_idx])
    inner_stretch = inner_cont_obj.slot_time_stretch if inner_cont_obj is not None else 1.0
    stretch = parent_stretch * inner_stretch
    spilled_sub_items: list[tuple[int, int]] = []
    next_rule = lookup_auto_decay(transition_index, new_oid) if new_oid > 0 else None
    eject_sub = (
        new_oid > 0
        and new_oid != expected_oid
        and not _fits_container(inner_cont_obj, world_bundle.objects.get(new_oid))
    )
    if new_oid <= 0 or eject_sub:
        if eject_sub:
            spill_eta = 0
            if next_rule is not None:
                raw_dur = compute_decay_duration_ms(next_rule, epoch_seconds=epoch_seconds)
                if raw_dur > 0:
                    spill_eta = now_ms + raw_dur
            spilled_sub_items.append((new_oid, spill_eta))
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
        if next_rule is not None:
            dur = compute_decay_duration_ms(
                next_rule, epoch_seconds=epoch_seconds, time_stretch=stretch
            )
            if dur > 0:
                next_eta = now_ms + dur
                timing_wheel.schedule_tile(
                    x, y, new_oid, next_eta, slot_index=encode_sub_slot_index(parent_idx, sub_idx)
                )
        all_sub_ids[parent_idx][sub_idx] = new_oid
        all_sub_etas[parent_idx][sub_idx] = next_eta
        final_sub_ids, final_sub_etas = normalize_sub_tuples(
            [tuple(s) for s in all_sub_ids], [tuple(s) for s in all_sub_etas]
        )

    grid.set_tile(
        x,
        y,
        msgspec.structs.replace(
            cur, contained_sub_ids=final_sub_ids, contained_sub_etas_ms=final_sub_etas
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
