"""Pure Functional Core for Phase 2B-2 player physiology (Aging / Hunger / Temp / YUM).

Strictly pure functions (zero I/O, zero mutable state), matching `../OneLife/server/server.cpp`:
- `SECONDS_PER_YEAR = 60.0` (`server.cpp:104`, `getAgeRate()` `4170`)
- `FORCE_DEATH_AGE = 60.0` (`server.cpp:125, 4267`)
- `compute_food_capacity(age)` (`server.cpp:4391-4411`)
- `compute_clothing_r()` & `r_combine()` (`server.cpp:4774-4827`)
- `evaluate_eat()` & `+YUM` bonus chain (`server.cpp:8301-8320`)
"""

from __future__ import annotations

from collections.abc import Mapping

import msgspec
from onelife_schema import ServerObjectDef

SECONDS_PER_YEAR: float = 60.0
FORCE_DEATH_AGE: float = 60.0
R_AIR: float = 0.04
BASE_HUNGER_INTERVAL_SEC: float = 15.0

# Clothing slot insulation weights (`../OneLife/server/server.cpp:4793-4798`).
# Note: all 6 slots sum to 1.10 and are clamped to 1.0 in `compute_clothing_r()`,
# matching the exact weights in `server.cpp:4793-4826`.
CLOTHING_SLOT_WEIGHTS: dict[str, float] = {
    "h": 0.25,  # hat
    "t": 0.35,  # tunic / chest
    "b": 0.20,  # bottom / butt
    "s": 0.10,  # front shoe
    "s2": 0.10,  # back shoe
    "p": 0.10,  # backpack
}


class EatOutcome(msgspec.Struct, frozen=True):
    """Immutable result of eating a food item."""

    ate: bool
    new_food: int
    new_yum_bonus: int
    was_yummy: bool
    new_eaten_food_ids: frozenset[int]


class PhysiologyStepOutcome(msgspec.Struct, frozen=True):
    """Immutable result of advancing one player's physiology by `dt_sec`."""

    new_age: float
    new_food: int
    new_max_food: int
    new_yum_bonus: int
    new_temperature: float
    new_hunger_acc_sec: float
    death_reason: str | None


def advance_age(
    age: float,
    dt_sec: float,
    *,
    seconds_per_year: float = SECONDS_PER_YEAR,
) -> float:
    """Advance player age (`../OneLife/server/server.cpp:4170, 4218-4267`)."""
    if dt_sec <= 0.0:
        return min(FORCE_DEATH_AGE, max(0.0, age))
    rate = 1.0 / max(0.01, seconds_per_year)
    return min(FORCE_DEATH_AGE, max(0.0, age + dt_sec * rate))


def compute_food_capacity(age: float) -> int:
    """Compute max food bars by age (`../OneLife/server/server.cpp:4391-4411`)."""
    age_years = max(0, round(age))
    if age_years < 44:
        capped = min(age_years, 16)
        return capped + 4
    return max(4, 60 - age_years + 4)


def r_combine(ra: float, rb: float) -> float:
    """Combine two thermal insulation R-values (`../OneLife/server/server.cpp:4784`)."""
    ca = max(0.0, min(1.0, ra))
    cb = max(0.0, min(1.0, rb))
    return 1.0 - (1.0 - ca) * (1.0 - cb)


def compute_clothing_r(clothing_r_values: Mapping[str, float]) -> float:
    """Compute total clothing insulation R-value (`../OneLife/server/server.cpp:4791-4827`)."""
    clothing_r = 0.0
    for slot_key, r_val in clothing_r_values.items():
        weight = CLOTHING_SLOT_WEIGHTS.get(slot_key, 0.0)
        if weight > 0.0 and r_val > 0.0:
            clothing_r += weight * max(0.0, min(1.0, r_val))
    return r_combine(R_AIR, min(1.0, clothing_r))


