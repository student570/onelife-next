"""Property ownership lifecycle operations: inheritance, trust, untrust, and release."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping

import msgspec
from onelife_schema import ChatEvent, RoleLevel, ServerObjectDef

from onelife_server.persistence.sqlite_writer import PropertyClaimRow
from onelife_server.world.chunk_grid import ChunkGrid, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.property_ops_models import (
    DEFAULT_HEIRLESS_GRACE_MS,
    DEFAULT_RENEWED_TTL_MS,
    DEFAULT_SHAKY_TTL_MS,
    MAX_ENCLOSURE_TILES,
    PropertyRecord,
    is_renewed_property_object,
    is_temporary_property_object,
    player_display_name,
    resolve_player_account_id,
)
from onelife_server.world.property_ops_models import (
    untrust_by_query_claims as untrust_by_query_claims,
)


def collect_entity_ancestors(ent: PlayerEntity) -> tuple[int, ...]:
    """Collect positive deduplicated direct ancestor entity IDs for `ent`."""
    mom = (ent.mother_entity_id,) if ent.mother_entity_id and ent.mother_entity_id > 0 else ()
    return tuple(dict.fromkeys((*mom, *(a for a in ent.ancestor_ids if a > 0))))


def handle_owner_death_claims(
    claims: dict[tuple[int, int], PropertyRecord],
    dead: PlayerEntity,
    entities: EntityTable,
    *,
    is_owner_fn: Callable[[PropertyRecord, PlayerEntity], bool],
    persist_upsert_fn: Callable[[PropertyRecord], None],
    invalidate_cache_fn: Callable[[], None],
    now_ms: int,
    per_session: dict[int, list[bytes]] | None = None,
    grace_ms: int = DEFAULT_HEIRLESS_GRACE_MS,
    entity_ancestors: dict[int, tuple[int, ...]] | None = None,
    is_disconnect_timeout: bool = False,
) -> PlayerEntity | None:
    """Transfer dead owner's claims to a living heir, or start heirless grace expiry."""
    owned = [
        rec for rec in claims.values() if is_owner_fn(rec, dead) and not rec.is_expired(now_ms)
    ]
    if not owned:
        return None

    # Candidate heirs: (0) direct child, (1) other descendant, (2) same bloodline (online only)
    candidates: list[tuple[int, int, PlayerEntity]] = []
    if not is_disconnect_timeout:
        for cand in entities.all_entities():
            if cand.entity_id == dead.entity_id or cand.session_id <= 0:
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
        if entity_ancestors is not None:
            entity_ancestors[heir.entity_id] = collect_entity_ancestors(heir)
        heir_acc = resolve_player_account_id(heir)
        heir_name = player_display_name(heir)
        heir_existing = [
            rec for rec in claims.values() if is_owner_fn(rec, heir) and not rec.is_expired(now_ms)
        ]
        unified_trusted_accounts: set[str] = set()
        unified_trusted_entities: set[int] = set()
        unified_trusted_labels: dict[str, str] = {}
        for rec in heir_existing:
            unified_trusted_accounts.update(rec.trusted_account_ids)
            unified_trusted_entities.update(rec.trusted_entity_ids)
            unified_trusted_labels.update(rec.trusted_labels)
        for rec in owned:
            unified_trusted_accounts.update(rec.trusted_account_ids)
            unified_trusted_entities.update(rec.trusted_entity_ids)
            unified_trusted_labels.update(rec.trusted_labels)

        owned_coords = {(rec.x, rec.y) for rec in owned}
        for rec in owned:
            rec.owner_account_id = heir_acc
            rec.owner_entity_id = heir.entity_id
            rec.owner_lineage_id = heir.lineage_eve_id
            rec.owner_name = heir_name
            rec.trusted_account_ids = set(unified_trusted_accounts)
            rec.trusted_entity_ids = set(unified_trusted_entities)
            rec.trusted_labels = dict(unified_trusted_labels)
            rec.grace_expiry = False
            persist_upsert_fn(rec)
        for rec in heir_existing:
            if (rec.x, rec.y) in owned_coords:
                continue
            if (
                rec.trusted_account_ids != unified_trusted_accounts
                or rec.trusted_entity_ids != unified_trusted_entities
                or rec.trusted_labels != unified_trusted_labels
            ):
                rec.trusted_account_ids = set(unified_trusted_accounts)
                rec.trusted_entity_ids = set(unified_trusted_entities)
                rec.trusted_labels = dict(unified_trusted_labels)
                persist_upsert_fn(rec)
        invalidate_cache_fn()
        if per_session is not None and heir.session_id > 0:
            notice = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text=(f"你继承了 {player_display_name(dead)} 的 {len(owned)} 处领地所有权"),
                is_system=True,
            )
            per_session.setdefault(heir.session_id, []).append(msgspec.msgpack.encode(notice))
        return heir

    # No living heir (or disconnect timeout) -> enter grace expiration window
    grace_deadline = now_ms + max(1, grace_ms)
    for rec in owned:
        if rec.expires_ms <= 0 or rec.expires_ms > grace_deadline:
            if rec.expires_ms <= 0:
                rec.grace_expiry = True
            rec.expires_ms = grace_deadline
        persist_upsert_fn(rec)
    invalidate_cache_fn()
    return None


