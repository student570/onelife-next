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
from onelife_server.core.physiology import compute_food_capacity
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.biome_gen import generate_chunk_if_absent
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.timing_wheel import DecayTimingWheel

ADMIN_COMMAND_HELP = "/help /who /pos /tp /summon /spawn /age /heal /say /kick /ban /unban /vog"


def _populate_aoi(
    grid: ChunkGrid,
    x: int,
    y: int,
    world_bundle: ServerWorldBundle,
    world_seed: int,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
) -> None:
    for coord in ChunkGrid.iter_aoi_coords(x, y):
        if ensure_chunk_fn is not None:
            ensure_chunk_fn(coord)
        else:
            generate_chunk_if_absent(grid, coord, world_bundle, world_seed)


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

    append_events.append(AppendEvent("admin_audit", now_ms, audit_payload))
    parts = raw_command.strip().split()
    if not parts:
        return False, ()
    cmd = parts[0].lower()
    args = parts[1:]
    dirty = False
    kicked_sids: list[int] = []

    def _reply(ok: bool, text: str) -> None:
        if actor.session_id > 0:
            per_session.setdefault(actor.session_id, []).append(
                msgspec.msgpack.encode(AdminResponse(ok=ok, text=text))
            )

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
        _move_with_carry(actor, nx, ny, entities)
        _populate_aoi(grid, nx, ny, world_bundle, world_seed, ensure_chunk_fn=ensure_chunk_fn)
        if actor.vog_enabled and actor.session_id > 0:
            vog_pkt = VogStateUpdate(enabled=True, center_x=actor.x, center_y=actor.y)
            per_session.setdefault(actor.session_id, []).append(msgspec.msgpack.encode(vog_pkt))
        dirty = True
        _reply(True, f"Teleported to ({actor.x}, {actor.y})")
    elif cmd == "/summon":
        if len(args) < 1:
            _reply(False, "Usage: /summon <name|id>")
            return False, ()
        target = _find_player(entities, args[0])
        if target is None:
            _reply(False, "Target not found")
        else:
            _move_with_carry(target, actor.x, actor.y, entities)
            _populate_aoi(
                grid, target.x, target.y, world_bundle, world_seed, ensure_chunk_fn=ensure_chunk_fn
            )
            if target.vog_enabled and target.session_id > 0:
                vog_pkt = VogStateUpdate(enabled=True, center_x=target.x, center_y=target.y)
                per_session.setdefault(target.session_id, []).append(
                    msgspec.msgpack.encode(vog_pkt)
                )
            dirty = True
            _reply(True, f"Summoned {target.character_name or target.identifier}")
    elif cmd == "/spawn":
        if len(args) < 1:
            _reply(False, "Usage: /spawn <object_id>")
            return False, ()
        try:
            oid = int(args[0])
        except ValueError:
            _reply(False, "Invalid object_id for /spawn")
            return False, ()
        if oid not in world_bundle.objects:
            _reply(False, f"Unknown object_id: {oid}")
            return False, ()
        tx, ty = actor.x + 1, actor.y
        cc, _ = world_to_chunk(tx, ty)
        if ensure_chunk_fn is not None:
            ensure_chunk_fn(cc)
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
        dirty = True
        warn = " (warning: age >= 60 triggers old_age death)" if new_age >= 60.0 else ""
        _reply(True, f"Age set to {actor.age} (max_food={actor.max_food}){warn}")
    elif cmd == "/heal":
        actor.food = actor.max_food
        actor.starving_since_ms = 0
        actor.bleeding_until_ms = 0
        actor.bleed_lethal_at_ms = 0
        actor.alcohol_until_ms = 0
        dirty = True
        _reply(True, f"Healed to {actor.food}/{actor.max_food}")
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
        target = _find_player(entities, args[0])
        if target is None:
            _reply(False, "Target not found")
        elif target.entity_id == actor.entity_id:
            _reply(False, "Cannot kick yourself")
        elif target.role == RoleLevel.ADMIN:
            _reply(False, "Cannot kick another admin")
        else:
            if target.session_id > 0:
                kicked_sids.append(target.session_id)
            elif kicked_eids_out is not None:
                kicked_eids_out.append(target.entity_id)
            dirty = True
            _reply(True, f"Kicked {target.character_name or target.identifier}")
    elif cmd == "/ban":
        if len(args) < 1:
            _reply(False, "Usage: /ban <name|email|id>")
            return False, ()
        target = _find_player(entities, args[0])
        if target is not None and target.entity_id == actor.entity_id:
            _reply(False, "Cannot ban yourself")
            return False, ()
        if target is not None and target.role == RoleLevel.ADMIN:
            _reply(False, "Cannot ban another admin")
            return False, ()
        ban_key = (
            (target.account_email or target.soul_id or target.identifier)
            if target is not None
            else args[0]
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
            _reply(False, f"Account not found: {args[0]}")
            return False, ()
        if existing_rec.role == RoleLevel.ADMIN:
            _reply(False, "Cannot ban another admin")
            return False, ()
        rec = account_store.set_status(ban_key, "banned")
        if rec is None:
            _reply(False, f"Account not found: {args[0]}")
            return False, ()
        if target is not None:
            if target.session_id > 0:
                kicked_sids.append(target.session_id)
            elif kicked_eids_out is not None:
                kicked_eids_out.append(target.entity_id)
            dirty = True
        _reply(True, f"Banned {ban_key}")
    elif cmd == "/unban":
        if len(args) < 1:
            _reply(False, "Usage: /unban <email|soul_id>")
            return False, ()
        rec = account_store.set_status(args[0], "active")
        if rec is not None:
            _reply(True, f"Unbanned {args[0]}")
        else:
            _reply(False, f"Account not found: {args[0]}")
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
