"""Main tile due-decay dispatcher and world auto-decay processing."""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ServerWorldBundle, TileDelta

from onelife_server.core.containers import transform_container_contents_with_subs
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import (
    TransitionIndex,
    lookup_auto_decay,
    resolve_prob_set,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.decay_ops_drop import (
    DEFAULT_MAX_DECAYS_PER_TICK,
    FLOOR_DECAY_SLOT_INDEX,
    drop_item_to_world,
    normalize_sub_tuples,
    schedule_tile_slot_timers,
)
from onelife_server.world.decay_ops_tile_slots import (
    process_contained_slot_decay,
    process_contained_sub_slot_decay,
    process_floor_decay,
)
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import (
    SUB_SLOT_BASE,
    DecayTimingWheel,
    compute_decay_duration_ms,
    decode_sub_slot_index,
)

if TYPE_CHECKING:
    from onelife_server.world.animal_motion import AnimalMotionManager
    from onelife_server.world.property_ops import PropertyManager


def process_due_decays(
    *,
    timing_wheel: DecayTimingWheel,
    grid: ChunkGrid,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    now_ms: int,
    rng: random.Random,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    decay_events: list[AuditEventDelta],
    entities: EntityTable | None = None,
    world_seed: int = 0,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    max_per_tick: int = DEFAULT_MAX_DECAYS_PER_TICK,
    animal_motion: AnimalMotionManager | None = None,
    property_manager: PropertyManager | None = None,
) -> None:
    """Process due main-tile (`-1`), floor (`-2`), and contained-slot (`>= 0`) decay timers."""
    from onelife_server.world.advanced_ops import compute_animal_step
    from onelife_server.world.animal_motion import (
        is_cyclic_natural_decay,
        lookup_moving_object_transition,
        plan_animal_path,
    )
    from onelife_server.world.biome_gen import generate_chunk_if_absent

    def _drop_ov(
        cx: int, cy: int, items: tuple[tuple[int, int, tuple[int, ...], tuple[int, ...]], ...]
    ) -> None:
        for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in items:
            drop_item_to_world(
                grid=grid,
                timing_wheel=timing_wheel,
                transition_index=transition_index,
                epoch_seconds=epoch_seconds,
                cx=cx,
                cy=cy,
                oid=ov_oid,
                eta_ms=ov_eta,
                contained_ids=ov_sub_ids,
                contained_etas_ms=ov_sub_etas,
                ensure_chunk_fn=ensure_chunk_fn,
                world_objects=world_bundle.objects,
                now_ms=now_ms,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
            )

    processed = 0
    while max_per_tick <= 0 or processed < max_per_tick:
        remaining = (max_per_tick - processed) if max_per_tick > 0 else 0
        due = timing_wheel.pop_due(now_ms, max_items=remaining)
        if not due:
            break
        for entry in due:
            processed += 1
            if entry.slot_index == FLOOR_DECAY_SLOT_INDEX:
                process_floor_decay(
                    timing_wheel=timing_wheel,
                    grid=grid,
                    transition_index=transition_index,
                    world_bundle=world_bundle,
                    epoch_seconds=epoch_seconds,
                    x=entry.x,
                    y=entry.y,
                    expected_floor_id=entry.expected_object_id,
                    expected_eta_ms=entry.eta_ms,
                    now_ms=now_ms,
                    rng=rng,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                    decay_events=decay_events,
                )
                continue
            if entry.slot_index >= SUB_SLOT_BASE:
                p_idx, s_idx = decode_sub_slot_index(entry.slot_index)
                process_contained_sub_slot_decay(
                    timing_wheel=timing_wheel,
                    grid=grid,
                    transition_index=transition_index,
                    world_bundle=world_bundle,
                    epoch_seconds=epoch_seconds,
                    x=entry.x,
                    y=entry.y,
                    parent_idx=p_idx,
                    sub_idx=s_idx,
                    expected_oid=entry.expected_object_id,
                    expected_eta_ms=entry.eta_ms,
                    now_ms=now_ms,
                    rng=rng,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                    decay_events=decay_events,
                    ensure_chunk_fn=ensure_chunk_fn,
                )
                continue
            if entry.slot_index >= 0:
                process_contained_slot_decay(
                    timing_wheel=timing_wheel,
                    grid=grid,
                    transition_index=transition_index,
                    world_bundle=world_bundle,
                    epoch_seconds=epoch_seconds,
                    x=entry.x,
                    y=entry.y,
                    slot_idx=entry.slot_index,
                    expected_oid=entry.expected_object_id,
                    expected_eta_ms=entry.eta_ms,
                    now_ms=now_ms,
                    rng=rng,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                    decay_events=decay_events,
                    ensure_chunk_fn=ensure_chunk_fn,
                )
                continue

            cur = grid.get_tile(entry.x, entry.y)
            if cur.object_id != entry.expected_object_id or cur.decay_eta_ms != entry.eta_ms:
                continue
            rule = lookup_auto_decay(transition_index, cur.object_id)
            if rule is None:
                grid.set_tile(entry.x, entry.y, msgspec.structs.replace(cur, decay_eta_ms=0))
                continue
            new_target = rule.new_target
            if rule.target_change_chance < 1.0 and (
                rule.target_change_chance <= 0.0 or rng.random() >= rule.target_change_chance
            ):
                new_target = (
                    rule.new_target_no_change if rule.new_target_no_change >= 0 else cur.object_id
                )
            new_target = resolve_prob_set(new_target, world_bundle.categories, rng)

            kept_ids, kept_etas, raw_sub_ids, raw_sub_etas, overflow = (
                transform_container_contents_with_subs(
                    world_bundle.objects,
                    cur.object_id,
                    new_target,
                    cur.contained_ids,
                    cur.contained_decay_etas_ms,
                    cur.contained_sub_ids,
                    cur.contained_sub_etas_ms,
                    now_ms,
                )
            )
            kept_sub_ids, kept_sub_etas = normalize_sub_tuples(raw_sub_ids, raw_sub_etas)

            is_cyclic = (
                not cur.contained_ids
                and cur.metadata_id <= 0
                and is_cyclic_natural_decay(
                    cur.object_id, rule, transition_index, world_objects=world_bundle.objects
                )
            )

            # 20Hz tile-by-tile animal motion path (no multi-tile single-tick teleport)
            if (
                new_target > 0
                and rule.move != 0
                and entities is not None
                and animal_motion is not None
            ):
                path = plan_animal_path(
                    x=entry.x,
                    y=entry.y,
                    rule=rule,
                    players=entities.all_entities(),
                    grid=grid,
                    world_objects=world_bundle.objects,
                    rng=rng,
                    moving_oid=new_target,
                    source_oid=cur.object_id,
                    transition_index=transition_index,
                )
                if path:
                    next_rule = lookup_auto_decay(transition_index, new_target)
                    fb_dur = (
                        compute_decay_duration_ms(
                            next_rule, epoch_seconds=epoch_seconds, time_stretch=entry.time_stretch
                        )
                        if next_rule is not None
                        else 0
                    )
                    fallback_eta = (now_ms + fb_dur) if fb_dur > 0 else 0
                    st_m = msgspec.structs.replace(
                        cur,
                        object_id=new_target,
                        contained_ids=kept_ids,
                        decay_eta_ms=fallback_eta,
                        decay_time_stretch=entry.time_stretch,
                        contained_decay_etas_ms=kept_etas,
                        contained_sub_ids=kept_sub_ids,
                        contained_sub_etas_ms=kept_sub_etas,
                    )
                    grid.set_tile(
                        entry.x,
                        entry.y,
                        st_m,
                        mark_dirty=(not is_cyclic) or (new_target != cur.object_id),
                    )
                    moved_first = animal_motion.start_motion(
                        x=entry.x,
                        y=entry.y,
                        object_id=new_target,
                        path=path,
                        now_ms=now_ms,
                        time_stretch=entry.time_stretch,
                        ephemeral=is_cyclic,
                        grid=grid,
                        timing_wheel=timing_wheel,
                        transition_index=transition_index,
                        world_bundle=world_bundle,
                        epoch_seconds=epoch_seconds,
                        changed_tiles_by_chunk=changed_tiles_by_chunk,
                        decay_events=decay_events,
                        source_object_id=cur.object_id,
                        property_manager=property_manager,
                    )
                    if not moved_first:
                        ex, ey = entry.x, entry.y
                        timing_wheel.cancel_all_slots(ex, ey)
                        schedule_tile_slot_timers(
                            timing_wheel, ex, ey, kept_ids, kept_etas, kept_sub_ids, kept_sub_etas
                        )
                        if new_target != cur.object_id:
                            stay_cc, _ = world_to_chunk(ex, ey)
                            td1 = TileDelta(
                                ex, ey, new_target, kept_ids, cur.metadata_id, cur.floor_id
                            )
                            if kept_sub_ids:
                                td1 = msgspec.structs.replace(td1, contained_sub_ids=kept_sub_ids)
                            changed_tiles_by_chunk.setdefault(stay_cc, []).append(td1)
                    _drop_ov(entry.x, entry.y, overflow)
                    continue

            dest_x, dest_y = entry.x, entry.y
            moved = False
            orig_oid = 0
            if new_target > 0 and rule.move > 0 and entities is not None and animal_motion is None:
                step = compute_animal_step(
                    x=entry.x,
                    y=entry.y,
                    rule=rule,
                    players=entities.all_entities(),
                    grid=grid,
                    world_objects=world_bundle.objects,
                    rng=rng,
                    ensure_chunk_fn=(
                        ensure_chunk_fn
                        if ensure_chunk_fn is not None
                        else (
                            lambda cc: generate_chunk_if_absent(grid, cc, world_bundle, world_seed)
                        )
                    ),
                    moving_oid=new_target,
                    source_oid=cur.object_id,
                    transition_index=transition_index,
                )
                if step != (entry.x, entry.y):
                    dest_x, dest_y = step
                    moved = True

            leave_rule = (
                transition_index.by_key.get((cur.object_id, -1, False, False))
                if (not moved and rule.move != 0 and cur.object_id != new_target)
                else None
            )
            cur_obj = world_bundle.objects.get(cur.object_id) if leave_rule is not None else None
            if leave_rule is not None and (
                leave_rule.new_actor == cur.object_id or (cur_obj is not None and cur_obj.permanent)
            ):
                new_target = cur.object_id
                kept_ids, kept_etas = cur.contained_ids, cur.contained_decay_etas_ms
                kept_sub_ids, kept_sub_etas = cur.contained_sub_ids, cur.contained_sub_etas_ms
                overflow = ()

            dest_existing = grid.get_tile(dest_x, dest_y)
            dest_floor = dest_existing.floor_id if moved else cur.floor_id
            dest_floor_eta = dest_existing.floor_decay_eta_ms if moved else cur.floor_decay_eta_ms

            if moved:
                de_oid, de_fl = dest_existing.object_id, dest_existing.floor_id
                mv_rule = (
                    lookup_moving_object_transition(transition_index, cur.object_id, de_oid, de_fl)
                    if cur.object_id != new_target
                    else None
                )
                if mv_rule is None:
                    mv_rule = lookup_moving_object_transition(
                        transition_index, new_target, de_oid, de_fl
                    )
                orig_oid, orig_eta = 0, 0
                orig_floor, orig_floor_eta = cur.floor_id, cur.floor_decay_eta_ms
                if mv_rule is not None:
                    na = resolve_prob_set(mv_rule.new_actor, world_bundle.categories, rng)
                    nt = resolve_prob_set(mv_rule.new_target, world_bundle.categories, rng)
                    if na > 0:
                        na_obj = world_bundle.objects.get(na)
                        na_rule = lookup_auto_decay(transition_index, na)
                        na_dur = (
                            compute_decay_duration_ms(na_rule, epoch_seconds=epoch_seconds)
                            if na_rule
                            else 0
                        )
                        na_eta = (now_ms + na_dur) if na_dur > 0 else 0
                        if na_obj and na_obj.floor:
                            orig_floor, orig_floor_eta = na, na_eta
                        else:
                            orig_oid, orig_eta = na, na_eta
                    new_target = nt
                grid.set_tile(
                    entry.x,
                    entry.y,
                    TileState(
                        object_id=orig_oid,
                        decay_eta_ms=orig_eta,
                        floor_id=orig_floor,
                        floor_decay_eta_ms=orig_floor_eta,
                    ),
                )
                if orig_oid > 0 and orig_eta > 0:
                    timing_wheel.schedule_tile(entry.x, entry.y, orig_oid, orig_eta, slot_index=-1)
                if orig_floor != cur.floor_id:
                    if orig_floor > 0 and orig_floor_eta > 0:
                        timing_wheel.schedule_tile(
                            entry.x,
                            entry.y,
                            orig_floor,
                            orig_floor_eta,
                            slot_index=FLOOR_DECAY_SLOT_INDEX,
                        )
                    else:
                        timing_wheel.cancel_tile(
                            entry.x, entry.y, slot_index=FLOOR_DECAY_SLOT_INDEX
                        )
                orig_chunk, _ = world_to_chunk(entry.x, entry.y)
                changed_tiles_by_chunk.setdefault(orig_chunk, []).append(
                    TileDelta(x=entry.x, y=entry.y, object_id=orig_oid, floor_id=orig_floor)
                )
                timing_wheel.cancel_tile(dest_x, dest_y, slot_index=-1)
                timing_wheel.cancel_all_slots(dest_x, dest_y)

            timing_wheel.cancel_all_slots(entry.x, entry.y)
            schedule_tile_slot_timers(
                timing_wheel, dest_x, dest_y, kept_ids, kept_etas, kept_sub_ids, kept_sub_etas
            )

            next_eta = 0
            if new_target == 0:
                next_meta = 0
            else:
                next_meta = (
                    cur.metadata_id
                    if (not moved or cur.metadata_id > 0)
                    else dest_existing.metadata_id
                )
            next_stretch = 1.0 if new_target == 0 else entry.time_stretch
            next_ephemeral = False
            if new_target > 0:
                next_rule = lookup_auto_decay(transition_index, new_target)
                if next_rule is not None:
                    dur_ms = compute_decay_duration_ms(
                        next_rule, epoch_seconds=epoch_seconds, time_stretch=next_stretch
                    )
                    if dur_ms > 0:
                        next_eta = now_ms + dur_ms
                        next_ephemeral = (
                            not kept_ids
                            and next_meta <= 0
                            and is_cyclic_natural_decay(
                                new_target,
                                next_rule,
                                transition_index,
                                world_objects=world_bundle.objects,
                            )
                        )
                        timing_wheel.schedule_tile(
                            dest_x,
                            dest_y,
                            new_target,
                            next_eta,
                            slot_index=-1,
                            time_stretch=next_stretch,
                            ephemeral=next_ephemeral,
                        )

            st_d = TileState(
                new_target,
                kept_ids,
                next_meta,
                next_eta,
                next_stretch,
                kept_etas,
                dest_floor,
                kept_sub_ids,
                kept_sub_etas,
                dest_floor_eta,
            )
            grid.set_tile(
                dest_x,
                dest_y,
                st_d,
                mark_dirty=not (is_cyclic and new_target == cur.object_id and not moved),
            )
            tile_changed = (
                moved
                or new_target != cur.object_id
                or kept_ids != cur.contained_ids
                or kept_sub_ids != cur.contained_sub_ids
                or dest_floor != cur.floor_id
                or next_meta != cur.metadata_id
            )
            if tile_changed:
                c_coord, _ = world_to_chunk(dest_x, dest_y)
                changed_tiles_by_chunk.setdefault(c_coord, []).append(
                    TileDelta(
                        dest_x,
                        dest_y,
                        new_target,
                        kept_ids,
                        next_meta,
                        dest_floor,
                        contained_sub_ids=kept_sub_ids,
                    )
                )
                if property_manager is not None:
                    wo = world_bundle.objects
                    if moved:
                        property_manager.on_tile_decayed(
                            entry.x,
                            entry.y,
                            old_oid=cur.object_id,
                            new_oid=orig_oid,
                            world_objects=wo,
                            now_ms=now_ms,
                        )
                    old_d = dest_existing.object_id if moved else cur.object_id
                    property_manager.on_tile_decayed(
                        dest_x,
                        dest_y,
                        old_oid=old_d,
                        new_oid=new_target,
                        world_objects=wo,
                        now_ms=now_ms,
                    )
                decay_events.append(
                    AuditEventDelta("tile_decay", now_ms, 0, dest_x, dest_y, new_target)
                )

            _drop_ov(dest_x, dest_y, overflow)
