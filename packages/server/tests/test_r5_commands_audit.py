"""R5 audit tests covering all 5 server game-command & admin-audit fixes."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    AdminResponse,
    ChatEvent,
    RoleLevel,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
    TileDelta,
    decode_server_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.admin_handlers import (
    AdminRouteContext,
    _handle_bind_soul,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker
from onelife_server.world.admin_ops import handle_admin_command
from onelife_server.world.advanced_ops import (
    AdvancedWorldState,
    handle_advanced_chat,
    is_healing_item,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.social_ops import (
    PLAYER_COMMAND_HELP,
    RelationHistoryRecord,
    SocialManager,
    dispatch_chat_social_admin,
)
from onelife_server.world.soul_ops import handle_say_or_self_name
from onelife_server.world.timing_wheel import DecayTimingWheel


def _obj(oid: int, name: str) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=False,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=True,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=True,
        rideable=False,
        blocks_walking=False,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=0,
        speed_mult=1.0,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=0,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=False,
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=False,
        home_marker=False,
        floor=False,
        floor_hugging=False,
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=False,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _bundle(extra: dict[int, ServerObjectDef] | None = None) -> ServerWorldBundle:
    objs: dict[int, ServerObjectDef] = {
        192: _obj(192, "Needle and Thread"),
        1126: _obj(1126, "Needle and Ball of Thread"),
        1378: _obj(1378, "Sterile Wool Pad"),
        31: _obj(31, "Wild Gooseberry"),
    }
    if extra:
        objs.update(extra)
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="r5-audit",
        objects=objs,
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )


def _decode_session(per_session: dict[int, list[bytes]], sid: int) -> list[object]:
    return [decode_server_msg(raw) for raw in per_session.get(sid, ())]


def _find_by_name(actor: PlayerEntity, token: str, entities: EntityTable) -> PlayerEntity | None:
    low = token.strip().lower()
    if token.strip().isdigit():
        found = entities.get_by_entity_id(int(token.strip()))
        return found if found is not None and found.entity_id != actor.entity_id else None
    for ent in entities.all_entities():
        if ent.entity_id != actor.entity_id and ent.character_name.lower() == low:
            return ent
    return None


def test_item1_needle_healing_ids_and_dynamic_fever_notice() -> None:
    bundle = _bundle()
    assert is_healing_item(bundle.objects[192]) is True
    assert is_healing_item(bundle.objects[1126]) is True

    entities = EntityTable()
    grid = ChunkGrid()
    state = AdvancedWorldState()
    now_ms = 10_000

    healer = entities.spawn_player(1, "healer", x=0, y=0, age=20.0)
    healer.character_name = "DOC"
    patient = entities.spawn_player(2, "patient", x=1, y=0, age=20.0)
    patient.character_name = "ALICE"

    # 1. Self-heal bleeding via /bandage holding 192 (Needle and Thread)
    healer.held_object_id = 192
    healer.bleeding_until_ms = now_ms + 20_000
    healer.bleed_lethal_at_ms = now_ms + 20_000
    handled, dirty, reply = handle_advanced_chat(
        state,
        healer,
        "/bandage",
        entities,
        grid,
        _find_by_name,
        world_objects=bundle.objects,
        now_ms=now_ms,
    )
    assert handled is True and dirty is True
    assert reply is not None and "包扎止血" in reply
    assert healer.held_object_id == 0 and healer.bleed_lethal_at_ms == 0

    # 2. Click self-heal holding 1126 (Needle and Ball of Thread)
    healer.held_object_id = 1126
    healer.bleeding_until_ms = now_ms + 20_000
    healer.bleed_lethal_at_ms = now_ms + 20_000
    ps_self: dict[int, list[bytes]] = {}
    h_ok, d_ok = state.try_heal_tile_action(
        healer, "use", healer.x, healer.y, entities, bundle.objects, now_ms, ps_self
    )
    assert h_ok is True and d_ok is True
    assert healer.held_object_id == 0 and healer.bleed_lethal_at_ms == 0

    # 3. Pure yellow fever on another player via /bandage gives fever notice
    healer.held_object_id = 1378
    patient.fever_until_ms = now_ms + 30_000
    patient.bleeding_until_ms = 0
    patient.bleed_lethal_at_ms = 0
    ps_cmd: dict[int, list[bytes]] = {}
    handled2, dirty2, _ = handle_advanced_chat(
        state,
        healer,
        "/bandage ALICE",
        entities,
        grid,
        _find_by_name,
        world_objects=bundle.objects,
        now_ms=now_ms,
        per_session=ps_cmd,
    )
    assert handled2 is True and dirty2 is True
    p_msgs = [m for m in _decode_session(ps_cmd, 2) if isinstance(m, ChatEvent)]
    assert len(p_msgs) == 1
    assert "黄热病发烧" in p_msgs[0].text
    assert "包扎止血" not in p_msgs[0].text

    # 4. Treating pure yellow fever via tile click also gives fever notice
    healer.held_object_id = 192
    patient.fever_until_ms = now_ms + 30_000
    ps_click: dict[int, list[bytes]] = {}
    h3, d3 = state.try_heal_tile_action(
        healer, "use", patient.x, patient.y, entities, bundle.objects, now_ms, ps_click
    )
    assert h3 is True and d3 is True
    click_msgs = [m for m in _decode_session(ps_click, 2) if isinstance(m, ChatEvent)]
    assert len(click_msgs) == 1
    assert "黄热病发烧" in click_msgs[0].text
    assert "包扎止血" not in click_msgs[0].text

    # 5. Treating both bleeding and fever mentions both
    healer.held_object_id = 1126
    patient.bleeding_until_ms = now_ms + 20_000
    patient.bleed_lethal_at_ms = now_ms + 20_000
    patient.fever_until_ms = now_ms + 30_000
    ps_both: dict[int, list[bytes]] = {}
    h4, d4 = state.try_heal_tile_action(
        healer, "use", patient.x, patient.y, entities, bundle.objects, now_ms, ps_both
    )
    assert h4 is True and d4 is True
    both_msgs = [m for m in _decode_session(ps_both, 2) if isinstance(m, ChatEvent)]
    assert len(both_msgs) == 1
    assert "包扎止血" in both_msgs[0].text and "发烧" in both_msgs[0].text


def test_item2_admin_multiword_names_give_unban_kick_notice_and_empty(tmp_path: Path) -> None:
    store = AccountStore(tmp_path / "accounts.tsv")
    store.upsert_account("admin@test.com", "k1", role=RoleLevel.ADMIN, status="active")
    store.upsert_account(
        "alice@test.com", "k2", role=RoleLevel.PLAYER, status="active", soul_id="AliceSoul"
    )
    store.upsert_account("pending@test.com", "k3", role=RoleLevel.PLAYER, status="pending")

    bundle = _bundle()
    entities = EntityTable()
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    admin = entities.spawn_player(
        1, "admin", x=10, y=10, role=RoleLevel.ADMIN, account_email="admin@test.com"
    )
    alice = entities.spawn_player(
        2,
        "alice",
        x=0,
        y=0,
        role=RoleLevel.PLAYER,
        account_email="alice@test.com",
        soul_id="AliceSoul",
    )
    alice.character_name = "ALICE SMITH"

    def _run(raw: str) -> tuple[bool, tuple[int, ...], dict[int, list[bytes]], list[AppendEvent]]:
        ps: dict[int, list[bytes]] = {}
        evts: list[AppendEvent] = []
        changed: dict[ChunkCoord, list[TileDelta]] = {}
        dirty, kicked = handle_admin_command(
            admin,
            raw,
            entities=entities,
            grid=grid,
            timing_wheel=wheel,
            world_bundle=bundle,
            world_seed=1,
            schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
            account_store=store,
            now_ms=1000,
            per_session=ps,
            append_events=evts,
            changed_tiles_by_chunk=changed,
        )
        return dirty, kicked, ps, evts

    # 1. Empty admin command returns Empty admin command and writes no admin_audit
    dirty_e, kicked_e, ps_e, evts_e = _run("   ")
    assert dirty_e is False and kicked_e == ()
    assert evts_e == []
    resps_e = [m for m in _decode_session(ps_e, 1) if isinstance(m, AdminResponse)]
    assert len(resps_e) == 1 and resps_e[0].ok is False and resps_e[0].text == "Empty admin command"

    # 2. /give error messages use /give rather than hardcoded /spawn
    _, _, ps_g1, _ = _run("/give")
    g1 = [m for m in _decode_session(ps_g1, 1) if isinstance(m, AdminResponse)]
    assert g1 and g1[0].ok is False and "/give" in g1[0].text and "/spawn" not in g1[0].text

    _, _, ps_g2, _ = _run("/give notanint")
    g2 = [m for m in _decode_session(ps_g2, 1) if isinstance(m, AdminResponse)]
    assert g2 and g2[0].ok is False and "/give" in g2[0].text and "/spawn" not in g2[0].text

    # 3. /summon matches multi-word character name
    dirty_s, _, ps_s, _ = _run("/summon ALICE SMITH")
    assert dirty_s is True
    assert (alice.x, alice.y) == (admin.x, admin.y)
    s_resps = [m for m in _decode_session(ps_s, 1) if isinstance(m, AdminResponse)]
    assert s_resps and s_resps[0].ok is True

    # 4. /kick matches multi-word name and pushes SYSTEM ChatEvent to target before kick
    dirty_k, kicked_k, ps_k, _ = _run("/kick ALICE SMITH")
    assert dirty_k is True and kicked_k == (2,)
    k_target_msgs = [m for m in _decode_session(ps_k, 2) if isinstance(m, ChatEvent)]
    assert len(k_target_msgs) == 1 and k_target_msgs[0].is_system is True

    # 5. /unban rejects non-banned accounts (active / pending)
    _, _, ps_ub_active, _ = _run("/unban alice@test.com")
    ub_act = [m for m in _decode_session(ps_ub_active, 1) if isinstance(m, AdminResponse)]
    assert ub_act and ub_act[0].ok is False and "not banned" in ub_act[0].text.lower()

    _, _, ps_ub_pend, _ = _run("/unban pending@test.com")
    ub_pend = [m for m in _decode_session(ps_ub_pend, 1) if isinstance(m, AdminResponse)]
    assert ub_pend and ub_pend[0].ok is False
    pend_rec = store.get_by_identifier("pending@test.com")
    assert pend_rec is not None and pend_rec.status == "pending"

    # 6. /ban matches multi-word name and pushes SYSTEM ChatEvent to target before kick
    dirty_b, kicked_b, ps_b, _ = _run("/ban ALICE SMITH")
    assert dirty_b is True and kicked_b == (2,)
    b_target_msgs = [m for m in _decode_session(ps_b, 2) if isinstance(m, ChatEvent)]
    assert len(b_target_msgs) == 1 and b_target_msgs[0].is_system is True
    alice_rec = store.get_by_identifier("alice@test.com")
    assert alice_rec is not None and alice_rec.status == "banned"

    # 7. /unban succeeds for banned account
    _, _, ps_ub_ok, _ = _run("/unban alice@test.com")
    ub_ok = [m for m in _decode_session(ps_ub_ok, 1) if isinstance(m, AdminResponse)]
    assert ub_ok and ub_ok[0].ok is True
    alice_rec2 = store.get_by_identifier("alice@test.com")
    assert alice_rec2 is not None and alice_rec2.status == "active"


def test_item3_admin_heal_single_route_and_optional_target(tmp_path: Path) -> None:
    store = AccountStore(tmp_path / "accounts.tsv")
    bundle = _bundle()
    entities = EntityTable()
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    social = SocialManager()
    advanced = AdvancedWorldState()

    admin = entities.spawn_player(1, "admin", x=0, y=0, age=25.0, role=RoleLevel.ADMIN)
    admin.character_name = "GM"
    admin.max_food = 20
    admin.food = 5
    admin.bleeding_until_ms = 50_000
    admin.bleed_lethal_at_ms = 50_000
    admin.held_object_id = 1378  # Even while holding a sterile wool pad, /heal uses admin route

    target = entities.spawn_player(2, "player", x=5, y=5, age=20.0, role=RoleLevel.PLAYER)
    target.character_name = "BOB JONES"
    target.max_food = 20
    target.food = 3
    target.fever_until_ms = 50_000
    target.emote = "ill"

    # 1. Admin /heal self does not consume held bandage and restores full food/status
    ps1: dict[int, list[bytes]] = {}
    evts1: list[AppendEvent] = []
    dirty1, _ = dispatch_chat_social_admin(
        [(1, SayChat(text="/heal"))],
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        account_store=store,
        social=social,
        now_ms=10_000,
        per_session=ps1,
        append_events=evts1,
        changed_tiles_by_chunk={},
        advanced=advanced,
    )
    assert dirty1 is True
    assert admin.food == admin.max_food
    assert admin.bleed_lethal_at_ms == 0
    assert admin.held_object_id == 1378  # Bandage preserved!
    r1 = [m for m in _decode_session(ps1, 1) if isinstance(m, AdminResponse)]
    assert r1 and r1[0].ok is True

    # 2. Admin /heal <multi-word target> heals target
    ps2: dict[int, list[bytes]] = {}
    dirty2, _ = dispatch_chat_social_admin(
        [(1, SayChat(text="/heal BOB JONES"))],
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        account_store=store,
        social=social,
        now_ms=10_000,
        per_session=ps2,
        append_events=[],
        changed_tiles_by_chunk={},
        advanced=advanced,
    )
    assert dirty2 is True
    assert target.food == target.max_food and target.fever_until_ms == 0 and target.emote == ""
    r2 = [m for m in _decode_session(ps2, 1) if isinstance(m, AdminResponse)]
    assert r2 and r2[0].ok is True and "BOB JONES" in r2[0].text

    # 3. Admin /heal <missing> returns Target not found
    ps3: dict[int, list[bytes]] = {}
    dirty3, _ = dispatch_chat_social_admin(
        [(1, SayChat(text="/heal NOBODY HERE"))],
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        account_store=store,
        social=social,
        now_ms=10_000,
        per_session=ps3,
        append_events=[],
        changed_tiles_by_chunk={},
        advanced=advanced,
    )
    assert dirty3 is False
    r3 = [m for m in _decode_session(ps3, 1) if isinstance(m, AdminResponse)]
    assert r3 and r3[0].ok is False and r3[0].text == "Target not found"

    # 4. Admin /bandage still uses bandage healing path
    admin.bleeding_until_ms = 50_000
    admin.bleed_lethal_at_ms = 50_000
    ps4: dict[int, list[bytes]] = {}
    dirty4, _ = dispatch_chat_social_admin(
        [(1, SayChat(text="/bandage"))],
        entities=entities,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        account_store=store,
        social=social,
        now_ms=10_000,
        per_session=ps4,
        append_events=[],
        changed_tiles_by_chunk={},
        advanced=advanced,
    )
    assert dirty4 is True and admin.held_object_id == 0 and admin.bleed_lethal_at_ms == 0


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
            {"identifier": "u1@test.com", "soulId": "SoulOne", "actor": "portal-admin@test.com"},
            ctx,
        )
        assert st1 == 200 and body1["ok"] is True

        st2, body2 = _handle_bind_soul(
            {"identifier": "u2@test.com", "soulId": "SoulTwo"},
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
