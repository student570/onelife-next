"""Authoritative TickEngine coordinating ChunkGrid, EntityTable, LifecycleOps & Broadcaster."""

from __future__ import annotations

import random
import time
from collections.abc import Callable

import msgspec
from onelife_schema import (
    AdminCommand,
    ChunkDeltaBatch,
    ClientMsg,
    RoleLevel,
    SayChat,
    ServerWorldBundle,
    SocialCommand,
    TileDelta,
)

from onelife_server.auth.account_store import AccountStore, AuthDecision
from onelife_server.core.physiology import BASE_HUNGER_INTERVAL_SEC, SECONDS_PER_YEAR
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    SimInputCommand,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index, lookup_auto_decay
from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker, WriterHealth
from onelife_server.world.advanced_ops import AdvancedWorldState
from onelife_server.world.biome_gen import generate_chunk_if_absent
from onelife_server.world.broadcaster import TickBroadcast, build_tick_broadcast
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops import process_due_decays
from onelife_server.world.delta_applier import apply_step_deltas, build_step_snapshots
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lifecycle_ops import step_all_physiology
from onelife_server.world.lineage import LineageManager
from onelife_server.world.social_ops import SocialManager, dispatch_chat_social_admin
from onelife_server.world.soul_ops import check_soul_awakening, encode_life_history
from onelife_server.world.timing_wheel import (
    DEFAULT_EPOCH_SECONDS,
    DecayTimingWheel,
    compute_decay_duration_ms,
)

DEFAULT_STARTER_ITEMS: tuple[tuple[int, int, int], ...] = (
    (2, 0, 31),  # Wild Gooseberry
    (3, 0, 33),  # Stone
    (4, 0, 34),  # Sharp Stone
)
MAX_TICK_DT_SEC: float = 120.0


class BirthContext(msgspec.Struct, frozen=True):
    """Lineage birth context injected into WelcomeSnapshot."""

    is_eve: bool
    mother_name: str
    birth_x: int
    birth_y: int
    lineage_eve_id: int


