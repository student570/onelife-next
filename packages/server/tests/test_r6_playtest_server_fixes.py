"""Regression tests for R6 Wave 2 server network, mount, and admin audit fixes."""

from __future__ import annotations

from pathlib import Path

import anyio
import msgspec
import wsproto.events
from onelife_portal.pages_admin_scripts import ADMIN_SCRIPT
from onelife_schema import (
    AdminResponse,
    RoleLevel,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TileDelta,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.core.container_mount_ops import handle_dismount, handle_mount
from onelife_server.core.containers import can_mount_object
from onelife_server.core.step_types import (
    AuditEventDelta,
    MountChangedDelta,
    PlayerSnapshot,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.net.ws_gateway_conn import run_writer_loop
from onelife_server.persistence.sqlite_writer import AppendEvent
from onelife_server.world.admin_ops import ADMIN_COMMAND_HELP, handle_admin_command
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel
from structlog import get_logger
from wsproto.frame_protocol import CloseReason

_FALSE_FIELDS = (
    "permanent rideable blocks_walking slots_locked is_person person_no_spawn male "
    "death_marker home_marker floor floor_hugging wall_layer apocalypse_trigger "
    "monument_step monument_done monument_call var_is_numeral use_var_serial_numbers"
).split()
_ZERO_FIELDS = (
    "min_pickup_age left_blocking_radius right_blocking_radius heat_value "
    "food_value deadly_distance num_slots race become_use_target"
).split()
_ONE_FIELDS = (
    "contain_size speed_mult use_distance slot_size slot_time_stretch num_uses use_chance".split()
)
_ZERO_FLOAT_FIELDS = "vert_slot_rot map_chance r_value".split()


def _obj(oid: int, name: str, **ov: object) -> ServerObjectDef:
    base: dict[str, object] = {
        **dict.fromkeys(_FALSE_FIELDS, False),
        **dict.fromkeys(_ZERO_FIELDS, 0),
        **dict.fromkeys(_ONE_FIELDS, 1),
        **dict.fromkeys(_ZERO_FLOAT_FIELDS, 0.0),
        "id": oid,
        "raw_description": name,
        "base_name": name.split("#", 1)[0].strip(),
        "biomes": (0,),
        "max_pickup_age": -1,
        "containable": True,
        "held_in_hand": True,
        "clothing": "n",
    }
    base.update(ov)
    return msgspec.convert(base, ServerObjectDef)


def _setup_admin_world(
    tmp_path: Path,
) -> tuple[EntityTable, ChunkGrid, DecayTimingWheel, ServerWorldBundle, AccountStore]:
    entities = EntityTable()
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    wheel = DecayTimingWheel()
    bundle = ServerWorldBundle(
        schema_version=1,
        data_version=1,
        source_commit="test",
        objects={1: _obj(1, "Stone")},
        transitions=(),
        categories={},
        ground_heat={0: 0.5},
    )
    accounts = AccountStore(tmp_path / "accounts.tsv")
    return entities, grid, wheel, bundle, accounts


def test_r6_p0_1_writer_loop_drains_before_close_and_cancels_fast() -> None:
    """P0-1: writer loop waits >=0.15s before CloseConnection and exits fast on cancel."""

    async def _normal_close() -> tuple[list[tuple[wsproto.events.Event, float]], float]:
        send_s, recv_s = anyio.create_memory_object_stream[bytes](4)
        events: list[tuple[wsproto.events.Event, float]] = []
        scope = anyio.CancelScope()
        t0 = anyio.current_time()

        async def _ws_send(ev: wsproto.events.Event) -> None:
            events.append((ev, anyio.current_time() - t0))

        send_s.send_nowait(b"death_summary_frame")
        send_s.close()
        await run_writer_loop(recv_s, _ws_send, scope, get_logger("test_r6_ws"))
        return events, anyio.current_time() - t0

    events, total_elapsed = anyio.run(_normal_close)
    assert len(events) == 2
    msg_ev, msg_t = events[0]
    close_ev, close_t = events[1]
    assert msg_ev == wsproto.events.Message(data=b"death_summary_frame")
    assert isinstance(close_ev, wsproto.events.CloseConnection)
    assert close_ev.code == CloseReason.NORMAL_CLOSURE
    assert close_ev.reason == "session_ended"
    assert close_t - msg_t >= 0.14
    assert total_elapsed - close_t >= 0.04

    async def _fast_cancel() -> float:
        send_s, recv_s = anyio.create_memory_object_stream[bytes](4)
        scope = anyio.CancelScope()
        send_s.send_nowait(b"death_summary_frame")
        send_s.close()

        async def _ws_send(_ev: wsproto.events.Event) -> None:
            return None

        t0 = anyio.current_time()
        with anyio.move_on_after(0.03):
            await run_writer_loop(recv_s, _ws_send, scope, get_logger("test_r6_ws_cancel"))
        return anyio.current_time() - t0

    cancel_elapsed = anyio.run(_fast_cancel)
    assert cancel_elapsed < 0.1


def test_r6_p0_2_permanent_mount_ride_and_dismount() -> None:
    """P0-2: permanent=True valid mounts (horse/cart/truck) can mount & dismount cleanly."""
    horse = _obj(
        770, "Riding Horse", permanent=True, rideable=True, speed_mult=2.0, blocks_walking=True
    )
    cart = _obj(
        778,
        "Horse-Drawn Cart",
        permanent=True,
        rideable=True,
        speed_mult=2.0,
        blocks_walking=True,
        num_slots=4,
        slot_size=2.0,
    )
    crate = _obj(50, "Crate", containable=True, contain_size=1.0)
    blacklisted = _obj(
        4735, "Mosquito Smash Working", permanent=True, rideable=True, speed_mult=6.0
    )
    floor_ride = _obj(1596, "Stone Road", permanent=True, rideable=True, floor=True, speed_mult=1.5)
    zero_speed = _obj(2400, "Car (No Fuel)", permanent=True, rideable=True, speed_mult=0.0)
    edible_ride = _obj(
        401, "Edible Mount", permanent=True, rideable=True, speed_mult=2.0, food_value=5
    )
    pile_ride = _obj(402, "Pile of Corn", permanent=True, rideable=True, speed_mult=1.0)
    not_ride = _obj(4600, "Fence", permanent=True, rideable=False, speed_mult=1.0)

    assert can_mount_object(horse)
    assert can_mount_object(cart)
    assert not can_mount_object(horse, allow_permanent=False)
    assert not can_mount_object(blacklisted)
    assert not can_mount_object(floor_ride)
    assert not can_mount_object(zero_speed)
    assert not can_mount_object(edible_ride)
    assert not can_mount_object(pile_ride)
    assert not can_mount_object(not_ride)

    world_objects = {770: horse, 778: cart, 50: crate}
    p = PlayerSnapshot(1, 5, 5, 1, 0, age=20.0)
    local_players = {1: p}
    local_tiles = {
        (6, 5): TileSnapshot(
            object_id=778,
            contained_ids=(50,),
            contained_decay_etas_ms=(900_000,),
        )
    }
    tile_changes: list[TileChangedDelta] = []
    mount_changes: list[MountChangedDelta] = []
    audit_events: list[AuditEventDelta] = []

    mounted = handle_mount(
        msg=TileAction(seq=1, action="mount", x=6, y=5),
        p=p,
        coord=(6, 5),
        tile=local_tiles[(6, 5)],
        world_objects=world_objects,
        now_ms=10_000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=local_players,
        local_tiles=local_tiles,
        tile_changes=tile_changes,
        mount_changes=mount_changes,
        audit_events=audit_events,
    )
    assert mounted is True
    assert local_players[1].mounted_object_id == 778
    assert local_players[1].mounted_contained_ids == (50,)
    assert local_players[1].speed_mult == 2.0
    assert local_tiles[(6, 5)].object_id == 0

    # Dismount at player's own tile when mount blocks_walking -> places on adjacent open tile
    dismounted = handle_dismount(
        msg=TileAction(seq=2, action="dismount", x=5, y=5),
        p=local_players[1],
        coord=(5, 5),
        tile=local_tiles.get((5, 5), TileSnapshot(object_id=0)),
        world_objects=world_objects,
        now_ms=11_000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=local_players,
        local_tiles=local_tiles,
        tile_changes=tile_changes,
        mount_changes=mount_changes,
        audit_events=audit_events,
    )
    assert dismounted is True
    assert local_players[1].mounted_object_id == 0
    assert local_players[1].mounted_contained_ids == ()
    last_tc = tile_changes[-1]
    assert (last_tc.x, last_tc.y) != (5, 5)
    assert last_tc.new_object_id == 778
    assert last_tc.contained_ids == (50,)
    assert local_tiles[(last_tc.x, last_tc.y)].object_id == 778


def test_r6_p2_1_ingame_admin_audit_fields_and_portal_script_fallback(tmp_path: Path) -> None:
    """P2-1: in-game admin_audit includes action & actor; portal JS has ingame_cmd fallback."""
    entities, grid, wheel, bundle, accounts = _setup_admin_world(tmp_path)
    admin_with_email = entities.spawn_player(
        session_id=10,
        identifier="id_admin_email",
        role=RoleLevel.ADMIN,
        account_email="admin@example.com",
        x=0,
        y=0,
        age=20.0,
    )
    admin_no_email = entities.spawn_player(
        session_id=11,
        identifier="id_admin_local",
        role=RoleLevel.ADMIN,
        account_email="",
        x=1,
        y=0,
        age=20.0,
    )
    per_session: dict[int, list[bytes]] = {}
    append_events: list[AppendEvent] = []
    changed: dict[ChunkCoord, list[TileDelta]] = {}

    for actor in (admin_with_email, admin_no_email):
        handle_admin_command(
            actor,
            "/pos",
            entities=entities,
            grid=grid,
            timing_wheel=wheel,
            world_bundle=bundle,
            world_seed=1,
            schedule_tile_fn=lambda _x, _y, _o, _m: 0,
            account_store=accounts,
            now_ms=1000,
            per_session=per_session,
            append_events=append_events,
            changed_tiles_by_chunk=changed,
        )

    audits = [e for e in append_events if e.event_type == "admin_audit"]
    assert len(audits) == 2
    p1: dict[str, object] = msgspec.msgpack.decode(audits[0].payload, type=dict[str, object])
    p2: dict[str, object] = msgspec.msgpack.decode(audits[1].payload, type=dict[str, object])
    assert p1["action"] == "ingame_admin_cmd"
    assert p1["actor"] == "admin@example.com"
    assert p1["cmd"] == "/pos"
    assert p2["action"] == "ingame_admin_cmd"
    assert p2["actor"] == "id_admin_local"

    assert "const act = x.action || x.event_type || (x.cmd ? 'ingame_cmd' : '');" in ADMIN_SCRIPT


def test_r6_p2_2_admin_age_self_and_target_player(tmp_path: Path) -> None:
    """P2-2: /age supports both /age <years> and /age <player> <years> + help updated."""
    assert "/age [玩家] <年龄>" in ADMIN_COMMAND_HELP

    entities, grid, wheel, bundle, accounts = _setup_admin_world(tmp_path)
    admin = entities.spawn_player(
        session_id=10,
        identifier="id_admin",
        role=RoleLevel.ADMIN,
        x=0,
        y=0,
        age=20.0,
        character_name="AdminOne",
    )
    alice = entities.spawn_player(
        session_id=20,
        identifier="id_alice",
        role=RoleLevel.PLAYER,
        x=2,
        y=2,
        age=18.0,
        character_name="Alice Smith",
    )
    baby = entities.spawn_player(
        session_id=30,
        identifier="id_baby",
        role=RoleLevel.PLAYER,
        x=2,
        y=2,
        age=0.5,
        character_name="Baby",
    )
    alice.held_player_id = baby.entity_id
    baby.carried_by_entity_id = alice.entity_id
    alice.soul_awakened = True

    def _run(cmd: str) -> tuple[bool, AdminResponse]:
        per_session: dict[int, list[bytes]] = {}
        append_events: list[AppendEvent] = []
        changed: dict[ChunkCoord, list[TileDelta]] = {}
        dirty, _ = handle_admin_command(
            admin,
            cmd,
            entities=entities,
            grid=grid,
            timing_wheel=wheel,
            world_bundle=bundle,
            world_seed=1,
            schedule_tile_fn=lambda _x, _y, _o, _m: 0,
            account_store=accounts,
            now_ms=2000,
            per_session=per_session,
            append_events=append_events,
            changed_tiles_by_chunk=changed,
        )
        return dirty, msgspec.msgpack.decode(per_session[10][-1], type=AdminResponse)

    # 1. Self /age <years>
    dirty, resp = _run("/age 25")
    assert dirty and resp.ok
    assert admin.age == 25.0
    assert resp.text.startswith("Age set to 25.0")

    # 2. Target with space in name: /age Alice Smith 35
    dirty, resp = _run("/age Alice Smith 35")
    assert dirty and resp.ok
    assert alice.age == 35.0
    assert admin.age == 25.0
    assert "Age of Alice Smith set to 35.0" in resp.text

    # 3. Target by entity_id to < 3 drops carried baby & resets soul_awakened
    dirty, resp = _run(f"/age {alice.entity_id} 2")
    assert dirty and resp.ok
    assert alice.age == 2.0
    assert alice.held_player_id == 0
    assert baby.carried_by_entity_id == 0
    assert alice.soul_awakened is False

    # 4. Error cases
    dirty, resp = _run("/age")
    assert not dirty and not resp.ok and "Usage: /age [player] <years>" in resp.text

    dirty, resp = _run("/age Ghost 20")
    assert not dirty and not resp.ok and "Target not found" in resp.text

    dirty, resp = _run("/age Alice Smith notanumber")
    assert not dirty and not resp.ok and "Invalid age value" in resp.text

    dirty, resp = _run("/age Alice Smith 150")
    assert not dirty and not resp.ok and "[0, 120]" in resp.text
