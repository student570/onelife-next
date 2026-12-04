"""Authoritative TickEngine coordinating ChunkGrid, EntityTable, LifecycleOps & Broadcaster."""

from __future__ import annotations

import math
import threading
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
from onelife_server.core.movement import compute_effective_speed_mult
from onelife_server.core.physiology import BASE_HUNGER_INTERVAL_SEC, SECONDS_PER_YEAR
from onelife_server.core.step_kernel import SimInputCommand
from onelife_server.core.transition_engine import build_transition_index, lookup_auto_decay
from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_writer import (
    PersistenceWorker,
    PropertyClaimRow,
    WriterHealth,
)
from onelife_server.world.advanced_ops import AdvancedWorldState
from onelife_server.world.animal_motion import AnimalMotionManager, is_cyclic_natural_decay
from onelife_server.world.biome_gen import generate_chunk_if_absent
from onelife_server.world.broadcaster import MAX_FRESH_CHUNK_GENS_PER_TICK
from onelife_server.world.broadcaster import TickBroadcast as TickBroadcast
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.craving_pool import build_edible_craving_pool
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lifecycle_ops_death import find_unblocked_release_tile
from onelife_server.world.lineage import LineageManager
from onelife_server.world.property_ops import PropertyManager
from onelife_server.world.social_ops import SocialManager
from onelife_server.world.tick_engine_chunks import CHUNK_EVICT_BASE_MAX as CHUNK_EVICT_BASE_MAX
from onelife_server.world.tick_engine_chunks import (
    CHUNK_EVICT_PRESSURE_MAX as CHUNK_EVICT_PRESSURE_MAX,
)
from onelife_server.world.tick_engine_chunks import (
    CHUNK_EVICT_SOFT_WATERMARK as CHUNK_EVICT_SOFT_WATERMARK,
)
from onelife_server.world.tick_engine_chunks import (
    CHUNK_UNLOAD_CHECK_INTERVAL_TICKS as CHUNK_UNLOAD_CHECK_INTERVAL_TICKS,
)
from onelife_server.world.tick_engine_chunks import (
    DEFAULT_CHUNK_IDLE_UNLOAD_MS as DEFAULT_CHUNK_IDLE_UNLOAD_MS,
)
from onelife_server.world.tick_engine_chunks import (
    ensure_chunk_biomes,
    evict_cold_chunks,
    load_persisted_chunk_if_present,
    prepare_login_aoi,
    restore_initial_chunks,
    schedule_tile_with_decay_impl,
    seed_chunk_auto_decays,
)
from onelife_server.world.tick_engine_sessions import (
    find_unblocked_spawn_tile,
    handle_player_disconnect_impl,
    has_hazard_within_radius,
    shutdown_drop_all_players_impl,
    spawn_player_session_impl,
)
from onelife_server.world.tick_engine_step import MAX_TICK_DT_SEC as MAX_TICK_DT_SEC
from onelife_server.world.tick_engine_step import step_once_impl
from onelife_server.world.timing_wheel import DEFAULT_EPOCH_SECONDS, DecayTimingWheel

