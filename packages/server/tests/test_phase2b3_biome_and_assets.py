"""Phase 2B-3 tests: deterministic biome generation, ground_heat, and OneLifeData7 verification."""

from __future__ import annotations

from pathlib import Path

import msgspec
from onelife_schema import SERVER_WORLD_SCHEMA_VERSION, ServerObjectDef, ServerWorldBundle
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.biome_gen import generate_chunk_if_absent, get_biome
from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.tick_engine import TickEngine

DATA7_DIR = Path(__file__).resolve().parents[3] / "OneLifeData7"


def _obj(oid: int, name: str, **kw: object) -> ServerObjectDef:
    base = ServerObjectDef(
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
    return msgspec.structs.replace(base, **kw)  # type: ignore[arg-type]


def test_biome_determinism_and_lazy_generation_idempotence() -> None:
    """Same seed produces identical biome and chunk tiles; second call is a no-op."""
    tree = _obj(100, "Pine", biomes=(0, 3), map_chance=1.0, permanent=True)
    rose = _obj(1013, "Wild Rose", biomes=(2,), map_chance=0.5)
    snow = _obj(1020, "Snow Bank", biomes=(4,), map_chance=0.5, permanent=True)
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="biome",
        objects={100: tree, 1013: rose, 1020: snow},
        categories={},
        transitions=(),
        ground_heat={0: 0.0, 2: 0.5, 3: -0.2, 4: -1.0},
    )
    b1 = [get_biome(x * 16, y * 16, 12345, bundle) for x in range(-3, 4) for y in range(-3, 4)]
    b2 = [get_biome(x * 16, y * 16, 12345, bundle) for x in range(-3, 4) for y in range(-3, 4)]
    assert b1 == b2
    assert len(set(b1)) >= 2

    grid_a = ChunkGrid()
    grid_b = ChunkGrid()
    assert generate_chunk_if_absent(grid_a, (2, 2), bundle, 12345) is True
    assert generate_chunk_if_absent(grid_a, (2, 2), bundle, 12345) is False
    assert generate_chunk_if_absent(grid_b, (2, 2), bundle, 12345) is True
    assert grid_a.encode_chunk((2, 2)) == grid_b.encode_chunk((2, 2))

    # Already-loaded/persisted chunk is never overwritten
    grid_c = ChunkGrid()
    grid_c.ensure_chunk((2, 2))
    grid_c.set_tile(32, 32, TileState(object_id=999))
    assert generate_chunk_if_absent(grid_c, (2, 2), bundle, 12345) is False
    assert grid_c.get_tile(32, 32).object_id == 999


def test_cross_biome_ground_heat_affects_temperature_and_hunger(tmp_path: Path) -> None:
    """Moving between hot and freezing biomes changes player temperature and hunger interval."""
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="heat",
        objects={},
        categories={},
        transitions=(),
        ground_heat={0: 0.8, 1: -1.0},
    )
    # Find two 16x16 regions mapping to biome 0 (warm) and biome 1 (cold)
    warm_xy = next(
        (x * 16 + 2, 2) for x in range(1, 30) if get_biome(x * 16 + 2, 2, 777, bundle) == 0
    )
    cold_xy = next(
        (x * 16 + 2, 2) for x in range(1, 30) if get_biome(x * 16 + 2, 2, 777, bundle) == 1
    )
    w_warm = PersistenceWorker(tmp_path / "w.sqlite", flush_interval_sec=5.0)
    w_cold = PersistenceWorker(tmp_path / "c.sqlite", flush_interval_sec=5.0)
    p_warm = w_warm.start()
    p_cold = w_cold.start()
    clk = [1000.0]
    try:
        e_warm = TickEngine(
            world_bundle=bundle,
            persistence=w_warm,
            persisted_chunks=p_warm,
            clock_fn=lambda: clk[0],
            rng_seed=777,
        )
        e_cold = TickEngine(
            world_bundle=bundle,
            persistence=w_cold,
            persisted_chunks=p_cold,
            clock_fn=lambda: clk[0],
            rng_seed=777,
        )
        u_warm, _ = e_warm.spawn_player_session(1, "w")
        u_cold, _ = e_cold.spawn_player_session(1, "c")
        u_warm.x, u_warm.y = warm_xy
        u_cold.x, u_cold.y = cold_xy
        u_warm.food = 50
        u_cold.food = 50
        e_warm.step_once()
        e_cold.step_once()
        clk[0] = 1040.0
        e_warm.step_once()
        e_cold.step_once()
        assert u_warm.temperature > u_cold.temperature
        assert u_cold.food <= u_warm.food
    finally:
        w_warm.shutdown_and_flush()
        w_cold.shutdown_and_flush()


def test_biome_high_id_normalization_prevents_starvation() -> None:
    """When sum(map_chance * 0.05) > 1.0, normalization prevents high-ID resource starvation."""
    objs = {
        i: _obj(i, f"Nat{i}", biomes=(0,), map_chance=5.0, permanent=True) for i in range(1, 11)
    }
    bundle = ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=441,
        source_commit="norm",
        objects=objs,
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )
    grid = ChunkGrid()
    assert generate_chunk_if_absent(grid, (5, 5), bundle, 999) is True
    spawned_ids = {st.object_id for _, _, st in grid.iter_non_empty_tiles()}
    assert 10 in spawned_ids


def test_real_onelifedata7_phase2b3_objects() -> None:
    """Layer 2 anti-fake check against real OneLifeData7 object files."""
    if not DATA7_DIR.is_dir():
        return
    expected = {
        198: ("Backpack", "clothing=p", "numSlots=4#timeStretch=1.000000", "slotSize=1.0"),
        1605: ("Stack of Baskets", "numSlots=3#timeStretch=1.000000", "slotSize=1.0"),
        1422: ("Escaped Horse-Drawn Cart", "numSlots=4#timeStretch=1.000000", "slotSize=2.0"),
        203: ("Rabbit Fur Shoe", "clothing=s", "rValue=0.85", "speedMult=1.0"),
        2099: ("Old Boot", "clothing=s", "rValue=0.30"),
        1117: ("Straw Hat", "clothing=h", "rValue=0.50"),
        770: ("Riding Horse", "heldInHand=2", "blocksWalking=1", "speedMult=2.0", "containable=0"),
        100: ("White Pine Tree with Needles", "biomes_0,3"),
        1013: ("Wild Rose with Fruit", "biomes_2"),
        1020: ("Snow Bank", "biomes_4"),
    }
    for oid, tokens in expected.items():
        obj_file = DATA7_DIR / "objects" / f"{oid}.txt"
        assert obj_file.is_file(), f"Missing real OneLifeData7 file: {obj_file}"
        text = obj_file.read_text(encoding="utf-8", errors="replace")
        for tok in tokens:
            assert tok in text, f"Expected {tok!r} in {obj_file}"
