"""Soul visibility (age >= 18.0), I AM self-naming gate, and life_history audit records."""

from __future__ import annotations

import msgspec
from onelife_schema import ChatEvent, SoulAwaken

from onelife_server.core.social import can_reveal_soul, can_self_name
from onelife_server.world.entities import EntityTable, PlayerEntity


class LifeHistoryRecord(msgspec.Struct, frozen=True):
    entity_id: int
    soul_id: str | None
    character_name: str
    is_eve: bool
    age_years: int
    cause: str
    death_x: int
    death_y: int
    lineage_eve_id: int
    ts_ms: int


def check_soul_awakening(
    entities: EntityTable,
    per_session: dict[int, list[bytes]],
) -> bool:
    """Broadcast `SoulAwaken` when a player crosses `age >= 18.0`; returns True if any awakened."""
    awakened_any = False
    newly: list[SoulAwaken] = []
    for ent in entities.all_entities():
        if not ent.soul_awakened and ent.soul_id is not None and can_reveal_soul(ent.age):
            ent.soul_awakened = True
            awakened_any = True
            newly.append(SoulAwaken(entity_id=ent.entity_id, soul_id=ent.soul_id))
    if not newly:
        return False
    encoded = [msgspec.msgpack.encode(pkt) for pkt in newly]
    for sid in entities.session_ids():
        per_session.setdefault(sid, []).extend(encoded)
    return awakened_any


def handle_say_or_self_name(
    speaker: PlayerEntity,
    text: str,
    entities: EntityTable,
    per_session: dict[int, list[bytes]],
) -> bool:
    """Handle `I AM <name>` age-18 gate or broadcast `ChatEvent`; returns True if entity dirty."""
    cleaned = text.replace("\r", " ").replace("\n", " ").strip()[:512]
    if not cleaned:
        return False
    if cleaned.upper().startswith("I AM "):
        if not can_self_name(speaker.age):
            warn = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="未满18岁无法自命名 (Must be 18+ to self-name)",
                is_system=True,
            )
            per_session.setdefault(speaker.session_id, []).append(msgspec.msgpack.encode(warn))
            return False
        new_name = cleaned[5:].strip()[:32]
        if new_name:
            speaker.identifier = new_name
            return True
        return False

    evt = ChatEvent(
        speaker_entity_id=speaker.entity_id,
        speaker_name=speaker.identifier.upper()[:32],
        text=cleaned,
    )
    raw = msgspec.msgpack.encode(evt)
    for sid in entities.session_ids():
        per_session.setdefault(sid, []).append(raw)
    return False


def encode_life_history(ent: PlayerEntity, cause: str, ts_ms: int) -> bytes:
    """Serialize death biography event for AppendEvent (`life_history`)."""
    rec = LifeHistoryRecord(
        entity_id=ent.entity_id,
        soul_id=ent.soul_id,
        character_name=ent.identifier.upper()[:32],
        is_eve=ent.is_eve,
        age_years=round(ent.age),
        cause=cause,
        death_x=ent.x,
        death_y=ent.y,
        lineage_eve_id=ent.lineage_eve_id,
        ts_ms=ts_ms,
    )
    return msgspec.msgpack.encode(rec)
