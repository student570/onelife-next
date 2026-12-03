"""Wave-5 regression tests for 9 server world/property/medical/birth/naming/social fixes."""

from __future__ import annotations

from pathlib import Path

import msgspec
from onelife_schema import ChatEvent, SayChat, ServerObjectDef, ServerWorldBundle, TileAction
from onelife_server.auth.account_store import AccountStore
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker
from onelife_server.world.advanced_ops import MAX_CURSE_TOKENS, AdvancedWorldState
from onelife_server.world.advanced_ops_chat import handle_advanced_chat
from onelife_server.world.advanced_ops_hazards import (
    has_wall_between,
    heal_bleeding_impl,
    is_healing_item,
    try_heal_tile_action_impl,
)
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.property_ops_models import (
    DEFAULT_HEIRLESS_GRACE_MS,
    is_active_property_object,
)
from onelife_server.world.social_ops import SocialManager
from onelife_server.world.social_ops_dispatch import PLAYER_COMMAND_HELP, dispatch_chat_social_admin
from onelife_server.world.soul_ops import format_child_name_with_surname, handle_say_or_self_name
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.timing_wheel import DecayTimingWheel

from packages.server.tests.test_property_ownership_helpers import obj as _base_obj


def _obj(
    oid: int,
    name: str,
    *,
    raw_description: str = "",
    permanent: bool = False,
    blocks_walking: bool = False,
    deadly_distance: int = 0,
    is_person: bool = False,
    male: bool = False,
    race: int = 0,
    num_uses: int = 1,
    is_use_dummy: bool = False,
    use_dummy_parent: int = 0,
    use_dummy_index: int = -1,
    use_dummy_ids: tuple[int, ...] = (),
) -> ServerObjectDef:
    base = _base_obj(
        oid,
        name,
        raw_description=raw_description,
        permanent=permanent,
        blocks_walking=blocks_walking,
    )
    return msgspec.structs.replace(
        base,
        deadly_distance=deadly_distance,
        is_person=is_person,
        male=male,
        race=race,
        num_uses=num_uses,
        is_use_dummy=is_use_dummy,
        use_dummy_parent=use_dummy_parent,
        use_dummy_index=use_dummy_index,
        use_dummy_ids=use_dummy_ids,
    )


def _decode_chats(per_session: dict[int, list[bytes]], sid: int) -> list[ChatEvent]:
    out: list[ChatEvent] = []
    for raw in per_session.get(sid, []):
        try:
            out.append(msgspec.msgpack.decode(raw, type=ChatEvent))
        except msgspec.DecodeError:
            pass
    return out


def _find_by_name(_actor: PlayerEntity, query: str, entities: EntityTable) -> PlayerEntity | None:
    q = query.strip().upper()
    for ent in entities.all_entities():
        if ent.character_name.upper() == q or str(ent.entity_id) == q:
            return ent
    return None


def _make_minimal_bundle(extra_objs: dict[int, ServerObjectDef] | None = None) -> ServerWorldBundle:
    objs: dict[int, ServerObjectDef] = {
        19: _obj(19, "Eve", is_person=True, male=False, race=1),
        350: _obj(350, "Baby Boy", is_person=True, male=True, race=1),
        100: _obj(100, "Stone Wall", permanent=True, blocks_walking=True),
        418: _obj(418, "Wolf", permanent=True, deadly_distance=2),
        2959: _obj(2959, "Property Fence", permanent=True, blocks_walking=True),
        2992: _obj(2992, "Property Fence Twigs", raw_description="Property Fence Twigs# set down"),
        2993: _obj(2993, "Gathering Property Fence Twigs"),
        2994: _obj(2994, "Gathering Property Fence Twigs", raw_description="Gathering Twigs# B"),
        2957: _obj(2957, "Property Fence Twigs"),
    }
    if extra_objs:
        objs.update(extra_objs)
    return ServerWorldBundle(
        schema_version=1,
        data_version=437,
        source_commit="wave5-test",
        objects=objs,
        transitions=(),
        categories={},
        ground_heat={0: 0.5},
    )


