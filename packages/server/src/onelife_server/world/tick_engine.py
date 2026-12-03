"""Authoritative TickEngine coordinating ChunkGrid, EntityTable, LifecycleOps & Broadcaster."""

from __future__ import annotations

import math
import random
import threading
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
from onelife_server.core.movement import compute_effective_speed_mult, is_tile_blocked
from onelife_server.core.physiology import (
    BASE_HUNGER_INTERVAL_SEC,
    SECONDS_PER_YEAR,
    canonical_yum_food_id,
)
from onelife_server.core.step_kernel import (
    AuditEventDelta,
    SimInputCommand,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index, lookup_auto_decay
from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_writer import (
    AppendEvent,
    PersistenceWorker,
    PropertyClaimRow,
    WriterHealth,
)
from onelife_server.world.advanced_ops import (
    AdvancedWorldState,
    GridTileView,
    is_environmental_hazard,
)
from onelife_server.world.animal_motion import AnimalMotionManager, is_cyclic_natural_decay
from onelife_server.world.biome_gen import (
    derive_biome_quads_from_grid,
    generate_chunk_if_absent,
    get_chunk_biome_grid,
)
from onelife_server.world.broadcaster import (
    MAX_FRESH_CHUNK_GENS_PER_TICK,
    TickBroadcast,
    build_tick_broadcast,
)
from onelife_server.world.chunk_grid import (
    CHUNK_SIZE,
    ChunkCoord,
    ChunkCorruptError,
    ChunkGrid,
    TileState,
)
from onelife_server.world.decay_ops import (
    FLOOR_DECAY_SLOT_INDEX,
    find_nearest_empty_tile,
    process_due_decays,
    process_player_item_decays,
)
from onelife_server.world.delta_applier import apply_step_deltas, build_step_snapshots
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lifecycle_ops import (
    drop_player_belongings,
    settle_player_death,
    step_all_physiology,
)
from onelife_server.world.lineage import LineageManager
from onelife_server.world.property_ops import PropertyManager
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
        world_meta = persistence.load_world_meta()
        try:
            saved_next_eid = max(1, int(world_meta.get("next_entity_id", "1")))
        except ValueError:
            saved_next_eid = 1
        try:
            saved_eve_count = max(0, int(world_meta.get("eve_spawn_count", "0")))
        except ValueError:
            saved_eve_count = 0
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
        self._edible_canonical_ids: tuple[int, ...] = tuple(
            sorted(
                {
                    canonical_yum_food_id(obj)
                    for obj in world_bundle.objects.values()
                    if obj.food_value > 0 and not obj.is_use_dummy and not obj.is_variable_dummy
                }
            )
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
        self._tick_count: int = 0
        self._last_tick_ms: int | None = None
        self._fresh_chunks_generated_this_tick: int = 0

        init_now_ms = int(self._clock_fn() * 1000.0)
        if persisted_chunks:
            for coord, raw in persisted_chunks.items():
                try:
                    self._grid.restore_chunk_snapshot(coord, raw)
                except ChunkCorruptError as exc:
                    self._log.warning(
                        "corrupt_persisted_chunk_skipped", coord=coord, error=str(exc)
                    )
                    continue
                self._ensure_chunk_biomes(coord)
                self._grid.touch_chunk(coord, init_now_ms)
            self._timing_wheel.rebuild_from_grid(self._grid)
            for coord in self._grid.loaded_chunk_coords():
                for wx, wy, st in self._grid.iter_chunk_tiles(coord):
                    if st.floor_id > 0 and st.floor_decay_eta_ms <= 0:
                        fl_rule = lookup_auto_decay(self._transition_index, st.floor_id)
                        if fl_rule is not None:
                            fl_dur = compute_decay_duration_ms(
                                fl_rule, epoch_seconds=self._epoch_seconds
                            )
                            if fl_dur > 0:
                                floor_eta = init_now_ms + fl_dur
                                self._grid.set_tile(
                                    wx,
                                    wy,
                                    TileState(
                                        object_id=st.object_id,
                                        contained_ids=st.contained_ids,
                                        metadata_id=st.metadata_id,
                                        decay_eta_ms=st.decay_eta_ms,
                                        decay_time_stretch=st.decay_time_stretch,
                                        contained_decay_etas_ms=st.contained_decay_etas_ms,
                                        floor_id=st.floor_id,
                                        contained_sub_ids=st.contained_sub_ids,
                                        contained_sub_etas_ms=st.contained_sub_etas_ms,
                                        floor_decay_eta_ms=floor_eta,
                                    ),
                                    mark_dirty=False,
                                )
                                self._timing_wheel.schedule_tile(
                                    wx,
                                    wy,
                                    st.floor_id,
                                    floor_eta,
                                    slot_index=FLOOR_DECAY_SLOT_INDEX,
                                )
                self._seed_chunk_auto_decays(coord, init_now_ms)
        else:
            generate_chunk_if_absent(self._grid, (0, 0), self._world_bundle, self._rng_seed)
            self._grid.touch_chunk((0, 0), init_now_ms)
            self._seed_chunk_auto_decays((0, 0), init_now_ms)
            for sx, sy, oid in DEFAULT_STARTER_ITEMS:
                if oid in self._world_bundle.objects:
                    self.schedule_tile_with_decay(sx, sy, oid, now_ms=init_now_ms)
            self._flush_dirty_chunks()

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
        rule = lookup_auto_decay(self._transition_index, object_id)
        eta_ms = 0
        is_ephemeral = False
        if rule is not None:
            dur_ms = compute_decay_duration_ms(
                rule, epoch_seconds=self._epoch_seconds, time_stretch=time_stretch
            )
            if dur_ms > 0:
                eta_ms = base_ms + dur_ms
                if ephemeral_if_cyclic:
                    is_ephemeral = is_cyclic_natural_decay(object_id, rule, self._transition_index)
        existing_tile = self._grid.get_tile(x, y)
        if object_id == 0:
            next_meta = 0
        elif preserve_metadata or existing_tile.object_id == object_id:
            next_meta = existing_tile.metadata_id
        else:
            next_meta = 0
        self._grid.set_tile(
            x,
            y,
            TileState(
                object_id=object_id,
                metadata_id=next_meta,
                decay_eta_ms=eta_ms,
                decay_time_stretch=time_stretch,
                floor_id=existing_tile.floor_id,
                floor_decay_eta_ms=existing_tile.floor_decay_eta_ms,
            ),
        )
        self._timing_wheel.cancel_all_slots(x, y)
        if eta_ms > 0:
            self._timing_wheel.schedule_tile(
                x,
                y,
                object_id,
                eta_ms,
                slot_index=-1,
                time_stretch=time_stretch,
                ephemeral=is_ephemeral,
            )
        else:
            self._timing_wheel.cancel_tile(x, y, slot_index=-1)
        return eta_ms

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
        """Spawn player into WorldState; commit mother cooldown only after persistence accepts."""
        now_ms = int(self._clock_fn() * 1000.0)
        if self._last_tick_ms is not None and now_ms < self._last_tick_ms:
            now_ms = self._last_tick_ms
        # Prevent duplicate simultaneous logins for the same authenticated account
        if soul_id or account_email:
            for existing in self._entities.all_entities():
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
                    self._entities.reattach_session(existing.entity_id, session_id)
                    existing.role = role
                    self._pending_replaced_sids.append(old_sid)
                    aoi = set(ChunkGrid.iter_aoi_coords(existing.x, existing.y))
                    for coord in sorted(aoi):
                        self._ensure_chunk_loaded(coord, now_ms)
                    existing.aoi_chunks = aoi
                    self._pending_entity_dirty = True
                    batches = [self._grid.build_chunk_delta_batch(c) for c in sorted(aoi)]
                    return existing, batches
        # Reconnect grace period recovery: restore detached entity if same account reconnects
        if self._reconnect_grace_ms > 0:
            detached = self._entities.find_disconnected_by_account(
                soul_id=soul_id, account_email=account_email, identifier=identifier.strip()
            )
            if detached is not None and (
                now_ms - detached.disconnected_at_ms < self._reconnect_grace_ms
            ):
                self._entities.reattach_session(detached.entity_id, session_id)
                detached.role = role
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
        prior_curse = self._advanced.curse_scores_by_soul.get(soul_id.lower(), 0) if soul_id else 0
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
        if birth.mother_entity_id is not None:
            mother = self._entities.get_by_entity_id(birth.mother_entity_id)
            if mother is not None and mother.has_home:
                ent.home_x = mother.home_x
                ent.home_y = mother.home_y
                ent.has_home = True
            else:
                ent.home_x = birth.birth_x
                ent.home_y = birth.birth_y
                ent.has_home = True
        else:
            ent.home_x = birth.birth_x
            ent.home_y = birth.birth_y
            ent.has_home = True
        if self._persistence.health == WriterHealth.HEALTHY:
            self._persistence.enqueue_world_meta(
                "next_entity_id", str(self._entities.peek_next_id())
            )
            if birth.is_eve:
                self._persistence.enqueue_world_meta(
                    "eve_spawn_count", str(self._lineage.eve_spawn_count)
                )
        if prior_curse > 0:
            ent.curse_score = prior_curse
            ent.cursed = prior_curse >= 3
        if self._edible_canonical_ids:
            ent.craving_id = self._edible_canonical_ids[
                (self._rng_seed + next_eid) % len(self._edible_canonical_ids)
            ]
        aoi = set(ChunkGrid.iter_aoi_coords(ent.x, ent.y))
        for coord in sorted(aoi):
            self._ensure_chunk_loaded(coord, now_ms)
        # Birth spawn protection: 4000ms hazard immunity and avoid hazards within radius 2
        ent.hazard_immune_until_ms = now_ms + 4_000
        tile_view = GridTileView(self._grid)
        need_relocate = (
            birth.is_eve
            and (
                self._grid.get_tile(ent.x, ent.y).object_id != 0
                or is_tile_blocked(ent.x, ent.y, tile_view, self._world_bundle.objects)
            )
        ) or self._has_hazard_within_radius(ent.x, ent.y, radius=2)
        if need_relocate:
            clear_spot = self._find_unblocked_spawn_tile(ent.x, ent.y, now_ms, max_radius=12)
            if clear_spot is None and birth.is_eve:
                clear_spot = find_nearest_empty_tile(
                    self._grid,
                    ent.x,
                    ent.y,
                    max_radius=8,
                    ensure_chunk_fn=lambda cc: self._ensure_chunk_loaded(cc, now_ms),
                )
            if clear_spot is not None:
                ent.x, ent.y = clear_spot
                if birth.is_eve:
                    ent.home_x, ent.home_y = clear_spot
                new_aoi = set(ChunkGrid.iter_aoi_coords(ent.x, ent.y))
                for coord in sorted(new_aoi - aoi):
                    self._ensure_chunk_loaded(coord, now_ms)
                aoi = new_aoi
        ent.aoi_chunks = aoi
        self._pending_entity_dirty = True
        batches = [self._grid.build_chunk_delta_batch(c) for c in sorted(aoi)]
        return ent, batches

    def _ensure_chunk_biomes(self, coord: ChunkCoord) -> None:
        if not self._grid.has_biome_grid(coord):
            bgrid = get_chunk_biome_grid(coord, self._world_bundle, self._rng_seed)
            self._grid.set_chunk_biome_grid(coord, bgrid)
            if not self._grid.get_chunk_biome_quads(coord):
                self._grid.set_chunk_biome_quads(coord, derive_biome_quads_from_grid(bgrid))
        elif not self._grid.get_chunk_biome_quads(coord):
            bgrid = self._grid.get_chunk_biome_grid(coord)
            self._grid.set_chunk_biome_quads(coord, derive_biome_quads_from_grid(bgrid))

    def _seed_chunk_auto_decays(self, coord: ChunkCoord, now_ms: int) -> None:
        """Register jittered ephemeral auto-decay timers for spawned animals & rabbit holes."""
        for wx, wy, st in self._grid.iter_chunk_tiles(coord):
            if st.object_id <= 0 or st.decay_eta_ms > 0:
                continue
            rule = lookup_auto_decay(self._transition_index, st.object_id)
            if rule is None or not is_cyclic_natural_decay(
                st.object_id, rule, self._transition_index
            ):
                continue
            dur_ms = compute_decay_duration_ms(rule, epoch_seconds=self._epoch_seconds)
            if dur_ms <= 0:
                continue
            h = (
                (self._rng_seed & 0xFFFFFFFF)
                ^ ((wx * 0x9E3779B1) & 0xFFFFFFFF)
                ^ ((wy * 0x85EBCA77) & 0xFFFFFFFF)
                ^ (st.object_id * 0xC2B2AE3D)
            ) & 0xFFFFFFFF
            jitter_ms = max(100, (h % dur_ms) + 1)
            eta_ms = now_ms + jitter_ms
            self._grid.set_tile(
                wx,
                wy,
                TileState(
                    object_id=st.object_id,
                    contained_ids=st.contained_ids,
                    metadata_id=st.metadata_id,
                    decay_eta_ms=eta_ms,
                    decay_time_stretch=st.decay_time_stretch,
                    contained_decay_etas_ms=st.contained_decay_etas_ms,
                    floor_id=st.floor_id,
                    contained_sub_ids=st.contained_sub_ids,
                    contained_sub_etas_ms=st.contained_sub_etas_ms,
                    floor_decay_eta_ms=st.floor_decay_eta_ms,
                ),
                mark_dirty=False,
            )
            self._timing_wheel.schedule_tile(
                wx,
                wy,
                st.object_id,
                eta_ms,
                slot_index=-1,
                time_stretch=st.decay_time_stretch,
                ephemeral=True,
            )

    def _has_hazard_within_radius(self, cx: int, cy: int, *, radius: int = 2) -> bool:
        objs = self._world_bundle.objects
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                t = self._grid.get_tile(cx + dx, cy + dy)
                if t.object_id > 0 and is_environmental_hazard(objs.get(t.object_id)):
                    return True
        return False

    def _find_unblocked_spawn_tile(
        self, cx: int, cy: int, now_ms: int, *, max_radius: int = 12
    ) -> tuple[int, int] | None:
        tile_view = GridTileView(self._grid)
        for r in range(1, max_radius + 1):
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if abs(dx) != r and abs(dy) != r:
                        continue
                    tx, ty = cx + dx, cy + dy
                    cc = (tx // CHUNK_SIZE, ty // CHUNK_SIZE)
                    if not self._grid.has_chunk(cc):
                        self._ensure_chunk_loaded(cc, now_ms)
                    if (
                        self._grid.get_tile(tx, ty).object_id == 0
                        and not is_tile_blocked(tx, ty, tile_view, self._world_bundle.objects)
                        and not self._has_hazard_within_radius(tx, ty, radius=2)
                    ):
                        return (tx, ty)
        return None

    def _ensure_chunk_loaded(self, coord: ChunkCoord, now_ms: int) -> None:
        if not self._grid.has_chunk(coord):
            raw = self._persistence.load_chunk_on_demand(coord)
            if raw is not None:
                try:
                    self._grid.restore_chunk_snapshot(coord, raw)
                except ChunkCorruptError as exc:
                    self._log.warning(
                        "corrupt_on_demand_chunk_regenerated", coord=coord, error=str(exc)
                    )
                else:
                    self._ensure_chunk_biomes(coord)
                    self._grid.touch_chunk(coord, now_ms)
                    cx, cy = coord
                    base_x, base_y = cx * CHUNK_SIZE, cy * CHUNK_SIZE
                    for lx in range(CHUNK_SIZE):
                        for ly in range(CHUNK_SIZE):
                            wx, wy = base_x + lx, base_y + ly
                            st = self._grid.get_tile(wx, wy)
                            if st.object_id > 0 and st.decay_eta_ms > 0:
                                self._timing_wheel.schedule_tile(
                                    wx,
                                    wy,
                                    st.object_id,
                                    st.decay_eta_ms,
                                    slot_index=-1,
                                    time_stretch=st.decay_time_stretch,
                                )
                            for idx, (cid, ceta) in enumerate(
                                zip(st.contained_ids, st.contained_decay_etas_ms, strict=False)
                            ):
                                if cid > 0 and ceta > 0:
                                    self._timing_wheel.schedule_tile(
                                        wx, wy, cid, ceta, slot_index=idx
                                    )
                            if st.floor_id > 0:
                                floor_eta = st.floor_decay_eta_ms
                                if floor_eta <= 0:
                                    fl_rule = lookup_auto_decay(self._transition_index, st.floor_id)
                                    if fl_rule is not None:
                                        fl_dur = compute_decay_duration_ms(
                                            fl_rule, epoch_seconds=self._epoch_seconds
                                        )
                                        if fl_dur > 0:
                                            floor_eta = now_ms + fl_dur
                                            self._grid.set_tile(
                                                wx,
                                                wy,
                                                TileState(
                                                    object_id=st.object_id,
                                                    contained_ids=st.contained_ids,
                                                    metadata_id=st.metadata_id,
                                                    decay_eta_ms=st.decay_eta_ms,
                                                    decay_time_stretch=st.decay_time_stretch,
                                                    contained_decay_etas_ms=st.contained_decay_etas_ms,
                                                    floor_id=st.floor_id,
                                                    contained_sub_ids=st.contained_sub_ids,
                                                    contained_sub_etas_ms=st.contained_sub_etas_ms,
                                                    floor_decay_eta_ms=floor_eta,
                                                ),
                                                mark_dirty=False,
                                            )
                                if floor_eta > 0:
                                    self._timing_wheel.schedule_tile(
                                        wx,
                                        wy,
                                        st.floor_id,
                                        floor_eta,
                                        slot_index=FLOOR_DECAY_SLOT_INDEX,
                                    )
                    self._seed_chunk_auto_decays(coord, now_ms)
                    return
        created = generate_chunk_if_absent(self._grid, coord, self._world_bundle, self._rng_seed)
        self._grid.touch_chunk(coord, now_ms)
        if created:
            self._fresh_chunks_generated_this_tick += 1
            self._seed_chunk_auto_decays(coord, now_ms)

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
        for coord in active_chunks:
            if self._grid.has_chunk(coord):
                self._grid.touch_chunk(coord, now_ms)
        motion_protected_chunks: set[ChunkCoord] = set()
        if self._animal_motion.active_count() > 0:
            for c in self._grid.loaded_chunk_coords():
                if any(
                    self._animal_motion.has_task_at(wx, wy)
                    for wx, wy, _ in self._grid.iter_chunk_tiles(c)
                ):
                    cx, cy = c
                    for dcx in (-1, 0, 1):
                        for dcy in (-1, 0, 1):
                            motion_protected_chunks.add((cx + dcx, cy + dcy))
        evicted = 0
        for coord in self._grid.loaded_chunk_coords():
            if coord in active_chunks or coord in motion_protected_chunks:
                continue
            if self._timing_wheel.has_persistent_timers_in_chunk(coord):
                continue
            last_ms = self._grid.chunk_last_access_ms(coord)
            if last_ms <= 0:
                self._grid.touch_chunk(coord, now_ms)
                continue
            if (now_ms - last_ms) >= self._chunk_idle_unload_ms:
                self._animal_motion.cancel_chunk(coord)
                self._timing_wheel.cancel_chunk_timers(coord)
                if self._grid.is_dirty(coord):
                    raw = self._grid.encode_chunk(coord)
                    self._persistence.enqueue_chunk_snapshot(coord, raw)
                    self._grid.clear_dirty((coord,))
                self._grid.unload_chunk(coord)
                evicted += 1
        return evicted

    def handle_player_disconnect(self, session_id: int, *, force_drop: bool = False) -> None:
        """Handle socket disconnect: enter reconnect grace period or drop & remove."""
        ent = self._entities.get_by_session(session_id)
        if ent is None:
            return
        now_ms = int(self._clock_fn() * 1000.0)
        if self._last_tick_ms is not None and now_ms < self._last_tick_ms:
            now_ms = self._last_tick_ms
        if self._reconnect_grace_ms > 0 and not force_drop:
            self._release_carry_links(ent)
            self._entities.detach_session(session_id, now_ms)
            self._pending_entity_dirty = True
            return
        drop_player_belongings(
            ent,
            grid=self._grid,
            timing_wheel=self._timing_wheel,
            transition_index=self._transition_index,
            epoch_seconds=self._epoch_seconds,
            now_ms=now_ms,
            changed_tiles_by_chunk=self._pending_tile_changes,
            ensure_chunk_fn=lambda cc: self._ensure_chunk_loaded(cc, now_ms),
            world_objects=self._world_bundle.objects,
        )
        self.remove_player_session(session_id)

    def shutdown_drop_all_players(self) -> int:
        """Safely drop belongings of all online and grace-detached players before server stop."""
        now_ms = int(self._clock_fn() * 1000.0)
        if self._last_tick_ms is not None and now_ms < self._last_tick_ms:
            now_ms = self._last_tick_ms
        dropped_count = 0
        for ent in list(self._entities.all_entities()):
            drop_player_belongings(
                ent,
                grid=self._grid,
                timing_wheel=self._timing_wheel,
                transition_index=self._transition_index,
                epoch_seconds=self._epoch_seconds,
                now_ms=now_ms,
                changed_tiles_by_chunk=self._pending_tile_changes,
                ensure_chunk_fn=lambda cc: self._ensure_chunk_loaded(cc, now_ms),
                world_objects=self._world_bundle.objects,
            )
            self._release_carry_links(ent)
            self._lineage.clear_entity(ent.entity_id)
            self._social.clear_entity(ent.entity_id, self._entities, self._pending_social_packets)
            self._advanced.clear_entity(ent.entity_id, self._entities)
            self._entities.remove_entity(ent.entity_id)
            dropped_count += 1
        self._flush_dirty_chunks()
        if self._persistence.health == WriterHealth.HEALTHY:
            self._persistence.enqueue_world_meta(
                "next_entity_id", str(self._entities.peek_next_id())
            )
            self._persistence.enqueue_world_meta(
                "eve_spawn_count", str(self._lineage.eve_spawn_count)
            )
            for mk, mv in self._advanced.export_world_meta().items():
                self._persistence.enqueue_world_meta(mk, mv)
        return dropped_count

    def queue_kick_account(self, email: str, soul_id: str | None = None) -> None:
        """Queue an immediate disconnect/removal for all sessions of a banned/deleted account."""
        with self._pending_kicks_lock:
            self._pending_account_kicks.append((email.strip().lower(), soul_id))

    def remove_player_session(self, session_id: int) -> None:
        ent = self._entities.get_by_session(session_id)
        if ent is not None:
            self._release_carry_links(ent)
            ent.aoi_chunks.clear()
            self._lineage.clear_entity(ent.entity_id)
            self._social.clear_entity(ent.entity_id, self._entities, self._pending_social_packets)
            if self._advanced.clear_entity(ent.entity_id, self._entities):
                self._pending_entity_dirty = True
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

    def _sync_entity_effective_speeds(self, social_speed_bonuses: dict[int, float]) -> bool:
        changed = False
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
                changed = True
        return changed

    def step_once(self) -> TickBroadcast:
        """Advance simulation by one deterministic tick and emit immutable snapshots/events."""
        if self._persistence.health == WriterHealth.FAILED:
            raise RuntimeError("PersistenceWorker is FAILED") from self._persistence.fatal_error

        self._tick_count += 1
        self._fresh_chunks_generated_this_tick = 0
        raw_now_ms = int(self._clock_fn() * 1000.0)
        now_ms = (
            max(self._last_tick_ms, raw_now_ms) if self._last_tick_ms is not None else raw_now_ms
        )
        dt_sec = (
            0.05
            if self._last_tick_ms is None
            else min(MAX_TICK_DT_SEC, max(0.0, (now_ms - self._last_tick_ms) / 1000.0))
        )
        self._last_tick_ms = now_ms
        tick_rng = random.Random(  # noqa: S311
            self._rng_seed ^ (self._tick_count * 0x9E3779B9) ^ (now_ms & 0xFFFFFFFF)
        )

        def _ensure_chunk(cc: ChunkCoord) -> None:
            self._ensure_chunk_loaded(cc, now_ms)

        raw_commands = tuple(self._pending_commands)
        self._pending_commands.clear()
        exile_allowed_actions: frozenset[str] = frozenset(
            {"eat", "wear", "unwear", "drop", "dismount"}
        )
        filtered_cmds: list[SimInputCommand] = []
        heal_action_dirty = False
        for c in raw_commands:
            if isinstance(c.msg, TileAction):
                act = self._entities.get_by_entity_id(c.entity_id)
                if (
                    act is not None
                    and c.msg.action not in exile_allowed_actions
                    and self._advanced.is_exiled_near_leader(act, self._entities)
                ):
                    if act.session_id > 0:
                        self._pending_social_packets.setdefault(act.session_id, []).append(
                            msgspec.msgpack.encode(
                                ChatEvent(
                                    0,
                                    "SYSTEM",
                                    "你已被附近领袖流放，无法在此处执行该操作",
                                    is_system=True,
                                )
                            )
                        )
                    continue
                if act is not None:
                    handled_heal, heal_ok = self._advanced.try_heal_tile_action(
                        act,
                        c.msg.action,
                        c.msg.x,
                        c.msg.y,
                        self._entities,
                        self._world_bundle.objects,
                        now_ms,
                        self._pending_social_packets,
                    )
                    if handled_heal:
                        act.last_seq = max(act.last_seq, c.msg.seq)
                        if heal_ok:
                            heal_action_dirty = True
                        continue
            filtered_cmds.append(c)
        commands = tuple(filtered_cmds)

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
            ensure_chunk_fn=_ensure_chunk,
            animal_motion=self._animal_motion,
            property_manager=self._property,
        )
        self._animal_motion.step_all(
            now_ms=now_ms,
            grid=self._grid,
            timing_wheel=self._timing_wheel,
            transition_index=self._transition_index,
            world_bundle=self._world_bundle,
            epoch_seconds=self._epoch_seconds,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            decay_events=extra_events,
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
            ensure_chunk_fn=_ensure_chunk,
        )

        players_snap, tiles_snap = build_step_snapshots(
            self._entities,
            self._grid,
            commands,
            social_speed_bonuses=self._social.compute_speed_bonuses(self._entities),
        )

        property_guard = self._property.build_step_guard(
            entities=self._entities,
            grid=self._grid,
            world_objects=self._world_bundle.objects,
            now_ms=now_ms,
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
            property_guard=property_guard,
        )

        entity_dirty = (
            self._pending_entity_dirty
            or heal_action_dirty
            or held_decay_dirty
            or bool(
                deltas.moves
                or deltas.held_changes
                or deltas.clothing_changes
                or deltas.mount_changes
                or deltas.carry_changes
                or deltas.combat_injuries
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
            ensure_chunk_fn=_ensure_chunk,
            tick_rng=tick_rng,
            animal_motion=self._animal_motion,
            property_manager=self._property,
        )

        per_session: dict[int, list[bytes]] = self._pending_social_packets
        self._pending_social_packets = {}
        for hint_eid, hint_text in deltas.system_hints:
            hint_ent = self._entities.get_by_entity_id(hint_eid)
            if hint_ent is not None and hint_ent.session_id > 0:
                per_session.setdefault(hint_ent.session_id, []).append(
                    msgspec.msgpack.encode(ChatEvent(0, "SYSTEM", hint_text, is_system=True))
                )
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
                        ensure_chunk_fn=_ensure_chunk,
                        world_objects=self._world_bundle.objects,
                    )
                    self._release_carry_links(ent)
                    self._lineage.clear_entity(ent.entity_id)
                    self._social.clear_entity(ent.entity_id, self._entities, per_session)
                    self._advanced.clear_entity(ent.entity_id, self._entities)
                    self._entities.remove_entity(ent.entity_id)
                    self._pending_removed_eids.append(ent.entity_id)
                    entity_dirty = True

        # Monument / apocalypse trigger broadcasts (covering both player actions and auto-decays)
        monument_candidates: list[tuple[int, int, int]] = []
        seen_monument_keys: set[tuple[int, int, int]] = set()
        for tc in deltas.tile_changes:
            if tc.new_object_id > 0:
                key = (tc.x, tc.y, tc.new_object_id)
                if key not in seen_monument_keys:
                    seen_monument_keys.add(key)
                    monument_candidates.append(key)
        for td_list in changed_tiles_by_chunk.values():
            for td in td_list:
                if td.object_id > 0:
                    key = (td.x, td.y, td.object_id)
                    if key not in seen_monument_keys:
                        seen_monument_keys.add(key)
                        monument_candidates.append(key)
        apocalypse_trigger_pos: tuple[int, int, int] | None = None
        for mx, my, m_oid in monument_candidates:
            m_obj = self._world_bundle.objects.get(m_oid)
            if m_obj is None:
                continue
            was_apoc = self._advanced.apocalypse_triggered
            announce = self._advanced.record_monument_or_apocalypse(m_obj, now_ms=now_ms)
            if announce:
                ann_pkt = msgspec.msgpack.encode(ChatEvent(0, "SYSTEM", announce, is_system=True))
                for sid in self._entities.session_ids():
                    per_session.setdefault(sid, []).append(ann_pkt)
                if (
                    m_obj.apocalypse_trigger
                    and not was_apoc
                    and self._advanced.apocalypse_triggered
                ):
                    apocalypse_trigger_pos = (mx, my, m_oid)

        # Deadly hazards (wolf/bear/boar/snake -> bleeding; mosquito 2156 -> Yellow Fever 2155)
        injured = self._advanced.check_deadly_hazards(
            self._entities,
            self._grid,
            self._world_bundle.objects,
            now_ms,
            transition_index=self._transition_index,
            schedule_tile_fn=lambda x, y, oid, ts: self.schedule_tile_with_decay(
                x, y, oid, now_ms=ts, ephemeral_if_cyclic=True
            ),
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            animal_motion=self._animal_motion,
        )
        if injured:
            entity_dirty = True
            for inj in injured:
                if inj.session_id > 0:
                    if inj.bleed_lethal_at_ms > 0 or inj.bleeding_until_ms > now_ms:
                        warn_text = (
                            "你被危险生物咬伤流血！请在 30 秒内手持绷带/无菌羊毛垫"
                            "点击自己或输入 /bandage 止血！"
                        )
                    else:
                        warn_text = (
                            "你被蚊虫叮咬感染了黄热病 (Yellow Fever)！"
                            "体温升高且饥饿加快，注意进食，稍后会自然恢复。"
                        )
                    warn_pkt = msgspec.msgpack.encode(
                        ChatEvent(0, "SYSTEM", warn_text, is_system=True)
                    )
                    per_session.setdefault(inj.session_id, []).append(warn_pkt)
        social_append_events: list[AppendEvent] = []
        pending_sa = self._pending_social_cmds
        self._pending_social_cmds = []
        kicked_offline_eids: list[int] = []
        suicide_eids: list[int] = []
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
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            advanced=self._advanced,
            ensure_chunk_fn=_ensure_chunk,
            kicked_eids_out=kicked_offline_eids,
            suicide_eids_out=suicide_eids,
            property_manager=self._property,
        )
        dropped_kicked_eids: set[int] = set()
        with self._pending_kicks_lock:
            kicks = self._pending_account_kicks
            if kicks:
                self._pending_account_kicks = []
        if kicks:
            for k_email, k_soul in kicks:
                for ent in list(self._entities.all_entities()):
                    email_match = bool(k_email) and ent.account_email.lower() == k_email
                    soul_match = (
                        bool(k_soul)
                        and ent.soul_id is not None
                        and ent.soul_id.lower() == k_soul.lower()
                    )
                    if email_match or soul_match:
                        if ent.entity_id not in dropped_kicked_eids:
                            drop_player_belongings(
                                ent,
                                grid=self._grid,
                                timing_wheel=self._timing_wheel,
                                transition_index=self._transition_index,
                                epoch_seconds=self._epoch_seconds,
                                now_ms=now_ms,
                                changed_tiles_by_chunk=changed_tiles_by_chunk,
                                ensure_chunk_fn=_ensure_chunk,
                                world_objects=self._world_bundle.objects,
                            )
                            dropped_kicked_eids.add(ent.entity_id)
                        if ent.session_id > 0:
                            kicked_sids.append(ent.session_id)
                        else:
                            self._release_carry_links(ent)
                            self._lineage.clear_entity(ent.entity_id)
                            self._social.clear_entity(ent.entity_id, self._entities, per_session)
                            self._advanced.clear_entity(ent.entity_id, self._entities)
                            self._entities.remove_entity(ent.entity_id)
                            self._pending_removed_eids.append(ent.entity_id)
                            entity_dirty = True
        for keid in kicked_offline_eids:
            ent = self._entities.get_by_entity_id(keid)
            if ent is None:
                continue
            if ent.entity_id not in dropped_kicked_eids:
                drop_player_belongings(
                    ent,
                    grid=self._grid,
                    timing_wheel=self._timing_wheel,
                    transition_index=self._transition_index,
                    epoch_seconds=self._epoch_seconds,
                    now_ms=now_ms,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                    ensure_chunk_fn=_ensure_chunk,
                    world_objects=self._world_bundle.objects,
                )
                dropped_kicked_eids.add(ent.entity_id)
            self._release_carry_links(ent)
            self._lineage.clear_entity(ent.entity_id)
            self._social.clear_entity(ent.entity_id, self._entities, per_session)
            self._advanced.clear_entity(ent.entity_id, self._entities)
            self._entities.remove_entity(ent.entity_id)
            self._pending_removed_eids.append(ent.entity_id)
            entity_dirty = True
        for ksid in kicked_sids:
            if ksid <= 0:
                continue
            ent = self._entities.get_by_session(ksid)
            if ent is not None and ent.entity_id not in dropped_kicked_eids:
                drop_player_belongings(
                    ent,
                    grid=self._grid,
                    timing_wheel=self._timing_wheel,
                    transition_index=self._transition_index,
                    epoch_seconds=self._epoch_seconds,
                    now_ms=now_ms,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                    ensure_chunk_fn=_ensure_chunk,
                    world_objects=self._world_bundle.objects,
                )
                dropped_kicked_eids.add(ent.entity_id)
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
            self._property.handle_owner_death(
                dead, self._entities, now_ms=ts_ms, per_session=per_session
            )
            self._lineage.clear_entity(dead.entity_id)
            self._social.clear_entity(dead.entity_id, self._entities, per_session)
            if self._advanced.clear_entity(dead.entity_id, self._entities):
                self._pending_entity_dirty = True
            if dead.session_id <= 0:
                self._pending_removed_eids.append(dead.entity_id)

        apocalypse_disconnect_sids: list[int] = []
        if apocalypse_trigger_pos is not None:
            ax, ay, a_oid = apocalypse_trigger_pos
            extra_events.append(AuditEventDelta("apocalypse_triggered", now_ms, 0, ax, ay, a_oid))
            for victim in list(self._entities.all_entities()):
                dead_sid = settle_player_death(
                    victim,
                    death_reason="apocalypse",
                    entities=self._entities,
                    grid=self._grid,
                    timing_wheel=self._timing_wheel,
                    transition_index=self._transition_index,
                    world_bundle=self._world_bundle,
                    epoch_seconds=self._epoch_seconds,
                    grave_object_id=self._lineage.grave_object_id,
                    now_ms=now_ms,
                    schedule_tile_fn=lambda x, y, oid, ts: self.schedule_tile_with_decay(
                        x, y, oid, now_ms=ts
                    ),
                    remove_session_fn=self.remove_player_session,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                    phys_events=extra_events,
                    per_session=per_session,
                    bond_count_fn=self._social.bond_count,
                    on_death_fn=_on_death,
                    ensure_chunk_fn=_ensure_chunk,
                    write_grave_metadata_fn=lambda gx, gy, text: self._advanced.write_metadata(
                        self._grid, gx, gy, text, world_objects=self._world_bundle.objects
                    ),
                )
                if dead_sid is not None:
                    apocalypse_disconnect_sids.append(dead_sid)
                entity_dirty = True

        suicide_disconnect_sids: list[int] = []
        for s_eid in suicide_eids:
            s_ent = self._entities.get_by_entity_id(s_eid)
            if s_ent is None:
                continue
            dead_sid = settle_player_death(
                s_ent,
                death_reason="suicide",
                entities=self._entities,
                grid=self._grid,
                timing_wheel=self._timing_wheel,
                transition_index=self._transition_index,
                world_bundle=self._world_bundle,
                epoch_seconds=self._epoch_seconds,
                grave_object_id=self._lineage.grave_object_id,
                now_ms=now_ms,
                schedule_tile_fn=lambda x, y, oid, ts: self.schedule_tile_with_decay(
                    x, y, oid, now_ms=ts
                ),
                remove_session_fn=self.remove_player_session,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
                phys_events=extra_events,
                per_session=per_session,
                bond_count_fn=self._social.bond_count,
                on_death_fn=_on_death,
                ensure_chunk_fn=_ensure_chunk,
                write_grave_metadata_fn=lambda gx, gy, text: self._advanced.write_metadata(
                    self._grid, gx, gy, text, world_objects=self._world_bundle.objects
                ),
            )
            if dead_sid is not None:
                suicide_disconnect_sids.append(dead_sid)
            entity_dirty = True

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
            edible_canonical_ids=self._edible_canonical_ids,
            ensure_chunk_fn=_ensure_chunk,
            write_grave_metadata_fn=lambda gx, gy, text: self._advanced.write_metadata(
                self._grid, gx, gy, text, world_objects=self._world_bundle.objects
            ),
        )
        awaken_dirty = check_soul_awakening(self._entities, per_session)
        speed_dirty = self._sync_entity_effective_speeds(
            self._social.compute_speed_bonuses(self._entities)
        )
        if sa_dirty or phys_dirty or awaken_dirty or speed_dirty:
            entity_dirty = True
        replaced_sids = tuple(self._pending_replaced_sids)
        self._pending_replaced_sids.clear()
        all_disconnects = (
            *apocalypse_disconnect_sids,
            *suicide_disconnect_sids,
            *disconnect_sids,
            *(s for s in kicked_sids if s > 0),
            *replaced_sids,
        )

        removed_ids = tuple(self._pending_removed_eids)
        self._pending_removed_eids.clear()

        if self._tick_count % CHUNK_UNLOAD_CHECK_INTERVAL_TICKS == 0:
            self._evict_cold_chunks(now_ms)
        self._flush_dirty_chunks()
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
            now_ms=now_ms,
            ensure_chunk_fn=lambda cc: self._ensure_chunk_loaded(cc, now_ms),
            fresh_gens_budget=max(
                0, MAX_FRESH_CHUNK_GENS_PER_TICK - self._fresh_chunks_generated_this_tick
            ),
        )
