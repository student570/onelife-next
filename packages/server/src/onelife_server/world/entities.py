"""Authoritative entity table (solely mutated by TickEngine)."""

from __future__ import annotations

from dataclasses import dataclass, field

from onelife_schema import EntityDelta, RoleLevel

from onelife_server.core.social import SOUL_REVEAL_AGE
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
    held_contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    held_contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()
    held_decay_eta_ms: int = 0
    held_decay_time_stretch: float = 1.0
    held_metadata_id: int = 0
    mounted_object_id: int = 0
    mounted_contained_ids: tuple[int, ...] = ()
    mounted_contained_etas_ms: tuple[int, ...] = ()
    mounted_contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    mounted_contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()
    mounted_decay_eta_ms: int = 0
    mounted_metadata_id: int = 0
    mounted_decay_time_stretch: float = 1.0
    speed_mult: float = 1.0
    effective_speed_mult: float = 1.0
    last_move_ms: int = 0
    move_budget_tiles: float = 8.0
    role: RoleLevel = RoleLevel.PLAYER
    aoi_chunks: set[ChunkCoord] = field(default_factory=set)
    visible_entity_ids: set[int] = field(default_factory=set)
    last_seq: int = 0
    food: int = 18
    max_food: int = 18
    yum_bonus: int = 0
    yum_chain: int = 0
    eaten_food_ids: set[int] = field(default_factory=set)
    last_ate_id: int = 0
    craving_id: int = 0
    satisfied_craving_pending: bool = False
    home_x: int = 0
    home_y: int = 0
    has_home: bool = False
    temperature: float = 0.5
    hunger_acc_sec: float = 0.0
    starving_since_ms: int = 0
    clothing_slots: dict[str, int] = field(default_factory=dict)
    clothing_decay_etas_ms: dict[str, int] = field(default_factory=dict)
    clothing_contained: dict[str, list[int]] = field(default_factory=dict)
    clothing_contained_etas_ms: dict[str, list[int]] = field(default_factory=dict)
    is_eve: bool = True
    mother_entity_id: int | None = None
    mother_name: str = ""
    character_name: str = ""
    lineage_eve_id: int = 0
    ancestor_ids: tuple[int, ...] = ()
    soul_id: str | None = None
    account_email: str = ""
    soul_awakened: bool = False
    vog_enabled: bool = False
    cursed: bool = False
    bleeding_until_ms: int = 0
    bleed_lethal_at_ms: int = 0
    last_attacker_entity_id: int = 0
    last_hazard_object_id: int = 0
    fever_until_ms: int = 0
    fever_object_id: int = 0
    hazard_immune_until_ms: int = 0
    alcohol_until_ms: int = 0
    emote: str = ""
    emote_until_ms: int = 0
    held_player_id: int = 0
    carried_by_entity_id: int = 0
    last_nurse_ms: int = 0
    disconnected_at_ms: int = 0
    curse_tokens: int = 1
    curse_score: int = 0
    leader_entity_id: int = 0
    last_stats_sent_ms: int = 0
    last_sent_food: int = -1
    last_sent_age_int: int = -1
    last_sent_yum: int = -1
    last_sent_temp_q: int = -1
    last_sent_craving: int = -1
    last_sent_home: tuple[int, int, bool] = (0, 0, False)
    last_sent_bleeding: bool = False
    last_sent_dying: bool = False
    last_sent_fever: bool = False
    env_cache_x: int = 0
    env_cache_y: int = 0
    env_cache_ms: int = -1
    env_cache_indoors: bool = False
    env_cache_indoor_r: float = 0.0
    env_cache_ground_heat: float = 0.0
    env_cache_nearby_heat: float = 0.0
    last_sys_hint_text: str = ""
    last_sys_hint_ms: int = 0

    def reset_sync_caches(self) -> None:
        """Clear visibility and stats throttling caches on session detach/reattach."""
        self.visible_entity_ids.clear()
        self.last_stats_sent_ms = 0
        self.last_sent_food = -1
        self.last_sent_age_int = -1
        self.last_sent_yum = -1
        self.last_sent_temp_q = -1
        self.last_sent_craving = -1
        self.last_sent_home = (0, 0, False)
        self.last_sent_bleeding = False
        self.last_sent_dying = False
        self.last_sent_fever = False
        self.env_cache_ms = -1
        self.last_sys_hint_text = ""
        self.last_sys_hint_ms = 0

    def to_delta(self, *, now_ms: int | None = None) -> EntityDelta:
        is_bleeding = (
            (self.bleed_lethal_at_ms > 0 or self.bleeding_until_ms > now_ms)
            if now_ms is not None
            else (self.bleed_lethal_at_ms > 0 or self.bleeding_until_ms > 0)
        )
        active_emote = (
            self.emote
            if (now_ms is None or self.emote_until_ms <= 0 or now_ms < self.emote_until_ms)
            else ""
        )
        has_fever = self.fever_until_ms > now_ms if now_ms is not None else self.fever_until_ms > 0
        return EntityDelta(
            entity_id=self.entity_id,
            object_id=self.object_id,
            x=float(self.x),
            y=float(self.y),
            facing=self.facing,
            age=self.age,
            held_object_id=self.held_object_id,
            clothing_ids=tuple(self.clothing_slots.get(k, 0) for k in CLOTHING_SLOT_ORDER),
            name=self.character_name.upper()[:32],
            soul_id=self.soul_id if self.age >= SOUL_REVEAL_AGE else None,
            cursed=self.cursed,
            mounted_object_id=self.mounted_object_id,
            held_contained_ids=self.held_contained_ids,
            bleeding=is_bleeding,
            emote=active_emote,
            held_player_id=self.held_player_id,
            carried_by_entity_id=self.carried_by_entity_id,
            speed_mult=self.effective_speed_mult,
            clothing_contained=tuple(
                tuple(self.clothing_contained.get(k, ())) for k in CLOTHING_SLOT_ORDER
            ),
            mounted_contained_ids=self.mounted_contained_ids,
            held_contained_sub_ids=self.held_contained_sub_ids,
            fever=has_fever,
            leader_entity_id=self.leader_entity_id,
            mounted_contained_sub_ids=self.mounted_contained_sub_ids,
        )