def trust_player_claims(
    claims: dict[tuple[int, int], PropertyRecord],
    owner: PlayerEntity,
    target: PlayerEntity,
    *,
    is_owner_fn: Callable[[PropertyRecord, PlayerEntity], bool],
    persist_upsert_fn: Callable[[PropertyRecord], None],
    now_ms: int,
) -> tuple[bool, int]:
    """Grant `target` access to all active claims owned by `owner`."""
    owned = [
        rec for rec in claims.values() if is_owner_fn(rec, owner) and not rec.is_expired(now_ms)
    ]
    if not owned:
        return False, 0
    t_acc = resolve_player_account_id(target)
    t_label = player_display_name(target)
    for rec in owned:
        if t_acc:
            rec.trusted_account_ids.add(t_acc)
            rec.trusted_labels[t_acc] = t_label
        rec.trusted_entity_ids.add(target.entity_id)
        persist_upsert_fn(rec)
    return True, len(owned)


def untrust_player_claims(
    claims: dict[tuple[int, int], PropertyRecord],
    owner: PlayerEntity,
    target: PlayerEntity,
    *,
    is_owner_fn: Callable[[PropertyRecord, PlayerEntity], bool],
    persist_upsert_fn: Callable[[PropertyRecord], None],
    now_ms: int,
) -> tuple[bool, int]:
    """Revoke `target` access from all active claims owned by `owner`."""
    owned = [
        rec for rec in claims.values() if is_owner_fn(rec, owner) and not rec.is_expired(now_ms)
    ]
    if not owned:
        return False, 0
    t_acc = resolve_player_account_id(target)
    changed = 0
    for rec in owned:
        removed = False
        if t_acc and t_acc in rec.trusted_account_ids:
            rec.trusted_account_ids.discard(t_acc)
            rec.trusted_labels.pop(t_acc, None)
            removed = True
        if target.entity_id in rec.trusted_entity_ids:
            rec.trusted_entity_ids.discard(target.entity_id)
            removed = True
        if removed:
            changed += 1
            persist_upsert_fn(rec)
    return changed > 0, changed


def release_nearby_property_claims(
    claims: dict[tuple[int, int], PropertyRecord],
    actor: PlayerEntity,
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    *,
    get_active_record_fn: Callable[..., PropertyRecord | None],
    find_enclosing_record_fn: Callable[..., PropertyRecord | None],
    is_owner_fn: Callable[[PropertyRecord, PlayerEntity], bool],
    remove_claim_fn: Callable[[int, int], bool],
    now_ms: int,
) -> int:
    """Release connected property tiles owned by `actor` (or any if ADMIN) near actor."""
    seed_coords: list[tuple[int, int]] = []
    for dy in (0, -1, 1):
        for dx in (0, -1, 1):
            cx, cy = actor.x + dx, actor.y + dy
            rec = get_active_record_fn(
                cx, cy, now_ms=now_ms, grid=grid, world_objects=world_objects
            )
            if rec is not None and (actor.role == RoleLevel.ADMIN or is_owner_fn(rec, actor)):
                seed_coords.append((cx, cy))

    if not seed_coords:
        enclosing = find_enclosing_record_fn(actor.x, actor.y, grid, world_objects, now_ms=now_ms)
        if enclosing is not None and (
            actor.role == RoleLevel.ADMIN or is_owner_fn(enclosing, actor)
        ):
            seed_coords.append((enclosing.x, enclosing.y))

    if not seed_coords:
        return 0

    target_owner_key = claims[seed_coords[0]].owner_key()
    filtered_seeds = [
        coord for coord in seed_coords if claims[coord].owner_key() == target_owner_key
    ]
    to_release: set[tuple[int, int]] = set(filtered_seeds)
    queue: deque[tuple[int, int]] = deque(filtered_seeds)
    while queue and len(to_release) < MAX_ENCLOSURE_TILES:
        qx, qy = queue.popleft()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                nx, ny = qx + dx, qy + dy
                if (nx, ny) in to_release:
                    continue
                nrec = claims.get((nx, ny))
                if nrec is not None and nrec.owner_key() == target_owner_key:
                    to_release.add((nx, ny))
                    queue.append((nx, ny))

    released = 0
    for rx, ry in to_release:
        if remove_claim_fn(rx, ry):
            released += 1
    return released


