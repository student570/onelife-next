"""World lifecycle death settlement, release tile lookup, and belonging drops."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import (
    DeathSummary,
    PlayerStatsUpdate,
    ServerObjectDef,
    ServerWorldBundle,
    TileDelta,
)

from onelife_server.core.containers import (
    move_contained_metadata_ids,
    set_contained_metadata_ids,
    transform_container_contents_with_subs,
)
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.step_helpers import (
    lookup_generic_drop_rule,
    normalize_sub_contents,
)
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import TransitionIndex
from onelife_server.world.advanced_ops import GridTileView
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.decay_ops import drop_item_to_world, find_nearest_empty_tile
from onelife_server.world.decay_ops_drop import find_drop_tile
from onelife_server.world.decay_ops_player_slots import split_container_overflow_metadata
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.timing_wheel import DecayTimingWheel

if TYPE_CHECKING:
    from onelife_server.world.property_ops_manager import PropertyManager

DROP_SEARCH_MAX_RADIUS: int = 8


def find_unblocked_release_tile(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    x: int,
    y: int,
    *,
    max_radius: int = 4,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
) -> tuple[int, int]:
    """Return `(x, y)` if unblocked, else adjacent passable tile without crossing walls."""
    tile_view = GridTileView(grid)

    def _ok(tx: int, ty: int) -> bool:
        cc, _ = world_to_chunk(tx, ty)
        if not grid.has_chunk(cc) and ensure_chunk_fn is not None:
            ensure_chunk_fn(cc)
        return not is_tile_blocked(tx, ty, tile_view, world_objects)

    if _ok(x, y) or max_radius <= 0:
        return (x, y)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nx, ny = x + dx, y + dy
        if _ok(nx, ny):
            return (nx, ny)
    return (x, y)


_find_unblocked_release_tile = find_unblocked_release_tile


def _make_death_tile_filter(
    ent: PlayerEntity,
    *,
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef] | None,
    property_manager: PropertyManager | None,
    now_ms: int,
    entities: EntityTable | None = None,
) -> Callable[[int, int], bool] | None:
    if property_manager is None or world_objects is None or property_manager.claim_count() == 0:
        return None

    def _allowed(tx: int, ty: int) -> bool:
        rec, _ = property_manager.get_effective_protection(
            tx, ty, grid, world_objects, now_ms=now_ms
        )
        return rec is None or property_manager.is_authorized(
            rec, ent, now_ms=now_ms, entities=entities
        )

    return _allowed


def _find_drop_tile(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef] | None,
    cx: int,
    cy: int,
    *,
    max_radius: int = DROP_SEARCH_MAX_RADIUS,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    tile_filter: Callable[[int, int], bool] | None = None,
) -> tuple[int, int] | None:
    """Prefer 4-connected reachable unblocked tile respecting `tile_filter`, with safe fallback."""
    spot = find_drop_tile(
        grid,
        cx,
        cy,
        max_radius=max_radius,
        ensure_chunk_fn=ensure_chunk_fn,
        world_objects=world_objects,
        tile_filter=tile_filter,
        require_reachable=world_objects is not None,
    )
    if spot is not None:
        return spot
    if world_objects is not None:
        spot = find_drop_tile(
            grid,
            cx,
            cy,
            max_radius=max_radius,
            ensure_chunk_fn=ensure_chunk_fn,
            world_objects=world_objects,
            tile_filter=tile_filter,
            require_reachable=False,
        )
        if spot is not None:
            return spot
    if tile_filter is None:
        return find_nearest_empty_tile(
            grid, cx, cy, max_radius=max_radius, ensure_chunk_fn=ensure_chunk_fn
        )
    return None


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
    property_manager: PropertyManager | None = None,
    entities: EntityTable | None = None,
) -> None:
    """Drop player's held item, clothing (with contents), and mount safely to ground."""
    tile_filter = _make_death_tile_filter(
        ent,
        grid=grid,
        world_objects=world_objects,
        property_manager=property_manager,
        now_ms=now_ms,
        entities=entities,
    )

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
    ) -> tuple[int, int] | None:
        spot = _find_drop_tile(
            grid,
            world_objects,
            ent.x,
            ent.y,
            max_radius=DROP_SEARCH_MAX_RADIUS,
            ensure_chunk_fn=ensure_chunk_fn,
            tile_filter=tile_filter,
        )
        if spot is None and tile_filter is not None:
            return None
        tx, ty = spot if spot is not None else (ent.x, ent.y)
        dropped_pos = drop_item_to_world(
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
            world_objects=world_objects,
            tile_filter=tile_filter,
        )
        return dropped_pos

    if ent.held_object_id > 0:
        h_pos = _drop_one(
            ent.held_object_id,
            ent.held_decay_eta_ms,
            contained_ids=ent.held_contained_ids,
            contained_etas_ms=ent.held_contained_etas_ms,
            contained_sub_ids=ent.held_contained_sub_ids,
            contained_sub_etas_ms=ent.held_contained_sub_etas_ms,
            metadata_id=ent.held_metadata_id,
            decay_time_stretch=ent.held_decay_time_stretch,
        )
        if ent.held_contained_ids:
            if h_pos is not None:
                move_contained_metadata_ids(
                    ("held", ent.entity_id, 0),
                    ent.held_object_id,
                    ("ground", h_pos[0], h_pos[1]),
                    ent.held_object_id,
                    ent.held_contained_ids,
                )
            else:
                set_contained_metadata_ids(("held", ent.entity_id, 0), ent.held_object_id, (), ())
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
            w_cids = tuple(ent.clothing_contained.get(slot, ()))
            w_pos = _drop_one(
                worn_oid,
                ent.clothing_decay_etas_ms.get(slot, 0),
                contained_ids=w_cids,
                contained_etas_ms=tuple(ent.clothing_contained_etas_ms.get(slot, ())),
            )
            if w_cids:
                if w_pos is not None:
                    move_contained_metadata_ids(
                        ("worn", ent.entity_id, slot),
                        worn_oid,
                        ("ground", w_pos[0], w_pos[1]),
                        worn_oid,
                        w_cids,
                    )
                else:
                    set_contained_metadata_ids(("worn", ent.entity_id, slot), worn_oid, (), ())
    ent.clothing_slots.clear()
    ent.clothing_decay_etas_ms.clear()
    ent.clothing_contained.clear()
    ent.clothing_contained_etas_ms.clear()

    if ent.mounted_object_id > 0:
        raw_mount_oid = ent.mounted_object_id
        w_objs: Mapping[int, ServerObjectDef] = world_objects if world_objects is not None else {}
        drop_rule, _ = lookup_generic_drop_rule(
            transition_index, raw_mount_oid, w_objs.get(raw_mount_oid)
        )
        drop_mount_oid = (
            drop_rule.new_target
            if (drop_rule is not None and drop_rule.new_target > 0)
            else raw_mount_oid
        )
        kept_ids, kept_etas, kept_sids, kept_setas, mount_ov = (
            transform_container_contents_with_subs(
                w_objs,
                raw_mount_oid,
                drop_mount_oid,
                ent.mounted_contained_ids,
                ent.mounted_contained_etas_ms,
                ent.mounted_contained_sub_ids,
                ent.mounted_contained_sub_etas_ms,
                now_ms,
            )
        )
        norm_sids, norm_setas = normalize_sub_contents(kept_sids, kept_setas)
        m_pos = _drop_one(
            drop_mount_oid,
            ent.mounted_decay_eta_ms if drop_mount_oid == raw_mount_oid else 0,
            contained_ids=kept_ids,
            contained_etas_ms=kept_etas,
            contained_sub_ids=norm_sids,
            contained_sub_etas_ms=norm_setas,
            metadata_id=ent.mounted_metadata_id,
            decay_time_stretch=(
                ent.mounted_decay_time_stretch if drop_mount_oid == raw_mount_oid else 1.0
            ),
        )
        mount_ov_metas = split_container_overflow_metadata(
            ("mounted", ent.entity_id, 0),
            raw_mount_oid,
            ent.mounted_contained_ids,
            kept_ids,
            len(mount_ov),
        )
        if ent.mounted_contained_ids:
            if m_pos is not None and kept_ids:
                move_contained_metadata_ids(
                    ("mounted", ent.entity_id, 0),
                    raw_mount_oid,
                    ("ground", m_pos[0], m_pos[1]),
                    drop_mount_oid,
                    kept_ids,
                    src_contained_ids=ent.mounted_contained_ids,
                )
            else:
                set_contained_metadata_ids(("mounted", ent.entity_id, 0), raw_mount_oid, (), ())
        for ov_idx, (ov_oid, ov_eta, ov_sids, ov_setas) in enumerate(mount_ov):
            ov_meta = mount_ov_metas[ov_idx] if ov_idx < len(mount_ov_metas) else 0
            _drop_one(
                ov_oid,
                ov_eta,
                contained_ids=ov_sids,
                contained_etas_ms=ov_setas,
                metadata_id=ov_meta,
            )
        ent.mounted_object_id = 0
        ent.mounted_contained_ids = ()
        ent.mounted_contained_etas_ms = ()
        ent.mounted_contained_sub_ids = ()
        ent.mounted_contained_sub_etas_ms = ()
        ent.mounted_decay_eta_ms = 0
        ent.mounted_decay_time_stretch = 1.0
        ent.mounted_metadata_id = 0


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
    remove_entity_fn: Callable[[int], None] | None = None,
    property_manager: PropertyManager | None = None,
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
        property_manager=property_manager,
        entities=entities,
    )

    grave_filter = _make_death_tile_filter(
        ent,
        grid=grid,
        world_objects=world_bundle.objects,
        property_manager=property_manager,
        now_ms=now_ms,
        entities=entities,
    )
    grave_spot = _find_drop_tile(
        grid,
        world_bundle.objects,
        ent.x,
        ent.y,
        max_radius=DROP_SEARCH_MAX_RADIUS,
        ensure_chunk_fn=ensure_chunk_fn,
        tile_filter=grave_filter,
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
            epitaph = f"{epitaph_name} (age {int(ent.age)}, {death_reason})"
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
        is_bleeding = (
            death_reason == "bleeding"
            or ent.bleed_lethal_at_ms > 0
            or ent.bleeding_until_ms > now_ms
        )
        is_dying = death_reason == "starvation" or (ent.starving_since_ms > 0 and final_food <= 0)
        death_stats = PlayerStatsUpdate(
            age=ent.age,
            food=final_food,
            max_food=ent.max_food,
            temperature=ent.temperature,
            yum_bonus=ent.yum_bonus,
            last_ate_id=ent.last_ate_id,
            craving_id=ent.craving_id,
            home_x=ent.home_x,
            home_y=ent.home_y,
            has_home=ent.has_home,
            bleeding=is_bleeding,
            dying=is_dying,
            fever=ent.fever_until_ms > now_ms,
        )
        per_session.setdefault(sid, []).append(msgspec.msgpack.encode(death_stats))
        summary = DeathSummary(
            age_years=int(ent.age),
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
    ent.aoi_chunks.clear()
    if remove_entity_fn is not None:
        remove_entity_fn(ent.entity_id)
        return sid if sid > 0 else None
    if sid > 0:
        remove_session_fn(sid)
        return sid
    entities.remove_entity(ent.entity_id)
    return None
