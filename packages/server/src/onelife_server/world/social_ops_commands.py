"""Social command execution logic (invite/accept/decline/unrel/rel/soul/find)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ChatEvent, SocialCommand, SocialInviteEvent

from onelife_server.core.social import (
    INVITE_EXPIRE_MS,
    SOCIAL_RADIUS,
    can_form_bond,
    can_reveal_soul,
)
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.soul_ops import try_self_name

if TYPE_CHECKING:
    from onelife_server.world.social_ops import SocialManager


@dataclass(frozen=True)
class PendingInvite:
    from_entity_id: int
    to_entity_id: int
    bond_type: str
    expires_at_ms: int


_BOND_TYPE_ZH: dict[str, str] = {
    "lover": "恋人",
    "bestie": "挚友",
    "bro": "兄弟",
    "family": "家人",
}

_BOND_REASON_ZH: dict[str, str] = {
    "invalid_bond_type": "无效的关系类型（仅支持 lover/bestie/bro/family）",
    "invalid_partner": "无效的目标玩家",
    "cannot_bond_self": "不能与自己结缘",
    "already_bonded": "你们已经结缘了",
    "too_young_for_lover": "双方须年满 14 岁才能结为恋人",
    "bond_slot_full": "该类型关系名额已满",
}


class RelationHistoryRecord(msgspec.Struct, frozen=True):
    ts_ms: int
    event: str  # formed | golden_couple | dissolved
    bond_type: str
    entity_a: int
    entity_b: int
    soul_a: str | None
    soul_b: str | None


def _public_label(ent: PlayerEntity) -> str:
    """Return safe public player label without ever exposing private `identifier`."""
    return ent.character_name.upper()[:32] if ent.character_name else f"#{ent.entity_id}"


def _bond_label(bond_type: str) -> str:
    return _BOND_TYPE_ZH.get(bond_type, bond_type)


def _direction_zh(dx: int, dy: int) -> str:
    if dx == 0 and dy == 0:
        return "同格"
    ew = "东" if dx > 0 else ("西" if dx < 0 else "")
    ns = "北" if dy > 0 else ("南" if dy < 0 else "")
    return f"{ew}{ns}" if (ew and ns) else (ew or ns)


def _enqueue_pkt(ent: PlayerEntity, raw: bytes, per_session: dict[int, list[bytes]]) -> None:
    if ent.session_id > 0:
        per_session.setdefault(ent.session_id, []).append(raw)


def send_social_sys(ent: PlayerEntity, text: str, per_session: dict[int, list[bytes]]) -> None:
    evt = ChatEvent(speaker_entity_id=0, speaker_name="SYSTEM", text=text, is_system=True)
    _enqueue_pkt(ent, msgspec.msgpack.encode(evt), per_session)


def handle_social_command(
    manager: SocialManager,
    actor: PlayerEntity,
    cmd: SocialCommand,
    entities: EntityTable,
    now_ms: int,
    per_session: dict[int, list[bytes]],
    append_events: list[AppendEvent],
    *,
    echo_rel_chat: bool = False,
) -> None:
    op = cmd.op.strip().lower()
    if op == "invite":
        btype = cmd.bond_type.strip().lower()
        if not btype:
            send_social_sys(
                actor,
                "用法: /invite <lover|bestie|bro|family> [玩家名|ID]",
                per_session,
            )
            return
        target = manager._find_target(actor, cmd.target, entities)  # pyright: ignore[reportPrivateUsage]
        if target is None:
            send_social_sys(actor, "未找到可邀约目标", per_session)
            return
        if target.session_id <= 0:
            send_social_sys(actor, "目标玩家已离线，无法发起邀约", per_session)
            return
        if max(abs(target.x - actor.x), abs(target.y - actor.y)) > SOCIAL_RADIUS:
            send_social_sys(actor, "距离过远，无法发起邀约", per_session)
            return
        ok, reason = can_form_bond(
            manager._bonds.get(actor.entity_id, {}),  # pyright: ignore[reportPrivateUsage]
            manager._bonds.get(target.entity_id, {}),  # pyright: ignore[reportPrivateUsage]
            btype,
            actor.entity_id,
            target.entity_id,
            age_a=actor.age,
            age_b=target.age,
        )
        if not ok:
            send_social_sys(
                actor,
                f"无法发起邀约: {_BOND_REASON_ZH.get(reason, reason)}",
                per_session,
            )
            return
        existing_inv = manager._invites_by_target.get(target.entity_id)  # pyright: ignore[reportPrivateUsage]
        if (
            existing_inv is not None
            and existing_inv.expires_at_ms >= now_ms
            and existing_inv.from_entity_id != actor.entity_id
        ):
            send_social_sys(actor, "对方已有待处理的邀约，请稍后再试", per_session)
            return
        manager._invites_by_target[target.entity_id] = PendingInvite(  # pyright: ignore[reportPrivateUsage]
            from_entity_id=actor.entity_id,
            to_entity_id=target.entity_id,
            bond_type=btype,
            expires_at_ms=now_ms + INVITE_EXPIRE_MS,
        )
        inv_evt = SocialInviteEvent(
            from_entity_id=actor.entity_id,
            from_label=_public_label(actor),
            bond_type=btype,
            expires_in_sec=INVITE_EXPIRE_MS / 1000.0,
        )
        _enqueue_pkt(target, msgspec.msgpack.encode(inv_evt), per_session)
        send_social_sys(
            actor, f"已向 {_public_label(target)} 发送 {_bond_label(btype)} 邀约", per_session
        )
    elif op == "accept":
        inv = manager._invites_by_target.pop(actor.entity_id, None)  # pyright: ignore[reportPrivateUsage]
        if inv is None or inv.expires_at_ms < now_ms:
            err_msg = "没有有效邀约或已过期"
            send_social_sys(actor, err_msg, per_session)
            _enqueue_pkt(
                actor,
                manager.build_social_update(actor.entity_id, entities, err_msg, clear_invite=True),
                per_session,
            )
            return
        sender = entities.get_by_entity_id(inv.from_entity_id)
        if sender is None or sender.session_id <= 0:
            err_msg = "邀约方已离线"
            send_social_sys(actor, err_msg, per_session)
            _enqueue_pkt(
                actor,
                manager.build_social_update(actor.entity_id, entities, err_msg, clear_invite=True),
                per_session,
            )
            return
        if max(abs(sender.x - actor.x), abs(sender.y - actor.y)) > SOCIAL_RADIUS:
            err_msg = "距离过远，无法接受邀约"
            send_social_sys(actor, err_msg, per_session)
            _enqueue_pkt(
                actor,
                manager.build_social_update(actor.entity_id, entities, err_msg, clear_invite=True),
                per_session,
            )
            return
        ok, reason = can_form_bond(
            manager._bonds.get(sender.entity_id, {}),  # pyright: ignore[reportPrivateUsage]
            manager._bonds.get(actor.entity_id, {}),  # pyright: ignore[reportPrivateUsage]
            inv.bond_type,
            sender.entity_id,
            actor.entity_id,
            age_a=sender.age,
            age_b=actor.age,
        )
        if not ok:
            err_msg = f"无法结缘: {_BOND_REASON_ZH.get(reason, reason)}"
            send_social_sys(actor, err_msg, per_session)
            _enqueue_pkt(
                actor,
                manager.build_social_update(actor.entity_id, entities, err_msg, clear_invite=True),
                per_session,
            )
            return
        manager._bonds.setdefault(sender.entity_id, {})[actor.entity_id] = inv.bond_type  # pyright: ignore[reportPrivateUsage]
        manager._bonds.setdefault(actor.entity_id, {})[sender.entity_id] = inv.bond_type  # pyright: ignore[reportPrivateUsage]
        _enqueue_pkt(
            sender,
            manager.build_social_update(sender.entity_id, entities, "结缘成功"),
            per_session,
        )
        _enqueue_pkt(
            actor,
            manager.build_social_update(actor.entity_id, entities, "结缘成功", clear_invite=True),
            per_session,
        )
        bond_zh = _bond_label(inv.bond_type)
        send_social_sys(
            sender,
            f"已与 {_public_label(actor)} 结缘（{bond_zh}）",
            per_session,
        )
        send_social_sys(
            actor,
            f"已与 {_public_label(sender)} 结缘（{bond_zh}）",
            per_session,
        )
        rec = RelationHistoryRecord(
            ts_ms=now_ms,
            event="formed",
            bond_type=inv.bond_type,
            entity_a=sender.entity_id,
            entity_b=actor.entity_id,
            soul_a=sender.soul_id,
            soul_b=actor.soul_id,
        )
        append_events.append(AppendEvent("relation_history", now_ms, msgspec.msgpack.encode(rec)))
    elif op == "decline":
        inv = manager._invites_by_target.pop(actor.entity_id, None)  # pyright: ignore[reportPrivateUsage]
        if inv is None:
            err_msg = "当前没有待处理的邀约"
            send_social_sys(actor, err_msg, per_session)
            _enqueue_pkt(
                actor,
                manager.build_social_update(actor.entity_id, entities, err_msg, clear_invite=True),
                per_session,
            )
            return
        if inv.expires_at_ms < now_ms:
            err_msg = "没有有效邀约或已过期"
            send_social_sys(actor, err_msg, per_session)
            _enqueue_pkt(
                actor,
                manager.build_social_update(actor.entity_id, entities, err_msg, clear_invite=True),
                per_session,
            )
            return
        actor_label = _public_label(actor)
        if (sender := entities.get_by_entity_id(inv.from_entity_id)) is not None:
            send_social_sys(sender, f"{actor_label} 拒绝了邀约", per_session)
        send_social_sys(actor, "已拒绝邀约", per_session)
        _enqueue_pkt(
            actor,
            manager.build_social_update(actor.entity_id, entities, "已拒绝邀约", clear_invite=True),
            per_session,
        )
    elif op == "unrel":
        my_bonds = manager._bonds.get(actor.entity_id, {})  # pyright: ignore[reportPrivateUsage]
        if not my_bonds:
            send_social_sys(actor, "当前没有可解除的社交关系", per_session)
            return
        target: PlayerEntity | None = None
        cleaned = cmd.target.strip()
        if cleaned:
            if not cleaned.isdigit():
                low = cleaned.lower()
                for pid in my_bonds:
                    cand = entities.get_by_entity_id(pid)
                    if cand is None or cand.entity_id == actor.entity_id:
                        continue
                    if (cand.character_name and cand.character_name.lower() == low) or (
                        can_reveal_soul(cand.age) and cand.soul_id and cand.soul_id.lower() == low
                    ):
                        target = cand
                        break
            if target is None:
                target = manager._find_target(actor, cleaned, entities)  # pyright: ignore[reportPrivateUsage]
        else:
            best_d = 10**9
            for pid in my_bonds:
                cand = entities.get_by_entity_id(pid)
                if cand is None:
                    continue
                d = max(abs(cand.x - actor.x), abs(cand.y - actor.y))
                if d < best_d:
                    best_d = d
                    target = cand
        if target is None:
            send_social_sys(actor, "未找到解除关系的目标", per_session)
            return
        if target.entity_id not in my_bonds:
            send_social_sys(actor, "你与该玩家尚未结缘", per_session)
            return
        dissolved_type = manager._bonds[actor.entity_id].pop(target.entity_id, "")  # pyright: ignore[reportPrivateUsage]
        manager._bonds.get(target.entity_id, {}).pop(actor.entity_id, None)  # pyright: ignore[reportPrivateUsage]
        if actor.entity_id in manager._golden:  # pyright: ignore[reportPrivateUsage]
            manager._golden[actor.entity_id].discard(target.entity_id)  # pyright: ignore[reportPrivateUsage]
        if target.entity_id in manager._golden:  # pyright: ignore[reportPrivateUsage]
            manager._golden[target.entity_id].discard(actor.entity_id)  # pyright: ignore[reportPrivateUsage]
        dissolved_rec = RelationHistoryRecord(
            ts_ms=now_ms,
            event="dissolved",
            bond_type=dissolved_type,
            entity_a=actor.entity_id,
            entity_b=target.entity_id,
            soul_a=actor.soul_id,
            soul_b=target.soul_id,
        )
        append_events.append(
            AppendEvent("relation_history", now_ms, msgspec.msgpack.encode(dissolved_rec))
        )
        _enqueue_pkt(
            actor,
            manager.build_social_update(actor.entity_id, entities, "已解除关系"),
            per_session,
        )
        _enqueue_pkt(
            target,
            manager.build_social_update(target.entity_id, entities, "关系已解除"),
            per_session,
        )
        send_social_sys(actor, f"已解除与 {_public_label(target)} 的关系", per_session)
        send_social_sys(target, f"{_public_label(actor)} 解除了与你的关系", per_session)
    elif op == "rel":
        _enqueue_pkt(
            actor,
            manager.build_social_update(actor.entity_id, entities),
            per_session,
        )
        if echo_rel_chat:
            my_bonds = manager._bonds.get(actor.entity_id, {})  # pyright: ignore[reportPrivateUsage]
            if my_bonds:
                parts: list[str] = []
                for pid, bt in my_bonds.items():
                    peer = entities.get_by_entity_id(pid)
                    label = _public_label(peer) if peer is not None else f"#{pid}"
                    parts.append(f"{_bond_label(bt)}:{label}")
                send_social_sys(actor, f"当前关系: {', '.join(parts)}", per_session)
            else:
                send_social_sys(actor, "当前暂无社交关系", per_session)
    elif op == "soul":
        msg = (
            f"灵魂ID: {actor.soul_id}"
            if (can_reveal_soul(actor.age) and actor.soul_id)
            else "未满18岁或未绑定灵魂"
        )
        _enqueue_pkt(
            actor,
            manager.build_social_update(actor.entity_id, entities, msg),
            per_session,
        )
        send_social_sys(actor, msg, per_session)
    elif op == "name":
        try_self_name(actor, cmd.target, per_session, usage_hint="用法: /name <名字>")
    elif op == "find":
        lines: list[str] = []
        for pid, bt in manager._bonds.get(actor.entity_id, {}).items():  # pyright: ignore[reportPrivateUsage]
            if (p := entities.get_by_entity_id(pid)) is not None:
                label = _public_label(p)
                dx = p.x - actor.x
                dy = p.y - actor.y
                dist = max(abs(dx), abs(dy))
                direction = _direction_zh(dx, dy)
                lines.append(f"{_bond_label(bt)}:{label}({dx:+d},{dy:+d}) 距{dist}格 {direction}")
        find_msg = ", ".join(lines) if lines else "暂无伙伴"
        _enqueue_pkt(
            actor,
            manager.build_social_update(actor.entity_id, entities, find_msg),
            per_session,
        )
        send_social_sys(actor, find_msg, per_session)
    else:
        send_social_sys(actor, f"未知社交指令: {op or '(空)'}", per_session)
