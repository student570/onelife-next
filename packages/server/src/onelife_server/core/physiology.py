"""Pure Functional Core for Phase 2B-2 player physiology (Aging / Hunger / Temp / YUM).

Strictly pure functions (zero I/O, zero mutable state), matching `../OneLife/server/server.cpp`:
- `SECONDS_PER_YEAR = 60.0` (`server.cpp:104`, `getAgeRate()` `4170`)
- `FORCE_DEATH_AGE = 60.0` (`server.cpp:125, 4267`)
- `compute_food_capacity(age)` (`server.cpp:4391-4411`)
- `compute_clothing_r()` & `r_combine()` (`server.cpp:4774-4827`)
- `evaluate_eat()` & `+YUM` bonus chain (`server.cpp:8301-8320`)
"""

from __future__ import annotations

import math
from collections.abc import Mapping

import msgspec
from onelife_schema import ServerObjectDef

SECONDS_PER_YEAR: float = 60.0
FORCE_DEATH_AGE: float = 60.0
R_AIR: float = 0.04
BASE_HUNGER_INTERVAL_SEC: float = 15.0
STARVATION_GRACE_MS: int = 5000
CRAVING_BONUS_YUM: int = 2
GROUND_HEAT_LINEAR_BOUND: float = 1.5
GROUND_HEAT_MAX_TAIL: float = 0.35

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
    satisfied_craving: bool = False
    new_yum_chain: int = 0
    was_meh: bool = False


class PhysiologyStepOutcome(msgspec.Struct, frozen=True):
    """Immutable result of advancing one player's physiology by `dt_sec`."""

    new_age: float
    new_food: int
    new_max_food: int
    new_yum_bonus: int
    new_temperature: float
    new_hunger_acc_sec: float
    death_reason: str | None
    new_starving_since_ms: int = 0


def _finite_or(val: float, default: float) -> float:
    return val if math.isfinite(val) else default


def normalize_ground_heat(ground_heat: float) -> float:
    """Smoothly compress extreme raw OneLifeData7 ground_heat into [-1.85, 1.85].

    Preserves values within `[-1.5, 1.5]` verbatim so temperate/arctic ranges and existing
    unit tests remain exact, while preventing desert/jungle saturation from defeating shelter
    insulation (`indoor_r`) and clothing effects.
    """
    safe_gh = _finite_or(ground_heat, 0.0)
    abs_gh = abs(safe_gh)
    if abs_gh <= GROUND_HEAT_LINEAR_BOUND:
        return safe_gh
    compressed = GROUND_HEAT_LINEAR_BOUND + GROUND_HEAT_MAX_TAIL * math.tanh(
        (abs_gh - GROUND_HEAT_LINEAR_BOUND) / 10.0
    )
    return math.copysign(compressed, safe_gh)


def advance_age(
    age: float,
    dt_sec: float,
    *,
    seconds_per_year: float = SECONDS_PER_YEAR,
) -> float:
    """Advance player age (`../OneLife/server/server.cpp:4170, 4218-4267`)."""
    safe_age = _finite_or(age, 0.0)
    safe_dt = _finite_or(dt_sec, 0.0)
    safe_spy = _finite_or(seconds_per_year, SECONDS_PER_YEAR)
    if safe_dt <= 0.0:
        return min(FORCE_DEATH_AGE, max(0.0, safe_age))
    rate = 1.0 / max(0.01, safe_spy)
    return min(FORCE_DEATH_AGE, max(0.0, safe_age + safe_dt * rate))


def compute_food_capacity(age: float) -> int:
    """Compute max food bars by age (`../OneLife/server/server.cpp:4391-4411`)."""
    safe_age = _finite_or(age, 0.0)
    age_years = max(0, int(safe_age))
    if age_years < 44:
        capped = min(age_years, 16)
        return capped + 4
    return max(4, 60 - age_years + 4)


def r_combine(ra: float, rb: float) -> float:
    """Combine two thermal insulation R-values (`../OneLife/server/server.cpp:4784`)."""
    ca = max(0.0, min(1.0, _finite_or(ra, 0.0)))
    cb = max(0.0, min(1.0, _finite_or(rb, 0.0)))
    return 1.0 - (1.0 - ca) * (1.0 - cb)


