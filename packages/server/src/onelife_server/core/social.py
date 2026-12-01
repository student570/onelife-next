"""Pure Functional Core for soul visibility (age >= 18) and session social bonds."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

import msgspec

SOUL_REVEAL_AGE: float = 18.0
INVITE_EXPIRE_MS: int = 30_000
SOCIAL_RADIUS: int = 8
GOLDEN_COUPLE_AGE: float = 50.0
MAX_HUNGER_REDUCTION: float = 0.25
BRO_SPEED_BONUS: float = 0.08

BOND_LIMITS: dict[str, int] = {
    "lover": 1,
    "bestie": 2,
    "bro": 2,
    "family": 2,
}


class BondPeerSnapshot(msgspec.Struct, frozen=True):
    entity_id: int
    x: int
    y: int
    age: float
    temperature: float


class SocialModifiers(msgspec.Struct, frozen=True):
    hunger_reduction: float = 0.0
    speed_bonus: float = 0.0
    temp_delta: float = 0.0
    golden_couple_partner_ids: tuple[int, ...] = ()


def can_reveal_soul(age: float) -> bool:
    """Return True if player has reached soul reveal age (`>= 18.0`)."""
    return age >= SOUL_REVEAL_AGE


def can_self_name(age: float) -> bool:
    """Return True if player may use `I AM ...` self-naming (`>= 18.0`)."""
    return age >= SOUL_REVEAL_AGE


def can_form_bond(
    a_bonds: Mapping[int, str],
    b_bonds: Mapping[int, str],
    bond_type: str,
    partner_a: int,
    partner_b: int,
) -> tuple[bool, str]:
    """Validate bond type, non-self, non-duplicate, and 1/2/2/2 slot caps."""
    if bond_type not in BOND_LIMITS:
        return False, "invalid_bond_type"
    if partner_a == partner_b:
        return False, "cannot_bond_self"
    if partner_b in a_bonds or partner_a in b_bonds:
        return False, "already_bonded"
    limit = BOND_LIMITS[bond_type]
    count_a = sum(1 for bt in a_bonds.values() if bt == bond_type)
    count_b = sum(1 for bt in b_bonds.values() if bt == bond_type)
    if count_a >= limit or count_b >= limit:
        return False, "bond_slot_full"
    return True, ""


def compute_social_modifiers(
    me: BondPeerSnapshot,
    my_bonds: Mapping[int, str],
    peers_by_id: Mapping[int, BondPeerSnapshot],
    existing_golden_partners: Iterable[int] = (),
) -> SocialModifiers:
    """Compute 8-tile proximity hunger reduction, bro speed, lover warmth, and golden couple."""
    if not my_bonds:
        return SocialModifiers()

    existing_golden = set(existing_golden_partners)
    nearby_count = 0
    has_bro = False
    temp_delta = 0.0
    new_golden: list[int] = []

    for pid, btype in my_bonds.items():
        peer = peers_by_id.get(pid)
        if peer is None:
            continue
        if max(abs(peer.x - me.x), abs(peer.y - me.y)) > SOCIAL_RADIUS:
            continue
        nearby_count += 1
        if btype == "bro":
            has_bro = True
        elif btype == "lover":
            temp_delta += (peer.temperature - me.temperature) * 0.15
            if (
                me.age >= GOLDEN_COUPLE_AGE
                and peer.age >= GOLDEN_COUPLE_AGE
                and pid not in existing_golden
            ):
                new_golden.append(pid)

    hunger_reduction = min(MAX_HUNGER_REDUCTION, nearby_count * 0.08)
    speed_bonus = BRO_SPEED_BONUS if has_bro else 0.0
    return SocialModifiers(
        hunger_reduction=hunger_reduction,
        speed_bonus=speed_bonus,
        temp_delta=temp_delta,
        golden_couple_partner_ids=tuple(new_golden),
    )
