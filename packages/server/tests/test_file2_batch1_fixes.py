"""Regression tests for File 2 Batch 1 (BUG-01..BUG-06)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    EntityDeltaBatch,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
    decode_server_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.admin_handlers import AdminRouteContext, dispatch_internal_admin_route
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker
from onelife_server.world.tick_engine import TickEngine


def _obj(
    oid: int,
    name: str,
    *,
    num_slots: int = 0,
    food_value: int = 0,
    death_marker: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=False,
        min_pickup_age=0,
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
        food_value=food_value,
        speed_mult=1.0,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=num_slots,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=False,
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=death_marker,
        home_marker=False,
        floor=False,
        floor_hugging=False,
        wall_layer=False,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=0,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _rule(actor: int, target: int, new_actor: int, new_target: int) -> TransitionRule:
    return TransitionRule(
        actor=actor,
        target=target,
        new_actor=new_actor,
        new_target=new_target,
        auto_decay_seconds=0,
        epoch_auto_decay=0,
        last_use_actor=False,
        last_use_target=False,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        move=0,
        desired_move_dist=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        actor_change_chance=1.0,
        target_change_chance=1.0,
        new_actor_no_change=-1,
        new_target_no_change=-1,
        source_kind="raw",
    )


def test_bug01_aoi_entity_culling_and_bug02_held_container_overflow(tmp_path: Path) -> None:
    """BUG-01: distant players culled from EntityDeltaBatch; BUG-02: held container overflows."""
    basket = _obj(10, "Basket", num_slots=2)
    broken = _obj(11, "BrokenBasket", num_slots=0)
    berry = _obj(20, "Berry")
    anvil = _obj(30, "Anvil")
    grave = _obj(87, "Grave", death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="file2-b1",
        objects={10: basket, 11: broken, 20: berry, 30: anvil, 87: grave},
        categories={},
        transitions=(_rule(10, 30, 11, 30),),
        ground_heat={0: 0.0},
    )
    worker = PersistenceWorker(tmp_path / "b1.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [100.0]
    try:
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        p1, _ = eng.spawn_player_session(1, "near_a")
        p2, _ = eng.spawn_player_session(2, "far_b")
        p2.x, p2.y = 500, 500  # Far outside p1's 3x3 chunk AOI
        eng.step_once()
        out = eng.step_once()
        p1_ents = [
            e.entity_id
            for raw in out.per_session_packets.get(1, ())
            if isinstance((m := decode_server_msg(raw)), EntityDeltaBatch)
            for e in m.entities
        ]
        assert p2.entity_id not in p1_ents

        # BUG-02: holding basket(10) with berry(20), using on anvil(30) turns into broken(11)
        # and drops berry(20) safely to ground instead of evaporating
        p1.held_object_id = 10
        p1.held_contained_ids = (20,)
        p1.held_contained_etas_ms = (0,)
        eng.schedule_tile_with_decay(1, 0, 30, now_ms=100_000)
        eng.enqueue_command(1, TileAction(seq=1, action="use", x=1, y=0))
        eng.step_once()
        assert p1.held_object_id == 11
        dropped = any(
            eng.grid.get_tile(x, y).object_id == 20 for x in range(-2, 3) for y in range(-2, 3)
        )
        assert dropped
    finally:
        worker.shutdown_and_flush()


def test_bug03_portal_ban_kicks_online_session_and_bug05_bug06_sqlite(tmp_path: Path) -> None:
    """BUG-03: portal ban kicks online player; BUG-05: index exists; BUG-06: critical queue lane."""
    grave = _obj(87, "Grave", death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="file2-b1-ban",
        objects={87: grave},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    db = tmp_path / "ban.sqlite"
    worker = PersistenceWorker(
        db, append_capacity=2, append_high_watermark=1, flush_interval_sec=5.0
    )
    persisted = worker.start()
    clk = [100.0]
    try:
        store = AccountStore()
        store.upsert_account("bad@example.com", "KEY1", soul_id="BADSOUL")
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
            account_store=store,
        )
        ent, _ = eng.spawn_player_session(
            1, "bad_player", soul_id="BADSOUL", account_email="bad@example.com"
        )
        import time

        deadline = time.monotonic() + 1.0
        while not worker.can_accept_event() and time.monotonic() < deadline:
            time.sleep(0.005)
        ctx = AdminRouteContext(
            account_store=store,
            persistence=worker,
            kick_account_fn=eng.queue_kick_account,
        )
        res = dispatch_internal_admin_route(
            "POST",
            "/internal/accounts/status",
            b'{"identifier":"bad@example.com","status":"banned"}',
            ctx,
        )
        assert res is not None
        status, _ = res
        assert status == 200
        out = eng.step_once()
        assert 1 in out.disconnect_session_ids
        assert eng.entities.get_by_entity_id(ent.entity_id) is None

        # BUG-06: critical event bypasses 2-item soft cap
        assert worker.enqueue_critical_event(AppendEvent("life_history", 1, b"a"))
        assert worker.enqueue_critical_event(AppendEvent("life_history", 2, b"b"))
        assert worker.enqueue_critical_event(AppendEvent("life_history", 3, b"c"))
    finally:
        worker.shutdown_and_flush()

    # BUG-05: verify composite index idx_append_events_type_seq exists in SQLite
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        idxs = [r[1] for r in conn.execute("PRAGMA index_list(append_events)").fetchall()]
        assert "idx_append_events_type_seq" in idxs
    finally:
        conn.close()


def test_bug09_stretch_bug10_age_bug11_portal_meta_bug12_single_lookup(tmp_path: Path) -> None:
    """BUG-09: preserve decay_time_stretch; BUG-10: /age updates max_food; BUG-11/12: portal."""
    from onelife_schema import AdminCommand, RoleLevel

    item = _obj(20, "Berry")
    grave = _obj(87, "Grave", death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="file2-b2",
        objects={20: item, 87: grave},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    db = tmp_path / "b2.sqlite"
    worker = PersistenceWorker(db, flush_interval_sec=0.05)
    persisted = worker.start()
    clk = [100.0]
    try:
        store = AccountStore()
        store.upsert_account("alice@example.com", "KEY1", soul_id="ALICE")
        eng = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
            account_store=store,
        )
        adm, _ = eng.spawn_player_session(1, "admin", role=RoleLevel.ADMIN)
        # BUG-09: pickup tile with stretch=0.5 and drop back preserves stretch=0.5
        from onelife_server.world.chunk_grid import TileState

        eng.grid.set_tile(1, 0, TileState(object_id=20, decay_time_stretch=0.5))
        eng.enqueue_command(1, TileAction(seq=1, action="pickup", x=1, y=0))
        eng.step_once()
        assert adm.held_decay_time_stretch == 0.5
        eng.enqueue_command(1, TileAction(seq=2, action="drop", x=1, y=0))
        eng.step_once()
        assert eng.grid.get_tile(1, 0).decay_time_stretch == 0.5

        # BUG-10: /age 58 clamps max_food and food immediately
        adm.food = 18
        eng.enqueue_command(1, AdminCommand(raw_command="/age 58"))
        eng.step_once()
        assert adm.max_food == 6 and adm.food <= 6

        # BUG-11 & BUG-12: portal_modules persists to world_meta & /internal/accounts/get works
        ctx = AdminRouteContext(account_store=store, persistence=worker)
        res_m = dispatch_internal_admin_route(
            "POST",
            "/internal/portal-modules",
            b'{"modules":[{"id":"news","title":"Notice","content":"Hi"}]}',
            ctx,
        )
        assert res_m is not None
        st_m, _ = res_m
        assert st_m == 200
        res_g = dispatch_internal_admin_route(
            "POST",
            "/internal/accounts/get",
            b'{"identifier":"alice@example.com"}',
            ctx,
        )
        assert res_g is not None
        st_g, resp_g = res_g
        assert st_g == 200 and resp_g["account"]["soulId"] == "ALICE"  # type: ignore[index]
    finally:
        worker.shutdown_and_flush()

    worker2 = PersistenceWorker(db, flush_interval_sec=5.0)
    worker2.start()
    try:
        assert "Notice" in worker2.load_world_meta().get("portal_modules", "")
    finally:
        worker2.shutdown_and_flush()
