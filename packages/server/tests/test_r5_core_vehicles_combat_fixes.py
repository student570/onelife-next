"""R5 Track B regression tests for barriers, vehicle fuel, PvP metadata, biomeReq, and biome gen."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from onelife_schema import ServerObjectDef, ServerWorldBundle, TileAction, TransitionRule
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    StepDeltas,
    TileSnapshot,
    evaluate_tick_commands,
    has_wall_between,
    is_wall_tile,
)
from onelife_server.core.transition_engine import TransitionIndex, build_transition_index
from onelife_server.world.biome_gen_chunk import generate_chunk_if_absent, has_blocking_conflict
from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkGrid
from onelife_server.world.delta_applier import apply_step_deltas
from onelife_server.world.entities import EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel

_BOOL_ZERO = (
    "permanent held_in_hand rideable blocks_walking slots_locked is_person person_no_spawn male "
    "death_marker home_marker floor floor_hugging wall_layer apocalypse_trigger monument_step "
    "monument_done monument_call var_is_numeral use_var_serial_numbers may_have_metadata"
).split()
_INT_ZERO = (
    "left_blocking_radius right_blocking_radius heat_value food_value deadly_distance num_slots "
    "race become_use_target"
).split()
_FLOAT_ZERO = ("vert_slot_rot", "map_chance", "r_value")


def _obj(oid: int, name: str = "Obj", **kw: object) -> ServerObjectDef:
    raw = str(kw.get("raw_description", name))
    base: dict[str, object] = {
        "id": oid,
        "raw_description": raw,
        "base_name": name,
        "biomes": (),
        "min_pickup_age": 3,
        "max_pickup_age": 999,
        "containable": True,
        "contain_size": 1.0,
        "speed_mult": 1.0,
        "clothing": "n",
        "use_distance": 1,
        "slot_size": 1.0,
        "slot_time_stretch": 1.0,
        "num_uses": 1,
        "use_chance": 1.0,
        **dict.fromkeys(_BOOL_ZERO, False),
        **dict.fromkeys(_INT_ZERO, 0),
        **dict.fromkeys(_FLOAT_ZERO, 0.0),
    }
    return ServerObjectDef(**{**base, **kw})  # type: ignore[arg-type]


def _rule(
    a: int, t: int, na: int, nt: int, *, decay: int = 0, epoch: int = 0, last_actor: bool = False
) -> TransitionRule:
    return TransitionRule(
        a, t, na, nt, decay, epoch, 0.0, 0.0, False, False, False, False, last_actor, False, 0, 0
    )


def _bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...] = (),
) -> ServerWorldBundle:
    return ServerWorldBundle(1, 437, "test", objects, {}, transitions, {})


def _eval(
    action: str,
    x: int,
    y: int,
    players: Mapping[int, PlayerSnapshot],
    tiles: Mapping[tuple[int, int], TileSnapshot],
    objs: Mapping[int, ServerObjectDef],
    *,
    now_ms: int = 10_000,
    t_idx: TransitionIndex | None = None,
    bundle: ServerWorldBundle | None = None,
    property_guard: _DenyCoordsGuard | None = None,
    epoch_seconds: int = 3600,
    tile_biome_fn: Callable[[int, int], int | None] | None = None,
) -> StepDeltas:
    return evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action=action, x=x, y=y)),),
        players=players,
        tiles=tiles,
        world_objects=objs,
        now_ms=now_ms,
        transition_index=t_idx,
        world_bundle=bundle,
        property_guard=property_guard,
        epoch_seconds=epoch_seconds,
        tile_biome_fn=tile_biome_fn,
    )


class _DenyCoordsGuard:
    def __init__(self, denied: set[tuple[int, int]]) -> None:
        self._denied = denied

    def can_pass_gate(
        self,
        entity_id: int,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> bool | None:
        del entity_id, x, y, local_tiles
        return None

    def check_tile_action(
        self,
        entity_id: int,
        action: str,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> str | None:
        del entity_id, action, local_tiles
        return "该区域受他人地产围栏保护" if (x, y) in self._denied else None


def test_r5_fix1_property_barrier_blocks_baby_drop_and_feed() -> None:
    """Property fences/locked gates block cross-tile baby drop and feed; open gates allow."""
    objs = {
        2959: _obj(
            2959,
            "Property Fence",
            raw_description="Property Fence# +horizontalD",
            permanent=True,
            blocks_walking=True,
        ),
        2962: _obj(
            2962,
            "Property Gate",
            raw_description="Property Gate# +owned",
            permanent=True,
            blocks_walking=True,
        ),
        2963: _obj(
            2963,
            "Property Gate",
            raw_description="Property Gate# +owned",
            permanent=True,
            blocks_walking=False,
        ),
        50: _obj(50, "Berry", food_value=4),
    }
    tiles_fence: dict[tuple[int, int], TileSnapshot] = {(1, 0): TileSnapshot(object_id=2959)}
    tiles_locked: dict[tuple[int, int], TileSnapshot] = {(1, 0): TileSnapshot(object_id=2962)}
    tiles_open: dict[tuple[int, int], TileSnapshot] = {(1, 0): TileSnapshot(object_id=2963)}

    assert is_wall_tile(1, 0, tiles_fence, objs) is True
    assert is_wall_tile(1, 0, tiles_locked, objs) is True
    assert is_wall_tile(1, 0, tiles_open, objs) is False
    assert has_wall_between(0, 0, 2, 0, tiles_fence, objs) is True
    assert has_wall_between(0, 0, 2, 0, tiles_locked, objs) is True
    assert has_wall_between(0, 0, 2, 0, tiles_open, objs) is False

    carrier = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0, held_player_id=2)
    baby = PlayerSnapshot(
        entity_id=2, x=0, y=0, facing=1, held_object_id=0, age=1.0, carried_by_entity_id=1
    )
    d_cross = _eval(
        "drop",
        1,
        0,
        {1: carrier, 2: baby},
        {},
        objs,
        property_guard=_DenyCoordsGuard({(1, 0), (2, 0)}),
    )
    assert not d_cross.carry_changes
    assert any("保护" in hint for _, hint in d_cross.system_hints)

    d_self = _eval(
        "drop", 0, 0, {1: carrier, 2: baby}, {}, objs, property_guard=_DenyCoordsGuard({(0, 0)})
    )
    assert len(d_self.carry_changes) == 1
    assert d_self.carry_changes[0].carrying is False
    assert (d_self.carry_changes[0].drop_x, d_self.carry_changes[0].drop_y) == (0, 0)

    feeder = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=50)
    hungry = PlayerSnapshot(entity_id=3, x=1, y=1, facing=-1, held_object_id=0, food=5, max_food=18)
    diag_locked = {(0, 1): TileSnapshot(object_id=2959), (1, 0): TileSnapshot(object_id=2962)}
    diag_open = {(0, 1): TileSnapshot(object_id=2959), (1, 0): TileSnapshot(object_id=2963)}
    d_feed_locked = _eval("feed", 1, 1, {1: feeder, 3: hungry}, diag_locked, objs)
    assert not d_feed_locked.food_changes

    d_feed_open = _eval("feed", 1, 1, {1: feeder, 3: hungry}, diag_open, objs)
    assert len(d_feed_open.food_changes) == 1
    assert d_feed_open.food_changes[0].entity_id == 3


def test_r5_fix2_vehicle_mount_and_dismount_preserve_fuel_decay_eta() -> None:
    """Mounting/dismounting diesel truck (4654<->4655) and sports car (4659<->4660) keeps fuel."""
    objs = {
        4654: _obj(4654, "Delivery Truck", permanent=True, rideable=True, blocks_walking=True),
        4655: _obj(4655, "Delivery Truck driving", permanent=True, rideable=True, speed_mult=4.0),
        4643: _obj(4643, "Empty Truck", permanent=True),
        4657: _obj(4657, "Empty Truck driving", permanent=True),
        4659: _obj(4659, "Red Sports Car", permanent=True, rideable=True, blocks_walking=True),
        4660: _obj(4660, "Red Sports Car driving", permanent=True, rideable=True, speed_mult=6.0),
        4670: _obj(4670, "Empty Car", permanent=True),
        4672: _obj(4672, "Empty Car driving", permanent=True),
    }
    rules = (
        _rule(-1, 4654, 0, 4643, decay=-1, epoch=1),
        _rule(-1, 4655, 0, 4657, decay=-1, epoch=1),
        _rule(0, 4654, 4655, 0),
        _rule(4655, -1, 0, 4654),
        _rule(-1, 4659, 0, 4670, decay=-1, epoch=1),
        _rule(-1, 4660, 0, 4672, decay=-1, epoch=1),
        _rule(0, 4659, 4660, 0),
        _rule(4660, -1, 0, 4659),
    )
    bundle = _bundle(objs, rules)
    t_idx = build_transition_index(bundle.transitions)
    now_ms = 100_000
    remaining_eta = now_ms + 450_000

    for parked_id, driving_id in ((4654, 4655), (4659, 4660)):
        driver = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0, age=20.0)
        d_board = _eval(
            "use",
            1,
            0,
            {1: driver},
            {(1, 0): TileSnapshot(object_id=parked_id, decay_eta_ms=remaining_eta)},
            objs,
            now_ms=now_ms,
            t_idx=t_idx,
            bundle=bundle,
        )
        assert len(d_board.mount_changes) == 1
        assert d_board.mount_changes[0].new_mounted_object_id == driving_id
        assert d_board.mount_changes[0].new_mounted_decay_eta_ms == remaining_eta

        mounted = PlayerSnapshot(
            entity_id=1,
            x=0,
            y=0,
            facing=1,
            held_object_id=0,
            age=20.0,
            mounted_object_id=driving_id,
            mounted_decay_eta_ms=remaining_eta,
        )
        d_dis = _eval(
            "dismount",
            1,
            0,
            {1: mounted},
            {},
            objs,
            now_ms=now_ms + 50_000,
            t_idx=t_idx,
            bundle=bundle,
        )
        assert len(d_dis.tile_changes) == 1
        assert d_dis.tile_changes[0].new_object_id == parked_id
        assert d_dis.tile_changes[0].decay_eta_ms == remaining_eta


def test_r5_fix3_note_arrow_pvp_transfers_metadata_to_wound_and_clears_bow() -> None:
    """Note Arrow (1624) PvP hit clears attacker bow metadata and transfers it to victim wound."""
    objs = {
        1624: _obj(
            1624,
            "Bow and Arrow with Note",
            raw_description="Bow and Arrow with Note# &written +toolArchery",
            held_in_hand=True,
            deadly_distance=3,
            use_distance=5,
            may_have_metadata=True,
        ),
        749: _obj(
            749,
            "Yew Bow",
            raw_description="Yew Bow#just murdered +neverDrop",
            permanent=True,
            held_in_hand=True,
            may_have_metadata=False,
        ),
        1625: _obj(
            1625,
            "Note Arrow Wound",
            raw_description="Note Arrow Wound# &written",
            permanent=True,
            may_have_metadata=True,
        ),
    }
    bundle = _bundle(objs, (_rule(1624, 0, 749, 1625, last_actor=True),))
    t_idx = build_transition_index(bundle.transitions)

    attacker = PlayerSnapshot(
        entity_id=1, x=0, y=0, facing=1, held_object_id=1624, held_metadata_id=777, age=20.0
    )
    victim = PlayerSnapshot(entity_id=2, x=2, y=0, facing=-1, held_object_id=0, age=20.0)
    deltas = _eval(
        "use", 2, 0, {1: attacker, 2: victim}, {}, objs, now_ms=50_000, t_idx=t_idx, bundle=bundle
    )
    assert len(deltas.held_changes) == 1
    assert deltas.held_changes[0].new_held_object_id == 749
    assert deltas.held_changes[0].held_metadata_id == 0
    assert len(deltas.combat_injuries) == 1
    assert deltas.combat_injuries[0].wound_object_id == 1625
    assert deltas.combat_injuries[0].metadata_id == 777

    entities = EntityTable()
    e_att = entities.spawn_player(1, "att", x=0, y=0, age=20.0)
    e_att.held_object_id = 1624
    e_att.held_metadata_id = 777
    e_vic = entities.spawn_player(2, "vic", x=2, y=0, age=20.0)
    apply_step_deltas(
        deltas=deltas,
        entities=entities,
        grid=ChunkGrid(),
        timing_wheel=DecayTimingWheel(),
        transition_index=t_idx,
        world_bundle=bundle,
        rng_seed=1,
        epoch_seconds=3600,
        now_ms=50_000,
        changed_tiles_by_chunk={},
    )
    assert e_att.held_object_id == 749
    assert e_att.held_metadata_id == 0
    assert getattr(e_vic, "wound_object_id", 0) == 1625
    assert getattr(e_vic, "wound_metadata_id", 0) == 777


def test_r5_fix4_biome_req_enforced_when_biome_known_and_skipped_when_absent() -> None:
    """`+biomeReq<N>` blocks mismatched biomes, allows matching biome, and skips when unknown."""
    objs = {
        100: _obj(100, "Snowball Bundle", held_in_hand=True),
        3266: _obj(
            3266,
            "Snow Wall - Arctic Only",
            raw_description="Snow Wall - Arctic Only# +biomeReq4 +cornerSnow",
            permanent=True,
            blocks_walking=True,
        ),
        101: _obj(101, "Mango Cutting", held_in_hand=True),
        1868: _obj(
            1868,
            "Dry Mango Sapling Cutting - Jungle Only",
            raw_description="Dry Mango Sapling Cutting - Jungle Only# +biomeReq6",
            permanent=True,
        ),
    }
    bundle = _bundle(objs, (_rule(100, 0, 0, 3266), _rule(101, 0, 0, 1868)))
    t_idx = build_transition_index(bundle.transitions)
    p_snow = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=100, age=20.0)
    p_mango = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=101, age=20.0)

    d_bad = _eval(
        "use",
        1,
        0,
        {1: p_snow},
        {(1, 0): TileSnapshot(object_id=0, biome=0)},
        objs,
        t_idx=t_idx,
        bundle=bundle,
    )
    assert not d_bad.tile_changes
    assert any("雪原" in hint for _, hint in d_bad.system_hints)

    d_bad_fn = _eval(
        "use",
        1,
        0,
        {1: p_mango},
        {},
        objs,
        t_idx=t_idx,
        bundle=bundle,
        tile_biome_fn=lambda _x, _y: 5,
    )
    assert not d_bad_fn.tile_changes
    assert any("雨林" in hint for _, hint in d_bad_fn.system_hints)

    d_ok = _eval(
        "use",
        1,
        0,
        {1: p_snow},
        {},
        objs,
        t_idx=t_idx,
        bundle=bundle,
        tile_biome_fn=lambda _x, _y: 4,
    )
    assert len(d_ok.tile_changes) == 1
    assert d_ok.tile_changes[0].new_object_id == 3266

    d_no_biome = _eval("use", 1, 0, {1: p_mango}, {}, objs, t_idx=t_idx, bundle=bundle)
    assert len(d_no_biome.tile_changes) == 1
    assert d_no_biome.tile_changes[0].new_object_id == 1868


def test_r5_fix5_no_back_access_blocks_north_side_put_and_take() -> None:
    """`+noBackAccess` wall shelves block north (`p.y > target_y`) put/take and allow south."""
    objs = {
        3240: _obj(
            3240,
            "Wall Shelf",
            raw_description="Wall Shelf# +causeAutoOrient +noBackAccess",
            permanent=True,
            blocks_walking=True,
            num_slots=4,
            slot_size=2.0,
        ),
        50: _obj(50, "Berry", containable=True, contain_size=1.0),
    }
    shelf_coord: tuple[int, int] = (5, 5)

    for action, held_id, contained in (("put", 50, ()), ("take", 0, (50,))):
        tiles: dict[tuple[int, int], TileSnapshot] = {
            shelf_coord: TileSnapshot(object_id=3240, contained_ids=contained)
        }
        p_north = PlayerSnapshot(entity_id=1, x=5, y=6, facing=1, held_object_id=held_id, age=20.0)
        d_back = _eval(action, 5, 5, {1: p_north}, tiles, objs)
        assert not d_back.tile_changes and not d_back.held_changes
        assert any("背面" in hint for _, hint in d_back.system_hints)

        p_south = PlayerSnapshot(entity_id=1, x=5, y=4, facing=1, held_object_id=held_id, age=20.0)
        d_front = _eval(action, 5, 5, {1: p_south}, tiles, objs)
        assert len(d_front.tile_changes) == 1
        assert len(d_front.held_changes) == 1


def test_r5_fix6_biome_gen_wide_blocker_span_and_chunk_seam_safety() -> None:
    """Wide blockers (Bear Cave 630) reserve blocking span in `occupied` and avoid chunk seams."""
    assert has_blocking_conflict(0, 5, 1, 0, 0, 0, {}) is True
    assert has_blocking_conflict(CHUNK_SIZE - 1, 5, 1, 0, 0, 0, {}) is True
    assert has_blocking_conflict(CHUNK_SIZE - 1, 5, 0, 1, 0, 0, {}) is True

    objs = {
        630: _obj(
            630,
            "Bear Cave",
            permanent=True,
            blocks_walking=True,
            left_blocking_radius=1,
            right_blocking_radius=1,
            map_chance=0.5,
            biomes=(0, 1, 2, 3, 4, 5, 6),
        ),
        701: _obj(
            701, "Loose Twig", blocks_walking=False, map_chance=0.5, biomes=(0, 1, 2, 3, 4, 5, 6)
        ),
    }
    bundle = _bundle(objs)
    grid = ChunkGrid()
    caves_seen = 0
    for cx in range(4):
        for cy in range(4):
            generate_chunk_if_absent(grid, (cx, cy), bundle, world_seed=42)
            base_x, base_y = cx * CHUNK_SIZE, cy * CHUNK_SIZE
            for ly in range(CHUNK_SIZE):
                for lx in range(CHUNK_SIZE):
                    wx, wy = base_x + lx, base_y + ly
                    if grid.get_tile(wx, wy).object_id == 630:
                        caves_seen += 1
                        assert 1 <= lx <= CHUNK_SIZE - 2
                        assert grid.get_tile(wx - 1, wy).object_id == 0
                        assert grid.get_tile(wx + 1, wy).object_id == 0
    assert caves_seen > 0
