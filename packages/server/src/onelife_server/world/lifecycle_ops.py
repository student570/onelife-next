"""World lifecycle operations: biome ground_heat, physiology, nursing, and death drops."""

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

from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.physiology import (
    BASE_HUNGER_INTERVAL_SEC,
    STARVATION_GRACE_MS,
    canonical_yum_food_id,
    compute_clothing_r,
    step_physiology,
)
from onelife_server.core.social import SocialModifiers
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import TransitionIndex
from onelife_server.world.advanced_ops import GridTileView
from onelife_server.world.biome_gen import get_biome
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.decay_ops import drop_item_to_world, find_nearest_empty_tile
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.timing_wheel import DecayTimingWheel

NURSE_INTERVAL_MS: int = 4_000
NURSE_MIN_AGE: float = 14.0
NURSE_MAX_AGE: float = 40.0
DROP_SEARCH_MAX_RADIUS: int = 8
ENV_CACHE_TTL_MS: int = 500
ENV_CACHE_INVALIDATE_RADIUS: int = 6


def _find_unblocked_release_tile(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    x: int,
    y: int,
    *,
    max_radius: int = 2,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
) -> tuple[int, int]:
    """Return `(x, y)` if unblocked, else nearest unblocked tile within `max_radius`."""
    tile_view = GridTileView(grid)

    def _ok(tx: int, ty: int) -> bool:
        cc, _ = world_to_chunk(tx, ty)
        if not grid.has_chunk(cc) and ensure_chunk_fn is not None:
            ensure_chunk_fn(cc)
        return not is_tile_blocked(tx, ty, tile_view, world_objects)

    if _ok(x, y):
        return (x, y)
    for r in range(1, max_radius + 1):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if abs(dx) != r and abs(dy) != r:
                    continue
                tx, ty = x + dx, y + dy
                if _ok(tx, ty):
                    return (tx, ty)
    return (x, y)


def _find_drop_tile(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef] | None,
    cx: int,
    cy: int,
    *,
    max_radius: int = DROP_SEARCH_MAX_RADIUS,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
) -> tuple[int, int] | None:
    """Find nearest empty unblocked tile in Chebyshev spiral `0..max_radius`."""
    tile_view = GridTileView(grid) if world_objects is not None else None

    def _ensure(tx: int, ty: int) -> bool:
        cc, _ = world_to_chunk(tx, ty)
        if not grid.has_chunk(cc):
            if ensure_chunk_fn is not None:
                ensure_chunk_fn(cc)
                if not grid.has_chunk(cc):
                    return False
        return True

    def _is_empty_unblocked(tx: int, ty: int) -> bool:
        if not _ensure(tx, ty):
            return False
        if grid.get_tile(tx, ty).object_id != 0:
            return False
        if world_objects is not None and tile_view is not None:
            return not is_tile_blocked(tx, ty, tile_view, world_objects)
        return True

    if _is_empty_unblocked(cx, cy):
        return (cx, cy)
    for r in range(1, max_radius + 1):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if abs(dx) != r and abs(dy) != r:
                    continue
                tx, ty = cx + dx, cy + dy
                if _is_empty_unblocked(tx, ty):
                    return (tx, ty)
    return find_nearest_empty_tile(
        grid, cx, cy, max_radius=max_radius, ensure_chunk_fn=ensure_chunk_fn
    )


