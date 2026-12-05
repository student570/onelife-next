"""Lineage, birth/death state manager, appearance randomization & kinship calculation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

import msgspec
from onelife_schema import ServerObjectDef, ServerWorldBundle

from onelife_server.core.physiology import compute_food_capacity, normalize_ground_heat
from onelife_server.world.biome_gen import get_biome
from onelife_server.world.entities import DEFAULT_PLAYER_OBJECT_ID, PlayerEntity

FERTILE_MIN_AGE: float = 14.0
FERTILE_MAX_AGE: float = 40.0
BIRTH_COOLDOWN_MS: int = 30_000
MIN_MOTHER_FOOD: int = 2
EVE_STARTING_AGE: float = 14.0
BABY_STARTING_AGE: float = 0.0
DEFAULT_GRAVE_OBJECT_ID: int = 87  # OneLifeData7/objects/87.txt (Fresh Grave, deathMarker=1)
EVE_SPIRAL_STEP_TILES: int = 64
FOOD_RICH_TEMPERATE_BIOME_IDS: frozenset[int] = frozenset({0, 1, 2})
TEMPERATE_BIOME_IDS: frozenset[int] = frozenset({0, 1, 2, 3})


class LineageBirthResult(msgspec.Struct, frozen=True):
    """Birth assignment produced by LineageManager.assign_birth()."""

    is_eve: bool
    mother_entity_id: int | None
    mother_name: str
    birth_x: int
    birth_y: int
    lineage_eve_id: int
    starting_age: float
    starting_food: int
    starting_max_food: int
    object_id: int = DEFAULT_PLAYER_OBJECT_ID
    ancestor_ids: tuple[int, ...] = ()
    cursed: bool = False


def compute_kinship_label(
    viewer: PlayerEntity,
    target: PlayerEntity,
    world_objects: Mapping[int, ServerObjectDef],
) -> str:
    """Compute maternal kinship relation of `target` from `viewer`'s perspective."""
    if viewer.entity_id == target.entity_id:
        return "自己"
    t_obj = world_objects.get(target.object_id)
    is_male = t_obj.male if t_obj is not None else False
    if viewer.mother_entity_id == target.entity_id:
        return "母亲"
    if target.mother_entity_id == viewer.entity_id:
        return "儿子" if is_male else "女儿"
    if viewer.mother_entity_id is not None and viewer.mother_entity_id == target.mother_entity_id:
        return "兄弟" if is_male else "姐妹"
    if len(viewer.ancestor_ids) >= 2 and viewer.ancestor_ids[1] == target.entity_id:
        return "外祖母"
    if len(target.ancestor_ids) >= 2 and target.ancestor_ids[1] == viewer.entity_id:
        return "外孙" if is_male else "外孙女"
    if (
        len(viewer.ancestor_ids) >= 2
        and target.mother_entity_id is not None
        and target.mother_entity_id == viewer.ancestor_ids[1]
    ):
        return "舅父" if is_male else "姨母"
    if (
        len(target.ancestor_ids) >= 2
        and viewer.mother_entity_id is not None
        and viewer.mother_entity_id == target.ancestor_ids[1]
    ):
        return "外甥" if is_male else "外甥女"
    if (
        len(viewer.ancestor_ids) >= 2
        and len(target.ancestor_ids) >= 2
        and viewer.ancestor_ids[1] == target.ancestor_ids[1]
        and viewer.mother_entity_id != target.mother_entity_id
    ):
        return "表兄弟" if is_male else "表姐妹"
    if viewer.lineage_eve_id > 0 and viewer.lineage_eve_id == target.lineage_eve_id:
        return "同族亲戚"
    return ""


