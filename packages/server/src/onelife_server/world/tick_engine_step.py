"""Deterministic per-tick simulation step implementation for TickEngine."""

from __future__ import annotations

import random
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ChatEvent, TileDelta

from onelife_server.core.step_kernel import AuditEventDelta, evaluate_tick_commands
from onelife_server.persistence.sqlite_writer import AppendEvent, WriterHealth
from onelife_server.world.biome_gen import get_biome
from onelife_server.world.broadcaster import (
    MAX_FRESH_CHUNK_GENS_PER_TICK,
    TickBroadcast,
    build_tick_broadcast,
)
from onelife_server.world.chunk_grid import ChunkCoord
from onelife_server.world.decay_ops import process_due_decays, process_player_item_decays
from onelife_server.world.delta_applier import apply_step_deltas, build_step_snapshots
from onelife_server.world.delta_applier_snapshots import filter_unloaded_chunk_commands
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.lifecycle_ops import settle_player_death, step_all_physiology
from onelife_server.world.social_ops import dispatch_chat_social_admin
from onelife_server.world.soul_ops import check_soul_awakening, encode_life_history
from onelife_server.world.tick_engine_chunks import CHUNK_UNLOAD_CHECK_INTERVAL_TICKS
from onelife_server.world.tick_engine_events import (
    check_monuments_and_hazards,
    emit_throttled_system_hint,
    filter_tick_commands,
)
from onelife_server.world.tick_engine_sessions import (
    expire_grace_disconnected,
    process_kicked_players,
)
from onelife_server.world.tutorial_ops import (
    clamp_tutorial_player_bounds,
    step_tutorial_progress,
)

if TYPE_CHECKING:
    from onelife_server.world.tick_engine import TickEngine

MAX_TICK_DT_SEC: float = 120.0
PROPERTY_PRUNE_INTERVAL_TICKS: int = 1200


