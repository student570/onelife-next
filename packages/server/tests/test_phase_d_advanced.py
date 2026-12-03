"""Phase D tests: indoors BFS, animal move AI, curses, writable metadata, leadership, hazards."""

from __future__ import annotations

import random
from pathlib import Path

import msgspec
from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ChatEvent,
    SayChat,
    ServerObjectDef,
    ServerWorldBundle,
    TransitionRule,
    decode_server_msg,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.advanced_ops import AdvancedWorldState, compute_animal_step
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.indoors_ops import compute_indoors_status
from onelife_server.world.tick_engine import TickEngine


def _obj(
    oid: int,
    name: str,
    *,
    r_value: float = 0.0,
    wall_layer: bool = False,
    floor: bool = False,
    deadly_distance: int = 0,
    permanent: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=permanent,
        min_pickup_age=3,
        max_pickup_age=-1,
        containable=True,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=True,
        rideable=False,
        blocks_walking=wall_layer,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=r_value,
        food_value=0,
        speed_mult=1.0,
        clothing="n",
        deadly_distance=deadly_distance,
        use_distance=1,
        num_slots=0,
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=(oid == 19),
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=False,
        home_marker=False,
        floor=floor,
        floor_hugging=False,
        wall_layer=wall_layer,
        apocalypse_trigger=False,
        monument_step=False,
        monument_done=False,
        monument_call=False,
        become_use_target=-1,
        var_is_numeral=False,
        use_var_serial_numbers=False,
    )


def test_indoors_bfs_enclosed_vs_open() -> None:
    objs = {
        1: _obj(1, "Wall", r_value=0.8, wall_layer=True),
        2: _obj(2, "Floor", r_value=0.5, floor=True),
    }
    grid = ChunkGrid()
    # 3x3 room centered at (0, 0): floor everywhere in [-1..1], walls on border [-2..2]
    for y in range(-1, 2):
        for x in range(-1, 2):
            grid.set_tile(x, y, TileState(object_id=0, floor_id=2))
    for y in range(-2, 3):
        for x in range(-2, 3):
            if abs(x) == 2 or abs(y) == 2:
                grid.set_tile(x, y, TileState(object_id=1))

    indoors, r_val = compute_indoors_status(grid, objs, 0, 0)
    assert indoors is True and r_val > 0.0

    # Remove one wall -> outdoors
    grid.set_tile(2, 0, TileState(object_id=0))
    indoors2, r_val2 = compute_indoors_status(grid, objs, 0, 0)
    assert indoors2 is False and r_val2 == 0.0


def test_animal_move_chase_and_flee() -> None:
    objs = {100: _obj(100, "Wolf"), 101: _obj(101, "Rabbit")}
    grid = ChunkGrid()
    grid.set_tile(0, 0, TileState(object_id=100))
    p = PlayerEntity(entity_id=1, identifier="p1", object_id=19, x=5, y=0)
    rule_chase = TransitionRule(
        actor=-1,
        target=100,
        new_actor=-1,
        new_target=100,
        auto_decay_seconds=1,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
        move=1,
        desired_move_dist=2,
    )
    rng = random.Random(0)  # noqa: S311
    nx, ny = compute_animal_step(
        x=0, y=0, rule=rule_chase, players=[p], grid=grid, world_objects=objs, rng=rng
    )
    assert (nx, ny) == (2, 0)

    rule_flee = TransitionRule(
        actor=-1,
        target=100,
        new_actor=-1,
        new_target=100,
        auto_decay_seconds=1,
        epoch_auto_decay=0,
        actor_min_use_fraction=0.0,
        target_min_use_fraction=0.0,
        reverse_use_actor=False,
        reverse_use_target=False,
        no_use_actor=False,
        no_use_target=False,
        last_use_actor=False,
        last_use_target=False,
        move=2,
        desired_move_dist=1,
    )
    grid.set_tile(-1, 1, TileState(object_id=101))
    grid.set_tile(-1, 1, TileState(object_id=0))
    fx, fy = compute_animal_step(
        x=0, y=0, rule=rule_flee, players=[p], grid=grid, world_objects=objs, rng=rng
    )
    assert (fx, fy) == (-1, 0)


def test_curses_metadata_and_leadership_commands(tmp_path: Path) -> None:
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="phase_d",
        objects={
            19: _obj(19, "Person"),
            77: _obj(77, "Boar", deadly_distance=1, permanent=True),
            88: msgspec.structs.replace(_obj(88, "Sign"), writable=True),
        },
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    worker = PersistenceWorker(tmp_path / "world.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [1000.0]
    try:
        engine = TickEngine(
            world_bundle=bundle, persistence=worker, persisted_chunks={}, clock_fn=lambda: clk[0]
        )
        p1, _ = engine.spawn_player_session(1, "p1", soul_id="Soul1")
        p2, _ = engine.spawn_player_session(2, "p2", soul_id="Soul2")
        p3, _ = engine.spawn_player_session(3, "p3", soul_id="Soul3")
        p4, _ = engine.spawn_player_session(4, "p4", soul_id="Soul4")
        p1.age = p2.age = p3.age = p4.age = 15.0
        p1.x = p2.x = p3.x = p4.x = 0
        p1.y = p2.y = p3.y = p4.y = 0
        p1.character_name = "ALICE"
        p2.character_name = "BOB"
        p3.character_name = "CAROL"
        p4.character_name = "DAVE"
        p1.curse_tokens = 1
        p3.curse_tokens = 1
        p4.curse_tokens = 1

        engine.enqueue_command(1, SayChat(text="CURSE YOU BOB"))
        engine.enqueue_command(3, SayChat(text="CURSE YOU BOB"))
        engine.enqueue_command(4, SayChat(text="CURSE YOU BOB"))
        engine.enqueue_command(2, SayChat(text="/lead ALICE"))
        clk[0] += 0.05
        engine.step_once()
        engine.grid.set_tile(p1.x, p1.y, TileState(object_id=88))
        clk[0] += 1.0
        engine.enqueue_command(1, SayChat(text="/write HOME SWEET HOME"))
        engine.step_once()
        clk[0] += 1.0
        engine.enqueue_command(1, SayChat(text="/read"))
        out = engine.step_once()
        assert p2.cursed is True
        assert p2.to_delta().cursed is True
        assert p2.leader_entity_id == p1.entity_id

        p1_chats = [decode_server_msg(r) for r in out.per_session_packets.get(1, ())]
        assert any(isinstance(m, ChatEvent) and "HOME SWEET HOME" in m.text for m in p1_chats)

        # Deadly hazard check
        p1.hazard_immune_until_ms = 0
        adv = AdvancedWorldState()
        grid = ChunkGrid()
        grid.set_tile(p1.x + 1, p1.y, TileState(object_id=77))
        injured = adv.check_deadly_hazards(engine._entities, grid, bundle.objects, 5000)  # pyright: ignore[reportPrivateUsage]
        assert p1 in injured
    finally:
        worker.shutdown_and_flush()
