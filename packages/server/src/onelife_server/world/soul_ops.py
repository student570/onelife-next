"""Soul visibility (age >= 18.0), I AM/YOU ARE naming, age speech cap & life_history records."""

from __future__ import annotations

import msgspec
from onelife_schema import ChatEvent, SoulAwaken

from onelife_server.core.social import can_reveal_soul, can_self_name
from onelife_server.world.entities import EntityTable, PlayerEntity

CHAT_HEARING_RADIUS: int = 16
RESERVED_NAMES: frozenset[str] = frozenset(
    {"SYSTEM", "ADMIN", "MODERATOR", "MOD", "SERVER", "UNNAMED", "GM", "OWNER", "ROOT"}
)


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


def _enqueue_pkt(per_session: dict[int, list[bytes]], session_id: int, raw: bytes) -> None:
    if session_id > 0:
        per_session.setdefault(session_id, []).append(raw)


def max_speech_length_for_age(age: float) -> int:
    """Return OHOL age-gated maximum speech character count (0y -> 1 char, scaling up to 512)."""
    if age < 1.0:
        return 1
    if age < 2.0:
        return 2
    if age < 3.0:
        return 4
    if age < 4.0:
        return 8
    if age < 6.0:
        return 20
    if age < 10.0:
        return 64
    return 512


def check_soul_awakening(
    entities: EntityTable,
    per_session: dict[int, list[bytes]],
) -> bool:
    """Send `SoulAwaken` to awakened player and visible observers; returns True if any awakened."""
    awakened_any = False
    newly: list[tuple[PlayerEntity, bytes]] = []
    all_ents = entities.all_entities()
    for ent in all_ents:
        if not ent.soul_awakened and ent.soul_id is not None and can_reveal_soul(ent.age):
            ent.soul_awakened = True
            awakened_any = True
            raw = msgspec.msgpack.encode(SoulAwaken(entity_id=ent.entity_id, soul_id=ent.soul_id))
            newly.append((ent, raw))
    if not newly:
        return False
    for ent, raw in newly:
        for observer in all_ents:
            if observer.session_id <= 0:
                continue
            if (
                observer.entity_id == ent.entity_id
                or observer.vog_enabled
                or ent.entity_id in observer.visible_entity_ids
            ):
                _enqueue_pkt(per_session, observer.session_id, raw)
    return awakened_any


def _display_name(ent: PlayerEntity) -> str:
    return ent.character_name.upper()[:32] if ent.character_name else "UNNAMED"


def _apply_mother_naming(
    mother: PlayerEntity,
    given_name: str,
    entities: EntityTable,
) -> bool:
    """Name nearest unnamed child of `mother` within 8 tiles (`YOU ARE <NAME>`)."""
    candidates: list[tuple[int, int, PlayerEntity]] = []
    for ent in entities.all_entities():
        if ent.entity_id == mother.entity_id:
            continue
        if ent.mother_entity_id != mother.entity_id:
            continue
        if ent.character_name != "":
            continue
        dist = max(abs(ent.x - mother.x), abs(ent.y - mother.y))
        if dist <= 8:
            candidates.append((dist, ent.entity_id, ent))
    if not candidates:
        return False
    candidates.sort(key=lambda item: (item[0], item[1]))
    child = candidates[0][2]
    child.character_name = given_name.upper()[:32]
    return True


def handle_say_or_self_name(
    speaker: PlayerEntity,
    text: str,
    entities: EntityTable,
    per_session: dict[int, list[bytes]],
) -> bool:
    """Handle `I AM` / `YOU ARE` naming or age-capped `ChatEvent`; returns True if entity dirty."""
    cleaned = text.replace("\r", " ").replace("\n", " ").strip()[:512]
    if not cleaned:
        return False
    upper = cleaned.upper()
    if upper == "I AM" or upper.startswith("I AM "):
        if not can_self_name(speaker.age):
            warn = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="未满18岁无法自命名 (Must be 18+ to self-name)",
                is_system=True,
            )
            _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(warn))
            return False
        if speaker.character_name:
            dup_warn = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="你已经有名字了，无法重复自命名",
                is_system=True,
            )
            _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(dup_warn))
            return False
        new_name = cleaned[4:].strip()[:32]
        if not new_name:
            hint = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="用法: I AM <名字>",
                is_system=True,
            )
            _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(hint))
            return False
        if new_name.upper() in RESERVED_NAMES:
            res_warn = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="该名称为系统保留名，请更换其他名字",
                is_system=True,
            )
            _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(res_warn))
            return False
        speaker.character_name = new_name.upper()[:32]
        ok_msg = ChatEvent(
            speaker_entity_id=0,
            speaker_name="SYSTEM",
            text=f"已自命名为: {speaker.character_name}",
            is_system=True,
        )
        _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(ok_msg))
        return True

    dirty = False
    if upper == "YOU ARE" or upper.startswith("YOU ARE "):
        given_name = cleaned[7:].strip()[:32]
        if not given_name:
            hint = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="用法: YOU ARE <名字>",
                is_system=True,
            )
            _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(hint))
            return False
        if given_name.upper() in RESERVED_NAMES:
            res_warn = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="该名称为系统保留名，请更换其他名字",
                is_system=True,
            )
            _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(res_warn))
            return False
        dirty = _apply_mother_naming(speaker, given_name, entities)
        if not dirty:
            warn = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="附近 8 格内没有可命名的无名子女",
                is_system=True,
            )
            _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(warn))
            return False

    spoken = cleaned[: max_speech_length_for_age(speaker.age)]
    evt = ChatEvent(
        speaker_entity_id=speaker.entity_id,
        speaker_name=_display_name(speaker),
        text=spoken,
    )
    raw = msgspec.msgpack.encode(evt)
    for listener in entities.all_entities():
        if listener.session_id <= 0:
            continue
        if (
            listener.entity_id == speaker.entity_id
            or listener.vog_enabled
            or max(abs(listener.x - speaker.x), abs(listener.y - speaker.y)) <= CHAT_HEARING_RADIUS
        ):
            _enqueue_pkt(per_session, listener.session_id, raw)
    return dirty


def encode_life_history(ent: PlayerEntity, cause: str, ts_ms: int) -> bytes:
    """Serialize death biography event for AppendEvent (`life_history`)."""
    rec = LifeHistoryRecord(
        entity_id=ent.entity_id,
        soul_id=ent.soul_id,
        character_name=ent.character_name.upper()[:32],
        is_eve=ent.is_eve,
        age_years=round(ent.age),
        cause=cause,
        death_x=ent.x,
        death_y=ent.y,
        lineage_eve_id=ent.lineage_eve_id,
        ts_ms=ts_ms,
    )
    return msgspec.msgpack.encode(rec)
