"""Authoritative TickEngine coordinating ChunkGrid, EntityTable, LifecycleOps & Broadcaster."""

from __future__ import annotations

import random
import time
from collections.abc import Callable

import msgspec
from onelife_schema import (
    AdminCommand,
    ChatEvent,
    ChunkDeltaBatch,
    ClientMsg,
    RoleLevel,
    SayChat,
    ServerWorldBundle,
    SocialCommand,
    TileAction,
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
from onelife_server.world.decay_ops import process_due_decays, process_player_item_decays
from onelife_server.world.delta_applier import apply_step_deltas, build_step_snapshots
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lifecycle_ops import drop_player_belongings, step_all_physiology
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
DEFAULT_CHUNK_IDLE_UNLOAD_MS: int = 300_000
CHUNK_UNLOAD_CHECK_INTERVAL_TICKS: int = 200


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
        reconnect_grace_ms: int = 0,
        chunk_idle_unload_ms: int = DEFAULT_CHUNK_IDLE_UNLOAD_MS,
    ) -> None:
        self._world_bundle = world_bundle
        self._persistence = persistence
        self._clock_fn = clock_fn
        self._rng_seed = rng_seed
        self._epoch_seconds = epoch_seconds
        self._seconds_per_year = seconds_per_year
        self._base_hunger_interval_sec = base_hunger_interval_sec
        self._account_store = account_store if account_store is not None else AccountStore()
        self._reconnect_grace_ms = max(0, reconnect_grace_ms)
        self._chunk_idle_unload_ms = max(0, chunk_idle_unload_ms)
        self._log = get_logger("tick_engine")
        self._grid = ChunkGrid()
        self._entities = EntityTable()
        self._transition_index = build_transition_index(world_bundle.transitions)
        self._timing_wheel = DecayTimingWheel()
        self._lineage = LineageManager(
            world_bundle.objects, world_bundle=world_bundle, world_seed=rng_seed
        )
        self._social = SocialManager()
        self._advanced = AdvancedWorldState()
        init_meta, init_curses = persistence.load_advanced_state()
        self._advanced.load_persisted(init_meta, init_curses)
        self._advanced.bind_persistence(
            persist_meta_fn=persistence.enqueue_metadata_text,
            persist_curse_fn=persistence.enqueue_curse_change,
        )
        self._pending_commands: list[SimInputCommand] = []
        self._pending_social_cmds: list[tuple[int, object]] = []
        self._pending_social_packets: dict[int, list[bytes]] = {}
        self._pending_removed_eids: list[int] = []
        self._pending_tile_changes: dict[ChunkCoord, list[TileDelta]] = {}
        self._pending_account_kicks: list[tuple[str, str | None]] = []
        self._pending_entity_dirty: bool = False
        self._tick_count: int = 0
        self._last_tick_ms: int | None = None

        if persisted_chunks:
            init_now_ms = int(self._clock_fn() * 1000.0)
            for coord, raw in persisted_chunks.items():
                self._grid.restore_chunk_snapshot(coord, raw)
                self._grid.touch_chunk(coord, init_now_ms)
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
        existing_tile = self._grid.get_tile(x, y)
        self._grid.set_tile(
            x,
            y,
            TileState(
                object_id=object_id,
                metadata_id=existing_tile.metadata_id,
                decay_eta_ms=eta_ms,
                decay_time_stretch=time_stretch,
                floor_id=existing_tile.floor_id,
            ),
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
        # Reconnect grace period recovery: restore detached entity if same account reconnects
        if self._reconnect_grace_ms > 0:
            detached = self._entities.find_disconnected_by_account(
                soul_id=soul_id, account_email=account_email, identifier=identifier.strip()
            )
            if detached is not None and (
                now_ms - detached.disconnected_at_ms < self._reconnect_grace_ms
            ):
                self._entities.reattach_session(detached.entity_id, session_id)
                aoi = set(ChunkGrid.iter_aoi_coords(detached.x, detached.y))
                for coord in sorted(aoi):
                    self._ensure_chunk_loaded(coord, now_ms)
                detached.aoi_chunks = aoi
                self._pending_entity_dirty = True
                batches = [self._grid.build_chunk_delta_batch(c) for c in sorted(aoi)]
                return detached, batches
        next_eid = self._entities.peek_next_id()
        safe_name = identifier.strip() or f"PLAYER_{next_eid}"
        if (
            "@" in safe_name
            or (soul_id is not None and safe_name.lower() == soul_id.lower())
            or (account_email and safe_name.lower() == account_email.lower())
        ):
            safe_name = f"PLAYER_{next_eid}"
        prior_curse = self._advanced.curse_scores_by_soul.get(soul_id, 0) if soul_id else 0
        birth = self._lineage.assign_birth(
            self._entities.all_entities(),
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
        self._persistence.enqueue_accepted_event(
            AppendEvent(event_type="player_birth", ts_ms=now_ms, payload=birth_payload)
        )
        self._lineage.commit_birth(birth.mother_entity_id, now_ms, is_eve=birth.is_eve)
        ent = self._entities.spawn_player(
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
        ent.home_x = birth.birth_x
        ent.home_y = birth.birth_y
        ent.has_home = True
        if prior_curse > 0:
            ent.curse_score = prior_curse
            ent.cursed = prior_curse >= 3
        edible = sorted(
            oid
            for oid, obj in self._world_bundle.objects.items()
            if obj.food_value > 0 and not obj.is_use_dummy and not obj.is_variable_dummy
        )
        if edible:
            ent.craving_id = edible[(self._rng_seed + next_eid) % len(edible)]
        aoi = set(ChunkGrid.iter_aoi_coords(ent.x, ent.y))
        for coord in sorted(aoi):
            self._ensure_chunk_loaded(coord, now_ms)
        ent.aoi_chunks = aoi
        self._pending_entity_dirty = True
        batches = [self._grid.build_chunk_delta_batch(c) for c in sorted(aoi)]
        return ent, batches

    def _ensure_chunk_loaded(self, coord: ChunkCoord, now_ms: int) -> None:
        if not self._grid.has_chunk(coord):
            raw = self._persistence.load_chunk_on_demand(coord)
            if raw is not None:
                self._grid.restore_chunk_snapshot(coord, raw)
                self._grid.touch_chunk(coord, now_ms)
                cx, cy = coord
                base_x, base_y = cx * 32, cy * 32
                for lx in range(32):
                    for ly in range(32):
                        st = self._grid.get_tile(base_x + lx, base_y + ly)
                        if st.object_id > 0 and st.decay_eta_ms > 0:
                            self._timing_wheel.schedule_tile(
                                base_x + lx,
                                base_y + ly,
                                st.object_id,
                                st.decay_eta_ms,
                                slot_index=-1,
                                time_stretch=st.decay_time_stretch,
                            )
                return
        generate_chunk_if_absent(self._grid, coord, self._world_bundle, self._rng_seed)
        self._grid.touch_chunk(coord, now_ms)

    def _release_carry_links(self, ent: PlayerEntity) -> None:
        if ent.held_player_id > 0:
            if (carried := self._entities.get_by_entity_id(ent.held_player_id)) is not None:
                carried.carried_by_entity_id = 0
            ent.held_player_id = 0
        if ent.carried_by_entity_id > 0:
            if (carrier := self._entities.get_by_entity_id(ent.carried_by_entity_id)) is not None:
                if carrier.held_player_id == ent.entity_id:
                    carrier.held_player_id = 0
            ent.carried_by_entity_id = 0

    def _evict_cold_chunks(self, now_ms: int) -> int:
        if self._chunk_idle_unload_ms <= 0:
            return 0
        active_chunks: set[ChunkCoord] = set()
        for ent in self._entities.all_entities():
            active_chunks.update(ChunkGrid.iter_aoi_coords(ent.x, ent.y))
        evicted = 0
        for coord in self._grid.loaded_chunk_coords():
            if coord in active_chunks:
                continue
            if self._timing_wheel.has_timers_in_chunk(coord):
                continue
            last_ms = self._grid.chunk_last_access_ms(coord)
            if last_ms > 0 and (now_ms - last_ms) >= self._chunk_idle_unload_ms:
                raw = self._grid.unload_chunk(coord)
                if raw is not None:
                    self._persistence.enqueue_chunk_snapshot(coord, raw)
                evicted += 1
        return evicted

    def handle_player_disconnect(self, session_id: int) -> None:
        """Handle unexpected socket disconnect: enter reconnect grace period or drop & remove."""
        ent = self._entities.get_by_session(session_id)
        if ent is None:
            return
        now_ms = int(self._clock_fn() * 1000.0)
        if self._reconnect_grace_ms > 0:
            self._entities.detach_session(session_id, now_ms)
            return
        drop_player_belongings(
            ent,
            grid=self._grid,
            timing_wheel=self._timing_wheel,
            transition_index=self._transition_index,
            epoch_seconds=self._epoch_seconds,
            now_ms=now_ms,
            changed_tiles_by_chunk=self._pending_tile_changes,
        )
        self.remove_player_session(session_id)

    def queue_kick_account(self, email: str, soul_id: str | None = None) -> None:
        """Queue an immediate disconnect/removal for all sessions of a banned/deleted account."""
        self._pending_account_kicks.append((email.strip().lower(), soul_id))

    def remove_player_session(self, session_id: int) -> None:
        ent = self._entities.get_by_session(session_id)
        if ent is not None:
            self._release_carry_links(ent)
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

        raw_commands = tuple(self._pending_commands)
        self._pending_commands.clear()
        commands = tuple(
            c
            for c in raw_commands
            if not (
                isinstance(c.msg, TileAction)
                and (act := self._entities.get_by_entity_id(c.entity_id)) is not None
                and self._advanced.is_exiled_near_leader(act, self._entities)
            )
        )

        changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]] = self._pending_tile_changes
        self._pending_tile_changes = {}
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
            entities=self._entities,
            world_seed=self._rng_seed,
            ensure_chunk_fn=lambda cc: self._ensure_chunk_loaded(cc, now_ms),
        )
        held_decay_dirty = process_player_item_decays(
            entities=self._entities,
            grid=self._grid,
            timing_wheel=self._timing_wheel,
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

        entity_dirty = (
            self._pending_entity_dirty
            or held_decay_dirty
            or bool(
                deltas.moves
                or deltas.held_changes
                or deltas.clothing_changes
                or deltas.mount_changes
                or deltas.carry_changes
                or self._pending_removed_eids
            )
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
            ensure_chunk_fn=lambda cc: self._ensure_chunk_loaded(cc, now_ms),
        )

        per_session: dict[int, list[bytes]] = self._pending_social_packets
        self._pending_social_packets = {}
        # Expire disconnected entities past reconnect grace period (drop belongings safely)
        if self._reconnect_grace_ms > 0:
            for ent in list(self._entities.all_entities()):
                if (
                    ent.session_id == 0
                    and ent.disconnected_at_ms > 0
                    and (now_ms - ent.disconnected_at_ms) >= self._reconnect_grace_ms
                ):
                    drop_player_belongings(
                        ent,
                        grid=self._grid,
                        timing_wheel=self._timing_wheel,
                        transition_index=self._transition_index,
                        epoch_seconds=self._epoch_seconds,
                        now_ms=now_ms,
                        changed_tiles_by_chunk=changed_tiles_by_chunk,
                    )
                    self._release_carry_links(ent)
                    self._lineage.clear_entity(ent.entity_id)
                    self._social.clear_entity(ent.entity_id, self._entities, per_session)
                    self._entities.remove_entity(ent.entity_id)
                    self._pending_removed_eids.append(ent.entity_id)
                    entity_dirty = True

        # Monument / apocalypse trigger broadcasts
        for tc in deltas.tile_changes:
            if (
                tc.new_object_id > 0
                and (m_obj := self._world_bundle.objects.get(tc.new_object_id)) is not None
            ):
                announce = self._advanced.record_monument_or_apocalypse(m_obj)
                if announce:
                    ann_pkt = msgspec.msgpack.encode(
                        ChatEvent(0, "SYSTEM", announce, is_system=True)
                    )
                    for sid in self._entities.session_ids():
                        per_session.setdefault(sid, []).append(ann_pkt)

        # Deadly hazards (wolf/bear/boar/snake bites -> bleeding)
        injured = self._advanced.check_deadly_hazards(
            self._entities, self._grid, self._world_bundle.objects, now_ms
        )
        if injured:
            entity_dirty = True
            for inj in injured:
                if inj.session_id > 0:
                    warn_pkt = msgspec.msgpack.encode(
                        ChatEvent(
                            0,
                            "SYSTEM",
                            "你被危险生物咬伤流血！请在 30 秒内用绷带/针线输入 /heal 止血！",
                            is_system=True,
                        )
                    )
                    per_session.setdefault(inj.session_id, []).append(warn_pkt)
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
        if self._pending_account_kicks:
            kicks = self._pending_account_kicks
            self._pending_account_kicks = []
            for k_email, k_soul in kicks:
                for ent in list(self._entities.all_entities()):
                    email_match = bool(k_email) and ent.account_email.lower() == k_email
                    soul_match = (
                        bool(k_soul)
                        and ent.soul_id is not None
                        and ent.soul_id.lower() == k_soul.lower()
                    )
                    if email_match or soul_match:
                        drop_player_belongings(
                            ent,
                            grid=self._grid,
                            timing_wheel=self._timing_wheel,
                            transition_index=self._transition_index,
                            epoch_seconds=self._epoch_seconds,
                            now_ms=now_ms,
                            changed_tiles_by_chunk=changed_tiles_by_chunk,
                        )
                        if ent.session_id > 0:
                            kicked_sids.append(ent.session_id)
                        else:
                            self._release_carry_links(ent)
                            self._entities.remove_entity(ent.entity_id)
                            self._pending_removed_eids.append(ent.entity_id)
                            entity_dirty = True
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

        if self._tick_count % CHUNK_UNLOAD_CHECK_INTERVAL_TICKS == 0:
            self._evict_cold_chunks(now_ms)
        for coord, raw_snap in self._grid.pop_dirty_snapshots():
            self._persistence.enqueue_chunk_snapshot(coord, raw_snap)
        for cev in social_append_events:
            if not self._persistence.enqueue_critical_event(cev):
                self._log.error("critical_append_enqueue_failed", event_type=cev.event_type)
        for ev in (*extra_events, *deltas.audit_events):
            aev = AppendEvent(
                event_type=ev.event_type, ts_ms=ev.ts_ms, payload=msgspec.msgpack.encode(ev)
            )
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
