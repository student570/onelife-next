"""Property Fence Ownership System: v437 classification, BFS enclosure, access & commands."""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ChatEvent, RoleLevel, ServerObjectDef

from onelife_server.persistence.sqlite_writer import PropertyClaimRow
from onelife_server.world.chunk_grid import ChunkGrid
from onelife_server.world.entities import EntityTable, PlayerEntity

if TYPE_CHECKING:
    from onelife_server.core.step_kernel import TileSnapshot

# --- Real OneLifeData7 v437 Property Fence Object ID Sets ---
PROPOSED_FENCE_IDS: frozenset[int] = frozenset({2965, 2968, 2972})
PROPOSED_GATE_IDS: frozenset[int] = frozenset({2966})
APPROVED_FENCE_IDS: frozenset[int] = frozenset({2970, 2971, 2973})
APPROVED_GATE_IDS: frozenset[int] = frozenset({2974})
SOLID_FENCE_IDS: frozenset[int] = frozenset({2959, 2960, 2961})
SOLID_GATE_IDS: frozenset[int] = frozenset({2962, 2963})
SOLID_BOX_IDS: frozenset[int] = frozenset({3148, 3151, 3152})
SHAKY_FENCE_IDS: frozenset[int] = frozenset({2982, 2985, 2986})
SHAKY_GATE_IDS: frozenset[int] = frozenset({2983, 2984})
SHAKY_BOX_IDS: frozenset[int] = frozenset({4025, 4026, 4027})
RENEWED_FENCE_IDS: frozenset[int] = frozenset({3093, 3095, 3096})
RENEWED_BOX_IDS: frozenset[int] = frozenset({3150, 3153, 3154})
RICKETY_PROPERTY_IDS: frozenset[int] = frozenset({2976, 2977, 2978, 3149, 3155, 3156})
REMOVAL_NOTICE_IDS: frozenset[int] = frozenset(range(3114, 3124))

PROPOSED_OR_APPROVED_IDS: frozenset[int] = (
    PROPOSED_FENCE_IDS | PROPOSED_GATE_IDS | APPROVED_FENCE_IDS | APPROVED_GATE_IDS
)
PROPERTY_GATE_IDS: frozenset[int] = SOLID_GATE_IDS | SHAKY_GATE_IDS
PROPERTY_BOX_IDS: frozenset[int] = SOLID_BOX_IDS | SHAKY_BOX_IDS | RENEWED_BOX_IDS
TEMPORARY_PROPERTY_IDS: frozenset[int] = SHAKY_FENCE_IDS | SHAKY_GATE_IDS | SHAKY_BOX_IDS
RENEWED_PROPERTY_IDS: frozenset[int] = RENEWED_FENCE_IDS | RENEWED_BOX_IDS
DEGRADED_PROPERTY_IDS: frozenset[int] = RICKETY_PROPERTY_IDS | REMOVAL_NOTICE_IDS
ACTIVE_PROPERTY_IDS: frozenset[int] = (
    SOLID_FENCE_IDS
    | SOLID_GATE_IDS
    | SOLID_BOX_IDS
    | SHAKY_FENCE_IDS
    | SHAKY_GATE_IDS
    | SHAKY_BOX_IDS
    | RENEWED_FENCE_IDS
    | RENEWED_BOX_IDS
)

# --- Enclosure BFS & Ownership Policy Constants ---
MAX_ENCLOSURE_TILES: int = 256
MAX_ENCLOSURE_RADIUS: int = 24
ENCLOSURE_CACHE_TTL_MS: int = 2_000
MAX_ENCLOSURE_CACHE_ENTRIES: int = 4_096
DEFAULT_SHAKY_TTL_MS: int = 3_600_000  # 1 hour for temporary/shaky property
DEFAULT_RENEWED_TTL_MS: int = 7 * 86_400_000  # 7 days for renewed property
DEFAULT_HEIRLESS_GRACE_MS: int = 600_000  # 10 minutes grace when owner dies without heir

_PROTECTED_TILE_ACTIONS: frozenset[str] = frozenset({"pickup", "swap", "put", "take", "use"})


def _obj_text(obj: ServerObjectDef | None) -> str:
    if obj is None:
        return ""
    return f"{obj.base_name} {obj.raw_description}".lower()


