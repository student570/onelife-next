"""Player session spawning, disconnect/grace handling, kicks, and graceful shutdown."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ChatEvent, ChunkDeltaBatch, RoleLevel, TileDelta

from onelife_server.core.movement import is_tile_blocked
from onelife_server.persistence.sqlite_writer import AppendEvent, WriterHealth
from onelife_server.world.advanced_ops import GridTileView
from onelife_server.world.chunk_grid import ChunkCoord
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.lifecycle_ops import drop_player_belongings
from onelife_server.world.soul_ops import build_birth_welcome_text
from onelife_server.world.spawn_safety_ops import (
    find_reachable_safe_birth_tile_grid,
    find_safe_eve_spawn,
    find_unblocked_spawn_tile_grid,
    has_hazard_within_radius_grid,
    is_eve_tile_safe,
)

if TYPE_CHECKING:
    from onelife_server.world.tick_engine import TickEngine


def has_hazard_within_radius(engine: TickEngine, cx: int, cy: int, *, radius: int = 2) -> bool:
    objs = engine._world_bundle.objects  # pyright: ignore[reportPrivateUsage]
    return has_hazard_within_radius_grid(engine.grid, objs, cx, cy, radius=radius)


def find_reachable_safe_birth_tile(
    engine: TickEngine, cx: int, cy: int, now_ms: int, *, max_radius: int = 8
) -> tuple[int, int] | None:
    """BFS within connected non-blocking tiles so newborns never teleport through solid walls."""
    return find_reachable_safe_birth_tile_grid(
        engine.grid,
        engine._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
        cx,
        cy,
        ensure_chunk_fn=lambda cc: engine._ensure_chunk_loaded(cc, now_ms),  # pyright: ignore[reportPrivateUsage]
        max_radius=max_radius,
    )


def _is_eve_tile_safe(engine: TickEngine, tx: int, ty: int, now_ms: int, ent: PlayerEntity) -> bool:
    return is_eve_tile_safe(
        engine.grid,
        engine._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
        engine.property_manager,
        tx,
        ty,
        now_ms,
        ent,
        ensure_chunk_fn=lambda cc: engine._ensure_chunk_loaded(cc, now_ms),  # pyright: ignore[reportPrivateUsage]
        load_persisted_fn=lambda cc: engine._load_persisted_chunk_if_present(cc, now_ms),  # pyright: ignore[reportPrivateUsage]
    )


def find_unblocked_spawn_tile(
    engine: TickEngine,
    cx: int,
    cy: int,
    now_ms: int,
    *,
    max_radius: int = 12,
    eve_ent: PlayerEntity | None = None,
) -> tuple[int, int] | None:
    return find_unblocked_spawn_tile_grid(
        engine.grid,
        engine._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
        engine.property_manager,
        cx,
        cy,
        now_ms,
        ensure_chunk_fn=lambda cc: engine._ensure_chunk_loaded(cc, now_ms),  # pyright: ignore[reportPrivateUsage]
        load_persisted_fn=lambda cc: engine._load_persisted_chunk_if_present(cc, now_ms),  # pyright: ignore[reportPrivateUsage]
        max_radius=max_radius,
        eve_ent=eve_ent,
    )


def spawn_player_session_impl(
    engine: TickEngine,
    session_id: int,
    identifier: str,
    *,
    role: RoleLevel = RoleLevel.PLAYER,
    soul_id: str | None = None,
    account_email: str = "",
) -> tuple[PlayerEntity, list[ChunkDeltaBatch]]:
    """Spawn player into WorldState; commit mother cooldown only after persistence accepts."""
    now_ms = int(engine._clock_fn() * 1000.0)  # pyright: ignore[reportPrivateUsage]
    if engine._last_tick_ms is not None and now_ms < engine._last_tick_ms:  # pyright: ignore[reportPrivateUsage]
        now_ms = engine._last_tick_ms  # pyright: ignore[reportPrivateUsage]
    if soul_id or account_email:
        for existing in engine.entities.all_entities():
            if existing.session_id <= 0 or existing.session_id == session_id:
                continue
            same_soul = bool(
                soul_id and existing.soul_id and existing.soul_id.lower() == soul_id.lower()
            )
            same_email = bool(
                account_email
                and existing.account_email
                and existing.account_email.lower() == account_email.lower()
            )
            if same_soul or same_email:
                old_sid = existing.session_id
                engine.entities.reattach_session(existing.entity_id, session_id)
                existing.role = role
                if role != RoleLevel.ADMIN:
                    existing.vog_enabled = False
                engine._pending_replaced_sids.append(old_sid)  # pyright: ignore[reportPrivateUsage]
                ready_aoi = engine._prepare_login_aoi(existing.x, existing.y, now_ms)  # pyright: ignore[reportPrivateUsage]
                existing.aoi_chunks = ready_aoi
                engine._pending_dirty_eids.add(existing.entity_id)  # pyright: ignore[reportPrivateUsage]
                batches = [engine.grid.build_chunk_delta_batch(c) for c in sorted(ready_aoi)]
                return existing, batches
    if engine._reconnect_grace_ms > 0:  # pyright: ignore[reportPrivateUsage]
        detached = engine.entities.find_disconnected_by_account(
            soul_id=soul_id, account_email=account_email, identifier=identifier.strip()
        )
        if detached is not None:
            if now_ms - detached.disconnected_at_ms < engine._reconnect_grace_ms:  # pyright: ignore[reportPrivateUsage]
                engine.entities.reattach_session(detached.entity_id, session_id)
                detached.role = role
                if role != RoleLevel.ADMIN:
                    detached.vog_enabled = False
                ready_aoi = engine._prepare_login_aoi(detached.x, detached.y, now_ms)  # pyright: ignore[reportPrivateUsage]
                detached.aoi_chunks = ready_aoi
                engine._pending_dirty_eids.add(detached.entity_id)  # pyright: ignore[reportPrivateUsage]
                batches = [engine.grid.build_chunk_delta_batch(c) for c in sorted(ready_aoi)]
                return detached, batches
            _expire_detached_entity(
                engine,
                detached,
                now_ms,
                engine._pending_tile_changes,  # pyright: ignore[reportPrivateUsage]
                engine._pending_social_packets,  # pyright: ignore[reportPrivateUsage]
                lambda cc: engine._ensure_chunk_loaded(cc, now_ms),  # pyright: ignore[reportPrivateUsage]
            )
            engine._pending_entity_dirty = True  # pyright: ignore[reportPrivateUsage]

    next_eid = engine.entities.peek_next_id()
    safe_name = identifier.strip() or f"PLAYER_{next_eid}"
    if (
        "@" in safe_name
        or (soul_id is not None and safe_name.lower() == soul_id.lower())
        or (account_email and safe_name.lower() == account_email.lower())
    ):
        safe_name = f"PLAYER_{next_eid}"
    prior_curse = (
        engine._advanced.curse_scores_by_soul.get(soul_id.lower(), 0) if soul_id else 0  # pyright: ignore[reportPrivateUsage]
    )
    birth = engine._lineage.assign_birth(  # pyright: ignore[reportPrivateUsage]
        engine.entities.all_entities(),
        now_ms,
        next_entity_id=next_eid,
        cursed=(prior_curse >= 3),
        curse_score=prior_curse,
    )
    birth_payload = msgspec.msgpack.encode(
        {
            "identifier": safe_name,
            "is_eve": birth.is_eve,
            "mother_name": birth.mother_name,
            "lineage_eve_id": birth.lineage_eve_id,
        }
    )
    engine._persistence.enqueue_accepted_event(  # pyright: ignore[reportPrivateUsage]
        AppendEvent(event_type="player_birth", ts_ms=now_ms, payload=birth_payload)
    )
    engine._lineage.commit_birth(birth.mother_entity_id, now_ms, is_eve=birth.is_eve)  # pyright: ignore[reportPrivateUsage]
    ent = engine.entities.spawn_player(
        session_id,
        safe_name,
        x=birth.birth_x,
        y=birth.birth_y,
        object_id=birth.object_id,
        age=birth.starting_age,
        food=birth.starting_food,
        max_food=birth.starting_max_food,
        is_eve=birth.is_eve,
        mother_entity_id=birth.mother_entity_id,
        mother_name=birth.mother_name,
        lineage_eve_id=birth.lineage_eve_id,
        ancestor_ids=birth.ancestor_ids,
        role=role,
        soul_id=soul_id,
        account_email=account_email,
    )
    mother = (
        engine.entities.get_by_entity_id(birth.mother_entity_id)
        if birth.mother_entity_id is not None
        else None
    )
    if mother is not None and mother.has_home:
        ent.home_x, ent.home_y = mother.home_x, mother.home_y
    else:
        ent.home_x, ent.home_y = birth.birth_x, birth.birth_y
    ent.has_home = True
    if engine._persistence.health == WriterHealth.HEALTHY:  # pyright: ignore[reportPrivateUsage]
        pers = engine._persistence  # pyright: ignore[reportPrivateUsage]
        pers.enqueue_world_meta("next_entity_id", str(engine.entities.peek_next_id()))
        if birth.is_eve:
            pers.enqueue_world_meta("eve_spawn_count", str(engine._lineage.eve_spawn_count))  # pyright: ignore[reportPrivateUsage]
            pers.enqueue_world_meta(
                "cursed_spawn_count",
                str(engine._lineage.cursed_spawn_count),  # pyright: ignore[reportPrivateUsage]
            )
    if prior_curse > 0:
        ent.curse_score = prior_curse
        ent.cursed = prior_curse >= 3
    edible_ids = engine._edible_canonical_ids  # pyright: ignore[reportPrivateUsage]
    if edible_ids:
        ent.craving_id = edible_ids[(engine._rng_seed + next_eid) % len(edible_ids)]  # pyright: ignore[reportPrivateUsage]
    ready_aoi = engine._prepare_login_aoi(ent.x, ent.y, now_ms)  # pyright: ignore[reportPrivateUsage]
    engine.property_manager.clear_account_grace_expiry(
        ent,
        now_ms=now_ms,
        grid=engine.grid,
        world_objects=engine._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
    )
    ent.hazard_immune_until_ms = now_ms + 4_000
    tile_view = GridTileView(engine.grid)
    world_objects = engine._world_bundle.objects  # pyright: ignore[reportPrivateUsage]
    tile_blocked = is_tile_blocked(ent.x, ent.y, tile_view, world_objects)
    need_relocate = (
        not _is_eve_tile_safe(engine, ent.x, ent.y, now_ms, ent)
        if birth.is_eve
        else (tile_blocked or has_hazard_within_radius(engine, ent.x, ent.y, radius=2))
    )
    if need_relocate:
        if birth.is_eve:
            clear_spot = find_safe_eve_spawn(
                engine.grid,
                world_objects,
                engine.property_manager,
                ent.x,
                ent.y,
                now_ms,
                ent,
                ensure_chunk_fn=lambda cc: engine._ensure_chunk_loaded(cc, now_ms),  # pyright: ignore[reportPrivateUsage]
                load_persisted_fn=lambda cc: engine._load_persisted_chunk_if_present(cc, now_ms),  # pyright: ignore[reportPrivateUsage]
            )
        else:
            clear_spot = find_reachable_safe_birth_tile(engine, ent.x, ent.y, now_ms, max_radius=8)
            if clear_spot is None and tile_blocked:
                clear_spot = find_unblocked_spawn_tile(engine, ent.x, ent.y, now_ms, max_radius=8)
        if clear_spot is not None:
            ent.x, ent.y = clear_spot
            if birth.is_eve:
                ent.home_x, ent.home_y = clear_spot
            ready_aoi = engine._prepare_login_aoi(ent.x, ent.y, now_ms)  # pyright: ignore[reportPrivateUsage]
    ent.aoi_chunks = ready_aoi
    engine._pending_dirty_eids.add(ent.entity_id)  # pyright: ignore[reportPrivateUsage]
    if not engine.is_tutorial and ent.session_id > 0:
        welcome_pkt = msgspec.msgpack.encode(
            ChatEvent(0, "SYSTEM", build_birth_welcome_text(ent), is_system=True)
        )
        engine._pending_social_packets.setdefault(ent.session_id, []).append(welcome_pkt)  # pyright: ignore[reportPrivateUsage]
    batches = [engine.grid.build_chunk_delta_batch(c) for c in sorted(ready_aoi)]
    return ent, batches


def _drop_belongings(
    engine: TickEngine,
    ent: PlayerEntity,
    now_ms: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    ensure_chunk_fn: Callable[[ChunkCoord], None],
) -> None:
    drop_player_belongings(
        ent,
        grid=engine.grid,
        timing_wheel=engine.timing_wheel,
        transition_index=engine._transition_index,  # pyright: ignore[reportPrivateUsage]
        epoch_seconds=engine._epoch_seconds,  # pyright: ignore[reportPrivateUsage]
        now_ms=now_ms,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
        ensure_chunk_fn=ensure_chunk_fn,
        world_objects=engine._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
        property_manager=engine.property_manager,
        entities=engine.entities,
    )


def handle_player_disconnect_impl(
    engine: TickEngine, session_id: int, *, force_drop: bool = False
) -> None:
    """Handle socket disconnect: enter reconnect grace period or drop & remove."""
    ent = engine.entities.get_by_session(session_id)
    if ent is None:
        return
    now_ms = int(engine._clock_fn() * 1000.0)  # pyright: ignore[reportPrivateUsage]
    if engine._last_tick_ms is not None and now_ms < engine._last_tick_ms:  # pyright: ignore[reportPrivateUsage]
        now_ms = engine._last_tick_ms  # pyright: ignore[reportPrivateUsage]
    if engine._reconnect_grace_ms > 0 and not force_drop:  # pyright: ignore[reportPrivateUsage]
        engine._release_carry_links(ent)  # pyright: ignore[reportPrivateUsage]
        engine.entities.detach_session(session_id, now_ms)
        engine._pending_dirty_eids.add(ent.entity_id)  # pyright: ignore[reportPrivateUsage]
        return
    _drop_belongings(
        engine,
        ent,
        now_ms,
        engine._pending_tile_changes,  # pyright: ignore[reportPrivateUsage]
        lambda cc: engine._ensure_chunk_loaded(cc, now_ms),  # pyright: ignore[reportPrivateUsage]
    )
    engine.property_manager.handle_owner_death(
        ent,
        engine.entities,
        now_ms=now_ms,
        per_session=engine._pending_social_packets,  # pyright: ignore[reportPrivateUsage]
    )
    engine.remove_player_session(session_id)


def shutdown_drop_all_players_impl(engine: TickEngine) -> int:
    """Safely drop belongings of all online and grace-detached players before server stop."""
    now_ms = int(engine._clock_fn() * 1000.0)  # pyright: ignore[reportPrivateUsage]
    if engine._last_tick_ms is not None and now_ms < engine._last_tick_ms:  # pyright: ignore[reportPrivateUsage]
        now_ms = engine._last_tick_ms  # pyright: ignore[reportPrivateUsage]
    dropped_count = 0
    for ent in list(engine.entities.all_entities()):
        _drop_belongings(
            engine,
            ent,
            now_ms,
            engine._pending_tile_changes,  # pyright: ignore[reportPrivateUsage]
            lambda cc: engine._ensure_chunk_loaded(cc, now_ms),  # pyright: ignore[reportPrivateUsage]
        )
        engine._release_carry_links(ent)  # pyright: ignore[reportPrivateUsage]
        engine._lineage.clear_entity(ent.entity_id)  # pyright: ignore[reportPrivateUsage]
        engine.social.clear_entity(ent.entity_id, engine.entities, engine._pending_social_packets)  # pyright: ignore[reportPrivateUsage]
        engine._advanced.clear_entity(ent.entity_id, engine.entities)  # pyright: ignore[reportPrivateUsage]
        engine.entities.remove_entity(ent.entity_id)
        dropped_count += 1
    engine._flush_dirty_chunks()  # pyright: ignore[reportPrivateUsage]
    if engine._persistence.health == WriterHealth.HEALTHY:  # pyright: ignore[reportPrivateUsage]
        pers = engine._persistence  # pyright: ignore[reportPrivateUsage]
        pers.enqueue_world_meta("next_entity_id", str(engine.entities.peek_next_id()))
        pers.enqueue_world_meta("eve_spawn_count", str(engine._lineage.eve_spawn_count))  # pyright: ignore[reportPrivateUsage]
        pers.enqueue_world_meta(
            "cursed_spawn_count",
            str(engine._lineage.cursed_spawn_count),  # pyright: ignore[reportPrivateUsage]
        )
        for mk, mv in engine._advanced.export_world_meta().items():  # pyright: ignore[reportPrivateUsage]
            pers.enqueue_world_meta(mk, mv)
    return dropped_count


def _expire_detached_entity(
    engine: TickEngine,
    ent: PlayerEntity,
    now_ms: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    per_session: dict[int, list[bytes]],
    ensure_chunk_fn: Callable[[ChunkCoord], None],
) -> None:
    """Drop belongings, release carry/social/lineage state, and remove a detached entity."""
    _drop_belongings(engine, ent, now_ms, changed_tiles_by_chunk, ensure_chunk_fn)
    engine._release_carry_links(ent)  # pyright: ignore[reportPrivateUsage]
    ent.aoi_chunks.clear()
    engine.property_manager.handle_owner_death(
        ent, engine.entities, now_ms=now_ms, per_session=per_session, is_disconnect_timeout=True
    )
    engine._lineage.clear_entity(ent.entity_id)  # pyright: ignore[reportPrivateUsage]
    engine.social.clear_entity(ent.entity_id, engine.entities, per_session)
    if engine._advanced.clear_entity(ent.entity_id, engine.entities):  # pyright: ignore[reportPrivateUsage]
        engine._pending_entity_dirty = True  # pyright: ignore[reportPrivateUsage]
    engine.entities.remove_entity(ent.entity_id)
    engine._pending_removed_eids.append(ent.entity_id)  # pyright: ignore[reportPrivateUsage]


def expire_grace_disconnected(
    engine: TickEngine,
    now_ms: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    per_session: dict[int, list[bytes]],
    ensure_chunk_fn: Callable[[ChunkCoord], None],
) -> bool:
    """Drop belongings & remove entities whose reconnect grace period has expired."""
    if engine._reconnect_grace_ms <= 0:  # pyright: ignore[reportPrivateUsage]
        return False
    dirty = False
    for ent in list(engine.entities.all_entities()):
        if (
            ent.session_id == 0
            and ent.disconnected_at_ms > 0
            and (now_ms - ent.disconnected_at_ms) >= engine._reconnect_grace_ms  # pyright: ignore[reportPrivateUsage]
        ):
            _expire_detached_entity(
                engine,
                ent,
                now_ms,
                changed_tiles_by_chunk,
                per_session,
                ensure_chunk_fn,
            )
            dirty = True
    return dirty


def process_kicked_players(
    engine: TickEngine,
    now_ms: int,
    kicked_sids: list[int],
    kicked_offline_eids: list[int],
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    per_session: dict[int, list[bytes]],
    ensure_chunk_fn: Callable[[ChunkCoord], None],
) -> bool:
    """Process account kicks, offline kicks, and session kicks safely dropping belongings."""
    dirty = False
    dropped_kicked_eids: set[int] = set()
    with engine._pending_kicks_lock:  # pyright: ignore[reportPrivateUsage]
        kicks = engine._pending_account_kicks  # pyright: ignore[reportPrivateUsage]
        if kicks:
            engine._pending_account_kicks = []  # pyright: ignore[reportPrivateUsage]

    def _drop_once(ent: PlayerEntity) -> None:
        if ent.entity_id not in dropped_kicked_eids:
            _drop_belongings(engine, ent, now_ms, changed_tiles_by_chunk, ensure_chunk_fn)
            dropped_kicked_eids.add(ent.entity_id)

    def _remove_offline(ent: PlayerEntity) -> None:
        engine.property_manager.handle_owner_death(
            ent, engine.entities, now_ms=now_ms, per_session=per_session
        )
        engine._release_carry_links(ent)  # pyright: ignore[reportPrivateUsage]
        engine._lineage.clear_entity(ent.entity_id)  # pyright: ignore[reportPrivateUsage]
        engine.social.clear_entity(ent.entity_id, engine.entities, per_session)
        engine._advanced.clear_entity(ent.entity_id, engine.entities)  # pyright: ignore[reportPrivateUsage]
        engine.entities.remove_entity(ent.entity_id)
        engine._pending_removed_eids.append(ent.entity_id)  # pyright: ignore[reportPrivateUsage]

    if kicks:
        for k_email, k_soul in kicks:
            for ent in list(engine.entities.all_entities()):
                email_match = bool(k_email) and ent.account_email.lower() == k_email
                soul_match = (
                    bool(k_soul)
                    and ent.soul_id is not None
                    and ent.soul_id.lower() == k_soul.lower()
                )
                if email_match or soul_match:
                    _drop_once(ent)
                    if ent.session_id > 0:
                        kicked_sids.append(ent.session_id)
                    else:
                        _remove_offline(ent)
                        dirty = True
    for keid in kicked_offline_eids:
        ent = engine.entities.get_by_entity_id(keid)
        if ent is None:
            continue
        _drop_once(ent)
        _remove_offline(ent)
        dirty = True
    for ksid in kicked_sids:
        if ksid <= 0:
            continue
        ent = engine.entities.get_by_session(ksid)
        if ent is not None:
            _drop_once(ent)
            engine.property_manager.handle_owner_death(
                ent, engine.entities, now_ms=now_ms, per_session=per_session
            )
        engine.remove_player_session(ksid)
        dirty = True
    return dirty
