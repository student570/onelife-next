"""Tests for privacy guards, property exile/read, underage order block, and prop info privacy."""

from __future__ import annotations

from pathlib import Path

import msgspec
from onelife_schema import (
    ChatEvent,
)
from onelife_server.world.chunk_grid import TileState
from onelife_server.world.property_ops import PropertyManager, PropertyRecord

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
    make_obj as _obj,
)
from packages.server.tests.test_commands_and_emotes_fix_helpers import (
    spawn_player as _spawn,
)


def test_privacy_no_identifier_leak_in_curse_forgive_kin(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, social, advanced = _make_env(tmp_path)
    p1 = _spawn(entities, 1, "alice_secret@example.com", name="", x=0, y=0, soul_id="soul_a")
    p2 = _spawn(entities, 2, "bob_secret@example.com", name="", x=1, y=0, soul_id="soul_b")
    p2.mother_entity_id = p1.entity_id

    # /curse unnamed target uses #entity_id and never leaks identifier in reply or broadcast
    dirty_c, out_c = _dispatch(
        1,
        f"/curse {p2.entity_id}",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert dirty_c is True
    for sid in (1, 2):
        for msg in out_c.get(sid, []):
            if isinstance(msg, ChatEvent):
                assert "alice_secret@example.com" not in msg.speaker_name
                assert "alice_secret@example.com" not in msg.text
                assert "bob_secret@example.com" not in msg.speaker_name
                assert "bob_secret@example.com" not in msg.text
    assert any(f"#{p2.entity_id}" in t for t in _chat_texts(out_c, 1))
    curse_evts = [m for m in out_c.get(2, []) if isinstance(m, ChatEvent) and m.is_curse]
    assert curse_evts and curse_evts[0].speaker_name == f"#{p1.entity_id}"

    # /forgive unnamed target uses #entity_id
    dirty_f, out_f = _dispatch(
        1,
        f"/forgive {p2.entity_id}",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert dirty_f is True
    assert any(f"#{p2.entity_id}" in t for t in _chat_texts(out_f, 1))
    assert not any("bob_secret@example.com" in t for t in _chat_texts(out_f, 1))

    # /kin unnamed relative uses #entity_id
    _, out_kin = _dispatch(
        1,
        "/kin",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    kin_texts = _chat_texts(out_kin, 1)
    assert any(f"#{p2.entity_id}" in t for t in kin_texts)
    assert not any("bob_secret@example.com" in t for t in kin_texts)


def test_write_property_exile_and_read_coords(tmp_path: Path) -> None:
    entities, grid, wheel, base_bundle, accounts, social, advanced = _make_env(tmp_path)
    sign_obj = msgspec.structs.replace(_obj(88, "Sign"), writable=True)
    fence_obj = msgspec.structs.replace(_obj(2959, "Property Fence"), blocks_walking=True)
    bundle = msgspec.structs.replace(
        base_bundle,
        objects={**base_bundle.objects, 88: sign_obj, 2959: fence_obj},
    )
    prop_mgr = PropertyManager()

    owner = _spawn(entities, 1, "owner", name="OWNER", x=0, y=0, soul_id="soul_owner")
    outsider = _spawn(entities, 2, "outsider", name="OUTSIDER", x=0, y=0, soul_id="soul_out")

    # Build a 3x3 enclosed property fence ring around (0, 0) owned by OWNER
    for fy in range(-1, 2):
        for fx in range(-1, 2):
            if fx == 0 and fy == 0:
                continue
            grid.set_tile(fx, fy, TileState(object_id=2959))
            prop_mgr.claim_tile(
                fx, fy, owner, object_id=2959, world_objects=bundle.objects, now_ms=1_000
            )
    grid.set_tile(0, 0, TileState(object_id=88))

    # Outsider cannot /write inside OWNER's enclosed property
    _, out_denied = _dispatch(
        2,
        "/write VANDAL",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
        now_ms=2_000,
        property_manager=prop_mgr,
    )
    assert any("领地" in t for t in _chat_texts(out_denied, 2))
    assert advanced.read_metadata(grid, 0, 0) == ""

    # Owner can /write inside their own property
    _, out_ok = _dispatch(
        1,
        "/write OWNER SIGN",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
        now_ms=2_000,
        property_manager=prop_mgr,
    )
    assert any("已写入铭文" in t for t in _chat_texts(out_ok, 1))
    assert advanced.read_metadata(grid, 0, 0) == "OWNER SIGN"

    # Exile check: exiled follower within 8 tiles of leader cannot /write
    sign_x, sign_y = 20, 20
    grid.set_tile(sign_x, sign_y, TileState(object_id=88))
    owner.x, owner.y = 20, 20
    outsider.x, outsider.y = 20, 20
    outsider.leader_entity_id = owner.entity_id
    advanced.exile_target(owner, outsider)
    _, out_exiled = _dispatch(
        2,
        "/write EXILE GRAFFITI",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
        now_ms=3_000,
        property_manager=prop_mgr,
    )
    assert any("流放" in t for t in _chat_texts(out_exiled, 2))
    assert advanced.read_metadata(grid, sign_x, sign_y) == ""

    # /read <x> <y> selects exact adjacent tile and rejects distance > 1
    grid.set_tile(10, 10, TileState(object_id=88))
    grid.set_tile(11, 10, TileState(object_id=88))
    advanced.write_metadata(grid, 10, 10, "CENTER TEXT", world_objects=bundle.objects)
    advanced.write_metadata(grid, 11, 10, "EAST TEXT", world_objects=bundle.objects)
    owner.x, owner.y = 10, 10

    _, out_read_east = _dispatch(
        1,
        "/read 11 10",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert any("EAST TEXT" in t for t in _chat_texts(out_read_east, 1))

    _, out_read_far = _dispatch(
        1,
        "/read 12 10",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert any("距离过远" in t for t in _chat_texts(out_read_far, 1))


def test_underage_order_blocked(tmp_path: Path) -> None:
    entities, grid, wheel, bundle, accounts, social, advanced = _make_env(tmp_path)
    _spawn(entities, 1, "baby", name="BABY", x=0, y=0, age=2.0)
    _spawn(entities, 2, "mom", name="MOM", x=1, y=0, age=25.0)

    _, out = _dispatch(
        1,
        "/order 集合",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
    )
    assert any("未满 3 岁" in t for t in _chat_texts(out, 1))
    assert _chat_texts(out, 2) == []


def test_prop_info_privacy_no_email_or_underage_soul_leak(tmp_path: Path) -> None:
    entities, grid, wheel, base_bundle, accounts, social, advanced = _make_env(tmp_path)
    fence_obj = msgspec.structs.replace(_obj(2959, "Property Fence"), blocks_walking=True)
    bundle = msgspec.structs.replace(
        base_bundle,
        objects={**base_bundle.objects, 2959: fence_obj},
    )
    prop_mgr = PropertyManager()

    # Owner with email & underage soul_id (<18)
    owner = entities.spawn_player(
        1,
        "owner_ident",
        x=0,
        y=0,
        age=12.0,
        character_name="ALICE",
        soul_id="minor_owner_soul",
        account_email="owner_secret@example.com",
    )
    bob = entities.spawn_player(
        2,
        "bob_ident",
        x=0,
        y=1,
        age=10.0,
        character_name="BOB",
        soul_id="minor_bob_soul",
        account_email="bob_secret@example.com",
    )
    unnamed = entities.spawn_player(
        3,
        "unnamed_ident",
        x=1,
        y=1,
        age=15.0,
        character_name="",
        soul_id="minor_unnamed_soul",
        account_email="unnamed_secret@example.com",
    )
    viewer = entities.spawn_player(
        4,
        "viewer_ident",
        x=0,
        y=0,
        age=20.0,
        character_name="VIEWER",
        soul_id="viewer_soul",
        account_email="viewer@example.com",
    )
    assert viewer.entity_id > 0

    grid.set_tile(1, 0, TileState(object_id=2959))
    rec = prop_mgr.claim_tile(
        1, 0, owner, object_id=2959, world_objects=bundle.objects, now_ms=1_000
    )
    prop_mgr.trust_player(owner, bob, now_ms=1_000)
    prop_mgr.trust_player(owner, unnamed, now_ms=1_000)
    # Add two offline trusted entries (one with both account+eid, one with email only)
    rec.trusted_account_ids.add("offline1@example.com")
    rec.trusted_entity_ids.add(9991)
    rec.trusted_account_ids.add("offline_minor_soul")

    # 1. Online owner + mixed online/offline trusted members
    _, out_online = _dispatch(
        4,
        "/prop info",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
        now_ms=2_000,
        property_manager=prop_mgr,
    )
    texts_online = _chat_texts(out_online, 4)
    assert len(texts_online) == 1
    msg = texts_online[0]
    assert "领地归属: ALICE" in msg
    assert "BOB" in msg
    assert f"#{unnamed.entity_id}" in msg
    assert "离线成员 2 人" in msg
    for leaked in (
        "@",
        "owner_secret@example.com",
        "minor_owner_soul",
        "bob_secret@example.com",
        "minor_bob_soul",
        "unnamed_secret@example.com",
        "minor_unnamed_soul",
        "offline1@example.com",
        "offline_minor_soul",
    ):
        assert leaked not in msg, f"/prop info leaked sensitive string: {leaked}"

    # 2. Offline owner with email-like owner_name -> sanitized to 匿名领主
    entities.remove_entity(owner.entity_id)
    rec.owner_account_id = "owner_secret@example.com"
    rec.owner_name = "owner_secret@example.com"
    _, out_off_email = _dispatch(
        4,
        "/prop info",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
        now_ms=2_000,
        property_manager=prop_mgr,
    )
    msg_email = _chat_texts(out_off_email, 4)[0]
    assert "领地归属: 匿名领主" in msg_email
    assert "@" not in msg_email

    # 3. Offline owner with owner_name matching owner_account_id (e.g. soul_id) -> 匿名领主
    rec.owner_account_id = "minor_owner_soul"
    rec.owner_name = "minor_owner_soul"
    _, out_off_soul = _dispatch(
        4,
        "/prop info",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
        now_ms=2_000,
        property_manager=prop_mgr,
    )
    msg_soul = _chat_texts(out_off_soul, 4)[0]
    assert "领地归属: 匿名领主" in msg_soul
    assert "minor_owner_soul" not in msg_soul

    # 4. Offline owner with safe public owner_name (not email, not account_id) -> preserved
    rec2 = PropertyRecord(
        x=1,
        y=0,
        owner_account_id="safe_owner@example.com",
        owner_entity_id=8888,
        owner_lineage_id=8888,
        owner_name="OLDKING",
    )
    prop_mgr.load_persisted([rec2.to_row()])
    _, out_safe = _dispatch(
        4,
        "/prop info",
        entities=entities,
        grid=grid,
        wheel=wheel,
        bundle=bundle,
        accounts=accounts,
        social=social,
        advanced=advanced,
        now_ms=2_000,
        property_manager=prop_mgr,
    )
    msg_safe = _chat_texts(out_safe, 4)[0]
    assert "领地归属: OLDKING" in msg_safe
    assert "safe_owner@example.com" not in msg_safe
