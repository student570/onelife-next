"""Regression tests for Round 3 Track 2: container self-decay & death overflow metadata."""

from __future__ import annotations

import random
from pathlib import Path

import msgspec
import pytest
from onelife_schema import ServerObjectDef, ServerWorldBundle, TileDelta, TransitionRule
from onelife_server.core.container_slot_meta import (
    clear_contained_metadata_store,
    get_contained_metadata_ids,
    set_contained_metadata_ids,
)
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import build_transition_index
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState
from onelife_server.world.decay_ops_player import process_player_item_decays
from onelife_server.world.decay_ops_tile import process_due_decays
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lifecycle_ops_death import drop_player_belongings
from onelife_server.world.timing_wheel import DecayTimingWheel


class _TestRng(random.Random):
    pass


_BUNDLE_PATH = Path(__file__).resolve().parents[3] / "dist" / "assets" / "server_world.msgpack"

_BASE_OBJ = ServerObjectDef(
    id=0,
    raw_description="",
    base_name="",
    biomes=(),
    permanent=False,
    min_pickup_age=0,
    max_pickup_age=0,
    containable=True,
    contain_size=1.0,
    vert_slot_rot=0.0,
    held_in_hand=False,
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
    slot_size=1.0,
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
    become_use_target=0,
    var_is_numeral=False,
    use_var_serial_numbers=False,
)


def _obj(
    oid: int,
    name: str,
    *,
    num_slots: int = 0,
    clothing: str = "n",
    rideable: bool = False,
    speed_mult: float = 1.0,
    floor: bool = False,
) -> ServerObjectDef:
    return msgspec.structs.replace(
        _BASE_OBJ,
        id=oid,
        base_name=name,
        raw_description=name,
        num_slots=num_slots,
        clothing=clothing,
        rideable=rideable,
        speed_mult=speed_mult,
        floor=floor,
    )


def _tr(
    actor: int, target: int, new_actor: int, new_target: int, auto_decay_seconds: int = 0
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
        move=0,
        desired_move_dist=0,
    )


def _bundle(objs: dict[int, ServerObjectDef], trs: list[TransitionRule]) -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=1,
        data_version=437,
        source_commit="test",
        objects=objs,
        categories={},
        transitions=tuple(trs),
        ground_heat={},
    )


def _spawn(entities: EntityTable, x: int = 5, y: int = 5) -> PlayerEntity:
    return entities.spawn_player(
        session_id=entities.count() + 1,
        identifier=f"p{entities.count() + 1}",
        x=x,
        y=y,
    )


def test_r3_p1_3_player_and_ground_container_shrink_preserves_overflow_metadata() -> None:
    """Held/worn/mounted/ground shrink with duplicate OIDs preserves kept & overflow metadata."""
    clear_contained_metadata_store()
    objs = {
        100: _obj(100, "BigBasket", num_slots=3),
        101: _obj(101, "SmallBasket", num_slots=1),
        102: _obj(102, "BigPack", num_slots=3, clothing="p"),
        103: _obj(103, "SmallPack", num_slots=1, clothing="p"),
        104: _obj(104, "BigCart", num_slots=3, rideable=True, speed_mult=1.2),
        105: _obj(105, "SmallCart", num_slots=1, rideable=True, speed_mult=1.2),
        200: _obj(200, "WrittenNote"),
        201: _obj(201, "InnerPouch", num_slots=2),
        202: _obj(202, "Pebble"),
    }
    trs = [
        _tr(-1, 100, 0, 101, 10),
        _tr(-1, 102, 0, 103, 10),
        _tr(-1, 104, 0, 105, 10),
    ]
    bundle = _bundle(objs, trs)
    ti = build_transition_index(tuple(trs))
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    tw = DecayTimingWheel()
    entities = EntityTable()
    now_ms = 20_000

    ent = _spawn(entities, x=5, y=5)
    ent.held_object_id = 100
    ent.held_decay_eta_ms = now_ms
    ent.held_contained_ids = (200, 200, 201)
    ent.held_contained_etas_ms = (0, 0, 0)
    ent.held_contained_sub_ids = ((), (), (202,))
    ent.held_contained_sub_etas_ms = ((), (), (0,))
    set_contained_metadata_ids(("held", ent.entity_id, 0), 100, (200, 200, 201), (501, 502, 503))

    ent.clothing_slots = {"p": 102}
    ent.clothing_decay_etas_ms = {"p": now_ms}
    ent.clothing_contained = {"p": [200, 200, 200]}
    ent.clothing_contained_etas_ms = {"p": [0, 0, 0]}
    set_contained_metadata_ids(("worn", ent.entity_id, "p"), 102, (200, 200, 200), (601, 602, 603))

    ent.mounted_object_id = 104
    ent.mounted_decay_eta_ms = now_ms
    ent.mounted_contained_ids = (200, 200, 201)
    ent.mounted_contained_etas_ms = (0, 0, 0)
    ent.mounted_contained_sub_ids = ((), (), (202,))
    ent.mounted_contained_sub_etas_ms = ((), (), (0,))
    set_contained_metadata_ids(("mounted", ent.entity_id, 0), 104, (200, 200, 201), (701, 702, 703))

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    events: list[AuditEventDelta] = []
    process_player_item_decays(
        entities=entities,
        grid=grid,
        timing_wheel=tw,
        transition_index=ti,
        world_bundle=bundle,
        epoch_seconds=1,
        now_ms=now_ms,
        rng=_TestRng(1),
        changed_tiles_by_chunk=changed,
        decay_events=events,
    )

    assert get_contained_metadata_ids(("held", ent.entity_id, 0), 101, (200,)) == (501,)
    assert get_contained_metadata_ids(("worn", ent.entity_id, "p"), 103, (200,)) == (601,)
    assert get_contained_metadata_ids(("mounted", ent.entity_id, 0), 105, (200,)) == (701,)
    dropped_metas = {grid.get_tile(td.x, td.y).metadata_id for td in changed[(0, 0)]}
    assert dropped_metas == {502, 503, 602, 603, 702, 703}

    # Ground container shrink with duplicate OIDs & nested sub-container
    grid.set_tile(
        20,
        20,
        TileState(
            object_id=100,
            contained_ids=(200, 200, 201),
            decay_eta_ms=now_ms,
            contained_decay_etas_ms=(0, 0, 0),
            contained_sub_ids=((), (), (202,)),
            contained_sub_etas_ms=((), (), (0,)),
        ),
    )
    set_contained_metadata_ids(("ground", 20, 20), 100, (200, 200, 201), (801, 802, 803))
    tw.schedule_tile(20, 20, 100, now_ms, slot_index=-1)
    g_changed: dict[ChunkCoord, list[TileDelta]] = {}
    process_due_decays(
        timing_wheel=tw,
        grid=grid,
        transition_index=ti,
        world_bundle=bundle,
        epoch_seconds=1,
        now_ms=now_ms,
        rng=_TestRng(1),
        changed_tiles_by_chunk=g_changed,
        decay_events=[],
    )
    assert get_contained_metadata_ids(("ground", 20, 20), 101, (200,)) == (801,)
    g_ov_metas = {
        grid.get_tile(td.x, td.y).metadata_id
        for td in g_changed[(0, 0)]
        if (td.x, td.y) != (20, 20)
    }
    assert g_ov_metas == {802, 803}


