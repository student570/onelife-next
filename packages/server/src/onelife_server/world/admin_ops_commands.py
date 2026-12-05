"""Cohesive helpers and subcommand handlers for in-game admin commands."""

from __future__ import annotations

import math
from collections.abc import Callable

import msgspec
from onelife_schema import (
    AdminResponse,
    ChatEvent,
    RoleLevel,
    ServerWorldBundle,
    TileDelta,
    TransitionRule,
    VogStateUpdate,
)

from onelife_server.auth.account_store import AccountStore
from onelife_server.core.containers import compute_effective_speed_mult
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.physiology import compute_food_capacity
from onelife_server.core.social import SOUL_REVEAL_AGE
from onelife_server.world.advanced_ops import GridTileView
from onelife_server.world.biome_gen import generate_chunk_if_absent
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.decay_ops import FLOOR_DECAY_SLOT_INDEX, find_nearest_empty_tile
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.timing_wheel import (
    DEFAULT_EPOCH_SECONDS,
    DecayTimingWheel,
    compute_decay_duration_ms,
)


def compute_auto_decay_eta_ms(
    world_bundle: ServerWorldBundle,
    oid: int,
    now_ms: int,
    *,
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
) -> int:
    """Compute initial auto-decay ETA (ms) for `oid` from bundle transitions, or 0."""
    if oid <= 0:
        return 0
    rule: TransitionRule | None = None
    fallback_lt: TransitionRule | None = None
    for tr in world_bundle.transitions:
        if tr.actor == -1 and tr.target == oid and not tr.last_use_actor:
            if not tr.last_use_target:
                rule = tr
                break
            if fallback_lt is None:
                fallback_lt = tr
    chosen = rule if rule is not None else fallback_lt
    if chosen is None or (chosen.auto_decay_seconds <= 0 and chosen.epoch_auto_decay <= 0):
        return 0
    dur_ms = compute_decay_duration_ms(chosen, epoch_seconds=epoch_seconds)
    return (now_ms + dur_ms) if dur_ms > 0 else 0


def find_unblocked_tile(
    grid: ChunkGrid,
    world_bundle: ServerWorldBundle,
    world_seed: int,
    x: int,
    y: int,
    *,
    max_radius: int = 8,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
) -> tuple[int, int]:
    """Return `(x, y)` if walkable, else nearest unblocked tile in Chebyshev spiral."""
    tile_view = GridTileView(grid)

    def _ok_loaded(tx: int, ty: int) -> bool:
        cc, _ = world_to_chunk(tx, ty)
        if not grid.has_chunk(cc):
            return False
        return not is_tile_blocked(tx, ty, tile_view, world_bundle.objects)

    def _ok(tx: int, ty: int) -> bool:
        cc, _ = world_to_chunk(tx, ty)
        if not grid.has_chunk(cc):
            if ensure_chunk_fn is not None:
                ensure_chunk_fn(cc)
            else:
                generate_chunk_if_absent(grid, cc, world_bundle, world_seed)
        return not is_tile_blocked(tx, ty, tile_view, world_bundle.objects)

    if _ok(x, y):
        return (x, y)
    for r in range(1, max_radius + 1):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if abs(dx) != r and abs(dy) != r:
                    continue
                tx, ty = x + dx, y + dy
                if _ok_loaded(tx, ty):
                    return (tx, ty)
    for r in range(1, max_radius + 1):
        for dy in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if abs(dx) != r and abs(dy) != r:
                    continue
                tx, ty = x + dx, y + dy
                if _ok(tx, ty):
                    return (tx, ty)
    return (x, y)


def find_player(entities: EntityTable, token: str) -> PlayerEntity | None:
    if token.isdigit():
        return entities.get_by_entity_id(int(token))
    low = token.strip().lower()
    if not low:
        return None
    for e in entities.all_entities():
        if any(
            v.lower() == low
            for v in (e.account_email, e.soul_id, e.character_name, e.identifier)
            if v
        ):
            return e
    return None


def send_admin_reply(
    actor: PlayerEntity,
    ok: bool,
    text: str,
    per_session: dict[int, list[bytes]],
) -> None:
    if actor.session_id > 0:
        per_session.setdefault(actor.session_id, []).append(
            msgspec.msgpack.encode(AdminResponse(ok=ok, text=text))
        )


