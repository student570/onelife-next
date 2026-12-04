"""Unit & integration tests for property classification, claiming, BFS enclosure, and gates."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    PlayerMove,
    RoleLevel,
    TileAction,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.property_ops import (
    APPROVED_FENCE_IDS,
    APPROVED_GATE_IDS,
    DEFAULT_RENEWED_TTL_MS,
    DEFAULT_SHAKY_TTL_MS,
    PROPOSED_FENCE_IDS,
    PROPOSED_GATE_IDS,
    REMOVAL_NOTICE_IDS,
    RENEWED_BOX_IDS,
    RENEWED_FENCE_IDS,
    RICKETY_PROPERTY_IDS,
    SHAKY_BOX_IDS,
    SHAKY_FENCE_IDS,
    SHAKY_GATE_IDS,
    SOLID_BOX_IDS,
    SOLID_FENCE_IDS,
    SOLID_GATE_IDS,
    PropertyManager,
    is_active_property_object,
    is_degraded_property_object,
    is_pending_property_object,
    is_property_box,
    is_property_gate,
    is_renewed_property_object,
    is_temporary_property_object,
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
from packages.server.tests.test_property_ownership_helpers import (
    obj as _obj,
)


def test_v437_classification_and_synthetic_helpers() -> None:
    """Verify all v437 property ID sets and synthetic object description helpers."""
    for oid in PROPOSED_FENCE_IDS | PROPOSED_GATE_IDS | APPROVED_FENCE_IDS | APPROVED_GATE_IDS:
        assert is_pending_property_object(oid)
        assert not is_active_property_object(oid)
        assert not is_degraded_property_object(oid)

    for oid in SOLID_FENCE_IDS | SHAKY_FENCE_IDS | RENEWED_FENCE_IDS:
        assert is_active_property_object(oid)
        assert not is_property_gate(oid)
        assert not is_property_box(oid)

    for oid in SOLID_GATE_IDS | SHAKY_GATE_IDS:
        assert is_active_property_object(oid)
        assert is_property_gate(oid)

    for oid in SOLID_BOX_IDS | SHAKY_BOX_IDS | RENEWED_BOX_IDS:
        assert is_active_property_object(oid)
        assert is_property_box(oid)

    for oid in SHAKY_FENCE_IDS | SHAKY_GATE_IDS | SHAKY_BOX_IDS:
        assert is_temporary_property_object(oid)
        assert not is_renewed_property_object(oid)

    for oid in RENEWED_FENCE_IDS | RENEWED_BOX_IDS:
        assert is_renewed_property_object(oid)
        assert not is_temporary_property_object(oid)

    for oid in RICKETY_PROPERTY_IDS | REMOVAL_NOTICE_IDS:
        assert is_degraded_property_object(oid)
        assert not is_active_property_object(oid)
        assert not is_property_gate(oid)

    # Synthetic helper recognition (non-v437 IDs)
    syn_fence = _obj(
        9001,
        "Custom Property Fence",
        raw_description="Custom Property Fence +owned",
        permanent=True,
    )
    syn_gate = _obj(
        9002,
        "Custom Property Gate",
        raw_description="Custom Property Gate +tempOwned",
        permanent=True,
    )
    syn_rickety = _obj(9003, "Rickety Property Fence")
    syn_proposed = _obj(9004, "Proposed Property Fence")
    syn_normal = _obj(9005, "Pine Tree")

    assert is_active_property_object(9001, syn_fence)
    assert is_active_property_object(9002, syn_gate)
    assert is_property_gate(9002, syn_gate)
    assert is_temporary_property_object(9002, syn_gate)
    assert is_degraded_property_object(9003, syn_rickety)
    assert not is_active_property_object(9003, syn_rickety)
    assert is_pending_property_object(9004, syn_proposed)
    assert not is_active_property_object(9004, syn_proposed)
    assert not is_active_property_object(9005, syn_normal)


def test_auto_claim_on_build_via_use_and_drop(tmp_path: Path) -> None:
    """Building/transforming fences via use or drop auto-binds owner account & lineage."""
    bundle = _build_property_bundle()
    worker = PersistenceWorker(tmp_path / "build.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        owner, _ = eng.spawn_player_session(
            1, "owner", soul_id="soul-alice", account_email="alice@example.com"
        )
        owner.age = 20.0
        owner.x, owner.y = 5, 5

        # 1. Build solid fence (2959) via `use` on proposed fence (2965)
        eng.grid.set_tile(6, 5, TileState(object_id=2965))
        owner.held_object_id = 10  # Hammer
        eng.enqueue_command(1, TileAction(seq=1, action="use", x=6, y=5))
        eng.step_once()

        assert eng.grid.get_tile(6, 5).object_id == 2959
        rec_solid = eng.property_manager.get_record(6, 5)
        assert rec_solid is not None
        assert rec_solid.owner_account_id == "soul-alice"
        assert rec_solid.owner_entity_id == owner.entity_id
        assert rec_solid.owner_lineage_id == owner.lineage_eve_id
        assert rec_solid.expires_ms == 0

        # 2. Build shaky fence (2982) via `drop` of ShakyFenceKit (15)
        owner.held_object_id = 15
        eng.enqueue_command(1, TileAction(seq=2, action="drop", x=4, y=5))
        eng.step_once()

        assert eng.grid.get_tile(4, 5).object_id == 2982
        rec_shaky = eng.property_manager.get_record(4, 5)
        assert rec_shaky is not None
        assert rec_shaky.owner_account_id == "soul-alice"
        assert rec_shaky.expires_ms == 100_000 + DEFAULT_SHAKY_TTL_MS

        # 3. Renew shaky fence (2982 -> 3093) via `use` preserves owner & sets renewed TTL
        owner.held_object_id = 16
        eng.enqueue_command(1, TileAction(seq=3, action="use", x=4, y=5))
        eng.step_once()

        assert eng.grid.get_tile(4, 5).object_id == 3093
        rec_renewed = eng.property_manager.get_record(4, 5)
        assert rec_renewed is not None
        assert rec_renewed.owner_account_id == "soul-alice"
        assert rec_renewed.expires_ms == 100_000 + DEFAULT_RENEWED_TTL_MS
    finally:
        worker.shutdown_and_flush()


def test_bounded_bfs_enclosure_and_cache_invalidation(tmp_path: Path) -> None:
    """Closed ring protects interior; gap or mixed owner breaks enclosure; cache invalidates."""
    bundle = _build_property_bundle()
    worker = PersistenceWorker(tmp_path / "enclosure.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: 100.0,
        )
        alice, _ = eng.spawn_player_session(1, "alice", soul_id="soul-alice")
        bob, _ = eng.spawn_player_session(2, "bob", soul_id="soul-bob")
        bob.mother_entity_id = 0
        bob.ancestor_ids = ()
        bob.lineage_eve_id = bob.entity_id

        _build_5x5_enclosure(eng, alice.entity_id, bundle.objects, cx=10, cy=10, now_ms=100_000)

        # Interior tile (10, 10) is enclosed by Alice
        rec_in, is_enc = eng.property_manager.get_effective_protection(
            10, 10, eng.grid, bundle.objects, now_ms=100_000
        )
        assert rec_in is not None
        assert is_enc is True
        assert rec_in.owner_account_id == "soul-alice"

        # Outside tile (0, 0) is not enclosed
        rec_out, is_enc_out = eng.property_manager.get_effective_protection(
            0, 0, eng.grid, bundle.objects, now_ms=100_000
        )
        assert rec_out is None
        assert is_enc_out is False

        # Boundary tile (8, 8) is directly protected (not enclosed interior)
        rec_wall, is_enc_wall = eng.property_manager.get_effective_protection(
            8, 8, eng.grid, bundle.objects, now_ms=100_000
        )
        assert rec_wall is not None
        assert is_enc_wall is False

        # Mixed-owner wall breaks single-owner enclosure
        eng.property_manager.remove_claim(8, 10)
        eng.property_manager.claim_tile(
            8, 10, bob, object_id=2959, world_objects=bundle.objects, now_ms=100_000
        )
        assert (
            eng.property_manager.find_enclosing_record(
                10, 10, eng.grid, bundle.objects, now_ms=100_000
            )
            is None
        )

        # Restore Alice's ownership on (8, 10) -> enclosure restored
        eng.property_manager.remove_claim(8, 10)
        eng.property_manager.claim_tile(
            8, 10, alice, object_id=2959, world_objects=bundle.objects, now_ms=100_000
        )
        assert (
            eng.property_manager.find_enclosing_record(
                10, 10, eng.grid, bundle.objects, now_ms=100_000
            )
            is not None
        )

        # Create a 1-tile breach at (12, 10) -> enclosure breaks immediately (cache invalidated)
        eng.grid.set_tile(12, 10, TileState(object_id=0))
        eng.property_manager.remove_claim(12, 10)
        assert (
            eng.property_manager.find_enclosing_record(
                10, 10, eng.grid, bundle.objects, now_ms=100_000
            )
            is None
        )
    finally:
        worker.shutdown_and_flush()


def test_property_gate_passage_and_toggle_permissions(tmp_path: Path) -> None:
    """Owner, trusted, direct child, and admin pass/toggle gate; stranger is blocked with hint."""
    bundle = _build_property_bundle()
    worker = PersistenceWorker(tmp_path / "gate.sqlite", flush_interval_sec=5.0)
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
        trusted, _ = eng.spawn_player_session(3, "trusted", soul_id="soul-trusted")
        child, _ = eng.spawn_player_session(4, "child", soul_id="soul-child")
        admin, _ = eng.spawn_player_session(5, "admin", soul_id="soul-admin")

        _make_independent_adult(owner, stranger, trusted, child, admin)
        for ent in (owner, stranger, trusted, child, admin):
            ent.last_move_ms = 0
            ent.move_budget_tiles = 10.0

        child.mother_entity_id = owner.entity_id
        child.lineage_eve_id = owner.lineage_eve_id
        child.ancestor_ids = (owner.entity_id,)
        admin.role = RoleLevel.ADMIN

        # Place closed solid gate (2962) at (10, 10) owned by owner
        eng.grid.set_tile(10, 10, TileState(object_id=2962))
        eng.property_manager.claim_tile(
            10, 10, owner, object_id=2962, world_objects=bundle.objects, now_ms=100_000
        )
        eng.property_manager.trust_player(owner, trusted, now_ms=100_000)

        # 1. Stranger blocked from walking through gate & receives Chinese hint
        stranger.x, stranger.y = 10, 11
        eng.enqueue_command(2, PlayerMove(seq=1, target_x=10, target_y=9))
        b = eng.step_once()
        assert (stranger.x, stranger.y) == (10, 11)
        hints = _decode_system_chats(b.per_session_packets, 2)
        assert any("领地大门" in h and "权限" in h for h in hints)

        # 2. Stranger blocked from toggling gate via `use`
        eng.enqueue_command(2, TileAction(seq=2, action="use", x=10, y=10))
        b2 = eng.step_once()
        assert eng.grid.get_tile(10, 10).object_id == 2962
        hints2 = _decode_system_chats(b2.per_session_packets, 2)
        assert any("领地大门" in h for h in hints2)

        # 3. Owner walks through closed owned gate & can toggle it
        owner.x, owner.y = 10, 11
        clk[0] = 102.0
        eng.enqueue_command(1, PlayerMove(seq=1, target_x=10, target_y=9))
        eng.step_once()
        assert (owner.x, owner.y) == (10, 9)

        eng.enqueue_command(1, TileAction(seq=2, action="use", x=10, y=10))
        eng.step_once()
        assert eng.grid.get_tile(10, 10).object_id == 2963
        # Close it back
        eng.enqueue_command(1, TileAction(seq=3, action="use", x=10, y=10))
        eng.step_once()
        assert eng.grid.get_tile(10, 10).object_id == 2962

        # 4. Trusted player, direct child, and admin can all walk through closed gate
        for sid, ent in ((3, trusted), (4, child), (5, admin)):
            ent.x, ent.y = 10, 11
            clk[0] += 2.0
            eng.enqueue_command(sid, PlayerMove(seq=10, target_x=10, target_y=9))
            eng.step_once()
            assert (ent.x, ent.y) == (10, 9)
    finally:
        worker.shutdown_and_flush()


def test_enclosure_grid_sanity_standalone() -> None:
    """Verify standalone PropertyManager bounded BFS does not hang on empty/unbounded grid."""
    grid = ChunkGrid()
    pm = PropertyManager()
    assert pm.find_enclosing_record(0, 0, grid, {}, now_ms=1000) is None