class LineageManager:
    """Tracks fertile mothers, birth cooldowns, Eve spiral placement, and appearance pools."""

    def __init__(
        self,
        world_objects: Mapping[int, ServerObjectDef],
        *,
        world_bundle: ServerWorldBundle | None = None,
        world_seed: int = 0x5F3759DF,
        eve_spawn_count: int = 0,
        cursed_spawn_count: int = 0,
    ) -> None:
        self._world_objects = world_objects
        self._world_bundle = world_bundle
        self._world_seed = world_seed
        self._last_birth_ms: dict[int, int] = {}
        self._grave_object_id = self._resolve_grave_object_id(world_objects)
        self._eve_spawn_count: int = max(0, eve_spawn_count)
        self._cursed_spawn_count: int = max(0, cursed_spawn_count)
        self._last_assigned_cursed: bool = False
        self._last_eve_matched_step: int | None = None
        self._last_cursed_matched_step: int | None = None

        self._female_pool: list[int] = []
        self._all_pool: list[int] = []
        self._pool_by_race: dict[int, list[int]] = {}
        for oid, obj in sorted(world_objects.items()):
            if obj.is_person and not obj.person_no_spawn and not obj.is_use_dummy:
                self._all_pool.append(oid)
                self._pool_by_race.setdefault(obj.race, []).append(oid)
                if not obj.male:
                    self._female_pool.append(oid)

    @property
    def grave_object_id(self) -> int:
        return self._grave_object_id

    @property
    def eve_spawn_count(self) -> int:
        return self._eve_spawn_count

    @eve_spawn_count.setter
    def eve_spawn_count(self, value: int) -> None:
        self._eve_spawn_count = max(0, int(value))

    @property
    def cursed_spawn_count(self) -> int:
        return self._cursed_spawn_count

    @staticmethod
    def _resolve_grave_object_id(world_objects: Mapping[int, ServerObjectDef]) -> int:
        if DEFAULT_GRAVE_OBJECT_ID in world_objects:
            return DEFAULT_GRAVE_OBJECT_ID
        for oid, obj in sorted(world_objects.items()):
            if obj.death_marker:
                return oid
        return DEFAULT_GRAVE_OBJECT_ID

    def _pick_eve_object_id(self, seed_idx: int) -> int:
        if self._female_pool:
            return self._female_pool[seed_idx % len(self._female_pool)]
        return DEFAULT_PLAYER_OBJECT_ID

    def _pick_baby_object_id(self, mother_object_id: int, seed_idx: int) -> int:
        m_obj = self._world_objects.get(mother_object_id)
        if m_obj is not None and m_obj.race in self._pool_by_race:
            race_pool = self._pool_by_race[m_obj.race]
            if race_pool:
                return race_pool[seed_idx % len(race_pool)]
        if self._all_pool:
            return self._all_pool[seed_idx % len(self._all_pool)]
        return DEFAULT_PLAYER_OBJECT_ID

    def _pick_eve_spawn_coord_with_step(
        self,
        *,
        cursed: bool = False,
        curse_score: int = 0,
        seed_idx: int = 0,
    ) -> tuple[int, int, int | None]:
        if cursed:
            base_step = self._cursed_spawn_count
            base_x = -2048
            y_offset = max(0, curse_score)
            fallback_cursed: tuple[int, int, int] | None = None
            for attempt in range(64):
                step = base_step + attempt
                cand_x = base_x - step * EVE_SPIRAL_STEP_TILES
                cand_y = (((step + max(0, seed_idx) + y_offset) % 5) - 2) * 32
                if self._world_bundle is None:
                    return (cand_x, cand_y, step)
                biome = get_biome(cand_x, cand_y, self._world_seed, self._world_bundle)
                if biome in TEMPERATE_BIOME_IDS:
                    return (cand_x, cand_y, step)
                if fallback_cursed is None and self._world_bundle.ground_heat:
                    heat = normalize_ground_heat(self._world_bundle.ground_heat.get(biome, 0.0))
                    if abs(heat) <= 0.5:
                        fallback_cursed = (cand_x, cand_y, step)
            if fallback_cursed is not None:
                return fallback_cursed
            return (base_x - base_step * EVE_SPIRAL_STEP_TILES, 0, base_step)
        idx = self._eve_spawn_count
        if idx == 0:
            return (0, 0, 0)
        # Expand westward along a gentle spiral, preferring food-rich temperate biomes (0-2)
        fallback_temp: tuple[int, int, int] | None = None
        for attempt in range(32):
            step = idx + attempt
            cand_x = -step * EVE_SPIRAL_STEP_TILES
            cand_y = ((step % 5) - 2) * 32
            if self._world_bundle is None:
                return (cand_x, cand_y, step)
            biome = get_biome(cand_x, cand_y, self._world_seed, self._world_bundle)
            if biome in FOOD_RICH_TEMPERATE_BIOME_IDS:
                return (cand_x, cand_y, step)
            if fallback_temp is None:
                if biome in TEMPERATE_BIOME_IDS:
                    fallback_temp = (cand_x, cand_y, step)
                elif self._world_bundle.ground_heat:
                    heat = normalize_ground_heat(self._world_bundle.ground_heat.get(biome, 0.0))
                    if abs(heat) <= 0.5:
                        fallback_temp = (cand_x, cand_y, step)
        if fallback_temp is not None:
            return fallback_temp
        return (-idx * EVE_SPIRAL_STEP_TILES, 0, idx)

    def _pick_eve_spawn_coord(
        self,
        *,
        cursed: bool = False,
        curse_score: int = 0,
        seed_idx: int = 0,
    ) -> tuple[int, int]:
        bx, by, _ = self._pick_eve_spawn_coord_with_step(
            cursed=cursed, curse_score=curse_score, seed_idx=seed_idx
        )
        return (bx, by)

    def assign_birth(
        self,
        live_entities: Iterable[PlayerEntity],
        now_ms: int,
        *,
        next_entity_id: int = 0,
        cursed: bool = False,
        curse_score: int = 0,
    ) -> LineageBirthResult:
        """Select an eligible fertile mother or spawn a new Eve (`server.cpp:4375-4380`).

        Does NOT mutate mother cooldown until `commit_birth()` is called after persistence.
        """
        eligible: list[PlayerEntity] = []
        if not cursed:
            for ent in live_entities:
                if ent.session_id <= 0 or ent.cursed:
                    continue
                if ent.bleed_lethal_at_ms > 0 or ent.bleeding_until_ms > now_ms:
                    continue
                if (
                    ent.fever_until_ms > now_ms
                    or ent.held_player_id > 0
                    or ent.mounted_object_id > 0
                ):
                    continue
                if ent.temperature < 0.15 or ent.temperature > 0.85:
                    continue
                obj = self._world_objects.get(ent.object_id)
                if obj is not None:
                    if obj.male or (bool(self._female_pool) and not obj.is_person):
                        continue
                elif ent.object_id != DEFAULT_PLAYER_OBJECT_ID:
                    continue
                if not (FERTILE_MIN_AGE <= ent.age <= FERTILE_MAX_AGE):
                    continue
                if ent.food < MIN_MOTHER_FOOD:
                    continue
                last_ms = self._last_birth_ms.get(ent.entity_id)
                if last_ms is not None and (now_ms - last_ms) < BIRTH_COOLDOWN_MS:
                    continue
                eligible.append(ent)

        if eligible:
            mother = min(
                eligible,
                key=lambda e: (self._last_birth_ms.get(e.entity_id, -1), e.entity_id),
            )
            cap = compute_food_capacity(BABY_STARTING_AGE)
            baby_oid = self._pick_baby_object_id(
                mother.object_id, next_entity_id ^ (now_ms // 1000)
            )
            self._last_assigned_cursed = False
            self._last_eve_matched_step = None
            self._last_cursed_matched_step = None
            ancestors = (mother.entity_id, *mother.ancestor_ids[:7])
            return LineageBirthResult(
                is_eve=False,
                mother_entity_id=mother.entity_id,
                mother_name=(mother.character_name.upper()[:32] if mother.character_name else ""),
                birth_x=mother.x,
                birth_y=mother.y,
                lineage_eve_id=mother.lineage_eve_id or mother.entity_id,
                starting_age=BABY_STARTING_AGE,
                starting_food=cap,
                starting_max_food=cap,
                object_id=baby_oid,
                ancestor_ids=ancestors,
            )

        cap = compute_food_capacity(EVE_STARTING_AGE)
        bx, by, matched_step = self._pick_eve_spawn_coord_with_step(
            cursed=cursed, curse_score=curse_score, seed_idx=next_entity_id
        )
        self._last_assigned_cursed = cursed
        self._last_eve_matched_step = matched_step if not cursed else None
        self._last_cursed_matched_step = matched_step if cursed else None
        eve_oid = self._pick_eve_object_id(self._eve_spawn_count + next_entity_id)
        return LineageBirthResult(
            is_eve=True,
            mother_entity_id=None,
            mother_name="",
            birth_x=bx,
            birth_y=by,
            lineage_eve_id=next_entity_id,
            starting_age=EVE_STARTING_AGE,
            starting_food=cap,
            starting_max_food=cap,
            object_id=eve_oid,
            ancestor_ids=(),
            cursed=cursed,
        )

    def commit_birth(
        self,
        mother_entity_id: int | None,
        now_ms: int,
        *,
        is_eve: bool = False,
        cursed: bool | None = None,
    ) -> None:
        """Commit mother's birth cooldown or increment Eve spawn counter after persistence."""
        was_cursed = self._last_assigned_cursed if cursed is None else cursed
        matched_step = self._last_eve_matched_step
        cursed_step = self._last_cursed_matched_step
        self._last_assigned_cursed = False
        self._last_eve_matched_step = None
        self._last_cursed_matched_step = None
        if mother_entity_id is not None:
            self._last_birth_ms[mother_entity_id] = now_ms
        elif is_eve and was_cursed:
            if cursed_step is not None:
                self._cursed_spawn_count = max(self._cursed_spawn_count + 1, cursed_step + 1)
            else:
                self._cursed_spawn_count += 1
        elif is_eve:
            if matched_step is not None:
                self._eve_spawn_count = max(self._eve_spawn_count + 1, matched_step + 1)
            else:
                self._eve_spawn_count += 1

    def clear_entity(self, entity_id: int) -> None:
        self._last_birth_ms.pop(entity_id, None)
