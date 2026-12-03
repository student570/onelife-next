"""Regression tests for Round 4 per-tick fresh chunk generation budget & border /tp."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import AdminCommand, RoleLevel, ServerObjectDef, ServerWorldBundle
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.admin_ops import (
    _find_unblocked_tile,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.tick_engine import TickEngine


def _make_obj(
    oid: int,
    name: str,
    *,
    is_person: bool = False,
    wall_layer: bool = False,
    blocks_walking: bool = False,
    permanent: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=name,
        base_name=name,
        biomes=(0,),
        permanent=permanent,
        min_pickup_age=0,
        max_pickup_age=-1,
        containable=not permanent,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=False,
        rideable=False,
        blocks_walking=blocks_walking,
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
        slot_size=1.0,
        slot_time_stretch=1.0,
        slots_locked=False,
        num_uses=1,
        use_chance=1.0,
        is_person=is_person,
        race=0,
        person_no_spawn=False,
        male=False,
        death_marker=False,
        home_marker=False,
        floor=False,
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


def _make_bundle() -> ServerWorldBundle:
    objs: dict[int, ServerObjectDef] = {
        19: _make_obj(19, "Female", is_person=True),
        87: _make_obj(87, "Fresh Grave"),
        115: _make_obj(115, "Pine Wall", wall_layer=True, blocks_walking=True, permanent=True),
    }
    return ServerWorldBundle(
        schema_version=1,
        data_version=437,
        source_commit="r4-test",
        objects=objs,
        transitions=(),
        categories={},
        ground_heat={},
    )


def test_find_unblocked_tile_prefers_loaded_chunk_on_border() -> None:
    """When /tp lands on a blocked chunk-border tile, prefer already-loaded neighbors."""
    bundle = _make_bundle()
    grid = ChunkGrid()
    grid.set_tile(0, 320, TileState(object_id=115))
    loaded_calls: list[ChunkCoord] = []

    def _ensure(cc: ChunkCoord) -> None:
        loaded_calls.append(cc)

    ux, uy = _find_unblocked_tile(grid, bundle, 42, 0, 320, ensure_chunk_fn=_ensure)
    assert (ux, uy) != (0, 320)
    assert ux >= 0 and uy >= 320
    assert loaded_calls == []


def test_tp_and_broadcaster_share_global_single_fresh_chunk_budget(tmp_path: Path) -> None:
    """A single /tp tick must generate at most 1 fresh chunk across admin_ops + broadcaster."""
    bundle = _make_bundle()
    db_path = tmp_path / "r4_budget.sqlite"
    worker = PersistenceWorker(db_path)
    worker.start()
    try:
        engine = TickEngine(world_bundle=bundle, persistence=worker, rng_seed=1234)
        ent, _ = engine.spawn_player_session(1, "admin", role=RoleLevel.ADMIN)
        assert ent.entity_id > 0
        loaded_before = set(engine.grid.loaded_chunk_coords())

        engine.enqueue_command(1, AdminCommand(raw_command="/tp 640 640"))
        engine.step_once()
        loaded_after = set(engine.grid.loaded_chunk_coords())
        newly_generated = loaded_after - loaded_before
        assert len(newly_generated) <= 1, f"Generated too many chunks in 1 tick: {newly_generated}"
    finally:
        worker.shutdown_and_flush()
