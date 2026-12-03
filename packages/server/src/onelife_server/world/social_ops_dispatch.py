"""Chat, social, property, advanced, and admin slash-command dispatcher."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from onelife_schema import AdminCommand, RoleLevel, SayChat, SocialCommand

from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.social_ops_commands import send_social_sys

if TYPE_CHECKING:
    from onelife_schema import ServerWorldBundle, TileDelta

    from onelife_server.auth.account_store import AccountStore
    from onelife_server.world.advanced_ops import AdvancedWorldState
    from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
    from onelife_server.world.property_ops import PropertyManager
    from onelife_server.world.social_ops import SocialManager
    from onelife_server.world.timing_wheel import DecayTimingWheel

_SOCIAL_SLASH_OPS: frozenset[str] = frozenset(
    {"/invite", "/accept", "/decline", "/unrel", "/find", "/rel", "/soul", "/name"}
)
_ADMIN_SLASH_OPS: frozenset[str] = frozenset(
    {
        "/who",
        "/pos",
        "/tp",
        "/summon",
        "/spawn",
        "/give",
        "/age",
        "/heal",
        "/say",
        "/kick",
        "/ban",
        "/unban",
        "/vog",
    }
)
PLAYER_COMMAND_HELP: str = (
    "可用命令: /help /die /home /kin /bandage /heal /write <内容> /read "
    "/lead <名> /leader <名> /follow <名> /unfol /unfollow /exile <名> /order <号令> "
    "/name <名> /curse <名> /forgive <名> "
    "/prop <info|trust|untrust|release> /trust <名> /untrust <名> "
    "/invite <lover|bestie|bro|family> [名] /accept /decline /rel /unrel /find /soul "
    "| 表情: /happy /sad /mad /angry /ill /joy /shock /love /wink /blush "
    "| 发言指令: I AM <名> / YOU ARE <名> / CURSE <名> / CURSE YOU <名> / FORGIVE <名>"
)


def _format_home_status(actor: PlayerEntity) -> str:
    if not actor.has_home:
        return "尚未设置家园标记，请制作并放置家园标记（Home Marker）到地面以设定家园位置"
    dx = actor.home_x - actor.x
    dy = actor.home_y - actor.y
    dist = max(abs(dx), abs(dy))
    if dx == 0 and dy == 0:
        return f"家园坐标: ({actor.home_x}, {actor.home_y})，距离 0 格（就在当前位置）"
    ew = "东" if dx > 0 else ("西" if dx < 0 else "")
    ns = "北" if dy > 0 else ("南" if dy < 0 else "")
    direction = f"{ew}{ns}" if (ew and ns) else (ew or ns)
    return (
        f"家园坐标: ({actor.home_x}, {actor.home_y})，"
        f"距当前位置 {dist} 格，方位: {direction} (Δ{dx:+d}, {dy:+d})"
    )


def dispatch_chat_social_admin(
    pending: list[tuple[int, object]],
    *,
    entities: EntityTable,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    world_bundle: ServerWorldBundle,
    world_seed: int,
    schedule_tile_fn: Callable[[int, int, int, int], int],
    account_store: AccountStore,
    social: SocialManager,
    now_ms: int,
    per_session: dict[int, list[bytes]],
    append_events: list[AppendEvent],
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    advanced: AdvancedWorldState | None = None,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    kicked_eids_out: list[int] | None = None,
    suicide_eids_out: list[int] | None = None,
    property_manager: PropertyManager | None = None,
) -> tuple[bool, list[int]]:
    """Process queued SayChat, SocialCommand, and AdminCommand messages for this tick."""
    from onelife_server.world.admin_ops import ADMIN_COMMAND_HELP, handle_admin_command
    from onelife_server.world.advanced_ops import handle_advanced_chat
    from onelife_server.world.property_ops import handle_property_chat
    from onelife_server.world.soul_ops import handle_say_or_self_name

    entity_dirty = False
    disconnect_sids: list[int] = []

    for sid, msg in pending:
        actor = entities.get_by_session(sid)
        if actor is None:
            continue
        if isinstance(msg, SocialCommand):
            social.handle_command(actor, msg, entities, now_ms, per_session, append_events)
        elif isinstance(msg, AdminCommand):
            dirty, kicked = handle_admin_command(
                actor,
                msg.raw_command,
                entities=entities,
                grid=grid,
                timing_wheel=timing_wheel,
                world_bundle=world_bundle,
                world_seed=world_seed,
                schedule_tile_fn=schedule_tile_fn,
                account_store=account_store,
                now_ms=now_ms,
                per_session=per_session,
                append_events=append_events,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
                ensure_chunk_fn=ensure_chunk_fn,
                kicked_eids_out=kicked_eids_out,
            )
            if dirty:
                entity_dirty = True
            disconnect_sids.extend(kicked)
        elif isinstance(msg, SayChat):
            txt = msg.text.strip()
            first_tok = txt.split(maxsplit=1)[0].lower() if txt else ""
            if actor.age < 3.0 and first_tok in (
                "/write",
                "/lead",
                "/leader",
                "/follow",
                "/exile",
                "/order",
            ):
                send_social_sys(actor, "未满 3 岁无法执行该指令", per_session)
                continue
            if property_manager is not None:
                prop_handled, prop_reply = handle_property_chat(
                    property_manager,
                    actor,
                    txt,
                    entities,
                    grid,
                    social._find_target,  # pyright: ignore[reportPrivateUsage]
                    world_objects=world_bundle.objects,
                    now_ms=now_ms,
                    per_session=per_session,
                )
                if prop_handled:
                    if prop_reply:
                        send_social_sys(actor, prop_reply, per_session)
                    continue
            if advanced is not None:
                handled, adv_dirty, adv_reply = handle_advanced_chat(
                    advanced,
                    actor,
                    txt,
                    entities,
                    grid,
                    social._find_target,  # pyright: ignore[reportPrivateUsage]
                    world_objects=world_bundle.objects,
                    now_ms=now_ms,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                    per_session=per_session,
                    property_manager=property_manager,
                )
                if handled:
                    if adv_dirty:
                        entity_dirty = True
                    if adv_reply:
                        send_social_sys(actor, adv_reply, per_session)
                    continue
            first_split = txt.split(maxsplit=1)
            head = first_split[0].lower() if first_split else ""
            if head == "/help":
                help_text = PLAYER_COMMAND_HELP
                if actor.role == RoleLevel.ADMIN:
                    help_text = f"{help_text} | 管理命令: {ADMIN_COMMAND_HELP}"
                send_social_sys(actor, help_text, per_session)
            elif head == "/die":
                if suicide_eids_out is not None:
                    suicide_eids_out.append(actor.entity_id)
                else:
                    send_social_sys(actor, "你选择了结束这一生...", per_session)
            elif head == "/home":
                send_social_sys(actor, _format_home_status(actor), per_session)
            elif head in _SOCIAL_SLASH_OPS:
                op = head[1:]
                rest = first_split[1].strip() if len(first_split) > 1 else ""
                if op == "invite":
                    inv_parts = rest.split(maxsplit=1) if rest else []
                    btype = inv_parts[0].lower() if inv_parts else ""
                    targ = inv_parts[1].strip() if len(inv_parts) > 1 else ""
                else:
                    btype = ""
                    targ = rest
                prev_name = actor.character_name
                social.handle_command(
                    actor,
                    SocialCommand(op=op, bond_type=btype, target=targ),
                    entities,
                    now_ms,
                    per_session,
                    append_events,
                    echo_rel_chat=True,
                )
                if actor.character_name != prev_name:
                    entity_dirty = True
            elif head in _ADMIN_SLASH_OPS:
                dirty, kicked = handle_admin_command(
                    actor,
                    txt,
                    entities=entities,
                    grid=grid,
                    timing_wheel=timing_wheel,
                    world_bundle=world_bundle,
                    world_seed=world_seed,
                    schedule_tile_fn=schedule_tile_fn,
                    account_store=account_store,
                    now_ms=now_ms,
                    per_session=per_session,
                    append_events=append_events,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                    ensure_chunk_fn=ensure_chunk_fn,
                    kicked_eids_out=kicked_eids_out,
                )
                if dirty:
                    entity_dirty = True
                disconnect_sids.extend(kicked)
            elif txt.startswith("/"):
                send_social_sys(actor, f"未知命令: {head}，输入 /help 查看可用命令", per_session)
            else:
                if handle_say_or_self_name(actor, txt, entities, per_session):
                    entity_dirty = True
    return entity_dirty, disconnect_sids
