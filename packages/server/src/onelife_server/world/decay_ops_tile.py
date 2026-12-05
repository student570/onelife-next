"""Main tile due-decay dispatcher and world auto-decay processing."""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ServerWorldBundle, TileDelta, TransitionRule

from onelife_server.core.containers import (
    move_contained_metadata_ids,
    transform_container_contents_with_subs,
)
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
    normalize_sub_tuples,
    schedule_tile_slot_timers,
)
from onelife_server.world.decay_ops_player_slots import (
    drop_tile_overflow_items,
    resolve_decay_target,
    split_container_overflow_metadata,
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
    is_tutorial: bool = False,
) -> None:
    """Process due main-tile (`-1`), floor (`-2`), and contained-slot (`>= 0`) decay timers."""
    from onelife_server.world.advanced_ops import compute_animal_step
    from onelife_server.world.animal_motion import (
        is_cyclic_natural_decay,
        lookup_moving_object_transition,
        plan_animal_path,
    )
    from onelife_server.world.biome_gen import generate_chunk_if_absent
    from onelife_server.world.tutorial_ops import override_tutorial_fire_decay

    wo, tw, ti = world_bundle.objects, timing_wheel, transition_index

    def _ensure_chunk(cc: ChunkCoord) -> None:
        ensure_chunk_fn(cc) if ensure_chunk_fn else generate_chunk_if_absent(
            grid, cc, world_bundle, world_seed
        )

    def _emit_delta(
        x: int,
        y: int,
        oid: int,
        c_ids: tuple[int, ...] = (),
        meta: int = 0,
        fl: int = 0,
        sub_ids: tuple[tuple[int, ...], ...] = (),
    ) -> None:
        cc, _ = world_to_chunk(x, y)
        td = TileDelta(x, y, oid, c_ids, meta, fl, contained_sub_ids=sub_ids)
        changed_tiles_by_chunk.setdefault(cc, []).append(td)

    def _decay_dur(oid: int, stretch: float = 1.0) -> tuple[TransitionRule | None, int]:
        r = lookup_auto_decay(ti, oid)
        return (
            (r, compute_decay_duration_ms(r, epoch_seconds=epoch_seconds, time_stretch=stretch))
            if r
            else (None, 0)
        )

    def _drop_ov(
        cx: int,
        cy: int,
        items: tuple[tuple[int, int, tuple[int, ...], tuple[int, ...]], ...],
        metas: list[int] | None = None,
    ) -> None:
        if not items:
            return
        drop_tile_overflow_items(
            grid=grid,
            timing_wheel=tw,
            transition_index=ti,
            world_objects=wo,
            epoch_seconds=epoch_seconds,
            now_ms=now_ms,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            ensure_chunk_fn=ensure_chunk_fn,
            cx=cx,
            cy=cy,
            items=items,
            metas=metas,
        )

    processed = 0
    visited_oids_by_tile: dict[tuple[int, int], set[int]] = {}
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
                    is_tutorial=is_tutorial,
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
                    is_tutorial=is_tutorial,
                )
                continue
            cur = grid.get_tile(entry.x, entry.y)
            if cur.object_id != entry.expected_object_id or cur.decay_eta_ms != entry.eta_ms:
                continue
            visited_oids_by_tile.setdefault((entry.x, entry.y), set()).add(cur.object_id)
            rule = lookup_auto_decay(transition_index, cur.object_id)
            if rule is None:
                grid.set_tile(entry.x, entry.y, msgspec.structs.replace(cur, decay_eta_ms=0))
                continue
            new_target = override_tutorial_fire_decay(
                cur.object_id,
                resolve_decay_target(rule, cur.object_id, world_bundle.categories, rng),
                is_tutorial=is_tutorial,
            )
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
            ov_metas = split_container_overflow_metadata(
                ("ground", entry.x, entry.y),
                cur.object_id,
                cur.contained_ids,
                kept_ids,
                len(overflow),
            )
            is_cyclic = (
                not cur.contained_ids
                and cur.metadata_id <= 0
                and is_cyclic_natural_decay(cur.object_id, rule, ti, world_objects=wo)
            )

            if new_target > 0 and rule.move != 0 and entities and animal_motion:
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
                    _, fb_dur = _decay_dur(new_target, entry.time_stretch)
                    fallback_eta = (now_ms + fb_dur) if fb_dur > 0 else 0
                    st_m = TileState(
                        new_target,
                        kept_ids,
                        cur.metadata_id,
                        fallback_eta,
                        entry.time_stretch,
                        kept_etas,
                        cur.floor_id,
                        kept_sub_ids,
                        kept_sub_etas,
                        cur.floor_decay_eta_ms,
                    )
                    if cur.contained_ids and (
                        new_target != cur.object_id or kept_ids != cur.contained_ids
                    ):
                        gk = ("ground", entry.x, entry.y)
                        move_contained_metadata_ids(
                            gk,
                            cur.object_id,
                            gk,
                            new_target,
                            kept_ids,
                            src_contained_ids=cur.contained_ids,
                        )
                    md_m = (not is_cyclic) or (new_target != cur.object_id)
                    grid.set_tile(entry.x, entry.y, st_m, mark_dirty=md_m)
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
                        tw.cancel_all_slots(ex, ey)
                        schedule_tile_slot_timers(
                            tw, ex, ey, kept_ids, kept_etas, kept_sub_ids, kept_sub_etas
                        )
                        if new_target != cur.object_id:
                            _emit_delta(
                                ex,
                                ey,
                                new_target,
                                kept_ids,
                                cur.metadata_id,
                                cur.floor_id,
                                kept_sub_ids,
                            )
                    _drop_ov(entry.x, entry.y, overflow, ov_metas)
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
                    world_objects=wo,
                    rng=rng,
                    ensure_chunk_fn=_ensure_chunk,
                    moving_oid=new_target,
                    source_oid=cur.object_id,
                    transition_index=ti,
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
                overflow, ov_metas = (), []

            dest_existing = grid.get_tile(dest_x, dest_y)
            dest_floor = dest_existing.floor_id if moved else cur.floor_id
            dest_floor_eta = dest_existing.floor_decay_eta_ms if moved else cur.floor_decay_eta_ms

            if moved:
                de_oid, de_fl = dest_existing.object_id, dest_existing.floor_id
                mv_rule = (
                    lookup_moving_object_transition(ti, cur.object_id, de_oid, de_fl)
                    if cur.object_id != new_target
                    else None
                ) or lookup_moving_object_transition(ti, new_target, de_oid, de_fl)
                orig_oid, orig_eta = 0, 0
                orig_floor, orig_floor_eta = cur.floor_id, cur.floor_decay_eta_ms
                if mv_rule is not None:
                    na = resolve_prob_set(mv_rule.new_actor, world_bundle.categories, rng)
                    nt = resolve_prob_set(mv_rule.new_target, world_bundle.categories, rng)
                    if na > 0:
                        na_obj = world_bundle.objects.get(na)
                        _, na_dur = _decay_dur(na)
                        na_eta = (now_ms + na_dur) if na_dur > 0 else 0
                        if na_obj and na_obj.floor:
                            orig_floor, orig_floor_eta = na, na_eta
                        else:
                            orig_oid, orig_eta = na, na_eta
                    new_target = nt
                ts_o = TileState(
                    orig_oid,
                    decay_eta_ms=orig_eta,
                    floor_id=orig_floor,
                    floor_decay_eta_ms=orig_floor_eta,
                )
                grid.set_tile(entry.x, entry.y, ts_o)
                if orig_oid > 0 and orig_eta > 0:
                    tw.schedule_tile(entry.x, entry.y, orig_oid, orig_eta, slot_index=-1)
                if orig_floor != cur.floor_id:
                    fl_s = FLOOR_DECAY_SLOT_INDEX
                    if orig_floor > 0 and orig_floor_eta > 0:
                        tw.schedule_tile(
                            entry.x, entry.y, orig_floor, orig_floor_eta, slot_index=fl_s
                        )
                    else:
                        tw.cancel_tile(entry.x, entry.y, slot_index=fl_s)
                _emit_delta(entry.x, entry.y, orig_oid, fl=orig_floor)
                timing_wheel.cancel_tile(dest_x, dest_y, slot_index=-1)
                timing_wheel.cancel_all_slots(dest_x, dest_y)

            if cur.contained_ids and (
                moved or new_target != cur.object_id or kept_ids != cur.contained_ids
            ):
                move_contained_metadata_ids(
                    ("ground", entry.x, entry.y),
                    cur.object_id,
                    ("ground", dest_x, dest_y),
                    new_target,
                    kept_ids if new_target > 0 else (),
                    src_contained_ids=cur.contained_ids,
                )
            tw.cancel_all_slots(entry.x, entry.y)
            schedule_tile_slot_timers(
                tw, dest_x, dest_y, kept_ids, kept_etas, kept_sub_ids, kept_sub_etas
            )

            next_eta, next_meta = 0, 0
            if new_target > 0:
                next_meta = (
                    cur.metadata_id
                    if not moved or cur.metadata_id > 0
                    else dest_existing.metadata_id
                )
            next_stretch = 1.0 if new_target == 0 else entry.time_stretch
            next_ephemeral = False
            if new_target > 0:
                next_rule, dur_ms = _decay_dur(new_target, next_stretch)
                if next_rule is not None and dur_ms > 0:
                    next_ephemeral = (
                        not kept_ids
                        and next_meta <= 0
                        and is_cyclic_natural_decay(new_target, next_rule, ti, world_objects=wo)
                    )
                    dest_seen = visited_oids_by_tile.get((dest_x, dest_y))
                    catchup = (
                        entry.eta_ms > 0
                        and not (is_cyclic or next_ephemeral or rule.move or next_rule.move)
                        and new_target != cur.object_id
                        and next_rule.new_target != cur.object_id
                        and (dest_seen is None or new_target not in dest_seen)
                    )
                    base_ms = min(now_ms, entry.eta_ms) if catchup else now_ms
                    next_eta = max(1, base_ms + dur_ms)
                    tw.schedule_tile(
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
            md_d = not (is_cyclic and new_target == cur.object_id and not moved)
            grid.set_tile(dest_x, dest_y, st_d, mark_dirty=md_d)
            if moved or (new_target, kept_ids, kept_sub_ids, dest_floor, next_meta) != (
                cur.object_id,
                cur.contained_ids,
                cur.contained_sub_ids,
                cur.floor_id,
                cur.metadata_id,
            ):
                _emit_delta(
                    dest_x, dest_y, new_target, kept_ids, next_meta, dest_floor, kept_sub_ids
                )
                if (pm := property_manager) is not None:
                    if moved:
                        pm.on_tile_decayed(
                            entry.x,
                            entry.y,
                            old_oid=cur.object_id,
                            new_oid=orig_oid,
                            world_objects=wo,
                            now_ms=now_ms,
                        )
                    old_d = dest_existing.object_id if moved else cur.object_id
                    pm.on_tile_decayed(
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
            _drop_ov(dest_x, dest_y, overflow, ov_metas)
