"""Concurrency & disconnect cleanup tests for TickEngine (TEST-12.5)."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
    SocialInviteEvent,
    TileAction,
    decode_server_msg,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import TileState
from onelife_server.world.tick_engine import TickEngine


def _make_obj(oid: int, name: str, *, is_person: bool = False) -> ServerObjectDef:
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
        held_in_hand=not is_person,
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
        slot_size=0.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=is_person,
        race=1 if is_person else 0,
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


def _make_engine(tmp_path: Path) -> tuple[TickEngine, PersistenceWorker, list[float]]:
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="test_concurrency",
        objects={
            19: _make_obj(19, "Female001", is_person=True),
            33: _make_obj(33, "Stone"),
        },
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    now = [1000.0]
    worker = PersistenceWorker(tmp_path / "world.sqlite", flush_interval_sec=0.5)
    worker.start()
    engine = TickEngine(
        world_bundle=bundle,
        persistence=worker,
        clock_fn=lambda: now[0],
        reconnect_grace_ms=0,
    )
    return engine, worker, now


def test_two_players_same_tick_pickup_contention_no_duplication(tmp_path: Path) -> None:
    """Two players picking up the same tile item in one tick must never duplicate it."""
    engine, worker, now = _make_engine(tmp_path)
    try:
        p1, _ = engine.spawn_player_session(1, "p1@test.local")
        p2, _ = engine.spawn_player_session(2, "p2@test.local")
        p1.age = 20.0
        p2.age = 20.0
        p1.x, p1.y = 10, 10
        p2.x, p2.y = 12, 10
        p1.held_object_id = 0
        p2.held_object_id = 0

        # Place a single Stone at (11, 10) adjacent to both players
        engine.grid.ensure_chunk((0, 0))
        engine.grid.set_tile(11, 10, TileState(object_id=33))

        # Both players submit pickup on the exact same tick
        assert engine.enqueue_command(1, TileAction(seq=1, action="pickup", x=11, y=10))
        assert engine.enqueue_command(2, TileAction(seq=1, action="pickup", x=11, y=10))

        now[0] += 0.1
        engine.step_once()

        held = [p1.held_object_id, p2.held_object_id]
        assert held.count(33) == 1, f"Expected exactly 1 player to win the Stone, got {held}"
        assert held.count(0) == 1, f"Expected loser to still hold 0, got {held}"
        tile = engine.grid.get_tile(11, 10)
        assert tile is None or tile.object_id == 0, "Tile must be empty after pickup"
    finally:
        worker.shutdown_and_flush()


def test_social_invite_and_bond_cleanup_on_disconnect(tmp_path: Path) -> None:
    """Disconnecting inviter clears pending invite; disconnecting partner dissolves bond."""
    engine, worker, now = _make_engine(tmp_path)
    try:
        p1, _ = engine.spawn_player_session(10, "inviter@test.local")
        p2, _ = engine.spawn_player_session(20, "target@test.local")
        p1.age = 20.0
        p2.age = 20.0
        p1.x, p1.y = 5, 5
        p2.x, p2.y = 6, 5

        # 1. Inviter sends invite to target
        assert engine.enqueue_command(
            10, SocialCommand(op="invite", bond_type="lover", target=str(p2.entity_id))
        )
        now[0] += 0.1
        bc1 = engine.step_once()
        p2_msgs = [decode_server_msg(raw) for raw in bc1.per_session_packets.get(20, [])]
        assert any(isinstance(m, SocialInviteEvent) for m in p2_msgs), (
            f"Target must receive SocialInviteEvent, got {p2_msgs}"
        )

        # 2. Inviter disconnects before target accepts
        engine.handle_player_disconnect(10)
        now[0] += 0.1
        engine.step_once()

        # 3. Target attempts to accept stale invite -> must form 0 bonds
        assert engine.enqueue_command(20, SocialCommand(op="accept", bond_type="", target=""))
        now[0] += 0.1
        engine.step_once()
        assert engine.social.bond_count(p2.entity_id) == 0
        assert engine.social.bond_count(p1.entity_id) == 0

        # 4. Form a real bond with a new player p3, then disconnect p3 -> bond must dissolve
        p3, _ = engine.spawn_player_session(30, "partner@test.local")
        p3.age = 20.0
        p3.x, p3.y = 5, 5
        assert engine.enqueue_command(
            30, SocialCommand(op="invite", bond_type="bro", target=str(p2.entity_id))
        )
        now[0] += 0.1
        engine.step_once()
        assert engine.enqueue_command(20, SocialCommand(op="accept", bond_type="", target=""))
        now[0] += 0.1
        engine.step_once()
        assert engine.social.are_bonded(p2.entity_id, p3.entity_id)

        engine.handle_player_disconnect(30)
        now[0] += 0.1
        engine.step_once()
        assert not engine.social.are_bonded(p2.entity_id, p3.entity_id)
        assert engine.social.bond_count(p2.entity_id) == 0
    finally:
        worker.shutdown_and_flush()