class TickEngine:
    """Sole writer to ChunkGrid and EntityTable; exposes step_once() for deterministic tests."""

    def __init__(
        self,
        *,
        world_bundle: ServerWorldBundle,
        persistence: PersistenceWorker,
        persisted_chunks: dict[ChunkCoord, bytes] | None = None,
        clock_fn: Callable[[], float] = time.time,
        rng_seed: int = 0x5F3759DF,
        epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
        seconds_per_year: float = SECONDS_PER_YEAR,
        base_hunger_interval_sec: float = BASE_HUNGER_INTERVAL_SEC,
        account_store: AccountStore | None = None,
    ) -> None:
        self._world_bundle = world_bundle
        self._persistence = persistence
        self._clock_fn = clock_fn
        self._rng_seed = rng_seed
        self._epoch_seconds = epoch_seconds
        self._seconds_per_year = seconds_per_year
        self._base_hunger_interval_sec = base_hunger_interval_sec
        self._account_store = account_store if account_store is not None else AccountStore()
        self._log = get_logger("tick_engine")
        self._grid = ChunkGrid()
        self._entities = EntityTable()
        self._transition_index = build_transition_index(world_bundle.transitions)
        self._timing_wheel = DecayTimingWheel()
        self._lineage = LineageManager(world_bundle.objects)
        self._social = SocialManager()
        self._advanced = AdvancedWorldState()
        self._pending_commands: list[SimInputCommand] = []
        self._pending_social_cmds: list[tuple[int, object]] = []
        self._pending_social_packets: dict[int, list[bytes]] = {}
        self._pending_removed_eids: list[int] = []
        self._pending_entity_dirty: bool = False
        self._tick_count: int = 0
        self._last_tick_ms: int | None = None

        if persisted_chunks:
            for coord, raw in persisted_chunks.items():
                self._grid.restore_chunk_snapshot(coord, raw)
            self._timing_wheel.rebuild_from_grid(self._grid)
        else:
            self._grid.ensure_chunk((0, 0))
            for sx, sy, oid in DEFAULT_STARTER_ITEMS:
                if oid in self._world_bundle.objects:
                    self._grid.set_tile(sx, sy, TileState(object_id=oid))
            for coord, raw in self._grid.pop_dirty_snapshots():
                self._persistence.enqueue_chunk_snapshot(coord, raw)

    @property
    def tick_count(self) -> int:
        return self._tick_count

    @property
    def grid(self) -> ChunkGrid:
        return self._grid

    @property
    def entities(self) -> EntityTable:
        return self._entities

    @property
    def timing_wheel(self) -> DecayTimingWheel:
        return self._timing_wheel

    def get_birth_context(self, ent: PlayerEntity) -> BirthContext:
        return BirthContext(
            is_eve=ent.is_eve,
            mother_name=ent.mother_name,
            birth_x=ent.x,
            birth_y=ent.y,
            lineage_eve_id=ent.lineage_eve_id,
        )

    def schedule_tile_with_decay(
        self,
        x: int,
        y: int,
        object_id: int,
        *,
        time_stretch: float = 1.0,
        now_ms: int | None = None,
    ) -> int:
        """Place an object and schedule its auto-decay timer if applicable; returns eta_ms."""
        base_ms = now_ms if now_ms is not None else int(self._clock_fn() * 1000.0)
        rule = lookup_auto_decay(self._transition_index, object_id)
        eta_ms = 0
        if rule is not None:
            dur_ms = compute_decay_duration_ms(
                rule, epoch_seconds=self._epoch_seconds, time_stretch=time_stretch
            )
            if dur_ms > 0:
                eta_ms = base_ms + dur_ms
        self._grid.set_tile(
            x,
            y,
            TileState(object_id=object_id, decay_eta_ms=eta_ms, decay_time_stretch=time_stretch),
        )
        if eta_ms > 0:
            self._timing_wheel.schedule_tile(
                x, y, object_id, eta_ms, slot_index=-1, time_stretch=time_stretch
            )
        else:
            self._timing_wheel.cancel_tile(x, y, slot_index=-1)
        return eta_ms

    @property
    def social(self) -> SocialManager:
        return self._social

    @property
    def account_store(self) -> AccountStore:
        return self._account_store

    def authenticate_login(self, identifier: str, key: str) -> AuthDecision:
        return self._account_store.authenticate(identifier, key)

    def spawn_player_session(
        self,
        session_id: int,
        identifier: str,
        *,
        role: RoleLevel = RoleLevel.PLAYER,
        soul_id: str | None = None,
        account_email: str = "",
    ) -> tuple[PlayerEntity, list[ChunkDeltaBatch]]:
        """Spawn player into WorldState; commit mother cooldown only after persistence accepts."""
        now_ms = int(self._clock_fn() * 1000.0)
        next_eid = self._entities.peek_next_id()
        safe_name = identifier.strip() or f"PLAYER_{next_eid}"
        if (
            "@" in safe_name
            or (soul_id is not None and safe_name.lower() == soul_id.lower())
            or (account_email and safe_name.lower() == account_email.lower())
        ):
            safe_name = f"PLAYER_{next_eid}"
        birth = self._lineage.assign_birth(
            self._entities.all_entities(), now_ms, next_entity_id=next_eid
        )
        birth_payload = msgspec.msgpack.encode(
            {
                "identifier": safe_name,
                "is_eve": birth.is_eve,
                "mother_name": birth.mother_name,
                "lineage_eve_id": birth.lineage_eve_id,
            }
        )
        self._persistence.enqueue_accepted_event(
            AppendEvent(event_type="player_birth", ts_ms=now_ms, payload=birth_payload)
        )
        self._lineage.commit_birth(birth.mother_entity_id, now_ms)
        ent = self._entities.spawn_player(
            session_id,
            safe_name,
            x=birth.birth_x,
            y=birth.birth_y,
            age=birth.starting_age,
            food=birth.starting_food,
            max_food=birth.starting_max_food,
            is_eve=birth.is_eve,
            mother_entity_id=birth.mother_entity_id,
            mother_name=birth.mother_name,
            lineage_eve_id=birth.lineage_eve_id,
            role=role,
            soul_id=soul_id,
            account_email=account_email,
        )
        ent.home_x = birth.birth_x
        ent.home_y = birth.birth_y
        ent.has_home = True
        edible = sorted(
            oid
            for oid, obj in self._world_bundle.objects.items()
            if obj.food_value > 0 and not obj.is_use_dummy and not obj.is_variable_dummy
        )
        if edible:
            ent.craving_id = edible[(self._rng_seed + next_eid) % len(edible)]
        aoi = set(ChunkGrid.iter_aoi_coords(ent.x, ent.y))
        for coord in sorted(aoi):
            generate_chunk_if_absent(self._grid, coord, self._world_bundle, self._rng_seed)
        ent.aoi_chunks = aoi
        self._pending_entity_dirty = True
        batches = [self._grid.build_chunk_delta_batch(c) for c in sorted(aoi)]
        return ent, batches

    def remove_player_session(self, session_id: int) -> None:
        ent = self._entities.get_by_session(session_id)
        if ent is not None:
            ent.aoi_chunks.clear()
            self._lineage.clear_entity(ent.entity_id)
            self._social.clear_entity(ent.entity_id, self._entities, self._pending_social_packets)
        removed_eid = self._entities.remove_session(session_id)
        if removed_eid is not None:
            self._pending_removed_eids.append(removed_eid)

    def enqueue_command(self, session_id: int, msg: ClientMsg) -> bool:
        ent = self._entities.get_by_session(session_id)
        if ent is None:
            return False
        if isinstance(msg, (SayChat, SocialCommand, AdminCommand)):
            self._pending_social_cmds.append((session_id, msg))
            return True
        self._pending_commands.append(
            SimInputCommand(session_id=session_id, entity_id=ent.entity_id, msg=msg)
        )
        return True

    def step_once(self) -> TickBroadcast:
        """Advance simulation by one deterministic tick and emit immutable snapshots/events."""
        if self._persistence.health == WriterHealth.FAILED:
            raise RuntimeError("PersistenceWorker is FAILED") from self._persistence.fatal_error

        self._tick_count += 1
        now_ms = int(self._clock_fn() * 1000.0)
        dt_sec = (
            0.05
            if self._last_tick_ms is None
            else min(MAX_TICK_DT_SEC, max(0.0, (now_ms - self._last_tick_ms) / 1000.0))
        )
        self._last_tick_ms = now_ms
        tick_rng = random.Random(self._rng_seed ^ self._tick_count)  # noqa: S311

        commands = tuple(self._pending_commands)
        self._pending_commands.clear()

        changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]] = {}
        extra_events: list[AuditEventDelta] = []
        process_due_decays(
            timing_wheel=self._timing_wheel,
            grid=self._grid,
            transition_index=self._transition_index,
            world_bundle=self._world_bundle,
            epoch_seconds=self._epoch_seconds,
            now_ms=now_ms,
            rng=tick_rng,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            decay_events=extra_events,
        )

        players_snap, tiles_snap = build_step_snapshots(
            self._entities,
            self._grid,
            commands,
            social_speed_bonuses=self._social.compute_speed_bonuses(self._entities),
        )

        deltas = evaluate_tick_commands(
            commands=commands,
            players=players_snap,
            tiles=tiles_snap,
            world_objects=self._world_bundle.objects,
            now_ms=now_ms,
            transition_index=self._transition_index,
            world_bundle=self._world_bundle,
            rng=tick_rng,
            epoch_seconds=self._epoch_seconds,
        )

        entity_dirty = self._pending_entity_dirty or bool(
            deltas.moves
            or deltas.held_changes
            or deltas.clothing_changes
            or deltas.mount_changes
            or self._pending_removed_eids
        )
        self._pending_entity_dirty = False

        apply_step_deltas(
            deltas=deltas,
            entities=self._entities,
            grid=self._grid,
            timing_wheel=self._timing_wheel,
            transition_index=self._transition_index,
            world_bundle=self._world_bundle,
            rng_seed=self._rng_seed,
            epoch_seconds=self._epoch_seconds,
            now_ms=now_ms,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
        )

        per_session: dict[int, list[bytes]] = self._pending_social_packets
        self._pending_social_packets = {}
        social_append_events: list[AppendEvent] = []
        pending_sa = self._pending_social_cmds
        self._pending_social_cmds = []
        sa_dirty, kicked_sids = dispatch_chat_social_admin(
            pending_sa,
            entities=self._entities,
            grid=self._grid,
            timing_wheel=self._timing_wheel,
            world_bundle=self._world_bundle,
            world_seed=self._rng_seed,
            schedule_tile_fn=lambda x, y, oid, ts: self.schedule_tile_with_decay(
                x, y, oid, now_ms=ts
            ),
            account_store=self._account_store,
            social=self._social,
            now_ms=now_ms,
            per_session=per_session,
            append_events=social_append_events,
            changed_tiles_by_chunk=changed_tiles_by_chunk,  # type: ignore[arg-type]
            advanced=self._advanced,
        )
        for ksid in kicked_sids:
            self.remove_player_session(ksid)
            entity_dirty = True
        if self._pending_social_packets:
            for psid, pkts in self._pending_social_packets.items():
                per_session.setdefault(psid, []).extend(pkts)
            self._pending_social_packets.clear()

        social_mods = self._social.step_tick(
            self._entities, now_ms, per_session, social_append_events
        )

        def _on_death(dead: PlayerEntity, cause: str, ts_ms: int) -> None:
            social_append_events.append(
                AppendEvent("life_history", ts_ms, encode_life_history(dead, cause, ts_ms))
            )
            self._social.clear_entity(dead.entity_id, self._entities, per_session)

        phys_dirty, disconnect_sids = step_all_physiology(
            entities=self._entities,
            grid=self._grid,
            timing_wheel=self._timing_wheel,
            transition_index=self._transition_index,
            world_bundle=self._world_bundle,
            world_seed=self._rng_seed,
            epoch_seconds=self._epoch_seconds,
            grave_object_id=self._lineage.grave_object_id,
            now_ms=now_ms,
            dt_sec=dt_sec,
            seconds_per_year=self._seconds_per_year,
            base_hunger_interval_sec=self._base_hunger_interval_sec,
            schedule_tile_fn=lambda x, y, oid, ts: self.schedule_tile_with_decay(
                x, y, oid, now_ms=ts
            ),
            remove_session_fn=self.remove_player_session,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            phys_events=extra_events,
            per_session=per_session,
            social_mods=social_mods,
            bond_count_fn=self._social.bond_count,
            on_death_fn=_on_death,
        )
        awaken_dirty = check_soul_awakening(self._entities, per_session)
        if sa_dirty or phys_dirty or awaken_dirty:
            entity_dirty = True
        all_disconnects = (*disconnect_sids, *kicked_sids)

        removed_ids = tuple(self._pending_removed_eids)
        self._pending_removed_eids.clear()

        for coord, raw_snap in self._grid.pop_dirty_snapshots():
            self._persistence.enqueue_chunk_snapshot(coord, raw_snap)
        all_append = [
            *social_append_events,
            *(
                AppendEvent(
                    event_type=ev.event_type, ts_ms=ev.ts_ms, payload=msgspec.msgpack.encode(ev)
                )
                for ev in (*extra_events, *deltas.audit_events)
            ),
        ]
        for aev in all_append:
            if not self._persistence.try_enqueue_event(aev, respect_high_watermark=False):
                self._log.error("append_queue_hard_cap_reached", event_type=aev.event_type)

        return build_tick_broadcast(
            tick_number=self._tick_count,
            grid=self._grid,
            entities=self._entities,
            entity_dirty=entity_dirty,
            removed_ids=removed_ids,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            per_session=per_session,
            disconnect_session_ids=all_disconnects,
        )
