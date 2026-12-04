"""Session social bond manager: invite/accept/decline/unrel/find/rel, expiry & cleanup."""

from __future__ import annotations

import msgspec
from onelife_schema import SocialBondInfo, SocialCommand, SocialInviteEvent, SocialUpdate

from onelife_server.core.social import (
    SOCIAL_RADIUS,
    BondPeerSnapshot,
    SocialModifiers,
    can_reveal_soul,
    compute_social_modifiers,
)
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.social_ops_commands import (
    _BOND_REASON_ZH as _BOND_REASON_ZH,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.world.social_ops_commands import (
    PendingInvite as PendingInvite,
)
from onelife_server.world.social_ops_commands import (
    RelationHistoryRecord as RelationHistoryRecord,
)
from onelife_server.world.social_ops_commands import (
    _enqueue_pkt as _enqueue_pkt,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.world.social_ops_commands import (
    _public_label as _public_label,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.world.social_ops_commands import (
    handle_social_command,
    send_social_sys,
)
from onelife_server.world.social_ops_dispatch import (
    _ADMIN_SLASH_OPS as _ADMIN_SLASH_OPS,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.world.social_ops_dispatch import (
    _SOCIAL_SLASH_OPS as _SOCIAL_SLASH_OPS,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.world.social_ops_dispatch import (
    PLAYER_COMMAND_HELP as PLAYER_COMMAND_HELP,
)
from onelife_server.world.social_ops_dispatch import (
    _format_home_status as _format_home_status,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.world.social_ops_dispatch import (
    dispatch_chat_social_admin as dispatch_chat_social_admin,
)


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

    def build_pending_invite_event(
        self,
        entity_id: int,
        entities: EntityTable,
        now_ms: int,
    ) -> bytes | None:
        """Build an encoded SocialInviteEvent if `entity_id` has an active pending invite."""
        inv = self._invites_by_target.get(entity_id)
        if inv is None or inv.expires_at_ms <= now_ms:
            return None
        sender = entities.get_by_entity_id(inv.from_entity_id)
        if sender is None or sender.session_id <= 0:
            return None
        evt = SocialInviteEvent(
            from_entity_id=sender.entity_id,
            from_label=_public_label(sender),
            bond_type=inv.bond_type,
            expires_in_sec=(inv.expires_at_ms - now_ms) / 1000.0,
        )
        return msgspec.msgpack.encode(evt)

    def notify_partners_update(
        self,
        entity_id: int,
        entities: EntityTable,
        per_session: dict[int, list[bytes]],
    ) -> None:
        """Push updated SocialUpdate to all online bonded partners (e.g. after rename)."""
        for pid in self._bonds.get(entity_id, {}):
            peer = entities.get_by_entity_id(pid)
            if peer is not None and peer.session_id > 0:
                _enqueue_pkt(peer, self._build_social_update(pid, entities), per_session)

    def build_social_update(
        self,
        entity_id: int,
        entities: EntityTable,
        msg: str = "",
        *,
        clear_invite: bool = False,
    ) -> bytes:
        return self._build_social_update(entity_id, entities, msg, clear_invite=clear_invite)

    def _build_social_update(
        self,
        entity_id: int,
        entities: EntityTable,
        msg: str = "",
        *,
        clear_invite: bool = False,
    ) -> bytes:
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
        return msgspec.msgpack.encode(
            SocialUpdate(bonds=tuple(bonds_out), status_message=msg, clear_invite=clear_invite)
        )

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
                target = entities.get_by_entity_id(tid)
                if target is not None and target.session_id > 0:
                    _enqueue_pkt(
                        target,
                        self._build_social_update(tid, entities, clear_invite=True),
                        per_session,
                    )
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
        *,
        echo_rel_chat: bool = False,
    ) -> None:
        handle_social_command(
            self,
            actor,
            cmd,
            entities,
            now_ms,
            per_session,
            append_events,
            echo_rel_chat=echo_rel_chat,
        )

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
                target = entities.get_by_entity_id(tid)
                if target is not None and target.session_id > 0:
                    _enqueue_pkt(
                        target,
                        self._build_social_update(tid, entities, clear_invite=True),
                        per_session,
                    )
                sender = entities.get_by_entity_id(inv.from_entity_id)
                if sender is not None and sender.session_id > 0:
                    target_label = _public_label(target) if target is not None else f"#{tid}"
                    self._sys(sender, f"发给 {target_label} 的邀约已超时", per_session)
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
            was_golden = b_id in self._golden.get(a_id, set()) and a_id in self._golden.get(
                b_id, set()
            )
            self._golden.setdefault(a_id, set()).add(b_id)
            self._golden.setdefault(b_id, set()).add(a_id)
            pair = (a_id, b_id)
            me_ent = entities.get_by_entity_id(a_id)
            peer_ent = entities.get_by_entity_id(b_id)
            if pair in self._golden_awarded:
                if not was_golden:
                    if me_ent is not None:
                        _enqueue_pkt(
                            me_ent,
                            self._build_social_update(a_id, entities, "相濡以沫"),
                            per_session,
                        )
                    if peer_ent is not None:
                        _enqueue_pkt(
                            peer_ent,
                            self._build_social_update(b_id, entities, "相濡以沫"),
                            per_session,
                        )
                continue
            self._golden_awarded.add(pair)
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
        send_social_sys(ent, text, per_session)