# Fix 1: Pickable property fence twigs must NOT be active property fences
def test_fix1_property_twigs_and_non_permanent_excluded() -> None:
    twigs = {
        2992: _obj(2992, "Property Fence Twigs", raw_description="Property Fence Twigs# just set"),
        2993: _obj(2993, "Gathering Property Fence Twigs"),
        2994: _obj(2994, "Gathering Property Fence Twigs", raw_description="Gathering Twigs# B"),
        2957: _obj(2957, "Property Fence Twigs"),
    }
    for oid, odef in twigs.items():
        assert not is_active_property_object(oid, odef)
    assert not is_active_property_object(9100, _obj(9100, "Property Fence Twigs", permanent=True))
    assert not is_active_property_object(9101, _obj(9101, "Property Fence", permanent=False))
    assert is_active_property_object(9102, _obj(9102, "Property Fence", permanent=True))
    assert is_active_property_object(2959, _obj(2959, "Property Fence", permanent=True))


# Fix 2: Multi-use medical items step down via use_dummy_ids & return empty containers
def test_fix2_multi_use_medical_items_step_down_and_return_empty_container() -> None:
    objs: dict[int, ServerObjectDef] = {
        235: _obj(235, "Clay Bowl"),
        191: _obj(191, "Bone Needle"),
        192: _obj(192, "Needle and Thread", num_uses=1),
        1126: _obj(1126, "Needle and Ball of Thread", num_uses=3, use_dummy_ids=(5600, 5601)),
        5600: _obj(
            5600,
            "Needle and Ball of Thread",
            is_use_dummy=True,
            use_dummy_parent=1126,
            use_dummy_index=0,
        ),
        5601: _obj(
            5601,
            "Needle and Ball of Thread",
            is_use_dummy=True,
            use_dummy_parent=1126,
            use_dummy_index=1,
        ),
        1386: _obj(1386, "Bowl of Sterile Pads", num_uses=3, use_dummy_ids=(5860, 5861)),
        5860: _obj(
            5860,
            "Bowl of Sterile Pads",
            is_use_dummy=True,
            use_dummy_parent=1386,
            use_dummy_index=0,
        ),
        5861: _obj(
            5861,
            "Bowl of Sterile Pads",
            is_use_dummy=True,
            use_dummy_parent=1386,
            use_dummy_index=1,
        ),
        3617: _obj(3617, "Glass Bottle"),
        3605: _obj(3605, "Antivenom Blood Bottle", num_uses=2, use_dummy_ids=(7354,)),
        7354: _obj(
            7354,
            "Antivenom Blood Bottle",
            is_use_dummy=True,
            use_dummy_parent=3605,
            use_dummy_index=0,
        ),
        9500: _obj(9500, "Single Bandage", num_uses=1),
    }
    assert is_healing_item(objs[5601]) and is_healing_item(objs[5600])

    healer = PlayerEntity(
        entity_id=1, session_id=1, identifier="h", object_id=19, x=0, y=0, age=20.0
    )
    victim = PlayerEntity(
        entity_id=2, session_id=2, identifier="v", object_id=19, x=1, y=0, age=20.0
    )

    healer.held_object_id = 1386
    for expected_next in (5861, 5860, 235):
        victim.bleeding_until_ms = victim.bleed_lethal_at_ms = 50_000
        ok, _ = heal_bleeding_impl(healer, victim, objs, now_ms=1_000)
        assert ok is True and healer.held_object_id == expected_next

    healer.held_object_id = 1126
    for expected_next in (5601, 5600, 192, 191):
        victim.bleeding_until_ms = victim.bleed_lethal_at_ms = 50_000
        ok, _ = heal_bleeding_impl(healer, victim, objs, now_ms=2_000)
        assert ok is True and healer.held_object_id == expected_next

    healer.held_object_id = 3605
    for expected_next in (7354, 3617):
        victim.bleeding_until_ms = victim.bleed_lethal_at_ms = 50_000
        ok, _ = heal_bleeding_impl(healer, victim, objs, now_ms=3_000)
        assert ok is True and healer.held_object_id == expected_next

    healer.held_object_id = 9500
    victim.bleeding_until_ms = victim.bleed_lethal_at_ms = 50_000
    ok, _ = heal_bleeding_impl(healer, victim, objs, now_ms=4_000)
    assert ok is True and healer.held_object_id == 0


