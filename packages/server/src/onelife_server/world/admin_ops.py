"""In-game admin commands (/help /who /pos /tp /summon /spawn /age /heal /say /kick /ban) & VOG."""

from __future__ import annotations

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
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.admin_ops_commands import (
    compute_auto_decay_eta_ms as _compute_auto_decay_eta_ms,
)
from onelife_server.world.admin_ops_commands import (
    find_player as _find_player,
)
from onelife_server.world.admin_ops_commands import (
    find_unblocked_tile as _find_unblocked_tile,
)
from onelife_server.world.admin_ops_commands import (
    handle_age_command,
    handle_moderation_command,
    handle_spawn_or_give,
    send_admin_reply,
    sync_vog_after_move,
)
from onelife_server.world.biome_gen import generate_chunk_if_absent
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.timing_wheel import DEFAULT_EPOCH_SECONDS, DecayTimingWheel

ADMIN_COMMAND_HELP = (
    "管理指令列表:\n"
    "  查看: /help /who /pos\n"
    "  传送与视角: /tp <x> <y> | /tp <玩家> | /summon <玩家> | /vog\n"
    "  物品与角色: /spawn <物品> | /give <玩家> <物品> | /age [玩家] <年龄> | /heal [玩家]\n"
    "  广播与封禁: /say <公告> | /kick <玩家> | /ban <玩家> | /unban <玩家>"
)