def test_r3_p1_3_real_v437_floppy_basket_and_broken_cart_preserve_note_metadata() -> None:
    """Real v437 Floppy Basket (845->860) and Broken Hand Cart (846->0) keep written note meta."""
    if not _BUNDLE_PATH.exists():
        pytest.fail(f"missing compiled bundle: {_BUNDLE_PATH}")
    clear_contained_metadata_store()
    bundle = msgspec.msgpack.decode(_BUNDLE_PATH.read_bytes(), type=ServerWorldBundle)
    ti = build_transition_index(bundle.transitions)
    note_oid = 1615  # Paper with Charcoal Writing
    now_ms = 50_000

    # Held Floppy Basket (845) -> Broken Basket (860, 0 slots)
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    tw = DecayTimingWheel()
    entities = EntityTable()
    ent = _spawn(entities, x=10, y=10)
    ent.held_object_id = 845
    ent.held_decay_eta_ms = now_ms
    ent.held_contained_ids = (note_oid, note_oid)
    ent.held_contained_etas_ms = (0, 0)
    set_contained_metadata_ids(("held", ent.entity_id, 0), 845, (note_oid, note_oid), (9001, 9002))

    changed: dict[ChunkCoord, list[TileDelta]] = {}
    process_player_item_decays(
        entities=entities,
        grid=grid,
        timing_wheel=tw,
        transition_index=ti,
        world_bundle=bundle,
        epoch_seconds=1,
        now_ms=now_ms,
        rng=_TestRng(1),
        changed_tiles_by_chunk=changed,
        decay_events=[],
    )
    assert ent.held_object_id == 860
    assert {grid.get_tile(td.x, td.y).metadata_id for td in changed[(0, 0)]} == {9001, 9002}

    # Ground Broken Hand Cart (846) -> 0 (vanishes)
    grid2 = ChunkGrid()
    grid2.ensure_chunk((0, 0))
    tw2 = DecayTimingWheel()
    grid2.set_tile(
        10,
        10,
        TileState(
            object_id=846,
            contained_ids=(note_oid, note_oid, note_oid),
            decay_eta_ms=now_ms,
            contained_decay_etas_ms=(0, 0, 0),
        ),
    )
    set_contained_metadata_ids(
        ("ground", 10, 10), 846, (note_oid, note_oid, note_oid), (9101, 9102, 9103)
    )
    tw2.schedule_tile(10, 10, 846, now_ms, slot_index=-1)
    changed2: dict[ChunkCoord, list[TileDelta]] = {}
    process_due_decays(
        timing_wheel=tw2,
        grid=grid2,
        transition_index=ti,
        world_bundle=bundle,
        epoch_seconds=1,
        now_ms=now_ms,
        rng=_TestRng(1),
        changed_tiles_by_chunk=changed2,
        decay_events=[],
    )
    dropped2 = {
        grid2.get_tile(td.x, td.y).metadata_id
        for td in changed2[(0, 0)]
        if grid2.get_tile(td.x, td.y).object_id == note_oid
    }
    assert dropped2 == {9101, 9102, 9103}


