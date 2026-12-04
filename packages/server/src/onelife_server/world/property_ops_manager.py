"""PropertyManager: claims, bounded BFS enclosure checks, access control, and persistence."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
from typing import Protocol

from onelife_schema import RoleLevel, ServerObjectDef

from onelife_server.persistence.sqlite_writer import PropertyClaimRow
from onelife_server.world.chunk_grid import ChunkGrid, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.property_ops_chat import TickPropertyGuard
from onelife_server.world.property_ops_lifecycle import (
    handle_owner_death_claims,
    release_nearby_property_claims,
    trust_player_claims,
    untrust_player_claims,
)
from onelife_server.world.property_ops_models import (
    DEFAULT_HEIRLESS_GRACE_MS,
    DEFAULT_RENEWED_TTL_MS,
    DEFAULT_SHAKY_TTL_MS,
    ENCLOSURE_CACHE_TTL_MS,
    MAX_ENCLOSURE_CACHE_ENTRIES,
    MAX_ENCLOSURE_RADIUS,
    MAX_ENCLOSURE_TILES,
    PropertyRecord,
    is_active_property_object,
    is_renewed_property_object,
    is_temporary_property_object,
    player_display_name,
    resolve_player_account_id,
)


class PropertyTileOverlay(Protocol):
    """Minimal read-only tile lookup overlay for same-tick local_tiles views."""

    def get_loaded_object_id(self, x: int, y: int) -> int | None: ...


def _read_loaded_object_id(grid: ChunkGrid | PropertyTileOverlay, x: int, y: int) -> int | None:
    if isinstance(grid, ChunkGrid):
        cc, _ = world_to_chunk(x, y)
        if not grid.has_chunk(cc):
            return None
        return grid.get_tile(x, y).object_id
    return grid.get_loaded_object_id(x, y)


class PropertyManager:
    """Manages property fence/gate/box claims, bounded BFS enclosure checks, and persistence."""

    def __init__(self) -> None:
        self._claims: dict[tuple[int, int], PropertyRecord] = {}
        self._cache_generation: int = 0
        self._enclosure_cache: dict[tuple[int, int], tuple[int, int, tuple[int, int] | None]] = {}
        self._upsert_fn: Callable[[PropertyClaimRow], None] | None = None
        self._delete_fn: Callable[[int, int], None] | None = None

    def bind_persistence(
        self,
        *,
        upsert_fn: Callable[[PropertyClaimRow], None] | None,
        delete_fn: Callable[[int, int], None] | None,
    ) -> None:
        self._upsert_fn = upsert_fn
        self._delete_fn = delete_fn

    def load_persisted(self, rows: list[PropertyClaimRow]) -> None:
        self._claims.clear()
        for row in rows:
            rec = PropertyRecord.from_row(row)
            self._claims[(rec.x, rec.y)] = rec
        self.invalidate_cache()

    def invalidate_cache(self) -> None:
        self._cache_generation += 1
        self._enclosure_cache.clear()

    def claim_count(self) -> int:
        return len(self._claims)

    def get_record(self, x: int, y: int) -> PropertyRecord | None:
        return self._claims.get((x, y))

    def all_records(self) -> list[PropertyRecord]:
        return list(self._claims.values())

    def _persist_upsert(self, rec: PropertyRecord) -> None:
        if self._upsert_fn is not None:
            self._upsert_fn(rec.to_row())

    def _persist_delete(self, x: int, y: int) -> None:
        if self._delete_fn is not None:
            self._delete_fn(x, y)

    def get_active_record(
        self,
        x: int,
        y: int,
        *,
        now_ms: int = 0,
        grid: ChunkGrid | PropertyTileOverlay | None = None,
        world_objects: Mapping[int, ServerObjectDef] | None = None,
    ) -> PropertyRecord | None:
        """Return active, non-expired, non-degraded PropertyRecord at `(x, y)` or None."""
        rec = self._claims.get((x, y))
        if rec is None:
            return None
        if now_ms > 0 and rec.is_expired(now_ms):
            return None
        if grid is not None:
            oid = _read_loaded_object_id(grid, x, y)
            if oid is None:
                return rec
            obj = world_objects.get(oid) if world_objects is not None else None
            if not is_active_property_object(oid, obj):
                return None
        return rec

    def claim_tile(
        self,
        x: int,
        y: int,
        owner: PlayerEntity,
        *,
        object_id: int,
        old_oid: int | None = None,
        world_objects: Mapping[int, ServerObjectDef] | None = None,
        now_ms: int = 0,
        expires_ms: int | None = None,
    ) -> PropertyRecord:
        """Bind or update ownership of an active property tile at `(x, y)`."""
        obj = world_objects.get(object_id) if world_objects is not None else None
        if expires_ms is not None:
            resolved_expires = max(0, expires_ms)
        elif is_temporary_property_object(object_id, obj):
            resolved_expires = now_ms + DEFAULT_SHAKY_TTL_MS
        elif is_renewed_property_object(object_id, obj):
            resolved_expires = now_ms + DEFAULT_RENEWED_TTL_MS
        else:
            resolved_expires = 0

        existing = self._claims.get((x, y))
        if existing is not None and not (now_ms > 0 and existing.is_expired(now_ms)):
            # Preserve existing owner & trusted list on state transitions (e.g., gate toggle/renew)
            if is_renewed_property_object(object_id, obj):
                existing.expires_ms = resolved_expires
            elif is_temporary_property_object(object_id, obj):
                shaky_exp = now_ms + DEFAULT_SHAKY_TTL_MS
                if existing.expires_ms <= 0 or existing.expires_ms > shaky_exp:
                    existing.expires_ms = shaky_exp
            elif expires_ms is not None:
                existing.expires_ms = resolved_expires
            elif old_oid is not None:
                old_obj = world_objects.get(old_oid) if world_objects is not None else None
                if is_temporary_property_object(old_oid, old_obj):
                    existing.expires_ms = 0
            self.invalidate_cache()
            self._persist_upsert(existing)
            return existing

        acc_id = resolve_player_account_id(owner)
        rec = PropertyRecord(
            x=x,
            y=y,
            owner_account_id=acc_id,
            owner_entity_id=owner.entity_id,
            owner_lineage_id=owner.lineage_eve_id,
            owner_name=player_display_name(owner),
            created_ms=now_ms,
            expires_ms=resolved_expires,
        )
        # Inherit trusted sets from any existing active claim of the same owner for consistency
        o_key = rec.owner_key()
        for other in self._claims.values():
            if other.owner_key() == o_key and not (now_ms > 0 and other.is_expired(now_ms)):
                rec.trusted_account_ids.update(other.trusted_account_ids)
                rec.trusted_entity_ids.update(other.trusted_entity_ids)
                break
        self._claims[(x, y)] = rec
        self.invalidate_cache()
        self._persist_upsert(rec)
        return rec

    def remove_claim(self, x: int, y: int) -> bool:
        """Delete claim at `(x, y)` if present and invalidate enclosure cache."""
        removed = self._claims.pop((x, y), None)
        if removed is None:
            return False
        self.invalidate_cache()
        self._persist_delete(x, y)
        return True

    def on_tile_changed(
        self,
        x: int,
        y: int,
        *,
        old_oid: int,
        new_oid: int,
        actor: PlayerEntity | None,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
    ) -> None:
        """Synchronize property claims after a player-triggered tile object change."""
        new_obj = world_objects.get(new_oid) if new_oid > 0 else None
        if is_active_property_object(new_oid, new_obj):
            if actor is not None:
                self.claim_tile(
                    x,
                    y,
                    actor,
                    object_id=new_oid,
                    old_oid=old_oid,
                    world_objects=world_objects,
                    now_ms=now_ms,
                )
            elif (x, y) in self._claims:
                self.invalidate_cache()
            return
        if (x, y) in self._claims:
            self.remove_claim(x, y)
        elif old_oid != new_oid:
            old_obj = world_objects.get(old_oid) if old_oid > 0 else None
            if is_active_property_object(old_oid, old_obj):
                self.invalidate_cache()

    def on_tile_decayed(
        self,
        x: int,
        y: int,
        *,
        old_oid: int,
        new_oid: int,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
    ) -> None:
        """Release or update property claim when a tile auto-decays."""
        rec = self._claims.get((x, y))
        new_obj = world_objects.get(new_oid) if new_oid > 0 else None
        if not is_active_property_object(new_oid, new_obj):
            if rec is not None:
                self.remove_claim(x, y)
            elif old_oid != new_oid:
                old_obj = world_objects.get(old_oid) if old_oid > 0 else None
                if is_active_property_object(old_oid, old_obj):
                    self.invalidate_cache()
            return
        if rec is not None and is_temporary_property_object(new_oid, new_obj):
            shaky_exp = now_ms + DEFAULT_SHAKY_TTL_MS
            if rec.expires_ms <= 0 or rec.expires_ms > shaky_exp:
                rec.expires_ms = shaky_exp
                self._persist_upsert(rec)
            self.invalidate_cache()

    def is_owner(self, rec: PropertyRecord, actor: PlayerEntity) -> bool:
        actor_acc = resolve_player_account_id(actor)
        if rec.owner_account_id and actor_acc and rec.owner_account_id == actor_acc:
            return True
        return rec.owner_entity_id > 0 and actor.entity_id == rec.owner_entity_id

    def is_authorized(
        self,
        rec: PropertyRecord,
        actor: PlayerEntity,
        *,
        now_ms: int = 0,
    ) -> bool:
        """Check whether `actor` can pass/operate property governed by `rec`."""
        if now_ms > 0 and rec.is_expired(now_ms):
            return True
        if actor.role == RoleLevel.ADMIN:
            return True
        if self.is_owner(rec, actor):
            return True
        actor_acc = resolve_player_account_id(actor)
        if actor_acc and actor_acc in rec.trusted_account_ids:
            return True
        if actor.entity_id in rec.trusted_entity_ids:
            return True
        # Direct lineage (direct descendant or lineage founder)
        if rec.owner_entity_id > 0 and (
            actor.mother_entity_id == rec.owner_entity_id
            or rec.owner_entity_id in actor.ancestor_ids
        ):
            return True
        if rec.owner_lineage_id > 0 and actor.entity_id == rec.owner_lineage_id:
            return True
        return False

    def find_enclosing_record(
        self,
        x: int,
        y: int,
        grid: ChunkGrid | PropertyTileOverlay,
        world_objects: Mapping[int, ServerObjectDef],
        *,
        now_ms: int = 0,
        use_cache: bool = True,
    ) -> PropertyRecord | None:
        """Bounded BFS checking if `(x, y)` lies inside one owner's closed property ring."""
        if not self._claims:
            return None
        # If `(x, y)` itself is an active boundary tile, it is not an interior tile
        if self.get_active_record(x, y, now_ms=now_ms, grid=grid, world_objects=world_objects):
            return None

        if use_cache:
            cached = self._enclosure_cache.get((x, y))
            if cached is not None:
                c_gen, c_ms, rep_coord = cached
                ttl_ok = now_ms <= 0 or c_ms <= 0 or (0 <= (now_ms - c_ms) < ENCLOSURE_CACHE_TTL_MS)
                if c_gen == self._cache_generation and ttl_ok:
                    if rep_coord is None:
                        return None
                    return self.get_active_record(
                        rep_coord[0],
                        rep_coord[1],
                        now_ms=now_ms,
                        grid=grid,
                        world_objects=world_objects,
                    )

        min_x, max_x = x - MAX_ENCLOSURE_RADIUS, x + MAX_ENCLOSURE_RADIUS
        min_y, max_y = y - MAX_ENCLOSURE_RADIUS, y + MAX_ENCLOSURE_RADIUS
        visited: set[tuple[int, int]] = {(x, y)}
        queue: deque[tuple[int, int]] = deque([(x, y)])
        enclosing_owner_key: str | None = None
        rep_boundary: tuple[int, int] | None = None
        escaped = False
        saw_unloaded_chunk = _read_loaded_object_id(grid, x, y) is None

        while queue:
            cx, cy = queue.popleft()
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = cx + dx, cy + dy
                if nx < min_x or nx > max_x or ny < min_y or ny > max_y:
                    escaped = True
                    break
                if (nx, ny) in visited:
                    continue
                if _read_loaded_object_id(grid, nx, ny) is None:
                    saw_unloaded_chunk = True
                brec = self.get_active_record(
                    nx, ny, now_ms=now_ms, grid=grid, world_objects=world_objects
                )
                if brec is not None:
                    bkey = brec.owner_key()
                    if enclosing_owner_key is None:
                        enclosing_owner_key = bkey
                        rep_boundary = (nx, ny)
                    elif bkey != enclosing_owner_key:
                        escaped = True
                        break
                    continue
                visited.add((nx, ny))
                if len(visited) > MAX_ENCLOSURE_TILES:
                    escaped = True
                    break
                queue.append((nx, ny))
            if escaped:
                break

        if use_cache and len(self._enclosure_cache) >= MAX_ENCLOSURE_CACHE_ENTRIES:
            self._enclosure_cache.clear()

        if escaped or rep_boundary is None:
            if use_cache and not saw_unloaded_chunk:
                self._enclosure_cache[(x, y)] = (self._cache_generation, now_ms, None)
            return None

        if use_cache and not saw_unloaded_chunk:
            for vx, vy in visited:
                self._enclosure_cache[(vx, vy)] = (self._cache_generation, now_ms, rep_boundary)
        return self._claims.get(rep_boundary)

    def get_effective_protection(
        self,
        x: int,
        y: int,
        grid: ChunkGrid,
        world_objects: Mapping[int, ServerObjectDef],
        *,
        now_ms: int = 0,
    ) -> tuple[PropertyRecord | None, bool]:
        """Return `(governing_record, is_enclosed_interior)` for tile `(x, y)`."""
        direct = self.get_active_record(x, y, now_ms=now_ms, grid=grid, world_objects=world_objects)
        if direct is not None:
            return direct, False
        enclosed = self.find_enclosing_record(x, y, grid, world_objects, now_ms=now_ms)
        if enclosed is not None:
            return enclosed, True
        return None, False

    def handle_owner_death(
        self,
        dead: PlayerEntity,
        entities: EntityTable,
        *,
        now_ms: int,
        per_session: dict[int, list[bytes]] | None = None,
        grace_ms: int = DEFAULT_HEIRLESS_GRACE_MS,
    ) -> PlayerEntity | None:
        """Transfer dead owner's claims to a living heir, or start heirless grace expiry."""
        return handle_owner_death_claims(
            self._claims,
            dead,
            entities,
            is_owner_fn=self.is_owner,
            persist_upsert_fn=self._persist_upsert,
            invalidate_cache_fn=self.invalidate_cache,
            now_ms=now_ms,
            per_session=per_session,
            grace_ms=grace_ms,
        )

    def trust_player(
        self, owner: PlayerEntity, target: PlayerEntity, *, now_ms: int
    ) -> tuple[bool, int]:
        """Grant `target` access to all active claims owned by `owner`."""
        return trust_player_claims(
            self._claims,
            owner,
            target,
            is_owner_fn=self.is_owner,
            persist_upsert_fn=self._persist_upsert,
            now_ms=now_ms,
        )

    def untrust_player(
        self, owner: PlayerEntity, target: PlayerEntity, *, now_ms: int
    ) -> tuple[bool, int]:
        """Revoke `target` access from all active claims owned by `owner`."""
        return untrust_player_claims(
            self._claims,
            owner,
            target,
            is_owner_fn=self.is_owner,
            persist_upsert_fn=self._persist_upsert,
            now_ms=now_ms,
        )

    def release_nearby_property(
        self,
        actor: PlayerEntity,
        grid: ChunkGrid,
        world_objects: Mapping[int, ServerObjectDef],
        *,
        now_ms: int,
    ) -> int:
        """Release connected property tiles owned by `actor` (or any if ADMIN) near actor."""
        return release_nearby_property_claims(
            self._claims,
            actor,
            grid,
            world_objects,
            get_active_record_fn=self.get_active_record,
            find_enclosing_record_fn=self.find_enclosing_record,
            is_owner_fn=self.is_owner,
            remove_claim_fn=self.remove_claim,
            now_ms=now_ms,
        )

    def build_step_guard(
        self,
        *,
        entities: EntityTable,
        grid: ChunkGrid,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
    ) -> TickPropertyGuard:
        """Create a lightweight read-only guard bound to this tick's state for step_kernel."""
        return TickPropertyGuard(
            manager=self,
            entities=entities,
            grid=grid,
            world_objects=world_objects,
            now_ms=now_ms,
        )
