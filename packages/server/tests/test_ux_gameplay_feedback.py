"""Regression tests for Wave 2 Track UX-Impl-C server gameplay feedback & command UX."""

from __future__ import annotations

from pathlib import Path

import msgspec
from onelife_schema import (
    ChatEvent,
    RoleLevel,
    SayChat,
    ServerWorldBundle,
    SocialCommand,
    TileDelta,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.entities import EntityTable
from onelife_server.world.social_ops import SocialManager
from onelife_server.world.social_ops_dispatch import dispatch_chat_social_admin
from onelife_server.world.soul_ops import build_birth_welcome_text, handle_say_or_self_name
from onelife_server.world.tick_engine_events import (
    emit_physiology_edge_hints,
    emit_throttled_system_hint,
)
from onelife_server.world.timing_wheel import DecayTimingWheel


def _decode_chats(per_session: dict[int, list[bytes]], sid: int) -> list[ChatEvent]:
    out: list[ChatEvent] = []
    for raw in per_session.get(sid, []):
        try:
            evt = msgspec.msgpack.decode(raw, type=ChatEvent)
            out.append(evt)
        except msgspec.DecodeError:
            continue
    return out


def test_throttled_system_hint_cooldown_and_different_text() -> None:
    entities = EntityTable()
    ent = entities.spawn_player(10, "p1")
    per_session: dict[int, list[bytes]] = {}

    assert emit_throttled_system_hint(ent, "禁止操作", 1_000, per_session, cooldown_ms=2500)
    # Same text within cooldown -> suppressed
    assert not emit_throttled_system_hint(ent, "禁止操作", 2_000, per_session, cooldown_ms=2500)
    # Different text -> emitted immediately
    assert emit_throttled_system_hint(ent, "另一条提示", 2_100, per_session, cooldown_ms=2500)
    # Original text again -> emitted immediately since last text changed
    assert emit_throttled_system_hint(ent, "禁止操作", 2_200, per_session, cooldown_ms=2500)
    # Same text after cooldown expires -> emitted
    assert emit_throttled_system_hint(ent, "禁止操作", 4_800, per_session, cooldown_ms=2500)

    # Reset caches clears throttle state
    ent.reset_sync_caches()
    assert ent.last_sys_hint_text == ""
    assert ent.last_sys_hint_ms == 0
    assert emit_throttled_system_hint(ent, "禁止操作", 4_900, per_session, cooldown_ms=2500)

    msgs = [m.text for m in _decode_chats(per_session, 10)]
    assert msgs == ["禁止操作", "另一条提示", "禁止操作", "禁止操作", "禁止操作"]


def test_birth_welcome_text_eve_and_baby() -> None:
    entities = EntityTable()
    eve = entities.spawn_player(1, "eve", is_eve=True, age=14.0)
    baby = entities.spawn_player(2, "baby", is_eve=False, age=0.0, mother_name="ALICE")

    eve_text = build_birth_welcome_text(eve)
    assert "I AM" in eve_text
    assert "/help" in eve_text
    assert "夏娃" in eve_text

    baby_text = build_birth_welcome_text(baby)
    assert "ALICE" in baby_text
    assert "哺乳" in baby_text
    assert "/help" in baby_text


def test_you_are_naming_bidirectional_feedback() -> None:
    entities = EntityTable()
    mom = entities.spawn_player(1, "mom", age=22.0, character_name="ALICE SMITH", x=10, y=10)
    baby = entities.spawn_player(
        2, "baby", age=0.5, is_eve=False, mother_entity_id=mom.entity_id, x=11, y=10
    )
    per_session: dict[int, list[bytes]] = {}

    dirty = handle_say_or_self_name(mom, "YOU ARE BOB", entities, per_session)
    assert dirty is True
    assert baby.character_name == "BOB SMITH"

    mom_sys = [m.text for m in _decode_chats(per_session, 1) if m.is_system]
    child_sys = [m.text for m in _decode_chats(per_session, 2) if m.is_system]
    assert "已为子女命名为: BOB SMITH" in mom_sys
    assert "母亲为你取名为: BOB SMITH" in child_sys


def test_social_chinese_labels_and_find_direction_distance() -> None:
    entities = EntityTable()
    a = entities.spawn_player(1, "a", age=20.0, character_name="ALICE", x=0, y=0)
    b = entities.spawn_player(2, "b", age=20.0, character_name="BOB", x=3, y=2)
    social = SocialManager()
    per_session: dict[int, list[bytes]] = {}
    events: list[AppendEvent] = []

    social.handle_command(
        a,
        SocialCommand(op="invite", bond_type="lover", target="BOB"),
        entities,
        1000,
        per_session,
        events,
    )
    a_texts = [m.text for m in _decode_chats(per_session, 1) if m.is_system]
    assert any("恋人" in t and "BOB" in t for t in a_texts)

    per_session.clear()
    social.handle_command(b, SocialCommand(op="accept"), entities, 1500, per_session, events)
    a_acc = [m.text for m in _decode_chats(per_session, 1) if m.is_system]
    b_acc = [m.text for m in _decode_chats(per_session, 2) if m.is_system]
    assert any("结缘（恋人）" in t for t in a_acc)
    assert any("结缘（恋人）" in t for t in b_acc)

    # Move B to (5, -2) -> dx=+5 (东), dy=-2 (南), Chebyshev dist=5, direction=东南
    b.x, b.y = 5, -2
    per_session.clear()
    social.handle_command(
        a, SocialCommand(op="rel"), entities, 2000, per_session, events, echo_rel_chat=True
    )
    a_rel = [m.text for m in _decode_chats(per_session, 1) if m.is_system]
    assert any("恋人:BOB" in t for t in a_rel)

    per_session.clear()
    social.handle_command(a, SocialCommand(op="find"), entities, 2100, per_session, events)
    a_find = [m.text for m in _decode_chats(per_session, 1) if m.is_system]
    assert any("恋人:BOB" in t and "距5格" in t and "东南" in t for t in a_find)


def test_help_categories_and_typo_suggestions(tmp_path: Path) -> None:
    entities = EntityTable()
    player = entities.spawn_player(1, "p1", age=20.0, role=RoleLevel.PLAYER)
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    bundle = ServerWorldBundle(
        schema_version=1,
        data_version=1,
        source_commit="test",
        objects={},
        categories={},
        transitions=(),
        ground_heat={},
    )
    store = AccountStore(tmp_path / "accounts.sqlite3")
    social = SocialManager()
    per_session: dict[int, list[bytes]] = {}
    events: list[AppendEvent] = []
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    def _dispatch(text: str) -> list[str]:
        per_session.clear()
        dispatch_chat_social_admin(
            [(1, SayChat(text=text))],
            entities=entities,
            grid=grid,
            timing_wheel=wheel,
            world_bundle=bundle,
            world_seed=1,
            schedule_tile_fn=lambda _x, _y, _o, _t: 0,
            account_store=store,
            social=social,
            now_ms=5_000,
            per_session=per_session,
            append_events=events,
            changed_tiles_by_chunk=changed,
        )
        return [m.text for m in _decode_chats(per_session, 1) if m.is_system]

    assert player.session_id == 1

    social_help = _dispatch("/help 社交")
    assert any("【社交与羁绊指令】" in t and "/invite" in t for t in social_help)

    alias_help = _dispatch("/help family")
    assert any("【家族与领袖指令】" in t and "YOU ARE" in t for t in alias_help)

    bad_cat = _dispatch("/help 不存在分类")
    assert any("未知帮助分类" in t for t in bad_cat)

    typo_msgs = _dispatch("/inivte")
    assert any("未知命令: /inivte" in t and "/invite" in t for t in typo_msgs)

    far_msgs = _dispatch("/foobarxyz")
    assert any("未知命令: /foobarxyz" in t and "你可能想输入" not in t for t in far_msgs)


def test_physiology_edge_hints_dying_craving_and_temp() -> None:
    entities = EntityTable()
    ent = entities.spawn_player(5, "p5", age=25.0)
    ent.yum_bonus = 4
    ent.yum_chain = 3
    ent.temperature = 0.5
    per_session: dict[int, list[bytes]] = {}

    # 1. Dying edge triggers once when transitioning False -> True
    emit_physiology_edge_hints(
        ent,
        prev_dying=False,
        cur_dying=True,
        satisfied_craving=False,
        now_ms=10_000,
        per_session=per_session,
    )
    emit_physiology_edge_hints(
        ent,
        prev_dying=True,
        cur_dying=True,
        satisfied_craving=False,
        now_ms=11_000,
        per_session=per_session,
    )
    texts = [m.text for m in _decode_chats(per_session, 5)]
    assert len(texts) == 1
    assert "濒死" in texts[0]

    # 2. Craving satisfied shows yum_bonus & yum_chain
    per_session.clear()
    emit_physiology_edge_hints(
        ent,
        prev_dying=False,
        cur_dying=False,
        satisfied_craving=True,
        now_ms=12_000,
        per_session=per_session,
    )
    texts = [m.text for m in _decode_chats(per_session, 5)]
    assert len(texts) == 1
    assert "+4" in texts[0] and "x3" in texts[0]

    # 3. Cold temperature throttled at 20_000ms
    per_session.clear()
    ent.temperature = 0.10
    emit_physiology_edge_hints(
        ent,
        prev_dying=False,
        cur_dying=False,
        satisfied_craving=False,
        now_ms=30_000,
        per_session=per_session,
    )
    emit_physiology_edge_hints(
        ent,
        prev_dying=False,
        cur_dying=False,
        satisfied_craving=False,
        now_ms=45_000,
        per_session=per_session,
    )
    emit_physiology_edge_hints(
        ent,
        prev_dying=False,
        cur_dying=False,
        satisfied_craving=False,
        now_ms=50_000,
        per_session=per_session,
    )
    cold_texts = [m.text for m in _decode_chats(per_session, 5)]
    assert len(cold_texts) == 2
    assert all("体温过低" in t for t in cold_texts)

    # 4. Hot temperature emits immediately since message differs from cold
    per_session.clear()
    ent.temperature = 0.90
    emit_physiology_edge_hints(
        ent,
        prev_dying=False,
        cur_dying=False,
        satisfied_craving=False,
        now_ms=51_000,
        per_session=per_session,
    )
    hot_texts = [m.text for m in _decode_chats(per_session, 5)]
    assert len(hot_texts) == 1
    assert "体温过高" in hot_texts[0]