def is_degraded_property_object(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for rickety fences/boxes or unsigned/partial/removal notices."""
    if oid <= 0:
        return False
    if oid in DEGRADED_PROPERTY_IDS:
        return True
    text = _obj_text(obj)
    if not text:
        return False
    has_prop_noun = any(k in text for k in ("property", "fence", "gate", "notice"))
    if not has_prop_noun:
        return False
    return any(k in text for k in ("rickety", "removal notice", "unsigned", "partial"))


def is_pending_property_object(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for proposed/approved property fences or gates not yet finalized."""
    if oid <= 0:
        return False
    if oid in PROPOSED_OR_APPROVED_IDS:
        return True
    text = _obj_text(obj)
    if not text:
        return False
    has_prop_noun = "property" in text and ("fence" in text or "gate" in text)
    return has_prop_noun and ("proposed" in text or "approved" in text)


def is_property_gate(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for active owned/temp-owned property gates (v437 or synthetic)."""
    if oid <= 0 or is_degraded_property_object(oid, obj) or is_pending_property_object(oid, obj):
        return False
    if oid in PROPERTY_GATE_IDS:
        return True
    text = _obj_text(obj)
    if not text or "gate" not in text:
        return False
    return "property gate" in text or "+owned" in text or "+tempowned" in text


def is_property_box(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for active property fence boxes (v437 or synthetic)."""
    if oid <= 0 or is_degraded_property_object(oid, obj) or is_pending_property_object(oid, obj):
        return False
    if oid in PROPERTY_BOX_IDS:
        return True
    text = _obj_text(obj)
    return "property fence box" in text or ("property" in text and "box" in text)


def is_temporary_property_object(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for temporary/shaky property fences, gates, or boxes."""
    if oid <= 0 or is_degraded_property_object(oid, obj) or is_pending_property_object(oid, obj):
        return False
    if oid in TEMPORARY_PROPERTY_IDS:
        return True
    text = _obj_text(obj)
    return ("+tempowned" in text) or ("shaky" in text and "property" in text)


def is_renewed_property_object(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for renewed property fences or boxes."""
    if oid <= 0 or is_degraded_property_object(oid, obj) or is_pending_property_object(oid, obj):
        return False
    if oid in RENEWED_PROPERTY_IDS:
        return True
    text = _obj_text(obj)
    return "renewed" in text and "property" in text


def is_active_property_object(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for any active protected property fence, gate, or fence box."""
    if oid <= 0 or is_degraded_property_object(oid, obj) or is_pending_property_object(oid, obj):
        return False
    if oid in ACTIVE_PROPERTY_IDS:
        return True
    text = _obj_text(obj)
    if not text:
        return False
    return (
        "+owned" in text
        or "+tempowned" in text
        or "property fence" in text
        or "property gate" in text
    )


def resolve_player_account_id(ent: PlayerEntity) -> str:
    """Return canonical persistent account ID (soul_id > account_email > empty)."""
    if ent.soul_id and ent.soul_id.strip():
        return ent.soul_id.strip().lower()
    if ent.account_email and ent.account_email.strip():
        return ent.account_email.strip().lower()
    return ""


def _player_display_name(ent: PlayerEntity) -> str:
    return ent.character_name.upper()[:32] if ent.character_name else f"#{ent.entity_id}"


@dataclass
class PropertyRecord:
    """Ownership record for a single property fence, gate, or fence box tile."""

    x: int
    y: int
    owner_account_id: str
    owner_entity_id: int
    owner_lineage_id: int
    owner_name: str = ""
    trusted_account_ids: set[str] = field(default_factory=set)
    trusted_entity_ids: set[int] = field(default_factory=set)
    created_ms: int = 0
    expires_ms: int = 0

    def owner_key(self) -> str:
        """Canonical owner key unifying fences owned by the same account or entity."""
        if self.owner_account_id:
            return f"acc:{self.owner_account_id}"
        return f"eid:{self.owner_entity_id}"

    def is_expired(self, now_ms: int) -> bool:
        return self.expires_ms > 0 and now_ms >= self.expires_ms

    def to_row(self) -> PropertyClaimRow:
        return PropertyClaimRow(
            x=self.x,
            y=self.y,
            owner_account_id=self.owner_account_id,
            owner_entity_id=self.owner_entity_id,
            owner_lineage_id=self.owner_lineage_id,
            owner_name=self.owner_name,
            trusted_accounts_json=json.dumps(sorted(self.trusted_account_ids)),
            trusted_entities_json=json.dumps(sorted(self.trusted_entity_ids)),
            created_ms=self.created_ms,
            expires_ms=self.expires_ms,
        )

    @classmethod
    def from_row(cls, row: PropertyClaimRow) -> PropertyRecord:
        trusted_acc: set[str] = set()
        trusted_eid: set[int] = set()
        if row.trusted_accounts_json:
            try:
                parsed_acc = msgspec.json.decode(row.trusted_accounts_json, type=list[str])
                for acc_item in parsed_acc:
                    if acc_item.strip():
                        trusted_acc.add(acc_item.strip().lower())
            except msgspec.DecodeError:
                pass
        if row.trusted_entities_json:
            try:
                parsed_eid = msgspec.json.decode(row.trusted_entities_json, type=list[int])
                for eid_item in parsed_eid:
                    trusted_eid.add(eid_item)
            except msgspec.DecodeError:
                pass
        return cls(
            x=row.x,
            y=row.y,
            owner_account_id=row.owner_account_id.strip().lower(),
            owner_entity_id=row.owner_entity_id,
            owner_lineage_id=row.owner_lineage_id,
            owner_name=row.owner_name,
            trusted_account_ids=trusted_acc,
            trusted_entity_ids=trusted_eid,
            created_ms=row.created_ms,
            expires_ms=row.expires_ms,
        )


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
        grid: ChunkGrid | None = None,
        world_objects: Mapping[int, ServerObjectDef] | None = None,
    ) -> PropertyRecord | None:
        """Return active, non-expired, non-degraded PropertyRecord at `(x, y)` or None."""
        rec = self._claims.get((x, y))
        if rec is None:
            return None
        if now_ms > 0 and rec.is_expired(now_ms):
            return None
        if grid is not None:
            oid = grid.get_tile(x, y).object_id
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
                if existing.expires_ms <= 0:
                    existing.expires_ms = resolved_expires
            elif expires_ms is not None:
                existing.expires_ms = resolved_expires
            else:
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
            owner_name=_player_display_name(owner),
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
                    x, y, actor, object_id=new_oid, world_objects=world_objects, now_ms=now_ms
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
            if rec.expires_ms <= 0:
                rec.expires_ms = now_ms + DEFAULT_SHAKY_TTL_MS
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
        grid: ChunkGrid,
        world_objects: Mapping[int, ServerObjectDef],
        *,
        now_ms: int = 0,
    ) -> PropertyRecord | None:
        """Bounded BFS checking if `(x, y)` lies inside one owner's closed property ring."""
        if not self._claims:
            return None
        # If `(x, y)` itself is an active boundary tile, it is not an interior tile
        if self.get_active_record(x, y, now_ms=now_ms, grid=grid, world_objects=world_objects):
            return None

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

        while queue:
            cx, cy = queue.popleft()
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = cx + dx, cy + dy
                if nx < min_x or nx > max_x or ny < min_y or ny > max_y:
                    escaped = True
                    break
                if (nx, ny) in visited:
                    continue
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

        if len(self._enclosure_cache) >= MAX_ENCLOSURE_CACHE_ENTRIES:
            self._enclosure_cache.clear()

        if escaped or rep_boundary is None:
            self._enclosure_cache[(x, y)] = (self._cache_generation, now_ms, None)
            return None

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
        owned = [
            rec
            for rec in self._claims.values()
            if self.is_owner(rec, dead) and not rec.is_expired(now_ms)
        ]
        if not owned:
            return None

        # Candidate heirs: (0) direct child, (1) other descendant, (2) same bloodline
        candidates: list[tuple[int, int, PlayerEntity]] = []
        for cand in entities.all_entities():
            if cand.entity_id == dead.entity_id:
                continue
            if cand.mother_entity_id == dead.entity_id:
                candidates.append((0, cand.entity_id, cand))
            elif dead.entity_id in cand.ancestor_ids:
                candidates.append((1, cand.entity_id, cand))
            elif dead.lineage_eve_id > 0 and cand.lineage_eve_id == dead.lineage_eve_id:
                candidates.append((2, cand.entity_id, cand))

        if candidates:
            candidates.sort(key=lambda item: (item[0], item[1]))
            heir = candidates[0][2]
            heir_acc = resolve_player_account_id(heir)
            heir_name = _player_display_name(heir)
            for rec in owned:
                rec.owner_account_id = heir_acc
                rec.owner_entity_id = heir.entity_id
                rec.owner_lineage_id = heir.lineage_eve_id
                rec.owner_name = heir_name
                self._persist_upsert(rec)
            self.invalidate_cache()
            if per_session is not None and heir.session_id > 0:
                notice = ChatEvent(
                    speaker_entity_id=0,
                    speaker_name="SYSTEM",
                    text=(f"你继承了 {_player_display_name(dead)} 的 {len(owned)} 处领地所有权"),
                    is_system=True,
                )
                per_session.setdefault(heir.session_id, []).append(msgspec.msgpack.encode(notice))
            return heir

        # No living heir -> enter grace expiration window
        grace_deadline = now_ms + max(1, grace_ms)
        for rec in owned:
            if rec.expires_ms <= 0 or rec.expires_ms > grace_deadline:
                rec.expires_ms = grace_deadline
            self._persist_upsert(rec)
        self.invalidate_cache()
        return None

    def trust_player(
        self, owner: PlayerEntity, target: PlayerEntity, *, now_ms: int
    ) -> tuple[bool, int]:
        """Grant `target` access to all active claims owned by `owner`."""
        owned = [
            rec
            for rec in self._claims.values()
            if self.is_owner(rec, owner) and not rec.is_expired(now_ms)
        ]
        if not owned:
            return False, 0
        t_acc = resolve_player_account_id(target)
        for rec in owned:
            if t_acc:
                rec.trusted_account_ids.add(t_acc)
            rec.trusted_entity_ids.add(target.entity_id)
            self._persist_upsert(rec)
        return True, len(owned)

    def untrust_player(
        self, owner: PlayerEntity, target: PlayerEntity, *, now_ms: int
    ) -> tuple[bool, int]:
        """Revoke `target` access from all active claims owned by `owner`."""
        owned = [
            rec
            for rec in self._claims.values()
            if self.is_owner(rec, owner) and not rec.is_expired(now_ms)
        ]
        if not owned:
            return False, 0
        t_acc = resolve_player_account_id(target)
        changed = 0
        for rec in owned:
            removed = False
            if t_acc and t_acc in rec.trusted_account_ids:
                rec.trusted_account_ids.discard(t_acc)
                removed = True
            if target.entity_id in rec.trusted_entity_ids:
                rec.trusted_entity_ids.discard(target.entity_id)
                removed = True
            if removed:
                changed += 1
                self._persist_upsert(rec)
        return changed > 0, changed

    def release_nearby_property(
        self,
        actor: PlayerEntity,
        grid: ChunkGrid,
        world_objects: Mapping[int, ServerObjectDef],
        *,
        now_ms: int,
    ) -> int:
        """Release connected property tiles owned by `actor` (or any if ADMIN) near actor."""
        seed_coords: list[tuple[int, int]] = []
        for dy in (0, -1, 1):
            for dx in (0, -1, 1):
                cx, cy = actor.x + dx, actor.y + dy
                rec = self.get_active_record(
                    cx, cy, now_ms=now_ms, grid=grid, world_objects=world_objects
                )
                if rec is not None and (actor.role == RoleLevel.ADMIN or self.is_owner(rec, actor)):
                    seed_coords.append((cx, cy))

        if not seed_coords:
            enclosing = self.find_enclosing_record(
                actor.x, actor.y, grid, world_objects, now_ms=now_ms
            )
            if enclosing is not None and (
                actor.role == RoleLevel.ADMIN or self.is_owner(enclosing, actor)
            ):
                seed_coords.append((enclosing.x, enclosing.y))

        if not seed_coords:
            return 0

        target_owner_key = self._claims[seed_coords[0]].owner_key()
        to_release: set[tuple[int, int]] = set(seed_coords)
        queue: deque[tuple[int, int]] = deque(seed_coords)
        while queue and len(to_release) < MAX_ENCLOSURE_TILES:
            qx, qy = queue.popleft()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    nx, ny = qx + dx, qy + dy
                    if (nx, ny) in to_release:
                        continue
                    nrec = self._claims.get((nx, ny))
                    if nrec is not None and nrec.owner_key() == target_owner_key:
                        to_release.add((nx, ny))
                        queue.append((nx, ny))

        released = 0
        for rx, ry in to_release:
            if self.remove_claim(rx, ry):
                released += 1
        return released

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


class TickPropertyGuard:
    """Read-only per-tick property access guard passed into step_kernel & container_actions."""

    __slots__ = ("_entities", "_grid", "_manager", "_now_ms", "_world_objects")

    def __init__(
        self,
        *,
        manager: PropertyManager,
        entities: EntityTable,
        grid: ChunkGrid,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
    ) -> None:
        self._manager = manager
        self._entities = entities
        self._grid = grid
        self._world_objects = world_objects
        self._now_ms = now_ms

    def can_pass_gate(
        self,
        entity_id: int,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> bool | None:
        """Return True if authorized for owned gate, False if denied, None if not an owned gate."""
        if local_tiles is not None and (x, y) in local_tiles:
            oid = local_tiles[(x, y)].object_id
        else:
            oid = self._grid.get_tile(x, y).object_id
        obj = self._world_objects.get(oid) if oid > 0 else None
        if not is_property_gate(oid, obj):
            return None
        rec = self._manager.get_active_record(
            x, y, now_ms=self._now_ms, grid=self._grid, world_objects=self._world_objects
        )
        if rec is None:
            return None
        actor = self._entities.get_by_entity_id(entity_id)
        if actor is None:
            return False
        return self._manager.is_authorized(rec, actor, now_ms=self._now_ms)

    def check_tile_action(
        self,
        entity_id: int,
        action: str,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> str | None:
        """Return Chinese denial hint if action on `(x, y)` violates property ownership."""
        if action not in _PROTECTED_TILE_ACTIONS:
            return None
        if self._manager.claim_count() == 0:
            return None
        actor = self._entities.get_by_entity_id(entity_id)
        if actor is None:
            return None

        if local_tiles is not None and (x, y) in local_tiles:
            oid = local_tiles[(x, y)].object_id
        else:
            oid = self._grid.get_tile(x, y).object_id
        obj = self._world_objects.get(oid) if oid > 0 else None

        # 1. Direct property fence/gate/box protection
        direct = self._manager.get_active_record(
            x, y, now_ms=self._now_ms, grid=self._grid, world_objects=self._world_objects
        )
        if direct is not None:
            if self._manager.is_authorized(direct, actor, now_ms=self._now_ms):
                return None
            if is_property_gate(oid, obj):
                return "该领地大门归他人所有，你没有开关或通行权限"
            return "该领地设施受所有权保护，你没有操作权限"

        # 2. Enclosed interior protection
        enclosed = self._manager.find_enclosing_record(
            x, y, self._grid, self._world_objects, now_ms=self._now_ms
        )
        if enclosed is not None:
            if self._manager.is_authorized(enclosed, actor, now_ms=self._now_ms):
                return None
            return "该区域位于他人闭合领地内，你没有操作权限"
        return None


def _format_property_info(
    manager: PropertyManager,
    actor: PlayerEntity,
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    *,
    now_ms: int,
) -> str:
    """Format `/prop info` response for actor's tile or adjacent property."""
    target_rec: PropertyRecord | None = None
    is_enclosed = False

    # Prefer direct check on actor tile -> enclosed check -> adjacent fence tile
    direct, enclosed_flag = manager.get_effective_protection(
        actor.x, actor.y, grid, world_objects, now_ms=now_ms
    )
    if direct is not None:
        target_rec = direct
        is_enclosed = enclosed_flag
    else:
        for dy in (0, -1, 1):
            for dx in (0, -1, 1):
                if dx == 0 and dy == 0:
                    continue
                adj = manager.get_active_record(
                    actor.x + dx,
                    actor.y + dy,
                    now_ms=now_ms,
                    grid=grid,
                    world_objects=world_objects,
                )
                if adj is not None:
                    target_rec = adj
                    break
            if target_rec is not None:
                break

    if target_rec is None:
        return "当前位置及相邻格未检测到有效领地归属（闭合保护: 否）"

    owner_label = (
        target_rec.owner_name or target_rec.owner_account_id or f"#{target_rec.owner_entity_id}"
    )
    trusted_labels: list[str] = sorted(target_rec.trusted_account_ids) + [
        f"#{eid}" for eid in sorted(target_rec.trusted_entity_ids)
    ]
    trusted_str = "、".join(trusted_labels) if trusted_labels else "无"
    enclosed_str = "是" if is_enclosed else "否"
    auth_str = "有" if manager.is_authorized(target_rec, actor, now_ms=now_ms) else "无"
    if target_rec.expires_ms > 0:
        rem_sec = max(0, (target_rec.expires_ms - now_ms) // 1000)
        status_str = f"限时保护（剩余 {rem_sec} 秒）"
    else:
        status_str = "稳固保护"
    return (
        f"领地归属: {owner_label} | 状态: {status_str} | 闭合保护: {enclosed_str} "
        f"| 你的权限: {auth_str} | 已授权: {trusted_str}"
    )


def handle_property_chat(
    manager: PropertyManager,
    actor: PlayerEntity,
    txt: str,
    entities: EntityTable,
    grid: ChunkGrid,
    find_target_fn: Callable[[PlayerEntity, str, EntityTable], PlayerEntity | None],
    *,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int = 0,
    per_session: dict[int, list[bytes]] | None = None,
) -> tuple[bool, str | None]:
    """Handle `/prop info|trust|untrust|release`, `/trust`, and `/untrust` commands."""
    stripped = txt.strip()
    if not stripped.startswith("/"):
        return False, None

    parts = stripped.split()
    head = parts[0].lower()
    if head not in ("/prop", "/trust", "/untrust"):
        return False, None

    if head == "/trust":
        sub = "trust"
        arg = " ".join(parts[1:]).strip()
    elif head == "/untrust":
        sub = "untrust"
        arg = " ".join(parts[1:]).strip()
    else:
        if len(parts) < 2:
            return True, "用法: /prop <info|trust <名|ID>|untrust <名|ID>|release>"
        sub = parts[1].lower()
        arg = " ".join(parts[2:]).strip()

    if sub == "info":
        return True, _format_property_info(manager, actor, grid, world_objects, now_ms=now_ms)

    if actor.age < 3.0:
        return True, "未满 3 岁无法执行领地管理指令"

    if sub == "trust":
        if not arg:
            return True, "用法: /prop trust <玩家名|ID> 或 /trust <玩家名|ID>"
        target = find_target_fn(actor, arg, entities)
        if not isinstance(target, PlayerEntity):
            return True, "未找到目标玩家"
        ok, count = manager.trust_player(actor, target, now_ms=now_ms)
        if not ok:
            return True, "你当前名下没有有效领地可授权"
        t_label = _player_display_name(target)
        if per_session is not None and target.session_id > 0:
            notice = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text=f"{_player_display_name(actor)} 已授予你领地通行与操作权限",
                is_system=True,
            )
            per_session.setdefault(target.session_id, []).append(msgspec.msgpack.encode(notice))
        return True, f"已授予 {t_label} 领地通行与操作权限（共 {count} 处领地）"

    if sub == "untrust":
        if not arg:
            return True, "用法: /prop untrust <玩家名|ID> 或 /untrust <玩家名|ID>"
        target = find_target_fn(actor, arg, entities)
        if not isinstance(target, PlayerEntity):
            return True, "未找到目标玩家"
        ok, count = manager.untrust_player(actor, target, now_ms=now_ms)
        if not ok:
            return True, "该玩家不在你的领地授权列表中"
        t_label = _player_display_name(target)
        if per_session is not None and target.session_id > 0:
            notice = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text=f"{_player_display_name(actor)} 已撤销你的领地通行与操作权限",
                is_system=True,
            )
            per_session.setdefault(target.session_id, []).append(msgspec.msgpack.encode(notice))
        return True, f"已撤销 {t_label} 的领地权限（共 {count} 处领地）"

    if sub == "release":
        released = manager.release_nearby_property(actor, grid, world_objects, now_ms=now_ms)
        if released <= 0:
            return True, "当前所在或相邻位置没有属于你的可放弃领地"
        return True, f"已放弃当前领地归属（共释放 {released} 格领地设施）"

    return True, "用法: /prop <info|trust <名|ID>|untrust <名|ID>|release>"
