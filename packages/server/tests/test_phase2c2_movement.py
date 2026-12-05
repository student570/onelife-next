"""Phase 2C-2 tests: movement speed_mult + bro +8% rate limiting and lightweight fixes."""

from __future__ import annotations

from pathlib import Path

import anyio
import pytest
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    PlayerMove,
    RoleLevel,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.core.movement import (
    BASE_MOVE_SPEED_TPS,
    compute_effective_speed_mult,
    compute_effective_speed_tps,
    validate_player_move,
)
from onelife_server.net.ws_auth import handle_unauthenticated_login
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickEngine


def _make_obj(oid: int, name: str, *, speed_mult: float = 1.0) -> ServerObjectDef:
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
        speed_mult=speed_mult,
        clothing="n",
        deadly_distance=0,
        use_distance=1,
        num_slots=0,
        slot_size=0.0,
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
        become_use_target=-1,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def _bundle() -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=1,
        source_commit="test-2c2",
        objects={19: _make_obj(19, "Player"), 500: _make_obj(500, "Horse Cart", speed_mult=1.5)},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )


def test_movement_pure_speed_and_rate_limiting() -> None:
    assert compute_effective_speed_mult(1.0, 0.08) == pytest.approx(1.08)
    assert compute_effective_speed_tps(1.5, 0.08) == pytest.approx(BASE_MOVE_SPEED_TPS * 1.5 * 1.08)

    # Legal step within initial burst
    ok = validate_player_move(
        cur_x=0,
        cur_y=0,
        cur_facing=1,
        target_x=4,
        target_y=0,
        now_ms=1000,
    )
    assert ok.allowed is True
    assert (ok.new_x, ok.new_y) == (4, 0)

    # Overspeed teleport immediately after consuming budget -> rejected
    bad = validate_player_move(
        cur_x=ok.new_x,
        cur_y=ok.new_y,
        cur_facing=ok.new_facing,
        target_x=30,
        target_y=0,
        now_ms=1050,
        last_move_ms=ok.new_last_move_ms,
        move_budget_tiles=ok.new_budget_tiles,
    )
    assert bad.allowed is False
    assert (bad.new_x, bad.new_y) == (4, 0)


def test_tick_engine_bro_speed_bonus_and_account_email_sanitization(tmp_path: Path) -> None:
    tsv_path = tmp_path / "accounts.tsv"
    store = AccountStore(tsv_path=tsv_path, require_local_auth=True)
    store.upsert_account("alice_legacy@example.com", "KEY1", role=RoleLevel.PLAYER, soul_id=None)
    store.bind_soul_id("alice_legacy@example.com", "甲魂")
    # Verify upsert_account and bind_soul_id both wrote back to TSV
    reloaded = AccountStore(tsv_path=tsv_path, require_local_auth=True)
    rec = reloaded.get_by_identifier("alice_legacy@example.com")
    assert rec is not None and rec.soul_id == "甲魂"

    worker = PersistenceWorker(tmp_path / "move.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clock = [100.0]
    try:
        engine = TickEngine(
            world_bundle=_bundle(),
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clock[0],
            account_store=store,
        )
        ent_a, _ = engine.spawn_player_session(
            1, "alice_legacy", soul_id="甲魂", account_email="alice_legacy"
        )
        # account_email without '@' is still sanitized from public display name
        assert ent_a.identifier == "PLAYER_1"

        ent_b, _ = engine.spawn_player_session(2, "bob")
        # Form bro bond between ent_a and ent_b
        engine.enqueue_command(
            1, SocialCommand(op="invite", target=str(ent_b.entity_id), bond_type="bro")
        )
        engine.step_once()
        engine.enqueue_command(2, SocialCommand(op="accept"))
        engine.step_once()

        # Drain initial burst to 0, then advance 1.0s -> bro (+8%) allows 4.32 tiles
        ent_a.last_move_ms = int(clock[0] * 1000)
        ent_a.move_budget_tiles = 0.0
        clock[0] += 1.0
        engine.enqueue_command(1, PlayerMove(seq=2, target_x=4, target_y=0))
        engine.step_once()
        assert ent_a.x == 4
        assert ent_a.move_budget_tiles == pytest.approx(0.32, abs=1e-4)

        # Teleport attempt -> rejected
        engine.enqueue_command(1, PlayerMove(seq=3, target_x=50, target_y=0))
        engine.step_once()
        assert ent_a.x == 4
    finally:
        worker.shutdown_and_flush()


def test_ws_auth_cleans_up_orphan_entity_on_send_failure(tmp_path: Path) -> None:
    worker = PersistenceWorker(tmp_path / "orphan.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    try:
        engine = TickEngine(
            world_bundle=_bundle(),
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: 100.0,
        )

        async def _run() -> None:
            from onelife_schema import AuthLogin

            send_stream, recv_stream = anyio.create_memory_object_stream[bytes](16)
            recv_stream.close()  # Force ClosedResourceError on send_nowait

            async def _noop_send(_ev: object) -> None:
                return None

            async def _noop_close(_fn: object, _reason: object, _msg: str) -> None:
                return None

            ok = await handle_unauthenticated_login(
                msg=AuthLogin(protocol_version=1, data_version=1, identifier="ghost", key=""),
                session_id=77,
                send_stream=send_stream,
                ws_send=_noop_send,  # type: ignore[arg-type]
                send_close_bounded=_noop_close,  # type: ignore[arg-type]
                expected_protocol_version=1,
                expected_data_version=1,
                persistence=worker,
                tick_engine=engine,
            )
            assert ok is False
            assert engine.entities.get_by_session(77) is None

        anyio.run(_run)
    finally:
        worker.shutdown_and_flush()