def find_authorized_neighbor_record(
    x: int,
    y: int,
    owner: PlayerEntity,
    grid: object,
    world_objects: Mapping[int, ServerObjectDef] | None,
    *,
    now_ms: int,
    get_active_record_fn: Callable[..., PropertyRecord | None],
    is_owner_fn: Callable[[PropertyRecord, PlayerEntity], bool],
    is_authorized_fn: Callable[..., bool],
) -> PropertyRecord | None:
    """Return best authorized non-owner 4-neighbor claim to keep an outer wall continuous."""
    counts: dict[str, int] = {}
    first_rec: dict[str, PropertyRecord] = {}
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nrec = get_active_record_fn(
            x + dx, y + dy, now_ms=now_ms, grid=grid, world_objects=world_objects
        )
        if (
            nrec is not None
            and not is_owner_fn(nrec, owner)
            and is_authorized_fn(nrec, owner, now_ms=now_ms)
        ):
            key = nrec.owner_key()
            counts[key] = counts.get(key, 0) + 1
            first_rec.setdefault(key, nrec)
    if not counts:
        return None
    best_key = max(counts, key=lambda k: counts[k])
    return first_rec[best_key]


def parse_persisted_ancestors(raw_json: str) -> tuple[int, ...]:
    """Decode persisted `owner_ancestor_ids_json` into positive deduplicated entity IDs."""
    if not raw_json:
        return ()
    try:
        parsed = msgspec.json.decode(raw_json, type=list[int])
    except (msgspec.DecodeError, ValueError):
        return ()
    return tuple(dict.fromkeys(a for a in parsed if a > 0))


def clear_account_grace_expiry(
    claims: dict[tuple[int, int], PropertyRecord],
    account_id: str,
    *,
    now_ms: int,
    persist_upsert_fn: Callable[[PropertyRecord], None],
    invalidate_cache_fn: Callable[[], None],
    grid: ChunkGrid | None = None,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
) -> int:
    """Clear heirless grace expiry on unexpired claims owned by reincarnated `account_id`."""
    norm_acc = account_id.strip().lower()
    if not norm_acc:
        return 0
    cleared = 0
    for rec in claims.values():
        if rec.owner_account_id != norm_acc or rec.expires_ms <= 0 or rec.is_expired(now_ms):
            continue
        new_expires = 0
        if grid is not None and world_objects is not None:
            cc, _ = world_to_chunk(rec.x, rec.y)
            if not grid.has_chunk(cc):
                if not rec.grace_expiry:
                    continue
            else:
                oid = grid.get_tile(rec.x, rec.y).object_id
                obj = world_objects.get(oid) if oid > 0 else None
                if oid > 0 and is_temporary_property_object(oid, obj):
                    continue
                if oid > 0 and is_renewed_property_object(oid, obj):
                    new_expires = now_ms + DEFAULT_RENEWED_TTL_MS
        rec.expires_ms = new_expires
        rec.grace_expiry = False
        persist_upsert_fn(rec)
        cleared += 1
    if cleared > 0:
        invalidate_cache_fn()
    return cleared


def prune_expired_claims(
    claims: dict[tuple[int, int], PropertyRecord],
    now_ms: int,
    persist_delete_fn: Callable[[int, int], None],
    invalidate_cache_fn: Callable[[], None],
) -> int:
    """Remove expired property claims from memory and enqueue persistent deletions."""
    if now_ms <= 0:
        return 0
    expired_coords = [coord for coord, rec in claims.items() if rec.is_expired(now_ms)]
    if not expired_coords:
        return 0
    for x, y in expired_coords:
        claims.pop((x, y), None)
        persist_delete_fn(x, y)
    invalidate_cache_fn()
    return len(expired_coords)


