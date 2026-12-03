"""Phase 2C-1.5 tests: soul age-18 gate, social pure core, thermodynamics, golden couple."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ChatEvent,
    ChunkDeltaBatch,
    DeathSummary,
    EntityDeltaBatch,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    SocialCommand,
    SocialInviteEvent,
    SocialUpdate,
    SoulAwaken,
    TileAction,
    decode_server_msg,
)
from onelife_server.core.physiology import step_physiology
from onelife_server.core.social import (
    BondPeerSnapshot,
    can_form_bond,
    compute_social_modifiers,
)
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
    evaluate_tick_commands,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.chunk_grid import TileState
from onelife_server.world.tick_engine import TickEngine


def _obj(oid: int, name: str, *, food_value: int = 0) -> ServerObjectDef:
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
        food_value=food_value,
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


def test_social_pure_core_modifiers_and_thermodynamics() -> None:
    """Verify 8-tile proximity cap (25%), >8 tile no-op, bro +8%, and lover temp_delta hunger."""
    assert can_form_bond({}, {}, "lover", 1, 2)[0]
    assert not can_form_bond({2: "lover"}, {}, "lover", 1, 3)[0]
    assert not can_form_bond({2: "bestie", 3: "bestie"}, {}, "bestie", 1, 4)[0]

    me = BondPeerSnapshot(entity_id=1, x=0, y=0, age=25.0, temperature=0.1)
    peers = {
        2: BondPeerSnapshot(entity_id=2, x=8, y=0, age=25.0, temperature=0.9),  # lover within 8
        3: BondPeerSnapshot(entity_id=3, x=0, y=8, age=25.0, temperature=0.5),  # bro within 8
        4: BondPeerSnapshot(entity_id=4, x=1, y=1, age=25.0, temperature=0.5),  # bestie
        5: BondPeerSnapshot(entity_id=5, x=2, y=2, age=25.0, temperature=0.5),  # family
        6: BondPeerSnapshot(entity_id=6, x=9, y=0, age=25.0, temperature=0.9),  # >8 tiles ignored
    }
    bonds = {2: "lover", 3: "bro", 4: "bestie", 5: "family", 6: "bestie"}
    mods = compute_social_modifiers(me, bonds, peers)
    assert mods.hunger_reduction == 0.25  # 4 nearby * 0.08 = 0.32 -> capped at 0.25
    assert mods.speed_bonus == 0.08
    assert mods.temp_delta > 0.0

    # Out-of-range (>8 tiles) yields zero modifiers
    far_mods = compute_social_modifiers(me, {6: "bestie"}, {6: peers[6]})
    assert far_mods.hunger_reduction == 0.0 and far_mods.speed_bonus == 0.0

    # Lover temp_delta warms cold player inside step_physiology BEFORE hunger multiplier
    cold_no_lover = step_physiology(
        age=25.0,
        food=18,
        yum_bonus=0,
        hunger_acc_sec=0.0,
        dt_sec=5.0,
        ground_heat=-1.0,
        nearby_heat=0.0,
        clothing_r=0.1,
        temp_delta=0.0,
    )
    warmed_by_lover = step_physiology(
        age=25.0,
        food=18,
        yum_bonus=0,
        hunger_acc_sec=0.0,
        dt_sec=5.0,
        ground_heat=-1.0,
        nearby_heat=0.0,
        clothing_r=0.1,
        temp_delta=mods.temp_delta,
    )
    assert warmed_by_lover.new_temperature > cold_no_lover.new_temperature
    assert warmed_by_lover.new_hunger_acc_sec < cold_no_lover.new_hunger_acc_sec


def test_soul_age_18_gate_awaken_and_i_am(tmp_path: Path) -> None:
    """Under 18 hides soul_id & blocks I AM; crossing 18 broadcasts SoulAwaken & allows I AM."""
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="soul",
        objects={},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    worker = PersistenceWorker(tmp_path / "soul.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [1000.0]
    try:
        engine = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        eve, _ = engine.spawn_player_session(1, "eve", soul_id="EveSoul")
        eve.is_eve = False
        eve.age = 17.5
        eve.food = 18
        assert eve.to_delta().soul_id is None

        engine.enqueue_command(1, SayChat(text="I AM NOVA"))
        b1 = engine.step_once()
        msgs1 = [decode_server_msg(r) for r in b1.per_session_packets.get(1, ())]
        assert any(isinstance(m, ChatEvent) and "18" in m.text for m in msgs1)
        assert eve.character_name == ""

        clk[0] = 1030.0
        b2 = engine.step_once()
        msgs2 = [decode_server_msg(r) for r in b2.per_session_packets.get(1, ())]
        assert any(isinstance(m, SoulAwaken) and m.soul_id == "EveSoul" for m in msgs2)
        assert eve.to_delta().soul_id == "EveSoul"

        engine.enqueue_command(1, SayChat(text="I AM NOVA"))
        engine.step_once()
        assert eve.character_name == "NOVA"
        assert eve.to_delta().name == "NOVA"
    finally:
        worker.shutdown_and_flush()


def test_social_golden_couple_unrel_clears_golden_and_death_history(tmp_path: Path) -> None:
    """Verify golden couple SocialUpdate, /unrel clearing _golden, death dissolve & history."""
    grave = msgspec.structs.replace(_obj(87, "Grave"), permanent=True, death_marker=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="social",
        objects={87: grave},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    db_path = tmp_path / "social.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    persisted = worker.start()
    clk = [1000.0]
    try:
        engine = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks=persisted,
            clock_fn=lambda: clk[0],
        )
        a, _ = engine.spawn_player_session(1, "alice", soul_id="SoulA")
        b, _ = engine.spawn_player_session(2, "bob", soul_id="SoulB")
        a.age, a.max_food, a.food = 50.0, 14, 14
        b.age, b.max_food, b.food = 50.0, 14, 14
        b.x, b.y = a.x + 1, a.y
        b.character_name = "bob"
        engine.step_once()

        # Invite expires after 31s
        engine.enqueue_command(1, SocialCommand(op="invite", bond_type=" LOVER ", target="bob"))
        b_inv = engine.step_once()
        assert any(
            isinstance(decode_server_msg(r), SocialInviteEvent)
            for r in b_inv.per_session_packets.get(2, ())
        )
        clk[0] = 1031.0
        engine.step_once()
        engine.enqueue_command(2, SocialCommand(op="accept"))
        engine.step_once()
        assert not engine.social.are_bonded(a.entity_id, b.entity_id)

        # Accept -> Golden Couple triggers SocialUpdate(is_golden_couple=True) on both sides
        engine.enqueue_command(1, SayChat(text="/invite lover bob"))
        engine.step_once()
        engine.enqueue_command(2, SayChat(text="/accept"))
        b_acc = engine.step_once()
        acc_msgs = [decode_server_msg(r) for r in b_acc.per_session_packets.get(1, ())]
        assert any(
            isinstance(m, SocialUpdate) and m.bonds and m.bonds[0].is_golden_couple
            for m in acc_msgs
        )

        # /unrel clears _golden; re-bonding as bestie must NOT inherit is_golden_couple=True
        engine.enqueue_command(1, SayChat(text="/unrel bob"))
        engine.step_once()
        engine.enqueue_command(1, SayChat(text="/invite bestie bob"))
        engine.step_once()
        engine.enqueue_command(2, SayChat(text="/accept"))
        b_re = engine.step_once()
        re_msgs = [decode_server_msg(r) for r in b_re.per_session_packets.get(1, ())]
        assert any(
            isinstance(m, SocialUpdate) and m.bonds and not m.bonds[0].is_golden_couple
            for m in re_msgs
        )

        # Starve A -> DeathSummary.active_bond_count == 1
        a.food = 1
        clk[0] = 1060.0
        b_death = engine.step_once()
        d_msgs = [decode_server_msg(r) for r in b_death.per_session_packets.get(1, ())]
        assert any(isinstance(m, DeathSummary) and m.active_bond_count == 1 for m in d_msgs)
        assert not engine.social.are_bonded(a.entity_id, b.entity_id)
    finally:
        worker.shutdown_and_flush()

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        types = {r[0] for r in conn.execute("SELECT event_type FROM append_events").fetchall()}
        assert {"relation_history", "life_history"}.issubset(types)
    finally:
        conn.close()


def test_micro_fixes_eat_clears_held_eta_and_tile_delta_metadata(tmp_path: Path) -> None:
    """Verify eat/feed clear held_decay_eta_ms and incremental TileDelta carries metadata_id."""
    berry = _obj(20, "Berry", food_value=4)
    box = msgspec.structs.replace(_obj(10, "Box"), num_slots=2, slot_size=1.0)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="micro",
        objects={10: box, 20: berry},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    p = PlayerSnapshot(
        entity_id=1, x=0, y=0, facing=0, held_object_id=20, held_decay_eta_ms=9999, food=5
    )
    d_eat = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="eat", x=0, y=0)),),
        players={1: p},
        tiles={(0, 0): TileSnapshot(0)},
        world_objects=bundle.objects,
        now_ms=1000,
    )
    assert d_eat.held_changes[0].new_held_decay_eta_ms == 0

    worker = PersistenceWorker(tmp_path / "meta.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    try:
        engine = TickEngine(world_bundle=bundle, persistence=worker, persisted_chunks=persisted)
        engine.grid.set_tile(1, 0, TileState(object_id=10, metadata_id=42))
        ent, _ = engine.spawn_player_session(1, "eve")
        ent.held_object_id = 20
        engine.step_once()
        engine.enqueue_command(1, TileAction(seq=1, action="put", x=1, y=0))
        b = engine.step_once()
        deltas = [
            td
            for r in b.per_session_packets.get(1, ())
            if isinstance(msg := decode_server_msg(r), ChunkDeltaBatch)
            for td in msg.tiles
            if (td.x, td.y) == (1, 0)
        ]
        assert deltas and deltas[0].metadata_id == 42
    finally:
        worker.shutdown_and_flush()


def test_mother_naming_you_are_updates_child_entity_delta_name(tmp_path: Path) -> None:
    """Eve and baby spawn unnamed (''); mother 'YOU ARE <NAME>' updates child EntityDelta.name."""
    female_body = _obj(19, "Female Body")
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="naming",
        objects={19: female_body},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    worker = PersistenceWorker(tmp_path / "naming.sqlite", flush_interval_sec=5.0)
    persisted = worker.start()
    try:
        engine = TickEngine(world_bundle=bundle, persistence=worker, persisted_chunks=persisted)
        mother, _ = engine.spawn_player_session(1, "mom@test.local", account_email="mom@test.local")
        mother.age = 20.0
        mother.food = 18
        assert mother.to_delta().name == ""

        baby, _ = engine.spawn_player_session(2, "baby@test.local", account_email="baby@test.local")
        assert baby.is_eve is False
        assert baby.mother_entity_id == mother.entity_id
        assert baby.to_delta().name == ""

        engine.enqueue_command(1, SayChat(text="YOU ARE ALICE"))
        b_name = engine.step_once()
        assert baby.character_name == "ALICE"
        assert baby.to_delta().name == "ALICE"
        ent_batches = [
            m
            for r in b_name.per_session_packets.get(2, ())
            if isinstance(m := decode_server_msg(r), EntityDeltaBatch)
        ]
        assert any(
            ed.entity_id == baby.entity_id and ed.name == "ALICE"
            for batch in ent_batches
            for ed in batch.entities
        )
    finally:
        worker.shutdown_and_flush()