def compute_temperature(
    ground_heat: float,
    nearby_heat: float,
    clothing_r: float,
) -> float:
    """Compute insulated player temperature in `[0.0, 1.0]` (`0.5` = comfortable)."""
    ambient = max(0.0, min(1.0, 0.5 + ground_heat * 0.25 + nearby_heat))
    insulation = max(0.0, min(1.0, clothing_r))
    return max(0.0, min(1.0, 0.5 + (ambient - 0.5) * (1.0 - insulation)))


def compute_hunger_rate_multiplier(temperature: float) -> float:
    """Compute hunger drain multiplier from temperature deviation around `0.5`."""
    return 1.0 + 3.0 * abs(temperature - 0.5)


def evaluate_eat(
    food_obj: ServerObjectDef,
    *,
    current_food: int,
    max_food: int,
    yum_bonus: int,
    eaten_food_ids: frozenset[int],
    yum_bonus_cap: int = -1,
) -> EatOutcome:
    """Evaluate eating `food_obj` (`../OneLife/server/server.cpp:208, 8229-8320, 28878`).

    - Rejects eating when `current_food >= max_food` (`server.cpp:28878`).
    - Normalizes `useDummy` objects to `use_dummy_parent` so multi-bite foods do not
      re-trigger `+YUM` (`server.cpp:8229-8231`).
    - `canYumChainBreak` defaults to `0` (`server.cpp:208`): repeating a food grants no
      bonus without breaking the prior YUM chain.
    """
    if food_obj.food_value <= 0 or current_food >= max_food:
        return EatOutcome(
            ate=False,
            new_food=current_food,
            new_yum_bonus=yum_bonus,
            was_yummy=False,
            new_eaten_food_ids=eaten_food_ids,
        )

    base_food_id = (
        food_obj.use_dummy_parent
        if (food_obj.is_use_dummy and food_obj.use_dummy_parent > 0)
        else food_obj.id
    )
    was_yummy = base_food_id not in eaten_food_ids
    new_eaten = eaten_food_ids | {base_food_id} if was_yummy else eaten_food_ids
    new_yum = yum_bonus
    if was_yummy:
        chain_bonus = max(0, len(new_eaten) - 1)
        if yum_bonus_cap >= 0:
            chain_bonus = min(chain_bonus, yum_bonus_cap)
        new_yum += chain_bonus

    new_food = min(max_food, current_food + food_obj.food_value)
    return EatOutcome(
        ate=True,
        new_food=new_food,
        new_yum_bonus=new_yum,
        was_yummy=was_yummy,
        new_eaten_food_ids=new_eaten,
    )


def step_physiology(
    *,
    age: float,
    food: int,
    yum_bonus: int,
    hunger_acc_sec: float,
    dt_sec: float,
    ground_heat: float,
    nearby_heat: float,
    clothing_r: float,
    seconds_per_year: float = SECONDS_PER_YEAR,
    base_hunger_interval_sec: float = BASE_HUNGER_INTERVAL_SEC,
    temp_delta: float = 0.0,
) -> PhysiologyStepOutcome:
    """Advance player age, temperature, hunger, and check starvation / old-age death."""
    new_age = advance_age(age, dt_sec, seconds_per_year=seconds_per_year)
    new_max_food = compute_food_capacity(new_age)
    new_temp = max(
        0.0, min(1.0, compute_temperature(ground_heat, nearby_heat, clothing_r) + temp_delta)
    )

    new_food = min(food, new_max_food)
    new_yum = yum_bonus
    new_acc = hunger_acc_sec + max(0.0, dt_sec) * compute_hunger_rate_multiplier(new_temp)
    interval = max(0.1, base_hunger_interval_sec)

    while new_acc >= interval:
        new_acc -= interval
        if new_yum > 0:
            new_yum -= 1
        elif new_food > 0:
            new_food -= 1

    death_reason: str | None = None
    if new_age >= FORCE_DEATH_AGE:
        death_reason = "old_age"
    elif new_food <= 0:
        death_reason = "starvation"

    return PhysiologyStepOutcome(
        new_age=new_age,
        new_food=new_food,
        new_max_food=new_max_food,
        new_yum_bonus=new_yum,
        new_temperature=new_temp,
        new_hunger_acc_sec=new_acc,
        death_reason=death_reason,
    )
