"""Property ownership lifecycle operations: inheritance, trust, untrust, and release."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping

import msgspec
from onelife_schema import ChatEvent, RoleLevel, ServerObjectDef

from onelife_server.world.chunk_grid import ChunkGrid
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.property_ops_models import (
    DEFAULT_HEIRLESS_GRACE_MS,
    MAX_ENCLOSURE_TILES,
    PropertyRecord,
    player_display_name,
    resolve_player_account_id,
)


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
) -> PlayerEntity | None:
    """Transfer dead owner's claims to a living heir, or start heirless grace expiry."""
    owned = [
        rec for rec in claims.values() if is_owner_fn(rec, dead) and not rec.is_expired(now_ms)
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
        heir_name = player_display_name(heir)
        heir_existing = [
            rec for rec in claims.values() if is_owner_fn(rec, heir) and not rec.is_expired(now_ms)
        ]
        unified_trusted_accounts: set[str] = set()
        unified_trusted_entities: set[int] = set()
        for rec in heir_existing:
            unified_trusted_accounts.update(rec.trusted_account_ids)
            unified_trusted_entities.update(rec.trusted_entity_ids)
        for rec in owned:
            unified_trusted_accounts.update(rec.trusted_account_ids)
            unified_trusted_entities.update(rec.trusted_entity_ids)

        owned_coords = {(rec.x, rec.y) for rec in owned}
        for rec in owned:
            rec.owner_account_id = heir_acc
            rec.owner_entity_id = heir.entity_id
            rec.owner_lineage_id = heir.lineage_eve_id
            rec.owner_name = heir_name
            rec.trusted_account_ids = set(unified_trusted_accounts)
            rec.trusted_entity_ids = set(unified_trusted_entities)
            persist_upsert_fn(rec)
        for rec in heir_existing:
            if (rec.x, rec.y) in owned_coords:
                continue
            if (
                rec.trusted_account_ids != unified_trusted_accounts
                or rec.trusted_entity_ids != unified_trusted_entities
            ):
                rec.trusted_account_ids = set(unified_trusted_accounts)
                rec.trusted_entity_ids = set(unified_trusted_entities)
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

    # No living heir -> enter grace expiration window
    grace_deadline = now_ms + max(1, grace_ms)
    for rec in owned:
        if rec.expires_ms <= 0 or rec.expires_ms > grace_deadline:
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
    for rec in owned:
        if t_acc:
            rec.trusted_account_ids.add(t_acc)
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
