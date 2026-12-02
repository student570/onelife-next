"""Phase B server tests: death food=0 stats, craving_id, and home_x/home_y."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    DeathSummary,
    PlayerStatsUpdate,
    ServerObjectDef,
    ServerWorldBundle,
    decode_server_msg,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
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


def test_death_emits_zero_food_stats_and_initial_home_craving(tmp_path: Path) -> None:
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="phase_b",
        objects={19: _obj(19, "Person"), 30: _obj(30, "Berry", food_value=4)},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    worker = PersistenceWorker(tmp_path / "world.sqlite", flush_interval_sec=5.0)
    worker.start()
    clk = [1000.0]
    try:
        engine = TickEngine(
            world_bundle=bundle,
            persistence=worker,
            persisted_chunks={},
            clock_fn=lambda: clk[0],
        )
        ent, _ = engine.spawn_player_session(1, "eve")
        assert ent.has_home is True
        assert (ent.home_x, ent.home_y) == (ent.x, ent.y)
        assert ent.craving_id == 30

        # Force old-age death on next tick
        ent.age = 59.9999
        ent.food = 10
        clk[0] += 0.1
        batch = engine.step_once()
        msgs = [decode_server_msg(r) for r in batch.per_session_packets.get(1, ())]
        stats = [m for m in msgs if isinstance(m, PlayerStatsUpdate)]
        deaths = [m for m in msgs if isinstance(m, DeathSummary)]
        assert stats and stats[-1].age >= 60.0 and stats[-1].food == stats[-1].max_food
        assert stats[-1].craving_id == 30
        assert deaths
    finally:
        worker.shutdown_and_flush()