def drop_player_belongings(
    ent: PlayerEntity,
    *,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    epoch_seconds: int,
    now_ms: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
) -> None:
    """Drop player's held item, clothing (with contents), and mount safely to ground."""

    def _drop_one(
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
        spot = _find_drop_tile(
            grid,
            world_objects,
            ent.x,
            ent.y,
            max_radius=DROP_SEARCH_MAX_RADIUS,
            ensure_chunk_fn=ensure_chunk_fn,
        )
        tx, ty = spot if spot is not None else (ent.x, ent.y)
        drop_item_to_world(
            grid=grid,
            timing_wheel=timing_wheel,
            transition_index=transition_index,
            epoch_seconds=epoch_seconds,
            cx=tx,
            cy=ty,
            oid=oid,
            eta_ms=eta_ms,
            contained_ids=contained_ids,
            contained_etas_ms=contained_etas_ms,
            contained_sub_ids=contained_sub_ids,
            contained_sub_etas_ms=contained_sub_etas_ms,
            metadata_id=metadata_id,
            decay_time_stretch=decay_time_stretch,
            max_radius=0 if spot is not None else DROP_SEARCH_MAX_RADIUS,
            now_ms=now_ms,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            ensure_chunk_fn=ensure_chunk_fn,
        )

    if ent.held_object_id > 0:
        _drop_one(
            ent.held_object_id,
            ent.held_decay_eta_ms,
            contained_ids=ent.held_contained_ids,
            contained_etas_ms=ent.held_contained_etas_ms,
            contained_sub_ids=ent.held_contained_sub_ids,
            contained_sub_etas_ms=ent.held_contained_sub_etas_ms,
            metadata_id=ent.held_metadata_id,
            decay_time_stretch=ent.held_decay_time_stretch,
        )
        ent.held_object_id = 0
        ent.held_contained_ids = ()
        ent.held_contained_etas_ms = ()
        ent.held_contained_sub_ids = ()
        ent.held_contained_sub_etas_ms = ()
        ent.held_decay_eta_ms = 0
        ent.held_decay_time_stretch = 1.0
        ent.held_metadata_id = 0

    for slot, worn_oid in list(ent.clothing_slots.items()):
        if worn_oid > 0:
            _drop_one(
                worn_oid,
                ent.clothing_decay_etas_ms.get(slot, 0),
                contained_ids=tuple(ent.clothing_contained.get(slot, ())),
                contained_etas_ms=tuple(ent.clothing_contained_etas_ms.get(slot, ())),
            )
    ent.clothing_slots.clear()
    ent.clothing_decay_etas_ms.clear()
    ent.clothing_contained.clear()
    ent.clothing_contained_etas_ms.clear()

    if ent.mounted_object_id > 0:
        _drop_one(
            ent.mounted_object_id,
            ent.mounted_decay_eta_ms,
            contained_ids=ent.mounted_contained_ids,
            contained_etas_ms=ent.mounted_contained_etas_ms,
            contained_sub_ids=ent.mounted_contained_sub_ids,
            contained_sub_etas_ms=ent.mounted_contained_sub_etas_ms,
            metadata_id=ent.mounted_metadata_id,
            decay_time_stretch=ent.mounted_decay_time_stretch,
        )
        ent.mounted_object_id = 0
        ent.mounted_contained_ids = ()
        ent.mounted_contained_etas_ms = ()
        ent.mounted_contained_sub_ids = ()
        ent.mounted_contained_sub_etas_ms = ()
        ent.mounted_decay_eta_ms = 0
        ent.mounted_decay_time_stretch = 1.0
        ent.mounted_metadata_id = 0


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


def settle_player_death(
    ent: PlayerEntity,
    *,
    death_reason: str,
    entities: EntityTable,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    epoch_seconds: int,
    grave_object_id: int,
    now_ms: int,
    schedule_tile_fn: Callable[[int, int, int, int], int],
    remove_session_fn: Callable[[int], None],
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    phys_events: list[AuditEventDelta],
    per_session: dict[int, list[bytes]],
    bond_count_fn: Callable[[int], int] | None = None,
    on_death_fn: Callable[[PlayerEntity, str, int], None] | None = None,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    write_grave_metadata_fn: Callable[[int, int, str], int] | None = None,
) -> int | None:
    """Settle standard player death (release baby, drop items, place grave, send DeathSummary)."""
    sid = ent.session_id
    if ent.held_player_id > 0:
        if (carried := entities.get_by_entity_id(ent.held_player_id)) is not None:
            rx, ry = _find_unblocked_release_tile(
                grid,
                world_bundle.objects,
                ent.x,
                ent.y,
                ensure_chunk_fn=ensure_chunk_fn,
            )
            carried.x, carried.y = rx, ry
            carried.carried_by_entity_id = 0
        ent.held_player_id = 0
    if ent.carried_by_entity_id > 0:
        if (carrier := entities.get_by_entity_id(ent.carried_by_entity_id)) is not None:
            if carrier.held_player_id == ent.entity_id:
                carrier.held_player_id = 0
        ent.carried_by_entity_id = 0

    drop_player_belongings(
        ent,
        grid=grid,
        timing_wheel=timing_wheel,
        transition_index=transition_index,
        epoch_seconds=epoch_seconds,
        now_ms=now_ms,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
        ensure_chunk_fn=ensure_chunk_fn,
        world_objects=world_bundle.objects,
    )

    grave_spot = _find_drop_tile(
        grid,
        world_bundle.objects,
        ent.x,
        ent.y,
        max_radius=DROP_SEARCH_MAX_RADIUS,
        ensure_chunk_fn=ensure_chunk_fn,
    )
    recorded_grave_id = 0
    gx, gy = ent.x, ent.y
    if grave_spot is not None:
        gx, gy = grave_spot
        recorded_grave_id = grave_object_id
        schedule_tile_fn(gx, gy, grave_object_id, now_ms)
        grave_meta_id = 0
        if write_grave_metadata_fn is not None:
            epitaph_name = ent.character_name.upper()[:32] if ent.character_name else "UNNAMED"
            epitaph = f"{epitaph_name} (age {round(ent.age)}, {death_reason})"
            grave_meta_id = write_grave_metadata_fn(gx, gy, epitaph)
        grave_tile = grid.get_tile(gx, gy)
        c_coord, _ = world_to_chunk(gx, gy)
        changed_tiles_by_chunk.setdefault(c_coord, []).append(
            TileDelta(
                x=gx,
                y=gy,
                object_id=grave_object_id,
                metadata_id=grave_meta_id or grave_tile.metadata_id,
                floor_id=grave_tile.floor_id,
            )
        )

    if sid > 0:
        final_food = 0 if death_reason == "starvation" else ent.food
        death_stats = PlayerStatsUpdate(
            age=ent.age,
            food=final_food,
            max_food=ent.max_food,
            temperature=ent.temperature,
            yum_bonus=ent.yum_bonus,
            last_ate_id=ent.last_ate_id,
            craving_id=ent.craving_id,
            fever=ent.fever_until_ms > now_ms,
        )
        per_session.setdefault(sid, []).append(msgspec.msgpack.encode(death_stats))
        summary = DeathSummary(
            age_years=round(ent.age),
            character_name=ent.character_name.upper()[:32],
            soul_id=ent.soul_id if ent.age >= 18.0 else None,
            lineage_eve_id=ent.lineage_eve_id,
            death_reason=death_reason,
            yum_bonus=ent.yum_bonus,
            active_bond_count=bond_count_fn(ent.entity_id) if bond_count_fn else 0,
        )
        per_session.setdefault(sid, []).append(msgspec.msgpack.encode(summary))
    phys_events.append(
        AuditEventDelta("player_death", now_ms, ent.entity_id, gx, gy, recorded_grave_id)
    )
    if on_death_fn is not None:
        on_death_fn(ent, death_reason, now_ms)
    if sid > 0:
        remove_session_fn(sid)
        return sid
    entities.remove_entity(ent.entity_id)
    return None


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
                rx, ry = _find_unblocked_release_tile(
                    grid,
                    world_bundle.objects,
                    ent.x,
                    ent.y,
                    ensure_chunk_fn=ensure_chunk_fn,
                )
                baby.x, baby.y = rx, ry
                baby.carried_by_entity_id = 0
                ent.held_player_id = 0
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
        if not is_bleeding and ent.bleeding_until_ms > 0:
            ent.bleeding_until_ms = 0
            ent.bleed_lethal_at_ms = 0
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
            eff_ground_heat = ground_heat * 0.25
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
        )
        new_temp = (
            0.5 + (res.new_temperature - 0.5) * 0.25 if is_carried_baby else res.new_temperature
        )
        ent.age, ent.food, ent.max_food = res.new_age, res.new_food, res.new_max_food
        ent.yum_bonus, ent.temperature, ent.hunger_acc_sec = (
            res.new_yum_bonus,
            new_temp,
            res.new_hunger_acc_sec,
        )
        ent.starving_since_ms = res.new_starving_since_ms
        if int(ent.age) != prev_age_int:
            entity_dirty = True

        if res.death_reason is not None:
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
            )
            if dead_sid is not None:
                disconnect_sids.append(dead_sid)
            entity_dirty = True
            continue

        ate_obj = world_bundle.objects.get(ent.last_ate_id) if ent.last_ate_id > 0 else None
        ate_canon = canonical_yum_food_id(ate_obj) if ate_obj is not None else 0
        if ent.satisfied_craving_pending or (
            ent.craving_id > 0
            and (ent.last_ate_id == ent.craving_id or ate_canon == ent.craving_id)
        ):
            ent.satisfied_craving_pending = False
            if edible_pool is None:
                edible_pool = tuple(
                    sorted(
                        {
                            canonical_yum_food_id(obj)
                            for obj in world_bundle.objects.values()
                            if obj.food_value > 0
                            and not obj.is_use_dummy
                            and not obj.is_variable_dummy
                        }
                    )
                )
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
            )
            per_session.setdefault(sid, []).append(msgspec.msgpack.encode(upd))

    return entity_dirty, tuple(disconnect_sids)
