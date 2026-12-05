"""R5 audit tests covering items 4-5 (social/advanced/soul UX and bind-soul admin audit)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import msgspec
from onelife_schema import (
    ChatEvent,
    RoleLevel,
    SocialCommand,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.admin_handlers import (
    AdminRouteContext,
    _handle_bind_soul,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker
from onelife_server.world.advanced_ops import (
    AdvancedWorldState,
    handle_advanced_chat,
)
from onelife_server.world.chunk_grid import ChunkGrid
from onelife_server.world.entities import EntityTable
from onelife_server.world.social_ops import (
    PLAYER_COMMAND_HELP,
    RelationHistoryRecord,
    SocialManager,
)
from onelife_server.world.soul_ops import handle_say_or_self_name

from packages.server.tests.test_r5_commands_audit_helpers import (
    decode_session as _decode_session,
)
from packages.server.tests.test_r5_commands_audit_helpers import (
    find_by_name as _find_by_name,
)


def test_item4_social_advanced_and_soul_ux_and_audit() -> None:
    assert "CURSE YOU <名>" in PLAYER_COMMAND_HELP
    assert "/invite <lover|bestie|bro|family> [名]" in PLAYER_COMMAND_HELP

    entities = EntityTable()
    grid = ChunkGrid()
    social = SocialManager()
    advanced = AdvancedWorldState()
    now_ms = 50_000

    p1 = entities.spawn_player(1, "p1", x=0, y=0, age=20.0, soul_id="Soul1")
    p1.character_name = "ALICE"
    p2 = entities.spawn_player(2, "p2", x=1, y=0, age=10.0, soul_id="Soul2")
    p2.character_name = "BOB"

    # 1. Unknown SocialCommand op returns system message instead of silent drop
    ps_unk: dict[int, list[bytes]] = {}
    social.handle_command(p1, SocialCommand(op="mystery_op"), entities, now_ms, ps_unk, [])
    unk_msgs = [m for m in _decode_session(ps_unk, 1) if isinstance(m, ChatEvent)]
    assert len(unk_msgs) == 1 and "mystery_op" in unk_msgs[0].text

    # 2. /invite missing args returns exact usage hint
    ps_inv_empty: dict[int, list[bytes]] = {}
    social.handle_command(
        p1, SocialCommand(op="invite", bond_type="", target=""), entities, now_ms, ps_inv_empty, []
    )
    empty_msgs = [m for m in _decode_session(ps_inv_empty, 1) if isinstance(m, ChatEvent)]
    assert (
        len(empty_msgs) == 1
        and empty_msgs[0].text == "用法: /invite <lover|bestie|bro|family> [玩家名|ID]"
    )

    # 3. English reason codes mapped to Chinese
    ps_bad_type: dict[int, list[bytes]] = {}
    social.handle_command(
        p1,
        SocialCommand(op="invite", bond_type="enemy", target="BOB"),
        entities,
        now_ms,
        ps_bad_type,
        [],
    )
    bad_type_msgs = [m for m in _decode_session(ps_bad_type, 1) if isinstance(m, ChatEvent)]
    assert bad_type_msgs and "invalid_bond_type" not in bad_type_msgs[0].text
    assert "无效的关系类型" in bad_type_msgs[0].text

    ps_young: dict[int, list[bytes]] = {}
    social.handle_command(
        p1,
        SocialCommand(op="invite", bond_type="lover", target="BOB"),
        entities,
        now_ms,
        ps_young,
        [],
    )
    young_msgs = [m for m in _decode_session(ps_young, 1) if isinstance(m, ChatEvent)]
    assert young_msgs and "too_young_for_lover" not in young_msgs[0].text
    assert "14" in young_msgs[0].text

    # 4. /unrel appends relation_history with event="dissolved"
    p2.age = 20.0
    evts: list[AppendEvent] = []
    social.handle_command(
        p1, SocialCommand(op="invite", bond_type="bro", target="BOB"), entities, now_ms, {}, evts
    )
    social.handle_command(p2, SocialCommand(op="accept"), entities, now_ms + 100, {}, evts)
    social.handle_command(
        p1, SocialCommand(op="unrel", target="BOB"), entities, now_ms + 200, {}, evts
    )
    rel_recs = [
        msgspec.msgpack.decode(e.payload, type=RelationHistoryRecord)
        for e in evts
        if e.event_type == "relation_history"
    ]
    assert any(r.event == "dissolved" and r.bond_type == "bro" for r in rel_recs)

    # 5. /unfol with no leader & failed /lead both return dirty=False
    h_unfol, d_unfol, m_unfol = handle_advanced_chat(
        advanced, p1, "/unfol", entities, grid, _find_by_name
    )
    assert h_unfol is True and d_unfol is False and m_unfol == "当前没有跟随任何领袖"

    h_self, d_self, _ = handle_advanced_chat(
        advanced, p1, "/lead ALICE", entities, grid, lambda _a, _t, _e: p1
    )
    assert h_self is True and d_self is False

    # 6. <3 years old CURSE / FORGIVE returns (True, False, "未满 3 岁无法执行该指令")
    baby = entities.spawn_player(3, "baby", x=0, y=1, age=2.0, soul_id="SoulBaby")
    for cmd_txt in ("CURSE BOB", "CURSE YOU BOB", "FORGIVE BOB"):
        h_b, d_b, m_b = handle_advanced_chat(advanced, baby, cmd_txt, entities, grid, _find_by_name)
        assert (h_b, d_b, m_b) == (True, False, "未满 3 岁无法执行该指令")

    # 7. soul_ops: lowercase "I am ..." when already named and "you are ..." with no unnamed child
    #    pass through as normal chat, while uppercase commands still trigger naming validation
    ps_chat: dict[int, list[bytes]] = {}
    dirty_iam = handle_say_or_self_name(p1, "I am hungry", entities, ps_chat)
    assert dirty_iam is False
    p2_heard = [m for m in _decode_session(ps_chat, 2) if isinstance(m, ChatEvent)]
    assert any(not c.is_system and c.text == "I am hungry" for c in p2_heard)

    ps_chat2: dict[int, list[bytes]] = {}
    dirty_ya = handle_say_or_self_name(p1, "you are very kind", entities, ps_chat2)
    assert dirty_ya is False
    p2_heard2 = [m for m in _decode_session(ps_chat2, 2) if isinstance(m, ChatEvent)]
    assert any(not c.is_system and c.text == "you are very kind" for c in p2_heard2)

    ps_upper: dict[int, list[bytes]] = {}
    handle_say_or_self_name(p1, "I AM NEWNAME", entities, ps_upper)
    assert [m for m in _decode_session(ps_upper, 2) if isinstance(m, ChatEvent)] == []
    p1_sys = [m for m in _decode_session(ps_upper, 1) if isinstance(m, ChatEvent)]
    assert len(p1_sys) == 1 and p1_sys[0].is_system is True

    ps_upper2: dict[int, list[bytes]] = {}
    handle_say_or_self_name(p1, "YOU ARE CHILD", entities, ps_upper2)
    assert [m for m in _decode_session(ps_upper2, 2) if isinstance(m, ChatEvent)] == []
    p1_sys2 = [m for m in _decode_session(ps_upper2, 1) if isinstance(m, ChatEvent)]
    assert len(p1_sys2) == 1 and p1_sys2[0].is_system is True


def test_item5_bind_soul_records_actor_in_admin_audit(tmp_path: Path) -> None:
    store = AccountStore(tmp_path / "accounts.tsv")
    store.upsert_account("u1@test.com", "key1", role=RoleLevel.PLAYER, status="active")
    store.upsert_account("u2@test.com", "key2", role=RoleLevel.PLAYER, status="active")

    db_path = tmp_path / "audit.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    try:
        ctx = AdminRouteContext(account_store=store, persistence=worker)
        st1, body1 = _handle_bind_soul(
            {"identifier": "u1@test.com", "soulId": "甲魂", "actor": "portal-admin@test.com"},
            ctx,
        )
        assert st1 == 200 and body1["ok"] is True

        st2, body2 = _handle_bind_soul(
            {"identifier": "u2@test.com", "soulId": "乙魂"},
            ctx,
        )
        assert st2 == 200 and body2["ok"] is True
    finally:
        worker.shutdown_and_flush()

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT payload FROM append_events WHERE event_type = 'admin_audit' ORDER BY rowid ASC"
        ).fetchall()
    finally:
        conn.close()

    decoded = [msgspec.msgpack.decode(row[0]) for row in rows]
    bind_entries = [d for d in decoded if d.get("action") == "bind_soul"]
    assert len(bind_entries) == 2
    assert bind_entries[0]["actor"] == "portal-admin@test.com"
    assert bind_entries[0]["email"] == "u1@test.com"
    assert bind_entries[1]["actor"] == "internal"
    assert bind_entries[1]["email"] == "u2@test.com"


def test_bestie_display_label_is_friend() -> None:
    from onelife_server.world.social_ops_commands import (
        _BOND_TYPE_ZH,  # pyright: ignore[reportPrivateUsage]
    )
    from onelife_server.world.social_ops_dispatch import (
        _HELP_SECTIONS,  # pyright: ignore[reportPrivateUsage]
    )

    assert _BOND_TYPE_ZH["bestie"] == "朋友"
    assert "挚友" not in _BOND_TYPE_ZH.values()
    assert "朋友" in _HELP_SECTIONS["社交"]
    assert "挚友" not in _HELP_SECTIONS["社交"]

    entities = EntityTable()
    social = SocialManager()
    now_ms = 80_000
    p1 = entities.spawn_player(1, "p1", x=0, y=0, age=20.0, soul_id="SoulA")
    p1.character_name = "ALICE"
    p2 = entities.spawn_player(2, "p2", x=1, y=0, age=20.0, soul_id="SoulB")
    p2.character_name = "BOB"

    ps_inv: dict[int, list[bytes]] = {}
    social.handle_command(
        p1,
        SocialCommand(op="invite", bond_type="bestie", target="BOB"),
        entities,
        now_ms,
        ps_inv,
        [],
    )
    inv_texts = [m.text for m in _decode_session(ps_inv, 1) if isinstance(m, ChatEvent)]
    assert any("朋友" in t and "挚友" not in t for t in inv_texts)

    ps_acc: dict[int, list[bytes]] = {}
    evts: list[AppendEvent] = []
    social.handle_command(p2, SocialCommand(op="accept"), entities, now_ms + 100, ps_acc, evts)
    acc_texts = [
        m.text for sid in (1, 2) for m in _decode_session(ps_acc, sid) if isinstance(m, ChatEvent)
    ]
    assert len(acc_texts) == 2
    assert all("朋友" in t and "挚友" not in t for t in acc_texts)

    ps_rel: dict[int, list[bytes]] = {}
    social.handle_command(
        p1,
        SocialCommand(op="rel"),
        entities,
        now_ms + 200,
        ps_rel,
        [],
        echo_rel_chat=True,
    )
    rel_texts = [m.text for m in _decode_session(ps_rel, 1) if isinstance(m, ChatEvent)]
    assert any("朋友:BOB" in t and "挚友" not in t for t in rel_texts)

    ps_find: dict[int, list[bytes]] = {}
    social.handle_command(p1, SocialCommand(op="find"), entities, now_ms + 300, ps_find, [])
    find_texts = [m.text for m in _decode_session(ps_find, 1) if isinstance(m, ChatEvent)]
    assert any("朋友:BOB" in t and "挚友" not in t for t in find_texts)
