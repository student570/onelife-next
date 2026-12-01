"""World lifecycle operations: biome ground_heat, physiology, and death drops."""

from __future__ import annotations

from collections.abc import Callable, Mapping

import msgspec
from onelife_schema import (
    DeathSummary,
    PlayerStatsUpdate,
    ServerObjectDef,
    ServerWorldBundle,
    TileDelta,
)

from onelife_server.core.physiology import (
    BASE_HUNGER_INTERVAL_SEC,
    compute_clothing_r,
    step_physiology,
)
from onelife_server.core.social import SocialModifiers
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import TransitionIndex
from onelife_server.world.biome_gen import get_biome
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.decay_ops import drop_item_to_world, find_nearest_empty_tile
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.timing_wheel import DecayTimingWheel


def sample_nearby_heat(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    px: int,
    py: int,
    *,
    radius: int = 3,
) -> float:
    """Sample nearby tile `heat_value` within Chebyshev `radius` (`<= 3`), scaled to `[-1, 1]`."""
    total_heat = 0.0
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            tile = grid.get_tile(px + dx, py + dy)
            if tile.object_id <= 0:
                continue
            obj = world_objects.get(tile.object_id)
            if obj is not None and obj.heat_value != 0:
                dist = max(abs(dx), abs(dy))
                total_heat += float(obj.heat_value) / float(1 + dist)
    return max(-1.0, min(1.0, total_heat * 0.05))


