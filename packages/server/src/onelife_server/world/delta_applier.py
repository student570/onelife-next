"""Apply StepDeltas from step_kernel onto mutable ChunkGrid, EntityTable & DecayTimingWheel."""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import TYPE_CHECKING

from onelife_schema import ServerWorldBundle, TileDelta

from onelife_server.core.step_kernel import AuditEventDelta, StepDeltas
from onelife_server.core.transition_engine import TransitionIndex
from onelife_server.observability.logging import get_logger
from onelife_server.world.advanced_ops import BLEED_DURATION_MS
from onelife_server.world.biome_gen import generate_chunk_if_absent
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.delta_applier_snapshots import (
    MAX_ALCOHOL_DURATION_MS,
    MAX_POSSIBLE_POSITIONS,
    MAX_SNAPSHOT_MOVE_DIST,
    build_step_snapshots,
    compute_player_speed_mult,
)
from onelife_server.world.delta_applier_snapshots import (
    coerce_nested_int_tuples as _coerce_nested_int_tuples,
)
from onelife_server.world.delta_applier_snapshots import (
    get_clothing_contained_tuples as _get_clothing_contained_tuples,
)
from onelife_server.world.delta_applier_snapshots import (
    set_clothing_contained as _set_clothing_contained,
)
from onelife_server.world.delta_applier_tiles import (
    PendingOverflowDrop,
    apply_tile_changes,
)
from onelife_server.world.delta_applier_tiles import (
    drop_overflow_with_retry as _drop_overflow_with_retry,
)
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel

if TYPE_CHECKING:
    from onelife_server.world.animal_motion import AnimalMotionManager
    from onelife_server.world.property_ops import PropertyManager

_log = get_logger("delta_applier")


