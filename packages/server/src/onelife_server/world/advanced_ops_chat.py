"""Phase D chat & slash command handlers: CURSE/FORGIVE, emotes, /write, /read, /lead, /order."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ChatEvent, RoleLevel, ServerObjectDef, TileDelta

from onelife_server.world._r5_writing_ops import write_held_metadata_impl
from onelife_server.world.advanced_ops_hazards import (
    format_healed_notice,
    is_antivenom_item,
    is_writable_object,
    public_label,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lineage import compute_kinship_label
from onelife_server.world.timing_wheel import DEFAULT_EPOCH_SECONDS

if TYPE_CHECKING:
    from onelife_server.core.transition_engine import TransitionIndex
    from onelife_server.world.advanced_ops import AdvancedWorldState
    from onelife_server.world.property_ops import PropertyManager
    from onelife_server.world.timing_wheel import DecayTimingWheel

SUPPORTED_EMOTES: frozenset[str] = frozenset(
    {"happy", "sad", "mad", "ill", "joy", "shock", "love", "wink", "blush"}
)
EMOTE_ALIASES: dict[str, str] = {
    "angry": "mad",
    "smile": "happy",
    "cry": "sad",
    "frown": "sad",
    "surprised": "shock",
    "sick": "ill",
    "heart": "love",
    "shy": "blush",
}
EMOTE_DURATION_MS: int = 8_000
ORDER_BROADCAST_RADIUS: int = 16
LEAD_MAX_RADIUS: int = 16

SLASH_CURSE_YOU_RE = re.compile(r"^/CURSE\s+YOU(?:\s+(.*))?$", re.IGNORECASE)
SLASH_CURSE_SHORT_RE = re.compile(r"^/CURSE(?:\s+(.*))?$", re.IGNORECASE)
SLASH_FORGIVE_RE = re.compile(r"^/FORGIVE(?:\s+(.*))?$", re.IGNORECASE)
CURSE_YOU_RE = re.compile(r"^CURSE\s+YOU(?:\s+(.*))?$")
CURSE_SHORT_RE = re.compile(r"^CURSE(?:\s+(.*))?$")
FORGIVE_RE = re.compile(r"^FORGIVE(?:\s+(.*))?$")


def handle_advanced_chat(
    state: AdvancedWorldState,
    actor: PlayerEntity,
    txt: str,
    entities: EntityTable,
    grid: ChunkGrid,
    find_target_fn: Callable[[PlayerEntity, str, EntityTable], PlayerEntity | None],
    *,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
    now_ms: int = 0,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]] | None = None,
    per_session: dict[int, list[bytes]] | None = None,
    property_manager: PropertyManager | None = None,
    transition_index: TransitionIndex | None = None,
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
    timing_wheel: DecayTimingWheel | None = None,
) -> tuple[bool, bool, str | None]:
    """Handle Phase D chat/slash ops: CURSE/FORGIVE, /write, /read, /lead, /exile, /bandage, emotes.

    Returns `(handled, entity_dirty, reply_text)`.
    """
    stripped = txt.strip()
    if not stripped:
        return False, False, None

    is_slash_curse = stripped.startswith("/")
    if is_slash_curse:
        curse_you_m = SLASH_CURSE_YOU_RE.match(stripped)
        curse_short_m = SLASH_CURSE_SHORT_RE.match(stripped) if curse_you_m is None else None
        forgive_m = (
            SLASH_FORGIVE_RE.match(stripped)
            if (curse_you_m is None and curse_short_m is None)
            else None
        )
    else:
        curse_you_m = CURSE_YOU_RE.match(stripped)
        curse_short_m = CURSE_SHORT_RE.match(stripped) if curse_you_m is None else None
        forgive_m = (
            FORGIVE_RE.match(stripped) if (curse_you_m is None and curse_short_m is None) else None
        )
    if curse_you_m is not None or curse_short_m is not None or forgive_m is not None:
        is_curse = forgive_m is None
        matched = curse_you_m or curse_short_m or forgive_m
        targ_name = (matched.group(1) or "").strip() if matched is not None else ""
        if not targ_name:
            if actor.age < 3.0:
                return True, False, "未满 3 岁无法执行该指令"
            usage = (
                "用法: CURSE <玩家名|ID> 或 CURSE YOU <玩家名|ID>"
                if is_curse
                else "用法: FORGIVE <玩家名|ID>"
            )
            return True, False, usage
        target = find_target_fn(actor, targ_name, entities)
        if not isinstance(target, PlayerEntity):
            if not is_slash_curse:
                return False, False, None
            if actor.age < 3.0:
                return True, False, "未满 3 岁无法执行该指令"
            return True, False, "未找到目标玩家"
        if actor.age < 3.0:
            return True, False, "未满 3 岁无法执行该指令"
        ok, msg = state.apply_curse(actor, target, delta=1 if is_curse else -1)
        if ok and is_curse and per_session is not None:
            speaker_label = public_label(actor)
            curse_evt = ChatEvent(
                speaker_entity_id=actor.entity_id,
                speaker_name=speaker_label,
                text=stripped[:128],
                is_curse=True,
            )
            curse_pkt = msgspec.msgpack.encode(curse_evt)
            notified_sids: set[int] = set()
            if target.session_id > 0:
                per_session.setdefault(target.session_id, []).append(curse_pkt)
                notified_sids.add(target.session_id)
            for other in entities.all_entities():
                if other.session_id <= 0 or other.session_id in notified_sids:
                    continue
                near_actor = max(abs(other.x - actor.x), abs(other.y - actor.y)) <= 24
                near_target = max(abs(other.x - target.x), abs(other.y - target.y)) <= 24
                if near_actor or near_target:
                    per_session.setdefault(other.session_id, []).append(curse_pkt)
                    notified_sids.add(other.session_id)
        return True, ok, msg

    if not stripped.startswith("/"):
        return False, False, None

    parts = stripped.split(maxsplit=1)
    head = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    cmd_name = head[1:]

    normalized_emote = EMOTE_ALIASES.get(cmd_name, cmd_name)
    if normalized_emote in SUPPORTED_EMOTES:
        actor.emote = normalized_emote
        actor.emote_until_ms = (now_ms if now_ms > 0 else 1) + EMOTE_DURATION_MS
        return True, True, None
    if head == "/kin" and world_objects is not None:
        kins: list[str] = []
        for other in entities.all_entities():
            if other.entity_id == actor.entity_id:
                continue
            if max(abs(other.x - actor.x), abs(other.y - actor.y)) <= 12:
                rel = compute_kinship_label(actor, other, world_objects)
                if rel:
                    kins.append(f"{public_label(other)}({rel})")
        return True, False, ("附近亲属: " + "、".join(kins) if kins else "附近 12 格内暂无亲属")
    is_bandage = head == "/bandage"
    is_heal_cmd = head == "/heal"
    if is_heal_cmd and actor.role == RoleLevel.ADMIN:
        return False, False, None
    held_heal_obj = (
        world_objects.get(actor.held_object_id)
        if (world_objects is not None and actor.held_object_id > 0)
        else None
    )
    if (is_bandage or is_heal_cmd) and world_objects is not None:
        target = actor
        if arg:
            found = find_target_fn(actor, arg, entities)
            if not isinstance(found, PlayerEntity):
                return True, False, "未找到治疗目标"
            target = found
        was_bleeding = target.bleeding_until_ms > now_ms or target.bleed_lethal_at_ms > 0
        had_fever = target.fever_until_ms > now_ms
        used_antivenom = is_antivenom_item(held_heal_obj)
        ok, msg = state.heal_bleeding(
            actor,
            target,
            world_objects,
            now_ms,
            grid=grid,
            transition_index=transition_index,
            epoch_seconds=epoch_seconds,
        )
        if ok and per_session is not None and target.entity_id != actor.entity_id:
            if target.session_id > 0:
                notice = ChatEvent(
                    speaker_entity_id=0,
                    speaker_name="SYSTEM",
                    text=format_healed_notice(
                        actor,
                        was_bleeding=was_bleeding,
                        had_fever=had_fever,
                        used_antivenom=used_antivenom,
                    ),
                    is_system=True,
                )
                per_session.setdefault(target.session_id, []).append(msgspec.msgpack.encode(notice))
        return True, ok, msg
    if head in ("/write", "/lead", "/leader", "/follow", "/exile", "/order") and actor.age < 3.0:
        return True, False, "未满 3 岁无法执行该指令"
    if head == "/write":
        if not arg:
            return True, False, "用法: /write <铭文内容>"
        if state.is_exiled_near_leader(actor, entities):
            return True, False, "你已被附近领袖流放，无法在此书写或修改铭文"
        if actor.held_object_id > 0:
            held_mid = write_held_metadata_impl(
                state.save_metadata_text,
                actor,
                arg,
                world_objects=world_objects,
                transition_index=transition_index,
                now_ms=now_ms,
                epoch_seconds=epoch_seconds,
            )
            if held_mid > 0:
                return True, True, f"已写入铭文 #{held_mid}: {arg[:32]}"
        prop_guard = (
            property_manager.build_step_guard(
                entities=entities,
                grid=grid,
                world_objects=world_objects,
                now_ms=now_ms,
            )
            if (
                property_manager is not None
                and world_objects is not None
                and property_manager.claim_count() > 0
            )
            else None
        )
        write_coords = (
            (actor.x, actor.y),
            (actor.x, actor.y - 1),
            (actor.x, actor.y + 1),
            (actor.x - 1, actor.y),
            (actor.x + 1, actor.y),
        )
        mid = 0
        denied_msg: str | None = None
        for wx, wy in write_coords:
            tile = grid.get_tile(wx, wy)
            if tile.object_id <= 0:
                continue
            if world_objects is not None:
                wobj = world_objects.get(tile.object_id)
                if wobj is not None and not is_writable_object(wobj):
                    continue
            if prop_guard is not None:
                deny = prop_guard.check_tile_action(actor.entity_id, "use", wx, wy)
                if deny is not None:
                    if denied_msg is None:
                        denied_msg = deny
                    continue
            mid = state.write_metadata(
                grid,
                wx,
                wy,
                arg,
                world_objects=world_objects,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
                transition_index=transition_index,
                timing_wheel=timing_wheel,
                now_ms=now_ms,
                epoch_seconds=epoch_seconds,
            )
            if mid > 0:
                break
        if mid <= 0:
            if denied_msg is not None:
                return True, False, denied_msg
            return True, False, "当前格及相邻格没有可书写铭文的物体"
        return True, False, f"已写入铭文 #{mid}: {arg[:32]}"
    if head == "/read":
        if arg:
            coord_parts = arg.split()
            if len(coord_parts) != 2:
                return True, False, "用法: /read [x y]"
            try:
                tx, ty = int(coord_parts[0]), int(coord_parts[1])
            except ValueError:
                return True, False, "用法: /read [x y]"
            if abs(tx - actor.x) + abs(ty - actor.y) > 1:
                return True, False, "目标格距离过远（仅可读取当前格或相邻格铭文）"
            target_content = state.read_metadata(grid, tx, ty)
            return (
                True,
                False,
                f"铭文内容: {target_content}" if target_content else "目标格没有铭文",
            )
        if actor.held_object_id > 0 and actor.held_metadata_id > 0:
            held_content = state.metadata_texts.get(actor.held_metadata_id, "")
            if held_content:
                return True, False, f"铭文内容: {held_content}"
        read_coords = (
            (actor.x, actor.y),
            (actor.x, actor.y - 1),
            (actor.x, actor.y + 1),
            (actor.x - 1, actor.y),
            (actor.x + 1, actor.y),
        )
        content = ""
        for rx, ry in read_coords:
            content = state.read_metadata(grid, rx, ry)
            if content:
                break
        return True, False, (f"铭文内容: {content}" if content else "当前格及相邻格没有铭文")
    if head in ("/lead", "/leader", "/follow"):
        if not arg:
            return True, False, f"用法: {head} <玩家名|ID>"
        target = find_target_fn(actor, arg, entities)
        if not isinstance(target, PlayerEntity):
            return True, False, "未找到领袖目标"
        if max(abs(target.x - actor.x), abs(target.y - actor.y)) > LEAD_MAX_RADIUS:
            return True, False, f"距离过远，须在 {LEAD_MAX_RADIUS} 格内才能认主"
        ok, msg = state.set_leader(actor, target, entities=entities)
        return True, ok, msg
    if head in ("/unfol", "/unfollow"):
        ok, msg = state.set_leader(actor, None)
        return True, ok, msg
    if head == "/order":
        if not arg:
            return True, False, "用法: /order <号令内容>"
        order_text = f"[号令] {arg[:120]}"
        speaker_label = public_label(actor)
        order_evt = ChatEvent(
            speaker_entity_id=actor.entity_id,
            speaker_name=speaker_label,
            text=order_text,
        )
        order_pkt = msgspec.msgpack.encode(order_evt)
        recipient_count = 0
        if per_session is not None:
            order_notified_sids: set[int] = set()
            if actor.session_id > 0:
                per_session.setdefault(actor.session_id, []).append(order_pkt)
                order_notified_sids.add(actor.session_id)
            for other in entities.all_entities():
                if other.entity_id == actor.entity_id or other.session_id <= 0:
                    continue
                is_nearby = (
                    max(abs(other.x - actor.x), abs(other.y - actor.y)) <= ORDER_BROADCAST_RADIUS
                )
                is_follower = other.leader_entity_id == actor.entity_id
                if (is_nearby or is_follower) and other.session_id not in order_notified_sids:
                    per_session.setdefault(other.session_id, []).append(order_pkt)
                    order_notified_sids.add(other.session_id)
                    recipient_count += 1
        if recipient_count > 0:
            return True, False, f"已发布号令: {arg[:64]}（已传达 {recipient_count} 人）"
        return True, False, f"已发布号令: {arg[:64]}（附近暂无其他玩家或追随者）"
    if head == "/exile":
        if not arg:
            return True, False, "用法: /exile <玩家名|ID>"
        target = find_target_fn(actor, arg, entities)
        if not isinstance(target, PlayerEntity):
            return True, False, "未找到流放目标"
        ok, msg = state.exile_target(actor, target)
        if ok and per_session is not None and target.session_id > 0:
            exile_notice = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text=(f"你已被 {public_label(actor)} 流放，在对方 8 格内将无法执行交互操作"),
                is_system=True,
            )
            per_session.setdefault(target.session_id, []).append(
                msgspec.msgpack.encode(exile_notice)
            )
        return True, ok, msg
    return False, False, None
