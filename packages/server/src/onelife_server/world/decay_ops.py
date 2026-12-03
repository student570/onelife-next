"""World decay ops: tile, floor, contained-slot, held/mounted/clothing decays & drops."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from onelife_schema import ServerObjectDef, ServerWorldBundle, TileDelta

from onelife_server.core.containers import (
    can_mount_object,
    compute_effective_speed_mult,
    transform_container_contents_with_subs,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import (
    TransitionIndex,
    lookup_auto_decay,
    resolve_prob_set,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import (
    SUB_SLOT_BASE,
    DecayTimingWheel,
    compute_decay_duration_ms,
    decode_sub_slot_index,
    encode_sub_slot_index,
)

if TYPE_CHECKING:
    from onelife_server.world.animal_motion import AnimalMotionManager
    from onelife_server.world.property_ops import PropertyManager

DEFAULT_MAX_DECAYS_PER_TICK: int = 2048
DEFAULT_DROP_SEARCH_RADIUS: int = 8
FLOOR_DECAY_SLOT_INDEX: int = -2


def find_nearest_empty_tile(
    grid: ChunkGrid,
    cx: int,
    cy: int,
    *,
    max_radius: int = DEFAULT_DROP_SEARCH_RADIUS,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
) -> tuple[int, int] | None:
    """Return `(cx, cy)` if empty and unblocked, else nearest empty tile in Chebyshev spiral."""
    from onelife_server.world.advanced_ops import GridTileView

    tile_view = GridTileView(grid) if world_objects is not None else None

    def _check(tx: int, ty: int) -> bool:
        cc, _ = world_to_chunk(tx, ty)
        if not grid.has_chunk(cc):
            if ensure_chunk_fn is not None:
                ensure_chunk_fn(cc)
                if not grid.has_chunk(cc):
                    return False
        if grid.get_tile(tx, ty).object_id != 0:
            return False
        if world_objects is not None and tile_view is not None:
            if is_tile_blocked(tx, ty, tile_view, world_objects):
                return False
        return True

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
    contained_sub_ids: tuple[tuple[int, ...], ...] = (),
    contained_sub_etas_ms: tuple[tuple[int, ...], ...] = (),
    metadata_id: int = 0,
    decay_time_stretch: float = 1.0,
    max_radius: int = DEFAULT_DROP_SEARCH_RADIUS,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
    now_ms: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
) -> tuple[int, int] | None:
    """Place a dropped item (or container) onto nearest empty unblocked tile and schedule timers."""
    spot = find_nearest_empty_tile(
        grid,
        cx,
        cy,
        max_radius=max_radius,
        ensure_chunk_fn=ensure_chunk_fn,
        world_objects=world_objects,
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
    eff_sub_ids = contained_sub_ids if contained_ids and any(contained_sub_ids) else ()
    eff_sub_etas = contained_sub_etas_ms if eff_sub_ids else ()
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
            contained_sub_ids=eff_sub_ids,
            contained_sub_etas_ms=eff_sub_etas,
            floor_decay_eta_ms=existing.floor_decay_eta_ms,
        ),
    )
    if resolved_eta > 0:
        timing_wheel.schedule_tile(
            dx, dy, oid, resolved_eta, slot_index=-1, time_stretch=decay_time_stretch
        )
    else:
        timing_wheel.cancel_tile(dx, dy, slot_index=-1)
    timing_wheel.cancel_all_slots(dx, dy)
    _schedule_tile_slot_timers(
        timing_wheel, dx, dy, contained_ids, contained_etas_ms, eff_sub_ids, eff_sub_etas
    )
    c_coord, _ = world_to_chunk(dx, dy)
    changed_tiles_by_chunk.setdefault(c_coord, []).append(
        TileDelta(
            x=dx,
            y=dy,
            object_id=oid,
            contained_ids=contained_ids,
            metadata_id=resolved_meta,
            floor_id=existing.floor_id,
            contained_sub_ids=eff_sub_ids,
        )
    )
    return (dx, dy)


def _schedule_tile_slot_timers(
    timing_wheel: DecayTimingWheel,
    x: int,
    y: int,
    contained_ids: tuple[int, ...],
    contained_etas_ms: tuple[int, ...],
    contained_sub_ids: tuple[tuple[int, ...], ...] = (),
    contained_sub_etas_ms: tuple[tuple[int, ...], ...] = (),
) -> None:
    """Schedule both level-1 and level-2 contained-slot decay timers at `(x, y)`."""
    for idx, (c_oid, c_eta) in enumerate(zip(contained_ids, contained_etas_ms, strict=False)):
        if c_oid > 0 and c_eta > 0:
            timing_wheel.schedule_tile(x, y, c_oid, c_eta, slot_index=idx)
    for p_idx, (s_ids, s_etas) in enumerate(
        zip(contained_sub_ids, contained_sub_etas_ms, strict=False)
    ):
        for s_idx, (s_oid, s_eta) in enumerate(zip(s_ids, s_etas, strict=False)):
            if s_oid > 0 and s_eta > 0:
                timing_wheel.schedule_tile(
                    x, y, s_oid, s_eta, slot_index=encode_sub_slot_index(p_idx, s_idx)
                )


def _normalize_sub_tuples(
    sub_ids: list[tuple[int, ...]] | tuple[tuple[int, ...], ...],
    sub_etas: list[tuple[int, ...]] | tuple[tuple[int, ...], ...],
) -> tuple[tuple[tuple[int, ...], ...], tuple[tuple[int, ...], ...]]:
    if not sub_ids or not any(sub_ids):
        return (), ()
    t_ids = tuple(sub_ids)
    t_etas = tuple(sub_etas[: len(t_ids)])
    if len(t_etas) < len(t_ids):
        t_etas = t_etas + ((),) * (len(t_ids) - len(t_etas))
    return t_ids, t_etas


def _decay_slot_sequence(
    *,
    container_oid: int,
    contained_ids: tuple[int, ...],
    contained_etas_ms: tuple[int, ...],
    contained_sub_ids: tuple[tuple[int, ...], ...] = (),
    contained_sub_etas_ms: tuple[tuple[int, ...], ...] = (),
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    now_ms: int,
    rng: random.Random,
) -> tuple[
    bool,
    tuple[int, ...],
    tuple[int, ...],
    tuple[tuple[int, ...], ...],
    tuple[tuple[int, ...], ...],
]:
    """Advance due decay timers for level-1/2 items in a held, worn, or mounted container."""
    if not contained_ids:
        return False, contained_ids, contained_etas_ms, (), ()
    c_obj = world_bundle.objects.get(container_oid)
    stretch = c_obj.slot_time_stretch if c_obj is not None else 1.0
    ids = list(contained_ids)
    etas = list(contained_etas_ms[: len(ids)])
    while len(etas) < len(ids):
        etas.append(0)
    sub_ids: list[tuple[int, ...]] = list(contained_sub_ids[: len(ids)])
    while len(sub_ids) < len(ids):
        sub_ids.append(())
    sub_etas: list[tuple[int, ...]] = list(contained_sub_etas_ms[: len(ids)])
    while len(sub_etas) < len(ids):
        sub_etas.append(())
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
                    sub_ids.pop(i)
                    sub_etas.pop(i)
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
                if new_oid != cid:
                    new_slot_obj = world_bundle.objects.get(new_oid)
                    if new_slot_obj is not None and new_slot_obj.num_slots <= 0:
                        sub_ids[i] = ()
                        sub_etas[i] = ()
            else:
                etas[i] = 0
                changed = True
        # Advance level-2 nested sub-container items inside slot `i`
        if sub_ids[i]:
            inner_cont_obj = world_bundle.objects.get(ids[i])
            inner_stretch = inner_cont_obj.slot_time_stretch if inner_cont_obj is not None else 1.0
            s_id_list = list(sub_ids[i])
            s_eta_list = list(sub_etas[i][: len(s_id_list)])
            while len(s_eta_list) < len(s_id_list):
                s_eta_list.append(0)
            j = 0
            while j < len(s_id_list):
                sid = s_id_list[j]
                seta = s_eta_list[j]
                if sid > 0 and 0 < seta <= now_ms:
                    s_rule = lookup_auto_decay(transition_index, sid)
                    if s_rule is not None:
                        changed = True
                        new_sid = s_rule.new_target
                        if s_rule.target_change_chance < 1.0 and (
                            s_rule.target_change_chance <= 0.0
                            or rng.random() >= s_rule.target_change_chance
                        ):
                            new_sid = (
                                s_rule.new_target_no_change
                                if s_rule.new_target_no_change >= 0
                                else sid
                            )
                        new_sid = resolve_prob_set(new_sid, world_bundle.categories, rng)
                        if new_sid <= 0:
                            s_id_list.pop(j)
                            s_eta_list.pop(j)
                            continue
                        next_s_eta = 0
                        next_s_rule = lookup_auto_decay(transition_index, new_sid)
                        if next_s_rule is not None:
                            s_dur = compute_decay_duration_ms(
                                next_s_rule,
                                epoch_seconds=epoch_seconds,
                                time_stretch=inner_stretch,
                            )
                            if s_dur > 0:
                                next_s_eta = now_ms + s_dur
                        s_id_list[j] = new_sid
                        s_eta_list[j] = next_s_eta
                    else:
                        s_eta_list[j] = 0
                        changed = True
                j += 1
            sub_ids[i] = tuple(s_id_list)
            sub_etas[i] = tuple(s_eta_list)
        i += 1
    norm_sub_ids, norm_sub_etas = _normalize_sub_tuples(sub_ids, sub_etas)
    return changed, tuple(ids), tuple(etas), norm_sub_ids, norm_sub_etas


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
                    (
                        kept_ids,
                        kept_etas,
                        raw_h_sub_ids,
                        raw_h_sub_etas,
                        overflow,
                    ) = transform_container_contents_with_subs(
                        world_bundle.objects,
                        ent.held_object_id,
                        new_held,
                        ent.held_contained_ids,
                        ent.held_contained_etas_ms,
                        ent.held_contained_sub_ids,
                        ent.held_contained_sub_etas_ms,
                        now_ms,
                    )
                    kept_h_sub_ids, kept_h_sub_etas = _normalize_sub_tuples(
                        raw_h_sub_ids, raw_h_sub_etas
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
                    ent.held_contained_sub_ids = kept_h_sub_ids
                    ent.held_contained_sub_etas_ms = kept_h_sub_etas
                    ent.held_decay_eta_ms = next_eta
                    ent.held_decay_time_stretch = 1.0
                    if new_held == 0:
                        ent.held_metadata_id = 0
                    ent.speed_mult = compute_effective_speed_mult(
                        world_bundle.objects,
                        ent.clothing_slots,
                        ent.mounted_object_id,
                        ent.held_object_id,
                    )
                    entity_dirty = True
                    decay_events.append(
                        AuditEventDelta("held_decay", now_ms, ent.entity_id, ent.x, ent.y, new_held)
                    )
                    for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in overflow:
                        drop_item_to_world(
                            grid=grid,
                            timing_wheel=timing_wheel,
                            transition_index=transition_index,
                            epoch_seconds=epoch_seconds,
                            cx=ent.x,
                            cy=ent.y,
                            oid=ov_oid,
                            eta_ms=ov_eta,
                            contained_ids=ov_sub_ids,
                            contained_etas_ms=ov_sub_etas,
                            ensure_chunk_fn=ensure_chunk_fn,
                            world_objects=world_bundle.objects,
                            now_ms=now_ms,
                            changed_tiles_by_chunk=changed_tiles_by_chunk,
                        )
                else:
                    ent.held_decay_eta_ms = 0

            if ent.held_object_id > 0 and ent.held_contained_ids:
                changed, n_ids, n_etas, n_sub_ids, n_sub_etas = _decay_slot_sequence(
                    container_oid=ent.held_object_id,
                    contained_ids=ent.held_contained_ids,
                    contained_etas_ms=ent.held_contained_etas_ms,
                    contained_sub_ids=ent.held_contained_sub_ids,
                    contained_sub_etas_ms=ent.held_contained_sub_etas_ms,
                    transition_index=transition_index,
                    world_bundle=world_bundle,
                    epoch_seconds=epoch_seconds,
                    now_ms=now_ms,
                    rng=rng,
                )
                if changed:
                    ent.held_contained_ids = n_ids
                    ent.held_contained_etas_ms = n_etas
                    ent.held_contained_sub_ids = n_sub_ids
                    ent.held_contained_sub_etas_ms = n_sub_etas
                    entity_dirty = True

        # Worn clothing decay timers (and contained items inside worn backpacks/aprons/shorts)
        cc_map = ent.clothing_contained
        cc_etas_map = ent.clothing_contained_etas_ms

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
                slot_c_ids = tuple(cc_map.get(slot_key, ()))
                slot_c_etas = tuple(cc_etas_map.get(slot_key, ()))
                kept_w_ids, kept_w_etas, _, _, w_overflow = transform_container_contents_with_subs(
                    world_bundle.objects,
                    worn_oid,
                    new_worn,
                    slot_c_ids,
                    slot_c_etas,
                    (),
                    (),
                    now_ms,
                )
                if new_worn <= 0:
                    ent.clothing_slots.pop(slot_key, None)
                    ent.clothing_decay_etas_ms.pop(slot_key, None)
                    cc_map.pop(slot_key, None)
                    cc_etas_map.pop(slot_key, None)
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
                        if kept_w_ids:
                            cc_map[slot_key] = list(kept_w_ids)
                            cc_etas_map[slot_key] = list(kept_w_etas)
                        else:
                            cc_map.pop(slot_key, None)
                            cc_etas_map.pop(slot_key, None)
                    else:
                        ent.clothing_slots.pop(slot_key, None)
                        ent.clothing_decay_etas_ms.pop(slot_key, None)
                        cc_map.pop(slot_key, None)
                        cc_etas_map.pop(slot_key, None)
                        drop_item_to_world(
                            grid=grid,
                            timing_wheel=timing_wheel,
                            transition_index=transition_index,
                            epoch_seconds=epoch_seconds,
                            cx=ent.x,
                            cy=ent.y,
                            oid=new_worn,
                            eta_ms=next_w_eta,
                            contained_ids=kept_w_ids,
                            contained_etas_ms=kept_w_etas,
                            ensure_chunk_fn=ensure_chunk_fn,
                            world_objects=world_bundle.objects,
                            now_ms=now_ms,
                            changed_tiles_by_chunk=changed_tiles_by_chunk,
                        )
                for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in w_overflow:
                    drop_item_to_world(
                        grid=grid,
                        timing_wheel=timing_wheel,
                        transition_index=transition_index,
                        epoch_seconds=epoch_seconds,
                        cx=ent.x,
                        cy=ent.y,
                        oid=ov_oid,
                        eta_ms=ov_eta,
                        contained_ids=ov_sub_ids,
                        contained_etas_ms=ov_sub_etas,
                        ensure_chunk_fn=ensure_chunk_fn,
                        world_objects=world_bundle.objects,
                        now_ms=now_ms,
                        changed_tiles_by_chunk=changed_tiles_by_chunk,
                    )
                decay_events.append(
                    AuditEventDelta("clothing_decay", now_ms, ent.entity_id, ent.x, ent.y, new_worn)
                )
            if clothing_changed:
                ent.speed_mult = compute_effective_speed_mult(
                    world_bundle.objects,
                    ent.clothing_slots,
                    ent.mounted_object_id,
                    ent.held_object_id,
                )
                entity_dirty = True

        if cc_map:
            for slot_key, slot_c_ids in list(cc_map.items()):
                worn_oid = ent.clothing_slots.get(slot_key, 0)
                if worn_oid <= 0 or not slot_c_ids:
                    continue
                slot_c_etas = tuple(cc_etas_map.get(slot_key, ()))
                changed, n_ids, n_etas, _, _ = _decay_slot_sequence(
                    container_oid=worn_oid,
                    contained_ids=tuple(slot_c_ids),
                    contained_etas_ms=slot_c_etas,
                    transition_index=transition_index,
                    world_bundle=world_bundle,
                    epoch_seconds=epoch_seconds,
                    now_ms=now_ms,
                    rng=rng,
                )
                if changed:
                    if n_ids:
                        cc_map[slot_key] = list(n_ids)
                        cc_etas_map[slot_key] = list(n_etas)
                    else:
                        cc_map.pop(slot_key, None)
                        cc_etas_map.pop(slot_key, None)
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
                (
                    kept_m_ids,
                    kept_m_etas,
                    raw_m_sub_ids,
                    raw_m_sub_etas,
                    m_overflow,
                ) = transform_container_contents_with_subs(
                    world_bundle.objects,
                    ent.mounted_object_id,
                    new_mount,
                    ent.mounted_contained_ids,
                    ent.mounted_contained_etas_ms,
                    ent.mounted_contained_sub_ids,
                    ent.mounted_contained_sub_etas_ms,
                    now_ms,
                )
                kept_m_sub_ids, kept_m_sub_etas = _normalize_sub_tuples(
                    raw_m_sub_ids, raw_m_sub_etas
                )
                next_m_eta = 0
                if new_mount > 0:
                    nm_rule = lookup_auto_decay(transition_index, new_mount)
                    if nm_rule is not None:
                        mdur = compute_decay_duration_ms(nm_rule, epoch_seconds=epoch_seconds)
                        if mdur > 0:
                            next_m_eta = now_ms + mdur
                nm_obj = world_bundle.objects.get(new_mount) if new_mount > 0 else None
                still_rideable = new_mount > 0 and (nm_obj is None or can_mount_object(nm_obj))
                if still_rideable:
                    ent.mounted_object_id = new_mount
                    ent.mounted_contained_ids = kept_m_ids
                    ent.mounted_contained_etas_ms = kept_m_etas
                    ent.mounted_contained_sub_ids = kept_m_sub_ids
                    ent.mounted_contained_sub_etas_ms = kept_m_sub_etas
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
                            contained_sub_ids=kept_m_sub_ids,
                            contained_sub_etas_ms=kept_m_sub_etas,
                            metadata_id=ent.mounted_metadata_id,
                            decay_time_stretch=1.0,
                            ensure_chunk_fn=ensure_chunk_fn,
                            world_objects=world_bundle.objects,
                            now_ms=now_ms,
                            changed_tiles_by_chunk=changed_tiles_by_chunk,
                        )
                    ent.mounted_object_id = 0
                    ent.mounted_contained_ids = ()
                    ent.mounted_contained_etas_ms = ()
                    ent.mounted_contained_sub_ids = ()
                    ent.mounted_contained_sub_etas_ms = ()
                    ent.mounted_decay_eta_ms = 0
                    ent.mounted_metadata_id = 0
                    ent.mounted_decay_time_stretch = 1.0
                ent.speed_mult = compute_effective_speed_mult(
                    world_bundle.objects,
                    ent.clothing_slots,
                    ent.mounted_object_id,
                    ent.held_object_id,
                )
                entity_dirty = True
                decay_events.append(
                    AuditEventDelta("mount_decay", now_ms, ent.entity_id, ent.x, ent.y, new_mount)
                )
                for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in m_overflow:
                    drop_item_to_world(
                        grid=grid,
                        timing_wheel=timing_wheel,
                        transition_index=transition_index,
                        epoch_seconds=epoch_seconds,
                        cx=ent.x,
                        cy=ent.y,
                        oid=ov_oid,
                        eta_ms=ov_eta,
                        contained_ids=ov_sub_ids,
                        contained_etas_ms=ov_sub_etas,
                        ensure_chunk_fn=ensure_chunk_fn,
                        world_objects=world_bundle.objects,
                        now_ms=now_ms,
                        changed_tiles_by_chunk=changed_tiles_by_chunk,
                    )
            else:
                ent.mounted_decay_eta_ms = 0

        if ent.mounted_object_id > 0 and ent.mounted_contained_ids:
            changed, m_ids, m_etas, m_sub_ids, m_sub_etas = _decay_slot_sequence(
                container_oid=ent.mounted_object_id,
                contained_ids=ent.mounted_contained_ids,
                contained_etas_ms=ent.mounted_contained_etas_ms,
                contained_sub_ids=ent.mounted_contained_sub_ids,
                contained_sub_etas_ms=ent.mounted_contained_sub_etas_ms,
                transition_index=transition_index,
                world_bundle=world_bundle,
                epoch_seconds=epoch_seconds,
                now_ms=now_ms,
                rng=rng,
            )
            if changed:
                ent.mounted_contained_ids = m_ids
                ent.mounted_contained_etas_ms = m_etas
                ent.mounted_contained_sub_ids = m_sub_ids
                ent.mounted_contained_sub_etas_ms = m_sub_etas
                entity_dirty = True

    return entity_dirty


def _process_floor_decay(
    *,
    timing_wheel: DecayTimingWheel,
    grid: ChunkGrid,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    x: int,
    y: int,
    expected_floor_id: int,
    now_ms: int,
    rng: random.Random,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    decay_events: list[AuditEventDelta],
) -> None:
    """Advance due auto-decay timer for `TileState.floor_id` (`slot_index == -2`)."""
    cur = grid.get_tile(x, y)
    if cur.floor_id <= 0 or cur.floor_id != expected_floor_id:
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

    if new_oid <= 0:
        new_ids.pop(slot_idx)
        new_etas.pop(slot_idx)
        if slot_idx < len(new_sub_ids):
            new_sub_ids.pop(slot_idx)
        if slot_idx < len(new_sub_etas):
            new_sub_etas.pop(slot_idx)
        timing_wheel.cancel_all_slots(x, y)
        norm_ids_tmp, norm_etas_tmp = _normalize_sub_tuples(new_sub_ids, new_sub_etas)
        _schedule_tile_slot_timers(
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
            if new_slot_obj is not None and new_slot_obj.num_slots <= 0:
                if slot_idx < len(new_sub_ids):
                    new_sub_ids[slot_idx] = ()
                if slot_idx < len(new_sub_etas):
                    new_sub_etas[slot_idx] = ()

    final_sub_ids, final_sub_etas = _normalize_sub_tuples(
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


def _process_contained_sub_slot_decay(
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
        final_sub_ids, final_sub_etas = _normalize_sub_tuples(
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
        final_sub_ids, final_sub_etas = _normalize_sub_tuples(
            [tuple(s) for s in all_sub_ids], [tuple(s) for s in all_sub_etas]
        )
        timing_wheel.cancel_all_slots(x, y)
        _schedule_tile_slot_timers(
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
        final_sub_ids, final_sub_etas = _normalize_sub_tuples(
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

    processed = 0
    while max_per_tick <= 0 or processed < max_per_tick:
        remaining = (max_per_tick - processed) if max_per_tick > 0 else 0
        due = timing_wheel.pop_due(now_ms, max_items=remaining)
        if not due:
            break
        for entry in due:
            processed += 1
            if entry.slot_index == FLOOR_DECAY_SLOT_INDEX:
                _process_floor_decay(
                    timing_wheel=timing_wheel,
                    grid=grid,
                    transition_index=transition_index,
                    world_bundle=world_bundle,
                    epoch_seconds=epoch_seconds,
                    x=entry.x,
                    y=entry.y,
                    expected_floor_id=entry.expected_object_id,
                    now_ms=now_ms,
                    rng=rng,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                    decay_events=decay_events,
                )
                continue
            if entry.slot_index >= SUB_SLOT_BASE:
                p_idx, s_idx = decode_sub_slot_index(entry.slot_index)
                _process_contained_sub_slot_decay(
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
                )
                continue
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
                        contained_sub_ids=cur.contained_sub_ids,
                        contained_sub_etas_ms=cur.contained_sub_etas_ms,
                        floor_decay_eta_ms=cur.floor_decay_eta_ms,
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

            (
                kept_ids,
                kept_etas,
                raw_sub_ids,
                raw_sub_etas,
                overflow,
            ) = transform_container_contents_with_subs(
                world_bundle.objects,
                cur.object_id,
                new_target,
                cur.contained_ids,
                cur.contained_decay_etas_ms,
                cur.contained_sub_ids,
                cur.contained_sub_etas_ms,
                now_ms,
            )
            kept_sub_ids, kept_sub_etas = _normalize_sub_tuples(raw_sub_ids, raw_sub_etas)
            timing_wheel.cancel_all_slots(entry.x, entry.y)

            is_cyclic = is_cyclic_natural_decay(cur.object_id, rule, transition_index)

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
                    fallback_eta = 0
                    next_rule = lookup_auto_decay(transition_index, new_target)
                    if next_rule is not None:
                        fb_dur = compute_decay_duration_ms(
                            next_rule,
                            epoch_seconds=epoch_seconds,
                            time_stretch=entry.time_stretch,
                        )
                        if fb_dur > 0:
                            fallback_eta = now_ms + fb_dur
                    grid.set_tile(
                        entry.x,
                        entry.y,
                        TileState(
                            object_id=new_target,
                            contained_ids=kept_ids,
                            metadata_id=cur.metadata_id,
                            decay_eta_ms=fallback_eta,
                            decay_time_stretch=entry.time_stretch,
                            contained_decay_etas_ms=kept_etas,
                            floor_id=cur.floor_id,
                            contained_sub_ids=kept_sub_ids,
                            contained_sub_etas_ms=kept_sub_etas,
                            floor_decay_eta_ms=cur.floor_decay_eta_ms,
                        ),
                        mark_dirty=(not is_cyclic) or (new_target != cur.object_id),
                    )
                    animal_motion.start_motion(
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
                    )
                    for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in overflow:
                        drop_item_to_world(
                            grid=grid,
                            timing_wheel=timing_wheel,
                            transition_index=transition_index,
                            epoch_seconds=epoch_seconds,
                            cx=entry.x,
                            cy=entry.y,
                            oid=ov_oid,
                            eta_ms=ov_eta,
                            contained_ids=ov_sub_ids,
                            contained_etas_ms=ov_sub_etas,
                            ensure_chunk_fn=ensure_chunk_fn,
                            world_objects=world_bundle.objects,
                            now_ms=now_ms,
                            changed_tiles_by_chunk=changed_tiles_by_chunk,
                        )
                    continue

            dest_x, dest_y = entry.x, entry.y
            moved = False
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

            dest_existing = grid.get_tile(dest_x, dest_y)
            dest_floor = dest_existing.floor_id if moved else cur.floor_id
            dest_floor_eta = dest_existing.floor_decay_eta_ms if moved else cur.floor_decay_eta_ms

            if moved:
                mv_rule = None
                if cur.object_id != new_target:
                    mv_rule = lookup_moving_object_transition(
                        transition_index,
                        cur.object_id,
                        dest_existing.object_id,
                        dest_existing.floor_id,
                    )
                if mv_rule is None:
                    mv_rule = lookup_moving_object_transition(
                        transition_index,
                        new_target,
                        dest_existing.object_id,
                        dest_existing.floor_id,
                    )
                orig_oid = 0
                orig_eta = 0
                orig_floor = cur.floor_id
                orig_floor_eta = cur.floor_decay_eta_ms
                if mv_rule is not None:
                    na = resolve_prob_set(mv_rule.new_actor, world_bundle.categories, rng)
                    nt = resolve_prob_set(mv_rule.new_target, world_bundle.categories, rng)
                    if na > 0:
                        na_obj = world_bundle.objects.get(na)
                        if na_obj is not None and na_obj.floor:
                            orig_floor = na
                            fl_rule = lookup_auto_decay(transition_index, na)
                            if fl_rule is not None:
                                fl_dur = compute_decay_duration_ms(
                                    fl_rule, epoch_seconds=epoch_seconds
                                )
                                orig_floor_eta = (now_ms + fl_dur) if fl_dur > 0 else 0
                            else:
                                orig_floor_eta = 0
                        else:
                            orig_oid = na
                            na_rule = lookup_auto_decay(transition_index, na)
                            if na_rule is not None:
                                na_dur = compute_decay_duration_ms(
                                    na_rule, epoch_seconds=epoch_seconds
                                )
                                orig_eta = (now_ms + na_dur) if na_dur > 0 else 0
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

            _schedule_tile_slot_timers(
                timing_wheel, dest_x, dest_y, kept_ids, kept_etas, kept_sub_ids, kept_sub_etas
            )

            next_eta = 0
            if new_target == 0:
                next_meta = 0
            elif moved:
                next_meta = cur.metadata_id if cur.metadata_id > 0 else dest_existing.metadata_id
            else:
                next_meta = cur.metadata_id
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
                        next_ephemeral = is_cyclic_natural_decay(
                            new_target, next_rule, transition_index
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
                    contained_sub_ids=kept_sub_ids,
                    contained_sub_etas_ms=kept_sub_etas,
                    floor_decay_eta_ms=dest_floor_eta,
                ),
                mark_dirty=not (is_cyclic and new_target == cur.object_id and not moved),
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
                    contained_sub_ids=kept_sub_ids,
                )
            )
            if property_manager is not None:
                property_manager.on_tile_decayed(
                    dest_x,
                    dest_y,
                    old_oid=cur.object_id,
                    new_oid=new_target,
                    world_objects=world_bundle.objects,
                    now_ms=now_ms,
                )
            decay_events.append(
                AuditEventDelta("tile_decay", now_ms, 0, dest_x, dest_y, new_target)
            )

            for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in overflow:
                drop_item_to_world(
                    grid=grid,
                    timing_wheel=timing_wheel,
                    transition_index=transition_index,
                    epoch_seconds=epoch_seconds,
                    cx=dest_x,
                    cy=dest_y,
                    oid=ov_oid,
                    eta_ms=ov_eta,
                    contained_ids=ov_sub_ids,
                    contained_etas_ms=ov_sub_etas,
                    ensure_chunk_fn=ensure_chunk_fn,
                    world_objects=world_bundle.objects,
                    now_ms=now_ms,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                )
