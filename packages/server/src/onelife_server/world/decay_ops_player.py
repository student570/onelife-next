"""Player held, worn clothing, and mounted object auto-decay processing."""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import TYPE_CHECKING

from onelife_schema import ServerWorldBundle, TileDelta

from onelife_server.core.containers import (
    compute_effective_speed_mult,
    transform_container_contents_with_subs,
)
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import (
    TransitionIndex,
    lookup_auto_decay,
    resolve_prob_set,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.decay_ops_drop import drop_item_to_world, normalize_sub_tuples
from onelife_server.world.decay_ops_player_slots import decay_slot_sequence
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.timing_wheel import DecayTimingWheel, compute_decay_duration_ms

if TYPE_CHECKING:
    from onelife_server.world.property_ops_manager import PropertyManager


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
    property_manager: PropertyManager | None = None,
) -> bool:
    """Process due auto-decays on player held objects, clothing, and mounted objects."""
    entity_dirty = False

    def _make_tile_filter(actor: PlayerEntity) -> Callable[[int, int], bool] | None:
        active_pm = property_manager
        if active_pm is None or active_pm.claim_count() == 0:
            return None

        def _allowed(tx: int, ty: int) -> bool:
            rec, _ = active_pm.get_effective_protection(
                tx, ty, grid, world_bundle.objects, now_ms=now_ms
            )
            return rec is None or active_pm.is_authorized(
                rec, actor, now_ms=now_ms, entities=entities
            )

        return _allowed

    def _drop(
        actor: PlayerEntity,
        tile_filter: Callable[[int, int], bool] | None,
        oid: int,
        eta_ms: int,
        *,
        contained_ids: tuple[int, ...] = (),
        contained_etas_ms: tuple[int, ...] = (),
        contained_sub_ids: tuple[tuple[int, ...], ...] = (),
        contained_sub_etas_ms: tuple[tuple[int, ...], ...] = (),
        metadata_id: int = 0,
        decay_time_stretch: float = 1.0,
    ) -> None:
        drop_item_to_world(
            grid=grid,
            timing_wheel=timing_wheel,
            transition_index=transition_index,
            epoch_seconds=epoch_seconds,
            cx=actor.x,
            cy=actor.y,
            oid=oid,
            eta_ms=eta_ms,
            contained_ids=contained_ids,
            contained_etas_ms=contained_etas_ms,
            contained_sub_ids=contained_sub_ids,
            contained_sub_etas_ms=contained_sub_etas_ms,
            metadata_id=metadata_id,
            decay_time_stretch=decay_time_stretch,
            ensure_chunk_fn=ensure_chunk_fn,
            world_objects=world_bundle.objects,
            now_ms=now_ms,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            fallback_to_center=True,
            tile_filter=tile_filter,
            require_reachable=tile_filter is not None,
        )

    for ent in entities.all_entities():
        tile_filter = _make_tile_filter(ent)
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
                    kept_h_sub_ids, kept_h_sub_etas = normalize_sub_tuples(
                        raw_h_sub_ids, raw_h_sub_etas
                    )
                    next_stretch = ent.held_decay_time_stretch if new_held > 0 else 1.0
                    next_eta = 0
                    if new_held > 0:
                        next_rule = lookup_auto_decay(transition_index, new_held)
                        if next_rule is not None:
                            dur = compute_decay_duration_ms(
                                next_rule, epoch_seconds=epoch_seconds, time_stretch=next_stretch
                            )
                            if dur > 0:
                                next_eta = now_ms + dur
                    new_held_obj = world_bundle.objects.get(new_held) if new_held > 0 else None
                    unholdable = new_held_obj is not None and (
                        new_held_obj.permanent or new_held_obj.floor or new_held_obj.blocks_walking
                    )
                    if unholdable:
                        _drop(
                            ent,
                            tile_filter,
                            new_held,
                            next_eta,
                            contained_ids=kept_ids,
                            contained_etas_ms=kept_etas,
                            contained_sub_ids=kept_h_sub_ids,
                            contained_sub_etas_ms=kept_h_sub_etas,
                            metadata_id=ent.held_metadata_id,
                            decay_time_stretch=next_stretch,
                        )
                        ent.held_object_id = 0
                        ent.held_contained_ids = ent.held_contained_etas_ms = ()
                        ent.held_contained_sub_ids = ent.held_contained_sub_etas_ms = ()
                        ent.held_decay_eta_ms = ent.held_metadata_id = 0
                        ent.held_decay_time_stretch = 1.0
                    else:
                        ent.held_object_id = new_held
                        ent.held_contained_ids = kept_ids
                        ent.held_contained_etas_ms = kept_etas
                        ent.held_contained_sub_ids = kept_h_sub_ids
                        ent.held_contained_sub_etas_ms = kept_h_sub_etas
                        ent.held_decay_eta_ms = next_eta
                        ent.held_decay_time_stretch = next_stretch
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
                        _drop(
                            ent,
                            tile_filter,
                            ov_oid,
                            ov_eta,
                            contained_ids=ov_sub_ids,
                            contained_etas_ms=ov_sub_etas,
                        )
                else:
                    ent.held_decay_eta_ms = 0

            if ent.held_object_id > 0 and ent.held_contained_ids:
                held_spilled: list[tuple[int, int, tuple[int, ...], tuple[int, ...]]] = []
                changed, n_ids, n_etas, n_sub_ids, n_sub_etas = decay_slot_sequence(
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
                    spilled_with_subs=held_spilled,
                )
                if changed:
                    ent.held_contained_ids = n_ids
                    ent.held_contained_etas_ms = n_etas
                    ent.held_contained_sub_ids = n_sub_ids
                    ent.held_contained_sub_etas_ms = n_sub_etas
                    entity_dirty = True
                for sp_oid, sp_eta, sp_c_ids, sp_c_etas in held_spilled:
                    _drop(
                        ent,
                        tile_filter,
                        sp_oid,
                        sp_eta,
                        contained_ids=sp_c_ids,
                        contained_etas_ms=sp_c_etas,
                    )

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
                        _drop(
                            ent,
                            tile_filter,
                            new_worn,
                            next_w_eta,
                            contained_ids=kept_w_ids,
                            contained_etas_ms=kept_w_etas,
                        )
                for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in w_overflow:
                    _drop(
                        ent,
                        tile_filter,
                        ov_oid,
                        ov_eta,
                        contained_ids=ov_sub_ids,
                        contained_etas_ms=ov_sub_etas,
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
                worn_spilled: list[tuple[int, int, tuple[int, ...], tuple[int, ...]]] = []
                changed, n_ids, n_etas, _, _ = decay_slot_sequence(
                    container_oid=worn_oid,
                    contained_ids=tuple(slot_c_ids),
                    contained_etas_ms=slot_c_etas,
                    transition_index=transition_index,
                    world_bundle=world_bundle,
                    epoch_seconds=epoch_seconds,
                    now_ms=now_ms,
                    rng=rng,
                    spilled_with_subs=worn_spilled,
                )
                if changed:
                    if n_ids:
                        cc_map[slot_key] = list(n_ids)
                        cc_etas_map[slot_key] = list(n_etas)
                    else:
                        cc_map.pop(slot_key, None)
                        cc_etas_map.pop(slot_key, None)
                    entity_dirty = True
                for sp_oid, sp_eta, sp_c_ids, sp_c_etas in worn_spilled:
                    _drop(
                        ent,
                        tile_filter,
                        sp_oid,
                        sp_eta,
                        contained_ids=sp_c_ids,
                        contained_etas_ms=sp_c_etas,
                    )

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
                kept_m_sub_ids, kept_m_sub_etas = normalize_sub_tuples(
                    raw_m_sub_ids, raw_m_sub_etas
                )
                next_m_stretch = ent.mounted_decay_time_stretch if new_mount > 0 else 1.0
                next_m_eta = 0
                if new_mount > 0:
                    nm_rule = lookup_auto_decay(transition_index, new_mount)
                    if nm_rule is not None:
                        mdur = compute_decay_duration_ms(
                            nm_rule, epoch_seconds=epoch_seconds, time_stretch=next_m_stretch
                        )
                        if mdur > 0:
                            next_m_eta = now_ms + mdur
                nm_obj = world_bundle.objects.get(new_mount) if new_mount > 0 else None
                still_rideable = new_mount > 0 and (
                    nm_obj is None
                    or (nm_obj.rideable and (nm_obj.speed_mult > 0.0 or next_m_eta > 0))
                )
                if still_rideable:
                    ent.mounted_object_id = new_mount
                    ent.mounted_contained_ids = kept_m_ids
                    ent.mounted_contained_etas_ms = kept_m_etas
                    ent.mounted_contained_sub_ids = kept_m_sub_ids
                    ent.mounted_contained_sub_etas_ms = kept_m_sub_etas
                    ent.mounted_decay_eta_ms = next_m_eta
                    ent.mounted_decay_time_stretch = next_m_stretch
                else:
                    if new_mount > 0:
                        _drop(
                            ent,
                            tile_filter,
                            new_mount,
                            next_m_eta,
                            contained_ids=kept_m_ids,
                            contained_etas_ms=kept_m_etas,
                            contained_sub_ids=kept_m_sub_ids,
                            contained_sub_etas_ms=kept_m_sub_etas,
                            metadata_id=ent.mounted_metadata_id,
                            decay_time_stretch=next_m_stretch,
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
                    _drop(
                        ent,
                        tile_filter,
                        ov_oid,
                        ov_eta,
                        contained_ids=ov_sub_ids,
                        contained_etas_ms=ov_sub_etas,
                    )
            else:
                ent.mounted_decay_eta_ms = 0

        if ent.mounted_object_id > 0 and ent.mounted_contained_ids:
            mount_spilled: list[tuple[int, int, tuple[int, ...], tuple[int, ...]]] = []
            changed, m_ids, m_etas, m_sub_ids, m_sub_etas = decay_slot_sequence(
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
                spilled_with_subs=mount_spilled,
            )
            if changed:
                ent.mounted_contained_ids = m_ids
                ent.mounted_contained_etas_ms = m_etas
                ent.mounted_contained_sub_ids = m_sub_ids
                ent.mounted_contained_sub_etas_ms = m_sub_etas
                entity_dirty = True
            for sp_oid, sp_eta, sp_c_ids, sp_c_etas in mount_spilled:
                _drop(
                    ent,
                    tile_filter,
                    sp_oid,
                    sp_eta,
                    contained_ids=sp_c_ids,
                    contained_etas_ms=sp_c_etas,
                )

    return entity_dirty
