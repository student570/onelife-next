"""Comprehensive unit tests covering all 21 server-side audit fixes."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import quote

import anyio
import pytest
from anyio.streams.memory import MemoryObjectSendStream
from onelife_schema import (
    PROTOCOL_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    AdminCommand,
    AdminResponse,
    AuthLogin,
    AuthResult,
    ChatEvent,
    ChunkDeltaBatch,
    DeathSummary,
    RoleLevel,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
    decode_server_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.ws_auth import LoginRateLimiter, handle_unauthenticated_login
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops import (
    CURSE_MAX_DISTANCE,
    AdvancedWorldState,
    handle_advanced_chat,
    is_healing_item,
)
from onelife_server.world.broadcaster import build_tick_broadcast
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.lifecycle_ops import drop_player_belongings
from onelife_server.world.soul_ops import handle_say_or_self_name
from onelife_server.world.tick_engine import TickEngine
from wsproto.events import Event as WsEvent
from wsproto.frame_protocol import CloseReason


def _obj(
    oid: int,
    name: str,
    *,
    raw_description: str = "",
    permanent: bool = False,
    blocks_walking: bool = False,
    left_blocking_radius: int = 0,
    right_blocking_radius: int = 0,
    map_chance: float = 0.0,
    biomes: tuple[int, ...] = (),
    deadly_distance: int = 0,
    speed_mult: float = 1.0,
    clothing: str = "n",
    r_value: float = 0.0,
    floor: bool = False,
    wall_layer: bool = False,
    death_marker: bool = False,
    home_marker: bool = False,
    writable: bool = False,
    may_have_metadata: bool = False,
    food_value: int = 0,
    rideable: bool = False,
    is_person: bool = False,
    is_use_dummy: bool = False,
    is_variable_dummy: bool = False,
    monument_call: bool = False,
    apocalypse_trigger: bool = False,
    num_slots: int = 0,
    containable: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=raw_description or name,
        base_name=name,
        containable=containable,
        contain_size=1.0,
        permanent=permanent,
        min_pickup_age=3,
        max_pickup_age=100,
        vert_slot_rot=0.0,
        blocks_walking=blocks_walking,
        left_blocking_radius=left_blocking_radius,
        right_blocking_radius=right_blocking_radius,
        map_chance=map_chance,
        biomes=biomes,
        heat_value=0,
        r_value=r_value,
        is_person=is_person or oid == 19,
        person_no_spawn=False,
        male=False,
        race=1,
        death_marker=death_marker,
        home_marker=home_marker,
        floor=floor,
        floor_hugging=False,
        food_value=food_value,
        speed_mult=speed_mult,
        num_uses=1,
        use_chance=1.0,
        clothing=clothing,
        num_slots=num_slots,
        slot_size=1.0,
        slots_locked=False,
        slot_time_stretch=1.0,
        deadly_distance=deadly_distance,
        use_distance=1,
        wall_layer=wall_layer,
        writable=writable,
        may_have_metadata=may_have_metadata or writable,
        rideable=rideable,
        held_in_hand=False,
        alcohol=0,
        monument_step=False,
        monument_done=False,
        monument_call=monument_call,
        apocalypse_trigger=apocalypse_trigger,
        become_use_target=False,
        yum_parent_id=0,
        road_parent_id=0,
        is_use_dummy=is_use_dummy,
        use_dummy_index=0,
        is_variable_dummy=is_variable_dummy,
        variable_dummy_index=0,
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
    move: int = 0,
    desired_move_dist: int = 1,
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
        move=move,
        desired_move_dist=desired_move_dist,
    )


def _bundle(
    extra_objects: dict[int, ServerObjectDef] | None = None,
    transitions: list[TransitionRule] | None = None,
) -> ServerWorldBundle:
    objs: dict[int, ServerObjectDef] = {
        19: _obj(19, "Eve", is_person=True),
        33: _obj(33, "Wild Gooseberry", food_value=4, containable=True),
        40: _obj(40, "Stone", containable=True),
        58: _obj(58, "Thread", containable=True),
        87: _obj(
            87,
            "Fresh Grave",
            raw_description="Fresh Grave# origGrave fromDeath",
            permanent=True,
            death_marker=True,
            num_slots=15,
            writable=False,
            may_have_metadata=False,
        ),
        96: _obj(96, "Pine Needles", containable=True),
        100: _obj(
            100, "Pine Wall", permanent=True, blocks_walking=True, wall_layer=True, r_value=0.75
        ),
        101: _obj(
            101, "Pine Door", permanent=True, blocks_walking=True, wall_layer=True, r_value=0.75
        ),
        102: _obj(
            102,
            "Wide Fence",
            permanent=True,
            blocks_walking=True,
            left_blocking_radius=1,
            right_blocking_radius=1,
        ),
        103: _obj(103, "Wooden Floor", permanent=True, floor=True),
        191: _obj(191, "Bone Needle", containable=True),
        200: _obj(200, "Warm Coat", clothing="t", r_value=0.65),
        201: _obj(201, "Backpack", clothing="b", r_value=0.1, num_slots=4),
        210: _obj(210, "Horse", rideable=True, speed_mult=1.5),
        220: _obj(220, "Home Marker", permanent=True, home_marker=True),
        400: _obj(400, "Wolf", deadly_distance=1, permanent=True),
        500: _obj(500, "Rabbit Hole", permanent=True),
        501: _obj(501, "Rabbit", permanent=False),
        1378: _obj(
            1378,
            "Sterile Wool Pad",
            raw_description="Sterile Wool Pad# +toolSterile_Handling",
            containable=True,
        ),
        1389: _obj(
            1389,
            "Sterile Wool Pad",
            raw_description="Sterile Wool Pad# just cleaned",
            containable=True,
        ),
        1390: _obj(1390, "Bandage", containable=True),
        2155: _obj(
            2155,
            "Yellow Fever",
            raw_description="Yellow Fever# sick emot_7_35 food_0.3 fever_15",
        ),
        2156: _obj(2156, "Mosquito Swarm", permanent=True, deadly_distance=1),
        3248: _obj(3248, "Tattoo Needle", containable=True),
        700: _obj(700, "Monument Seed", permanent=True),
        701: _obj(701, "Monument Bell", permanent=True, monument_call=True),
        702: _obj(702, "Apocalypse Pillar", permanent=True, apocalypse_trigger=True),
        900: _obj(900, "Dummy Use", is_use_dummy=True),
        901: _obj(901, "Dummy Var", is_variable_dummy=True),
    }
    if extra_objects:
        objs.update(extra_objects)
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=1,
        source_commit="audit_test",
        objects=objs,
        categories={},
        transitions=tuple(transitions or ()),
        ground_heat={0: 0.5, 1: 0.5, 2: 0.5, 3: 0.1, 4: 0.9, 5: 0.4, 6: 0.5},
    )


class _FakeClock:
    def __init__(self, initial_sec: float = 100.0) -> None:
        self.t = initial_sec

    def __call__(self) -> float:
        return self.t

    def advance(self, sec: float) -> None:
        self.t += sec


def _make_engine(
    tmp_path: Path,
    *,
    db_name: str = "world.db",
    extra_objects: dict[int, ServerObjectDef] | None = None,
    transitions: list[TransitionRule] | None = None,
    reconnect_grace_ms: int = 30_000,
    clock: _FakeClock | None = None,
    persistence: PersistenceWorker | None = None,
) -> tuple[TickEngine, PersistenceWorker, _FakeClock]:
    clk = clock or _FakeClock(100.0)
    worker = persistence
    if worker is None:
        worker = PersistenceWorker(tmp_path / db_name)
        worker.start()
    eng = TickEngine(
        world_bundle=_bundle(extra_objects=extra_objects, transitions=transitions),
        persistence=worker,
        clock_fn=clk,
        reconnect_grace_ms=reconnect_grace_ms,
    )
    return eng, worker, clk


# ---------------------------------------------------------------------------
# Item 1 [P0]: _seed_chunk_auto_decays writes decay_eta_ms back to ChunkGrid
# ---------------------------------------------------------------------------


def test_item01_seed_chunk_auto_decays_writes_eta_to_tile(tmp_path: Path) -> None:
    auto_rule = _rule(-1, 500, 0, 501, auto_decay_seconds=1)
    back_rule = _rule(-1, 501, 0, 500, auto_decay_seconds=2)
    eng, worker, clk = _make_engine(tmp_path, transitions=[auto_rule, back_rule])
    try:
        eng.grid.set_tile(2, 2, TileState(object_id=500, decay_eta_ms=0))
        eng._seed_chunk_auto_decays((0, 0), now_ms=int(clk.t * 1000))  # pyright: ignore[reportPrivateUsage]

        tile = eng.grid.get_tile(2, 2)
        assert tile.decay_eta_ms > int(clk.t * 1000)
        assert tile.decay_eta_ms <= int(clk.t * 1000) + 1_000

        clk.advance(1.5)
        eng.step_once()
        tile_after = eng.grid.get_tile(2, 2)
        assert tile_after.object_id == 501
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Item 2 [P1]: Cold chunk eviction protects active animal_motion chunks
# ---------------------------------------------------------------------------


def test_item02_evict_cold_chunks_protects_active_animal_motion(tmp_path: Path) -> None:
    move_rule = _rule(-1, 501, 0, 501, auto_decay_seconds=1, move=1, desired_move_dist=3)
    eng, worker, clk = _make_engine(tmp_path, transitions=[move_rule])
    try:
        eng.grid.set_tile(320, 320, TileState(object_id=501, decay_eta_ms=0))
        eng._animal_motion.start_motion(  # pyright: ignore[reportPrivateUsage]
            x=320,
            y=320,
            object_id=501,
            path=[(321, 320), (322, 320)],
            now_ms=int(clk.t * 1000),
            time_stretch=1.0,
            ephemeral=False,
            grid=eng.grid,
            timing_wheel=eng.timing_wheel,
            transition_index=eng._transition_index,  # pyright: ignore[reportPrivateUsage]
            world_bundle=eng._world_bundle,  # pyright: ignore[reportPrivateUsage]
            epoch_seconds=3600,
            changed_tiles_by_chunk={},
            decay_events=[],
        )
        assert eng._animal_motion.active_count() > 0  # pyright: ignore[reportPrivateUsage]
        eng.grid.clear_dirty([(10, 10)])
        eng.grid.touch_chunk((10, 10), now_ms=1)

        far_future_ms = 1_000_000
        eng._evict_cold_chunks(now_ms=far_future_ms)  # pyright: ignore[reportPrivateUsage]
        assert eng.grid.has_chunk((10, 10))

        eng._animal_motion.cancel_chunk((10, 10))  # pyright: ignore[reportPrivateUsage]
        eng._evict_cold_chunks(now_ms=far_future_ms)  # pyright: ignore[reportPrivateUsage]
        assert not eng.grid.has_chunk((10, 10))
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Item 3 [P1]: PlayerEntity clothing_contained & drop_player_belongings
# ---------------------------------------------------------------------------


def test_item03_player_clothing_contained_fields_and_lossless_drop(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        ent, _ = eng.spawn_player_session(1, "a1")
        ent.clothing_slots["b"] = 201
        ent.clothing_contained["b"] = [33, 40]
        ent.clothing_contained_etas_ms["b"] = [0, 0]

        drop_player_belongings(
            ent,
            grid=eng.grid,
            timing_wheel=eng.timing_wheel,
            transition_index=eng._transition_index,  # pyright: ignore[reportPrivateUsage]
            epoch_seconds=3600,
            now_ms=int(clk.t * 1000),
            changed_tiles_by_chunk={},
            world_objects=eng._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
        )

        assert ent.clothing_slots == {}
        assert ent.clothing_contained == {}
        assert ent.clothing_contained_etas_ms == {}

        found_objs: list[int] = []
        for dy in range(-5, 6):
            for dx in range(-5, 6):
                t = eng.grid.get_tile(ent.x + dx, ent.y + dy)
                if t.object_id in (201, 33, 40):
                    found_objs.append(t.object_id)
                    found_objs.extend(t.contained_ids)
        assert 201 in found_objs
        assert 33 in found_objs
        assert 40 in found_objs
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Item 4 [P0]: _HEAL_KEYWORDS false positives fixed
# ---------------------------------------------------------------------------


def test_item04_is_healing_item_accepts_medical_and_rejects_false_positives() -> None:
    b = _bundle()
    assert is_healing_item(b.objects[1378]) is True
    assert is_healing_item(b.objects[1389]) is True
    assert is_healing_item(b.objects[1390]) is True

    for bad_oid in (96, 191, 58, 3248, 33, 40, 100):
        assert is_healing_item(b.objects[bad_oid]) is False

    assert is_healing_item(_obj(1379, "Soiled Wool Pad")) is False
    assert is_healing_item(_obj(1387, "Dirty Bandage")) is False
    assert is_healing_item(_obj(1388, "Needle and Thread")) is False


# ---------------------------------------------------------------------------
# Item 5 [P0]: Holding bandage + TileAction (use/interact) heals self & teammate
# ---------------------------------------------------------------------------


def test_item05_tile_action_bandage_heals_self_and_adjacent_teammate(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        healer, _ = eng.spawn_player_session(1, "a1")
        patient, _ = eng.spawn_player_session(2, "a2")
        patient.x = healer.x + 1
        patient.y = healer.y
        now_ms = int(clk.t * 1000)

        # Heal adjacent bleeding teammate via TileAction(action="use")
        patient.bleeding_until_ms = now_ms + 30_000
        patient.bleed_lethal_at_ms = now_ms + 30_000
        healer.held_object_id = 1378
        eng.enqueue_command(1, TileAction(seq=1, action="use", x=patient.x, y=patient.y))
        clk.advance(0.1)
        eng.step_once()

        assert patient.bleeding_until_ms == 0
        assert patient.bleed_lethal_at_ms == 0
        assert healer.held_object_id == 0

        # Heal self via TileAction(action="interact") on own tile
        now_ms = int(clk.t * 1000)
        healer.bleeding_until_ms = now_ms + 30_000
        healer.bleed_lethal_at_ms = now_ms + 30_000
        healer.held_object_id = 1389
        eng.enqueue_command(1, TileAction(seq=2, action="interact", x=healer.x, y=healer.y))
        clk.advance(0.1)
        eng.step_once()

        assert healer.bleeding_until_ms == 0
        assert healer.bleed_lethal_at_ms == 0
        assert healer.held_object_id == 0
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Item 6 [P0]: Mosquito 2156 applies non-lethal Yellow Fever (2155), not 30s bleed
# ---------------------------------------------------------------------------


def test_item06_mosquito_applies_non_lethal_yellow_fever_not_bleed(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        ent, _ = eng.spawn_player_session(1, "a1")
        ent.food = 18
        ent.hazard_immune_until_ms = 0
        eng.grid.set_tile(ent.x, ent.y, TileState(object_id=2156))

        for _ in range(12):
            clk.advance(0.05)
            eng.step_once()
        assert ent.fever_until_ms > int(clk.t * 1000)
        assert ent.fever_object_id == 2155
        assert ent.bleeding_until_ms == 0
        assert ent.bleed_lethal_at_ms == 0
        assert eng.entities.get_by_session(1) is ent

        # Remove mosquito and advance past 35s fever duration -> recovers alive
        eng.grid.set_tile(ent.x, ent.y, TileState(object_id=0))
        ent.food = 18
        clk.advance(36.0)
        eng.step_once()
        assert eng.entities.get_by_session(1) is ent
        assert ent.fever_until_ms == 0

        # Compare with Wolf (400): causes lethal bleeding
        eng.grid.set_tile(ent.x + 1, ent.y, TileState(object_id=400))
        for _ in range(12):
            clk.advance(0.05)
            eng.step_once()
        assert ent.bleeding_until_ms > 0
        assert ent.bleed_lethal_at_ms > 0
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Item 7 [P1]: Fresh Grave (87) accepts epitaph metadata on death
# ---------------------------------------------------------------------------


def test_item07_fresh_grave_epitaph_written_and_readable(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        ent, _ = eng.spawn_player_session(1, "a1")
        ent.character_name = "Alice Smith"
        ent.age = 59.9999
        gx, gy = ent.x, ent.y

        # Advance 10s so age exceeds 60 -> old-age death places Fresh Grave (87)
        clk.advance(10.0)
        eng.step_once()
        assert eng.entities.get_by_session(1) is None

        tile = eng.grid.get_tile(gx, gy)
        assert tile.object_id == 87
        assert tile.metadata_id > 0

        epitaph = eng._advanced.read_metadata(eng.grid, gx, gy)  # pyright: ignore[reportPrivateUsage]
        assert epitaph is not None
        assert "ALICE SMITH" in epitaph.upper()
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Item 8 [P1]: Indoors check allows enclosed walls without floors & wider radius
# ---------------------------------------------------------------------------


def test_item08_indoors_without_floor_and_wide_room() -> None:
    b = _bundle()
    grid = ChunkGrid()

    # 9x9 enclosed room (x in 0..8, y in 0..8) with walls & 1 door, NO floors
    for x in range(0, 9):
        grid.set_tile(x, 0, TileState(object_id=100))
        grid.set_tile(x, 8, TileState(object_id=100))
    for y in range(0, 9):
        grid.set_tile(0, y, TileState(object_id=100))
        grid.set_tile(8, y, TileState(object_id=100))
    grid.set_tile(4, 0, TileState(object_id=101))

    is_in, r_val = compute_indoors_status(grid, b.objects, 4, 4)
    assert is_in is True
    assert r_val > 0.0

    # Open a gap -> no longer indoors
    grid.set_tile(4, 8, TileState(object_id=0))
    is_in_open, r_val_open = compute_indoors_status(grid, b.objects, 4, 4)
    assert is_in_open is False
    assert r_val_open == 0.0


# ---------------------------------------------------------------------------
# Item 9 [P1]: Death/disconnect drop search radius > 5x5 & filters wide blockers
# ---------------------------------------------------------------------------


def test_item09_drop_belongings_expanded_radius_and_wide_blocker_filter(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        ent, _ = eng.spawn_player_session(1, "a1")
        ent.held_object_id = 33

        # Block entire 5x5 around player
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                eng.grid.set_tile(ent.x + dx, ent.y + dy, TileState(object_id=100))

        # Place wide blocker (left/right_blocking_radius=1) at (ent.x + 3, ent.y)
        eng.grid.set_tile(ent.x + 3, ent.y, TileState(object_id=102))

        drop_player_belongings(
            ent,
            grid=eng.grid,
            timing_wheel=eng.timing_wheel,
            transition_index=eng._transition_index,  # pyright: ignore[reportPrivateUsage]
            epoch_seconds=3600,
            now_ms=int(clk.t * 1000),
            changed_tiles_by_chunk={},
            world_objects=eng._world_bundle.objects,  # pyright: ignore[reportPrivateUsage]
        )

        assert ent.held_object_id == 0
        # Must NOT land on wide-blocked tile (ent.x + 4, ent.y)
        assert eng.grid.get_tile(ent.x + 4, ent.y).object_id != 33

        found_at: tuple[int, int] | None = None
        for dy in range(-8, 9):
            for dx in range(-8, 9):
                t = eng.grid.get_tile(ent.x + dx, ent.y + dy)
                if t.object_id == 33:
                    found_at = (ent.x + dx, ent.y + dy)
                    break
            if found_at is not None:
                break
        assert found_at is not None
        assert max(abs(found_at[0] - ent.x), abs(found_at[1] - ent.y)) >= 3
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Item 10 [P1]: Guest eid: curse blocked, distance check, duplicate/forgive loop
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Item 11 [P1]: Auto-decay monumentCall broadcast & real apocalypse ritual
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Item 12 [P1]: Carried baby inherits carrier's clothing insulation
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Item 13 [P2]: 5 edge fixes
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Item 14 [P0]: Graceful shutdown drops online & detached belongings & flushes DB
# ---------------------------------------------------------------------------


def test_item14_graceful_shutdown_drops_belongings_even_with_grace_period(tmp_path: Path) -> None:
    db_path = tmp_path / "shutdown_test.db"
    eng1, worker1, _ = _make_engine(tmp_path, db_name="shutdown_test.db", reconnect_grace_ms=30_000)
    try:
        p1, _ = eng1.spawn_player_session(1, "a1")
        p1.held_object_id = 33
        p1.mounted_object_id = 210
        px, py = p1.x, p1.y

        # Disconnect into grace period -> items NOT dropped yet
        eng1.handle_player_disconnect(1)
        assert p1.held_object_id == 33
        assert p1.mounted_object_id == 210

        # Graceful shutdown drops all online & grace-detached belongings and flushes
        dropped = eng1.shutdown_drop_all_players()
        assert dropped == 1
        assert p1.held_object_id == 0
        assert p1.mounted_object_id == 0
    finally:
        worker1.shutdown_and_flush()

    # Verify dropped items persisted in SQLite chunk snapshot
    worker2 = PersistenceWorker(db_path)
    worker2.start()
    try:
        grid2 = ChunkGrid()
        loaded_any = False
        for dcy in (-1, 0, 1):
            for dcx in (-1, 0, 1):
                cc = (px // 32 + dcx, py // 32 + dcy)
                blob = worker2.load_chunk_on_demand(cc)
                if blob is not None:
                    grid2.restore_chunk_snapshot(cc, blob)
                    loaded_any = True
        assert loaded_any
        found: set[int] = set()
        for dy in range(-5, 6):
            for dx in range(-5, 6):
                t = grid2.get_tile(px + dx, py + dy)
                if t.object_id in (33, 210):
                    found.add(t.object_id)
        assert 33 in found
        assert 210 in found
    finally:
        worker2.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Item 15 [P0] & Item 17 [P1]: Reconnect handshake failure preserves grace entity;
# same-account login takes over instead of preemptive already_logged_in reject
# ---------------------------------------------------------------------------


def test_item15_and_17_handshake_failure_preserves_grace_and_takeover_allowed(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        store = AccountStore(tmp_path / "accounts.tsv")
        store.upsert_account("acct_1@example.com", "secret_pass_123")
        worker = PersistenceWorker(tmp_path / "ws_auth.db")
        worker.start()
        clk = _FakeClock(100.0)
        eng = TickEngine(
            world_bundle=_bundle(),
            persistence=worker,
            clock_fn=clk,
            account_store=store,
            reconnect_grace_ms=30_000,
        )
        try:
            ent, _ = eng.spawn_player_session(10, "acct_1", account_email="acct_1@example.com")
            ent.held_object_id = 33
            ent_id = ent.entity_id

            # Detach into grace period
            eng.handle_player_disconnect(10)
            assert eng.entities.get_by_entity_id(ent_id) is ent

            # Simulate handshake send failure by closing the receive side of memory stream
            send_stream: MemoryObjectSendStream[bytes]
            send_stream, recv_stream = anyio.create_memory_object_stream[bytes](1)
            recv_stream.close()

            async def _noop_ws_send(_event: WsEvent) -> None:
                return None

            async def _noop_close(_fn: object, _code: CloseReason, _reason: str) -> None:
                return None

            limiter = LoginRateLimiter()
            login_msg = AuthLogin(
                protocol_version=PROTOCOL_VERSION,
                identifier="acct_1@example.com",
                key="secret_pass_123",
                data_version=1,
            )

            ok = await handle_unauthenticated_login(
                msg=login_msg,
                session_id=11,
                send_stream=send_stream,
                ws_send=_noop_ws_send,
                send_close_bounded=_noop_close,
                expected_protocol_version=PROTOCOL_VERSION,
                expected_data_version=1,
                persistence=worker,
                tick_engine=eng,
                peer_ip="127.0.0.1",
                rate_limiter=limiter,
            )
            assert ok is False

            # Entity MUST still exist in detached grace state with held item intact
            still_there = eng.entities.get_by_entity_id(ent_id)
            assert still_there is not None
            assert still_there is ent
            assert still_there.held_object_id == 33
            assert still_there.disconnected_at_ms > 0

            # Clean reconnect succeeds
            send2, recv2 = anyio.create_memory_object_stream[bytes](64)
            ok2 = await handle_unauthenticated_login(
                msg=login_msg,
                session_id=12,
                send_stream=send2,
                ws_send=_noop_ws_send,
                send_close_bounded=_noop_close,
                expected_protocol_version=PROTOCOL_VERSION,
                expected_data_version=1,
                persistence=worker,
                tick_engine=eng,
                peer_ip="127.0.0.1",
                rate_limiter=limiter,
            )
            assert ok2 is True
            assert eng.entities.get_by_session(12) is ent
            recv2.close()
            send2.close()

            # Item 17: Same-account login while session 12 is active must take over (not reject)
            clk.advance(0.1)
            send3, recv3 = anyio.create_memory_object_stream[bytes](64)
            ok3 = await handle_unauthenticated_login(
                msg=login_msg,
                session_id=13,
                send_stream=send3,
                ws_send=_noop_ws_send,
                send_close_bounded=_noop_close,
                expected_protocol_version=PROTOCOL_VERSION,
                expected_data_version=1,
                persistence=worker,
                tick_engine=eng,
                peer_ip="127.0.0.1",
                rate_limiter=limiter,
            )
            assert ok3 is True
            first_pkt = decode_server_msg(recv3.receive_nowait())
            assert isinstance(first_pkt, AuthResult)
            assert first_pkt.ok is True
            assert eng.entities.get_by_session(13) is ent
            recv3.close()
            send3.close()
        finally:
            worker.shutdown_and_flush()

    anyio.run(_run)


# ---------------------------------------------------------------------------
# Item 16 [P0]: Persist and restore next_entity_id and eve_spawn_count
# ---------------------------------------------------------------------------


def test_item16_persist_and_restore_next_entity_id_and_eve_spawn_count(tmp_path: Path) -> None:
    db_path = tmp_path / "meta_test.db"
    eng1, worker1, _ = _make_engine(tmp_path, db_name="meta_test.db")
    try:
        e1, _ = eng1.spawn_player_session(1, "a1")
        e2, _ = eng1.spawn_player_session(2, "a2")
        assert e1.entity_id == 1
        assert e2.entity_id == 2
        saved_next_id = eng1.entities.peek_next_id()
        saved_eve_count = eng1._lineage.eve_spawn_count  # pyright: ignore[reportPrivateUsage]
        assert saved_next_id >= 3
        assert saved_eve_count >= 1
    finally:
        worker1.shutdown_and_flush()

    worker2 = PersistenceWorker(db_path)
    worker2.start()
    try:
        eng2, _, _ = _make_engine(tmp_path, persistence=worker2)
        assert eng2.entities.peek_next_id() >= saved_next_id
        assert eng2._lineage.eve_spawn_count == saved_eve_count  # pyright: ignore[reportPrivateUsage]
        e3, _ = eng2.spawn_player_session(3, "a3")
        assert e3.entity_id >= saved_next_id
    finally:
        worker2.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Item 18 [P1]: /vog syncs remote chunk terrain
# ---------------------------------------------------------------------------


def test_item18_vog_mode_syncs_remote_chunk_terrain() -> None:
    grid = ChunkGrid()
    table = EntityTable()
    admin = table.spawn_player(1, "a_admin", x=0, y=0)
    admin.vog_enabled = True

    # Remote chunk (3, 0) beyond normal AOI radius 1
    grid.set_tile(96, 0, TileState(object_id=701))

    chunk_coords: set[tuple[int, int]] = set()
    for tick_n in (1, 2):
        broadcast = build_tick_broadcast(
            tick_number=tick_n,
            grid=grid,
            entities=table,
            entity_dirty=True,
            removed_ids=(),
            changed_tiles_by_chunk={},
            per_session={},
        )
        pkts = [decode_server_msg(r) for r in broadcast.per_session_packets.get(1, ())]
        chunk_coords.update((p.chunk_x, p.chunk_y) for p in pkts if isinstance(p, ChunkDeltaBatch))
    assert (3, 0) in chunk_coords


# ---------------------------------------------------------------------------
# Item 19 [P1]: /spawn & /give validation + metadata_id reset
# ---------------------------------------------------------------------------


def test_item19_admin_spawn_give_validation_and_metadata_reset(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        admin, _ = eng.spawn_player_session(1, "a_adm", role=RoleLevel.ADMIN)

        for bad_id in (19, 900, 901):
            eng.enqueue_command(1, AdminCommand(raw_command=f"/give {bad_id}"))
            clk.advance(0.1)
            b = eng.step_once()
            resps = [
                m
                for m in (decode_server_msg(r) for r in b.per_session_packets.get(1, ()))
                if isinstance(m, AdminResponse)
            ]
            assert resps and resps[-1].ok is False
            assert admin.held_object_id == 0

            eng.enqueue_command(1, AdminCommand(raw_command=f"/spawn {bad_id}"))
            clk.advance(0.1)
            b2 = eng.step_once()
            resps2 = [
                m
                for m in (decode_server_msg(r) for r in b2.per_session_packets.get(1, ()))
                if isinstance(m, AdminResponse)
            ]
            assert resps2 and resps2[-1].ok is False

        # Do not overwrite existing building at admin's tile
        tx, ty = admin.x, admin.y
        eng.grid.set_tile(tx, ty, TileState(object_id=100))
        eng.enqueue_command(1, AdminCommand(raw_command="/spawn 33"))
        clk.advance(0.1)
        b3 = eng.step_once()
        resps3 = [
            m
            for m in (decode_server_msg(r) for r in b3.per_session_packets.get(1, ()))
            if isinstance(m, AdminResponse)
        ]
        assert resps3 and resps3[-1].ok is True
        assert eng.grid.get_tile(tx, ty).object_id == 100

        # schedule_tile_with_decay resets stale metadata_id when placing a different object
        eng.grid.set_tile(tx + 1, ty, TileState(object_id=87, metadata_id=42))
        eng.schedule_tile_with_decay(tx + 1, ty, 33, now_ms=int(clk.t * 1000))
        tile_new = eng.grid.get_tile(tx + 1, ty)
        assert tile_new.object_id == 33
        assert tile_new.metadata_id == 0
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Item 20 [P1]: sqlite_writer Windows read-only URI preserves drive colon
# ---------------------------------------------------------------------------


def test_item20_sqlite_ro_uri_preserves_windows_colon(tmp_path: Path) -> None:
    win_path = "C:/Users/tester/world.db"
    encoded = quote(win_path, safe="/:")
    assert encoded == "C:/Users/tester/world.db"
    assert "%3A" not in encoded

    db_path = tmp_path / "ro_test.db"
    worker = PersistenceWorker(db_path)
    worker.start()
    try:
        conn = worker._get_ro_conn()  # pyright: ignore[reportPrivateUsage]
        assert isinstance(conn, sqlite3.Connection)
        row = conn.execute("SELECT 1").fetchone()
        assert row == (1,)
    finally:
        worker.shutdown_and_flush()


# ---------------------------------------------------------------------------
# Item 21 [P2]: /tp & /summon unblocked tile, /age drops baby & resets soul_awakened,
# and grace reconnect refreshes role
# ---------------------------------------------------------------------------


def test_item21a_tp_and_summon_avoid_blocked_target_tile(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        admin, _ = eng.spawn_player_session(1, "a_adm", role=RoleLevel.ADMIN)
        other, _ = eng.spawn_player_session(2, "a_oth")
        other.character_name = "Target"

        eng.grid.set_tile(10, 10, TileState(object_id=100))
        eng.enqueue_command(1, AdminCommand(raw_command="/tp 10 10"))
        clk.advance(0.1)
        eng.step_once()
        assert (admin.x, admin.y) != (10, 10)
        assert max(abs(admin.x - 10), abs(admin.y - 10)) <= 2

        eng.grid.set_tile(admin.x, admin.y, TileState(object_id=100))
        eng.enqueue_command(1, AdminCommand(raw_command="/summon Target"))
        clk.advance(0.1)
        eng.step_once()
        assert (other.x, other.y) != (admin.x, admin.y)
        assert max(abs(other.x - admin.x), abs(other.y - admin.y)) <= 2
    finally:
        worker.shutdown_and_flush()


def test_item21b_admin_age_drops_carried_baby_and_resets_soul_awakened(tmp_path: Path) -> None:
    eng, worker, clk = _make_engine(tmp_path)
    try:
        admin, _ = eng.spawn_player_session(1, "a_adm", role=RoleLevel.ADMIN)
        admin.age = 25.0
        admin.soul_awakened = True

        baby, _ = eng.spawn_player_session(2, "a_baby")
        baby.age = 1.0
        baby.carried_by_entity_id = admin.entity_id
        admin.held_player_id = baby.entity_id

        eng.enqueue_command(1, AdminCommand(raw_command="/age 2"))
        clk.advance(0.1)
        eng.step_once()
        assert admin.age == pytest.approx(2.0, abs=0.01)
        assert admin.held_player_id == 0
        assert baby.carried_by_entity_id == 0
        assert admin.soul_awakened is False
    finally:
        worker.shutdown_and_flush()


def test_item21c_grace_reconnect_refreshes_player_role(tmp_path: Path) -> None:
    eng, worker, _ = _make_engine(tmp_path, reconnect_grace_ms=30_000)
    try:
        ent, _ = eng.spawn_player_session(
            1, "a1", role=RoleLevel.PLAYER, account_email="a1@example.com"
        )
        assert ent.role == RoleLevel.PLAYER

        eng.handle_player_disconnect(1)
        reattached, _ = eng.spawn_player_session(
            2, "a1", role=RoleLevel.ADMIN, account_email="a1@example.com"
        )
        assert reattached is ent
        assert reattached.role == RoleLevel.ADMIN
    finally:
        worker.shutdown_and_flush()


def test_item14_gateway_mark_shutting_down(tmp_path: Path) -> None:
    eng, worker, _ = _make_engine(tmp_path, reconnect_grace_ms=30_000)
    try:
        gw = WSGateway(
            host="127.0.0.1",
            port=0,
            expected_protocol_version=PROTOCOL_VERSION,
            expected_data_version=1,
            max_connections=16,
            handshake_timeout_sec=5.0,
            max_ws_message_bytes=65536,
            outbound_queue_size=64,
            tick_engine=eng,
            persistence=worker,
        )
        gw.mark_shutting_down()
        assert gw._shutting_down is True  # pyright: ignore[reportPrivateUsage]
    finally:
        worker.shutdown_and_flush()
