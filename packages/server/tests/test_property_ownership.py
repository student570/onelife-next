"""Unit & integration tests for the Property Fence Ownership System."""

from __future__ import annotations

from pathlib import Path

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ChatEvent,
    PlayerMove,
    RoleLevel,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.property_ops import (
    APPROVED_FENCE_IDS,
    APPROVED_GATE_IDS,
    DEFAULT_HEIRLESS_GRACE_MS,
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


def _obj(
    oid: int,
    name: str,
    *,
    raw_description: str | None = None,
    permanent: bool = False,
    blocks_walking: bool = False,
    num_slots: int = 0,
    slot_size: float = 1.0,
    contain_size: float = 1.0,
    food_value: int = 0,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=raw_description if raw_description is not None else name,
        base_name=name,
        biomes=(0,),
        permanent=permanent,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=True,
        contain_size=contain_size,
        vert_slot_rot=0.0,
        held_in_hand=True,
        rideable=False,
        blocks_walking=blocks_walking,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=0.0,
        food_value=food_value,
        speed_mult=1.0,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=num_slots,
        slot_size=slot_size,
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


def _rule(
    actor: int,
    target: int,
    new_actor: int,
    new_target: int,
    *,
    auto_decay_seconds: int = 0,
) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=auto_decay_seconds,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
        move=0,
        desired_move_dist=1,
    )


def _decode_system_chats(per_session: dict[int, list[bytes]], session_id: int) -> list[str]:
    out: list[str] = []
    for raw in per_session.get(session_id, ()):
        try:
            ev = msgspec.msgpack.decode(raw, type=ChatEvent)
            if ev.is_system:
                out.append(ev.text)
        except msgspec.DecodeError:
            pass
    return out


def _make_independent_adult(*players: PlayerEntity) -> None:
    """Reset lineage so spawned test players are unrelated adults (not Eve's babies)."""
    for ent in players:
        ent.age = 20.0
        ent.mother_entity_id = None
        ent.ancestor_ids = ()
        ent.lineage_eve_id = ent.entity_id


def _build_property_bundle() -> ServerWorldBundle:
    objects: dict[int, ServerObjectDef] = {
        # Tools / normal items
        10: _obj(10, "Hammer"),
        11: _obj(11, "Apple", food_value=4),
        12: _obj(12, "Berry", food_value=2),
        13: _obj(13, "Basket", num_slots=2, slot_size=1.0),
        14: _obj(14, "Stone"),
        15: _obj(15, "ShakyFenceKit"),
        16: _obj(16, "RenewKit"),
        17: _obj(17, "Campfire", permanent=True),
        18: _obj(18, "Ash", permanent=True),
        # v437 Property Fence family
        2965: _obj(2965, "Proposed Property Fence", permanent=True),
        2966: _obj(2966, "Proposed Property Gate", permanent=True),
        2970: _obj(2970, "Approved Property Fence", permanent=True),
        2974: _obj(2974, "Approved Property Gate", permanent=True),
        2959: _obj(2959, "Property Fence", permanent=True, blocks_walking=True),
        2962: _obj(
            2962,
            "Property Gate",
            raw_description="Property Gate +owned",
            permanent=True,
            blocks_walking=True,
        ),
        2963: _obj(
            2963,
            "Property Gate Open",
            raw_description="Property Gate Open +owned",
            permanent=True,
            blocks_walking=False,
        ),
        3148: _obj(
            3148,
            "Property Fence Box",
            permanent=True,
            blocks_walking=True,
            num_slots=2,
            slot_size=1.0,
        ),
        2982: _obj(2982, "Shaky Property Fence", permanent=True, blocks_walking=True),
        2983: _obj(
            2983,
            "Shaky Property Gate",
            raw_description="Shaky Property Gate +tempOwned",
            permanent=True,
            blocks_walking=True,
        ),
        2984: _obj(
            2984,
            "Shaky Property Gate Open",
            raw_description="Shaky Property Gate Open +tempOwned",
            permanent=True,
            blocks_walking=False,
        ),
        4025: _obj(4025, "Shaky Property Fence Box", permanent=True, blocks_walking=True),
        3093: _obj(3093, "Renewed Property Fence", permanent=True, blocks_walking=True),
        3150: _obj(3150, "Renewed Property Fence Box", permanent=True, blocks_walking=True),
        2976: _obj(2976, "Rickety Property Fence", permanent=True, blocks_walking=True),
        3114: _obj(3114, "Removal Notice", permanent=True, blocks_walking=False),
    }
    transitions = (
        # Build solid fence via use: Hammer(10) + Proposed(2965) -> Hammer(10) + Solid(2959)
        _rule(10, 2965, 10, 2959),
        # Build shaky fence via drop: ShakyFenceKit(15) on empty(-1) -> 0 + Shaky(2982)
        _rule(15, -1, 0, 2982),
        # Renew shaky fence via use: RenewKit(16) + Shaky(2982) -> 0 + Renewed(3093)
        _rule(16, 2982, 0, 3093),
        # Toggle solid gate (bare-hand use): 0 + 2962 -> 0 + 2963 and back
        _rule(0, 2962, 0, 2963),
        _rule(0, 2963, 0, 2962),
        # Toggle shaky gate (bare-hand use): 0 + 2983 -> 0 + 2984 and back
        _rule(0, 2983, 0, 2984),
        _rule(0, 2984, 0, 2983),
        # Dismantle fence/rickety via Hammer(10)
        _rule(10, 2959, 10, 0),
        _rule(10, 2976, 10, 0),
        _rule(10, 3114, 10, 0),
        # Normal interior use: Hammer(10) + Campfire(17) -> Hammer(10) + Ash(18)
        _rule(10, 17, 10, 18),
        # Auto-decay solid fence (2959) -> rickety (2976) after 5s
        _rule(-1, 2959, 0, 2976, auto_decay_seconds=5),
    )
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=437,
        source_commit="property-test",
        objects=objects,
        categories={},
        transitions=transitions,
        ground_heat={0: 0.0},
    )