def compute_clothing_r(clothing_r_values: Mapping[str, float]) -> float:
    """Compute total clothing insulation R-value (`../OneLife/server/server.cpp:4791-4827`)."""
    clothing_r = 0.0
    for slot_key, r_val in clothing_r_values.items():
        weight = CLOTHING_SLOT_WEIGHTS.get(slot_key, 0.0)
        safe_r = _finite_or(r_val, 0.0)
        if weight > 0.0 and safe_r > 0.0:
            clothing_r += weight * max(0.0, min(1.0, safe_r))
    return r_combine(R_AIR, min(1.0, clothing_r))


def compute_temperature(
    ground_heat: float,
    nearby_heat: float,
    clothing_r: float,
    *,
    indoor_r: float = 0.0,
) -> float:
    """Compute insulated player temperature in `[0.0, 1.0]` (`0.5` = comfortable).

    Shelter insulation (`indoor_r`) moderates external `ground_heat` toward comfort (`0.5`)
    in both cold and hot biomes, while clothing insulation warms in cold environments and
    retains heat in hot environments.
    """
    safe_gh = normalize_ground_heat(ground_heat)
    safe_nh = _finite_or(nearby_heat, 0.0)
    safe_indoor = max(0.0, min(1.0, _finite_or(indoor_r, 0.0)))
    effective_gh = safe_gh * (1.0 - safe_indoor)
    ambient = max(0.0, min(1.0, 0.5 + effective_gh * 0.25 + safe_nh))
    insulation = max(0.0, min(1.0, _finite_or(clothing_r, R_AIR)))
    if ambient <= 0.5:
        return max(0.0, min(1.0, 0.5 + (ambient - 0.5) * (1.0 - insulation)))
    return max(0.0, min(1.0, ambient + (ambient - 0.5) * insulation * 0.5))


def compute_hunger_rate_multiplier(temperature: float) -> float:
    """Compute hunger drain multiplier from temperature deviation around `0.5`."""
    safe_t = max(0.0, min(1.0, _finite_or(temperature, 0.5)))
    return 1.0 + 3.0 * abs(safe_t - 0.5)


def canonical_yum_food_id(food_obj: ServerObjectDef) -> int:
    """Normalize food identity: prefer `yum_parent_id`, then `use_dummy_parent`, else `id`."""
    if food_obj.yum_parent_id > 0:
        return food_obj.yum_parent_id
    if food_obj.is_use_dummy and food_obj.use_dummy_parent > 0:
        return food_obj.use_dummy_parent
    return food_obj.id


