"""Phase 2C-3.5 Layer 1 Golden Regression execution (80 Engine Semantic Contract cases)."""

from __future__ import annotations

from typing import cast

import pytest
from onelife_schema import ServerObjectDef
from onelife_server.core.containers import (
    can_put_in_container,
    stretch_eta_on_put,
    transform_container_contents,
)
from onelife_server.core.movement import compute_effective_speed_tps, validate_player_move
from onelife_server.core.physiology import compute_food_capacity, compute_hunger_rate_multiplier
from onelife_server.core.social import BondPeerSnapshot, can_form_bond, compute_social_modifiers

from packages.server.tests.golden_cases_2c3_layer1 import GOLDEN_2C3_LAYER1_CASES
from tests.golden.schema import GoldenCase


def _as_int(v: object) -> int:
    assert isinstance(v, (int, float)) and not isinstance(v, bool)
    return int(v)


def _as_float(v: object) -> float:
    assert isinstance(v, (int, float)) and not isinstance(v, bool)
    return float(v)


def _as_int_list(v: object) -> list[int]:
    assert isinstance(v, list)
    return [_as_int(x) for x in cast(list[object], v)]


def _as_str_map(v: object) -> dict[int, str]:
    assert isinstance(v, dict)
    return {_as_int(k): str(val) for k, val in cast(dict[object, object], v).items()}


def _obj(
    oid: int,
    *,
    num_slots: int = 0,
    slot_size: float = 0.0,
    contain_size: float = 1.0,
    slots_locked: bool = False,
) -> ServerObjectDef:
    return ServerObjectDef(
        id=oid,
        raw_description=f"Obj{oid}",
        base_name=f"Obj{oid}",
        biomes=(0,),
        permanent=False,
        min_pickup_age=0,
        max_pickup_age=-1,
        containable=contain_size > 0.0,
        contain_size=contain_size,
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
        num_slots=num_slots,
        slot_size=slot_size,
        slot_time_stretch=1.0,
        slots_locked=slots_locked,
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


@pytest.mark.parametrize(
    "case", GOLDEN_2C3_LAYER1_CASES, ids=[c.id for c in GOLDEN_2C3_LAYER1_CASES]
)
def test_phase2c3_golden_layer1_contracts(case: GoldenCase) -> None:
    assert "OneLifeData7/" not in case.source_ref
    inp = case.input
    exp = case.expected_output

    if case.category == "physiology_capacity":
        assert compute_food_capacity(_as_float(inp["age"])) == _as_int(exp["max_food"])
    elif case.category == "physiology_hunger_rate":
        assert compute_hunger_rate_multiplier(_as_float(inp["temperature"])) == pytest.approx(
            _as_float(exp["hunger_mult"])
        )
    elif case.category == "container_stretch":
        got = stretch_eta_on_put(
            _as_int(inp["raw_eta_ms"]),
            _as_int(inp["now_ms"]),
            _as_float(inp["slot_time_stretch"]),
        )
        assert got == _as_int(exp["stretched_eta_ms"])
    elif case.category == "container_guard":
        cid = _as_int(inp["container_id"])
        iid = _as_int(inp["item_id"])
        c_obj = _obj(
            cid,
            num_slots=_as_int(inp["num_slots"]),
            slot_size=_as_float(inp["slot_size"]),
            slots_locked=bool(inp["slots_locked"]),
        )
        i_obj = _obj(iid, contain_size=_as_float(inp["item_size"]))
        cur = tuple(_as_int_list(inp["contained"]))
        held_c = tuple(_as_int_list(inp["held_contained"]))
        if held_c:
            from onelife_schema import TileAction
            from onelife_server.core.step_kernel import (
                PlayerSnapshot,
                SimInputCommand,
                TileSnapshot,
                evaluate_tick_commands,
            )

            deltas = evaluate_tick_commands(
                commands=(SimInputCommand(1, 1, TileAction(seq=1, action="put", x=1, y=0)),),
                players={
                    1: PlayerSnapshot(
                        entity_id=1,
                        x=0,
                        y=0,
                        facing=1,
                        held_object_id=iid,
                        held_contained_ids=held_c,
                    )
                },
                tiles={(1, 0): TileSnapshot(object_id=cid, contained_ids=cur)},
                world_objects={cid: c_obj, iid: i_obj},
                now_ms=1000,
            )
            allowed = bool(deltas.tile_changes)
        else:
            allowed = can_put_in_container(c_obj, i_obj, cur, container_id=cid, item_id=iid)
        assert allowed is bool(exp["allowed"])
    elif case.category == "container_shrink_overflow":
        cid = _as_int(inp["container_id"])
        objs = {
            cid: _obj(cid, num_slots=2, slot_size=1.0),
            99: _obj(99, num_slots=1, slot_size=1.0),
            20: _obj(20),
            21: _obj(21),
        }
        cur = tuple(_as_int_list(inp["contained"]))
        kept_ids, _, overflow = transform_container_contents(objs, cid, 99, cur, (5000, 6000), 1000)
        assert list(kept_ids) == _as_int_list(exp["kept"])
        assert [oid for oid, _ in overflow] == _as_int_list(exp["overflow"])
    elif case.category == "social_bond_cap":
        ok, _ = can_form_bond(
            _as_str_map(inp["a_bonds"]),
            _as_str_map(inp["b_bonds"]),
            str(inp["bond_type"]),
            _as_int(inp["pa"]),
            _as_int(inp["pb"]),
        )
        assert ok is bool(exp["allowed"])
    elif case.category == "social_modifiers":
        bonds = _as_str_map(inp["bonds"])
        dist = _as_int(inp["peer_dist"])
        me = BondPeerSnapshot(entity_id=1, x=0, y=0, age=20.0, temperature=0.5)
        peers = {
            pid: BondPeerSnapshot(entity_id=pid, x=dist, y=0, age=20.0, temperature=0.5)
            for pid in bonds
        }
        mods = compute_social_modifiers(me, bonds, peers)
        assert mods.hunger_reduction == pytest.approx(_as_float(exp["hunger_reduction"]))
        assert mods.speed_bonus == pytest.approx(_as_float(exp["speed_bonus"]))
    elif case.category == "movement_speed":
        got_tps = compute_effective_speed_tps(
            _as_float(inp["speed_mult"]), _as_float(inp["social_speed_bonus"])
        )
        assert got_tps == pytest.approx(_as_float(exp["tps"]))
    elif case.category == "movement_step":
        res = validate_player_move(
            cur_x=_as_int(inp["cur_x"]),
            cur_y=_as_int(inp["cur_y"]),
            cur_facing=1,
            target_x=_as_int(inp["target_x"]),
            target_y=_as_int(inp["target_y"]),
            now_ms=_as_int(inp["now_ms"]),
            speed_mult=_as_float(inp["speed_mult"]),
            social_speed_bonus=_as_float(inp["social_bonus"]),
            last_move_ms=_as_int(inp["last_move_ms"]),
            move_budget_tiles=_as_float(inp["budget"]),
        )
        assert res.allowed is bool(exp["allowed"])
        assert (res.new_x, res.new_y) == (_as_int(exp["new_x"]), _as_int(exp["new_y"]))
    else:
        raise AssertionError(f"Unknown category: {case.category}")
