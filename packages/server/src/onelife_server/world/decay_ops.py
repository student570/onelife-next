"""World decay operations: main-tile, contained-slot, held/mounted/clothing decays & drops."""

from __future__ import annotations

import random
from collections.abc import Callable

from onelife_schema import ServerWorldBundle, TileDelta

from onelife_server.core.containers import (
    compute_effective_speed_mult,
    transform_container_contents,
)
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import (
    TransitionIndex,
    lookup_auto_decay,
    resolve_prob_set,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel, compute_decay_duration_ms

DEFAULT_MAX_DECAYS_PER_TICK: int = 2048


def find_nearest_empty_tile(
    grid: ChunkGrid,
    cx: int,
    cy: int,
    *,
    max_radius: int = 2,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
) -> tuple[int, int] | None:
    """Return `(cx, cy)` if empty, else nearest empty tile in Chebyshev spiral `1..max_radius`."""

    def _check(tx: int, ty: int) -> bool:
        cc, _ = world_to_chunk(tx, ty)
        if not grid.has_chunk(cc):
            if ensure_chunk_fn is not None:
                ensure_chunk_fn(cc)
                if not grid.has_chunk(cc):
                    return False
        return grid.get_tile(tx, ty).object_id == 0

    if _check(cx, cy):
        return (cx, cy)
    for r in range(1, max_radius + 1):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if abs(dx) != r and abs(dy) != r:
                    continue
                tx, ty = cx + dx, cy + dy
                if _check(tx, ty):
                    return (tx, ty)
    return None


def drop_item_to_world(
    *,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    epoch_seconds: int,
    cx: int,
    cy: int,
    oid: int,
    eta_ms: int,
    contained_ids: tuple[int, ...] = (),
    contained_etas_ms: tuple[int, ...] = (),
    metadata_id: int = 0,
    decay_time_stretch: float = 1.0,
    max_radius: int = 2,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    now_ms: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
) -> tuple[int, int] | None:
    """Place a dropped item (or container) onto nearest empty tile and schedule its timers."""
    spot = find_nearest_empty_tile(
        grid, cx, cy, max_radius=max_radius, ensure_chunk_fn=ensure_chunk_fn
    )
    if spot is None:
        return None
    dx, dy = spot
    existing = grid.get_tile(dx, dy)
    resolved_eta = eta_ms
    if resolved_eta <= 0:
        rule = lookup_auto_decay(transition_index, oid)
        if rule is not None:
            dur = compute_decay_duration_ms(
                rule, epoch_seconds=epoch_seconds, time_stretch=decay_time_stretch
            )
            if dur > 0:
                resolved_eta = now_ms + dur
    resolved_meta = metadata_id if metadata_id > 0 else existing.metadata_id
    grid.set_tile(
        dx,
        dy,
        TileState(
            object_id=oid,
            contained_ids=contained_ids,
            metadata_id=resolved_meta,
            decay_eta_ms=resolved_eta,
            decay_time_stretch=decay_time_stretch,
            contained_decay_etas_ms=contained_etas_ms,
            floor_id=existing.floor_id,
        ),
    )
    if resolved_eta > 0:
        timing_wheel.schedule_tile(
            dx, dy, oid, resolved_eta, slot_index=-1, time_stretch=decay_time_stretch
        )
    else:
        timing_wheel.cancel_tile(dx, dy, slot_index=-1)
    timing_wheel.cancel_all_slots(dx, dy)
    for idx, (c_oid, c_eta) in enumerate(zip(contained_ids, contained_etas_ms, strict=False)):
        if c_oid > 0 and c_eta > 0:
            timing_wheel.schedule_tile(dx, dy, c_oid, c_eta, slot_index=idx)
    c_coord, _ = world_to_chunk(dx, dy)
    changed_tiles_by_chunk.setdefault(c_coord, []).append(
        TileDelta(
            x=dx,
            y=dy,
            object_id=oid,
            contained_ids=contained_ids,
            metadata_id=resolved_meta,
            floor_id=existing.floor_id,
        )
    )
    return (dx, dy)


def _decay_slot_sequence(
    *,
    container_oid: int,
    contained_ids: tuple[int, ...],
    contained_etas_ms: tuple[int, ...],
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    now_ms: int,
    rng: random.Random,
) -> tuple[bool, tuple[int, ...], tuple[int, ...]]:
    """Advance due decay timers for items inside a held or mounted container."""
    if not contained_ids:
        return False, contained_ids, contained_etas_ms
    c_obj = world_bundle.objects.get(container_oid)
    stretch = c_obj.slot_time_stretch if c_obj is not None else 1.0
    ids = list(contained_ids)
    etas = list(contained_etas_ms[: len(ids)])
    while len(etas) < len(ids):
        etas.append(0)
    changed = False
    i = 0
    while i < len(ids):
        cid = ids[i]
        ceta = etas[i]
        if cid > 0 and 0 < ceta <= now_ms:
            rule = lookup_auto_decay(transition_index, cid)
            if rule is not None:
                changed = True
                new_oid = rule.new_target
                if rule.target_change_chance < 1.0 and (
                    rule.target_change_chance <= 0.0 or rng.random() >= rule.target_change_chance
                ):
                    new_oid = rule.new_target_no_change if rule.new_target_no_change >= 0 else cid
                new_oid = resolve_prob_set(new_oid, world_bundle.categories, rng)
                if new_oid <= 0:
                    ids.pop(i)
                    etas.pop(i)
                    continue
                next_eta = 0
                next_rule = lookup_auto_decay(transition_index, new_oid)
                if next_rule is not None:
                    dur = compute_decay_duration_ms(
                        next_rule, epoch_seconds=epoch_seconds, time_stretch=stretch
                    )
                    if dur > 0:
                        next_eta = now_ms + dur
                ids[i] = new_oid
                etas[i] = next_eta
            else:
                etas[i] = 0
                changed = True
        i += 1
    return changed, tuple(ids), tuple(etas)


def process_player_item_decays(
    *,
    entities: EntityTable,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    now_ms: int,
    rng: random.Random,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    decay_events: list[AuditEventDelta],
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
) -> bool:
    """Process due auto-decays on player held objects, clothing, and mounted objects."""
    entity_dirty = False
    for ent in entities.all_entities():
        if ent.held_object_id > 0:
            if ent.held_decay_eta_ms > 0 and ent.held_decay_eta_ms <= now_ms:
                rule = lookup_auto_decay(transition_index, ent.held_object_id)
                if rule is not None:
                    new_held = rule.new_target
                    if rule.target_change_chance < 1.0 and (
                        rule.target_change_chance <= 0.0
                        or rng.random() >= rule.target_change_chance
                    ):
                        new_held = (
                            rule.new_target_no_change
                            if rule.new_target_no_change >= 0
                            else ent.held_object_id
                        )
                    new_held = resolve_prob_set(new_held, world_bundle.categories, rng)
                    kept_ids, kept_etas, overflow = transform_container_contents(
                        world_bundle.objects,
                        ent.held_object_id,
                        new_held,
                        ent.held_contained_ids,
                        ent.held_contained_etas_ms,
                        now_ms,
                    )
                    next_eta = 0
                    if new_held > 0:
                        next_rule = lookup_auto_decay(transition_index, new_held)
                        if next_rule is not None:
                            dur = compute_decay_duration_ms(next_rule, epoch_seconds=epoch_seconds)
                            if dur > 0:
                                next_eta = now_ms + dur
                    ent.held_object_id = new_held
                    ent.held_contained_ids = kept_ids
                    ent.held_contained_etas_ms = kept_etas
                    ent.held_decay_eta_ms = next_eta
                    ent.held_decay_time_stretch = 1.0
                    if new_held == 0:
                        ent.held_metadata_id = 0
                    entity_dirty = True
                    decay_events.append(
                        AuditEventDelta("held_decay", now_ms, ent.entity_id, ent.x, ent.y, new_held)
                    )
                    for ov_oid, ov_eta in overflow:
                        drop_item_to_world(
                            grid=grid,
                            timing_wheel=timing_wheel,
                            transition_index=transition_index,
                            epoch_seconds=epoch_seconds,
                            cx=ent.x,
                            cy=ent.y,
                            oid=ov_oid,
                            eta_ms=ov_eta,
                            ensure_chunk_fn=ensure_chunk_fn,
                            now_ms=now_ms,
                            changed_tiles_by_chunk=changed_tiles_by_chunk,
                        )
                else:
                    ent.held_decay_eta_ms = 0

            if ent.held_object_id > 0 and ent.held_contained_ids:
                changed, n_ids, n_etas = _decay_slot_sequence(
                    container_oid=ent.held_object_id,
                    contained_ids=ent.held_contained_ids,
                    contained_etas_ms=ent.held_contained_etas_ms,
                    transition_index=transition_index,
                    world_bundle=world_bundle,
                    epoch_seconds=epoch_seconds,
                    now_ms=now_ms,
                    rng=rng,
                )
                if changed:
                    ent.held_contained_ids = n_ids
                    ent.held_contained_etas_ms = n_etas
                    entity_dirty = True

        # Worn clothing decay timers
        if ent.clothing_slots and ent.clothing_decay_etas_ms:
            clothing_changed = False
            for slot_key, worn_oid in list(ent.clothing_slots.items()):
                c_eta = ent.clothing_decay_etas_ms.get(slot_key, 0)
                if worn_oid <= 0 or c_eta <= 0 or c_eta > now_ms:
                    continue
                c_rule = lookup_auto_decay(transition_index, worn_oid)
                if c_rule is None:
                    ent.clothing_decay_etas_ms.pop(slot_key, None)
                    continue
                new_worn = c_rule.new_target
                if c_rule.target_change_chance < 1.0 and (
                    c_rule.target_change_chance <= 0.0
                    or rng.random() >= c_rule.target_change_chance
                ):
                    new_worn = (
                        c_rule.new_target_no_change
                        if c_rule.new_target_no_change >= 0
                        else worn_oid
                    )
                new_worn = resolve_prob_set(new_worn, world_bundle.categories, rng)
                clothing_changed = True
                if new_worn <= 0:
                    ent.clothing_slots.pop(slot_key, None)
                    ent.clothing_decay_etas_ms.pop(slot_key, None)
                else:
                    new_w_obj = world_bundle.objects.get(new_worn)
                    next_w_eta = 0
                    nw_rule = lookup_auto_decay(transition_index, new_worn)
                    if nw_rule is not None:
                        wdur = compute_decay_duration_ms(nw_rule, epoch_seconds=epoch_seconds)
                        if wdur > 0:
                            next_w_eta = now_ms + wdur
                    expected_slot_type = "s" if slot_key == "s2" else slot_key
                    if new_w_obj is not None and new_w_obj.clothing == expected_slot_type:
                        ent.clothing_slots[slot_key] = new_worn
                        if next_w_eta > 0:
                            ent.clothing_decay_etas_ms[slot_key] = next_w_eta
                        else:
                            ent.clothing_decay_etas_ms.pop(slot_key, None)
                    else:
                        ent.clothing_slots.pop(slot_key, None)
                        ent.clothing_decay_etas_ms.pop(slot_key, None)
                        drop_item_to_world(
                            grid=grid,
                            timing_wheel=timing_wheel,
                            transition_index=transition_index,
                            epoch_seconds=epoch_seconds,
                            cx=ent.x,
                            cy=ent.y,
                            oid=new_worn,
                            eta_ms=next_w_eta,
                            ensure_chunk_fn=ensure_chunk_fn,
                            now_ms=now_ms,
                            changed_tiles_by_chunk=changed_tiles_by_chunk,
                        )
                decay_events.append(
                    AuditEventDelta("clothing_decay", now_ms, ent.entity_id, ent.x, ent.y, new_worn)
                )
            if clothing_changed:
                ent.speed_mult = compute_effective_speed_mult(
                    world_bundle.objects, ent.clothing_slots, ent.mounted_object_id
                )
                entity_dirty = True

        if ent.mounted_object_id > 0 and 0 < ent.mounted_decay_eta_ms <= now_ms:
            m_rule = lookup_auto_decay(transition_index, ent.mounted_object_id)
            if m_rule is not None:
                new_mount = m_rule.new_target
                if m_rule.target_change_chance < 1.0 and (
                    m_rule.target_change_chance <= 0.0
                    or rng.random() >= m_rule.target_change_chance
                ):
                    new_mount = (
                        m_rule.new_target_no_change
                        if m_rule.new_target_no_change >= 0
                        else ent.mounted_object_id
                    )
                new_mount = resolve_prob_set(new_mount, world_bundle.categories, rng)
                kept_m_ids, kept_m_etas, m_overflow = transform_container_contents(
                    world_bundle.objects,
                    ent.mounted_object_id,
                    new_mount,
                    ent.mounted_contained_ids,
                    ent.mounted_contained_etas_ms,
                    now_ms,
                )
                next_m_eta = 0
                if new_mount > 0:
                    nm_rule = lookup_auto_decay(transition_index, new_mount)
                    if nm_rule is not None:
                        mdur = compute_decay_duration_ms(nm_rule, epoch_seconds=epoch_seconds)
                        if mdur > 0:
                            next_m_eta = now_ms + mdur
                nm_obj = world_bundle.objects.get(new_mount) if new_mount > 0 else None
                still_rideable = new_mount > 0 and (nm_obj is None or nm_obj.rideable)
                if still_rideable:
                    ent.mounted_object_id = new_mount
                    ent.mounted_contained_ids = kept_m_ids
                    ent.mounted_contained_etas_ms = kept_m_etas
                    ent.mounted_decay_eta_ms = next_m_eta
                    ent.mounted_decay_time_stretch = 1.0
                else:
                    if new_mount > 0:
                        drop_item_to_world(
                            grid=grid,
                            timing_wheel=timing_wheel,
                            transition_index=transition_index,
                            epoch_seconds=epoch_seconds,
                            cx=ent.x,
                            cy=ent.y,
                            oid=new_mount,
                            eta_ms=next_m_eta,
                            contained_ids=kept_m_ids,
                            contained_etas_ms=kept_m_etas,
                            metadata_id=ent.mounted_metadata_id,
                            decay_time_stretch=1.0,
                            ensure_chunk_fn=ensure_chunk_fn,
                            now_ms=now_ms,
                            changed_tiles_by_chunk=changed_tiles_by_chunk,
                        )
                    ent.mounted_object_id = 0
                    ent.mounted_contained_ids = ()
                    ent.mounted_contained_etas_ms = ()
                    ent.mounted_decay_eta_ms = 0
                    ent.mounted_metadata_id = 0
                    ent.mounted_decay_time_stretch = 1.0
                ent.speed_mult = compute_effective_speed_mult(
                    world_bundle.objects, ent.clothing_slots, ent.mounted_object_id
                )
                entity_dirty = True
                decay_events.append(
                    AuditEventDelta("mount_decay", now_ms, ent.entity_id, ent.x, ent.y, new_mount)
                )
                for ov_oid, ov_eta in m_overflow:
                    drop_item_to_world(
                        grid=grid,
                        timing_wheel=timing_wheel,
                        transition_index=transition_index,
                        epoch_seconds=epoch_seconds,
                        cx=ent.x,
                        cy=ent.y,
                        oid=ov_oid,
                        eta_ms=ov_eta,
                        ensure_chunk_fn=ensure_chunk_fn,
                        now_ms=now_ms,
                        changed_tiles_by_chunk=changed_tiles_by_chunk,
                    )
            else:
                ent.mounted_decay_eta_ms = 0

        if ent.mounted_object_id > 0 and ent.mounted_contained_ids:
            changed, m_ids, m_etas = _decay_slot_sequence(
                container_oid=ent.mounted_object_id,
                contained_ids=ent.mounted_contained_ids,
                contained_etas_ms=ent.mounted_contained_etas_ms,
                transition_index=transition_index,
                world_bundle=world_bundle,
                epoch_seconds=epoch_seconds,
                now_ms=now_ms,
                rng=rng,
            )
            if changed:
                ent.mounted_contained_ids = m_ids
                ent.mounted_contained_etas_ms = m_etas
                entity_dirty = True

    return entity_dirty


def _process_contained_slot_decay(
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

    if new_oid <= 0:
        new_ids.pop(slot_idx)
        new_etas.pop(slot_idx)
        timing_wheel.cancel_all_slots(x, y)
        for i, (cid, ceta) in enumerate(zip(new_ids, new_etas, strict=True)):
            if ceta > 0:
                timing_wheel.schedule_tile(x, y, cid, ceta, slot_index=i)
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
        )
    )
    decay_events.append(AuditEventDelta("slot_decay", now_ms, 0, x, y, new_oid))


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
) -> None:
    """Process due main-tile (`slot_index == -1`) and contained-slot (`>= 0`) decay timers."""
    from onelife_server.world.advanced_ops import compute_animal_step
    from onelife_server.world.biome_gen import generate_chunk_if_absent

    processed = 0
    while max_per_tick <= 0 or processed < max_per_tick:
        remaining = (max_per_tick - processed) if max_per_tick > 0 else 0
        due = timing_wheel.pop_due(now_ms, max_items=remaining)
        if not due:
            break
        for entry in due:
            processed += 1
            if entry.slot_index >= 0:
                _process_contained_slot_decay(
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
                )
                continue

            cur = grid.get_tile(entry.x, entry.y)
            if cur.object_id != entry.expected_object_id or cur.decay_eta_ms != entry.eta_ms:
                continue
            rule = lookup_auto_decay(transition_index, cur.object_id)
            if rule is None:
                grid.set_tile(
                    entry.x,
                    entry.y,
                    TileState(
                        object_id=cur.object_id,
                        contained_ids=cur.contained_ids,
                        metadata_id=cur.metadata_id,
                        decay_eta_ms=0,
                        decay_time_stretch=cur.decay_time_stretch,
                        contained_decay_etas_ms=cur.contained_decay_etas_ms,
                        floor_id=cur.floor_id,
                    ),
                )
                continue
            new_target = rule.new_target
            if rule.target_change_chance < 1.0 and (
                rule.target_change_chance <= 0.0 or rng.random() >= rule.target_change_chance
            ):
                new_target = (
                    rule.new_target_no_change if rule.new_target_no_change >= 0 else cur.object_id
                )
            new_target = resolve_prob_set(new_target, world_bundle.categories, rng)

            kept_ids, kept_etas, overflow = transform_container_contents(
                world_bundle.objects,
                cur.object_id,
                new_target,
                cur.contained_ids,
                cur.contained_decay_etas_ms,
                now_ms,
            )
            timing_wheel.cancel_all_slots(entry.x, entry.y)

            dest_x, dest_y = entry.x, entry.y
            moved = False
            if new_target > 0 and rule.move > 0 and entities is not None:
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
                )
                if step != (entry.x, entry.y):
                    dest_x, dest_y = step
                    moved = True

            if moved:
                # Clear origin tile object while preserving its floor_id
                grid.set_tile(
                    entry.x,
                    entry.y,
                    TileState(object_id=0, floor_id=cur.floor_id),
                )
                orig_chunk, _ = world_to_chunk(entry.x, entry.y)
                changed_tiles_by_chunk.setdefault(orig_chunk, []).append(
                    TileDelta(x=entry.x, y=entry.y, object_id=0, floor_id=cur.floor_id)
                )

            dest_existing = grid.get_tile(dest_x, dest_y)
            dest_floor = dest_existing.floor_id if moved else cur.floor_id

            for idx, (c_oid, c_eta) in enumerate(zip(kept_ids, kept_etas, strict=True)):
                if c_eta > 0:
                    timing_wheel.schedule_tile(dest_x, dest_y, c_oid, c_eta, slot_index=idx)

            next_eta = 0
            if new_target == 0:
                next_meta = 0
            elif moved:
                next_meta = cur.metadata_id if cur.metadata_id > 0 else dest_existing.metadata_id
            else:
                next_meta = cur.metadata_id
            next_stretch = 1.0 if new_target == 0 else entry.time_stretch
            if new_target > 0:
                next_rule = lookup_auto_decay(transition_index, new_target)
                if next_rule is not None:
                    dur_ms = compute_decay_duration_ms(
                        next_rule, epoch_seconds=epoch_seconds, time_stretch=next_stretch
                    )
                    if dur_ms > 0:
                        next_eta = now_ms + dur_ms
                        timing_wheel.schedule_tile(
                            dest_x,
                            dest_y,
                            new_target,
                            next_eta,
                            slot_index=-1,
                            time_stretch=next_stretch,
                        )

            grid.set_tile(
                dest_x,
                dest_y,
                TileState(
                    object_id=new_target,
                    contained_ids=kept_ids,
                    metadata_id=next_meta,
                    decay_eta_ms=next_eta,
                    decay_time_stretch=next_stretch,
                    contained_decay_etas_ms=kept_etas,
                    floor_id=dest_floor,
                ),
            )
            c_coord, _ = world_to_chunk(dest_x, dest_y)
            changed_tiles_by_chunk.setdefault(c_coord, []).append(
                TileDelta(
                    x=dest_x,
                    y=dest_y,
                    object_id=new_target,
                    contained_ids=kept_ids,
                    metadata_id=next_meta,
                    floor_id=dest_floor,
                )
            )
            decay_events.append(
                AuditEventDelta("tile_decay", now_ms, 0, dest_x, dest_y, new_target)
            )

            for ov_oid, ov_eta in overflow:
                drop_item_to_world(
                    grid=grid,
                    timing_wheel=timing_wheel,
                    transition_index=transition_index,
                    epoch_seconds=epoch_seconds,
                    cx=dest_x,
                    cy=dest_y,
                    oid=ov_oid,
                    eta_ms=ov_eta,
                    ensure_chunk_fn=ensure_chunk_fn,
                    now_ms=now_ms,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                )