# Fix 3: Guest property owner disconnect timeout releases claims into grace
def test_fix3_guest_disconnect_timeout_triggers_property_grace(tmp_path: Path) -> None:
    bundle = _make_minimal_bundle()
    worker = PersistenceWorker(tmp_path / "guest_prop.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
            reconnect_grace_ms=5_000,
        )
        guest, _ = eng.spawn_player_session(1, "guest_a", soul_id=None, account_email="")
        fx, fy = guest.x + 1, guest.y
        eng.grid.set_tile(fx, fy, TileState(object_id=2959))
        rec = eng.property_manager.claim_tile(
            fx, fy, guest, now_ms=int(clk[0] * 1000), object_id=2959, world_objects=bundle.objects
        )
        assert rec.expires_ms == 0

        eng.handle_player_disconnect(1)
        clk[0] += 6.0
        eng.step_once()

        assert eng.entities.get_by_entity_id(guest.entity_id) is None
        updated = eng.property_manager.get_record(fx, fy)
        assert updated is not None
        assert updated.expires_ms == int(clk[0] * 1000) + DEFAULT_HEIRLESS_GRACE_MS
    finally:
        worker.shutdown_and_flush()


# Fix 4: Cross-life FORGIVE cannot farm curse tokens above MAX_CURSE_TOKENS
def test_fix4_cross_life_forgive_caps_curse_tokens() -> None:
    adv = AdvancedWorldState()
    life1 = PlayerEntity(
        entity_id=1,
        session_id=1,
        identifier="a",
        object_id=19,
        soul_id="soul_a",
        x=0,
        y=0,
        age=20.0,
    )
    target = PlayerEntity(
        entity_id=2,
        session_id=2,
        identifier="b",
        object_id=19,
        soul_id="soul_b",
        x=1,
        y=0,
        age=20.0,
    )
    ok_c, _ = adv.apply_curse(life1, target, delta=1)
    assert ok_c is True and life1.curse_tokens == 0 and target.curse_score == 1

    life2 = PlayerEntity(
        entity_id=3,
        session_id=3,
        identifier="a2",
        object_id=19,
        soul_id="soul_a",
        x=0,
        y=0,
        age=20.0,
    )
    assert life2.curse_tokens == 1
    ok_f, _ = adv.apply_curse(life2, target, delta=-1)
    assert ok_f is True and target.curse_score == 0
    assert life2.curse_tokens == MAX_CURSE_TOKENS == 1


# Fix 5: Natural language I AM / YOU ARE / CURSE / FORGIVE require uppercase
def test_fix5_natural_language_case_sensitivity_and_chat_passthrough() -> None:
    ents = EntityTable()
    alice = ents.spawn_player(1, "a", x=0, y=0, age=20.0, soul_id="soul_a")
    bob = ents.spawn_player(2, "b", x=1, y=0, age=20.0, soul_id="soul_b")
    bob.character_name = "BOB"
    child = ents.spawn_player(3, "c", x=1, y=1, age=1.0, mother_entity_id=alice.entity_id)

    ps1: dict[int, list[bytes]] = {}
    assert handle_say_or_self_name(alice, "I am hungry", ents, ps1) is False
    assert alice.character_name == ""
    assert any(not m.is_system and m.text == "I am hungry" for m in _decode_chats(ps1, 2))

    ps2: dict[int, list[bytes]] = {}
    assert handle_say_or_self_name(alice, "you are cute", ents, ps2) is False
    assert child.character_name == ""
    assert any(not m.is_system and m.text == "you are cute" for m in _decode_chats(ps2, 2))

    assert handle_say_or_self_name(alice, "I AM ALICE", ents, {}) is True
    assert alice.character_name == "ALICE"
    assert handle_say_or_self_name(alice, "YOU ARE BABY", ents, {}) is True
    assert child.character_name == "BABY"

    adv = AdvancedWorldState()
    grid = ChunkGrid()
    for phrase in ("curse bob", "forgive me mom", "FORGIVE ME MOM", "CURSE THIS RAIN"):
        assert handle_advanced_chat(adv, alice, phrase, ents, grid, _find_by_name) == (
            False,
            False,
            None,
        )

    h_miss, _, r_miss = handle_advanced_chat(adv, alice, "/Curse NOBODY", ents, grid, _find_by_name)
    assert h_miss is True and r_miss == "未找到目标玩家"
    h_hit, d_hit, _ = handle_advanced_chat(adv, alice, "/curse bob", ents, grid, _find_by_name)
    assert h_hit is True and d_hit is True and bob.curse_score == 1
    h_fgv, d_fgv, _ = handle_advanced_chat(adv, alice, "/FoRgIvE bob", ents, grid, _find_by_name)
    assert h_fgv is True and d_fgv is True and bob.curse_score == 0