class EntityTable:
    """Tracks live player entities by entity_id and session_id."""

    def __init__(self, *, next_entity_id: int = 1) -> None:
        self._next_entity_id: int = max(1, int(next_entity_id))
        self._entities: dict[int, PlayerEntity] = {}
        self._session_to_entity: dict[int, int] = {}

    def peek_next_id(self) -> int:
        return self._next_entity_id

    def set_next_id(self, next_id: int) -> None:
        self._next_entity_id = max(self._next_entity_id, int(next_id))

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
        ancestor_ids: tuple[int, ...] = (),
        soul_id: str | None = None,
        account_email: str = "",
    ) -> PlayerEntity:
        if session_id > 0 and session_id in self._session_to_entity:
            old_eid = self._session_to_entity.pop(session_id)
            self._entities.pop(old_eid, None)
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
            ancestor_ids=ancestor_ids,
            soul_id=soul_id,
            account_email=account_email,
        )
        self._entities[eid] = ent
        if session_id > 0:
            self._session_to_entity[session_id] = eid
        return ent

    def detach_session(self, session_id: int, now_ms: int) -> PlayerEntity | None:
        """Detach socket session while keeping entity alive during reconnect grace period."""
        eid = self._session_to_entity.pop(session_id, None)
        if eid is None:
            return None
        ent = self._entities.get(eid)
        if ent is not None:
            ent.session_id = 0
            ent.disconnected_at_ms = now_ms
            ent.aoi_chunks.clear()
            ent.reset_sync_caches()
        return ent

    def reattach_session(self, entity_id: int, new_session_id: int) -> PlayerEntity | None:
        """Reattach a disconnected entity to a new WebSocket session."""
        ent = self._entities.get(entity_id)
        if ent is None:
            return None
        if ent.session_id > 0:
            self._session_to_entity.pop(ent.session_id, None)
        if new_session_id > 0 and new_session_id in self._session_to_entity:
            old_eid = self._session_to_entity.pop(new_session_id)
            if old_eid != entity_id:
                self._entities.pop(old_eid, None)
        ent.session_id = new_session_id
        ent.disconnected_at_ms = 0
        ent.aoi_chunks.clear()
        ent.reset_sync_caches()
        if new_session_id > 0:
            self._session_to_entity[new_session_id] = entity_id
        return ent

    def find_disconnected_by_account(
        self, *, soul_id: str | None = None, account_email: str = "", identifier: str = ""
    ) -> PlayerEntity | None:
        """Locate a disconnected entity eligible for reconnect recovery (authenticated only)."""
        del identifier  # Guest identifier matching is disabled for security
        if not soul_id and not account_email:
            return None
        for ent in self._entities.values():
            if ent.session_id != 0 or ent.disconnected_at_ms <= 0:
                continue
            if soul_id and ent.soul_id and ent.soul_id.lower() == soul_id.lower():
                return ent
            if (
                account_email
                and ent.account_email
                and ent.account_email.lower() == account_email.lower()
            ):
                return ent
        return None

    def remove_entity(self, entity_id: int) -> PlayerEntity | None:
        """Remove an entity directly by entity_id (even when already detached)."""
        ent = self._entities.pop(entity_id, None)
        if (
            ent is not None
            and ent.session_id > 0
            and self._session_to_entity.get(ent.session_id) == entity_id
        ):
            self._session_to_entity.pop(ent.session_id, None)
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