_ = _compute_auto_decay_eta_ms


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
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
) -> tuple[bool, tuple[int, ...]]:
    """Execute in-game admin command; returns `(entity_dirty, disconnect_session_ids)`."""
    audit_payload = msgspec.msgpack.encode(
        {
            "action": "ingame_admin_cmd",
            "actor": actor.account_email or actor.identifier,
            "entity_id": actor.entity_id,
            "role": str(actor.role),
            "cmd": raw_command[:256],
        }
    )
    if actor.role != RoleLevel.ADMIN:
        append_events.append(AppendEvent("admin_denied", now_ms, audit_payload))
        resp = AdminResponse(ok=False, text="权限不足 (Admin required)")
        if actor.session_id > 0:
            per_session.setdefault(actor.session_id, []).append(msgspec.msgpack.encode(resp))
        return False, ()

    cleaned = raw_command.replace("\u3000", " ").strip()
    if cleaned.startswith("／"):
        cleaned = "/" + cleaned[1:]
    parts = cleaned.split()
    if not parts:
        send_admin_reply(actor, False, "Empty admin command", per_session)
        return False, ()
    append_events.append(AppendEvent("admin_audit", now_ms, audit_payload))
    cmd = parts[0].lower()
    if not cmd.startswith("/"):
        cmd = "/" + cmd
    args = parts[1:]
    dirty = False
    kicked_sids: list[int] = []

    if cmd == "/help":
        send_admin_reply(actor, True, ADMIN_COMMAND_HELP, per_session)
    elif cmd == "/who":
        names = [
            f"{e.entity_id}:{e.character_name or e.identifier}({e.x},{e.y})"
            for e in entities.all_entities()
        ]
        send_admin_reply(actor, True, ", ".join(names), per_session)
    elif cmd == "/pos":
        send_admin_reply(actor, True, f"({actor.x}, {actor.y})", per_session)
    elif cmd == "/tp":
        if not args:
            send_admin_reply(actor, False, "Usage: /tp <x> <y> or /tp <name|id>", per_session)
            return False, ()
        tp_target_label = ""
        nx = 0
        ny = 0
        coords_ok = False
        if len(args) == 2:
            try:
                nx, ny = int(args[0]), int(args[1])
                coords_ok = True
            except ValueError:
                coords_ok = False
        if not coords_ok:
            target = _find_player(entities, " ".join(args))
            if target is None:
                send_admin_reply(actor, False, "Target not found", per_session)
                return False, ()
            nx, ny = target.x, target.y
            tp_target_label = f"{target.character_name or target.identifier} "
        if abs(nx) > 10_000_000 or abs(ny) > 10_000_000:
            send_admin_reply(actor, False, "Coordinates out of bounds", per_session)
            return False, ()
        _populate_aoi(grid, nx, ny, world_bundle, world_seed, ensure_chunk_fn=ensure_chunk_fn)
        ux, uy = _find_unblocked_tile(
            grid, world_bundle, world_seed, nx, ny, ensure_chunk_fn=ensure_chunk_fn
        )
        _move_with_carry(actor, ux, uy, entities)
        if (ux, uy) != (nx, ny):
            _populate_aoi(grid, ux, uy, world_bundle, world_seed, ensure_chunk_fn=ensure_chunk_fn)
        sync_vog_after_move(actor, per_session)
        dirty = True
        send_admin_reply(
            actor, True, f"Teleported to {tp_target_label}({actor.x}, {actor.y})", per_session
        )
    elif cmd == "/summon":
        if len(args) < 1:
            send_admin_reply(actor, False, "Usage: /summon <name|id>", per_session)
            return False, ()
        target = _find_player(entities, " ".join(args))
        if target is None:
            send_admin_reply(actor, False, "Target not found", per_session)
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
            sync_vog_after_move(target, per_session)
            dirty = True
            send_admin_reply(
                actor, True, f"Summoned {target.character_name or target.identifier}", per_session
            )
    elif cmd in ("/spawn", "/give"):
        dirty = handle_spawn_or_give(
            actor,
            cmd,
            args,
            entities=entities,
            grid=grid,
            timing_wheel=timing_wheel,
            world_bundle=world_bundle,
            schedule_tile_fn=schedule_tile_fn,
            now_ms=now_ms,
            per_session=per_session,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            ensure_chunk_fn=ensure_chunk_fn,
            epoch_seconds=epoch_seconds,
        )
    elif cmd == "/age":
        dirty = handle_age_command(
            actor,
            args,
            entities=entities,
            grid=grid,
            world_bundle=world_bundle,
            world_seed=world_seed,
            per_session=per_session,
            ensure_chunk_fn=ensure_chunk_fn,
        )
    elif cmd == "/heal":
        target = actor
        if args:
            found = _find_player(entities, " ".join(args))
            if found is None:
                send_admin_reply(actor, False, "Target not found", per_session)
                return False, ()
            target = found
        target.food = target.max_food
        target.starving_since_ms = 0
        target.bleeding_until_ms = 0
        target.bleed_lethal_at_ms = 0
        target.last_attacker_entity_id = 0
        target.last_hazard_object_id = 0
        target.fever_until_ms = 0
        target.fever_object_id = 0
        if target.emote == "ill":
            target.emote = ""
            target.emote_until_ms = 0
        target.alcohol_until_ms = 0
        dirty = True
        if target.entity_id == actor.entity_id:
            send_admin_reply(actor, True, f"Healed to {target.food}/{target.max_food}", per_session)
        else:
            tname = target.character_name or target.identifier
            send_admin_reply(
                actor, True, f"Healed {tname} to {target.food}/{target.max_food}", per_session
            )
    elif cmd == "/say":
        if not args:
            send_admin_reply(actor, False, "Usage: /say <text>", per_session)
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
        send_admin_reply(actor, True, "Broadcast sent", per_session)
    elif cmd in ("/kick", "/ban", "/unban"):
        dirty, kicked_sids = handle_moderation_command(
            actor,
            cmd,
            args,
            entities=entities,
            account_store=account_store,
            per_session=per_session,
            kicked_eids_out=kicked_eids_out,
        )
    elif cmd == "/vog":
        actor.vog_enabled = not actor.vog_enabled
        actor.aoi_chunks.clear()
        if actor.session_id > 0:
            vog_pkt = VogStateUpdate(enabled=actor.vog_enabled, center_x=actor.x, center_y=actor.y)
            per_session.setdefault(actor.session_id, []).append(msgspec.msgpack.encode(vog_pkt))
        send_admin_reply(actor, True, f"VOG={'ON' if actor.vog_enabled else 'OFF'}", per_session)
    else:
        send_admin_reply(actor, False, f"Unknown or malformed admin command: {cmd}", per_session)
    return dirty, tuple(kicked_sids)
