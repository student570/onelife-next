"""Regression tests for Wave 3 server world fixes (F4)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import pytest
from onelife_schema import (
    RoleLevel,
    ServerObjectDef,
    TileAction,
    TileDelta,
)
from onelife_server.core.step_kernel import (
    _GUARDED_TILE_ACTIONS,  # pyright: ignore[reportPrivateUsage]
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.admin_ops_commands import handle_spawn_or_give
from onelife_server.world.advanced_ops_hazards import (
    HEAL_KEYWORDS,
    HEAL_OBJECT_IDS,
    is_healing_item,
)
from onelife_server.world.chunk_grid import ChunkCoord, TileState
from onelife_server.world.property_ops_models import PROTECTED_TILE_ACTIONS
from onelife_server.world.tick_engine import TickEngine
from onelife_server.world.tick_engine_chunks import load_persisted_chunk_if_present
from onelife_server.world.timing_wheel import encode_sub_slot_index

from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    bundle as _bundle,
)
from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    make_engine as _make_engine,
)
from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    obj as _obj,
)
from packages.server.tests.test_physiology_net_audit_fixes_helpers import (
    rule as _rule,
)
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


class _StubPropertyGuard:
    """Deterministic PropertyAccessGuard stub denying a fixed set of coordinates."""

    def __init__(self, denied_coords: set[tuple[int, int]], hint: str = "领地保护禁止放置") -> None:
        self._denied = denied_coords
        self._hint = hint

    def can_pass_gate(
        self,
        entity_id: int,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> bool | None:
        del entity_id, x, y, local_tiles
        return None

    def check_tile_action(
        self,
        entity_id: int,
        action: str,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> str | None:
        del entity_id, local_tiles
        if action in PROTECTED_TILE_ACTIONS and (x, y) in self._denied:
            return self._hint
        return None


def test_p1_lazy_chunk_reload_restores_nested_sub_container_decay_timers(tmp_path: Path) -> None:
    """Lazy-loading a persisted chunk must re-schedule 2nd-level contained_sub_ids decay timers."""
    extra_objs: dict[int, ServerObjectDef] = {
        600: _obj(600, "Hand Cart", num_slots=4),
        601: _obj(601, "Basket", num_slots=3, containable=True),
        602: _obj(602, "Hot Pie", containable=True),
        603: _obj(603, "Cold Pie", containable=True),
        604: _obj(604, "Fresh Berry", containable=True),
        605: _obj(605, "Dried Berry", containable=True),
    }
    transitions = [
        _rule(-1, 602, 0, 603, auto_decay_seconds=5),
        _rule(-1, 604, 0, 605, auto_decay_seconds=8),
    ]
    db_path = tmp_path / "lazy_sub_decay.sqlite"
    world_bundle = _bundle(extra_objects=extra_objs, transitions=transitions)
    worker1 = PersistenceWorker(db_path, flush_interval_sec=5.0)
    persisted1 = worker1.start()
    now_ms = 100_000
    eta_sub_0 = now_ms + 5_000
    eta_sub_1 = now_ms + 8_000
    coord: ChunkCoord = (5, 0)
    wx, wy = 162, 2
    try:
        eng1 = TickEngine(
            world_bundle=world_bundle,
            persistence=worker1,
            persisted_chunks=persisted1,
            clock_fn=lambda: now_ms / 1000.0,
        )
        eng1.grid.set_tile(
            wx,
            wy,
            TileState(
                object_id=600,
                contained_ids=(601, 601),
                contained_decay_etas_ms=(0, 0),
                contained_sub_ids=((0, 602), (604,)),
                contained_sub_etas_ms=((0, eta_sub_0), (eta_sub_1,)),
            ),
        )
        raw = eng1.grid.encode_chunk(coord)
        worker1.enqueue_chunk_snapshot(coord, raw)
    finally:
        worker1.shutdown_and_flush()

    worker2 = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker2.start()
    try:
        eng2 = TickEngine(
            world_bundle=world_bundle,
            persistence=worker2,
            persisted_chunks=None,
            clock_fn=lambda: now_ms / 1000.0,
        )
        assert not eng2.grid.has_chunk(coord)
        assert not eng2.timing_wheel.has_timers_in_chunk(coord)

        loaded = load_persisted_chunk_if_present(
            grid=eng2.grid,
            timing_wheel=eng2.timing_wheel,
            transition_index=eng2._transition_index,  # pyright: ignore[reportPrivateUsage]
            world_bundle=eng2._world_bundle,  # pyright: ignore[reportPrivateUsage]
            persistence=worker2,
            epoch_seconds=3600,
            rng_seed=42,
            coord=coord,
            now_ms=now_ms,
            is_ephemeral_fn=lambda _oid: False,
            log=eng2._log,  # pyright: ignore[reportPrivateUsage]
        )
        assert loaded is True
        assert eng2.grid.has_chunk(coord)
        assert eng2.timing_wheel.has_persistent_timers_in_chunk(coord)

        due_first = eng2.timing_wheel.pop_due(eta_sub_0)
        assert any(
            d.x == wx
            and d.y == wy
            and d.expected_object_id == 602
            and d.slot_index == encode_sub_slot_index(0, 1)
            for d in due_first
        )
        due_second = eng2.timing_wheel.pop_due(eta_sub_1)
        assert any(
            d.x == wx
            and d.y == wy
            and d.expected_object_id == 604
            and d.slot_index == encode_sub_slot_index(1, 0)
            for d in due_second
        )
    finally:
        worker2.shutdown_and_flush()


def test_p1_property_guard_blocks_direct_drop_for_outsider_but_allows_owner(
    tmp_path: Path,
) -> None:
    """'drop' must be guarded in PROTECTED_TILE_ACTIONS and _GUARDED_TILE_ACTIONS."""
    assert "drop" in PROTECTED_TILE_ACTIONS
    assert "drop" in _GUARDED_TILE_ACTIONS

    bundle = _build_property_bundle()
    worker = PersistenceWorker(tmp_path / "prop_drop.sqlite", flush_interval_sec=5.0)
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

        _build_5x5_enclosure(eng, alice.entity_id, bundle.objects, cx=10, cy=10, now_ms=100_000)

        # Outsider Bob attempts to drop Stone (40) onto enclosed interior tile (10, 10)
        bob.x, bob.y = 10, 9
        bob.held_object_id = 40
        eng.enqueue_command(2, TileAction(seq=1, action="drop", x=10, y=10))
        res = eng.step_once()

        assert bob.held_object_id == 40
        assert eng.grid.get_tile(10, 10).object_id == 0
        chats = _decode_system_chats(res.per_session_packets, 2)
        assert any("领地" in msg for msg in chats)

        # Owner Alice drops Stone (40) onto enclosed interior tile (10, 10) -> succeeds
        alice.x, alice.y = 10, 11
        alice.held_object_id = 40
        eng.enqueue_command(1, TileAction(seq=2, action="drop", x=10, y=10))
        eng.step_once()

        assert alice.held_object_id == 0
        assert eng.grid.get_tile(10, 10).object_id == 40
    finally:
        worker.shutdown_and_flush()


def test_p1_drop_overflow_skips_protected_tiles_for_standard_and_transition_drops() -> None:
    """Overflow placement in step_drop_actions must skip unauthorized protected neighbor tiles."""
    kit = _obj(710, "Trap Kit", containable=True)
    trap = _obj(711, "Set Trap")
    drop_rule = _rule(710, -1, 0, 711)
    world_bundle = _bundle(extra_objects={710: kit, 711: trap}, transitions=[drop_rule])
    t_index = build_transition_index(world_bundle.transitions)

    # Target (5, 5) is occupied; dx=1,dy=0 -> (6, 5) is first empty neighbor in search order
    # Protect (6, 5) so standard drop must skip it and land on (-1, 0) -> (4, 5)
    base_tiles = {(5, 5): TileSnapshot(object_id=40)}
    player_std = PlayerSnapshot(entity_id=1, x=5, y=5, facing=0, held_object_id=40)
    guard_skip = _StubPropertyGuard(denied_coords={(6, 5)})

    deltas_std = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="drop", x=5, y=5)),),
        players={1: player_std},
        tiles=base_tiles,
        world_objects=world_bundle.objects,
        now_ms=10_000,
        property_guard=guard_skip,
    )
    assert len(deltas_std.tile_changes) == 1
    assert (deltas_std.tile_changes[0].x, deltas_std.tile_changes[0].y) == (4, 5)
    assert deltas_std.tile_changes[0].new_object_id == 40

    # Transition-drop: protect (6, 5) so Trap Kit (710) overflows to (4, 5) as Set Trap (711)
    player_tr = PlayerSnapshot(entity_id=1, x=5, y=5, facing=0, held_object_id=710)
    deltas_tr = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="drop", x=5, y=5)),),
        players={1: player_tr},
        tiles=base_tiles,
        world_objects=world_bundle.objects,
        now_ms=10_000,
        transition_index=t_index,
        world_bundle=world_bundle,
        property_guard=guard_skip,
    )
    assert len(deltas_tr.tile_changes) == 1
    assert (deltas_tr.tile_changes[0].x, deltas_tr.tile_changes[0].y) == (4, 5)
    assert deltas_tr.tile_changes[0].new_object_id == 711

    # When ALL 8 neighbors around (5, 5) are protected, drop must be rejected with a denial hint
    all_neighbors = {
        (5 + dx, 5 + dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if (dx, dy) != (0, 0)
    }
    guard_all = _StubPropertyGuard(denied_coords=all_neighbors)
    deltas_denied = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="drop", x=5, y=5)),),
        players={1: player_std},
        tiles=base_tiles,
        world_objects=world_bundle.objects,
        now_ms=10_000,
        property_guard=guard_all,
    )
    assert deltas_denied.tile_changes == ()
    assert deltas_denied.held_changes == ()
    assert len(deltas_denied.system_hints) == 1
    assert deltas_denied.system_hints[0][0] == 1
    assert "领地保护" in deltas_denied.system_hints[0][1]


def test_p2_admin_give_recomputes_actor_speed_mult(tmp_path: Path) -> None:
    """Admin /give must recompute actor.speed_mult based on held object, clothing, and mount."""
    heavy_item = _obj(801, "Heavy Anvil", speed_mult=0.5)
    boots = _obj(802, "Speed Boots", clothing="s", speed_mult=1.2)
    horse = _obj(803, "Fast Horse", rideable=True, speed_mult=1.5)
    eng, worker, clk = _make_engine(
        tmp_path,
        extra_objects={801: heavy_item, 802: boots, 803: horse},
    )
    try:
        admin, _ = eng.spawn_player_session(1, "admin_user")
        admin.role = RoleLevel.ADMIN
        admin.clothing_slots["s"] = 802
        admin.speed_mult = 1.2
        per_session: dict[int, list[bytes]] = {}
        changed_tiles: dict[ChunkCoord, list[TileDelta]] = {}

        def _noop_schedule(_x: int, _y: int, _oid: int, _now: int) -> int:
            return 0

        ok = handle_spawn_or_give(
            admin,
            "/give",
            ["801"],
            grid=eng.grid,
            timing_wheel=eng.timing_wheel,
            world_bundle=eng._world_bundle,  # pyright: ignore[reportPrivateUsage]
            schedule_tile_fn=_noop_schedule,
            now_ms=int(clk.t * 1000),
            per_session=per_session,
            changed_tiles_by_chunk=changed_tiles,
            ensure_chunk_fn=None,
        )
        assert ok is True
        assert admin.held_object_id == 801
        assert admin.speed_mult == pytest.approx(1.2 * 0.5)

        # While mounted, mount speed overrides boots but heavy held item penalty still applies
        admin.held_object_id = 0
        admin.mounted_object_id = 803
        admin.speed_mult = 1.0
        ok_mounted = handle_spawn_or_give(
            admin,
            "/give",
            ["801"],
            grid=eng.grid,
            timing_wheel=eng.timing_wheel,
            world_bundle=eng._world_bundle,  # pyright: ignore[reportPrivateUsage]
            schedule_tile_fn=_noop_schedule,
            now_ms=int(clk.t * 1000),
            per_session=per_session,
            changed_tiles_by_chunk=changed_tiles,
            ensure_chunk_fn=None,
        )
        assert ok_mounted is True
        assert admin.held_object_id == 801
        assert admin.speed_mult == pytest.approx(1.5 * 0.5)
    finally:
        worker.shutdown_and_flush()


def test_p2_heal_whitelist_and_keywords_updated() -> None:
    """HEAL_OBJECT_IDS drops permanent 1378/1389, adds sterile pad bowls, and matches keyword."""
    assert 1378 not in HEAL_OBJECT_IDS
    assert 1389 not in HEAL_OBJECT_IDS
    for expected_oid in (192, 1126, 1386, 5860, 5861, 5862, 5863):
        assert expected_oid in HEAL_OBJECT_IDS
        assert is_healing_item(_obj(expected_oid, f"Medical Item {expected_oid}")) is True

    # Real v437 permanent non-medical objects with IDs 1378/1389 are no longer whitelisted by ID
    assert is_healing_item(_obj(1378, "Permanent Kettle", permanent=True)) is False
    assert is_healing_item(_obj(1389, "Permanent Cauldron", permanent=True)) is False

    # Keyword "sterile pad" matches clean sterile pad items and still rejects dirty/bloody ones
    assert "sterile pad" in HEAL_KEYWORDS
    assert is_healing_item(_obj(9901, "Bowl of Sterile Pad")) is True
    assert is_healing_item(_obj(9902, "Dirty Sterile Pad")) is False
    assert is_healing_item(_obj(9903, "Bloody Sterile Pad")) is False
