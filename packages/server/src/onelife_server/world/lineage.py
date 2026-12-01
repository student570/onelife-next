"""Lineage & birth/death state manager for Phase 2B-2 (Eve vs Baby spawning & grave IDs)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

import msgspec
from onelife_schema import ServerObjectDef

from onelife_server.core.physiology import compute_food_capacity
from onelife_server.world.entities import PlayerEntity

FERTILE_MIN_AGE: float = 14.0
FERTILE_MAX_AGE: float = 40.0
BIRTH_COOLDOWN_MS: int = 30_000
MIN_MOTHER_FOOD: int = 2
EVE_STARTING_AGE: float = 14.0
BABY_STARTING_AGE: float = 0.0
DEFAULT_GRAVE_OBJECT_ID: int = 87  # OneLifeData7/objects/87.txt (Fresh Grave, deathMarker=1)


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


class LineageManager:
    """Tracks fertile mothers, birth cooldowns, Eve lineage IDs, and grave object ID."""

    def __init__(self, world_objects: Mapping[int, ServerObjectDef]) -> None:
        self._world_objects = world_objects
        self._last_birth_ms: dict[int, int] = {}
        self._grave_object_id = self._resolve_grave_object_id(world_objects)

    @property
    def grave_object_id(self) -> int:
        return self._grave_object_id

    @staticmethod
    def _resolve_grave_object_id(world_objects: Mapping[int, ServerObjectDef]) -> int:
        if DEFAULT_GRAVE_OBJECT_ID in world_objects:
            return DEFAULT_GRAVE_OBJECT_ID
        for oid, obj in sorted(world_objects.items()):
            if obj.death_marker:
                return oid
        return DEFAULT_GRAVE_OBJECT_ID

    def assign_birth(
        self,
        live_entities: Iterable[PlayerEntity],
        now_ms: int,
        *,
        next_entity_id: int = 0,
    ) -> LineageBirthResult:
        """Select an eligible fertile mother or spawn a new Eve (`server.cpp:4375-4380`).

        Does NOT mutate mother cooldown until `commit_birth()` is called after persistence.
        """
        eligible: list[PlayerEntity] = []
        for ent in live_entities:
            obj = self._world_objects.get(ent.object_id)
            if obj is not None and obj.male:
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
            return LineageBirthResult(
                is_eve=False,
                mother_entity_id=mother.entity_id,
                mother_name=(
                    mother.character_name.upper()[:32]
                    if mother.character_name
                    else ("" if "@" in mother.identifier else mother.identifier.upper()[:32])
                ),
                birth_x=mother.x,
                birth_y=mother.y,
                lineage_eve_id=mother.lineage_eve_id or mother.entity_id,
                starting_age=BABY_STARTING_AGE,
                starting_food=cap,
                starting_max_food=cap,
            )

        cap = compute_food_capacity(EVE_STARTING_AGE)
        return LineageBirthResult(
            is_eve=True,
            mother_entity_id=None,
            mother_name="",
            birth_x=0,
            birth_y=0,
            lineage_eve_id=next_entity_id,
            starting_age=EVE_STARTING_AGE,
            starting_food=cap,
            starting_max_food=cap,
        )

    def commit_birth(self, mother_entity_id: int | None, now_ms: int) -> None:
        """Commit mother's birth cooldown after birth event has been durably accepted."""
        if mother_entity_id is not None:
            self._last_birth_ms[mother_entity_id] = now_ms

    def clear_entity(self, entity_id: int) -> None:
        self._last_birth_ms.pop(entity_id, None)
