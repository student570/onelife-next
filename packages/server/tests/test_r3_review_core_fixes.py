"""Regression tests for R3 Track A core crafting, container, movement, combat & compiler fixes."""

from __future__ import annotations

import os
import random
from collections.abc import Mapping
from pathlib import Path

import msgspec
import pytest
from onelife_asset_compiler.expanders.used_transition_expander import (
    expand_used_object_transitions,
)
from onelife_asset_compiler.parsers._objects_parser_helpers import parse_tags
from onelife_asset_compiler.parsers.objects_parser import parse_object_txt
from onelife_schema import (
    ObjectDef,
    ObjectTags,
    PlayerMove,
    ServerObjectDef,
    ServerWorldBundle,
    TileAction,
    TransitionRule,
)
from onelife_server.core.container_mount_ops import try_put_mounted, try_take_mounted
from onelife_server.core.containers import (
    compute_effective_speed_mult,
    is_never_drop,
    stretch_eta_tuple,
)
from onelife_server.core.step_kernel import evaluate_tick_commands
from onelife_server.core.step_types import (
    AuditEventDelta,
    HeldChangedDelta,
    MountChangedDelta,
    PlayerSnapshot,
    SimInputCommand,
    TileSnapshot,
)
from onelife_server.core.transition_engine import build_transition_index, evaluate_transition


def _rng() -> random.Random:
    return random.Random(7)  # noqa: S311


_SOBJ_FALSE = (
    "permanent rideable blocks_walking slots_locked is_person person_no_spawn male "
    "death_marker home_marker floor floor_hugging wall_layer apocalypse_trigger "
    "monument_step monument_done monument_call var_is_numeral use_var_serial_numbers"
).split()
_SOBJ_ZERO = (
    "min_pickup_age left_blocking_radius right_blocking_radius heat_value "
    "food_value deadly_distance num_slots race become_use_target"
).split()
_SOBJ_ONE = "contain_size speed_mult use_distance slot_size slot_time_stretch num_uses use_chance"
_SOBJ_ZFLT = "vert_slot_rot map_chance r_value"


def _sobj(oid: int, name: str, **kw: object) -> ServerObjectDef:
    base: dict[str, object] = {
        **dict.fromkeys(_SOBJ_FALSE, False),
        **dict.fromkeys(_SOBJ_ZERO, 0),
        **dict.fromkeys(_SOBJ_ONE.split(), 1),
        **dict.fromkeys(_SOBJ_ZFLT.split(), 0.0),
        "id": oid,
        "raw_description": name,
        "base_name": name,
        "biomes": (0,),
        "max_pickup_age": -1,
        "containable": True,
        "held_in_hand": True,
        "clothing": "n",
    }
    base.update(kw)
    return msgspec.convert(base, ServerObjectDef)


def _odef(oid: int, name: str, **kw: object) -> ObjectDef:
    z = "heat_value food_value deadly_distance num_slots".split()
    zf = (
        "map_chance r_value held_offset_x held_offset_y clothing_offset_x clothing_offset_y".split()
    )
    o = "speed_mult use_distance slot_size slot_time_stretch num_uses use_chance".split()
    base: dict[str, object] = {
        **dict.fromkeys(z, 0),
        **dict.fromkeys(zf, 0.0),
        **dict.fromkeys(o, 1),
        "id": oid,
        "tags": ObjectTags(raw_description=name, base_name=name),
        "clothing": "n",
        "slots_locked": False,
        "slots": (),
        "layers": (),
    }
    base.update(kw)
    return msgspec.convert(base, ObjectDef)


def _rule(actor: int, target: int, new_actor: int, new_target: int, **kw: object) -> TransitionRule:
    bf = (
        "reverse_use_actor reverse_use_target no_use_actor "
        "no_use_target last_use_actor last_use_target"
    ).split()
    zi = "auto_decay_seconds epoch_auto_decay move desired_move_dist".split()
    base: dict[str, object] = {
        **dict.fromkeys(bf, False),
        **dict.fromkeys(zi, 0),
        "actor": actor,
        "target": target,
        "new_actor": new_actor,
        "new_target": new_target,
        "actor_min_use_fraction": 0.0,
        "target_min_use_fraction": 0.0,
    }
    base.update(kw)
    return msgspec.convert(base, TransitionRule)


def _bundle(
    objects: dict[int, ServerObjectDef],
    transitions: tuple[TransitionRule, ...],
) -> ServerWorldBundle:
    return ServerWorldBundle(3, 437, "r3-test", objects, {}, transitions, {})


