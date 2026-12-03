"""Session social bond manager: invite/accept/decline/unrel/find/rel, expiry & cleanup."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import (
    AdminCommand,
    ChatEvent,
    RoleLevel,
    SayChat,
    SocialBondInfo,
    SocialCommand,
    SocialInviteEvent,
    SocialUpdate,
)

from onelife_server.core.social import (
    INVITE_EXPIRE_MS,
    SOCIAL_RADIUS,
    BondPeerSnapshot,
    SocialModifiers,
    can_form_bond,
    can_reveal_soul,
    compute_social_modifiers,
)
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.entities import EntityTable, PlayerEntity

if TYPE_CHECKING:
    from onelife_schema import ServerWorldBundle, TileDelta

    from onelife_server.auth.account_store import AccountStore
    from onelife_server.world.advanced_ops import AdvancedWorldState
    from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
    from onelife_server.world.property_ops import PropertyManager
    from onelife_server.world.timing_wheel import DecayTimingWheel


@dataclass(frozen=True)
class PendingInvite:
    from_entity_id: int
    to_entity_id: int
    bond_type: str
    expires_at_ms: int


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


def _enqueue_pkt(ent: PlayerEntity, raw: bytes, per_session: dict[int, list[bytes]]) -> None:
    if ent.session_id > 0:
        per_session.setdefault(ent.session_id, []).append(raw)


class SocialManager:
    """Manages strictly session-scoped social bonds & invites inside TickEngine."""

    def __init__(self) -> None:
        self._bonds: dict[int, dict[int, str]] = {}
        self._golden: dict[int, set[int]] = {}
        self._golden_awarded: set[tuple[int, int]] = set()
        self._invites_by_target: dict[int, PendingInvite] = {}

    def bond_count(self, entity_id: int) -> int:
        return len(self._bonds.get(entity_id, {}))

    def are_bonded(self, entity_a: int, entity_b: int) -> bool:
        return entity_b in self._bonds.get(entity_a, {})

    def get_bonds(self, entity_id: int) -> dict[int, str]:
        return dict(self._bonds.get(entity_id, {}))

    def compute_speed_bonuses(self, entities: EntityTable) -> dict[int, float]:
        """Return per-entity bro +8% speed bonus when an online bonded bro is within 8 tiles."""
        bonuses: dict[int, float] = {}
        for eid, bonds in self._bonds.items():
            me = entities.get_by_entity_id(eid)
            if me is None or me.session_id <= 0:
                continue
            for pid, btype in bonds.items():
                if btype != "bro":
                    continue
                peer = entities.get_by_entity_id(pid)
                if (
                    peer is not None
                    and peer.session_id > 0
                    and max(abs(peer.x - me.x), abs(peer.y - me.y)) <= SOCIAL_RADIUS
                ):
                    bonuses[eid] = 0.08
                    break
        return bonuses

    def build_social_update(self, entity_id: int, entities: EntityTable, msg: str = "") -> bytes:
        return self._build_social_update(entity_id, entities, msg)

    def _build_social_update(self, entity_id: int, entities: EntityTable, msg: str = "") -> bytes:
        bonds_out: list[SocialBondInfo] = []
        golden_set = self._golden.get(entity_id, set())
        for pid, btype in self._bonds.get(entity_id, {}).items():
            peer = entities.get_by_entity_id(pid)
            if peer is None:
                continue
            bonds_out.append(
                SocialBondInfo(
                    partner_entity_id=pid,
                    partner_name=_public_label(peer),
                    partner_soul_id=peer.soul_id if can_reveal_soul(peer.age) else None,
                    bond_type=btype,
                    is_golden_couple=pid in golden_set,
                )
            )
        return msgspec.msgpack.encode(SocialUpdate(bonds=tuple(bonds_out), status_message=msg))

    def clear_entity(
        self,
        entity_id: int,
        entities: EntityTable,
        per_session: dict[int, list[bytes]],
    ) -> None:
        """Dissolve all bonds and pending invites when an entity dies or disconnects."""
        self._invites_by_target.pop(entity_id, None)
        for tid, inv in list(self._invites_by_target.items()):
            if inv.from_entity_id == entity_id:
                self._invites_by_target.pop(tid, None)
        self._golden.pop(entity_id, None)
        self._golden_awarded = {pair for pair in self._golden_awarded if entity_id not in pair}
        partners = self._bonds.pop(entity_id, {})
        for pid in partners:
            p_bonds = self._bonds.get(pid)
            if p_bonds is not None:
                p_bonds.pop(entity_id, None)
            p_gold = self._golden.get(pid)
            if p_gold is not None:
                p_gold.discard(entity_id)
            peer = entities.get_by_entity_id(pid)
            if peer is not None:
                _enqueue_pkt(
                    peer,
                    self._build_social_update(pid, entities, "关系已解除"),
                    per_session,
                )

    def _find_target(
        self, actor: PlayerEntity, target_str: str, entities: EntityTable
    ) -> PlayerEntity | None:
        cleaned = target_str.strip()
        if cleaned:
            low = cleaned.lower()
            if cleaned.isdigit():
                found = entities.get_by_entity_id(int(cleaned))
                if found is not None and found.entity_id != actor.entity_id:
                    return found
            for ent in entities.all_entities():
                if ent.entity_id == actor.entity_id:
                    continue
                if ent.character_name and ent.character_name.lower() == low:
                    return ent
                # Never expose <18 soul_id or private identifier for target lookup
                if can_reveal_soul(ent.age) and ent.soul_id and ent.soul_id.lower() == low:
                    return ent
            return None
        # Nearest online player within SOCIAL_RADIUS tiles
        best: PlayerEntity | None = None
        best_dist = SOCIAL_RADIUS + 1
        for ent in entities.all_entities():
            if ent.entity_id == actor.entity_id or ent.session_id <= 0:
                continue
            d = max(abs(ent.x - actor.x), abs(ent.y - actor.y))
            if d < best_dist:
                best = ent
                best_dist = d
        return best

    def handle_command(
        self,
        actor: PlayerEntity,
        cmd: SocialCommand,
        entities: EntityTable,
        now_ms: int,
        per_session: dict[int, list[bytes]],
        append_events: list[AppendEvent],
    ) -> None:
        op = cmd.op.strip().lower()
        if op == "invite":
            btype = cmd.bond_type.strip().lower()
            if not btype:
                self._sys(
                    actor,
                    "用法: /invite <lover|bestie|bro|family> [玩家名|ID]",
                    per_session,
                )
                return
            target = self._find_target(actor, cmd.target, entities)
            if target is None:
                self._sys(actor, "未找到可邀约目标", per_session)
                return
            if target.session_id <= 0:
                self._sys(actor, "目标玩家已离线，无法发起邀约", per_session)
                return
            if max(abs(target.x - actor.x), abs(target.y - actor.y)) > SOCIAL_RADIUS:
                self._sys(actor, "距离过远，无法发起邀约", per_session)
                return
            ok, reason = can_form_bond(
                self._bonds.get(actor.entity_id, {}),
                self._bonds.get(target.entity_id, {}),
                btype,
                actor.entity_id,
                target.entity_id,
                age_a=actor.age,
                age_b=target.age,
            )
            if not ok:
                self._sys(
                    actor,
                    f"无法发起邀约: {_BOND_REASON_ZH.get(reason, reason)}",
                    per_session,
                )
                return
            existing_inv = self._invites_by_target.get(target.entity_id)
            if (
                existing_inv is not None
                and existing_inv.expires_at_ms >= now_ms
                and existing_inv.from_entity_id != actor.entity_id
            ):
                self._sys(actor, "对方已有待处理的邀约，请稍后再试", per_session)
                return
            self._invites_by_target[target.entity_id] = PendingInvite(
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
            self._sys(actor, f"已向 {_public_label(target)} 发送 {btype} 邀约", per_session)
        elif op == "accept":
            inv = self._invites_by_target.pop(actor.entity_id, None)
            if inv is None or inv.expires_at_ms < now_ms:
                self._sys(actor, "没有有效邀约或已过期", per_session)
                return
            sender = entities.get_by_entity_id(inv.from_entity_id)
            if sender is None or sender.session_id <= 0:
                self._sys(actor, "邀约方已离线", per_session)
                return
            ok, reason = can_form_bond(
                self._bonds.get(sender.entity_id, {}),
                self._bonds.get(actor.entity_id, {}),
                inv.bond_type,
                sender.entity_id,
                actor.entity_id,
                age_a=sender.age,
                age_b=actor.age,
            )
            if not ok:
                self._sys(
                    actor,
                    f"无法结缘: {_BOND_REASON_ZH.get(reason, reason)}",
                    per_session,
                )
                return
            self._bonds.setdefault(sender.entity_id, {})[actor.entity_id] = inv.bond_type
            self._bonds.setdefault(actor.entity_id, {})[sender.entity_id] = inv.bond_type
            _enqueue_pkt(
                sender,
                self._build_social_update(sender.entity_id, entities, "结缘成功"),
                per_session,
            )
            _enqueue_pkt(
                actor,
                self._build_social_update(actor.entity_id, entities, "结缘成功"),
                per_session,
            )
            self._sys(
                sender,
                f"已与 {_public_label(actor)} 结缘 ({inv.bond_type})",
                per_session,
            )
            self._sys(
                actor,
                f"已与 {_public_label(sender)} 结缘 ({inv.bond_type})",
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
            append_events.append(
                AppendEvent("relation_history", now_ms, msgspec.msgpack.encode(rec))
            )
        elif op == "decline":
            inv = self._invites_by_target.pop(actor.entity_id, None)
            if inv is None:
                self._sys(actor, "当前没有待处理的邀约", per_session)
                return
            actor_label = _public_label(actor)
            if (sender := entities.get_by_entity_id(inv.from_entity_id)) is not None:
                self._sys(sender, f"{actor_label} 拒绝了邀约", per_session)
            self._sys(actor, "已拒绝邀约", per_session)
            _enqueue_pkt(
                actor,
                self._build_social_update(actor.entity_id, entities, "已拒绝邀约"),
                per_session,
            )
        elif op == "unrel":
            my_bonds = self._bonds.get(actor.entity_id, {})
            if not my_bonds:
                self._sys(actor, "当前没有可解除的社交关系", per_session)
                return
            target: PlayerEntity | None = None
            if cmd.target.strip():
                target = self._find_target(actor, cmd.target, entities)
            else:
                # Pick nearest bonded partner when target is omitted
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
                self._sys(actor, "未找到解除关系的目标", per_session)
                return
            if target.entity_id not in my_bonds:
                self._sys(actor, "你与该玩家尚未结缘", per_session)
                return
            dissolved_type = self._bonds[actor.entity_id].pop(target.entity_id, "")
            self._bonds.get(target.entity_id, {}).pop(actor.entity_id, None)
            if actor.entity_id in self._golden:
                self._golden[actor.entity_id].discard(target.entity_id)
            if target.entity_id in self._golden:
                self._golden[target.entity_id].discard(actor.entity_id)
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
                self._build_social_update(actor.entity_id, entities, "已解除关系"),
                per_session,
            )
            _enqueue_pkt(
                target,
                self._build_social_update(target.entity_id, entities, "关系已解除"),
                per_session,
            )
            self._sys(actor, f"已解除与 {_public_label(target)} 的关系", per_session)
            self._sys(target, f"{_public_label(actor)} 解除了与你的关系", per_session)
        elif op == "rel":
            _enqueue_pkt(
                actor,
                self._build_social_update(actor.entity_id, entities),
                per_session,
            )
            rel_lines: list[str] = []
            golden_set = self._golden.get(actor.entity_id, set())
            for pid, bt in self._bonds.get(actor.entity_id, {}).items():
                if (p := entities.get_by_entity_id(pid)) is not None:
                    tag = "★" if pid in golden_set else ""
                    rel_lines.append(f"{bt}:{_public_label(p)}{tag}")
            self._sys(
                actor,
                "当前关系: " + ", ".join(rel_lines) if rel_lines else "当前暂无社交关系",
                per_session,
            )
        elif op == "soul":
            msg = (
                f"灵魂ID: {actor.soul_id}"
                if (can_reveal_soul(actor.age) and actor.soul_id)
                else "未满18岁或未绑定灵魂"
            )
            self._sys(actor, msg, per_session)
        elif op == "find":
            lines: list[str] = []
            for pid, bt in self._bonds.get(actor.entity_id, {}).items():
                if (p := entities.get_by_entity_id(pid)) is not None:
                    label = _public_label(p)
                    lines.append(f"{bt}:{label}({p.x - actor.x:+d},{p.y - actor.y:+d})")
            self._sys(actor, ", ".join(lines) if lines else "暂无伙伴", per_session)
        else:
            self._sys(actor, f"未知社交指令: {op or '(空)'}", per_session)

    def step_tick(
        self,
        entities: EntityTable,
        now_ms: int,
        per_session: dict[int, list[bytes]],
        append_events: list[AppendEvent],
    ) -> dict[int, SocialModifiers]:
        """Expire invites, compute 8-tile modifiers for online peers, and trigger golden couples."""
        for tid, inv in list(self._invites_by_target.items()):
            if inv.expires_at_ms < now_ms:
                self._invites_by_target.pop(tid, None)
        peers = {
            e.entity_id: BondPeerSnapshot(e.entity_id, e.x, e.y, e.age, e.temperature)
            for e in entities.all_entities()
            if e.session_id > 0
        }
        mods: dict[int, SocialModifiers] = {}
        new_golden_pairs: set[tuple[int, int]] = set()
        for eid, snap in peers.items():
            my_bonds = self._bonds.get(eid)
            if not my_bonds:
                continue
            m = compute_social_modifiers(snap, my_bonds, peers, self._golden.get(eid, ()))
            mods[eid] = m
            for g_pid in m.golden_couple_partner_ids:
                new_golden_pairs.add((min(eid, g_pid), max(eid, g_pid)))

        for a_id, b_id in sorted(new_golden_pairs):
            self._golden.setdefault(a_id, set()).add(b_id)
            self._golden.setdefault(b_id, set()).add(a_id)
            pair = (a_id, b_id)
            if pair in self._golden_awarded:
                continue
            self._golden_awarded.add(pair)
            me_ent = entities.get_by_entity_id(a_id)
            peer_ent = entities.get_by_entity_id(b_id)
            if me_ent is not None and peer_ent is not None:
                rec = RelationHistoryRecord(
                    ts_ms=now_ms,
                    event="golden_couple",
                    bond_type="lover",
                    entity_a=a_id,
                    entity_b=b_id,
                    soul_a=me_ent.soul_id,
                    soul_b=peer_ent.soul_id,
                )
                append_events.append(
                    AppendEvent("relation_history", now_ms, msgspec.msgpack.encode(rec))
                )
                self._sys(me_ent, "相濡以沫 (Golden Couple)!", per_session)
                self._sys(peer_ent, "相濡以沫 (Golden Couple)!", per_session)
                _enqueue_pkt(
                    me_ent,
                    self._build_social_update(a_id, entities, "相濡以沫"),
                    per_session,
                )
                _enqueue_pkt(
                    peer_ent,
                    self._build_social_update(b_id, entities, "相濡以沫"),
                    per_session,
                )
        return mods

    @staticmethod
    def _sys(ent: PlayerEntity, text: str, per_session: dict[int, list[bytes]]) -> None:
        evt = ChatEvent(speaker_entity_id=0, speaker_name="SYSTEM", text=text, is_system=True)
        _enqueue_pkt(ent, msgspec.msgpack.encode(evt), per_session)


_SOCIAL_SLASH_OPS: frozenset[str] = frozenset(
    {"/invite", "/accept", "/decline", "/unrel", "/find", "/rel", "/soul"}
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
    "可用命令: /help /die /kin /bandage /heal /write <内容> /read "
    "/lead <名> /follow <名> /unfol /exile <名> "
    "/prop <info|trust|untrust|release> /trust <名> /untrust <名> "
    "/invite <lover|bestie|bro|family> [名] /accept /decline /rel /unrel /find /soul "
    "| 表情: /happy /sad /mad /ill /joy /shock /love /wink /blush "
    "| 发言指令: I AM <名> / YOU ARE <名> / CURSE <名> / CURSE YOU <名> / FORGIVE <名>"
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
    from onelife_server.world.admin_ops import handle_admin_command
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
            if actor.age < 3.0 and first_tok in ("/write", "/lead", "/follow", "/exile"):
                SocialManager._sys(  # pyright: ignore[reportPrivateUsage]
                    actor, "未满 3 岁无法执行该指令", per_session
                )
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
                        SocialManager._sys(actor, prop_reply, per_session)  # pyright: ignore[reportPrivateUsage]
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
                )
                if handled:
                    if adv_dirty:
                        entity_dirty = True
                    if adv_reply:
                        SocialManager._sys(actor, adv_reply, per_session)  # pyright: ignore[reportPrivateUsage]
                    continue
            first_split = txt.split(maxsplit=1)
            head = first_split[0].lower() if first_split else ""
            if head == "/help":
                from onelife_server.world.admin_ops import ADMIN_COMMAND_HELP

                help_text = PLAYER_COMMAND_HELP
                if actor.role == RoleLevel.ADMIN:
                    help_text = f"{help_text} | 管理命令: {ADMIN_COMMAND_HELP}"
                SocialManager._sys(actor, help_text, per_session)  # pyright: ignore[reportPrivateUsage]
            elif head == "/die":
                if suicide_eids_out is not None:
                    suicide_eids_out.append(actor.entity_id)
                else:
                    SocialManager._sys(actor, "你选择了结束这一生...", per_session)  # pyright: ignore[reportPrivateUsage]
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
                social.handle_command(
                    actor,
                    SocialCommand(op=op, bond_type=btype, target=targ),
                    entities,
                    now_ms,
                    per_session,
                    append_events,
                )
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
                SocialManager._sys(  # pyright: ignore[reportPrivateUsage]
                    actor,
                    f"未知命令: {head}，输入 /help 查看可用命令",
                    per_session,
                )
            else:
                if handle_say_or_self_name(actor, txt, entities, per_session):
                    entity_dirty = True
    return entity_dirty, disconnect_sids