def load_persisted_claims(
    rows: list[PropertyClaimRow],
) -> tuple[dict[tuple[int, int], PropertyRecord], dict[int, tuple[int, ...]]]:
    """Hydrate claims and owner ancestor map from persisted SQLite rows."""
    claims: dict[tuple[int, int], PropertyRecord] = {}
    ancestors: dict[int, tuple[int, ...]] = {}
    for row in rows:
        rec = PropertyRecord.from_row(row)
        claims[(rec.x, rec.y)] = rec
        if rec.owner_entity_id > 0 and (
            anc := parse_persisted_ancestors(row.owner_ancestor_ids_json)
        ):
            prev = ancestors.get(rec.owner_entity_id, ())
            ancestors[rec.owner_entity_id] = tuple(dict.fromkeys((*prev, *anc)))
    return claims, ancestors


def resolve_claim_expiry(
    object_id: int,
    obj: ServerObjectDef | None,
    *,
    now_ms: int,
    expires_ms: int | None,
) -> int:
    """Resolve initial expiry timestamp for a newly claimed or updated property tile."""
    if expires_ms is not None:
        return max(0, expires_ms)
    if is_temporary_property_object(object_id, obj):
        return now_ms + DEFAULT_SHAKY_TTL_MS
    if is_renewed_property_object(object_id, obj):
        return now_ms + DEFAULT_RENEWED_TTL_MS
    return 0


def update_existing_claim_expiry(
    existing: PropertyRecord,
    *,
    object_id: int,
    obj: ServerObjectDef | None,
    old_oid: int | None,
    world_objects: Mapping[int, ServerObjectDef] | None,
    now_ms: int,
    expires_ms: int | None,
    resolved_expires: int,
) -> None:
    """Mutate an active existing claim's expiry on upgrade, renewal, or shaky degradation."""
    if is_renewed_property_object(object_id, obj):
        existing.expires_ms = resolved_expires
        existing.grace_expiry = False
    elif is_temporary_property_object(object_id, obj):
        shaky_exp = now_ms + DEFAULT_SHAKY_TTL_MS
        if existing.expires_ms <= 0 or existing.expires_ms > shaky_exp:
            existing.expires_ms = shaky_exp
            existing.grace_expiry = False
    elif expires_ms is not None:
        existing.expires_ms = resolved_expires
        existing.grace_expiry = False
    elif old_oid is not None:
        old_obj = world_objects.get(old_oid) if world_objects is not None else None
        if is_temporary_property_object(old_oid, old_obj):
            existing.expires_ms = 0
            existing.grace_expiry = False


def _is_direct_line(a: PlayerEntity, b: PlayerEntity) -> bool:
    return (
        a.mother_entity_id == b.entity_id
        or b.entity_id in a.ancestor_ids
        or b.mother_entity_id == a.entity_id
        or a.entity_id in b.ancestor_ids
    )


def is_record_authorized(
    rec: PropertyRecord,
    actor: PlayerEntity,
    *,
    is_owner_fn: Callable[[PropertyRecord, PlayerEntity], bool],
    entity_ancestors: Mapping[int, tuple[int, ...]],
    now_ms: int = 0,
    entities: EntityTable | None = None,
) -> bool:
    """Return True if `actor` is authorized to access or operate `rec`."""
    if (
        (now_ms > 0 and rec.is_expired(now_ms))
        or actor.role == RoleLevel.ADMIN
        or is_owner_fn(rec, actor)
    ):
        return True
    actor_acc = resolve_player_account_id(actor)
    if (actor_acc and actor_acc in rec.trusted_account_ids) or (
        actor.entity_id in rec.trusted_entity_ids
    ):
        return True
    if rec.owner_entity_id > 0 and (
        actor.mother_entity_id == rec.owner_entity_id
        or rec.owner_entity_id in actor.ancestor_ids
        or actor.entity_id in entity_ancestors.get(rec.owner_entity_id, ())
    ):
        return True
    if rec.owner_lineage_id > 0 and actor.entity_id == rec.owner_lineage_id:
        return True
    if entities is None:
        return False
    if (
        rec.owner_entity_id > 0
        and (owner_ent := entities.get_by_entity_id(rec.owner_entity_id)) is not None
        and _is_direct_line(actor, owner_ent)
    ):
        return True
    return bool(
        rec.owner_account_id
        and any(
            resolve_player_account_id(live) == rec.owner_account_id and _is_direct_line(actor, live)
            for live in entities.all_entities()
        )
    )
