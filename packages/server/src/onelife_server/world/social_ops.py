"""Session social bond manager: invite/accept/decline/unrel/find/rel, expiry & cleanup."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import msgspec
from onelife_schema import (
    ChatEvent,
    SocialBondInfo,
    SocialCommand,
    SocialInviteEvent,
    SocialUpdate,
)

from onelife_server.core.social import (
    INVITE_EXPIRE_MS,
    BondPeerSnapshot,
    SocialModifiers,
    can_form_bond,
    can_reveal_soul,
    compute_social_modifiers,
)
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.entities import EntityTable, PlayerEntity


@dataclass(frozen=True)
class PendingInvite:
    from_entity_id: int
    to_entity_id: int
    bond_type: str
    expires_at_ms: int


class RelationHistoryRecord(msgspec.Struct, frozen=True):
    ts_ms: int
    event: str  # formed | golden_couple
    bond_type: str
    entity_a: int
    entity_b: int
    soul_a: str | None
    soul_b: str | None


class SocialManager:
    """Manages strictly session-scoped social bonds & invites inside TickEngine."""

    def __init__(self) -> None:
        self._bonds: dict[int, dict[int, str]] = {}
        self._golden: dict[int, set[int]] = {}
        self._invites_by_target: dict[int, PendingInvite] = {}

    def bond_count(self, entity_id: int) -> int:
        return len(self._bonds.get(entity_id, {}))

    def are_bonded(self, entity_a: int, entity_b: int) -> bool:
        return entity_b in self._bonds.get(entity_a, {})

    def get_bonds(self, entity_id: int) -> dict[int, str]:
        return dict(self._bonds.get(entity_id, {}))

    def compute_speed_bonuses(self, entities: EntityTable) -> dict[int, float]:
        """Return per-entity bro +8% speed bonus when a bonded bro is within 8 tiles."""
        bonuses: dict[int, float] = {}
        for eid, bonds in self._bonds.items():
            me = entities.get_by_entity_id(eid)
            if me is None:
                continue
            for pid, btype in bonds.items():
                if btype != "bro":
                    continue
                peer = entities.get_by_entity_id(pid)
                if peer is not None and max(abs(peer.x - me.x), abs(peer.y - me.y)) <= 8:
                    bonuses[eid] = 0.08
                    break
        return bonuses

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
                    partner_name=(
                        peer.character_name.upper()[:32]
                        if peer.character_name
                        else f"#{peer.entity_id}"
                    ),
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
                per_session.setdefault(peer.session_id, []).append(
                    self._build_social_update(pid, entities, "关系已解除")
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
                if ent.identifier.lower() == low:
                    return ent
                # Never expose <18 soul_id for target lookup
                if can_reveal_soul(ent.age) and ent.soul_id and ent.soul_id.lower() == low:
                    return ent
            return None
        # Nearest player within 8 tiles
        best: PlayerEntity | None = None
        best_dist = 9
        for ent in entities.all_entities():
            if ent.entity_id == actor.entity_id:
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
            target = self._find_target(actor, cmd.target, entities)
            if target is None:
                self._sys(actor, "未找到可邀约目标", per_session)
                return
            ok, reason = can_form_bond(
                self._bonds.get(actor.entity_id, {}),
                self._bonds.get(target.entity_id, {}),
                btype,
                actor.entity_id,
                target.entity_id,
            )
            if not ok:
                self._sys(actor, f"无法发起邀约: {reason}", per_session)
                return
            self._invites_by_target[target.entity_id] = PendingInvite(
                from_entity_id=actor.entity_id,
                to_entity_id=target.entity_id,
                bond_type=btype,
                expires_at_ms=now_ms + INVITE_EXPIRE_MS,
            )
            inv_evt = SocialInviteEvent(
                from_entity_id=actor.entity_id,
                from_label=(
                    actor.character_name.upper()[:32]
                    if actor.character_name
                    else f"#{actor.entity_id}"
                ),
                bond_type=btype,
                expires_in_sec=INVITE_EXPIRE_MS / 1000.0,
            )
            per_session.setdefault(target.session_id, []).append(msgspec.msgpack.encode(inv_evt))
            target_label = (
                target.character_name.upper()[:32]
                if target.character_name
                else f"#{target.entity_id}"
            )
            self._sys(actor, f"已向 {target_label} 发送 {btype} 邀约", per_session)
        elif op == "accept":
            inv = self._invites_by_target.pop(actor.entity_id, None)
            if inv is None or inv.expires_at_ms < now_ms:
                self._sys(actor, "没有有效邀约或已过期", per_session)
                return
            sender = entities.get_by_entity_id(inv.from_entity_id)
            if sender is None:
                self._sys(actor, "邀约方已离线", per_session)
                return
            ok, reason = can_form_bond(
                self._bonds.get(sender.entity_id, {}),
                self._bonds.get(actor.entity_id, {}),
                inv.bond_type,
                sender.entity_id,
                actor.entity_id,
            )
            if not ok:
                self._sys(actor, f"无法结缘: {reason}", per_session)
                return
            self._bonds.setdefault(sender.entity_id, {})[actor.entity_id] = inv.bond_type
            self._bonds.setdefault(actor.entity_id, {})[sender.entity_id] = inv.bond_type
            per_session.setdefault(sender.session_id, []).append(
                self._build_social_update(sender.entity_id, entities, "结缘成功")
            )
            per_session.setdefault(actor.session_id, []).append(
                self._build_social_update(actor.entity_id, entities, "结缘成功")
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
            actor_label = (
                actor.character_name.upper()[:32] if actor.character_name else actor.identifier
            )
            if (sender := entities.get_by_entity_id(inv.from_entity_id)) is not None:
                self._sys(sender, f"{actor_label} 拒绝了邀约", per_session)
            self._sys(actor, "已拒绝邀约", per_session)
            per_session.setdefault(actor.session_id, []).append(
                self._build_social_update(actor.entity_id, entities, "已拒绝邀约")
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
            self._bonds[actor.entity_id].pop(target.entity_id, None)
            self._bonds.get(target.entity_id, {}).pop(actor.entity_id, None)
            if actor.entity_id in self._golden:
                self._golden[actor.entity_id].discard(target.entity_id)
            if target.entity_id in self._golden:
                self._golden[target.entity_id].discard(actor.entity_id)
            per_session.setdefault(actor.session_id, []).append(
                self._build_social_update(actor.entity_id, entities, "已解除关系")
            )
            per_session.setdefault(target.session_id, []).append(
                self._build_social_update(target.entity_id, entities, "关系已解除")
            )
        elif op == "rel":
            per_session.setdefault(actor.session_id, []).append(
                self._build_social_update(actor.entity_id, entities)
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
                    label = p.character_name.upper()[:32] if p.character_name else p.identifier
                    lines.append(f"{bt}:{label}({p.x - actor.x:+d},{p.y - actor.y:+d})")
            self._sys(actor, ", ".join(lines) if lines else "暂无伙伴", per_session)

    def step_tick(
        self,
        entities: EntityTable,
        now_ms: int,
        per_session: dict[int, list[bytes]],
        append_events: list[AppendEvent],
    ) -> dict[int, SocialModifiers]:
        """Expire invites, compute 8-tile modifiers, and trigger golden couple milestones."""
        for tid, inv in list(self._invites_by_target.items()):
            if inv.expires_at_ms < now_ms:
                self._invites_by_target.pop(tid, None)
        peers = {
            e.entity_id: BondPeerSnapshot(e.entity_id, e.x, e.y, e.age, e.temperature)
            for e in entities.all_entities()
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
                per_session.setdefault(me_ent.session_id, []).append(
                    self._build_social_update(a_id, entities, "相濡以沫")
                )
                per_session.setdefault(peer_ent.session_id, []).append(
                    self._build_social_update(b_id, entities, "相濡以沫")
                )
        return mods

    @staticmethod
    def _sys(ent: PlayerEntity, text: str, per_session: dict[int, list[bytes]]) -> None:
        evt = ChatEvent(speaker_entity_id=0, speaker_name="SYSTEM", text=text, is_system=True)
        per_session.setdefault(ent.session_id, []).append(msgspec.msgpack.encode(evt))


_SOCIAL_SLASH_OPS = {"/invite", "/accept", "/decline", "/unrel", "/find", "/rel", "/soul"}


def dispatch_chat_social_admin(
    pending: list[tuple[int, object]],
    *,
    entities: EntityTable,
    grid: object,
    timing_wheel: object,
    world_bundle: object,
    world_seed: int,
    schedule_tile_fn: Callable[[int, int, int, int], int],
    account_store: object,
    social: SocialManager,
    now_ms: int,
    per_session: dict[int, list[bytes]],
    append_events: list[AppendEvent],
    changed_tiles_by_chunk: dict[tuple[int, int], list[object]],
    advanced: object | None = None,
) -> tuple[bool, list[int]]:
    """Process queued SayChat, SocialCommand, and AdminCommand messages for this tick."""
    from onelife_schema import AdminCommand, SayChat, ServerWorldBundle

    from onelife_server.auth.account_store import AccountStore
    from onelife_server.world.admin_ops import handle_admin_command
    from onelife_server.world.chunk_grid import ChunkGrid
    from onelife_server.world.soul_ops import handle_say_or_self_name
    from onelife_server.world.timing_wheel import DecayTimingWheel

    assert isinstance(grid, ChunkGrid)
    assert isinstance(timing_wheel, DecayTimingWheel)
    assert isinstance(world_bundle, ServerWorldBundle)
    assert isinstance(account_store, AccountStore)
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
                schedule_tile_fn=schedule_tile_fn,  # type: ignore[arg-type]
                account_store=account_store,
                now_ms=now_ms,
                per_session=per_session,
                append_events=append_events,
                changed_tiles_by_chunk=changed_tiles_by_chunk,  # type: ignore[arg-type]
            )
            if dirty:
                entity_dirty = True
            disconnect_sids.extend(kicked)
        elif isinstance(msg, SayChat):
            txt = msg.text.strip()
            if advanced is not None:
                from onelife_server.world.advanced_ops import (
                    AdvancedWorldState,
                    handle_advanced_chat,
                )

                assert isinstance(advanced, AdvancedWorldState)
                handled, adv_dirty, adv_reply = handle_advanced_chat(
                    advanced,
                    actor,
                    txt,
                    entities,
                    grid,
                    social._find_target,  # pyright: ignore[reportPrivateUsage]
                    world_objects=world_bundle.objects,
                    now_ms=now_ms,
                )
                if handled:
                    if adv_dirty:
                        entity_dirty = True
                    if adv_reply:
                        SocialManager._sys(actor, adv_reply, per_session)  # pyright: ignore[reportPrivateUsage]
                    continue
            parts = txt.split(maxsplit=2)
            head = parts[0].lower() if parts else ""
            if head in _SOCIAL_SLASH_OPS:
                op = head[1:]
                btype = parts[1].lower() if op == "invite" and len(parts) > 1 else ""
                targ = (
                    (parts[2] if len(parts) > 2 else "")
                    if op == "invite"
                    else (parts[1] if len(parts) > 1 else "")
                )
                social.handle_command(
                    actor,
                    SocialCommand(op=op, bond_type=btype, target=targ),
                    entities,
                    now_ms,
                    per_session,
                    append_events,
                )
            elif txt.startswith("/"):
                dirty, kicked = handle_admin_command(
                    actor,
                    txt,
                    entities=entities,
                    grid=grid,
                    timing_wheel=timing_wheel,
                    world_bundle=world_bundle,
                    world_seed=world_seed,
                    schedule_tile_fn=schedule_tile_fn,  # type: ignore[arg-type]
                    account_store=account_store,
                    now_ms=now_ms,
                    per_session=per_session,
                    append_events=append_events,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,  # type: ignore[arg-type]
                )
                if dirty:
                    entity_dirty = True
                disconnect_sids.extend(kicked)
            else:
                if handle_say_or_self_name(actor, txt, entities, per_session):
                    entity_dirty = True
    return entity_dirty, disconnect_sids
