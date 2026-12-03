"""Shared builders and fixtures for physiology/net audit fix tests."""

from __future__ import annotations

from pathlib import Path

from onelife_schema import (
    SERVER_WORLD_SCHEMA_VERSION,
    ServerObjectDef,
    ServerWorldBundle,
    TransitionRule,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickEngine


def obj(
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


def rule(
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


def bundle(
    extra_objects: dict[int, ServerObjectDef] | None = None,
    transitions: list[TransitionRule] | None = None,
) -> ServerWorldBundle:
    objs: dict[int, ServerObjectDef] = {
        19: obj(19, "Eve", is_person=True),
        33: obj(33, "Wild Gooseberry", food_value=4, containable=True),
        40: obj(40, "Stone", containable=True),
        58: obj(58, "Thread", containable=True),
        87: obj(
            87,
            "Fresh Grave",
            raw_description="Fresh Grave# origGrave fromDeath",
            permanent=True,
            death_marker=True,
            num_slots=15,
            writable=False,
            may_have_metadata=False,
        ),
        96: obj(96, "Pine Needles", containable=True),
        100: obj(
            100, "Pine Wall", permanent=True, blocks_walking=True, wall_layer=True, r_value=0.75
        ),
        101: obj(
            101, "Pine Door", permanent=True, blocks_walking=True, wall_layer=True, r_value=0.75
        ),
        102: obj(
            102,
            "Wide Fence",
            permanent=True,
            blocks_walking=True,
            left_blocking_radius=1,
            right_blocking_radius=1,
        ),
        103: obj(103, "Wooden Floor", permanent=True, floor=True),
        191: obj(191, "Bone Needle", containable=True),
        200: obj(200, "Warm Coat", clothing="t", r_value=0.65),
        201: obj(201, "Backpack", clothing="b", r_value=0.1, num_slots=4),
        210: obj(210, "Horse", rideable=True, speed_mult=1.5),
        220: obj(220, "Home Marker", permanent=True, home_marker=True),
        400: obj(400, "Wolf", deadly_distance=1, permanent=True),
        500: obj(500, "Rabbit Hole", permanent=True),
        501: obj(501, "Rabbit", permanent=False),
        1378: obj(
            1378,
            "Sterile Wool Pad",
            raw_description="Sterile Wool Pad# +toolSterile_Handling",
            containable=True,
        ),
        1389: obj(
            1389,
            "Sterile Wool Pad",
            raw_description="Sterile Wool Pad# just cleaned",
            containable=True,
        ),
        1390: obj(1390, "Bandage", containable=True),
        2155: obj(
            2155,
            "Yellow Fever",
            raw_description="Yellow Fever# sick emot_7_35 food_0.3 fever_15",
        ),
        2156: obj(2156, "Mosquito Swarm", permanent=True, deadly_distance=1),
        3248: obj(3248, "Tattoo Needle", containable=True),
        700: obj(700, "Monument Seed", permanent=True),
        701: obj(701, "Monument Bell", permanent=True, monument_call=True),
        702: obj(702, "Apocalypse Pillar", permanent=True, apocalypse_trigger=True),
        900: obj(900, "Dummy Use", is_use_dummy=True),
        901: obj(901, "Dummy Var", is_variable_dummy=True),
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


class FakeClock:
    def __init__(self, initial_sec: float = 100.0) -> None:
        self.t = initial_sec

    def __call__(self) -> float:
        return self.t

    def advance(self, sec: float) -> None:
        self.t += sec


def make_engine(
    tmp_path: Path,
    *,
    db_name: str = "world.db",
    extra_objects: dict[int, ServerObjectDef] | None = None,
    transitions: list[TransitionRule] | None = None,
    reconnect_grace_ms: int = 30_000,
    clock: FakeClock | None = None,
    persistence: PersistenceWorker | None = None,
) -> tuple[TickEngine, PersistenceWorker, FakeClock]:
    clk = clock or FakeClock(100.0)
    worker = persistence
    if worker is None:
        worker = PersistenceWorker(tmp_path / db_name)
        worker.start()
    eng = TickEngine(
        world_bundle=bundle(extra_objects=extra_objects, transitions=transitions),
        persistence=worker,
        clock_fn=clk,
        reconnect_grace_ms=reconnect_grace_ms,
    )
    return eng, worker, clk
