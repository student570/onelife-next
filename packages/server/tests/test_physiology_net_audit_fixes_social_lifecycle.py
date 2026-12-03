"""Unit tests for server audit fixes items 10-13e (curse, monument, lineage, nursing)."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    ChatEvent,
    DeathSummary,
    SayChat,
    decode_server_msg,
)
from onelife_server.world.advanced_ops import (
    CURSE_MAX_DISTANCE,
    AdvancedWorldState,
    handle_advanced_chat,
)
from onelife_server.world.chunk_grid import ChunkGrid
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.soul_ops import handle_say_or_self_name

from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    bundle as _bundle,
)
from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    make_engine as _make_engine,
)
from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    rule as _rule,
)


def test_item10_curse_guest_blocked_distance_and_forgive_loop() -> None:
    b = _bundle()
    adv = AdvancedWorldState()
    grid = ChunkGrid()
    table = EntityTable()

    guest = table.spawn_player(1, "guest_1", x=0, y=0, age=20.0, soul_id=None)
    alice = table.spawn_player(
        2, "a1", x=1, y=0, age=20.0, soul_id="soul_alice", character_name="Alice"
    )
    bob = table.spawn_player(3, "a2", x=2, y=0, age=20.0, soul_id="soul_bob", character_name="Bob")

    def _find(_actor: PlayerEntity, tok: str, ents: EntityTable) -> PlayerEntity | None:
        for e in ents.all_entities():
            if e.character_name.lower() == tok.lower():
                return e
        return None

    # 1. Guest without soul_id cannot curse
    handled, _, msg = handle_advanced_chat(
        adv, guest, "CURSE Bob", table, grid, _find, world_objects=b.objects
    )
    assert handled is True
    assert msg is not None
    assert adv.curse_scores_by_soul.get("soul_bob", 0) == 0

    # 2. Target beyond CURSE_MAX_DISTANCE rejected
    bob.x = alice.x + CURSE_MAX_DISTANCE + 5
    handled, _, msg = handle_advanced_chat(
        adv, alice, "CURSE Bob", table, grid, _find, world_objects=b.objects
    )
    assert handled is True
    assert msg is not None and ("16" in msg or "距离" in msg or "far" in msg.lower())
    assert adv.curse_scores_by_soul.get("soul_bob", 0) == 0

    # 3. Within range: curse -> duplicate rejected -> forgive closes loop
    bob.x = alice.x + 2
    handled, _, _ = handle_advanced_chat(
        adv, alice, "CURSE Bob", table, grid, _find, world_objects=b.objects
    )
    assert handled is True
    assert adv.curse_scores_by_soul.get("soul_bob", 0) == 1

    handled, _, dup_msg = handle_advanced_chat(
        adv, alice, "CURSE Bob", table, grid, _find, world_objects=b.objects
    )
    assert handled is True
    assert dup_msg is not None and ("已经" in dup_msg or "already" in dup_msg.lower())
    assert adv.curse_scores_by_soul.get("soul_bob", 0) == 1

    handled, _, _ = handle_advanced_chat(
        adv, alice, "FORGIVE Bob", table, grid, _find, world_objects=b.objects
    )
    assert handled is True
    assert adv.curse_scores_by_soul.get("soul_bob", 0) == 0


def test_item11_auto_decay_monument_call_and_apocalypse_ritual(tmp_path: Path) -> None:
    monument_rule = _rule(-1, 700, 0, 701, auto_decay_seconds=1)
    apoc_rule = _rule(-1, 701, 0, 702, auto_decay_seconds=1)
    eng, worker, clk = _make_engine(tmp_path, transitions=[monument_rule, apoc_rule])
    try:
        p1, _ = eng.spawn_player_session(1, "a1")
        now_ms = int(clk.t * 1000)

        eng.schedule_tile_with_decay(p1.x + 1, p1.y, 700, now_ms=now_ms)
        clk.advance(1.5)
        b1 = eng.step_once()
        msgs_1 = [decode_server_msg(raw) for raw in b1.per_session_packets.get(1, ())]
        chat_1 = [m.text for m in msgs_1 if isinstance(m, ChatEvent)]
        assert any(
            ("monument" in t.lower() or "bell" in t.lower() or "纪念碑" in t) for t in chat_1
        )

        clk.advance(1.5)
        b2 = eng.step_once()
        msgs_2 = [decode_server_msg(raw) for raw in b2.per_session_packets.get(1, ())]
        chat_2 = [m.text for m in msgs_2 if isinstance(m, ChatEvent)]
        deaths = [m for m in msgs_2 if isinstance(m, DeathSummary)]
        assert any(("apocalypse" in t.lower() or "末日" in t) for t in chat_2)
        assert len(deaths) == 1
        assert deaths[0].death_reason == "apocalypse"
        assert eng.entities.get_by_session(1) is None
    finally:
        worker.shutdown_and_flush()


def test_item12_carried_baby_inherits_carrier_clothing_insulation(tmp_path: Path) -> None:
    def _run_case(carrier_wearing_coat: bool, sub: str) -> float:
        eng, worker, clk = _make_engine(tmp_path, db_name=f"{sub}.db")
        try:
            mother, _ = eng.spawn_player_session(1, "mom")
            mother.age = 25.0
            mother.food = 18
            if carrier_wearing_coat:
                mother.clothing_slots["t"] = 200  # Warm Coat r_value=0.65

            baby, _ = eng.spawn_player_session(2, "baby")
            baby.age = 1.0
            baby.food = 4
            baby.x = mother.x
            baby.y = mother.y
            baby.carried_by_entity_id = mother.entity_id
            mother.held_player_id = baby.entity_id

            # Force cold ground biome (3 -> ground_heat 0.1) in chunk biome grid
            cx, cy = mother.x // 32, mother.y // 32
            eng.grid.set_chunk_biome_grid((cx, cy), bytes([3] * (32 * 32)))
            baby.temperature = 0.5

            clk.advance(10.0)
            eng.step_once()
            return baby.temperature
        finally:
            worker.shutdown_and_flush()

    temp_clothed = _run_case(True, "clothed")
    temp_naked = _run_case(False, "naked")
    assert temp_clothed > temp_naked


def test_item13a_eve_age_14_can_self_name_with_i_am() -> None:
    table = EntityTable()
    eve = table.spawn_player(1, "a1", x=0, y=0, age=14.0, is_eve=True)
    per_session: dict[int, list[bytes]] = {}

    handle_say_or_self_name(eve, "I AM LYRA", table, per_session)
    assert "LYRA" in eve.character_name.upper()


def test_item13b_descendant_inherits_mother_home_marker(tmp_path: Path) -> None:
    eng, worker, _ = _make_engine(tmp_path)
    try:
        mother, _ = eng.spawn_player_session(1, "mom")
        mother.age = 22.0
        mother.has_home = True
        mother.home_x = 12
        mother.home_y = -7

        baby, _ = eng.spawn_player_session(2, "baby")
        assert baby.mother_entity_id == mother.entity_id
        assert baby.has_home is True
        assert (baby.home_x, baby.home_y) == (12, -7)
    finally:
        worker.shutdown_and_flush()


def test_item13c_baby_age_under_3_blocked_from_curse_write_lead_exile(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        mother, _ = eng.spawn_player_session(1, "mom", soul_id="soul_mom")
        mother.character_name = "Mom"
        mother.age = 22.0

        baby, _ = eng.spawn_player_session(2, "baby", soul_id="soul_baby")
        baby.age = 1.5

        for cmd in ("CURSE Mom", "/write hello", "/lead Mom", "/exile Mom"):
            eng.enqueue_command(2, SayChat(text=cmd))
            clk.advance(0.1)
            eng.step_once()
            assert eng._advanced.curse_scores_by_soul.get("soul_mom", 0) == 0  # pyright: ignore[reportPrivateUsage]
            assert baby.leader_entity_id == 0
    finally:
        worker.shutdown_and_flush()


def test_item13d_exile_notifies_and_prevents_immediate_relead(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        leader, _ = eng.spawn_player_session(1, "lead")
        leader.character_name = "Chief"
        leader.age = 25.0

        follower, _ = eng.spawn_player_session(2, "fol")
        follower.character_name = "Rogue"
        follower.age = 20.0
        follower.x = leader.x + 1
        follower.y = leader.y

        eng.enqueue_command(2, SayChat(text="/lead Chief"))
        clk.advance(0.1)
        eng.step_once()
        assert follower.leader_entity_id == leader.entity_id

        eng.enqueue_command(1, SayChat(text="/exile Rogue"))
        clk.advance(0.1)
        b_exile = eng.step_once()
        fol_msgs = [decode_server_msg(r) for r in b_exile.per_session_packets.get(2, ())]
        assert any(
            isinstance(m, ChatEvent)
            and ("exiled" in m.text.lower() or "流放" in m.text or "放逐" in m.text)
            for m in fol_msgs
        )

        eng.enqueue_command(2, SayChat(text="/lead Chief"))
        clk.advance(0.1)
        b_relead = eng.step_once()
        relead_msgs = [decode_server_msg(r) for r in b_relead.per_session_packets.get(2, ())]
        assert any(
            isinstance(m, ChatEvent)
            and ("exiled" in m.text.lower() or "流放" in m.text or "放逐" in m.text)
            for m in relead_msgs
        )
        assert follower.leader_entity_id != leader.entity_id
    finally:
        worker.shutdown_and_flush()


def test_item13e_nursing_yum_bonus_and_age_40_cap(tmp_path: Path) -> None:
    # Case 1: Mother under 40 nurses baby and grants yum_bonus
    eng1, worker1, clk1 = _make_engine(tmp_path, db_name="nurse_young.db")
    try:
        mom, _ = eng1.spawn_player_session(1, "mom1")
        mom.age = 25.0
        mom.food = 1
        mom.yum_bonus = 5
        baby, _ = eng1.spawn_player_session(2, "baby1")
        baby.age = 0.5
        baby.food = 1
        baby.x, baby.y = mom.x, mom.y
        baby.carried_by_entity_id = mom.entity_id
        mom.held_player_id = baby.entity_id

        clk1.advance(1.0)
        eng1.step_once()
        assert baby.food >= 2
        assert mom.yum_bonus == 4
    finally:
        worker1.shutdown_and_flush()

    # Case 2: Mother >= 40 cannot nurse
    eng2, worker2, clk2 = _make_engine(tmp_path, db_name="nurse_old.db")
    try:
        mom_old, _ = eng2.spawn_player_session(1, "mom2")
        mom_old.age = 42.0
        mom_old.food = 18
        baby2, _ = eng2.spawn_player_session(2, "baby2")
        baby2.age = 0.5
        baby2.food = 1
        baby2.x, baby2.y = mom_old.x, mom_old.y
        baby2.carried_by_entity_id = mom_old.entity_id
        mom_old.held_player_id = baby2.entity_id

        clk2.advance(1.0)
        eng2.step_once()
        assert baby2.food <= 1
        assert mom_old.food == 18
    finally:
        worker2.shutdown_and_flush()
