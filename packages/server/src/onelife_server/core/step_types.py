"""Immutable snapshot, command, delta structs, and per-tick evaluation context for step_kernel."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping
from typing import Protocol

import msgspec
from onelife_schema import ClientMsg, ServerObjectDef, ServerWorldBundle

from onelife_server.core.transition_engine import TransitionIndex

DEFAULT_EPOCH_SECONDS: int = 3600
OverflowDropEntry = tuple[int, int, tuple[int, ...], tuple[int, ...]]


class TileSnapshot(msgspec.Struct, frozen=True):
    object_id: int
    contained_ids: tuple[int, ...] = ()
    contained_decay_etas_ms: tuple[int, ...] = ()
    decay_eta_ms: int = 0
    metadata_id: int = 0
    decay_time_stretch: float = 1.0
    floor_id: int = 0
    contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()
    biome: int | None = None


class PlayerSnapshot(msgspec.Struct, frozen=True):
    entity_id: int
    x: int
    y: int
    facing: int
    held_object_id: int
    age: float = 20.0
    food: int = 18
    max_food: int = 18
    yum_bonus: int = 0
    eaten_food_ids: frozenset[int] = frozenset()
    held_contained_ids: tuple[int, ...] = ()
    held_contained_etas_ms: tuple[int, ...] = ()
    held_decay_eta_ms: int = 0
    held_decay_time_stretch: float = 1.0
    clothing_slots: tuple[tuple[str, int], ...] = ()
    mounted_object_id: int = 0
    mounted_contained_ids: tuple[int, ...] = ()
    mounted_contained_etas_ms: tuple[int, ...] = ()
    mounted_decay_eta_ms: int = 0
    mounted_metadata_id: int = 0
    speed_mult: float = 1.0
    social_speed_bonus: float = 0.0
    last_move_ms: int = 0
    move_budget_tiles: float = 8.0
    craving_id: int = 0
    held_player_id: int = 0
    carried_by_entity_id: int = 0
    held_metadata_id: int = 0
    clothing_decay_etas_ms: tuple[tuple[str, int], ...] = ()
    mounted_decay_time_stretch: float = 1.0
    clothing_contained_ids: tuple[tuple[str, tuple[int, ...]], ...] = ()
    clothing_contained_etas_ms: tuple[tuple[str, tuple[int, ...]], ...] = ()
    held_contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    held_contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()
    yum_chain: int = 0
    mounted_contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    mounted_contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()
    hazard_immune_until_ms: int = 0
    disconnected_at_ms: int = 0


class SimInputCommand(msgspec.Struct, frozen=True):
    session_id: int
    entity_id: int
    msg: ClientMsg


class MoveDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_x: int
    new_y: int
    new_facing: int
    new_move_budget_tiles: float = 8.0
    new_last_move_ms: int = 0
    cmd_seq: int = 0


class TileChangedDelta(msgspec.Struct, frozen=True):
    x: int
    y: int
    new_object_id: int
    decay_eta_ms: int = 0
    decay_time_stretch: float = 1.0
    contained_ids: tuple[int, ...] = ()
    contained_decay_etas_ms: tuple[int, ...] = ()
    metadata_id: int = 0
    overflow_drops: tuple[OverflowDropEntry, ...] = ()
    floor_id: int = 0
    move_mode: int = 0
    desired_move_dist: int = 0
    floor_decay_eta_ms: int = 0
    contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()
    actor_entity_id: int = 0


class HeldChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_held_object_id: int
    new_held_contained_ids: tuple[int, ...] = ()
    new_held_contained_etas_ms: tuple[int, ...] = ()
    new_held_decay_eta_ms: int = 0
    new_held_decay_time_stretch: float = 1.0
    overflow_drops: tuple[OverflowDropEntry, ...] = ()
    held_metadata_id: int = 0
    new_held_contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    new_held_contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()


class FoodChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_food: int
    new_yum_bonus: int
    last_ate_id: int
    new_eaten_food_ids: frozenset[int]
    alcohol_value: int = 0
    satisfied_craving: bool = False
    new_yum_chain: int = 0


class ClothingChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_clothing_slots: tuple[tuple[str, int], ...]
    new_speed_mult: float
    new_clothing_decay_etas_ms: tuple[tuple[str, int], ...] = ()
    new_clothing_contained_ids: tuple[tuple[str, tuple[int, ...]], ...] = ()
    new_clothing_contained_etas_ms: tuple[tuple[str, tuple[int, ...]], ...] = ()


class MountChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    new_mounted_object_id: int
    new_speed_mult: float
    new_mounted_contained_ids: tuple[int, ...] = ()
    new_mounted_contained_etas_ms: tuple[int, ...] = ()
    new_mounted_decay_eta_ms: int = 0
    new_mounted_metadata_id: int = 0
    new_mounted_decay_time_stretch: float = 1.0
    mounted_contained_sub_ids: tuple[tuple[int, ...], ...] = ()
    mounted_contained_sub_etas_ms: tuple[tuple[int, ...], ...] = ()


class HomeChangedDelta(msgspec.Struct, frozen=True):
    entity_id: int
    home_x: int
    home_y: int


class CarryChangedDelta(msgspec.Struct, frozen=True):
    carrier_entity_id: int
    baby_entity_id: int
    carrying: bool
    drop_x: int = 0
    drop_y: int = 0
    cmd_seq: int = 0


class CombatInjuryDelta(msgspec.Struct, frozen=True):
    attacker_entity_id: int
    victim_entity_id: int
    weapon_object_id: int
    wound_object_id: int = 0
    x: int = 0
    y: int = 0
    metadata_id: int = 0


class AuditEventDelta(msgspec.Struct, frozen=True):
    event_type: str
    ts_ms: int
    entity_id: int
    x: int
    y: int
    object_id: int


class StepDeltas(msgspec.Struct, frozen=True):
    moves: tuple[MoveDelta, ...]
    tile_changes: tuple[TileChangedDelta, ...]
    held_changes: tuple[HeldChangedDelta, ...]
    food_changes: tuple[FoodChangedDelta, ...]
    clothing_changes: tuple[ClothingChangedDelta, ...]
    mount_changes: tuple[MountChangedDelta, ...]
    audit_events: tuple[AuditEventDelta, ...]
    home_changes: tuple[HomeChangedDelta, ...] = ()
    carry_changes: tuple[CarryChangedDelta, ...] = ()
    system_hints: tuple[tuple[int, str], ...] = ()
    combat_injuries: tuple[CombatInjuryDelta, ...] = ()
    rejected_move_eids: tuple[int, ...] = ()


class PropertyAccessGuard(Protocol):
    """Read-only per-tick property access callback interface for step_kernel."""

    def can_pass_gate(
        self,
        entity_id: int,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> bool | None: ...

    def check_tile_action(
        self,
        entity_id: int,
        action: str,
        x: int,
        y: int,
        local_tiles: Mapping[tuple[int, int], TileSnapshot] | None = None,
    ) -> str | None: ...


class StepContext:
    """Mutable per-tick accumulator shared across step_kernel action handlers."""

    __slots__ = (
        "audit_events",
        "carry_changes",
        "clothing_changes",
        "combat_injuries",
        "epoch_seconds",
        "food_changes",
        "held_changes",
        "home_changes",
        "local_players",
        "local_tiles",
        "mount_changes",
        "moves",
        "now_ms",
        "property_guard",
        "rejected_move_eids",
        "rejected_move_seen",
        "sim_rng",
        "system_hints",
        "tile_biome_fn",
        "tile_changes",
        "transition_index",
        "var_serial_counters",
        "world_bundle",
        "world_objects",
    )

    def __init__(
        self,
        *,
        players: Mapping[int, PlayerSnapshot],
        tiles: Mapping[tuple[int, int], TileSnapshot],
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
        transition_index: TransitionIndex | None,
        world_bundle: ServerWorldBundle | None,
        sim_rng: random.Random,
        epoch_seconds: int,
        property_guard: PropertyAccessGuard | None,
        var_serial_counters: dict[int, int] | None = None,
        tile_biome_fn: Callable[[int, int], int | None] | None = None,
    ) -> None:
        self.local_players: dict[int, PlayerSnapshot] = dict(players)
        self.local_tiles: dict[tuple[int, int], TileSnapshot] = dict(tiles)
        self.world_objects: Mapping[int, ServerObjectDef] = world_objects
        self.now_ms: int = now_ms
        self.transition_index: TransitionIndex | None = transition_index
        self.world_bundle: ServerWorldBundle | None = world_bundle
        self.sim_rng: random.Random = sim_rng
        self.epoch_seconds: int = epoch_seconds
        self.property_guard: PropertyAccessGuard | None = property_guard
        self.tile_biome_fn: Callable[[int, int], int | None] | None = tile_biome_fn
        self.var_serial_counters: dict[int, int] = (
            var_serial_counters if var_serial_counters is not None else {}
        )

        self.moves: list[MoveDelta] = []
        self.tile_changes: list[TileChangedDelta] = []
        self.held_changes: list[HeldChangedDelta] = []
        self.food_changes: list[FoodChangedDelta] = []
        self.clothing_changes: list[ClothingChangedDelta] = []
        self.mount_changes: list[MountChangedDelta] = []
        self.audit_events: list[AuditEventDelta] = []
        self.home_changes: list[HomeChangedDelta] = []
        self.carry_changes: list[CarryChangedDelta] = []
        self.system_hints: list[tuple[int, str]] = []
        self.combat_injuries: list[CombatInjuryDelta] = []
        self.rejected_move_eids: list[int] = []
        self.rejected_move_seen: set[int] = set()

    def record_rejected_move(self, eid: int) -> None:
        if eid not in self.rejected_move_seen:
            self.rejected_move_seen.add(eid)
            self.rejected_move_eids.append(eid)

    def to_deltas(self) -> StepDeltas:
        return StepDeltas(
            moves=tuple(self.moves),
            tile_changes=tuple(self.tile_changes),
            held_changes=tuple(self.held_changes),
            food_changes=tuple(self.food_changes),
            clothing_changes=tuple(self.clothing_changes),
            mount_changes=tuple(self.mount_changes),
            audit_events=tuple(self.audit_events),
            home_changes=tuple(self.home_changes),
            carry_changes=tuple(self.carry_changes),
            system_hints=tuple(self.system_hints),
            combat_injuries=tuple(self.combat_injuries),
            rejected_move_eids=tuple(self.rejected_move_eids),
        )
