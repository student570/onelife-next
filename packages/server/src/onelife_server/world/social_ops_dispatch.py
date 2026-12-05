"""Chat, social, property, advanced, and admin slash-command dispatcher."""

from __future__ import annotations

import difflib
from collections.abc import Callable
from typing import TYPE_CHECKING

from onelife_schema import AdminCommand, RoleLevel, SayChat, SocialCommand

from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.social_ops_commands import send_social_sys
from onelife_server.world.timing_wheel import DEFAULT_EPOCH_SECONDS

if TYPE_CHECKING:
    from onelife_schema import ServerWorldBundle, TileDelta

    from onelife_server.auth.account_store import AccountStore
    from onelife_server.core.transition_engine import TransitionIndex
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
    "可用指令列表:\n"
    "  基础与生存: /help /die /home /kin /bandage /heal /write <内容> /read\n"
    "  家族与领袖: /name <名> /lead <名> /leader <名> /follow <名> "
    "/unfol /unfollow /exile <名> /order <号令>\n"
    "  领地与信任: /prop <info|trust|untrust|release> /trust <名> /untrust <名>\n"
    "  社交与羁绊: /invite <lover|bestie|bro|family> [名] "
    "/accept /decline /rel /unrel /find /soul\n"
    "  诅咒与宽恕: /curse <名> /forgive <名>\n"
    "  角色表情: /happy /sad /mad /angry /ill /joy /shock /love /wink /blush\n"
    "  发言指令: I AM <名> | YOU ARE <名> | CURSE <名> | CURSE YOU <名> | FORGIVE <名>\n"
    "  分类详查: /help <基础|家族|领地|社交|表情>"
)
_HELP_SECTIONS: dict[str, str] = {
    "基础": (
        "【基础与生存指令】\n"
        "  /help [分类] — 查看指令总览或指定分类详情\n"
        "  /home — 查看家园坐标、距离与方位\n"
        "  /kin — 查看亲属与家族信息\n"
        "  /bandage / /heal — 使用绷带或治疗伤势\n"
        "  /write <内容> / /read — 书写或阅读纸张/墓碑/告示\n"
        "  /die — 结束当前生命"
    ),
    "家族": (
        "【家族与领袖指令】\n"
        "  /name <名> 或 I AM <名> — 自命名（夏娃>=14岁，其他>=18岁）\n"
        "  YOU ARE <名> — 母亲为附近 8 格内无名子女命名\n"
        "  /follow <名> / /unfollow — 追随或取消追随领袖\n"
        "  /lead <名> / /leader <名> — 查看或指定领袖\n"
        "  /exile <名> / /order <号令> — 领袖流放成员或发布号令\n"
        "  /curse <名> / /forgive <名> — 诅咒或宽恕玩家"
    ),
    "领地": (
        "【领地与信任指令】\n"
        "  /prop info — 查看当前所在领地信息\n"
        "  /prop trust <名> 或 /trust <名> — 授权玩家访问你的领地\n"
        "  /prop untrust <名> 或 /untrust <名> — 取消玩家领地授权\n"
        "  /prop release — 主动释放名下领地"
    ),
    "社交": (
        "【社交与羁绊指令】\n"
        "  /invite <lover|bestie|bro|family> [名] — 发起恋人/朋友/兄弟/家人邀约\n"
        "  /accept / /decline — 接受或拒绝收到的邀约\n"
        "  /rel — 查看当前所有社交羁绊\n"
        "  /unrel [名] — 解除与指定或最近伙伴的关系\n"
        "  /find — 查看在线伙伴的距离与方位\n"
        "  /soul — 查看个人灵魂 ID（满 18 岁可见）"
    ),
    "表情": ("【角色表情指令】\n  /happy /sad /mad /angry /ill /joy /shock /love /wink /blush"),
}
_HELP_CATEGORY_ALIASES: dict[str, str] = {
    "基础": "基础",
    "生存": "基础",
    "basic": "基础",
    "base": "基础",
    "survival": "基础",
    "家族": "家族",
    "领袖": "家族",
    "family": "家族",
    "lineage": "家族",
    "leader": "家族",
    "领地": "领地",
    "信任": "领地",
    "prop": "领地",
    "property": "领地",
    "land": "领地",
    "trust": "领地",
    "社交": "社交",
    "羁绊": "社交",
    "social": "社交",
    "bond": "社交",
    "bonds": "社交",
    "表情": "表情",
    "emote": "表情",
    "emotes": "表情",
    "emoji": "表情",
}
_ALL_PLAYER_SLASH_OPS: tuple[str, ...] = (
    "/help",
    "/die",
    "/home",
    "/kin",
    "/bandage",
    "/heal",
    "/write",
    "/read",
    "/name",
    "/lead",
    "/leader",
    "/follow",
    "/unfol",
    "/unfollow",
    "/exile",
    "/order",
    "/prop",
    "/trust",
    "/untrust",
    "/invite",
    "/accept",
    "/decline",
    "/rel",
    "/unrel",
    "/find",
    "/soul",
    "/curse",
    "/forgive",
    "/happy",
    "/sad",
    "/mad",
    "/angry",
    "/ill",
    "/joy",
    "/shock",
    "/love",
    "/wink",
    "/blush",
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
    transition_index: TransitionIndex | None = None,
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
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
            prev_name = actor.character_name
            social.handle_command(actor, msg, entities, now_ms, per_session, append_events)
            if actor.character_name != prev_name:
                entity_dirty = True
                social.notify_partners_update(actor.entity_id, entities, per_session)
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
                epoch_seconds=epoch_seconds,
            )
            if dirty:
                entity_dirty = True
            disconnect_sids.extend(kicked)
        elif isinstance(msg, SayChat):
            txt = msg.text.replace("\u3000", " ").strip()
            if txt.startswith("／"):
                txt = "/" + txt[1:]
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
                    transition_index=transition_index,
                    epoch_seconds=epoch_seconds,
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
                topic = first_split[1].strip().lower() if len(first_split) > 1 else ""
                if topic:
                    cat = _HELP_CATEGORY_ALIASES.get(topic)
                    if cat is not None:
                        send_social_sys(actor, _HELP_SECTIONS[cat], per_session)
                    else:
                        send_social_sys(
                            actor,
                            f"未知帮助分类: {topic}，可选分类: 基础 / 家族 / 领地 / 社交 / 表情",
                            per_session,
                        )
                else:
                    help_text = PLAYER_COMMAND_HELP
                    if actor.role == RoleLevel.ADMIN:
                        help_text = f"{help_text}\n{ADMIN_COMMAND_HELP}"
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
                    social.notify_partners_update(actor.entity_id, entities, per_session)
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
                    epoch_seconds=epoch_seconds,
                )
                if dirty:
                    entity_dirty = True
                disconnect_sids.extend(kicked)
            elif txt.startswith("/"):
                candidates = list(_ALL_PLAYER_SLASH_OPS)
                if actor.role == RoleLevel.ADMIN:
                    candidates.extend(_ADMIN_SLASH_OPS)
                suggestions = difflib.get_close_matches(head, candidates, n=2, cutoff=0.6)
                if suggestions:
                    sug_str = " 或 ".join(suggestions)
                    unk_msg = f"未知命令: {head}，你可能想输入: {sug_str}；输入 /help 查看可用命令"
                else:
                    unk_msg = f"未知命令: {head}，输入 /help 查看可用命令"
                send_social_sys(actor, unk_msg, per_session)
            else:
                prev_names = {
                    e.entity_id: e.character_name
                    for e in entities.all_entities()
                    if social.bond_count(e.entity_id) > 0
                }
                if handle_say_or_self_name(actor, txt, entities, per_session):
                    entity_dirty = True
                    for eid, old_name in prev_names.items():
                        renamed = entities.get_by_entity_id(eid)
                        if renamed is not None and renamed.character_name != old_name:
                            social.notify_partners_update(eid, entities, per_session)
    return entity_dirty, disconnect_sids
