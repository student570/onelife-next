"""PropertyManager: claims, bounded BFS enclosure checks, access control, and persistence."""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable, Mapping
from typing import Protocol

import msgspec
from onelife_schema import ServerObjectDef

from onelife_server.persistence.sqlite_writer import PropertyClaimRow
from onelife_server.world import property_ops_lifecycle as _lc
from onelife_server.world import property_ops_models as _m
from onelife_server.world.chunk_grid import ChunkGrid, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.property_ops_chat import TickPropertyGuard
from onelife_server.world.property_ops_models import PropertyRecord


class PropertyTileOverlay(Protocol):
    """Minimal read-only tile lookup overlay for same-tick local_tiles views."""

    def get_loaded_object_id(self, x: int, y: int) -> int | None: ...


def _read_loaded_object_id(grid: ChunkGrid | PropertyTileOverlay, x: int, y: int) -> int | None:
    if isinstance(grid, ChunkGrid):
        cc, _ = world_to_chunk(x, y)
        return grid.get_tile(x, y).object_id if grid.has_chunk(cc) else None
    return grid.get_loaded_object_id(x, y)


class PropertyManager:
    """Manages property fence/gate/box claims, bounded BFS enclosure checks, and persistence."""

    def __init__(self) -> None:
        self._claims: dict[tuple[int, int], PropertyRecord] = {}
        self._cache_generation: int = 0
        self._enclosure_cache: dict[tuple[int, int], tuple[int, int, tuple[int, int] | None]] = {}
        self._entity_ancestors: dict[int, tuple[int, ...]] = {}
        self._entities_ref: EntityTable | None = None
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

    def load_persisted(self, rows: list[PropertyClaimRow], *, now_ms: int = 0) -> None:
        self._claims, self._entity_ancestors = _lc.load_persisted_claims(rows)
        if now_ms > 0:
            self.prune_expired(now_ms)
        self.invalidate_cache()

    def prune_expired(self, now_ms: int) -> int:
        return _lc.prune_expired_claims(
            self._claims, now_ms, self._persist_delete, self.invalidate_cache
        )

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
            anc = self._entity_ancestors.get(rec.owner_entity_id, ())
            self._upsert_fn(
                msgspec.structs.replace(rec.to_row(), owner_ancestor_ids_json=json.dumps(list(anc)))
            )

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
        rec = self._claims.get((x, y))
        if rec is None or (now_ms > 0 and rec.is_expired(now_ms)):
            return None
        if grid is not None and (oid := _read_loaded_object_id(grid, x, y)) is not None:
            obj = world_objects.get(oid) if world_objects is not None else None
            if not _m.is_active_property_object(oid, obj):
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
        grid: ChunkGrid | PropertyTileOverlay | None = None,
    ) -> PropertyRecord:
        obj = world_objects.get(object_id) if world_objects is not None else None
        resolved_expires = _lc.resolve_claim_expiry(
            object_id, obj, now_ms=now_ms, expires_ms=expires_ms
        )
        existing = self._claims.get((x, y))
        if existing is not None and not (now_ms > 0 and existing.is_expired(now_ms)):
            _lc.update_existing_claim_expiry(
                existing,
                object_id=object_id,
                obj=obj,
                old_oid=old_oid,
                world_objects=world_objects,
                now_ms=now_ms,
                expires_ms=expires_ms,
                resolved_expires=resolved_expires,
            )
            self.invalidate_cache()
            self._persist_upsert(existing)
            return existing

        enc = self.find_enclosing_record(x, y, grid, world_objects, now_ms=now_ms, use_cache=False)
        if enc is None:
            enc = _lc.find_authorized_neighbor_record(
                x,
                y,
                owner,
                grid,
                world_objects,
                now_ms=now_ms,
                get_active_record_fn=self.get_active_record,
                is_owner_fn=self.is_owner,
                is_authorized_fn=self.is_authorized,
            )
        if enc is not None and not self.is_owner(enc, owner):
            rec = _m.build_inherited_claim_record(
                x, y, enc, now_ms=now_ms, resolved_expires=resolved_expires
            )
        else:
            self._entity_ancestors[owner.entity_id] = _lc.collect_entity_ancestors(owner)
            rec = _m.build_owner_claim_record(
                x, y, owner, self._claims, now_ms=now_ms, resolved_expires=resolved_expires
            )
        self._claims[(x, y)] = rec
        self.invalidate_cache()
        self._persist_upsert(rec)
        return rec

    def remove_claim(self, x: int, y: int) -> bool:
        if self._claims.pop((x, y), None) is None:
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
        grid: ChunkGrid | PropertyTileOverlay | None = None,
    ) -> None:
        new_obj = world_objects.get(new_oid) if new_oid > 0 else None
        if _m.is_active_property_object(new_oid, new_obj):
            if actor is not None:
                self.claim_tile(
                    x,
                    y,
                    actor,
                    object_id=new_oid,
                    old_oid=old_oid,
                    world_objects=world_objects,
                    now_ms=now_ms,
                    grid=grid,
                )
            elif (x, y) in self._claims:
                self.invalidate_cache()
            return
        if (x, y) in self._claims:
            self.remove_claim(x, y)
        elif old_oid != new_oid:
            old_obj = world_objects.get(old_oid) if old_oid > 0 else None
            if _m.is_active_property_object(old_oid, old_obj):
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
        rec = self._claims.get((x, y))
        new_obj = world_objects.get(new_oid) if new_oid > 0 else None
        if not _m.is_active_property_object(new_oid, new_obj):
            if rec is not None:
                self.remove_claim(x, y)
            elif old_oid != new_oid:
                old_obj = world_objects.get(old_oid) if old_oid > 0 else None
                if _m.is_active_property_object(old_oid, old_obj):
                    self.invalidate_cache()
            return
        if rec is not None and _m.is_temporary_property_object(new_oid, new_obj):
            shaky_exp = now_ms + _m.DEFAULT_SHAKY_TTL_MS
            if rec.expires_ms <= 0 or rec.expires_ms > shaky_exp:
                rec.expires_ms, rec.grace_expiry = shaky_exp, False
                self._persist_upsert(rec)
            self.invalidate_cache()

    def is_owner(self, rec: PropertyRecord, actor: PlayerEntity) -> bool:
        acc = _m.resolve_player_account_id(actor)
        return (bool(rec.owner_account_id and acc and rec.owner_account_id == acc)) or (
            rec.owner_entity_id > 0 and actor.entity_id == rec.owner_entity_id
        )

    def is_authorized(
        self,
        rec: PropertyRecord,
        actor: PlayerEntity,
        *,
        now_ms: int = 0,
        entities: EntityTable | None = None,
    ) -> bool:
        return _lc.is_record_authorized(
            rec,
            actor,
            is_owner_fn=self.is_owner,
            entity_ancestors=self._entity_ancestors,
            now_ms=now_ms,
            entities=entities if entities is not None else self._entities_ref,
        )

    def _bfs_enclosure(
        self,
        x: int,
        y: int,
        grid: ChunkGrid | PropertyTileOverlay | None,
        world_objects: Mapping[int, ServerObjectDef] | None,
        *,
        now_ms: int,
        only_owner_key: str | None = None,
    ) -> tuple[bool, set[tuple[int, int]], dict[str, tuple[int, int]], bool]:
        r = _m.MAX_ENCLOSURE_RADIUS
        min_x, max_x, min_y, max_y = x - r, x + r, y - r, y + r
        visited: set[tuple[int, int]] = {(x, y)}
        queue: deque[tuple[int, int]] = deque([(x, y)])
        owners: dict[str, tuple[int, int]] = {}
        saw_unloaded = grid is None or _read_loaded_object_id(grid, x, y) is None
        while queue:
            cx, cy = queue.popleft()
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = cx + dx, cy + dy
                if nx < min_x or nx > max_x or ny < min_y or ny > max_y:
                    return True, visited, owners, saw_unloaded
                if (nx, ny) in visited:
                    continue
                if grid is not None and _read_loaded_object_id(grid, nx, ny) is None:
                    saw_unloaded = True
                brec = self.get_active_record(
                    nx, ny, now_ms=now_ms, grid=grid, world_objects=world_objects
                )
                if brec is not None:
                    bkey = brec.owner_key()
                    if only_owner_key is None or bkey == only_owner_key:
                        owners.setdefault(bkey, (nx, ny))
                        continue
                visited.add((nx, ny))
                if len(visited) > _m.MAX_ENCLOSURE_TILES:
                    return True, visited, owners, saw_unloaded
                queue.append((nx, ny))
        return False, visited, owners, saw_unloaded

    def find_enclosing_record(
        self,
        x: int,
        y: int,
        grid: ChunkGrid | PropertyTileOverlay | None,
        world_objects: Mapping[int, ServerObjectDef] | None,
        *,
        now_ms: int = 0,
        use_cache: bool = True,
    ) -> PropertyRecord | None:
        if not self._claims or self.get_active_record(
            x, y, now_ms=now_ms, grid=grid, world_objects=world_objects
        ):
            return None
        if use_cache and grid is not None and (cached := self._enclosure_cache.get((x, y))):
            c_gen, c_ms, rep_coord = cached
            ttl_ok = now_ms <= 0 or c_ms <= 0 or (0 <= (now_ms - c_ms) < _m.ENCLOSURE_CACHE_TTL_MS)
            if c_gen == self._cache_generation and ttl_ok:
                return (
                    None
                    if rep_coord is None
                    else self.get_active_record(
                        *rep_coord, now_ms=now_ms, grid=grid, world_objects=world_objects
                    )
                )

        escaped, visited, owners, saw_unloaded = self._bfs_enclosure(
            x, y, grid, world_objects, now_ms=now_ms
        )
        rep_boundary: tuple[int, int] | None = None
        multi_owner = len(owners) > 1
        if not escaped and len(owners) == 1:
            rep_boundary = next(iter(owners.values()))
        elif not escaped and multi_owner:
            best_size: int | None = None
            for okey, coord in owners.items():
                sub_esc, sub_vis, sub_owners, sub_unloaded = self._bfs_enclosure(
                    x, y, grid, world_objects, now_ms=now_ms, only_owner_key=okey
                )
                saw_unloaded = saw_unloaded or sub_unloaded
                if not sub_esc and okey in sub_owners:
                    if best_size is None or len(sub_vis) < best_size:
                        best_size, rep_boundary = len(sub_vis), coord

        if use_cache and len(self._enclosure_cache) >= _m.MAX_ENCLOSURE_CACHE_ENTRIES:
            self._enclosure_cache.clear()
        if rep_boundary is None:
            if use_cache and not saw_unloaded:
                self._enclosure_cache[(x, y)] = (self._cache_generation, now_ms, None)
            return None
        if use_cache and not saw_unloaded:
            for vx, vy in ((x, y),) if multi_owner else visited:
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
        if direct := self.get_active_record(
            x, y, now_ms=now_ms, grid=grid, world_objects=world_objects
        ):
            return direct, False
        enc = self.find_enclosing_record(x, y, grid, world_objects, now_ms=now_ms)
        return (enc, True) if enc is not None else (None, False)

    def handle_owner_death(
        self,
        dead: PlayerEntity,
        entities: EntityTable,
        *,
        now_ms: int,
        per_session: dict[int, list[bytes]] | None = None,
        grace_ms: int = _m.DEFAULT_HEIRLESS_GRACE_MS,
        is_disconnect_timeout: bool = False,
    ) -> PlayerEntity | None:
        self._entities_ref = entities
        return _lc.handle_owner_death_claims(
            self._claims,
            dead,
            entities,
            is_owner_fn=self.is_owner,
            persist_upsert_fn=self._persist_upsert,
            invalidate_cache_fn=self.invalidate_cache,
            now_ms=now_ms,
            per_session=per_session,
            grace_ms=grace_ms,
            entity_ancestors=self._entity_ancestors,
            is_disconnect_timeout=is_disconnect_timeout,
        )

    def clear_account_grace_expiry(
        self,
        actor: PlayerEntity,
        *,
        now_ms: int,
        grid: ChunkGrid | None = None,
        world_objects: Mapping[int, ServerObjectDef] | None = None,
    ) -> int:
        return _lc.clear_account_grace_expiry(
            self._claims,
            _m.resolve_player_account_id(actor),
            now_ms=now_ms,
            persist_upsert_fn=self._persist_upsert,
            invalidate_cache_fn=self.invalidate_cache,
            grid=grid,
            world_objects=world_objects,
        )

    def trust_player(
        self, owner: PlayerEntity, target: PlayerEntity, *, now_ms: int
    ) -> tuple[bool, int]:
        return _lc.trust_player_claims(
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
        return _lc.untrust_player_claims(
            self._claims,
            owner,
            target,
            is_owner_fn=self.is_owner,
            persist_upsert_fn=self._persist_upsert,
            now_ms=now_ms,
        )

    def untrust_by_query(
        self, owner: PlayerEntity, query: str, *, now_ms: int
    ) -> tuple[bool, int, str]:
        return _lc.untrust_by_query_claims(
            self._claims,
            owner,
            query,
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
        return _lc.release_nearby_property_claims(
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
        self._entities_ref = entities
        return TickPropertyGuard(
            manager=self, entities=entities, grid=grid, world_objects=world_objects, now_ms=now_ms
        )