def test_r3_p2_3_death_mount_dismount_overflow_preserves_metadata() -> None:
    """Death mount dismount shrink (3->1) and 0-slot dismount preserve mount_ov metadata."""
    clear_contained_metadata_store()
    objs = {
        302: _obj(302, "RideableCart", num_slots=3, rideable=True, speed_mult=1.3),
        303: _obj(303, "ParkedCart", num_slots=1),
        304: _obj(304, "RideableHorse", num_slots=2, rideable=True, speed_mult=1.5),
        305: _obj(305, "LooseHorse", num_slots=0),
        200: _obj(200, "WrittenNote"),
    }
    ti = build_transition_index((_tr(302, -1, 0, 303), _tr(304, -1, 0, 305)))
    tw = DecayTimingWheel()
    now_ms = 30_000

    # Shrink 3 -> 1
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    entities = EntityTable()
    ent = _spawn(entities, x=8, y=8)
    ent.mounted_object_id = 302
    ent.mounted_contained_ids = (200, 200, 200)
    set_contained_metadata_ids(
        ("mounted", ent.entity_id, 0), 302, (200, 200, 200), (1004, 1005, 1006)
    )
    changed: dict[ChunkCoord, list[TileDelta]] = {}
    drop_player_belongings(
        ent,
        grid=grid,
        timing_wheel=tw,
        transition_index=ti,
        epoch_seconds=1,
        now_ms=now_ms,
        changed_tiles_by_chunk=changed,
        world_objects=objs,
    )
    cart_tile = next(
        (td.x, td.y) for td in changed[(0, 0)] if grid.get_tile(td.x, td.y).object_id == 303
    )
    assert get_contained_metadata_ids(("ground", cart_tile[0], cart_tile[1]), 303, (200,)) == (
        1004,
    )
    ov_metas = {
        grid.get_tile(td.x, td.y).metadata_id
        for td in changed[(0, 0)]
        if grid.get_tile(td.x, td.y).object_id == 200
    }
    assert ov_metas == {1005, 1006}

    # 0-slot dismount 2 -> 0
    grid2 = ChunkGrid()
    grid2.ensure_chunk((0, 0))
    ent2 = _spawn(entities, x=8, y=8)
    ent2.mounted_object_id = 304
    ent2.mounted_contained_ids = (200, 200)
    set_contained_metadata_ids(("mounted", ent2.entity_id, 0), 304, (200, 200), (2001, 2002))
    changed2: dict[ChunkCoord, list[TileDelta]] = {}
    drop_player_belongings(
        ent2,
        grid=grid2,
        timing_wheel=tw,
        transition_index=ti,
        epoch_seconds=1,
        now_ms=now_ms,
        changed_tiles_by_chunk=changed2,
        world_objects=objs,
    )
    ov_metas2 = {
        grid2.get_tile(td.x, td.y).metadata_id
        for td in changed2[(0, 0)]
        if grid2.get_tile(td.x, td.y).object_id == 200
    }
    assert ov_metas2 == {2001, 2002}


def test_r3_p2_4_player_container_decay_to_floor_does_not_clobber_ground_meta() -> None:
    """Held/worn/mounted container decaying to floor=True must not clobber ground container meta."""
    clear_contained_metadata_store()
    objs = {
        100: _obj(100, "HeldBox", num_slots=2),
        109: _obj(109, "FloorMat", num_slots=2, floor=True),
        110: _obj(110, "GroundCrate", num_slots=2),
        200: _obj(200, "WrittenNote"),
    }
    trs = [_tr(-1, 100, 0, 109, 10)]
    bundle = _bundle(objs, trs)
    ti = build_transition_index(tuple(trs))
    grid = ChunkGrid()
    grid.ensure_chunk((0, 0))
    tw = DecayTimingWheel()
    entities = EntityTable()
    now_ms = 20_000

    grid.set_tile(5, 5, TileState(object_id=110, contained_ids=(200,), floor_id=0))
    set_contained_metadata_ids(("ground", 5, 5), 110, (200,), (999,))

    ent = _spawn(entities, x=5, y=5)
    ent.held_object_id = 100
    ent.held_decay_eta_ms = now_ms
    ent.held_contained_ids = (200,)
    ent.held_contained_etas_ms = (0,)
    set_contained_metadata_ids(("held", ent.entity_id, 0), 100, (200,), (555,))

    process_player_item_decays(
        entities=entities,
        grid=grid,
        timing_wheel=tw,
        transition_index=ti,
        world_bundle=bundle,
        epoch_seconds=1,
        now_ms=now_ms,
        rng=_TestRng(1),
        changed_tiles_by_chunk={},
        decay_events=[],
    )
    assert grid.get_tile(5, 5).floor_id == 109
    assert get_contained_metadata_ids(("ground", 5, 5), 110, (200,)) == (999,)
    assert get_contained_metadata_ids(("held", ent.entity_id, 0), 100, (200,)) == (0,)