def handle_spawn_or_give(
    actor: PlayerEntity,
    cmd: str,
    args: list[str],
    *,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    world_bundle: ServerWorldBundle,
    schedule_tile_fn: Callable[[int, int, int, int], int],
    now_ms: int,
    per_session: dict[int, list[bytes]],
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None,
    entities: EntityTable | None = None,
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
) -> bool:
    if len(args) < 1:
        usage = (
            "Usage: /give [player] <object_id>" if cmd == "/give" else f"Usage: {cmd} <object_id>"
        )
        send_admin_reply(actor, False, usage, per_session)
        return False
    target = actor
    is_give_target = cmd == "/give" and len(args) >= 2
    try:
        oid = int(args[-1] if is_give_target else args[0])
    except ValueError:
        send_admin_reply(actor, False, f"Invalid object_id for {cmd}", per_session)
        return False
    if is_give_target:
        found = find_player(entities, " ".join(args[:-1])) if entities is not None else None
        if found is None:
            send_admin_reply(actor, False, "Target not found", per_session)
            return False
        target = found
    spawn_obj = world_bundle.objects.get(oid)
    if spawn_obj is None:
        send_admin_reply(actor, False, f"Unknown object_id: {oid}", per_session)
        return False
    if spawn_obj.is_person or spawn_obj.is_use_dummy or spawn_obj.is_variable_dummy:
        send_admin_reply(
            actor, False, f"Cannot spawn person or dummy object_id: {oid}", per_session
        )
        return False
    if cmd == "/give" and (spawn_obj.permanent or spawn_obj.floor):
        msg = f"Cannot /give permanent or floor object_id: {oid}; use /spawn instead"
        send_admin_reply(actor, False, msg, per_session)
        return False
    if cmd == "/give" and target.held_object_id == 0 and target.held_player_id == 0:
        target.held_object_id = oid
        target.held_contained_ids = ()
        target.held_contained_etas_ms = ()
        target.held_contained_sub_ids = ()
        target.held_contained_sub_etas_ms = ()
        target.held_decay_eta_ms = compute_auto_decay_eta_ms(
            world_bundle, oid, now_ms, epoch_seconds=epoch_seconds
        )
        target.held_decay_time_stretch = 1.0
        target.held_metadata_id = 0
        target.speed_mult = compute_effective_speed_mult(
            world_bundle.objects,
            target.clothing_slots,
            target.mounted_object_id,
            target.held_object_id,
        )
        if target.entity_id == actor.entity_id:
            send_admin_reply(actor, True, f"Gave {oid} into hand", per_session)
        else:
            tname = target.character_name or target.identifier
            send_admin_reply(actor, True, f"Gave {oid} into {tname}'s hand", per_session)
        return True
    origin = target
    tx, ty = origin.x + 1, origin.y
    cc, _ = world_to_chunk(tx, ty)
    if ensure_chunk_fn is not None:
        ensure_chunk_fn(cc)
    if spawn_obj.floor:
        existing_tile = grid.get_tile(tx, ty)
        if existing_tile.floor_id > 0:
            send_admin_reply(
                actor,
                False,
                "Target tile already has a floor; cannot overwrite existing floor",
                per_session,
            )
            return False
        timing_wheel.cancel_tile(tx, ty, slot_index=FLOOR_DECAY_SLOT_INDEX)
        floor_eta = compute_auto_decay_eta_ms(
            world_bundle, oid, now_ms, epoch_seconds=epoch_seconds
        )
        if floor_eta > 0:
            timing_wheel.schedule_tile(tx, ty, oid, floor_eta, slot_index=FLOOR_DECAY_SLOT_INDEX)
        updated_tile = msgspec.structs.replace(
            existing_tile,
            floor_id=oid,
            floor_decay_eta_ms=floor_eta,
        )
        grid.set_tile(tx, ty, updated_tile)
        changed_tiles_by_chunk.setdefault(cc, []).append(
            TileDelta(
                x=tx,
                y=ty,
                object_id=updated_tile.object_id,
                contained_ids=updated_tile.contained_ids,
                metadata_id=updated_tile.metadata_id,
                floor_id=updated_tile.floor_id,
                contained_sub_ids=updated_tile.contained_sub_ids,
            )
        )
        send_admin_reply(actor, True, f"Spawned floor {oid} at ({tx}, {ty})", per_session)
        return False
    if grid.get_tile(tx, ty).object_id > 0:
        alt = find_nearest_empty_tile(
            grid, origin.x, origin.y, max_radius=2, ensure_chunk_fn=ensure_chunk_fn
        )
        if alt is None:
            send_admin_reply(
                actor,
                False,
                "Target tile is occupied; cannot overwrite existing object",
                per_session,
            )
            return False
        tx, ty = alt
        cc, _ = world_to_chunk(tx, ty)
    existing_before = grid.get_tile(tx, ty)
    timing_wheel.cancel_all_slots(tx, ty)
    schedule_tile_fn(tx, ty, oid, now_ms)
    tile = grid.get_tile(tx, ty)
    if existing_before.floor_id > 0 and existing_before.floor_decay_eta_ms > 0:
        if tile.floor_id == 0 or tile.floor_decay_eta_ms != existing_before.floor_decay_eta_ms:
            tile = msgspec.structs.replace(
                tile,
                floor_id=existing_before.floor_id,
                floor_decay_eta_ms=existing_before.floor_decay_eta_ms,
            )
            grid.set_tile(tx, ty, tile)
        timing_wheel.schedule_tile(
            tx,
            ty,
            existing_before.floor_id,
            existing_before.floor_decay_eta_ms,
            slot_index=FLOOR_DECAY_SLOT_INDEX,
        )
    changed_tiles_by_chunk.setdefault(cc, []).append(
        TileDelta(
            x=tx,
            y=ty,
            object_id=oid,
            contained_ids=tile.contained_ids,
            metadata_id=tile.metadata_id,
            floor_id=tile.floor_id,
            contained_sub_ids=tile.contained_sub_ids,
        )
    )
    send_admin_reply(actor, True, f"Spawned {oid} at ({tx}, {ty})", per_session)
    return False