def step_once_impl(engine: TickEngine) -> TickBroadcast:
    """Advance simulation by one deterministic tick and emit immutable snapshots/events."""
    if engine._persistence.health == WriterHealth.FAILED:  # pyright: ignore[reportPrivateUsage]
        raise RuntimeError("PersistenceWorker is FAILED") from engine._persistence.fatal_error  # pyright: ignore[reportPrivateUsage]

    engine._tick_count += 1  # pyright: ignore[reportPrivateUsage]
    engine._fresh_chunks_generated_this_tick = 0  # pyright: ignore[reportPrivateUsage]
    raw_now_ms = int(engine._clock_fn() * 1000.0)  # pyright: ignore[reportPrivateUsage]
    last_ms = engine._last_tick_ms  # pyright: ignore[reportPrivateUsage]
    now_ms = max(last_ms, raw_now_ms) if last_ms is not None else raw_now_ms
    dt_sec = (
        0.05 if last_ms is None else min(MAX_TICK_DT_SEC, max(0.0, (now_ms - last_ms) / 1000.0))
    )
    engine._last_tick_ms = now_ms  # pyright: ignore[reportPrivateUsage]
    tick_rng = random.Random(  # noqa: S311
        engine._rng_seed ^ (engine._tick_count * 0x9E3779B9) ^ (now_ms & 0xFFFFFFFF)  # pyright: ignore[reportPrivateUsage]
    )

    def _ensure_chunk(cc: ChunkCoord) -> None:
        engine._ensure_chunk_loaded(cc, now_ms)  # pyright: ignore[reportPrivateUsage]

    raw_commands = tuple(engine._pending_commands)  # pyright: ignore[reportPrivateUsage]
    engine._pending_commands.clear()  # pyright: ignore[reportPrivateUsage]
    commands, heal_action_dirty = filter_tick_commands(
        engine,
        raw_commands,
        now_ms,
        epoch_seconds=engine._epoch_seconds,  # pyright: ignore[reportPrivateUsage]
    )

    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]] = engine._pending_tile_changes  # pyright: ignore[reportPrivateUsage]
    engine._pending_tile_changes = {}  # pyright: ignore[reportPrivateUsage]
    extra_events: list[AuditEventDelta] = []
    process_due_decays(
        timing_wheel=engine.timing_wheel,
        grid=engine.grid,
        transition_index=engine._transition_index,  # pyright: ignore[reportPrivateUsage]
        world_bundle=engine._world_bundle,  # pyright: ignore[reportPrivateUsage]
        epoch_seconds=engine._epoch_seconds,  # pyright: ignore[reportPrivateUsage]
        now_ms=now_ms,
        rng=tick_rng,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
        decay_events=extra_events,
        entities=engine.entities,
        world_seed=engine._rng_seed,  # pyright: ignore[reportPrivateUsage]
        ensure_chunk_fn=_ensure_chunk,
        animal_motion=engine._animal_motion,  # pyright: ignore[reportPrivateUsage]
        property_manager=engine.property_manager,
        is_tutorial=engine.is_tutorial,
    )
    engine._animal_motion.step_all(  # pyright: ignore[reportPrivateUsage]
        now_ms=now_ms,
        grid=engine.grid,
        timing_wheel=engine.timing_wheel,
        transition_index=engine._transition_index,  # pyright: ignore[reportPrivateUsage]
        world_bundle=engine._world_bundle,  # pyright: ignore[reportPrivateUsage]
        epoch_seconds=engine._epoch_seconds,  # pyright: ignore[reportPrivateUsage]
        changed_tiles_by_chunk=changed_tiles_by_chunk,
        decay_events=extra_events,
        property_manager=engine.property_manager,
    )
    held_decay_dirty = process_player_item_decays(
        entities=engine.entities,
        grid=engine.grid,
        timing_wheel=engine.timing_wheel,
        transition_index=engine._transition_index,  # pyright: ignore[reportPrivateUsage]
        world_bundle=engine._world_bundle,  # pyright: ignore[reportPrivateUsage]
        epoch_seconds=engine._epoch_seconds,  # pyright: ignore[reportPrivateUsage]
        now_ms=now_ms,
        rng=tick_rng,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
        decay_events=extra_events,
        ensure_chunk_fn=_ensure_chunk,
        property_manager=engine.property_manager,
        is_tutorial=engine.is_tutorial,
    )

    def _ensure_chunk_budgeted(cc: ChunkCoord) -> None:
        engine._ensure_chunk_loaded(cc, now_ms, respect_fresh_budget=True)  # pyright: ignore[reportPrivateUsage]

    players_snap, tiles_snap = build_step_snapshots(
        engine.entities,
        engine.grid,
        commands,
        social_speed_bonuses=engine.social.compute_speed_bonuses(engine.entities),
        ensure_chunk_fn=_ensure_chunk_budgeted,
    )
    safe_commands, unloaded_rejected_eids = filter_unloaded_chunk_commands(
        engine.entities, engine.grid, commands
    )
    property_guard = engine.property_manager.build_step_guard(
        entities=engine.entities,
        grid=engine.grid,
        world_objects=engine._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
        now_ms=now_ms,
    )
    deltas = evaluate_tick_commands(
        commands=safe_commands,
        players=players_snap,
        tiles=tiles_snap,
        world_objects=engine._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
        now_ms=now_ms,
        transition_index=engine._transition_index,  # pyright: ignore[reportPrivateUsage]
        world_bundle=engine._world_bundle,  # pyright: ignore[reportPrivateUsage]
        rng=tick_rng,
        epoch_seconds=engine._epoch_seconds,  # pyright: ignore[reportPrivateUsage]
        property_guard=property_guard,
        tile_biome_fn=lambda bx, by: (
            cached
            if (cached := engine.grid.get_cached_biome(bx, by)) is not None
            else (
                0
                if engine.is_tutorial
                else get_biome(bx, by, engine._rng_seed, engine._world_bundle)  # pyright: ignore[reportPrivateUsage]
            )
        ),
    )

    dirty_entity_ids: set[int] = set(engine._pending_dirty_eids)  # pyright: ignore[reportPrivateUsage]
    engine._pending_dirty_eids.clear()  # pyright: ignore[reportPrivateUsage]
    for mv in deltas.moves:
        dirty_entity_ids.add(mv.entity_id)
    for hc in deltas.held_changes:
        dirty_entity_ids.add(hc.entity_id)
    for cc in deltas.clothing_changes:
        dirty_entity_ids.add(cc.entity_id)
    for mc in deltas.mount_changes:
        dirty_entity_ids.add(mc.entity_id)
    for crc in deltas.carry_changes:
        dirty_entity_ids.add(crc.carrier_entity_id)
        dirty_entity_ids.add(crc.baby_entity_id)
    for ci in deltas.combat_injuries:
        dirty_entity_ids.add(ci.victim_entity_id)
    entity_dirty = engine._pending_entity_dirty or heal_action_dirty or held_decay_dirty  # pyright: ignore[reportPrivateUsage]
    engine._pending_entity_dirty = False  # pyright: ignore[reportPrivateUsage]

    apply_step_deltas(
        deltas=deltas,
        entities=engine.entities,
        grid=engine.grid,
        timing_wheel=engine.timing_wheel,
        transition_index=engine._transition_index,  # pyright: ignore[reportPrivateUsage]
        world_bundle=engine._world_bundle,  # pyright: ignore[reportPrivateUsage]
        rng_seed=engine._rng_seed,  # pyright: ignore[reportPrivateUsage]
        epoch_seconds=engine._epoch_seconds,  # pyright: ignore[reportPrivateUsage]
        now_ms=now_ms,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
        ensure_chunk_fn=_ensure_chunk,
        tick_rng=tick_rng,
        animal_motion=engine._animal_motion,  # pyright: ignore[reportPrivateUsage]
        property_manager=engine.property_manager,
        audit_events_out=extra_events,
    )

    per_session: dict[int, list[bytes]] = engine._pending_social_packets  # pyright: ignore[reportPrivateUsage]
    engine._pending_social_packets = {}  # pyright: ignore[reportPrivateUsage]
    clamped_eids: set[int] = (
        clamp_tutorial_player_bounds(engine, now_ms=now_ms, per_session=per_session)
        if engine.is_tutorial
        else set()
    )
    if clamped_eids:
        dirty_entity_ids.update(clamped_eids)

    for hint_eid, hint_text in deltas.system_hints:
        hint_ent = engine.entities.get_by_entity_id(hint_eid)
        if hint_ent is not None:
            emit_throttled_system_hint(hint_ent, hint_text, now_ms, per_session)

    if expire_grace_disconnected(
        engine, now_ms, changed_tiles_by_chunk, per_session, _ensure_chunk
    ):
        entity_dirty = True

    apocalypse_trigger_pos = check_monuments_and_hazards(
        engine,
        tile_changes=deltas.tile_changes,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
        now_ms=now_ms,
        per_session=per_session,
        dirty_entity_ids=dirty_entity_ids,
    )

    social_append_events: list[AppendEvent] = []
    pending_sa = engine._pending_social_cmds  # pyright: ignore[reportPrivateUsage]
    engine._pending_social_cmds = []  # pyright: ignore[reportPrivateUsage]
    kicked_offline_eids: list[int] = []
    suicide_eids: list[int] = []
    sa_dirty, kicked_sids = dispatch_chat_social_admin(
        pending_sa,
        entities=engine.entities,
        grid=engine.grid,
        timing_wheel=engine.timing_wheel,
        world_bundle=engine._world_bundle,  # pyright: ignore[reportPrivateUsage]
        world_seed=engine._rng_seed,  # pyright: ignore[reportPrivateUsage]
        schedule_tile_fn=lambda x, y, oid, ts: engine.schedule_tile_with_decay(
            x, y, oid, now_ms=ts
        ),
        account_store=engine.account_store,
        social=engine.social,
        now_ms=now_ms,
        per_session=per_session,
        append_events=social_append_events,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
        advanced=engine._advanced,  # pyright: ignore[reportPrivateUsage]
        ensure_chunk_fn=_ensure_chunk,
        kicked_eids_out=kicked_offline_eids,
        suicide_eids_out=suicide_eids,
        property_manager=engine.property_manager,
        transition_index=engine._transition_index,  # pyright: ignore[reportPrivateUsage]
        epoch_seconds=engine._epoch_seconds,  # pyright: ignore[reportPrivateUsage]
    )
    if process_kicked_players(
        engine,
        now_ms,
        kicked_sids,
        kicked_offline_eids,
        changed_tiles_by_chunk,
        per_session,
        _ensure_chunk,
    ):
        entity_dirty = True
    if engine._pending_social_packets:  # pyright: ignore[reportPrivateUsage]
        for psid, pkts in engine._pending_social_packets.items():  # pyright: ignore[reportPrivateUsage]
            per_session.setdefault(psid, []).extend(pkts)
        engine._pending_social_packets.clear()  # pyright: ignore[reportPrivateUsage]

    social_mods = engine.social.step_tick(
        engine.entities, now_ms, per_session, social_append_events
    )

    def _on_death(dead: PlayerEntity, cause: str, ts_ms: int) -> None:
        social_append_events.append(
            AppendEvent("life_history", ts_ms, encode_life_history(dead, cause, ts_ms))
        )
        engine.property_manager.handle_owner_death(
            dead, engine.entities, now_ms=ts_ms, per_session=per_session
        )
        engine._lineage.clear_entity(dead.entity_id)  # pyright: ignore[reportPrivateUsage]
        engine.social.clear_entity(dead.entity_id, engine.entities, per_session)
        if engine._advanced.clear_entity(dead.entity_id, engine.entities):  # pyright: ignore[reportPrivateUsage]
            engine._pending_entity_dirty = True  # pyright: ignore[reportPrivateUsage]

    def _settle_death(target_ent: PlayerEntity, reason: str) -> int | None:
        if engine.is_tutorial:
            return None
        return settle_player_death(
            target_ent,
            death_reason=reason,
            entities=engine.entities,
            grid=engine.grid,
            timing_wheel=engine.timing_wheel,
            transition_index=engine._transition_index,  # pyright: ignore[reportPrivateUsage]
            world_bundle=engine._world_bundle,  # pyright: ignore[reportPrivateUsage]
            epoch_seconds=engine._epoch_seconds,  # pyright: ignore[reportPrivateUsage]
            grave_object_id=engine._lineage.grave_object_id,  # pyright: ignore[reportPrivateUsage]
            now_ms=now_ms,
            schedule_tile_fn=lambda x, y, oid, ts: engine.schedule_tile_with_decay(
                x, y, oid, now_ms=ts
            ),
            remove_session_fn=engine.remove_player_session,
            remove_entity_fn=engine.remove_player_entity,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            phys_events=extra_events,
            per_session=per_session,
            bond_count_fn=engine.social.bond_count,
            on_death_fn=_on_death,
            ensure_chunk_fn=_ensure_chunk,
            write_grave_metadata_fn=lambda gx, gy, text: engine._advanced.write_metadata(  # pyright: ignore[reportPrivateUsage]
                engine.grid,
                gx,
                gy,
                text,
                world_objects=engine._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
            ),
            property_manager=engine.property_manager,
        )

    apocalypse_disconnect_sids: list[int] = []
    if apocalypse_trigger_pos is not None and not engine.is_tutorial:
        ax, ay, a_oid = apocalypse_trigger_pos
        extra_events.append(AuditEventDelta("apocalypse_triggered", now_ms, 0, ax, ay, a_oid))
        for victim in list(engine.entities.all_entities()):
            if (dead_sid := _settle_death(victim, "apocalypse")) is not None:
                apocalypse_disconnect_sids.append(dead_sid)
            entity_dirty = True

    suicide_disconnect_sids: list[int] = []
    if not engine.is_tutorial:
        for s_eid in suicide_eids:
            s_ent = engine.entities.get_by_entity_id(s_eid)
            if s_ent is None:
                continue
            if (dead_sid := _settle_death(s_ent, "suicide")) is not None:
                suicide_disconnect_sids.append(dead_sid)
            entity_dirty = True
    elif suicide_eids:
        for s_eid in suicide_eids:
            s_ent = engine.entities.get_by_entity_id(s_eid)
            if s_ent is not None and s_ent.session_id > 0:
                per_session.setdefault(s_ent.session_id, []).append(
                    msgspec.msgpack.encode(
                        ChatEvent(
                            0,
                            "SYSTEM",
                            "教程模式下无法使用 /die，如需退出请点击顶部退出教程按钮",
                            is_system=True,
                        )
                    )
                )

    phys_dirty, disconnect_sids = step_all_physiology(
        entities=engine.entities,
        grid=engine.grid,
        timing_wheel=engine.timing_wheel,
        transition_index=engine._transition_index,  # pyright: ignore[reportPrivateUsage]
        world_bundle=engine._world_bundle,  # pyright: ignore[reportPrivateUsage]
        world_seed=engine._rng_seed,  # pyright: ignore[reportPrivateUsage]
        epoch_seconds=engine._epoch_seconds,  # pyright: ignore[reportPrivateUsage]
        grave_object_id=engine._lineage.grave_object_id,  # pyright: ignore[reportPrivateUsage]
        now_ms=now_ms,
        dt_sec=dt_sec,
        seconds_per_year=engine._seconds_per_year,  # pyright: ignore[reportPrivateUsage]
        base_hunger_interval_sec=engine._base_hunger_interval_sec,  # pyright: ignore[reportPrivateUsage]
        schedule_tile_fn=lambda x, y, oid, ts: engine.schedule_tile_with_decay(
            x, y, oid, now_ms=ts
        ),
        remove_session_fn=engine.remove_player_session,
        remove_entity_fn=engine.remove_player_entity,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
        phys_events=extra_events,
        per_session=per_session,
        social_mods=social_mods,
        bond_count_fn=engine.social.bond_count,
        on_death_fn=_on_death,
        edible_canonical_ids=engine._edible_canonical_ids,  # pyright: ignore[reportPrivateUsage]
        ensure_chunk_fn=_ensure_chunk,
        write_grave_metadata_fn=lambda gx, gy, text: engine._advanced.write_metadata(  # pyright: ignore[reportPrivateUsage]
            engine.grid,
            gx,
            gy,
            text,
            world_objects=engine._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
        ),
        property_manager=engine.property_manager,
        is_tutorial=engine.is_tutorial,
    )
    awaken_dirty = check_soul_awakening(engine.entities, per_session, social=engine.social)
    speed_dirty_eids = engine._sync_entity_effective_speeds(  # pyright: ignore[reportPrivateUsage]
        engine.social.compute_speed_bonuses(engine.entities)
    )
    dirty_entity_ids.update(speed_dirty_eids)
    if sa_dirty or phys_dirty or awaken_dirty:
        entity_dirty = True
    replaced_sids = tuple(engine._pending_replaced_sids)  # pyright: ignore[reportPrivateUsage]
    engine._pending_replaced_sids.clear()  # pyright: ignore[reportPrivateUsage]
    all_disconnects = (
        *apocalypse_disconnect_sids,
        *suicide_disconnect_sids,
        *disconnect_sids,
        *(s for s in kicked_sids if s > 0),
        *replaced_sids,
    )

    removed_ids = tuple(engine._pending_removed_eids)  # pyright: ignore[reportPrivateUsage]
    engine._pending_removed_eids.clear()  # pyright: ignore[reportPrivateUsage]

    if engine._tick_count % CHUNK_UNLOAD_CHECK_INTERVAL_TICKS == 0:  # pyright: ignore[reportPrivateUsage]
        engine._evict_cold_chunks(now_ms)  # pyright: ignore[reportPrivateUsage]
    if engine._tick_count % PROPERTY_PRUNE_INTERVAL_TICKS == 0:  # pyright: ignore[reportPrivateUsage]
        engine.property_manager.prune_expired(now_ms)
    engine._flush_dirty_chunks()  # pyright: ignore[reportPrivateUsage]
    for cev in social_append_events:
        if not engine._persistence.enqueue_critical_event(cev):  # pyright: ignore[reportPrivateUsage]
            engine._log.error("critical_append_enqueue_failed", event_type=cev.event_type)  # pyright: ignore[reportPrivateUsage]
    for ev in (*extra_events, *deltas.audit_events):
        aev = AppendEvent(
            event_type=ev.event_type, ts_ms=ev.ts_ms, payload=msgspec.msgpack.encode(ev)
        )
        if not engine._persistence.try_enqueue_event(aev, respect_high_watermark=False):  # pyright: ignore[reportPrivateUsage]
            engine._log.error("append_queue_hard_cap_reached", event_type=aev.event_type)  # pyright: ignore[reportPrivateUsage]

    broadcast = build_tick_broadcast(
        tick_number=engine._tick_count,  # pyright: ignore[reportPrivateUsage]
        grid=engine.grid,
        entities=engine.entities,
        entity_dirty=entity_dirty,
        removed_ids=removed_ids,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
        per_session=per_session,
        disconnect_session_ids=all_disconnects,
        replaced_session_ids=replaced_sids,
        now_ms=now_ms,
        ensure_chunk_fn=lambda cc: engine._ensure_chunk_loaded(cc, now_ms),  # pyright: ignore[reportPrivateUsage]
        fresh_gens_budget=max(
            0,
            MAX_FRESH_CHUNK_GENS_PER_TICK - engine._fresh_chunks_generated_this_tick,  # pyright: ignore[reportPrivateUsage]
        ),
        dirty_entity_ids=dirty_entity_ids,
        rejected_move_eids=(
            set(deltas.rejected_move_eids) | unloaded_rejected_eids | clamped_eids
            if (unloaded_rejected_eids or clamped_eids)
            else deltas.rejected_move_eids
        ),
    )

    if engine.is_tutorial:
        step_tutorial_progress(engine, broadcast, changed_tiles_by_chunk)
    return broadcast
