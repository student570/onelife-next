"""Tests for property anti-theft, commands, inheritance, and SQLite persistence."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SayChat,
    TileAction,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import TileState
from onelife_server.world.property_ops import (
    DEFAULT_HEIRLESS_GRACE_MS,
    DEFAULT_SHAKY_TTL_MS,
    PropertyManager,
)
from onelife_server.world.tick_engine import TickEngine

from packages.server.tests.test_property_ownership_helpers import (
    build_5x5_enclosure as _build_5x5_enclosure,
)
from packages.server.tests.test_property_ownership_helpers import (
    build_property_bundle as _build_property_bundle,
)
from packages.server.tests.test_property_ownership_helpers import (
    decode_system_chats as _decode_system_chats,
)
from packages.server.tests.test_property_ownership_helpers import (
    make_independent_adult as _make_independent_adult,
)


def test_enclosure_anti_theft_grief_and_degraded_unlock(tmp_path: Path) -> None:
    """Stranger blocked on pickup/swap/put/take/use in enclosure; decay/expiry lifts protection."""
    bundle = _build_property_bundle()
    worker = PersistenceWorker(tmp_path / "antitheft.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        owner, _ = eng.spawn_player_session(1, "owner", soul_id="soul-owner")
        stranger, _ = eng.spawn_player_session(2, "stranger", soul_id="soul-stranger")
        _make_independent_adult(owner, stranger)

        _build_5x5_enclosure(eng, owner.entity_id, bundle.objects, cx=10, cy=10, now_ms=100_000)

        # Populate interior with Apple(11), Basket(13) containing Berry(12), and Campfire(17)
        eng.grid.set_tile(9, 10, TileState(object_id=11))
        eng.grid.set_tile(10, 10, TileState(object_id=13, contained_ids=(12,)))
        eng.grid.set_tile(11, 10, TileState(object_id=17))

        # Place stranger inside enclosure (e.g. spawned/teleported in) at (10, 11)
        stranger.x, stranger.y = 10, 11

        # 1. Stranger pickup blocked
        eng.enqueue_command(2, TileAction(seq=1, action="pickup", x=9, y=10))
        b1 = eng.step_once()
        assert stranger.held_object_id == 0
        assert eng.grid.get_tile(9, 10).object_id == 11
        assert any("闭合领地" in h for h in _decode_system_chats(b1.per_session_packets, 2))

        # 2. Stranger swap blocked
        stranger.held_object_id = 14  # Stone
        eng.enqueue_command(2, TileAction(seq=2, action="swap", x=9, y=10))
        b2 = eng.step_once()
        assert stranger.held_object_id == 14
        assert eng.grid.get_tile(9, 10).object_id == 11
        assert any("闭合领地" in h for h in _decode_system_chats(b2.per_session_packets, 2))

        # 3. Stranger put into interior container blocked
        eng.enqueue_command(2, TileAction(seq=3, action="put", x=10, y=10))
        b3 = eng.step_once()
        assert stranger.held_object_id == 14
        assert eng.grid.get_tile(10, 10).contained_ids == (12,)
        assert any("闭合领地" in h for h in _decode_system_chats(b3.per_session_packets, 2))

        # 4. Stranger take from interior container blocked
        stranger.held_object_id = 0
        eng.enqueue_command(2, TileAction(seq=4, action="take", x=10, y=10))
        b4 = eng.step_once()
        assert stranger.held_object_id == 0
        assert eng.grid.get_tile(10, 10).contained_ids == (12,)
        assert any("闭合领地" in h for h in _decode_system_chats(b4.per_session_packets, 2))

        # 5. Stranger use on interior campfire blocked
        stranger.held_object_id = 10  # Hammer
        eng.enqueue_command(2, TileAction(seq=5, action="use", x=11, y=10))
        b5 = eng.step_once()
        assert eng.grid.get_tile(11, 10).object_id == 17
        assert any("闭合领地" in h for h in _decode_system_chats(b5.per_session_packets, 2))

        # 6. Stranger trying to dismantle fence (12, 11) with Hammer(10) blocked
        stranger.x, stranger.y = 13, 11
        eng.enqueue_command(2, TileAction(seq=6, action="use", x=12, y=11))
        b6 = eng.step_once()
        assert eng.grid.get_tile(12, 11).object_id == 2959
        assert any("所有权保护" in h for h in _decode_system_chats(b6.per_session_packets, 2))

        # 7. Owner can freely operate inside enclosure
        owner.x, owner.y = 10, 11
        owner.held_object_id = 0
        eng.enqueue_command(1, TileAction(seq=1, action="take", x=10, y=10))
        eng.step_once()
        assert owner.held_object_id == 12
        assert eng.grid.get_tile(10, 10).contained_ids == ()

        # 8. Fence decays to Rickety (2976) -> claim removed, enclosure unlocked, stranger can loot
        # Rebuild (12, 11) via `use` so the 5s auto-decay rule is scheduled on the decay wheel
        eng.grid.set_tile(12, 11, TileState(object_id=2965))
        eng.property_manager.remove_claim(12, 11)
        owner.x, owner.y = 11, 11
        owner.held_object_id = 10
        eng.enqueue_command(1, TileAction(seq=2, action="use", x=12, y=11))
        eng.step_once()
        assert eng.grid.get_tile(12, 11).object_id == 2959
        assert eng.property_manager.get_record(12, 11) is not None

        clk[0] = 106.0
        eng.step_once()
        assert eng.grid.get_tile(12, 11).object_id == 2976
        assert eng.property_manager.get_record(12, 11) is None

        # Stranger dismantles rickety fence
        stranger.x, stranger.y = 13, 11
        stranger.held_object_id = 10
        eng.enqueue_command(2, TileAction(seq=7, action="use", x=12, y=11))
        eng.step_once()
        assert eng.grid.get_tile(12, 11).object_id == 0

        # Stranger can now pick up apple inside the breached enclosure
        stranger.x, stranger.y = 9, 11
        stranger.held_object_id = 0
        eng.enqueue_command(2, TileAction(seq=8, action="pickup", x=9, y=10))
        eng.step_once()
        assert stranger.held_object_id == 11
    finally:
        worker.shutdown_and_flush()


def test_in_game_property_commands(tmp_path: Path) -> None:
    """Verify /prop info, /prop trust & /trust, /prop untrust & /untrust, and /prop release."""
    bundle = _build_property_bundle()
    worker = PersistenceWorker(tmp_path / "cmds.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        alice, _ = eng.spawn_player_session(1, "alice", soul_id="soul-alice")
        bob, _ = eng.spawn_player_session(2, "bob", soul_id="soul-bob")
        _make_independent_adult(alice, bob)
        alice.character_name = "ALICE"
        bob.character_name = "BOB"

        _build_5x5_enclosure(eng, alice.entity_id, bundle.objects, cx=10, cy=10, now_ms=100_000)
        eng.grid.set_tile(10, 10, TileState(object_id=11))  # Apple inside

        # 1. /prop info inside enclosure
        alice.x, alice.y = 10, 11
        eng.enqueue_command(1, SayChat(text="/prop info"))
        b_info = eng.step_once()
        info_msgs = _decode_system_chats(b_info.per_session_packets, 1)
        assert any("ALICE" in m and "闭合保护: 是" in m and "你的权限: 有" in m for m in info_msgs)

        # 2. /prop trust BOB -> Bob gains access
        bob.x, bob.y = 10, 11
        eng.enqueue_command(1, SayChat(text="/prop trust BOB"))
        b_trust = eng.step_once()
        assert any("已授予 BOB" in m for m in _decode_system_chats(b_trust.per_session_packets, 1))
        assert any(
            "已授予你领地" in m for m in _decode_system_chats(b_trust.per_session_packets, 2)
        )

        eng.enqueue_command(2, TileAction(seq=1, action="pickup", x=10, y=10))
        eng.step_once()
        assert bob.held_object_id == 11

        # Put apple back on ground for next check
        eng.grid.set_tile(10, 10, TileState(object_id=11))
        bob.held_object_id = 0

        # 3. /untrust <bob entity_id> -> Bob loses access
        eng.enqueue_command(1, SayChat(text=f"/untrust {bob.entity_id}"))
        b_untrust = eng.step_once()
        assert any(
            "已撤销 BOB" in m for m in _decode_system_chats(b_untrust.per_session_packets, 1)
        )
        assert any(
            "已撤销你的领地" in m for m in _decode_system_chats(b_untrust.per_session_packets, 2)
        )

        eng.enqueue_command(2, TileAction(seq=2, action="pickup", x=10, y=10))
        eng.step_once()
        assert bob.held_object_id == 0

        # 4. /trust alias also works
        eng.enqueue_command(1, SayChat(text="/trust BOB"))
        eng.step_once()
        rec_gate = eng.property_manager.get_record(10, 12)
        assert rec_gate is not None
        assert "soul-bob" in rec_gate.trusted_account_ids

        # 5. Non-owner /prop release is rejected
        eng.enqueue_command(2, SayChat(text="/prop release"))
        b_bad_rel = eng.step_once()
        assert any(
            "没有属于你的" in m for m in _decode_system_chats(b_bad_rel.per_session_packets, 2)
        )
        assert eng.property_manager.claim_count() == 16

        # 6. Owner /prop release releases all 16 connected perimeter tiles
        eng.enqueue_command(1, SayChat(text="/prop release"))
        b_rel = eng.step_once()
        assert any("共释放 16 格" in m for m in _decode_system_chats(b_rel.per_session_packets, 1))
        assert eng.property_manager.claim_count() == 0

        # /prop info now reports no claim
        eng.enqueue_command(1, SayChat(text="/prop info"))
        b_empty = eng.step_once()
        assert any(
            "未检测到有效领地归属" in m
            for m in _decode_system_chats(b_empty.per_session_packets, 1)
        )
    finally:
        worker.shutdown_and_flush()


def test_owner_death_inheritance_and_heirless_grace(tmp_path: Path) -> None:
    """Owner death transfers claims to direct child (or same bloodline), or starts grace expiry."""
    bundle = _build_property_bundle()
    worker = PersistenceWorker(tmp_path / "death.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        mother, _ = eng.spawn_player_session(1, "mother", soul_id="soul-mother")
        cousin, _ = eng.spawn_player_session(2, "cousin", soul_id="soul-cousin")
        daughter, _ = eng.spawn_player_session(3, "daughter", soul_id="soul-daughter")
        stranger, _ = eng.spawn_player_session(4, "stranger", soul_id="soul-stranger")

        _make_independent_adult(mother, cousin, daughter, stranger)
        mother.character_name = "MOTHER"
        daughter.character_name = "DAUGHTER"
        cousin.character_name = "COUSIN"

        # Same bloodline for cousin & daughter; daughter is direct child of mother
        cousin.lineage_eve_id = mother.lineage_eve_id
        daughter.lineage_eve_id = mother.lineage_eve_id
        daughter.mother_entity_id = mother.entity_id
        daughter.ancestor_ids = (mother.entity_id,)

        eng.grid.set_tile(10, 10, TileState(object_id=2962))
        eng.property_manager.claim_tile(
            10, 10, mother, object_id=2962, world_objects=bundle.objects, now_ms=100_000
        )

        # 1. Mother dies -> daughter (direct child) takes priority over cousin
        per_session: dict[int, list[bytes]] = {}
        heir = eng.property_manager.handle_owner_death(
            mother, eng.entities, now_ms=100_000, per_session=per_session
        )
        assert heir is daughter
        rec = eng.property_manager.get_record(10, 10)
        assert rec is not None
        assert rec.owner_account_id == "soul-daughter"
        assert rec.owner_entity_id == daughter.entity_id
        assert any("继承" in m for m in _decode_system_chats(per_session, 3))

        # 2. Daughter dies (no children, mother already gone) -> cousin (same bloodline) inherits
        eng.entities.remove_entity(mother.entity_id)
        heir2 = eng.property_manager.handle_owner_death(
            daughter, eng.entities, now_ms=105_000, per_session=per_session
        )
        assert heir2 is cousin
        rec2 = eng.property_manager.get_record(10, 10)
        assert rec2 is not None
        assert rec2.owner_account_id == "soul-cousin"

        # 3. Cousin dies with no remaining bloodline heirs -> enters grace expiration window
        eng.entities.remove_entity(daughter.entity_id)
        heir3 = eng.property_manager.handle_owner_death(
            cousin, eng.entities, now_ms=110_000, per_session=per_session
        )
        assert heir3 is None
        rec3 = eng.property_manager.get_record(10, 10)
        assert rec3 is not None
        assert rec3.expires_ms == 110_000 + DEFAULT_HEIRLESS_GRACE_MS

        # Still protected during grace window
        assert not eng.property_manager.is_authorized(rec3, stranger, now_ms=110_000 + 1_000)
        # Unprotected after grace window expires
        assert eng.property_manager.is_authorized(
            rec3, stranger, now_ms=110_000 + DEFAULT_HEIRLESS_GRACE_MS
        )
        assert (
            eng.property_manager.get_active_record(
                10,
                10,
                now_ms=110_000 + DEFAULT_HEIRLESS_GRACE_MS,
                grid=eng.grid,
                world_objects=bundle.objects,
            )
            is None
        )
    finally:
        worker.shutdown_and_flush()


def test_sqlite_property_claims_persistence_roundtrip(tmp_path: Path) -> None:
    """Verify property_claims persist across PersistenceWorker & TickEngine restart."""
    bundle = _build_property_bundle()
    db_path = tmp_path / "prop_persist.sqlite"

    # Phase 1: Create claims, trust Bob, flush & shutdown
    w1 = PersistenceWorker(db_path, flush_interval_sec=0.05)
    chunks1 = w1.start()
    eng1 = TickEngine(
        world_bundle=bundle,
        persistence=w1,
        persisted_chunks=chunks1,
        clock_fn=lambda: 200.0,
    )
    alice, _ = eng1.spawn_player_session(1, "alice", soul_id="soul-alice")
    bob, _ = eng1.spawn_player_session(2, "bob", soul_id="soul-bob")
    alice.character_name = "ALICE"

    eng1.grid.set_tile(10, 10, TileState(object_id=2962))
    eng1.grid.set_tile(11, 10, TileState(object_id=2982))
    eng1.property_manager.claim_tile(
        10, 10, alice, object_id=2962, world_objects=bundle.objects, now_ms=200_000
    )
    eng1.property_manager.claim_tile(
        11, 10, alice, object_id=2982, world_objects=bundle.objects, now_ms=200_000
    )
    eng1.property_manager.trust_player(alice, bob, now_ms=200_000)
    w1.enqueue_chunk_snapshot((0, 0), eng1.grid.encode_chunk((0, 0)))
    w1.shutdown_and_flush()

    # Phase 2: Restart from same SQLite DB and verify full restoration
    w2 = PersistenceWorker(db_path, flush_interval_sec=0.05)
    chunks2 = w2.start()
    try:
        eng2 = TickEngine(
            world_bundle=bundle,
            persistence=w2,
            persisted_chunks=chunks2,
            clock_fn=lambda: 205.0,
        )
        assert eng2.property_manager.claim_count() == 2
        r_gate = eng2.property_manager.get_record(10, 10)
        r_shaky = eng2.property_manager.get_record(11, 10)
        assert r_gate is not None and r_shaky is not None
        assert r_gate.owner_account_id == "soul-alice"
        assert r_gate.owner_name == "ALICE"
        assert "soul-bob" in r_gate.trusted_account_ids
        assert r_shaky.expires_ms == 200_000 + DEFAULT_SHAKY_TTL_MS

        # Verify restored access control works for Bob (trusted) vs Eve (stranger)
        bob2, _ = eng2.spawn_player_session(10, "bob2", soul_id="soul-bob")
        eve2, _ = eng2.spawn_player_session(11, "eve2", soul_id="soul-eve")
        _make_independent_adult(bob2, eve2)
        assert eng2.property_manager.is_authorized(r_gate, bob2, now_ms=205_000)
        assert not eng2.property_manager.is_authorized(r_gate, eve2, now_ms=205_000)

        # Delete one claim and verify deletion persists across a third restart
        assert eng2.property_manager.remove_claim(11, 10)
    finally:
        w2.shutdown_and_flush()

    w3 = PersistenceWorker(db_path, flush_interval_sec=0.05)
    w3.start()
    try:
        pm3 = PropertyManager()
        pm3.load_persisted(w3.load_property_claims())
        assert pm3.claim_count() == 1
        assert pm3.get_record(10, 10) is not None
        assert pm3.get_record(11, 10) is None
    finally:
        w3.shutdown_and_flush()