DEFAULT_STARTER_ITEMS: tuple[tuple[int, int, int], ...] = ((2, 0, 31), (3, 0, 33), (4, 0, 34))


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
        world_meta = persistence.load_world_meta()
        raw_eid = world_meta.get("next_entity_id", "1")
        saved_next_eid = max(1, int(raw_eid)) if raw_eid.lstrip("-").isdigit() else 1
        raw_eve = world_meta.get("eve_spawn_count", "0")
        saved_eve_count = max(0, int(raw_eve)) if raw_eve.lstrip("-").isdigit() else 0
        self._grid = ChunkGrid()
        self._entities = EntityTable(next_entity_id=saved_next_eid)
        self._transition_index = build_transition_index(world_bundle.transitions)
        self._timing_wheel = DecayTimingWheel()
        self._lineage = LineageManager(
            world_bundle.objects,
            world_bundle=world_bundle,
            world_seed=rng_seed,
            eve_spawn_count=saved_eve_count,
        )
        self._social = SocialManager()
        self._advanced = AdvancedWorldState()
        self._property = PropertyManager()
        self._animal_motion = AnimalMotionManager()
        self._edible_canonical_ids: tuple[int, ...] = build_edible_craving_pool(
            world_bundle.objects
        )
        init_meta, init_curses = persistence.load_advanced_state()
        self._advanced.load_persisted(init_meta, init_curses)
        self._advanced.load_world_meta(world_meta)
        self._advanced.bind_persistence(
            persist_meta_fn=persistence.enqueue_metadata_text,
            persist_curse_fn=persistence.enqueue_curse_change,
            persist_world_meta_fn=self._persist_world_meta_kv,
        )
        self._property.load_persisted(persistence.load_property_claims())
        self._property.bind_persistence(
            upsert_fn=self._persist_property_claim,
            delete_fn=self._delete_property_claim,
        )
        self._pending_commands: list[SimInputCommand] = []
        self._pending_social_cmds: list[tuple[int, object]] = []
        self._pending_social_packets: dict[int, list[bytes]] = {}
        self._pending_removed_eids: list[int] = []
        self._pending_tile_changes: dict[ChunkCoord, list[TileDelta]] = {}
        self._pending_account_kicks: list[tuple[str, str | None]] = []
        self._pending_replaced_sids: list[int] = []
        self._pending_kicks_lock: threading.Lock = threading.Lock()
        self._pending_entity_dirty: bool = False
        self._pending_dirty_eids: set[int] = set()
        self._tick_count: int = 0
        self._last_tick_ms: int | None = None
        self._fresh_chunks_generated_this_tick: int = 0

        init_now_ms = int(self._clock_fn() * 1000.0)
        restore_initial_chunks(
            grid=self._grid,
            timing_wheel=self._timing_wheel,
            transition_index=self._transition_index,
            world_bundle=self._world_bundle,
            epoch_seconds=self._epoch_seconds,
            rng_seed=self._rng_seed,
            persisted_chunks=persisted_chunks,
            starter_items=DEFAULT_STARTER_ITEMS,
            init_now_ms=init_now_ms,
            is_ephemeral_fn=self._is_ephemeral_object,
            schedule_tile_fn=lambda x, y, oid, ts: self.schedule_tile_with_decay(
                x, y, oid, now_ms=ts
            ),
            flush_dirty_fn=self._flush_dirty_chunks,
            log=self._log,
        )

    def _is_ephemeral_object(self, object_id: int) -> bool:
        rule = lookup_auto_decay(self._transition_index, object_id)
        return rule is not None and is_cyclic_natural_decay(
            object_id, rule, self._transition_index, world_objects=self._world_bundle.objects
        )

    def _persist_world_meta_kv(self, key: str, value: str) -> None:
        if self._persistence.health == WriterHealth.HEALTHY:
            self._persistence.enqueue_world_meta(key, value)

    def _persist_property_claim(self, row: PropertyClaimRow) -> None:
        if self._persistence.health == WriterHealth.HEALTHY:
            self._persistence.enqueue_property_claim(row)

    def _delete_property_claim(self, x: int, y: int) -> None:
        if self._persistence.health == WriterHealth.HEALTHY:
            self._persistence.enqueue_property_claim_delete(x, y)

    def _flush_dirty_chunks(self) -> None:
        """Persist dirty chunk snapshots while retaining dirty flags if enqueue fails."""
        snapshots = self._grid.peek_dirty_snapshots()
        if not snapshots:
            return
        flushed: list[ChunkCoord] = []
        try:
            for coord, raw_snap in snapshots:
                self._persistence.enqueue_chunk_snapshot(coord, raw_snap)
                flushed.append(coord)
        finally:
            if flushed:
                self._grid.clear_dirty(flushed)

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
        preserve_metadata: bool = False,
        ephemeral_if_cyclic: bool = False,
    ) -> int:
        """Place an object and schedule its auto-decay timer if applicable; returns eta_ms."""
        base_ms = now_ms if now_ms is not None else int(self._clock_fn() * 1000.0)
        return schedule_tile_with_decay_impl(
            grid=self._grid,
            timing_wheel=self._timing_wheel,
            transition_index=self._transition_index,
            epoch_seconds=self._epoch_seconds,
            x=x,
            y=y,
            object_id=object_id,
            base_ms=base_ms,
            time_stretch=time_stretch,
            preserve_metadata=preserve_metadata,
            ephemeral_if_cyclic=ephemeral_if_cyclic,
            world_objects=self._world_bundle.objects,
        )

    @property
    def social(self) -> SocialManager:
        return self._social

    @property
    def property_manager(self) -> PropertyManager:
        return self._property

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
        return spawn_player_session_impl(
            self,
            session_id,
            identifier,
            role=role,
            soul_id=soul_id,
            account_email=account_email,
        )

    def _ensure_chunk_biomes(self, coord: ChunkCoord) -> None:
        ensure_chunk_biomes(self._grid, self._world_bundle, self._rng_seed, coord)

    def _seed_chunk_auto_decays(self, coord: ChunkCoord, now_ms: int) -> None:
        seed_chunk_auto_decays(
            self._grid,
            self._timing_wheel,
            self._transition_index,
            self._epoch_seconds,
            self._rng_seed,
            coord,
            now_ms,
            world_objects=self._world_bundle.objects,
        )

    def _has_hazard_within_radius(self, cx: int, cy: int, *, radius: int = 2) -> bool:
        return has_hazard_within_radius(self, cx, cy, radius=radius)

    def _find_unblocked_spawn_tile(
        self, cx: int, cy: int, now_ms: int, *, max_radius: int = 12
    ) -> tuple[int, int] | None:
        return find_unblocked_spawn_tile(self, cx, cy, now_ms, max_radius=max_radius)

    def _load_persisted_chunk_if_present(self, coord: ChunkCoord, now_ms: int) -> bool:
        return load_persisted_chunk_if_present(
            grid=self._grid,
            timing_wheel=self._timing_wheel,
            transition_index=self._transition_index,
            world_bundle=self._world_bundle,
            persistence=self._persistence,
            epoch_seconds=self._epoch_seconds,
            rng_seed=self._rng_seed,
            coord=coord,
            now_ms=now_ms,
            is_ephemeral_fn=self._is_ephemeral_object,
            log=self._log,
        )

    def _prepare_login_aoi(self, x: int, y: int, now_ms: int) -> set[ChunkCoord]:
        return prepare_login_aoi(
            x,
            y,
            now_ms,
            ensure_chunk_fn=self._ensure_chunk_loaded,
            load_persisted_fn=self._load_persisted_chunk_if_present,
        )

    def _ensure_chunk_loaded(
        self, coord: ChunkCoord, now_ms: int, *, respect_fresh_budget: bool = False
    ) -> None:
        if self._grid.has_chunk(coord):
            self._grid.touch_chunk(coord, now_ms)
            return
        if self._load_persisted_chunk_if_present(coord, now_ms):
            return
        if (
            respect_fresh_budget
            and self._fresh_chunks_generated_this_tick >= MAX_FRESH_CHUNK_GENS_PER_TICK
        ):
            return
        created = generate_chunk_if_absent(self._grid, coord, self._world_bundle, self._rng_seed)
        self._grid.touch_chunk(coord, now_ms)
        if created:
            self._fresh_chunks_generated_this_tick += 1
            self._seed_chunk_auto_decays(coord, now_ms)

    def _release_carry_links(self, ent: PlayerEntity, now_ms: int | None = None) -> None:
        if ent.held_player_id > 0:
            if (carried := self._entities.get_by_entity_id(ent.held_player_id)) is not None:
                fallback_ms = self._last_tick_ms
                if fallback_ms is None:
                    fallback_ms = int(self._clock_fn() * 1000.0)
                eff_now_ms = fallback_ms if now_ms is None else now_ms
                rx, ry = find_unblocked_release_tile(
                    self._grid,
                    self._world_bundle.objects,
                    ent.x,
                    ent.y,
                    ensure_chunk_fn=lambda cc: self._ensure_chunk_loaded(cc, eff_now_ms),
                )
                carried.x, carried.y = rx, ry
                carried.carried_by_entity_id = 0
                self._pending_dirty_eids.add(carried.entity_id)
            ent.held_player_id = 0
        if ent.carried_by_entity_id > 0:
            if (carrier := self._entities.get_by_entity_id(ent.carried_by_entity_id)) is not None:
                if carrier.held_player_id == ent.entity_id:
                    carrier.held_player_id = 0
                    self._pending_dirty_eids.add(carrier.entity_id)
            ent.carried_by_entity_id = 0

    def _evict_cold_chunks(self, now_ms: int, max_evict: int | None = None) -> int:
        return evict_cold_chunks(
            grid=self._grid,
            entities=self._entities,
            timing_wheel=self._timing_wheel,
            animal_motion=self._animal_motion,
            persistence=self._persistence,
            chunk_idle_unload_ms=self._chunk_idle_unload_ms,
            now_ms=now_ms,
            max_evict=max_evict,
        )

    def handle_player_disconnect(self, session_id: int, *, force_drop: bool = False) -> None:
        handle_player_disconnect_impl(self, session_id, force_drop=force_drop)

    def shutdown_drop_all_players(self) -> int:
        self._grid.mark_many_dirty(
            c for c in self._animal_motion.drain_deferred_dirty_chunks() if self._grid.has_chunk(c)
        )
        return shutdown_drop_all_players_impl(self)

    def queue_kick_account(self, email: str, soul_id: str | None = None) -> None:
        """Queue an immediate disconnect/removal for all sessions of a banned/deleted account."""
        with self._pending_kicks_lock:
            self._pending_account_kicks.append((email.strip().lower(), soul_id))

    def remove_player_entity(self, entity_id: int) -> None:
        ent = self._entities.get_by_entity_id(entity_id)
        if ent is None:
            return
        self._release_carry_links(ent)
        ent.aoi_chunks.clear()
        self._lineage.clear_entity(ent.entity_id)
        self._social.clear_entity(ent.entity_id, self._entities, self._pending_social_packets)
        if self._advanced.clear_entity(ent.entity_id, self._entities):
            self._pending_entity_dirty = True
        if ent.session_id > 0:
            removed_eid = self._entities.remove_session(ent.session_id)
        else:
            removed_eid = (
                ent.entity_id if self._entities.remove_entity(ent.entity_id) is not None else None
            )
        if removed_eid is not None:
            self._pending_removed_eids.append(removed_eid)

    def remove_player_session(self, session_id: int) -> None:
        ent = self._entities.get_by_session(session_id)
        if ent is not None:
            self.remove_player_entity(ent.entity_id)
            return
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

    def _sync_entity_effective_speeds(self, social_speed_bonuses: dict[int, float]) -> set[int]:
        changed_eids: set[int] = set()
        world_objects = self._world_bundle.objects
        for ent in self._entities.all_entities():
            cur_tile = self._grid.get_tile(ent.x, ent.y)
            floor_mult = 1.0
            if (
                cur_tile.floor_id > 0
                and (fl_obj := world_objects.get(cur_tile.floor_id)) is not None
                and math.isfinite(fl_obj.speed_mult)
                and fl_obj.speed_mult > 0.0
            ):
                floor_mult = max(0.5, fl_obj.speed_mult)
            eff = compute_effective_speed_mult(
                ent.speed_mult * floor_mult,
                social_speed_bonuses.get(ent.entity_id, 0.0),
                age=ent.age,
            )
            if abs(eff - ent.effective_speed_mult) > 1e-4:
                ent.effective_speed_mult = eff
                changed_eids.add(ent.entity_id)
        return changed_eids

    def step_once(self) -> TickBroadcast:
        """Advance simulation by one deterministic tick and emit immutable snapshots/events."""
        return step_once_impl(self)