class _DenyDropPropertyGuard:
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
        del entity_id, x, y, local_tiles
        return "该领地受保护，你没有放置权限" if action == "drop" else None


# P1-1: Expanded last_use rules clear min_use_fraction & engine exempts


def test_p1_1_last_use_expansion_clears_min_use_fraction_and_evaluates() -> None:
    objs = {
        10: _odef(10, "Bucket", num_uses=4, use_dummy_ids=(101, 102, 103)),
        101: _odef(101, "Bucket#1", is_use_dummy=True, use_dummy_parent=10, use_dummy_index=0),
        20: _odef(20, "Well", num_uses=4, use_dummy_ids=(201, 202, 203)),
        201: _odef(201, "Well#1", is_use_dummy=True, use_dummy_parent=20, use_dummy_index=0),
        30: _odef(30, "EmptyBucket"),
        40: _odef(40, "DryWell"),
    }
    _, exp_la = expand_used_object_transitions(
        [_rule(10, 20, 30, 40, actor_min_use_fraction=0.5, last_use_actor=True)], objs
    )
    la_rules = [r for r in exp_la if r.actor == 101 and r.target == 20]
    assert len(la_rules) == 1 and la_rules[0].actor_min_use_fraction == 0.0

    _, exp_lt = expand_used_object_transitions(
        [_rule(10, 20, 30, 40, target_min_use_fraction=0.5, last_use_target=True)], objs
    )
    lt_rules = [r for r in exp_lt if r.actor == 10 and r.target == 201]
    assert len(lt_rules) == 1 and lt_rules[0].target_min_use_fraction == 0.0

    _, exp_both = expand_used_object_transitions(
        [
            _rule(
                10,
                20,
                30,
                40,
                actor_min_use_fraction=0.5,
                target_min_use_fraction=0.5,
                last_use_actor=True,
                last_use_target=True,
            )
        ],
        objs,
    )
    assert len(exp_both) == 1
    assert exp_both[0].actor == 101 and exp_both[0].target == 201
    assert exp_both[0].actor_min_use_fraction == 0.0 and exp_both[0].target_min_use_fraction == 0.0

    sobjs = {
        10: _sobj(10, "Bucket", num_uses=4, use_dummy_ids=(101, 102, 103)),
        101: _sobj(101, "Bucket#1", is_use_dummy=True, use_dummy_parent=10, use_dummy_index=0),
        20: _sobj(20, "Well", num_uses=4, use_dummy_ids=(201, 202, 203)),
        201: _sobj(201, "Well#1", is_use_dummy=True, use_dummy_parent=20, use_dummy_index=0),
        30: _sobj(30, "EmptyBucket"),
        40: _sobj(40, "DryWell"),
    }
    bundle = _bundle(sobjs, tuple(exp_both))
    idx = build_transition_index(bundle.transitions)
    out = evaluate_transition(idx, bundle, actor_id=101, target_id=201, rng=_rng())
    assert out.matched and out.new_actor == 30 and out.new_target == 40


def test_p1_1_transition_engine_defensively_exempts_last_use_min_use_fraction() -> None:
    sobjs = {
        10: _sobj(10, "Bucket", num_uses=4, use_dummy_ids=(101,)),
        101: _sobj(101, "Bucket#1", is_use_dummy=True, use_dummy_parent=10, use_dummy_index=0),
        20: _sobj(20, "Target"),
        30: _sobj(30, "EmptyBucket"),
    }
    bundle_la = _bundle(
        sobjs, (_rule(101, 20, 30, 20, actor_min_use_fraction=0.5, last_use_actor=True),)
    )
    out_la = evaluate_transition(
        build_transition_index(bundle_la.transitions),
        bundle_la,
        actor_id=101,
        target_id=20,
        rng=_rng(),
        last_use_actor=True,
    )
    assert out_la.matched

    bundle_norm = _bundle(sobjs, (_rule(101, 20, 30, 20, actor_min_use_fraction=0.5),))
    out_norm = evaluate_transition(
        build_transition_index(bundle_norm.transitions),
        bundle_norm,
        actor_id=101,
        target_id=20,
        rng=_rng(),
    )
    assert not out_norm.matched


# P1-2: +neverDrop tag parsed in compiler and blocked on drop/swap/put


