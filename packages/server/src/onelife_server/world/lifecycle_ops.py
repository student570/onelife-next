"""World lifecycle operations: biome ground_heat, physiology, nursing, and death drops."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import (
    PlayerStatsUpdate,
    ServerObjectDef,
    ServerWorldBundle,
    TileDelta,
)

from onelife_server.core.physiology import (
    BASE_HUNGER_INTERVAL_SEC,
    STARVATION_GRACE_MS,
    canonical_yum_food_id,
    compute_clothing_r,
    normalize_ground_heat,
    step_physiology,
)
from onelife_server.core.social import SocialModifiers
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import TransitionIndex
from onelife_server.world.advanced_ops_hazards import has_wall_between
from onelife_server.world.biome_gen import get_biome
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.craving_pool import build_edible_craving_pool
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.lifecycle_ops_death import (
    DROP_SEARCH_MAX_RADIUS as DROP_SEARCH_MAX_RADIUS,
)
from onelife_server.world.lifecycle_ops_death import (
    _find_drop_tile as _find_drop_tile,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.world.lifecycle_ops_death import (
    _find_unblocked_release_tile as _find_unblocked_release_tile,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.world.lifecycle_ops_death import (
    drop_player_belongings as drop_player_belongings,
)
from onelife_server.world.lifecycle_ops_death import (
    settle_player_death as settle_player_death,
)
from onelife_server.world.tick_engine_events import emit_physiology_edge_hints
from onelife_server.world.timing_wheel import DecayTimingWheel

if TYPE_CHECKING:
    from onelife_server.world.property_ops import PropertyManager

NURSE_INTERVAL_MS: int = 4_000
NURSE_MIN_AGE: float = 14.0
NURSE_MAX_AGE: float = 40.0
ENV_CACHE_TTL_MS: int = 500
ENV_CACHE_INVALIDATE_RADIUS: int = 6


def sample_nearby_heat(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    px: int,
    py: int,
    *,
    radius: int = 3,
    held_object_id: int = 0,
) -> float:
    """Sample nearby tile & held `heat_value` within Chebyshev `radius` (`<= 3`), in `[-1, 1]`."""
    total_heat = 0.0
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            tile = grid.get_tile(px + dx, py + dy)
            if tile.object_id <= 0:
                continue
            obj = world_objects.get(tile.object_id)
            if obj is not None and obj.heat_value != 0:
                if (dx or dy) and has_wall_between(grid, world_objects, px, py, px + dx, py + dy):
                    continue
                dist = max(abs(dx), abs(dy))
                total_heat += float(obj.heat_value) / float(1 + dist)
    if held_object_id > 0:
        held_obj = world_objects.get(held_object_id)
        if held_obj is not None and held_obj.heat_value != 0:
            total_heat += float(held_obj.heat_value)
    return max(-1.0, min(1.0, total_heat * 0.05))


def _has_nearby_structure(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    x: int,
    y: int,
) -> bool:
    """Quick 3x3 check for any floor or wall tile around `(x, y)` to skip outdoor BFS."""
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            t = grid.get_tile(x + dx, y + dy)
            if t.floor_id > 0:
                return True
            if t.object_id > 0:
                obj = world_objects.get(t.object_id)
                if obj is not None and (obj.wall_layer or obj.floor):
                    return True
    return False


def release_carried_baby(
    carrier: PlayerEntity,
    baby: PlayerEntity,
    *,
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
) -> None:
    """Release `baby` from `carrier` onto a passable 4-connected tile near `carrier`."""
    rx, ry = _find_unblocked_release_tile(
        grid,
        world_objects,
        carrier.x,
        carrier.y,
        ensure_chunk_fn=ensure_chunk_fn,
    )
    baby.x, baby.y = rx, ry
    baby.carried_by_entity_id = 0
    if carrier.held_player_id == baby.entity_id:
        carrier.held_player_id = 0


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
    edible_canonical_ids: tuple[int, ...] | None = None,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    write_grave_metadata_fn: Callable[[int, int, str], int] | None = None,
    remove_entity_fn: Callable[[int], None] | None = None,
    property_manager: PropertyManager | None = None,
    is_tutorial: bool = False,
) -> tuple[bool, tuple[int, ...]]:
    """Advance physiology for all live players; handle nursing, death drops, graves & stats."""
    entity_dirty = False
    disconnect_sids: list[int] = []
    all_ents = list(entities.all_entities())

    # Pre-pass: reconcile carry links, auto-release over-age (>= 3y) infants, and nurse before
    # physiology/death checks so infants can be fed before starvation evaluation.
    for ent in all_ents:
        if ent.carried_by_entity_id > 0:
            carrier = entities.get_by_entity_id(ent.carried_by_entity_id)
            if carrier is None or carrier.held_player_id != ent.entity_id:
                ent.carried_by_entity_id = 0
                entity_dirty = True
        if ent.held_player_id > 0:
            baby = entities.get_by_entity_id(ent.held_player_id)
            if baby is None or baby.carried_by_entity_id != ent.entity_id:
                ent.held_player_id = 0
                entity_dirty = True
            elif baby.age >= 3.0:
                release_carried_baby(
                    ent,
                    baby,
                    grid=grid,
                    world_objects=world_bundle.objects,
                    ensure_chunk_fn=ensure_chunk_fn,
                )
                entity_dirty = True
            else:
                carrier_obj = world_bundle.objects.get(ent.object_id)
                is_female = carrier_obj is None or not carrier_obj.male
                if (
                    is_female
                    and NURSE_MIN_AGE <= ent.age <= NURSE_MAX_AGE
                    and baby.age < 3.0
                    and baby.food < baby.max_food
                    and (ent.food + ent.yum_bonus) > 2
                    and (now_ms - ent.last_nurse_ms >= NURSE_INTERVAL_MS)
                ):
                    baby.food = min(baby.max_food, baby.food + 1)
                    baby.starving_since_ms = 0
                    if ent.yum_bonus > 0:
                        ent.yum_bonus -= 1
                    else:
                        ent.food -= 1
                    ent.last_nurse_ms = now_ms
                    phys_events.append(
                        AuditEventDelta("baby_nurse", now_ms, ent.entity_id, ent.x, ent.y, 0)
                    )

    edible_pool: tuple[int, ...] | None = edible_canonical_ids
    changed_coords: tuple[tuple[int, int], ...] = tuple(
        (td.x, td.y) for tds in changed_tiles_by_chunk.values() for td in tds
    )

    for ent in all_ents:
        sid = ent.session_id
        prev_age_int = int(ent.age)
        clothing_r_map = {
            slot: obj.r_value
            for slot, oid in ent.clothing_slots.items()
            if (obj := world_bundle.objects.get(oid)) is not None
        }
        clothing_r = compute_clothing_r(clothing_r_map)
        carrier = (
            entities.get_by_entity_id(ent.carried_by_entity_id)
            if ent.carried_by_entity_id > 0
            else None
        )
        is_carried_baby = carrier is not None
        nearby_tile_changed = bool(changed_coords) and any(
            max(abs(cx - ent.x), abs(cy - ent.y)) <= ENV_CACHE_INVALIDATE_RADIUS
            for cx, cy in changed_coords
        )
        moved = ent.x != ent.env_cache_x or ent.y != ent.env_cache_y
        ttl_expired = (
            ent.env_cache_ms < 0
            or now_ms < ent.env_cache_ms
            or (now_ms - ent.env_cache_ms) >= ENV_CACHE_TTL_MS
        )
        if ttl_expired or nearby_tile_changed or moved:
            need_indoors_bfs = (
                ttl_expired
                or nearby_tile_changed
                or ent.env_cache_indoors
                or _has_nearby_structure(grid, world_bundle.objects, ent.x, ent.y)
            )
            if need_indoors_bfs:
                is_indoors, indoor_r = compute_indoors_status(
                    grid, world_bundle.objects, ent.x, ent.y
                )
            else:
                is_indoors = False
                indoor_r = 0.0
            cached_biome = grid.get_cached_biome(ent.x, ent.y)
            biome = (
                cached_biome
                if cached_biome is not None
                else get_biome(ent.x, ent.y, world_seed, world_bundle)
            )
            ground_heat = world_bundle.ground_heat.get(biome, 0.0)
            nearby_heat = sample_nearby_heat(grid, world_bundle.objects, ent.x, ent.y)
            ent.env_cache_x = ent.x
            ent.env_cache_y = ent.y
            if need_indoors_bfs or ttl_expired:
                ent.env_cache_ms = now_ms
            ent.env_cache_indoors = is_indoors
            ent.env_cache_indoor_r = indoor_r
            ent.env_cache_ground_heat = ground_heat
            ent.env_cache_nearby_heat = nearby_heat
        else:
            is_indoors = ent.env_cache_indoors
            indoor_r = ent.env_cache_indoor_r
            ground_heat = ent.env_cache_ground_heat
            nearby_heat = ent.env_cache_nearby_heat
        effective_indoor_r = indoor_r if is_indoors else 0.0
        s_mod = social_mods.get(ent.entity_id) if social_mods is not None else None
        eff_hunger_sec = (
            base_hunger_interval_sec / max(0.5, 1.0 - s_mod.hunger_reduction)
            if s_mod is not None and s_mod.hunger_reduction > 0.0
            else base_hunger_interval_sec
        )

        is_bleeding = ent.bleed_lethal_at_ms > 0 or ent.bleeding_until_ms > now_ms
        if not is_bleeding and (
            ent.bleeding_until_ms > 0
            or ent.last_attacker_entity_id > 0
            or ent.last_hazard_object_id > 0
        ):
            ent.bleeding_until_ms = 0
            ent.bleed_lethal_at_ms = 0
            ent.last_attacker_entity_id = 0
            ent.last_hazard_object_id = 0
            entity_dirty = True
        is_intoxicated = ent.alcohol_until_ms > now_ms
        if not is_intoxicated and ent.alcohol_until_ms > 0:
            ent.alcohol_until_ms = 0
        alcohol_temp_bonus = 0.08 if is_intoxicated else 0.0
        if is_intoxicated:
            eff_hunger_sec *= 0.85
        has_fever = ent.fever_until_ms > now_ms
        if not has_fever and ent.fever_until_ms > 0:
            ent.fever_until_ms = 0
            ent.fever_object_id = 0
            if ent.emote == "ill":
                ent.emote = ""
                ent.emote_until_ms = 0
            entity_dirty = True
        fever_temp_bonus = 0.15 if has_fever else 0.0
        if has_fever:
            eff_hunger_sec *= 0.65
        if ent.emote_until_ms > 0 and now_ms >= ent.emote_until_ms:
            ent.emote = ""
            ent.emote_until_ms = 0
            entity_dirty = True

        held_heat_contrib = 0.0
        if ent.held_object_id > 0:
            held_obj = world_bundle.objects.get(ent.held_object_id)
            if held_obj is not None and held_obj.heat_value != 0:
                held_heat_contrib = float(held_obj.heat_value) * 0.05
        eff_ground_heat = ground_heat
        eff_nearby_heat = max(-1.0, min(1.0, nearby_heat + held_heat_contrib))
        eff_clothing_r = clothing_r
        if is_carried_baby and carrier is not None:
            # Maternal thermostatic buffer: dampen extreme cold/heat toward neutral 0.5
            # so neither naked tundra mothers nor fur-clad desert mothers harm carried infants.
            eff_ground_heat = normalize_ground_heat(ground_heat) * 0.25
            eff_nearby_heat = nearby_heat * 0.25
            if ground_heat <= 0.2:
                carrier_r_map = {
                    slot: obj.r_value
                    for slot, oid in carrier.clothing_slots.items()
                    if (obj := world_bundle.objects.get(oid)) is not None
                }
                eff_clothing_r = max(clothing_r, compute_clothing_r(carrier_r_map))
            else:
                eff_clothing_r = min(clothing_r, 0.2)
        res = step_physiology(
            age=ent.age,
            food=ent.food,
            yum_bonus=ent.yum_bonus,
            hunger_acc_sec=ent.hunger_acc_sec,
            dt_sec=dt_sec,
            ground_heat=eff_ground_heat,
            nearby_heat=eff_nearby_heat,
            clothing_r=eff_clothing_r,
            indoor_r=effective_indoor_r,
            seconds_per_year=seconds_per_year,
            base_hunger_interval_sec=eff_hunger_sec,
            temp_delta=(
                (s_mod.temp_delta if s_mod is not None else 0.0)
                + alcohol_temp_bonus
                + fever_temp_bonus
            ),
            now_ms=now_ms,
            starving_since_ms=ent.starving_since_ms,
            starvation_grace_ms=STARVATION_GRACE_MS,
            bleeding=is_bleeding,
            bleed_lethal_at_ms=ent.bleed_lethal_at_ms,
            last_attacker_entity_id=ent.last_attacker_entity_id,
            last_hazard_object_id=ent.last_hazard_object_id,
        )
        ent.age, ent.food, ent.max_food = res.new_age, res.new_food, res.new_max_food
        ent.yum_bonus, ent.temperature, ent.hunger_acc_sec = (
            res.new_yum_bonus,
            res.new_temperature,
            res.new_hunger_acc_sec,
        )
        ent.starving_since_ms = res.new_starving_since_ms
        if is_tutorial:
            ent.age = min(ent.age, 55.0)
            ent.food = max(ent.food, 4)
            ent.starving_since_ms = 0
            ent.bleeding_until_ms = ent.bleed_lethal_at_ms = 0
            ent.fever_until_ms = ent.fever_object_id = 0
            is_bleeding = False
            has_fever = False
        if int(ent.age) != prev_age_int:
            entity_dirty = True

        if not is_tutorial and res.death_reason is not None:
            dead_sid = settle_player_death(
                ent,
                death_reason=res.death_reason,
                entities=entities,
                grid=grid,
                timing_wheel=timing_wheel,
                transition_index=transition_index,
                world_bundle=world_bundle,
                epoch_seconds=epoch_seconds,
                grave_object_id=grave_object_id,
                now_ms=now_ms,
                schedule_tile_fn=schedule_tile_fn,
                remove_session_fn=remove_session_fn,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
                phys_events=phys_events,
                per_session=per_session,
                bond_count_fn=bond_count_fn,
                on_death_fn=on_death_fn,
                ensure_chunk_fn=ensure_chunk_fn,
                write_grave_metadata_fn=write_grave_metadata_fn,
                remove_entity_fn=remove_entity_fn,
                property_manager=property_manager,
            )
            if dead_sid is not None:
                disconnect_sids.append(dead_sid)
            entity_dirty = True
            continue

        if ent.carried_by_entity_id > 0 and ent.age >= 3.0:
            live_carrier = entities.get_by_entity_id(ent.carried_by_entity_id)
            if live_carrier is not None:
                release_carried_baby(
                    live_carrier,
                    ent,
                    grid=grid,
                    world_objects=world_bundle.objects,
                    ensure_chunk_fn=ensure_chunk_fn,
                )
            else:
                ent.carried_by_entity_id = 0
            entity_dirty = True

        ate_obj = world_bundle.objects.get(ent.last_ate_id) if ent.last_ate_id > 0 else None
        ate_canon = canonical_yum_food_id(ate_obj) if ate_obj is not None else 0
        satisfied_craving = ent.satisfied_craving_pending or (
            ent.craving_id > 0
            and (ent.last_ate_id == ent.craving_id or ate_canon == ent.craving_id)
        )
        if satisfied_craving:
            ent.satisfied_craving_pending = False
            if edible_pool is None:
                edible_pool = build_edible_craving_pool(world_bundle.objects)
            remaining = [oid for oid in edible_pool if oid not in ent.eaten_food_ids]
            if remaining:
                pick_idx = world_seed ^ ent.entity_id ^ len(ent.eaten_food_ids) ^ (now_ms // 1000)
                ent.craving_id = remaining[abs(pick_idx) % len(remaining)]
            else:
                ent.craving_id = 0
        if sid <= 0:
            continue
        temp_q = round(ent.temperature * 100)
        age_int = int(ent.age)
        cur_home = (ent.home_x, ent.home_y, ent.has_home)
        cur_dying = ent.starving_since_ms > 0 and ent.food <= 0
        emit_physiology_edge_hints(
            ent,
            prev_dying=ent.last_sent_dying,
            cur_dying=cur_dying,
            satisfied_craving=satisfied_craving,
            now_ms=now_ms,
            per_session=per_session,
        )
        if (
            ent.food != ent.last_sent_food
            or age_int != ent.last_sent_age_int
            or ent.yum_bonus != ent.last_sent_yum
            or temp_q != ent.last_sent_temp_q
            or ent.craving_id != ent.last_sent_craving
            or cur_home != ent.last_sent_home
            or is_bleeding != ent.last_sent_bleeding
            or cur_dying != ent.last_sent_dying
            or has_fever != ent.last_sent_fever
            or (now_ms - ent.last_stats_sent_ms >= 5000)
        ):
            ent.last_sent_food = ent.food
            ent.last_sent_age_int = age_int
            ent.last_sent_yum = ent.yum_bonus
            ent.last_sent_temp_q = temp_q
            ent.last_sent_craving = ent.craving_id
            ent.last_sent_home = cur_home
            ent.last_sent_bleeding = is_bleeding
            ent.last_sent_dying = cur_dying
            ent.last_sent_fever = has_fever
            ent.last_stats_sent_ms = now_ms
            upd = PlayerStatsUpdate(
                age=ent.age,
                food=ent.food,
                max_food=ent.max_food,
                temperature=ent.temperature,
                yum_bonus=ent.yum_bonus,
                last_ate_id=ent.last_ate_id,
                craving_id=ent.craving_id,
                home_x=ent.home_x,
                home_y=ent.home_y,
                has_home=ent.has_home,
                bleeding=is_bleeding,
                dying=cur_dying,
                fever=has_fever,
                yum_chain=ent.yum_chain,
            )
            per_session.setdefault(sid, []).append(msgspec.msgpack.encode(upd))

    return entity_dirty, tuple(disconnect_sids)
