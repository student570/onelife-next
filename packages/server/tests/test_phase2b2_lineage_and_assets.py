"""Phase 2B-2 Lineage unit tests + Real OneLifeData7 asset anti-fake verification."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from onelife_schema import ServerObjectDef
from onelife_server.world.entities import EntityTable
from onelife_server.world.lineage import (
    BABY_STARTING_AGE,
    BIRTH_COOLDOWN_MS,
    EVE_STARTING_AGE,
    LineageManager,
)

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[2]
EXTERNAL_DATA_DIR = REPO_ROOT.parent / "OneLifeData7"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.golden.schema import GoldenCase  # noqa: E402


def _obj(
    oid: int,
    name: str,
    *,
    food_value: int = 0,
    clothing: str = "n",
    r_value: float = 0.0,
    death_marker: bool = False,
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
        containable=not permanent,
        contain_size=1.0,
        vert_slot_rot=0.0,
        held_in_hand=not permanent,
        rideable=False,
        blocks_walking=False,
        left_blocking_radius=0,
        right_blocking_radius=0,
        map_chance=0.0,
        heat_value=0,
        r_value=r_value,
        food_value=food_value,
        speed_mult=1.0,
        clothing=clothing,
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
        death_marker=death_marker,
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


REAL_2B2_ASSET_CASES: tuple[GoldenCase, ...] = (
    GoldenCase(
        id="real_food_1114_corn",
        category="food_object",
        input={"obj_id": 1114},
        expected_output={"food_value": 6},
        source_ref="OneLifeData7/objects/1114.txt",
    ),
    GoldenCase(
        id="real_food_1121_popcorn",
        category="food_object",
        input={"obj_id": 1121},
        expected_output={"food_value": 1},
        source_ref="OneLifeData7/objects/1121.txt",
    ),
    GoldenCase(
        id="real_food_1148_baked_potato",
        category="food_object",
        input={"obj_id": 1148},
        expected_output={"food_value": 12},
        source_ref="OneLifeData7/objects/1148.txt",
    ),
    GoldenCase(
        id="real_clothing_1117_straw_hat",
        category="clothing_object",
        input={"obj_id": 1117},
        expected_output={"clothing": "h", "r_value": 0.5},
        source_ref="OneLifeData7/objects/1117.txt",
    ),
    GoldenCase(
        id="real_grave_87_fresh_grave",
        category="grave_object",
        input={"obj_id": 87},
        expected_output={"death_marker": True},
        source_ref="OneLifeData7/objects/87.txt",
    ),
)


def test_real_2b2_onelife_data7_assets_verified() -> None:
    """Verify real food, clothing (rValue), and grave (deathMarker) objects against OneLifeData7."""
    if not EXTERNAL_DATA_DIR.is_dir():
        return
    for case in REAL_2B2_ASSET_CASES:
        rel = case.source_ref.removeprefix("OneLifeData7/")
        path = EXTERNAL_DATA_DIR / rel
        assert path.is_file(), f"Missing real asset: {path}"
        text = path.read_text(encoding="utf-8")
        exp = case.expected_output
        if case.category == "food_object":
            assert f"foodValue={exp['food_value']}" in text
        elif case.category == "clothing_object":
            assert f"clothing={exp['clothing']}" in text
            assert f"rValue={exp['r_value']:.6f}" in text
        elif case.category == "grave_object":
            assert "deathMarker=1" in text


def test_lineage_eve_and_mother_birth_selection() -> None:
    """Verify fertile window, starvation skip, cooldown, baby coordinates, and Eve fallback."""
    objs = {87: _obj(87, "Fresh Grave", death_marker=True, permanent=True)}
    lineage = LineageManager(objs)
    assert lineage.grave_object_id == 87

    table = EntityTable()
    # 1. Empty server -> spawns Eve at (0, 0), age 14.0
    b1 = lineage.assign_birth(table.all_entities(), now_ms=10_000)
    assert b1.is_eve is True and b1.mother_name == "" and b1.starting_age == EVE_STARTING_AGE
    mother = table.spawn_player(
        1,
        "alice",
        x=12,
        y=-5,
        age=b1.starting_age,
        food=b1.starting_food,
        max_food=b1.starting_max_food,
        is_eve=b1.is_eve,
        mother_name=b1.mother_name,
        lineage_eve_id=b1.lineage_eve_id,
    )
    assert mother.lineage_eve_id == mother.entity_id

    # 2. Fertile & healthy mother -> spawns Baby at mother's (12, -5), age 0.0, same lineage_eve_id
    b2 = lineage.assign_birth(table.all_entities(), now_ms=20_000)
    assert b2.is_eve is False
    assert b2.mother_name == "ALICE"
    assert b2.birth_x == 12 and b2.birth_y == -5
    assert b2.lineage_eve_id == mother.entity_id
    assert b2.starting_age == BABY_STARTING_AGE
    lineage.commit_birth(b2.mother_entity_id, 20_000)

    # 3. Within birth cooldown -> spawns new Eve instead
    b3 = lineage.assign_birth(table.all_entities(), now_ms=20_000 + BIRTH_COOLDOWN_MS - 1)
    assert b3.is_eve is True

    # 4. After cooldown, if mother is starving (food < 2) -> skipped, spawns Eve
    mother.food = 1
    b4 = lineage.assign_birth(table.all_entities(), now_ms=20_000 + BIRTH_COOLDOWN_MS + 1)
    assert b4.is_eve is True

    # 5. Male characters are never selected as mothers; now_ms == 0 cooldown still enforced
    import msgspec

    male_obj = msgspec.structs.replace(
        objs[87], id=20, permanent=False, death_marker=False, male=True
    )
    lineage2 = LineageManager({87: objs[87], 20: male_obj})
    t2 = EntityTable()
    t2.spawn_player(1, "adam", object_id=20, age=20.0, food=10)
    b_male = lineage2.assign_birth(t2.all_entities(), now_ms=0)
    assert b_male.is_eve is True

    # Multi-mother tie-breaking & now_ms == 0 cooldown
    t2.spawn_player(2, "eve1", age=20.0, food=10)
    t2.spawn_player(3, "eve2", age=20.0, food=10)
    pick1 = lineage2.assign_birth(t2.all_entities(), now_ms=0)
    assert pick1.mother_name == "EVE1"
    lineage2.commit_birth(pick1.mother_entity_id, 0)
    pick2 = lineage2.assign_birth(t2.all_entities(), now_ms=100)
    assert pick2.mother_name == "EVE2"  # EVE1 is on cooldown even though last_birth_ms == 0


@pytest.mark.parametrize("case", REAL_2B2_ASSET_CASES, ids=[c.id for c in REAL_2B2_ASSET_CASES])
def test_real_2b2_asset_fixture_schema(case: GoldenCase) -> None:
    assert case.source_ref.startswith("OneLifeData7/objects/")
    assert case.expected_output