def evaluate_eat(
    food_obj: ServerObjectDef,
    *,
    current_food: int,
    max_food: int,
    yum_bonus: int,
    eaten_food_ids: frozenset[int],
    yum_bonus_cap: int = -1,
    craving_id: int = 0,
    yum_chain: int = 0,
) -> EatOutcome:
    """Evaluate eating `food_obj` (`../OneLife/server/server.cpp:208, 8229-8320, 28878`).

    - Rejects eating when `current_food >= max_food` (`server.cpp:28878`).
    - Normalizes `yum_parent_id` and `use_dummy_parent` so equivalent foods do not
      re-trigger `+YUM`.
    - Applies progressive `+new_yum_chain` YUM bonus per subsequent distinct food
      (capped at 100 / `yum_bonus_cap`) and Meh penalty (`max(1, food_value - 1)`) + chain reset.
    - Grants extra `+YUM` bonus when satisfying the player's current `craving_id`.
    """
    if food_obj.food_value <= 0 or current_food >= max_food:
        return EatOutcome(
            ate=False,
            new_food=current_food,
            new_yum_bonus=yum_bonus,
            was_yummy=False,
            new_eaten_food_ids=eaten_food_ids,
            satisfied_craving=False,
            new_yum_chain=yum_chain,
            was_meh=False,
        )

    base_food_id = canonical_yum_food_id(food_obj)
    was_yummy = base_food_id not in eaten_food_ids
    was_meh = not was_yummy
    new_eaten = eaten_food_ids | {base_food_id} if was_yummy else eaten_food_ids
    new_yum = yum_bonus
    new_yum_chain = yum_chain
    if was_yummy:
        if eaten_food_ids:
            new_yum_chain = yum_chain + 1
            chain_bonus = new_yum_chain
            if yum_bonus_cap >= 0:
                chain_bonus = min(chain_bonus, max(0, yum_bonus_cap - new_yum))
            new_yum = min(100, new_yum + chain_bonus)
        else:
            new_yum_chain = 0
    else:
        new_yum_chain = 0

    satisfied_craving = craving_id > 0 and (food_obj.id == craving_id or base_food_id == craving_id)
    if satisfied_craving:
        craving_add = CRAVING_BONUS_YUM
        if yum_bonus_cap >= 0:
            craving_add = min(craving_add, max(0, yum_bonus_cap - new_yum))
        new_yum = min(100, new_yum + craving_add)

    food_gain = max(1, food_obj.food_value - 1) if was_meh else food_obj.food_value
    if food_obj.food_value > max_food:
        overflow = max(0, current_food + food_gain - max_food)
        if yum_bonus_cap >= 0:
            overflow = min(overflow, max(0, yum_bonus_cap - new_yum))
        new_yum = min(100, new_yum + overflow)
    new_food = min(max_food, current_food + food_gain)
    return EatOutcome(
        ate=True,
        new_food=new_food,
        new_yum_bonus=new_yum,
        was_yummy=was_yummy,
        new_eaten_food_ids=new_eaten,
        satisfied_craving=satisfied_craving,
        new_yum_chain=new_yum_chain,
        was_meh=was_meh,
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
    indoor_r: float = 0.0,
    seconds_per_year: float = SECONDS_PER_YEAR,
    base_hunger_interval_sec: float = BASE_HUNGER_INTERVAL_SEC,
    temp_delta: float = 0.0,
    now_ms: int = 0,
    starving_since_ms: int = 0,
    starvation_grace_ms: int = 0,
    bleeding: bool = False,
    bleed_lethal_at_ms: int = 0,
    last_attacker_entity_id: int = 0,
    last_hazard_object_id: int = 0,
) -> PhysiologyStepOutcome:
    """Advance player age, temperature, hunger, bleeding, and check death conditions."""
    safe_dt = max(0.0, _finite_or(dt_sec, 0.0))
    safe_acc = max(0.0, _finite_or(hunger_acc_sec, 0.0))
    safe_td = _finite_or(temp_delta, 0.0)
    new_age = advance_age(age, safe_dt, seconds_per_year=seconds_per_year)
    new_max_food = compute_food_capacity(new_age)
    new_temp = max(
        0.0,
        min(
            1.0,
            compute_temperature(ground_heat, nearby_heat, clothing_r, indoor_r=indoor_r) + safe_td,
        ),
    )

    new_food = max(0, min(food, new_max_food))
    new_yum = max(0, yum_bonus)
    hunger_mult = compute_hunger_rate_multiplier(new_temp)
    if bleeding:
        hunger_mult *= 2.0
    effective_dt = safe_dt
    new_acc = safe_acc + effective_dt * hunger_mult
    interval = max(0.1, _finite_or(base_hunger_interval_sec, BASE_HUNGER_INTERVAL_SEC))

    ticks = int(new_acc // interval)
    if ticks > 0 and (new_yum > 0 or new_food > 0):
        total_avail = new_yum + new_food
        consumed = min(ticks, total_avail)
        new_acc -= consumed * interval
        yum_used = min(new_yum, consumed)
        new_yum -= yum_used
        new_food -= consumed - yum_used

    overflow_ms = 0.0
    if new_food <= 0 and new_yum <= 0:
        overflow_ms = min(effective_dt * 1000.0, (new_acc / hunger_mult) * 1000.0)
        new_acc = 0.0

    new_starving_since = starving_since_ms
    death_reason: str | None = None
    if new_age >= FORCE_DEATH_AGE:
        death_reason = "old_age"
    elif bleeding and bleed_lethal_at_ms > 0 and now_ms >= bleed_lethal_at_ms:
        if last_attacker_entity_id > 0:
            death_reason = "murder"
        elif last_hazard_object_id > 0:
            death_reason = "animal_attack"
        else:
            death_reason = "bleeding"
    elif new_food <= 0 and new_yum <= 0:
        if starvation_grace_ms <= 0:
            death_reason = "starvation"
        elif new_starving_since <= 0:
            if overflow_ms >= starvation_grace_ms:
                new_starving_since = max(1, now_ms - round(overflow_ms)) if now_ms > 0 else 1
                death_reason = "starvation"
            else:
                new_starving_since = max(1, now_ms - round(overflow_ms)) if now_ms > 0 else 1
        elif now_ms - new_starving_since >= starvation_grace_ms:
            death_reason = "starvation"
    else:
        new_starving_since = 0

    return PhysiologyStepOutcome(
        new_age=new_age,
        new_food=new_food,
        new_max_food=new_max_food,
        new_yum_bonus=new_yum,
        new_temperature=new_temp,
        new_hunger_acc_sec=new_acc,
        death_reason=death_reason,
        new_starving_since_ms=new_starving_since,
    )
