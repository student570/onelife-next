"""Property fence object ID sets, classification helpers, and PropertyRecord model."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import cast

import msgspec
from onelife_schema import ServerObjectDef

from onelife_server.persistence.sqlite_writer import PropertyClaimRow
from onelife_server.world.entities import PlayerEntity

# --- Real OneLifeData7 v437 Property Fence Object ID Sets ---
PROPOSED_FENCE_IDS: frozenset[int] = frozenset({2965, 2968, 2972})
PROPOSED_GATE_IDS: frozenset[int] = frozenset({2966})
APPROVED_FENCE_IDS: frozenset[int] = frozenset({2970, 2971, 2973})
APPROVED_GATE_IDS: frozenset[int] = frozenset({2974})
SOLID_FENCE_IDS: frozenset[int] = frozenset({2959, 2960, 2961})
SOLID_GATE_IDS: frozenset[int] = frozenset({2962, 2963})
SOLID_BOX_IDS: frozenset[int] = frozenset({3148, 3151, 3152})
SHAKY_FENCE_IDS: frozenset[int] = frozenset({2982, 2985, 2986})
SHAKY_GATE_IDS: frozenset[int] = frozenset({2983, 2984})
SHAKY_BOX_IDS: frozenset[int] = frozenset({4025, 4026, 4027})
RENEWED_FENCE_IDS: frozenset[int] = frozenset({3093, 3095, 3096})
RENEWED_BOX_IDS: frozenset[int] = frozenset({3150, 3153, 3154})
RICKETY_PROPERTY_IDS: frozenset[int] = frozenset({2976, 2977, 2978, 3149, 3155, 3156})
REMOVAL_NOTICE_IDS: frozenset[int] = frozenset(range(3114, 3124))

PROPOSED_OR_APPROVED_IDS: frozenset[int] = (
    PROPOSED_FENCE_IDS | PROPOSED_GATE_IDS | APPROVED_FENCE_IDS | APPROVED_GATE_IDS
)
PROPERTY_GATE_IDS: frozenset[int] = SOLID_GATE_IDS | SHAKY_GATE_IDS
PROPERTY_BOX_IDS: frozenset[int] = SOLID_BOX_IDS | SHAKY_BOX_IDS | RENEWED_BOX_IDS
TEMPORARY_PROPERTY_IDS: frozenset[int] = SHAKY_FENCE_IDS | SHAKY_GATE_IDS | SHAKY_BOX_IDS
RENEWED_PROPERTY_IDS: frozenset[int] = RENEWED_FENCE_IDS | RENEWED_BOX_IDS
DEGRADED_PROPERTY_IDS: frozenset[int] = RICKETY_PROPERTY_IDS | REMOVAL_NOTICE_IDS
ACTIVE_PROPERTY_IDS: frozenset[int] = (
    SOLID_FENCE_IDS
    | SOLID_GATE_IDS
    | SOLID_BOX_IDS
    | SHAKY_FENCE_IDS
    | SHAKY_GATE_IDS
    | SHAKY_BOX_IDS
    | RENEWED_FENCE_IDS
    | RENEWED_BOX_IDS
)

# --- Enclosure BFS & Ownership Policy Constants ---
MAX_ENCLOSURE_TILES: int = 256
MAX_ENCLOSURE_RADIUS: int = 24
ENCLOSURE_CACHE_TTL_MS: int = 2_000
MAX_ENCLOSURE_CACHE_ENTRIES: int = 4_096
DEFAULT_SHAKY_TTL_MS: int = 3_600_000  # 1 hour for temporary/shaky property
DEFAULT_RENEWED_TTL_MS: int = 7 * 86_400_000  # 7 days for renewed property
DEFAULT_HEIRLESS_GRACE_MS: int = 600_000  # 10 minutes grace when owner dies without heir

PROTECTED_TILE_ACTIONS: frozenset[str] = frozenset(
    {"pickup", "swap", "drop", "put", "take", "use", "mount", "dismount"}
)


def obj_text(obj: ServerObjectDef | None) -> str:
    if obj is None:
        return ""
    return f"{obj.base_name} {obj.raw_description}".lower()


def is_degraded_property_object(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for rickety fences/boxes or unsigned/partial/removal notices."""
    if oid <= 0:
        return False
    if oid in DEGRADED_PROPERTY_IDS:
        return True
    text = obj_text(obj)
    if not text:
        return False
    has_prop_noun = any(k in text for k in ("property", "fence", "gate", "notice"))
    if not has_prop_noun:
        return False
    return any(k in text for k in ("rickety", "removal notice", "unsigned", "partial"))