def handle_age_command(
    actor: PlayerEntity,
    args: list[str],
    *,
    entities: EntityTable,
    grid: ChunkGrid,
    world_bundle: ServerWorldBundle,
    world_seed: int,
    per_session: dict[int, list[bytes]],
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None,
) -> bool:
    if len(args) < 1:
        send_admin_reply(actor, False, "Usage: /age [player] <years>", per_session)
        return False
    target = actor
    age_token = args[-1] if len(args) >= 2 else args[0]
    try:
        new_age = float(age_token)
    except ValueError:
        send_admin_reply(actor, False, "Invalid age value", per_session)
        return False
    if len(args) >= 2:
        found = find_player(entities, " ".join(args[:-1]))
        if found is None:
            send_admin_reply(actor, False, "Target not found", per_session)
            return False
        target = found
    if not math.isfinite(new_age) or new_age < 0.0 or new_age > 120.0:
        send_admin_reply(actor, False, "Age must be finite and in [0, 120]", per_session)
        return False
    target.age = new_age
    target.max_food = compute_food_capacity(new_age)
    target.food = min(target.food, target.max_food)
    if new_age < SOUL_REVEAL_AGE:
        target.soul_awakened = False
    if new_age < 3.0 and target.held_player_id > 0:
        carried = entities.get_by_entity_id(target.held_player_id)
        if carried is not None:
            carried.x, carried.y = find_unblocked_tile(
                grid,
                world_bundle,
                world_seed,
                target.x,
                target.y,
                max_radius=2,
                ensure_chunk_fn=ensure_chunk_fn,
            )
            carried.carried_by_entity_id = 0
        target.held_player_id = 0
    warn = " (warning: age >= 60 triggers old_age death)" if new_age >= 60.0 else ""
    prefix = (
        "Age"
        if target.entity_id == actor.entity_id
        else f"Age of {target.character_name or target.identifier}"
    )
    send_admin_reply(
        actor, True, f"{prefix} set to {target.age} (max_food={target.max_food}){warn}", per_session
    )
    return True


