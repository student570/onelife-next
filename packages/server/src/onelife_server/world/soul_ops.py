"""Soul visibility (age >= 18.0), I AM/YOU ARE naming, age speech cap & life_history records."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ChatEvent, RoleLevel, SoulAwaken

from onelife_server.core.social import can_reveal_soul, can_self_name
from onelife_server.world.entities import EntityTable, PlayerEntity

if TYPE_CHECKING:
    from onelife_server.world.social_ops import SocialManager

CHAT_HEARING_RADIUS: int = 16
_I_AM_RE = re.compile(r"^I\s+AM(?:\s+(.*))?$")
_YOU_ARE_RE = re.compile(r"^YOU\s+ARE(?:\s+(.*))?$")
RESERVED_NAMES: frozenset[str] = frozenset(
    {"SYSTEM", "ADMIN", "MODERATOR", "MOD", "SERVER", "UNNAMED", "GM", "OWNER", "ROOT"}
)
_NAME_TOKEN_RE = re.compile(r"[A-Z]+")


def _contains_reserved_name(name: str) -> bool:
    return any(tok in RESERVED_NAMES for tok in _NAME_TOKEN_RE.findall(name.upper()))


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
    *,
    social: SocialManager | None = None,
) -> bool:
    """Send `SoulAwaken` to awakened player and visible observers; returns True if any awakened."""
    awakened_any = False
    newly: list[tuple[PlayerEntity, bytes]] = []
    all_ents = entities.all_entities()
    for ent in all_ents:
        if (
            not ent.soul_awakened
            and ent.session_id > 0
            and ent.soul_id is not None
            and can_reveal_soul(ent.age)
        ):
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
                or (observer.vog_enabled and observer.role == RoleLevel.ADMIN)
                or ent.entity_id in observer.visible_entity_ids
            ):
                _enqueue_pkt(per_session, observer.session_id, raw)
        if social is not None:
            social.notify_partners_update(ent.entity_id, entities, per_session)
    return awakened_any


def _display_name(ent: PlayerEntity) -> str:
    return ent.character_name.upper()[:32] if ent.character_name else "UNNAMED"


def format_child_name_with_surname(given_name: str, mother_name: str) -> str:
    """Combine given name with mother's surname, trimming given name first to fit 32 chars."""
    clean_given = given_name.strip().upper()
    mother_parts = mother_name.strip().upper().split()
    if len(mother_parts) >= 2 and clean_given:
        surname = mother_parts[-1][:32]
        if clean_given.split()[-1] != surname:
            max_first = 32 - len(surname) - 1
            if max_first >= 1:
                first = clean_given[:max_first].rstrip()
                if first:
                    return f"{first} {surname}"
            return surname
    return clean_given[:32]


def try_self_name(
    speaker: PlayerEntity,
    raw_name: str,
    per_session: dict[int, list[bytes]],
    *,
    usage_hint: str = "用法: I AM <名字>",
) -> bool:
    """Validate permissions and apply self-naming; returns True if entity name changed."""
    eve_eligible = speaker.is_eve and speaker.age >= 14.0
    if not (can_self_name(speaker.age) or eve_eligible):
        warn = ChatEvent(
            speaker_entity_id=0,
            speaker_name="SYSTEM",
            text="未满18岁无法自命名（夏娃需满14岁）",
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
    new_name = raw_name.strip()[:32]
    if not new_name:
        hint = ChatEvent(
            speaker_entity_id=0,
            speaker_name="SYSTEM",
            text=usage_hint,
            is_system=True,
        )
        _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(hint))
        return False
    if _contains_reserved_name(new_name):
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


def _find_namable_child(mother: PlayerEntity, entities: EntityTable) -> PlayerEntity | None:
    """Return nearest online unnamed child of `mother` within 8 tiles, if any."""
    candidates: list[tuple[int, int, PlayerEntity]] = []
    for ent in entities.all_entities():
        if (
            ent.entity_id == mother.entity_id
            or ent.mother_entity_id != mother.entity_id
            or ent.session_id <= 0
            or ent.character_name != ""
        ):
            continue
        dist = max(abs(ent.x - mother.x), abs(ent.y - mother.y))
        if dist <= 8:
            candidates.append((dist, ent.entity_id, ent))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[0][2]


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
    iam_match = _I_AM_RE.match(cleaned)
    if iam_match is not None:
        return try_self_name(speaker, iam_match.group(1) or "", per_session)

    dirty = False
    you_are_match = _YOU_ARE_RE.match(cleaned)
    if you_are_match is not None and speaker.age >= 14.0:
        given_name = (you_are_match.group(1) or "").strip()[:32]
        if not given_name:
            hint = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="用法: YOU ARE <名字>",
                is_system=True,
            )
            _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(hint))
            return False
        if _contains_reserved_name(given_name):
            res_warn = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="该名称为系统保留名，请更换其他名字",
                is_system=True,
            )
            _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(res_warn))
            return False
        child = _find_namable_child(speaker, entities)
        if child is None:
            warn = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text="附近 8 格内没有可命名的无名子女",
                is_system=True,
            )
            _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(warn))
            return False
        child.character_name = format_child_name_with_surname(given_name, speaker.character_name)
        dirty = True
        mom_ack = ChatEvent(
            speaker_entity_id=0,
            speaker_name="SYSTEM",
            text=f"已为子女命名为: {child.character_name}",
            is_system=True,
        )
        child_ack = ChatEvent(
            speaker_entity_id=0,
            speaker_name="SYSTEM",
            text=f"母亲为你取名为: {child.character_name}",
            is_system=True,
        )
        _enqueue_pkt(per_session, speaker.session_id, msgspec.msgpack.encode(mom_ack))
        _enqueue_pkt(per_session, child.session_id, msgspec.msgpack.encode(child_ack))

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
            or (listener.vog_enabled and listener.role == RoleLevel.ADMIN)
            or max(abs(listener.x - speaker.x), abs(listener.y - speaker.y)) <= CHAT_HEARING_RADIUS
        ):
            _enqueue_pkt(per_session, listener.session_id, raw)
    return dirty


def build_birth_welcome_text(ent: PlayerEntity) -> str:
    """Build a concise role-specific welcome guide for a newly born player."""
    if ent.is_eve:
        return (
            "欢迎来到 OneLife！你以夏娃身份降生，可输入 I AM <名字> 自命名，"
            "放置家园标记可建立家园，输入 /help 查看全部指令"
        )
    mother_label = ent.mother_name.upper()[:32] if ent.mother_name else "母亲"
    return (
        f"你降生在 {mother_label} 身边！3 岁前需由母亲抱起哺乳维生，"
        "幼年说话字数受年龄限制，输入 /help 查看全部指令"
    )


def encode_life_history(ent: PlayerEntity, cause: str, ts_ms: int) -> bytes:
    """Serialize death biography event for AppendEvent (`life_history`)."""
    rec = LifeHistoryRecord(
        entity_id=ent.entity_id,
        soul_id=ent.soul_id,
        character_name=ent.character_name.upper()[:32],
        is_eve=ent.is_eve,
        age_years=int(ent.age),
        cause=cause,
        death_x=ent.x,
        death_y=ent.y,
        lineage_eve_id=ent.lineage_eve_id,
        ts_ms=ts_ms,
    )
    return msgspec.msgpack.encode(rec)
