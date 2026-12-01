"""Authoritative entity table (solely mutated by TickEngine)."""

from __future__ import annotations

from dataclasses import dataclass, field

from onelife_schema import EntityDelta, RoleLevel

from onelife_server.world.chunk_grid import ChunkCoord

DEFAULT_PLAYER_OBJECT_ID: int = 19
CLOTHING_SLOT_ORDER: tuple[str, ...] = ("h", "t", "b", "s", "s2", "p")


@dataclass
class PlayerEntity:
    """In-memory mutable player entity managed exclusively inside TickEngine."""

    entity_id: int
    identifier: str
    object_id: int
    x: int
    y: int
    session_id: int = 0
    facing: int = 1
    age: float = 14.0
    held_object_id: int = 0
    held_contained_ids: tuple[int, ...] = ()
    held_contained_etas_ms: tuple[int, ...] = ()
    held_decay_eta_ms: int = 0
    mounted_object_id: int = 0
    speed_mult: float = 1.0
    last_move_ms: int = 0
    move_budget_tiles: float = 8.0
    role: RoleLevel = RoleLevel.PLAYER
    aoi_chunks: set[ChunkCoord] = field(default_factory=set)
    last_seq: int = 0
    food: int = 18
    max_food: int = 18
    yum_bonus: int = 0
    eaten_food_ids: set[int] = field(default_factory=set)
    last_ate_id: int = 0
    craving_id: int = 0
    home_x: int = 0
    home_y: int = 0
    has_home: bool = False
    temperature: float = 0.5
    hunger_acc_sec: float = 0.0
    clothing_slots: dict[str, int] = field(default_factory=dict)
    is_eve: bool = True
    mother_entity_id: int | None = None
    mother_name: str = ""
    character_name: str = ""
    lineage_eve_id: int = 0
    soul_id: str | None = None
    account_email: str = ""
    soul_awakened: bool = False
    vog_enabled: bool = False
    cursed: bool = False
    bleeding_until_ms: int = 0
    curse_tokens: int = 1
    curse_score: int = 0
    leader_entity_id: int = 0
    last_stats_sent_ms: int = 0
    last_sent_food: int = -1
    last_sent_age_int: int = -1
    last_sent_yum: int = -1
    last_sent_temp_q: int = -1
    last_sent_craving: int = -1

    def to_delta(self) -> EntityDelta:
        return EntityDelta(
            entity_id=self.entity_id,
            object_id=self.object_id,
            x=float(self.x),
            y=float(self.y),
            facing=self.facing,
            age=self.age,
            held_object_id=self.held_object_id,
            clothing_ids=tuple(
                self.clothing_slots[k] for k in CLOTHING_SLOT_ORDER if k in self.clothing_slots
            ),
            name=self.character_name.upper()[:32],
            soul_id=self.soul_id if self.age >= 18.0 else None,
            cursed=self.cursed,
            mounted_object_id=self.mounted_object_id,
            held_contained_ids=self.held_contained_ids,
        )


class EntityTable:
    """Tracks live player entities by entity_id and session_id."""

    def __init__(self) -> None:
        self._next_entity_id: int = 1
        self._entities: dict[int, PlayerEntity] = {}
        self._session_to_entity: dict[int, int] = {}

    def peek_next_id(self) -> int:
        return self._next_entity_id

    def spawn_player(
        self,
        session_id: int,
        identifier: str,
        *,
        x: int = 0,
        y: int = 0,
        role: RoleLevel = RoleLevel.PLAYER,
        object_id: int = DEFAULT_PLAYER_OBJECT_ID,
        age: float = 14.0,
        food: int = 18,
        max_food: int = 18,
        is_eve: bool = True,
        mother_entity_id: int | None = None,
        mother_name: str = "",
        character_name: str = "",
        lineage_eve_id: int = 0,
        soul_id: str | None = None,
        account_email: str = "",
    ) -> PlayerEntity:
        eid = self._next_entity_id
        self._next_entity_id += 1
        resolved_eve_id = lineage_eve_id if lineage_eve_id > 0 else eid
        ent = PlayerEntity(
            entity_id=eid,
            identifier=identifier,
            object_id=object_id,
            x=x,
            y=y,
            session_id=session_id,
            age=age,
            role=role,
            food=food,
            max_food=max_food,
            is_eve=is_eve,
            mother_entity_id=mother_entity_id,
            mother_name=mother_name,
            character_name=character_name,
            lineage_eve_id=resolved_eve_id,
            soul_id=soul_id,
            account_email=account_email,
        )
        self._entities[eid] = ent
        self._session_to_entity[session_id] = eid
        return ent

    def remove_session(self, session_id: int) -> int | None:
        eid = self._session_to_entity.pop(session_id, None)
        if eid is not None:
            self._entities.pop(eid, None)
        return eid

    def get_by_session(self, session_id: int) -> PlayerEntity | None:
        eid = self._session_to_entity.get(session_id)
        return self._entities.get(eid) if eid is not None else None

    def get_by_entity_id(self, entity_id: int) -> PlayerEntity | None:
        return self._entities.get(entity_id)

    def all_entities(self) -> list[PlayerEntity]:
        return list(self._entities.values())

    def session_ids(self) -> list[int]:
        return list(self._session_to_entity.keys())

    def count(self) -> int:
        return len(self._entities)