def handle_moderation_command(
    actor: PlayerEntity,
    cmd: str,
    args: list[str],
    *,
    entities: EntityTable,
    account_store: AccountStore,
    per_session: dict[int, list[bytes]],
    kicked_eids_out: list[int] | None,
) -> tuple[bool, list[int]]:
    kicked_sids: list[int] = []
    if cmd == "/kick":
        if len(args) < 1:
            send_admin_reply(actor, False, "Usage: /kick <name|id>", per_session)
            return False, kicked_sids
        target = find_player(entities, " ".join(args))
        if target is None:
            send_admin_reply(actor, False, "Target not found", per_session)
            return False, kicked_sids
        if target.entity_id == actor.entity_id:
            send_admin_reply(actor, False, "Cannot kick yourself", per_session)
            return False, kicked_sids
        if target.role == RoleLevel.ADMIN:
            send_admin_reply(actor, False, "Cannot kick another admin", per_session)
            return False, kicked_sids
        if target.session_id > 0:
            kick_notice = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="你已被管理员踢出服务器",
                is_system=True,
            )
            per_session.setdefault(target.session_id, []).append(
                msgspec.msgpack.encode(kick_notice)
            )
            kicked_sids.append(target.session_id)
        elif kicked_eids_out is not None:
            kicked_eids_out.append(target.entity_id)
        send_admin_reply(
            actor, True, f"Kicked {target.character_name or target.identifier}", per_session
        )
        return True, kicked_sids

    if cmd == "/ban":
        if len(args) < 1:
            send_admin_reply(actor, False, "Usage: /ban <name|email|id>", per_session)
            return False, kicked_sids
        target_query = " ".join(args)
        target = find_player(entities, target_query)
        if target is not None and target.entity_id == actor.entity_id:
            send_admin_reply(actor, False, "Cannot ban yourself", per_session)
            return False, kicked_sids
        if target is not None and target.role == RoleLevel.ADMIN:
            send_admin_reply(actor, False, "Cannot ban another admin", per_session)
            return False, kicked_sids
        ban_key = (
            (target.account_email or target.soul_id or target.identifier)
            if target is not None
            else target_query
        )
        ban_low = ban_key.strip().lower()
        if ban_low and (
            (actor.account_email and actor.account_email.lower() == ban_low)
            or (actor.soul_id and actor.soul_id.lower() == ban_low)
        ):
            send_admin_reply(actor, False, "Cannot ban yourself", per_session)
            return False, kicked_sids
        existing_rec = account_store.get_by_identifier(ban_key)
        if existing_rec is None:
            send_admin_reply(actor, False, f"Account not found: {target_query}", per_session)
            return False, kicked_sids
        if existing_rec.role == RoleLevel.ADMIN:
            send_admin_reply(actor, False, "Cannot ban another admin", per_session)
            return False, kicked_sids
        if (rec := account_store.set_status(ban_key, "banned")) is None:
            send_admin_reply(actor, False, f"Account not found: {target_query}", per_session)
            return False, kicked_sids
        dirty = False
        rec_email_low = rec.email.strip().lower()
        rec_soul_low = rec.soul_id.strip().lower() if rec.soul_id else ""
        matched_targets: list[PlayerEntity] = []
        seen_eids: set[int] = set()
        if target is not None:
            matched_targets.append(target)
            seen_eids.add(target.entity_id)
        for ent in entities.all_entities():
            if ent.entity_id in seen_eids:
                continue
            email_hit = bool(rec_email_low) and ent.account_email.strip().lower() == rec_email_low
            soul_hit = (
                bool(rec_soul_low)
                and bool(ent.soul_id)
                and ent.soul_id.strip().lower() == rec_soul_low
            )
            if email_hit or soul_hit:
                matched_targets.append(ent)
                seen_eids.add(ent.entity_id)
        ban_notice_bytes = msgspec.msgpack.encode(
            ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="你的账号已被管理员封禁，即将断开连接",
                is_system=True,
            )
        )
        for matched in matched_targets:
            if matched.session_id > 0:
                per_session.setdefault(matched.session_id, []).append(ban_notice_bytes)
                if matched.session_id not in kicked_sids:
                    kicked_sids.append(matched.session_id)
            elif kicked_eids_out is not None and matched.entity_id not in kicked_eids_out:
                kicked_eids_out.append(matched.entity_id)
            dirty = True
        send_admin_reply(actor, True, f"Banned {ban_key}", per_session)
        return dirty, kicked_sids

    # /unban
    if len(args) < 1:
        send_admin_reply(actor, False, "Usage: /unban <email|soul_id>", per_session)
        return False, kicked_sids
    target_query = " ".join(args)
    existing_rec = account_store.get_by_identifier(target_query)
    if existing_rec is None:
        send_admin_reply(actor, False, f"Account not found: {target_query}", per_session)
        return False, kicked_sids
    if existing_rec.status != "banned":
        msg = f"Account is not banned (status={existing_rec.status})"
        send_admin_reply(actor, False, msg, per_session)
        return False, kicked_sids
    ok = account_store.set_status(existing_rec.email, "active") is not None
    msg = f"Unbanned {target_query}" if ok else f"Account not found: {target_query}"
    send_admin_reply(actor, ok, msg, per_session)
    return False, kicked_sids


def sync_vog_after_move(ent: PlayerEntity, per_session: dict[int, list[bytes]]) -> None:
    if ent.vog_enabled and ent.session_id > 0:
        vog_pkt = VogStateUpdate(enabled=True, center_x=ent.x, center_y=ent.y)
        per_session.setdefault(ent.session_id, []).append(msgspec.msgpack.encode(vog_pkt))