def test_p1_2_never_drop_parsed_and_blocked_on_drop_swap_put() -> None:
    assert parse_tags("Bloody Knife# offScreenSound_red +neverDrop", False).never_drop is True
    assert parse_tags("Knife", False).never_drop is False

    manual = _sobj(750, "Bloody Knife", raw_description="Bloody Knife# +neverDrop")
    assert manual.never_drop is False and is_never_drop(manual) is True

    data7 = os.environ.get("ONELIFE_DATA7_DIR")
    if data7 and (Path(data7) / "objects" / "750.txt").is_file():
        parsed = parse_object_txt((Path(data7) / "objects" / "750.txt").read_text(encoding="utf-8"))
        assert parsed.tags.never_drop is True

    objs = {
        750: _sobj(
            750, "Bloody Knife", raw_description="Bloody Knife# +neverDrop", never_drop=True
        ),
        100: _sobj(100, "Stone"),
        200: _sobj(200, "Basket", num_slots=3, slot_size=2.0),
    }
    p = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=750, age=20.0)

    d_drop = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="drop", x=1, y=0)),),
        players={1: p},
        tiles={},
        world_objects=objs,
        now_ms=1_000,
    )
    assert not d_drop.held_changes and not d_drop.tile_changes

    d_swap = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="swap", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): TileSnapshot(object_id=100)},
        world_objects=objs,
        now_ms=1_000,
    )
    assert not d_swap.held_changes and not d_swap.tile_changes

    d_put = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=3, action="put", x=1, y=0)),),
        players={1: p},
        tiles={(1, 0): TileSnapshot(object_id=200)},
        world_objects=objs,
        now_ms=1_000,
    )
    assert not d_put.held_changes and not d_put.tile_changes


# P1-3: Per-tile harmonic mean floor speed_mult prevents 1-tile road exploit


def test_p1_3_path_floor_speed_mult_prevents_single_road_tile_exploit() -> None:
    objs = {500: _sobj(500, "Stone Road", floor=True, speed_mult=1.5)}
    p = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=0,
        age=20.0,
        speed_mult=1.0,
        move_budget_tiles=0.0,
        last_move_ms=1_000,
    )
    move_cmd = (SimInputCommand(1, 1, PlayerMove(seq=1, target_x=10, target_y=0)),)

    d_start = evaluate_tick_commands(
        commands=move_cmd,
        players={1: p},
        tiles={(0, 0): TileSnapshot(object_id=0, floor_id=500)},
        world_objects=objs,
        now_ms=3_000,
    )
    assert not d_start.moves and 1 in d_start.rejected_move_eids

    d_end = evaluate_tick_commands(
        commands=move_cmd,
        players={1: p},
        tiles={(10, 0): TileSnapshot(object_id=0, floor_id=500)},
        world_objects=objs,
        now_ms=3_000,
    )
    assert not d_end.moves and 1 in d_end.rejected_move_eids

    full_road = {(x, 0): TileSnapshot(object_id=0, floor_id=500) for x in range(1, 11)}
    d_full = evaluate_tick_commands(
        commands=move_cmd,
        players={1: p},
        tiles=full_road,
        world_objects=objs,
        now_ms=3_000,
    )
    assert len(d_full.moves) == 1 and d_full.moves[0].new_x == 10


# P1-4: Mounted vehicle still applies held heavy item speed_mult < 1.0


def test_p1_4_mounted_player_retains_heavy_held_item_slowdown() -> None:
    objs = {
        1: _sobj(1, "Horse", rideable=True, speed_mult=1.5),
        2: _sobj(2, "Heavy Cart", speed_mult=0.5),
        3: _sobj(3, "Immobile Boulder", speed_mult=0.0),
        4: _sobj(4, "Light Charm", speed_mult=1.2),
    }
    assert compute_effective_speed_mult(objs, {}, 1, held_object_id=2) == pytest.approx(0.75)
    assert compute_effective_speed_mult(objs, {}, 1, held_object_id=3) == 0.0
    assert compute_effective_speed_mult(objs, {}, 1, held_object_id=4) == pytest.approx(1.5)
    assert compute_effective_speed_mult(objs, {}, 0, held_object_id=2) == pytest.approx(0.5)
    assert compute_effective_speed_mult(objs, {}, 0, held_object_id=4) == pytest.approx(1.2)


# P2-1: Carrying a baby into protected property still allows dropping baby