def _build_5x5_enclosure(
    eng: TickEngine,
    owner_eid: int,
    world_objects: dict[int, ServerObjectDef],
    *,
    cx: int = 10,
    cy: int = 10,
    gate_oid: int = 2962,
    box_oid: int = 3148,
    now_ms: int = 100_000,
) -> list[tuple[int, int]]:
    """Build a 5x5 closed property ring centered at (cx, cy) with south gate & east box."""
    owner = eng.entities.get_by_entity_id(owner_eid)
    assert owner is not None
    ring: list[tuple[int, int]] = []
    for x in range(cx - 2, cx + 3):
        for y in range(cy - 2, cy + 3):
            if x in (cx - 2, cx + 2) or y in (cy - 2, cy + 2):
                if (x, y) == (cx, cy + 2):
                    oid = gate_oid
                elif (x, y) == (cx + 2, cy):
                    oid = box_oid
                else:
                    oid = 2959
                eng.grid.set_tile(x, y, TileState(object_id=oid))
                eng.property_manager.claim_tile(
                    x,
                    y,
                    owner,
                    object_id=oid,
                    world_objects=world_objects,
                    now_ms=now_ms,
                )
                ring.append((x, y))
    return ring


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
    syn_fence = _obj(9001, "Custom Property Fence", raw_description="Custom Property Fence +owned")
    syn_gate = _obj(9002, "Custom Property Gate", raw_description="Custom Property Gate +tempOwned")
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


def test_enclosure_grid_sanity_standalone() -> None:
    """Verify standalone PropertyManager bounded BFS does not hang on empty/unbounded grid."""
    grid = ChunkGrid()
    pm = PropertyManager()
    assert pm.find_enclosing_record(0, 0, grid, {}, now_ms=1000) is None
