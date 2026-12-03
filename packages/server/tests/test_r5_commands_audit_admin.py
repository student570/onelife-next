"""R5 audit tests covering items 1-3 (healing IDs, multiword admin commands, admin heal)."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    AdminResponse,
    ChatEvent,
    RoleLevel,
    SayChat,
    TileDelta,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.admin_ops import handle_admin_command
from onelife_server.world.advanced_ops import (
    AdvancedWorldState,
    handle_advanced_chat,
    is_healing_item,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.entities import EntityTable
from onelife_server.world.social_ops import (
    SocialManager,
    dispatch_chat_social_admin,
)
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_r5_commands_audit_helpers import (
    bundle as _bundle,
)
from packages.server.tests.test_r5_commands_audit_helpers import (
    decode_session as _decode_session,
)
from packages.server.tests.test_r5_commands_audit_helpers import (
    find_by_name as _find_by_name,
)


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

    # 2. Click self-heal holding 1126 (Needle and Ball of Thread -> steps down to 192)
    healer.held_object_id = 1126
    healer.bleeding_until_ms = now_ms + 20_000
    healer.bleed_lethal_at_ms = now_ms + 20_000
    ps_self: dict[int, list[bytes]] = {}
    h_ok, d_ok = state.try_heal_tile_action(
        healer, "use", healer.x, healer.y, entities, bundle.objects, now_ms, ps_self
    )
    assert h_ok is True and d_ok is True
    assert healer.held_object_id == 192 and healer.bleed_lethal_at_ms == 0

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
    admin.held_object_id = 0  # Empty-handed admin /heal uses admin full-heal route

    target = entities.spawn_player(2, "player", x=5, y=5, age=20.0, role=RoleLevel.PLAYER)
    target.character_name = "BOB JONES"
    target.max_food = 20
    target.food = 3
    target.fever_until_ms = 50_000
    target.emote = "ill"

    # 1. Empty-handed admin /heal self restores full food/status via admin route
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
    admin.held_object_id = 1378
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