def test_p2_1_baby_drop_exempt_from_property_guard() -> None:
    objs = {100: _sobj(100, "Stone")}
    guard = _DenyDropPropertyGuard()
    parent = PlayerSnapshot(
        entity_id=1, x=5, y=5, facing=1, held_object_id=0, age=25.0, held_player_id=2
    )
    baby = PlayerSnapshot(
        entity_id=2, x=5, y=5, facing=1, held_object_id=0, age=1.0, carried_by_entity_id=1
    )

    d_baby = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="drop", x=5, y=5)),),
        players={1: parent, 2: baby},
        tiles={},
        world_objects=objs,
        now_ms=1_000,
        property_guard=guard,
    )
    assert len(d_baby.carry_changes) == 1 and d_baby.carry_changes[0].carrying is False
    assert not d_baby.system_hints

    holder = PlayerSnapshot(entity_id=1, x=5, y=5, facing=1, held_object_id=100, age=25.0)
    d_obj = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="drop", x=5, y=5)),),
        players={1: holder},
        tiles={},
        world_objects=objs,
        now_ms=1_000,
        property_guard=guard,
    )
    assert not d_obj.tile_changes and len(d_obj.system_hints) == 1


# P2-2: Outer container slot_time_stretch scales & unscales nested L2 sub ETAs


def test_p2_2_nested_sub_container_etas_stretched_and_unstretched() -> None:
    assert stretch_eta_tuple((), 1_000, 0.25) == ()
    stretched = stretch_eta_tuple((11_000, 0), 1_000, 0.25)
    assert stretched == (41_000, 0)
    assert stretch_eta_tuple(stretched, 5_000, 0.25, unstretch=True) == (14_000, 0)

    objs = {
        10: _sobj(
            10, "Cooler Cart", num_slots=4, slot_size=3.0, slot_time_stretch=0.25, rideable=True
        ),
        20: _sobj(20, "Basket", num_slots=3, slot_size=1.0, contain_size=2.0),
        30: _sobj(30, "Berry", contain_size=0.5),
    }
    p_hold = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=20,
        held_contained_ids=(30,),
        held_contained_etas_ms=(11_000,),
        age=20.0,
    )
    d_put = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=1, action="put", x=1, y=0)),),
        players={1: p_hold},
        tiles={(1, 0): TileSnapshot(object_id=10)},
        world_objects=objs,
        now_ms=1_000,
    )
    assert len(d_put.tile_changes) == 1
    assert d_put.tile_changes[0].contained_sub_etas_ms == ((41_000,),)

    p_empty = PlayerSnapshot(entity_id=1, x=0, y=0, facing=1, held_object_id=0, age=20.0)
    tile_after = TileSnapshot(
        object_id=10,
        contained_ids=(20,),
        contained_decay_etas_ms=(0,),
        contained_sub_ids=((30,),),
        contained_sub_etas_ms=((41_000,),),
    )
    d_take = evaluate_tick_commands(
        commands=(SimInputCommand(1, 1, TileAction(seq=2, action="take", x=1, y=0)),),
        players={1: p_empty},
        tiles={(1, 0): tile_after},
        world_objects=objs,
        now_ms=5_000,
    )
    assert len(d_take.held_changes) == 1
    assert d_take.held_changes[0].new_held_contained_etas_ms == (14_000,)

    p_mounted = PlayerSnapshot(
        entity_id=1,
        x=0,
        y=0,
        facing=1,
        held_object_id=20,
        held_contained_ids=(30,),
        held_contained_etas_ms=(11_000,),
        mounted_object_id=10,
        age=20.0,
    )
    players_m: dict[int, PlayerSnapshot] = {1: p_mounted}
    held_m: list[HeldChangedDelta] = []
    mount_m: list[MountChangedDelta] = []
    audit_m: list[AuditEventDelta] = []
    assert try_put_mounted(
        p=p_mounted,
        i_obj=objs[20],
        has_sub=False,
        world_objects=objs,
        now_ms=1_000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=players_m,
        held_changes=held_m,
        mount_changes=mount_m,
        audit_events=audit_m,
    )
    assert players_m[1].mounted_contained_sub_etas_ms == ((41_000,),)

    assert try_take_mounted(
        msg=TileAction(seq=3, action="take", x=0, y=0),
        p=players_m[1],
        world_objects=objs,
        now_ms=5_000,
        auto_decay_eta_fn=lambda _oid: 0,
        local_players=players_m,
        held_changes=held_m,
        mount_changes=mount_m,
        audit_events=audit_m,
    )
    assert players_m[1].held_contained_etas_ms == (14_000,)
