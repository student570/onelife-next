"""In-game admin commands (/help /who /pos /tp /summon /spawn /age /heal /say /kick /ban) & VOG."""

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
    VogStateUpdate,
)

from onelife_server.auth.account_store import AccountStore
from onelife_server.core.movement import is_tile_blocked
from onelife_server.core.physiology import compute_food_capacity
from onelife_server.core.social import SOUL_REVEAL_AGE
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.advanced_ops import GridTileView
from onelife_server.world.biome_gen import generate_chunk_if_absent
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.decay_ops import find_nearest_empty_tile
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.timing_wheel import DecayTimingWheel

ADMIN_COMMAND_HELP = (
    "/help /who /pos /tp /summon /spawn /give /age /heal /say /kick /ban /unban /vog"
)


def _populate_aoi(
    grid: ChunkGrid,
    x: int,
    y: int,
    world_bundle: ServerWorldBundle,
    world_seed: int,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
) -> None:
    """Ensure only the immediate center chunk synchronously; outer AOI streams via broadcaster."""
    center_cc, _ = world_to_chunk(x, y)
    if ensure_chunk_fn is not None:
        ensure_chunk_fn(center_cc)
    else:
        generate_chunk_if_absent(grid, center_cc, world_bundle, world_seed)


def _find_unblocked_tile(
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


def _move_with_carry(ent: PlayerEntity, nx: int, ny: int, entities: EntityTable) -> None:
    """Move an entity to `(nx, ny)`, detaching from carrier or syncing carried baby."""
    if ent.carried_by_entity_id > 0:
        if (carrier := entities.get_by_entity_id(ent.carried_by_entity_id)) is not None:
            if carrier.held_player_id == ent.entity_id:
                carrier.held_player_id = 0
        ent.carried_by_entity_id = 0
    ent.x, ent.y = nx, ny
    if ent.held_player_id > 0:
        baby = entities.get_by_entity_id(ent.held_player_id)
        if baby is not None and baby.carried_by_entity_id == ent.entity_id:
            baby.x, baby.y = nx, ny
        else:
            ent.held_player_id = 0


def handle_admin_command(
    actor: PlayerEntity,
    raw_command: str,
    *,
    entities: EntityTable,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    world_bundle: ServerWorldBundle,
    world_seed: int,
    schedule_tile_fn: Callable[[int, int, int, int], int],
    account_store: AccountStore,
    now_ms: int,
    per_session: dict[int, list[bytes]],
    append_events: list[AppendEvent],
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    kicked_eids_out: list[int] | None = None,
) -> tuple[bool, tuple[int, ...]]:
    """Execute in-game admin command; returns `(entity_dirty, disconnect_session_ids)`."""
    audit_payload = msgspec.msgpack.encode(
        {"entity_id": actor.entity_id, "role": str(actor.role), "cmd": raw_command[:256]}
    )
    if actor.role != RoleLevel.ADMIN:
        append_events.append(AppendEvent("admin_denied", now_ms, audit_payload))
        resp = AdminResponse(ok=False, text="权限不足 (Admin required)")
        if actor.session_id > 0:
            per_session.setdefault(actor.session_id, []).append(msgspec.msgpack.encode(resp))
        return False, ()

    def _reply(ok: bool, text: str) -> None:
        if actor.session_id > 0:
            per_session.setdefault(actor.session_id, []).append(
                msgspec.msgpack.encode(AdminResponse(ok=ok, text=text))
            )

    parts = raw_command.strip().split()
    if not parts:
        _reply(False, "Empty admin command")
        return False, ()
    append_events.append(AppendEvent("admin_audit", now_ms, audit_payload))
    cmd = parts[0].lower()
    args = parts[1:]
    dirty = False
    kicked_sids: list[int] = []

    if cmd == "/help":
        _reply(True, ADMIN_COMMAND_HELP)
    elif cmd == "/who":
        names = [
            f"{e.entity_id}:{e.character_name or e.identifier}({e.x},{e.y})"
            for e in entities.all_entities()
        ]
        _reply(True, ", ".join(names))
    elif cmd == "/pos":
        _reply(True, f"({actor.x}, {actor.y})")
    elif cmd == "/tp":
        if len(args) < 2:
            _reply(False, "Usage: /tp <x> <y>")
            return False, ()
        try:
            nx, ny = int(args[0]), int(args[1])
        except ValueError:
            _reply(False, "Invalid coordinates for /tp")
            return False, ()
        if abs(nx) > 10_000_000 or abs(ny) > 10_000_000:
            _reply(False, "Coordinates out of bounds")
            return False, ()
        _populate_aoi(grid, nx, ny, world_bundle, world_seed, ensure_chunk_fn=ensure_chunk_fn)
        ux, uy = _find_unblocked_tile(
            grid, world_bundle, world_seed, nx, ny, ensure_chunk_fn=ensure_chunk_fn
        )
        _move_with_carry(actor, ux, uy, entities)
        if (ux, uy) != (nx, ny):
            _populate_aoi(grid, ux, uy, world_bundle, world_seed, ensure_chunk_fn=ensure_chunk_fn)
        if actor.vog_enabled and actor.session_id > 0:
            vog_pkt = VogStateUpdate(enabled=True, center_x=actor.x, center_y=actor.y)
            per_session.setdefault(actor.session_id, []).append(msgspec.msgpack.encode(vog_pkt))
        dirty = True
        _reply(True, f"Teleported to ({actor.x}, {actor.y})")
    elif cmd == "/summon":
        if len(args) < 1:
            _reply(False, "Usage: /summon <name|id>")
            return False, ()
        target = _find_player(entities, " ".join(args))
        if target is None:
            _reply(False, "Target not found")
        else:
            _populate_aoi(
                grid, actor.x, actor.y, world_bundle, world_seed, ensure_chunk_fn=ensure_chunk_fn
            )
            ux, uy = _find_unblocked_tile(
                grid, world_bundle, world_seed, actor.x, actor.y, ensure_chunk_fn=ensure_chunk_fn
            )
            _move_with_carry(target, ux, uy, entities)
            if (ux, uy) != (actor.x, actor.y):
                _populate_aoi(
                    grid,
                    target.x,
                    target.y,
                    world_bundle,
                    world_seed,
                    ensure_chunk_fn=ensure_chunk_fn,
                )
            if target.vog_enabled and target.session_id > 0:
                vog_pkt = VogStateUpdate(enabled=True, center_x=target.x, center_y=target.y)
                per_session.setdefault(target.session_id, []).append(
                    msgspec.msgpack.encode(vog_pkt)
                )
            dirty = True
            _reply(True, f"Summoned {target.character_name or target.identifier}")
    elif cmd in ("/spawn", "/give"):
        if len(args) < 1:
            _reply(False, f"Usage: {cmd} <object_id>")
            return False, ()
        try:
            oid = int(args[0])
        except ValueError:
            _reply(False, f"Invalid object_id for {cmd}")
            return False, ()
        spawn_obj = world_bundle.objects.get(oid)
        if spawn_obj is None:
            _reply(False, f"Unknown object_id: {oid}")
            return False, ()
        if spawn_obj.is_person or spawn_obj.is_use_dummy or spawn_obj.is_variable_dummy:
            _reply(False, f"Cannot spawn person or dummy object_id: {oid}")
            return False, ()
        tx, ty = actor.x + 1, actor.y
        cc, _ = world_to_chunk(tx, ty)
        if ensure_chunk_fn is not None:
            ensure_chunk_fn(cc)
        if grid.get_tile(tx, ty).object_id > 0:
            alt = find_nearest_empty_tile(
                grid, actor.x, actor.y, max_radius=2, ensure_chunk_fn=ensure_chunk_fn
            )
            if alt is None:
                _reply(False, "Target tile is occupied; cannot overwrite existing object")
                return False, ()
            tx, ty = alt
            cc, _ = world_to_chunk(tx, ty)
        timing_wheel.cancel_all_slots(tx, ty)
        schedule_tile_fn(tx, ty, oid, now_ms)
        tile = grid.get_tile(tx, ty)
        changed_tiles_by_chunk.setdefault(cc, []).append(
            TileDelta(
                x=tx,
                y=ty,
                object_id=oid,
                contained_ids=tile.contained_ids,
                metadata_id=tile.metadata_id,
                floor_id=tile.floor_id,
            )
        )
        _reply(True, f"Spawned {oid} at ({tx}, {ty})")
    elif cmd == "/age":
        if len(args) < 1:
            _reply(False, "Usage: /age <years>")
            return False, ()
        try:
            new_age = float(args[0])
        except ValueError:
            _reply(False, "Invalid age value")
            return False, ()
        if not math.isfinite(new_age) or new_age < 0.0 or new_age > 120.0:
            _reply(False, "Age must be finite and in [0, 120]")
            return False, ()
        actor.age = new_age
        actor.max_food = compute_food_capacity(new_age)
        actor.food = min(actor.food, actor.max_food)
        if new_age < SOUL_REVEAL_AGE:
            actor.soul_awakened = False
        if new_age < 3.0 and actor.held_player_id > 0:
            carried = entities.get_by_entity_id(actor.held_player_id)
            if carried is not None:
                rx, ry = _find_unblocked_tile(
                    grid,
                    world_bundle,
                    world_seed,
                    actor.x,
                    actor.y,
                    max_radius=2,
                    ensure_chunk_fn=ensure_chunk_fn,
                )
                carried.x, carried.y = rx, ry
                carried.carried_by_entity_id = 0
            actor.held_player_id = 0
        dirty = True
        warn = " (warning: age >= 60 triggers old_age death)" if new_age >= 60.0 else ""
        _reply(True, f"Age set to {actor.age} (max_food={actor.max_food}){warn}")
    elif cmd == "/heal":
        target = actor
        if args:
            found = _find_player(entities, " ".join(args))
            if found is None:
                _reply(False, "Target not found")
                return False, ()
            target = found
        target.food = target.max_food
        target.starving_since_ms = 0
        target.bleeding_until_ms = 0
        target.bleed_lethal_at_ms = 0
        target.fever_until_ms = 0
        target.fever_object_id = 0
        if target.emote == "ill":
            target.emote = ""
            target.emote_until_ms = 0
        target.alcohol_until_ms = 0
        dirty = True
        if target.entity_id == actor.entity_id:
            _reply(True, f"Healed to {target.food}/{target.max_food}")
        else:
            tname = target.character_name or target.identifier
            _reply(True, f"Healed {tname} to {target.food}/{target.max_food}")
    elif cmd == "/say":
        if not args:
            _reply(False, "Usage: /say <text>")
            return False, ()
        msg = ChatEvent(
            speaker_entity_id=0,
            speaker_name="ADMIN",
            text=" ".join(args)[:512],
            is_system=True,
        )
        raw_msg = msgspec.msgpack.encode(msg)
        for sid in entities.session_ids():
            per_session.setdefault(sid, []).append(raw_msg)
        _reply(True, "Broadcast sent")
    elif cmd == "/kick":
        if len(args) < 1:
            _reply(False, "Usage: /kick <name|id>")
            return False, ()
        target_query = " ".join(args)
        target = _find_player(entities, target_query)
        if target is None:
            _reply(False, "Target not found")
        elif target.entity_id == actor.entity_id:
            _reply(False, "Cannot kick yourself")
        elif target.role == RoleLevel.ADMIN:
            _reply(False, "Cannot kick another admin")
        else:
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
            dirty = True
            _reply(True, f"Kicked {target.character_name or target.identifier}")
    elif cmd == "/ban":
        if len(args) < 1:
            _reply(False, "Usage: /ban <name|email|id>")
            return False, ()
        target_query = " ".join(args)
        target = _find_player(entities, target_query)
        if target is not None and target.entity_id == actor.entity_id:
            _reply(False, "Cannot ban yourself")
            return False, ()
        if target is not None and target.role == RoleLevel.ADMIN:
            _reply(False, "Cannot ban another admin")
            return False, ()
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
            _reply(False, "Cannot ban yourself")
            return False, ()
        existing_rec = account_store.get_by_identifier(ban_key)
        if existing_rec is None:
            _reply(False, f"Account not found: {target_query}")
            return False, ()
        if existing_rec.role == RoleLevel.ADMIN:
            _reply(False, "Cannot ban another admin")
            return False, ()
        rec = account_store.set_status(ban_key, "banned")
        if rec is None:
            _reply(False, f"Account not found: {target_query}")
            return False, ()
        if target is not None:
            if target.session_id > 0:
                ban_notice = ChatEvent(
                    speaker_entity_id=0,
                    speaker_name="SYSTEM",
                    text="你的账号已被管理员封禁，即将断开连接",
                    is_system=True,
                )
                per_session.setdefault(target.session_id, []).append(
                    msgspec.msgpack.encode(ban_notice)
                )
                kicked_sids.append(target.session_id)
            elif kicked_eids_out is not None:
                kicked_eids_out.append(target.entity_id)
            dirty = True
        _reply(True, f"Banned {ban_key}")
    elif cmd == "/unban":
        if len(args) < 1:
            _reply(False, "Usage: /unban <email|soul_id>")
            return False, ()
        target_query = " ".join(args)
        existing_rec = account_store.get_by_identifier(target_query)
        if existing_rec is None:
            _reply(False, f"Account not found: {target_query}")
            return False, ()
        if existing_rec.status != "banned":
            _reply(False, f"Account is not banned (status={existing_rec.status})")
            return False, ()
        rec = account_store.set_status(existing_rec.email, "active")
        if rec is not None:
            _reply(True, f"Unbanned {target_query}")
        else:
            _reply(False, f"Account not found: {target_query}")
    elif cmd == "/vog":
        actor.vog_enabled = not actor.vog_enabled
        if actor.session_id > 0:
            vog_pkt = VogStateUpdate(enabled=actor.vog_enabled, center_x=actor.x, center_y=actor.y)
            per_session.setdefault(actor.session_id, []).append(msgspec.msgpack.encode(vog_pkt))
        _reply(True, f"VOG={'ON' if actor.vog_enabled else 'OFF'}")
    else:
        _reply(False, f"Unknown or malformed admin command: {cmd}")
    return dirty, tuple(kicked_sids)


def _find_player(entities: EntityTable, token: str) -> PlayerEntity | None:
    if token.isdigit():
        return entities.get_by_entity_id(int(token))
    low = token.strip().lower()
    if not low:
        return None
    for e in entities.all_entities():
        if e.account_email and e.account_email.lower() == low:
            return e
        if e.soul_id and e.soul_id.lower() == low:
            return e
        if e.character_name and e.character_name.lower() == low:
            return e
        if e.identifier.lower() == low:
            return e
    return None