def apply_step_deltas(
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
) -> None:
    """Mutate authoritative world state from immutable StepDeltas."""
    last_move_seq_by_eid: dict[int, int] = {}
    for mv in deltas.moves:
        if (ent := entities.get_by_entity_id(mv.entity_id)) is not None:
            ent.x, ent.y, ent.facing = mv.new_x, mv.new_y, mv.new_facing
            ent.move_budget_tiles = mv.new_move_budget_tiles
            ent.last_move_ms = mv.new_last_move_ms
            last_move_seq_by_eid[mv.entity_id] = mv.cmd_seq
            center_cc, _ = world_to_chunk(ent.x, ent.y)
            if ensure_chunk_fn is not None:
                ensure_chunk_fn(center_cc)
            else:
                generate_chunk_if_absent(grid, center_cc, world_bundle, rng_seed)
            grid.touch_chunk(center_cc, now_ms)
    speed_dirty_eids: set[int] = set()
    pending_overflows: list[PendingOverflowDrop] = []
    for hc in deltas.held_changes:
        if (ent := entities.get_by_entity_id(hc.entity_id)) is not None:
            ent.held_object_id = hc.new_held_object_id
            ent.held_contained_ids = hc.new_held_contained_ids
            ent.held_contained_etas_ms = hc.new_held_contained_etas_ms
            ent.held_decay_eta_ms = hc.new_held_decay_eta_ms
            ent.held_decay_time_stretch = hc.new_held_decay_time_stretch
            ent.held_metadata_id = hc.held_metadata_id
            if hc.new_held_contained_ids and hc.new_held_contained_sub_ids:
                ent.held_contained_sub_ids = hc.new_held_contained_sub_ids
                ent.held_contained_sub_etas_ms = hc.new_held_contained_sub_etas_ms
            else:
                ent.held_contained_sub_ids = ()
                ent.held_contained_sub_etas_ms = ()
            speed_dirty_eids.add(ent.entity_id)
            for ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in hc.overflow_drops:
                pending_overflows.append((ent.x, ent.y, ov_oid, ov_eta, ov_sub_ids, ov_sub_etas))
    for fc in deltas.food_changes:
        if (ent := entities.get_by_entity_id(fc.entity_id)) is not None:
            ent.food, ent.yum_bonus = fc.new_food, fc.new_yum_bonus
            ent.last_ate_id = fc.last_ate_id
            ent.eaten_food_ids = set(fc.new_eaten_food_ids)
            new_yum_chain: object = getattr(fc, "new_yum_chain", None)
            if isinstance(new_yum_chain, int) and not isinstance(new_yum_chain, bool):
                ent.yum_chain = new_yum_chain
            if fc.satisfied_craving:
                ent.satisfied_craving_pending = True
            if ent.food > 0:
                ent.starving_since_ms = 0
            if fc.alcohol_value > 0:
                ent.alcohol_until_ms = min(
                    now_ms + MAX_ALCOHOL_DURATION_MS,
                    max(ent.alcohol_until_ms, now_ms) + fc.alcohol_value * 10_000,
                )
    for cc in deltas.clothing_changes:
        if (ent := entities.get_by_entity_id(cc.entity_id)) is not None:
            ent.clothing_slots = dict(cc.new_clothing_slots)
            ent.clothing_decay_etas_ms = dict(cc.new_clothing_decay_etas_ms)
            ent.speed_mult = cc.new_speed_mult
            _set_clothing_contained(
                ent, cc.new_clothing_contained_ids, cc.new_clothing_contained_etas_ms
            )
            speed_dirty_eids.add(ent.entity_id)
    for mc in deltas.mount_changes:
        if (ent := entities.get_by_entity_id(mc.entity_id)) is not None:
            ent.mounted_object_id = mc.new_mounted_object_id
            ent.mounted_contained_ids = mc.new_mounted_contained_ids
            ent.mounted_contained_etas_ms = mc.new_mounted_contained_etas_ms
            ent.mounted_decay_eta_ms = mc.new_mounted_decay_eta_ms
            ent.mounted_metadata_id = mc.new_mounted_metadata_id
            ent.mounted_decay_time_stretch = mc.new_mounted_decay_time_stretch
            if mc.new_mounted_object_id <= 0 or not mc.new_mounted_contained_ids:
                ent.mounted_contained_sub_ids = ()
                ent.mounted_contained_sub_etas_ms = ()
            else:
                ent.mounted_contained_sub_ids = _coerce_nested_int_tuples(
                    mc.mounted_contained_sub_ids
                )
                ent.mounted_contained_sub_etas_ms = _coerce_nested_int_tuples(
                    mc.mounted_contained_sub_etas_ms
                )
            ent.speed_mult = mc.new_speed_mult
            speed_dirty_eids.add(ent.entity_id)
    for eid in speed_dirty_eids:
        if (ent := entities.get_by_entity_id(eid)) is not None:
            ent.speed_mult = compute_player_speed_mult(world_bundle.objects, ent)
    for crc in deltas.carry_changes:
        carrier = entities.get_by_entity_id(crc.carrier_entity_id)
        baby = entities.get_by_entity_id(crc.baby_entity_id)
        if crc.carrying:
            if carrier is not None and baby is not None:
                carrier.held_player_id = baby.entity_id
                baby.carried_by_entity_id = carrier.entity_id
                if crc.cmd_seq >= last_move_seq_by_eid.get(baby.entity_id, -1):
                    baby.x, baby.y = carrier.x, carrier.y
        else:
            if carrier is not None and carrier.held_player_id == crc.baby_entity_id:
                carrier.held_player_id = 0
            if baby is not None:
                baby.carried_by_entity_id = 0
                if crc.cmd_seq >= last_move_seq_by_eid.get(baby.entity_id, -1):
                    baby.x, baby.y = crc.drop_x, crc.drop_y

    moved_coords = apply_tile_changes(
        deltas=deltas,
        entities=entities,
        grid=grid,
        timing_wheel=timing_wheel,
        transition_index=transition_index,
        world_bundle=world_bundle,
        rng_seed=rng_seed,
        epoch_seconds=epoch_seconds,
        now_ms=now_ms,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
        ensure_chunk_fn=ensure_chunk_fn,
        tick_rng=tick_rng,
        animal_motion=animal_motion,
        property_manager=property_manager,
        audit_events_out=audit_events_out,
        pending_overflows=pending_overflows,
    )
    for cx, cy, ov_oid, ov_eta, ov_sub_ids, ov_sub_etas in pending_overflows:
        _drop_overflow_with_retry(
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

    for hmc in deltas.home_changes:
        if (ent := entities.get_by_entity_id(hmc.entity_id)) is not None:
            hx, hy = moved_coords.get((hmc.home_x, hmc.home_y), (hmc.home_x, hmc.home_y))
            ent.home_x = hx
            ent.home_y = hy
            ent.has_home = True

    for ci in deltas.combat_injuries:
        victim = entities.get_by_entity_id(ci.victim_entity_id)
        if victim is not None:
            is_snake_bleeding = (
                victim.last_hazard_object_id == 764 and victim.bleed_lethal_at_ms > now_ms
            )
            bleed_end = now_ms + BLEED_DURATION_MS
            victim.bleeding_until_ms = max(victim.bleeding_until_ms, bleed_end)
            if victim.bleed_lethal_at_ms <= 0:
                victim.bleed_lethal_at_ms = bleed_end
            else:
                victim.bleed_lethal_at_ms = min(victim.bleed_lethal_at_ms, bleed_end)
            victim.hazard_immune_until_ms = max(victim.hazard_immune_until_ms, now_ms + 3_000)
            if ci.attacker_entity_id > 0:
                victim.last_attacker_entity_id = ci.attacker_entity_id
                if not is_snake_bleeding:
                    victim.last_hazard_object_id = 0
            if ci.wound_object_id > 0:
                victim.__dict__["wound_object_id"] = ci.wound_object_id
            if ci.metadata_id > 0:
                victim.__dict__["wound_metadata_id"] = ci.metadata_id


__all__ = [
    "MAX_ALCOHOL_DURATION_MS",
    "MAX_POSSIBLE_POSITIONS",
    "MAX_SNAPSHOT_MOVE_DIST",
    "_coerce_nested_int_tuples",
    "_drop_overflow_with_retry",
    "_get_clothing_contained_tuples",
    "_set_clothing_contained",
    "apply_step_deltas",
    "build_step_snapshots",
    "compute_player_speed_mult",
]