# Fix 6: Solid wall blocks healing another player
def test_fix6_wall_blocks_healing_other_player(tmp_path: Path) -> None:
    objs = {
        100: _obj(100, "Stone Wall", permanent=True, blocks_walking=True),
        9500: _obj(9500, "Bandage", num_uses=1),
    }
    grid = ChunkGrid()
    grid.set_tile(1, 0, TileState(object_id=100))
    ents = EntityTable()
    healer = ents.spawn_player(1, "h", x=0, y=0, age=20.0)
    victim = ents.spawn_player(2, "v", x=2, y=0, age=20.0)
    healer.held_object_id = 9500
    victim.bleeding_until_ms = victim.bleed_lethal_at_ms = 50_000

    assert has_wall_between(grid, objs, 0, 0, 2, 0) is True
    ps: dict[int, list[bytes]] = {}
    handled, ok = try_heal_tile_action_impl(
        healer, "use", 2, 0, ents, objs, now_ms=1_000, per_session=ps, grid=grid
    )
    assert handled is True and ok is False
    assert healer.held_object_id == 9500 and victim.bleed_lethal_at_ms == 50_000
    assert any("隔墙" in m.text for m in _decode_chats(ps, 1))

    bundle = _make_minimal_bundle(objs)
    worker = PersistenceWorker(tmp_path / "wall_heal.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: 100.0,
        )
        p1, _ = eng.spawn_player_session(1, "healer")
        p2, _ = eng.spawn_player_session(2, "victim")
        p1.x, p1.y, p1.age, p1.held_object_id = 10, 10, 20.0, 9500
        p2.x, p2.y, p2.age = 12, 10, 20.0
        p2.bleeding_until_ms = p2.bleed_lethal_at_ms = 200_000
        eng.grid.set_tile(11, 10, TileState(object_id=100))
        eng.enqueue_command(1, TileAction(seq=1, x=12, y=10, action="use"))
        eng.step_once()
        assert p1.held_object_id == 9500 and p2.bleed_lethal_at_ms > 0

        eng.grid.set_tile(11, 10, TileState(object_id=0))
        eng.enqueue_command(1, TileAction(seq=2, x=12, y=10, action="use"))
        eng.step_once()
        assert p1.held_object_id == 0 and p2.bleed_lethal_at_ms == 0
    finally:
        worker.shutdown_and_flush()