def step_all_physiology(
    *,
    entities: EntityTable,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    world_seed: int,
    epoch_seconds: int,
    grave_object_id: int,
    now_ms: int,
    dt_sec: float,
    seconds_per_year: float,
    base_hunger_interval_sec: float = BASE_HUNGER_INTERVAL_SEC,
    schedule_tile_fn: Callable[[int, int, int, int], int],
    remove_session_fn: Callable[[int], None],
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    phys_events: list[AuditEventDelta],
    per_session: dict[int, list[bytes]],
    social_mods: Mapping[int, SocialModifiers] | None = None,
    bond_count_fn: Callable[[int], int] | None = None,
    on_death_fn: Callable[[PlayerEntity, str, int], None] | None = None,
) -> tuple[bool, tuple[int, ...]]:
    """Advance physiology for all live players; handle death drops, graves & stats updates."""
    entity_dirty = False
    disconnect_sids: list[int] = []

    for sid in list(entities.session_ids()):
        ent = entities.get_by_session(sid)
        if ent is None:
            continue

        prev_age_int = int(ent.age)
        clothing_r_map = {
            slot: obj.r_value
            for slot, oid in ent.clothing_slots.items()
            if (obj := world_bundle.objects.get(oid)) is not None
        }
        clothing_r = compute_clothing_r(clothing_r_map)
        is_indoors, indoor_r = compute_indoors_status(grid, world_bundle.objects, ent.x, ent.y)
        if is_indoors:
            clothing_r += indoor_r
        biome = get_biome(ent.x, ent.y, world_seed, world_bundle)
        ground_heat = world_bundle.ground_heat.get(biome, 0.0)
        nearby_heat = sample_nearby_heat(grid, world_bundle.objects, ent.x, ent.y)
        s_mod = social_mods.get(ent.entity_id) if social_mods is not None else None
        eff_hunger_sec = (
            base_hunger_interval_sec / max(0.5, 1.0 - s_mod.hunger_reduction)
            if s_mod is not None and s_mod.hunger_reduction > 0.0
            else base_hunger_interval_sec
        )

        res = step_physiology(
            age=ent.age,
            food=ent.food,
            yum_bonus=ent.yum_bonus,
            hunger_acc_sec=ent.hunger_acc_sec,
            dt_sec=dt_sec,
            ground_heat=ground_heat,
            nearby_heat=nearby_heat,
            clothing_r=clothing_r,
            seconds_per_year=seconds_per_year,
            base_hunger_interval_sec=eff_hunger_sec,
            temp_delta=s_mod.temp_delta if s_mod is not None else 0.0,
        )
        ent.age, ent.food, ent.max_food = res.new_age, res.new_food, res.new_max_food
        ent.yum_bonus, ent.temperature, ent.hunger_acc_sec = (
            res.new_yum_bonus,
            res.new_temperature,
            res.new_hunger_acc_sec,
        )
        if int(ent.age) != prev_age_int:
            entity_dirty = True

        if res.death_reason is not None:
            if ent.held_object_id > 0:
                drop_item_to_world(
                    grid=grid,
                    timing_wheel=timing_wheel,
                    transition_index=transition_index,
                    epoch_seconds=epoch_seconds,
                    cx=ent.x,
                    cy=ent.y,
                    oid=ent.held_object_id,
                    eta_ms=ent.held_decay_eta_ms,
                    contained_ids=ent.held_contained_ids,
                    contained_etas_ms=ent.held_contained_etas_ms,
                    now_ms=now_ms,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                )
                ent.held_object_id = 0
                ent.held_contained_ids = ()
                ent.held_contained_etas_ms = ()
                ent.held_decay_eta_ms = 0

            for worn_oid in ent.clothing_slots.values():
                if worn_oid > 0:
                    drop_item_to_world(
                        grid=grid,
                        timing_wheel=timing_wheel,
                        transition_index=transition_index,
                        epoch_seconds=epoch_seconds,
                        cx=ent.x,
                        cy=ent.y,
                        oid=worn_oid,
                        eta_ms=0,
                        now_ms=now_ms,
                        changed_tiles_by_chunk=changed_tiles_by_chunk,
                    )
            ent.clothing_slots.clear()

            if ent.mounted_object_id > 0:
                drop_item_to_world(
                    grid=grid,
                    timing_wheel=timing_wheel,
                    transition_index=transition_index,
                    epoch_seconds=epoch_seconds,
                    cx=ent.x,
                    cy=ent.y,
                    oid=ent.mounted_object_id,
                    eta_ms=0,
                    now_ms=now_ms,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                )
                ent.mounted_object_id = 0

            grave_spot = find_nearest_empty_tile(grid, ent.x, ent.y, max_radius=2)
            recorded_grave_id = 0
            gx, gy = ent.x, ent.y
            if grave_spot is not None:
                gx, gy = grave_spot
                recorded_grave_id = grave_object_id
                schedule_tile_fn(gx, gy, grave_object_id, now_ms)
                c_coord, _ = world_to_chunk(gx, gy)
                changed_tiles_by_chunk.setdefault(c_coord, []).append(
                    TileDelta(x=gx, y=gy, object_id=grave_object_id)
                )

            zero_stats = PlayerStatsUpdate(
                age=ent.age,
                food=0,
                max_food=ent.max_food,
                temperature=ent.temperature,
                yum_bonus=ent.yum_bonus,
                last_ate_id=ent.last_ate_id,
                craving_id=ent.craving_id,
            )
            per_session.setdefault(sid, []).append(msgspec.msgpack.encode(zero_stats))
            summary = DeathSummary(
                age_years=round(ent.age),
                character_name=ent.character_name.upper()[:32],
                soul_id=ent.soul_id if ent.age >= 18.0 else None,
                lineage_eve_id=ent.lineage_eve_id,
                death_reason=res.death_reason,
                yum_bonus=ent.yum_bonus,
                active_bond_count=bond_count_fn(ent.entity_id) if bond_count_fn else 0,
            )
            per_session.setdefault(sid, []).append(msgspec.msgpack.encode(summary))
            phys_events.append(
                AuditEventDelta("player_death", now_ms, ent.entity_id, gx, gy, recorded_grave_id)
            )
            if on_death_fn is not None:
                on_death_fn(ent, res.death_reason, now_ms)
            remove_session_fn(sid)
            disconnect_sids.append(sid)
            entity_dirty = True
            continue

        if ent.craving_id > 0 and ent.last_ate_id == ent.craving_id:
            edible = [
                oid
                for oid, obj in world_bundle.objects.items()
                if obj.food_value > 0
                and not obj.is_use_dummy
                and not obj.is_variable_dummy
                and oid not in ent.eaten_food_ids
            ]
            if edible:
                ent.craving_id = edible[0]
        temp_q = round(ent.temperature * 100)
        age_int = int(ent.age)
        if (
            ent.food != ent.last_sent_food
            or age_int != ent.last_sent_age_int
            or ent.yum_bonus != ent.last_sent_yum
            or temp_q != ent.last_sent_temp_q
            or ent.craving_id != ent.last_sent_craving
            or (now_ms - ent.last_stats_sent_ms >= 5000)
        ):
            ent.last_sent_food = ent.food
            ent.last_sent_age_int = age_int
            ent.last_sent_yum = ent.yum_bonus
            ent.last_sent_temp_q = temp_q
            ent.last_sent_craving = ent.craving_id
            ent.last_stats_sent_ms = now_ms
            upd = PlayerStatsUpdate(
                age=ent.age,
                food=ent.food,
                max_food=ent.max_food,
                temperature=ent.temperature,
                yum_bonus=ent.yum_bonus,
                last_ate_id=ent.last_ate_id,
                craving_id=ent.craving_id,
            )
            per_session.setdefault(sid, []).append(msgspec.msgpack.encode(upd))

    return entity_dirty, tuple(disconnect_sids)
