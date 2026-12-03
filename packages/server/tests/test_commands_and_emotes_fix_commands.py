"""Tests for emote aliases and core slash commands."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    ChatEvent,
)
from onelife_server.world.advanced_ops import (
    EMOTE_ALIASES,
    EMOTE_DURATION_MS,
)
from onelife_server.world.social_ops import (
    PLAYER_COMMAND_HELP,
)

from packages.server.tests.test_commands_and_emotes_fix_helpers import (
    chat_texts as _chat_texts,
)
from packages.server.tests.test_commands_and_emotes_fix_helpers import (
    dispatch_cmd as _dispatch,
)
from packages.server.tests.test_commands_and_emotes_fix_helpers import (
    make_env as _make_env,
)
from packages.server.tests.test_commands_and_emotes_fix_helpers import (
    spawn_player as _spawn,
)


def test_happy_and_emote_alias_normalization(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, social, advanced = _make_env(tmp_path)
    p1 = _spawn(entities, 1, "p1", name="ALICE")

    dirty, out = _dispatch(
        1,
        "/happy",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
        now_ms=5_000,
    )
    assert dirty is True
    assert p1.emote == "happy"
    assert p1.emote_until_ms == 5_000 + EMOTE_DURATION_MS
    assert p1.to_delta(now_ms=5_100).emote == "happy"
    assert p1.to_delta(now_ms=5_000 + EMOTE_DURATION_MS).emote == ""
    assert _chat_texts(out, 1) == []

    # Every alias in EMOTE_ALIASES normalizes to its canonical emote
    for idx, (alias, canonical) in enumerate(EMOTE_ALIASES.items()):
        now = 20_000 + idx * 100
        dirty_a, out_a = _dispatch(
            1,
            f"/{alias}",
            entities=entities,
            grid=grid,
            wheel=wheel,
            bundle=bundle,
            accounts=accounts,
            social=social,
            advanced=advanced,
            now_ms=now,
        )
        assert dirty_a is True, f"alias /{alias} must mark entity dirty"
        assert p1.emote == canonical, f"/{alias} should normalize to {canonical}"
        assert p1.emote_until_ms == now + EMOTE_DURATION_MS
        assert p1.to_delta(now_ms=now + 50).emote == canonical
        assert _chat_texts(out_a, 1) == []


def test_slash_curse_and_forgive_commands(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, social, advanced = _make_env(tmp_path)
    p1 = _spawn(entities, 1, "p1", name="ALICE", x=0, y=0, soul_id="soul_a")
    p2 = _spawn(entities, 2, "p2", name="BOB", x=3, y=2, soul_id="soul_b")

    # Bare /curse returns usage instead of unknown command
    dirty_u, out_u = _dispatch(
        1,
        "/curse",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert dirty_u is False
    texts_u = _chat_texts(out_u, 1)
    assert any("用法" in t for t in texts_u)
    assert not any("未知命令" in t for t in texts_u)

    # /curse BOB applies curse and broadcasts ChatEvent(is_curse=True)
    dirty_c, out_c = _dispatch(
        1,
        "/curse BOB",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert dirty_c is True
    assert p2.curse_score == 1
    assert p1.curse_tokens == 1
    assert any(
        isinstance(m, ChatEvent) and m.is_curse and "/curse BOB" in m.text for m in out_c.get(2, [])
    )

    # Bare /forgive returns usage instead of unknown command
    dirty_fu, out_fu = _dispatch(
        1,
        "/forgive",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert dirty_fu is False
    assert any("用法" in t for t in _chat_texts(out_fu, 1))

    # /forgive BOB revokes curse and refunds token (capped at MAX_CURSE_TOKENS=1)
    dirty_f, out_f = _dispatch(
        1,
        "/forgive BOB",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert dirty_f is True
    assert p2.curse_score == 0
    assert p1.curse_tokens == 1
    assert any("已宽恕" in t for t in _chat_texts(out_f, 1))


def test_leader_and_unfollow_direct_server_support(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, social, advanced = _make_env(tmp_path)
    p1 = _spawn(entities, 1, "p1", name="ALICE")
    p2 = _spawn(entities, 2, "p2", name="BOB")
    baby = _spawn(entities, 3, "p3", name="BABY", age=1.5)

    # Underage /leader is rejected
    dirty_b, out_b = _dispatch(
        3,
        "/leader ALICE",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert dirty_b is False
    assert baby.leader_entity_id == 0
    assert any("未满 3 岁" in t for t in _chat_texts(out_b, 3))

    # /leader ALICE sets leader_entity_id
    dirty_l, out_l = _dispatch(
        2,
        "/leader ALICE",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert dirty_l is True
    assert p2.leader_entity_id == p1.entity_id
    assert p2.to_delta().leader_entity_id == p1.entity_id
    assert any("领袖" in t for t in _chat_texts(out_l, 2))

    # /unfollow clears leader_entity_id
    dirty_u, out_u = _dispatch(
        2,
        "/unfollow",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert dirty_u is True
    assert p2.leader_entity_id == 0
    assert p2.to_delta().leader_entity_id == 0
    assert any("已取消跟随领袖" in t for t in _chat_texts(out_u, 2))


def test_home_command_with_and_without_marker(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, social, advanced = _make_env(tmp_path)
    p1 = _spawn(entities, 1, "p1", name="ALICE", x=10, y=5)

    # Without home marker
    p1.has_home = False
    _, out_no = _dispatch(
        1,
        "/home",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    texts_no = _chat_texts(out_no, 1)
    assert any("尚未设置家园标记" in t and "家园标记" in t for t in texts_no)

    # With home marker to the northeast (dx=+6, dy=+4 -> 东北, dist=6)
    p1.has_home = True
    p1.home_x = 16
    p1.home_y = 9
    _, out_ne = _dispatch(
        1,
        "/home",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    texts_ne = _chat_texts(out_ne, 1)
    assert any("(16, 9)" in t and "6 格" in t and "东北" in t for t in texts_ne)

    # At home location
    p1.x = 16
    p1.y = 9
    _, out_here = _dispatch(
        1,
        "/home",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert any("距离 0 格" in t for t in _chat_texts(out_here, 1))


def test_order_command_broadcast_and_validation(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, social, advanced = _make_env(tmp_path)
    leader = _spawn(entities, 1, "p1", name="ALICE", x=0, y=0)
    near_peer = _spawn(entities, 2, "p2", name="BOB", x=10, y=-5)
    far_follower = _spawn(entities, 3, "p3", name="CAROL", x=40, y=40)
    far_follower.leader_entity_id = leader.entity_id
    far_stranger = _spawn(entities, 4, "p4", name="DAVE", x=50, y=50)

    # Empty /order -> usage error
    _, out_empty = _dispatch(
        1,
        "/order   ",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert any("用法: /order" in t for t in _chat_texts(out_empty, 1))

    # Valid /order -> broadcasts [号令] ChatEvent to self, nearby player, and follower; not stranger
    _, out_ok = _dispatch(
        1,
        "/order 全员集合烤派",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert any("[号令] 全员集合烤派" in t for t in _chat_texts(out_ok, 1))
    assert any("已发布号令" in t and "2 人" in t for t in _chat_texts(out_ok, 1))
    assert any("[号令] 全员集合烤派" in t for t in _chat_texts(out_ok, 2))
    assert any("[号令] 全员集合烤派" in t for t in _chat_texts(out_ok, 3))
    assert _chat_texts(out_ok, 4) == []
    assert near_peer.entity_id > 0 and far_stranger.entity_id > 0


def test_help_lists_new_commands() -> None:
    for token in ("/angry", "/curse", "/forgive", "/home", "/order", "/leader", "/unfollow"):
        assert token in PLAYER_COMMAND_HELP, f"PLAYER_COMMAND_HELP missing {token}"