# Fix 7: Birth near hazard does not teleport newborn through solid walls
def test_fix7_birth_near_hazard_respects_solid_walls(tmp_path: Path) -> None:
    bundle = _make_minimal_bundle()
    worker = PersistenceWorker(tmp_path / "birth_wall.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        mom, _ = eng.spawn_player_session(1, "mom")
        mom.age = 22.0
        mom.x, mom.y = 20, 20
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                oid = 0 if (dx == 0 and dy == 0) else 100
                eng.grid.set_tile(20 + dx, 20 + dy, TileState(object_id=oid))
        eng.grid.set_tile(22, 20, TileState(object_id=418))

        baby, _ = eng.spawn_player_session(2, "baby")
        assert baby.mother_entity_id == mom.entity_id
        assert (baby.x, baby.y) == (20, 20)
        assert baby.hazard_immune_until_ms > int(clk[0] * 1000)
    finally:
        worker.shutdown_and_flush()


# Fix 8: Leadership cycle, infant/offline leader, and offline exile checks
def test_fix8_leadership_cycle_infant_offline_and_exile_guards() -> None:
    adv = AdvancedWorldState()
    ents = EntityTable()
    a = ents.spawn_player(1, "a", x=0, y=0, age=20.0)
    b = ents.spawn_player(2, "b", x=1, y=0, age=20.0)
    c = ents.spawn_player(3, "c", x=2, y=0, age=20.0)
    baby = ents.spawn_player(4, "baby", x=1, y=1, age=1.5)
    offline = ents.spawn_player(5, "off", x=2, y=1, age=25.0)
    offline.disconnected_at_ms = 12_345

    ok_baby, msg_baby = adv.set_leader(a, baby, entities=ents)
    assert ok_baby is False and "婴儿" in msg_baby
    ok_off, msg_off = adv.set_leader(a, offline, entities=ents)
    assert ok_off is False and "断线" in msg_off

    assert adv.set_leader(a, b, entities=ents)[0] is True
    ok_c2, msg_c2 = adv.set_leader(b, a, entities=ents)
    assert ok_c2 is False and "循环" in msg_c2
    assert adv.set_leader(b, c, entities=ents)[0] is True
    ok_c3, msg_c3 = adv.set_leader(c, a, entities=ents)
    assert ok_c3 is False and "循环" in msg_c3

    assert adv.exile_target(b, a)[0] is True
    assert adv.is_exiled_near_leader(a, ents) is True
    b.disconnected_at_ms = 50_000
    assert adv.is_exiled_near_leader(a, ents) is False


# Fix 9: 32-char naming preserves inherited surname + /name slash alias
def test_fix9_surname_preserved_on_32_char_cap_and_slash_name(tmp_path: Path) -> None:
    full = format_child_name_with_surname("ALEXANDRIA BARTHOLOMEW CHRISTOPHER", "EVE MONTGOMERY")
    assert len(full) <= 32
    assert full.endswith(" MONTGOMERY") and full.startswith("ALEXANDRIA")

    assert "/name" in PLAYER_COMMAND_HELP
    bundle = _make_minimal_bundle()
    ents = EntityTable()
    grid = ChunkGrid()
    wheel = DecayTimingWheel()
    accounts = AccountStore(tmp_path / "acc.tsv")
    social = SocialManager()
    adv = AdvancedWorldState()

    young = ents.spawn_player(1, "y", x=0, y=0, age=10.0, is_eve=False)
    adult = ents.spawn_player(2, "a", x=1, y=0, age=20.0, is_eve=False)
    ps: dict[int, list[bytes]] = {}
    app: list[AppendEvent] = []

    dirty_y, _ = dispatch_chat_social_admin(
        [(1, SayChat(text="/name KID"))],
        entities=ents,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        account_store=accounts,
        social=social,
        now_ms=1_000,
        per_session=ps,
        append_events=app,
        advanced=adv,
        changed_tiles_by_chunk={},
    )
    assert dirty_y is False and young.character_name == ""
    assert any("未满18岁" in m.text for m in _decode_chats(ps, 1))

    ps2: dict[int, list[bytes]] = {}
    dirty_a, _ = dispatch_chat_social_admin(
        [(2, SayChat(text="/NAME nova"))],
        entities=ents,
        grid=grid,
        timing_wheel=wheel,
        world_bundle=bundle,
        world_seed=1,
        schedule_tile_fn=lambda _x, _y, _oid, _ts: 0,
        account_store=accounts,
        social=social,
        now_ms=1_000,
        per_session=ps2,
        append_events=app,
        advanced=adv,
        changed_tiles_by_chunk={},
    )
    assert dirty_a is True and adult.character_name == "NOVA"
    assert any("已自命名为: NOVA" in m.text for m in _decode_chats(ps2, 2))