def is_pending_property_object(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for proposed/approved property fences or gates not yet finalized."""
    if oid <= 0:
        return False
    if oid in PROPOSED_OR_APPROVED_IDS:
        return True
    text = obj_text(obj)
    if not text:
        return False
    has_prop_noun = "property" in text and ("fence" in text or "gate" in text)
    return has_prop_noun and ("proposed" in text or "approved" in text)


def is_property_gate(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for active owned/temp-owned property gates (v437 or synthetic)."""
    if oid <= 0 or is_degraded_property_object(oid, obj) or is_pending_property_object(oid, obj):
        return False
    if oid in PROPERTY_GATE_IDS:
        return True
    text = obj_text(obj)
    if not text or "gate" not in text:
        return False
    return "property gate" in text or "+owned" in text or "+tempowned" in text


def is_property_box(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for active property fence boxes (v437 or synthetic)."""
    if oid <= 0 or is_degraded_property_object(oid, obj) or is_pending_property_object(oid, obj):
        return False
    if oid in PROPERTY_BOX_IDS:
        return True
    text = obj_text(obj)
    return "property fence box" in text or ("property" in text and "box" in text)


def is_temporary_property_object(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for temporary/shaky property fences, gates, or boxes."""
    if oid <= 0 or is_degraded_property_object(oid, obj) or is_pending_property_object(oid, obj):
        return False
    if oid in TEMPORARY_PROPERTY_IDS:
        return True
    text = obj_text(obj)
    return ("+tempowned" in text) or ("shaky" in text and "property" in text)


def is_renewed_property_object(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for renewed property fences or boxes."""
    if oid <= 0 or is_degraded_property_object(oid, obj) or is_pending_property_object(oid, obj):
        return False
    if oid in RENEWED_PROPERTY_IDS:
        return True
    text = obj_text(obj)
    return "renewed" in text and "property" in text


def is_active_property_object(oid: int, obj: ServerObjectDef | None = None) -> bool:
    """Return True for any active protected property fence, gate, or fence box."""
    if oid <= 0 or is_degraded_property_object(oid, obj) or is_pending_property_object(oid, obj):
        return False
    if oid in ACTIVE_PROPERTY_IDS:
        return True
    if obj is None or not obj.permanent:
        return False
    text = obj_text(obj)
    if not text or "twigs" in text or "gathering" in text:
        return False
    return (
        "+owned" in text
        or "+tempowned" in text
        or "property fence" in text
        or "property gate" in text
    )


def resolve_player_account_id(ent: PlayerEntity) -> str:
    """Return canonical persistent account ID (soul_id > account_email > empty)."""
    if ent.soul_id and ent.soul_id.strip():
        return ent.soul_id.strip().lower()
    if ent.account_email and ent.account_email.strip():
        return ent.account_email.strip().lower()
    return ""


def player_display_name(ent: PlayerEntity) -> str:
    return ent.character_name.upper()[:32] if ent.character_name else f"#{ent.entity_id}"


@dataclass
class PropertyRecord:
    """Ownership record for a single property fence, gate, or fence box tile."""

    x: int
    y: int
    owner_account_id: str
    owner_entity_id: int
    owner_lineage_id: int
    owner_name: str = ""
    trusted_account_ids: set[str] = field(default_factory=set)
    trusted_entity_ids: set[int] = field(default_factory=set)
    created_ms: int = 0
    expires_ms: int = 0
    grace_expiry: bool = False
    trusted_labels: dict[str, str] = field(default_factory=dict)

    def owner_key(self) -> str:
        """Canonical owner key unifying fences owned by the same account or entity."""
        if self.owner_account_id:
            return f"acc:{self.owner_account_id}"
        return f"eid:{self.owner_entity_id}"

    def is_expired(self, now_ms: int) -> bool:
        return self.expires_ms > 0 and now_ms >= self.expires_ms

    def to_row(self) -> PropertyClaimRow:
        clean_labels = {
            k: v
            for k, v in sorted(self.trusted_labels.items())
            if k in self.trusted_account_ids and v.strip()
        }
        if self.grace_expiry or clean_labels:
            acc_payload: object = {
                "accounts": sorted(self.trusted_account_ids),
                "labels": clean_labels,
                "grace": self.grace_expiry,
            }
        else:
            acc_payload = sorted(self.trusted_account_ids)
        return PropertyClaimRow(
            x=self.x,
            y=self.y,
            owner_account_id=self.owner_account_id,
            owner_entity_id=self.owner_entity_id,
            owner_lineage_id=self.owner_lineage_id,
            owner_name=self.owner_name,
            trusted_accounts_json=json.dumps(acc_payload),
            trusted_entities_json=json.dumps(sorted(self.trusted_entity_ids)),
            created_ms=self.created_ms,
            expires_ms=self.expires_ms,
        )

    @classmethod
    def from_row(cls, row: PropertyClaimRow) -> PropertyRecord:
        trusted_acc: set[str] = set()
        trusted_eid: set[int] = set()
        trusted_labels: dict[str, str] = {}
        grace_expiry = False
        if row.trusted_accounts_json:
            try:
                raw_parsed: object = msgspec.json.decode(row.trusted_accounts_json)
                if isinstance(raw_parsed, list):
                    for acc_item in cast(list[object], raw_parsed):
                        if isinstance(acc_item, str) and acc_item.strip():
                            trusted_acc.add(acc_item.strip().lower())
                elif isinstance(raw_parsed, dict):
                    parsed_map = cast(dict[object, object], raw_parsed)
                    raw_accs = parsed_map.get("accounts")
                    if isinstance(raw_accs, list):
                        for acc_item in cast(list[object], raw_accs):
                            if isinstance(acc_item, str) and acc_item.strip():
                                trusted_acc.add(acc_item.strip().lower())
                    raw_lbls = parsed_map.get("labels")
                    if isinstance(raw_lbls, dict):
                        for lk, lv in cast(dict[object, object], raw_lbls).items():
                            if (
                                isinstance(lk, str)
                                and isinstance(lv, str)
                                and lk.strip()
                                and lv.strip()
                            ):
                                trusted_labels[lk.strip().lower()] = lv.strip()
                    grace_expiry = bool(parsed_map.get("grace", False))
            except msgspec.DecodeError:
                pass
        if row.trusted_entities_json:
            try:
                parsed_eid = msgspec.json.decode(row.trusted_entities_json, type=list[int])
                for eid_item in parsed_eid:
                    trusted_eid.add(eid_item)
            except msgspec.DecodeError:
                pass
        return cls(
            x=row.x,
            y=row.y,
            owner_account_id=row.owner_account_id.strip().lower(),
            owner_entity_id=row.owner_entity_id,
            owner_lineage_id=row.owner_lineage_id,
            owner_name=row.owner_name,
            trusted_account_ids=trusted_acc,
            trusted_entity_ids=trusted_eid,
            created_ms=row.created_ms,
            expires_ms=row.expires_ms,
            grace_expiry=grace_expiry,
            trusted_labels=trusted_labels,
        )


def untrust_by_query_claims(
    claims: dict[tuple[int, int], PropertyRecord],
    owner: PlayerEntity,
    query: str,
    *,
    is_owner_fn: Callable[[PropertyRecord, PlayerEntity], bool],
    persist_upsert_fn: Callable[[PropertyRecord], None],
    now_ms: int,
) -> tuple[bool, int, str]:
    """Revoke offline/reborn trusted entries by account ID, last name, entity ID, or `all`."""
    owned = [
        rec for rec in claims.values() if is_owner_fn(rec, owner) and not rec.is_expired(now_ms)
    ]
    cleaned = query.strip()
    if not owned or not cleaned:
        return False, 0, ""
    low = cleaned.lower()
    changed = 0
    matched_label = cleaned
    for rec in owned:
        removed = False
        if low == "all":
            if rec.trusted_account_ids or rec.trusted_entity_ids or rec.trusted_labels:
                rec.trusted_account_ids.clear()
                rec.trusted_entity_ids.clear()
                rec.trusted_labels.clear()
                removed = True
                matched_label = "全部授权成员"
        else:
            drop_accs = [
                acc
                for acc in rec.trusted_account_ids
                if acc == low or rec.trusted_labels.get(acc, "").strip().lower() == low
            ]
            for acc in drop_accs:
                lbl = rec.trusted_labels.pop(acc, "")
                if lbl:
                    matched_label = lbl
                rec.trusted_account_ids.discard(acc)
                removed = True
            if cleaned.isdigit() and int(cleaned) in rec.trusted_entity_ids:
                rec.trusted_entity_ids.discard(int(cleaned))
                removed = True
        if removed:
            changed += 1
            persist_upsert_fn(rec)
    return changed > 0, changed, matched_label


def build_inherited_claim_record(
    x: int,
    y: int,
    enc: PropertyRecord,
    *,
    now_ms: int,
    resolved_expires: int,
) -> PropertyRecord:
    eff_expires = resolved_expires
    if enc.expires_ms > 0:
        eff_expires = (
            min(resolved_expires, enc.expires_ms) if resolved_expires > 0 else enc.expires_ms
        )
    return PropertyRecord(
        x,
        y,
        enc.owner_account_id,
        enc.owner_entity_id,
        enc.owner_lineage_id,
        enc.owner_name,
        set(enc.trusted_account_ids),
        set(enc.trusted_entity_ids),
        now_ms,
        eff_expires,
        trusted_labels=dict(enc.trusted_labels),
    )


def build_owner_claim_record(
    x: int,
    y: int,
    owner: PlayerEntity,
    claims: Mapping[tuple[int, int], PropertyRecord],
    *,
    now_ms: int,
    resolved_expires: int,
) -> PropertyRecord:
    rec = PropertyRecord(
        x,
        y,
        resolve_player_account_id(owner),
        owner.entity_id,
        owner.lineage_eve_id,
        player_display_name(owner),
        created_ms=now_ms,
        expires_ms=resolved_expires,
    )
    o_key = rec.owner_key()
    for other in claims.values():
        if other.owner_key() == o_key and not (now_ms > 0 and other.is_expired(now_ms)):
            rec.trusted_account_ids.update(other.trusted_account_ids)
            rec.trusted_entity_ids.update(other.trusted_entity_ids)
            rec.trusted_labels.update(other.trusted_labels)
            break
    return rec
