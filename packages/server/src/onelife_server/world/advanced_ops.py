"""Phase D OneLife mechanics: animal AI, wounds/healing, curses, metadata, emotes, monuments."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ServerObjectDef, TileDelta

from onelife_server.world import advanced_ops_chat as _chat
from onelife_server.world import advanced_ops_hazards as _hazards
from onelife_server.world.advanced_ops_chat import (
    EMOTE_ALIASES,
    EMOTE_DURATION_MS,
    ORDER_BROADCAST_RADIUS,
    SUPPORTED_EMOTES,
    handle_advanced_chat,
)
from onelife_server.world.advanced_ops_hazards import (
    ANIMAL_SENSE_RADIUS,
    BLEED_DURATION_MS,
    FEVER_DURATION_MS,
    YELLOW_FEVER_OBJECT_ID,
    GridTileView,
    check_deadly_hazards_impl,
    compute_animal_step,
    heal_bleeding_impl,
    is_environmental_hazard,
    is_healing_item,
    is_wall_at,
    is_writable_object,
    try_heal_tile_action_impl,
)
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.timing_wheel import DEFAULT_EPOCH_SECONDS

if TYPE_CHECKING:
    from onelife_server.core.transition_engine import TransitionIndex
    from onelife_server.world.animal_motion import AnimalMotionManager

CURSE_MAX_DISTANCE: int = 16
MAX_CURSE_TOKENS: int = 1

_CURSE_YOU_RE = _chat.CURSE_YOU_RE
_CURSE_SHORT_RE = _chat.CURSE_SHORT_RE
_FORGIVE_RE = _chat.FORGIVE_RE
_HEAL_OBJECT_IDS = _hazards.HEAL_OBJECT_IDS
_HEAL_KEYWORDS = _hazards.HEAL_KEYWORDS
_WRITABLE_KEYWORDS = _hazards.WRITABLE_KEYWORDS
_is_mosquito_swarm = _hazards.is_mosquito_swarm
_format_healed_notice = _hazards.format_healed_notice
_public_label = _hazards.public_label

__all__ = [
    "ANIMAL_SENSE_RADIUS",
    "BLEED_DURATION_MS",
    "CURSE_MAX_DISTANCE",
    "EMOTE_ALIASES",
    "EMOTE_DURATION_MS",
    "FEVER_DURATION_MS",
    "MAX_CURSE_TOKENS",
    "ORDER_BROADCAST_RADIUS",
    "SUPPORTED_EMOTES",
    "YELLOW_FEVER_OBJECT_ID",
    "AdvancedWorldState",
    "GridTileView",
    "compute_animal_step",
    "handle_advanced_chat",
    "is_environmental_hazard",
    "is_healing_item",
    "is_writable_object",
]


class AdvancedWorldState:
    """Authoritative state for curses, writable metadata texts, leadership, and monuments."""

    def __init__(self) -> None:
        self.metadata_texts: dict[int, str] = {}
        self.next_metadata_id: int = 1
        self.curse_scores_by_soul: dict[str, int] = {}
        self.curse_givers_by_target: dict[str, dict[str, int]] = {}
        self.exiled_by_leader: dict[int, set[int]] = {}
        self.monument_calls: int = 0
        self.monument_steps: int = 0
        self.monument_tiles: dict[tuple[int, int], int] = {}
        self.apocalypse_triggered: bool = False
        self.apocalypse_count: int = 0
        self.apocalypse_triggered_at_ms: int = 0
        self._persist_meta_fn: Callable[[int, str], None] | None = None
        self._persist_curse_fn: Callable[[str, str, bool], None] | None = None
        self._persist_world_meta_fn: Callable[[str, str], None] | None = None
        self._cached_hazard_objs_id: int = 0
        self._cached_hazard_max_rad: int = 2

    def clear_entity(self, entity_id: int, entities: EntityTable | None = None) -> bool:
        """Remove exile, follower links, and transient entity-scoped curse records."""
        self.exiled_by_leader.pop(entity_id, None)
        for exiled_set in self.exiled_by_leader.values():
            exiled_set.discard(entity_id)
        eid_key = f"eid:{entity_id}"
        self.curse_givers_by_target.pop(eid_key, None)
        for target_key in list(self.curse_givers_by_target.keys()):
            givers = self.curse_givers_by_target[target_key]
            if eid_key in givers:
                givers.pop(eid_key, None)
                if not givers:
                    self.curse_givers_by_target.pop(target_key, None)
                    self.curse_scores_by_soul.pop(target_key, None)
                elif not target_key.startswith("eid:"):
                    self.curse_scores_by_soul[target_key] = sum(givers.values())
        cleared_followers = False
        if entities is not None:
            for other in entities.all_entities():
                if other.leader_entity_id == entity_id:
                    other.leader_entity_id = 0
                    cleared_followers = True
        return cleared_followers

    def bind_persistence(
        self,
        *,
        persist_meta_fn: Callable[[int, str], None],
        persist_curse_fn: Callable[[str, str, bool], None],
        persist_world_meta_fn: Callable[[str, str], None] | None = None,
    ) -> None:
        self._persist_meta_fn = persist_meta_fn
        self._persist_curse_fn = persist_curse_fn
        self._persist_world_meta_fn = persist_world_meta_fn

    def load_world_meta(self, world_meta: Mapping[str, str]) -> None:
        """Restore monument & apocalypse counters from persisted world_meta."""

        def _nonneg(key: str) -> int:
            try:
                return max(0, int(world_meta.get(key, "0")))
            except ValueError:
                return 0

        self.monument_calls = _nonneg("monument_calls")
        self.monument_steps = _nonneg("monument_steps")
        self.apocalypse_triggered = world_meta.get("apocalypse_triggered", "0") in (
            "1",
            "true",
            "True",
        )
        self.apocalypse_count = _nonneg("apocalypse_count")
        self.apocalypse_triggered_at_ms = _nonneg("apocalypse_triggered_at_ms")
        self.monument_tiles.clear()
        try:
            entries = msgspec.json.decode(
                world_meta.get("monument_tiles", "") or "[]", type=list[tuple[int, int, int]]
            )
        except (msgspec.DecodeError, ValueError):
            entries = []
        for mx, my, moid in entries:
            if moid > 0:
                self.monument_tiles[(mx, my)] = moid

    def _encode_monument_tiles(self) -> str:
        items = [(x, y, oid) for (x, y), oid in sorted(self.monument_tiles.items())]
        return msgspec.json.encode(items).decode("ascii")

    def clear_monument_tile(self, pos: tuple[int, int]) -> None:
        if self.monument_tiles.pop(pos, None) is not None and self._persist_world_meta_fn:
            self._persist_world_meta_fn("monument_tiles", self._encode_monument_tiles())

    def export_world_meta(self) -> dict[str, str]:
        return {
            "monument_calls": str(self.monument_calls),
            "monument_steps": str(self.monument_steps),
            "monument_tiles": self._encode_monument_tiles(),
            "apocalypse_triggered": "1" if self.apocalypse_triggered else "0",
            "apocalypse_count": str(self.apocalypse_count),
            "apocalypse_triggered_at_ms": str(self.apocalypse_triggered_at_ms),
        }

    def load_persisted(
        self,
        metadata_texts: Mapping[int, str],
        curse_pairs: list[tuple[str, str]],
    ) -> None:
        self.metadata_texts = dict(metadata_texts)
        self.next_metadata_id = (max(self.metadata_texts.keys()) + 1) if self.metadata_texts else 1
        self.curse_givers_by_target.clear()
        self.curse_scores_by_soul.clear()
        for target_key, giver_key in curse_pairs:
            t_norm = target_key.lower()
            g_norm = giver_key.lower()
            if g_norm.startswith("eid:") or t_norm.startswith("eid:"):
                continue
            givers = self.curse_givers_by_target.setdefault(t_norm, {})
            givers[g_norm] = 1
        for target_key, givers in self.curse_givers_by_target.items():
            self.curse_scores_by_soul[target_key] = sum(givers.values())

    def write_metadata(
        self,
        grid: ChunkGrid,
        x: int,
        y: int,
        text: str,
        *,
        world_objects: Mapping[int, ServerObjectDef] | None = None,
        changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]] | None = None,
    ) -> int:
        tile = grid.get_tile(x, y)
        if tile.object_id <= 0:
            return 0
        if world_objects is not None:
            obj = world_objects.get(tile.object_id)
            if obj is not None and not is_writable_object(obj):
                return 0
        mid = tile.metadata_id if tile.metadata_id > 0 else self.next_metadata_id
        if tile.metadata_id <= 0:
            self.next_metadata_id += 1
        trimmed = text[:256]
        self.metadata_texts[mid] = trimmed
        if self._persist_meta_fn is not None:
            self._persist_meta_fn(mid, trimmed)
        grid.set_tile(
            x,
            y,
            TileState(
                object_id=tile.object_id,
                contained_ids=tile.contained_ids,
                metadata_id=mid,
                decay_eta_ms=tile.decay_eta_ms,
                decay_time_stretch=tile.decay_time_stretch,
                contained_decay_etas_ms=tile.contained_decay_etas_ms,
                floor_id=tile.floor_id,
                contained_sub_ids=tile.contained_sub_ids,
                contained_sub_etas_ms=tile.contained_sub_etas_ms,
                floor_decay_eta_ms=tile.floor_decay_eta_ms,
            ),
        )
        if changed_tiles_by_chunk is not None:
            cc, _ = world_to_chunk(x, y)
            td = TileDelta(
                x=x,
                y=y,
                object_id=tile.object_id,
                contained_ids=tile.contained_ids,
                metadata_id=mid,
                floor_id=tile.floor_id,
                contained_sub_ids=tile.contained_sub_ids,
            )
            changed_tiles_by_chunk.setdefault(cc, []).append(td)
        return mid

    def read_metadata(self, grid: ChunkGrid, x: int, y: int) -> str:
        tile = grid.get_tile(x, y)
        return self.metadata_texts.get(tile.metadata_id, "")

    @staticmethod
    def _curse_key(ent: PlayerEntity) -> str:
        return ent.soul_id.lower() if ent.soul_id else f"eid:{ent.entity_id}"

    def apply_curse(
        self, giver: PlayerEntity, target: PlayerEntity, *, delta: int = 1
    ) -> tuple[bool, str]:
        giver_key = self._curse_key(giver)
        target_key = self._curse_key(target)
        if giver.entity_id == target.entity_id or giver_key == target_key:
            return False, "不能对自己执行诅咒或宽恕"
        if delta > 0:
            if not giver.soul_id:
                return False, "游客账号无法使用诅咒功能，请先登录绑定灵魂账号"
            if max(abs(giver.x - target.x), abs(giver.y - target.y)) > CURSE_MAX_DISTANCE:
                return False, f"距离过远（超过 {CURSE_MAX_DISTANCE} 格），无法诅咒该玩家"
            if self.curse_givers_by_target.get(target_key, {}).get(giver_key, 0) >= 1:
                return False, "你已经诅咒过该玩家"
            if giver.curse_tokens <= 0:
                return False, "没有可用的诅咒代币"
            giver.curse_tokens -= 1
            givers = self.curse_givers_by_target.setdefault(target_key, {})
            givers[giver_key] = 1
            if self._persist_curse_fn is not None and giver.soul_id and target.soul_id:
                self._persist_curse_fn(target_key, giver_key, True)
            target.curse_score = sum(givers.values())
            target.cursed = target.curse_score >= 3
            if target.soul_id:
                self.curse_scores_by_soul[target_key] = target.curse_score
            return True, (f"已诅咒 {_public_label(target)} (诅咒值: {target.curse_score})")

        givers = self.curse_givers_by_target.get(target_key, {})
        if givers.get(giver_key, 0) <= 0:
            return False, "你未曾诅咒过该玩家，无法代为宽恕"
        givers.pop(giver_key, None)
        if not givers:
            self.curse_givers_by_target.pop(target_key, None)
        if self._persist_curse_fn is not None and giver.soul_id and target.soul_id:
            self._persist_curse_fn(target_key, giver_key, False)
        giver.curse_tokens = min(MAX_CURSE_TOKENS, giver.curse_tokens + 1)
        target.curse_score = sum(givers.values())
        target.cursed = target.curse_score >= 3
        if target.soul_id:
            if target.curse_score > 0:
                self.curse_scores_by_soul[target_key] = target.curse_score
            else:
                self.curse_scores_by_soul.pop(target_key, None)
        return True, f"已宽恕 {_public_label(target)}"

    def set_leader(
        self,
        follower: PlayerEntity,
        leader: PlayerEntity | None,
        *,
        entities: EntityTable | None = None,
    ) -> tuple[bool, str]:
        if leader is None:
            if follower.leader_entity_id == 0:
                return False, "当前没有跟随任何领袖"
            follower.leader_entity_id = 0
            return True, "已取消跟随领袖"
        if leader.entity_id == follower.entity_id:
            return False, "不能认自己为领袖"
        if leader.age < 3.0:
            return False, "不能认未满 3 岁的婴儿为领袖"
        if leader.disconnected_at_ms > 0:
            return False, "不能认已断线离线的玩家为领袖"
        if follower.entity_id in self.exiled_by_leader.get(leader.entity_id, set()):
            return False, "你已被该领袖流放，无法再次认其为领袖"
        if follower.leader_entity_id == leader.entity_id:
            return False, f"你已经认 {_public_label(leader)} 为领袖了"
        if entities is not None:
            visited: set[int] = {follower.entity_id}
            cur_id = leader.leader_entity_id
            while cur_id > 0:
                if cur_id in visited:
                    return False, "不能形成循环认主关系"
                visited.add(cur_id)
                nxt = entities.get_by_entity_id(cur_id)
                if nxt is None:
                    break
                cur_id = nxt.leader_entity_id
        follower.leader_entity_id = leader.entity_id
        return True, f"已认 {_public_label(leader)} 为领袖"

    def exile_target(self, leader: PlayerEntity, target: PlayerEntity) -> tuple[bool, str]:
        if target.leader_entity_id != leader.entity_id:
            return False, "对方不是你的追随者，无法流放"
        target.leader_entity_id = 0
        self.exiled_by_leader.setdefault(leader.entity_id, set()).add(target.entity_id)
        return True, f"已流放 {_public_label(target)}"

    def is_exiled_near_leader(self, actor: PlayerEntity, entities: EntityTable) -> bool:
        """Return True if actor is within 8 tiles of a leader who exiled them."""
        for leader_eid, exiled_set in self.exiled_by_leader.items():
            if actor.entity_id not in exiled_set:
                continue
            leader = entities.get_by_entity_id(leader_eid)
            if (
                leader is not None
                and leader.disconnected_at_ms == 0
                and max(abs(leader.x - actor.x), abs(leader.y - actor.y)) <= 8
            ):
                return True
        return False

    def record_monument_or_apocalypse(
        self, obj: ServerObjectDef, *, now_ms: int = 0, pos: tuple[int, int] | None = None
    ) -> str | None:
        """Track monument calls/steps/completion and apocalypse triggers."""
        is_monument_or_apoc = bool(
            obj.apocalypse_trigger or obj.monument_call or obj.monument_step or obj.monument_done
        )
        if pos is not None:
            if not is_monument_or_apoc:
                self.clear_monument_tile(pos)
                return None
            if self.monument_tiles.get(pos) == obj.id:
                return None
            self.monument_tiles[pos] = obj.id
            if self._persist_world_meta_fn is not None:
                self._persist_world_meta_fn("monument_tiles", self._encode_monument_tiles())
        if obj.apocalypse_trigger and not self.apocalypse_triggered:
            self.apocalypse_triggered = True
            self.apocalypse_count += 1
            self.apocalypse_triggered_at_ms = now_ms
            if self._persist_world_meta_fn is not None:
                self._persist_world_meta_fn("apocalypse_triggered", "1")
                self._persist_world_meta_fn("apocalypse_count", str(self.apocalypse_count))
                self._persist_world_meta_fn(
                    "apocalypse_triggered_at_ms", str(self.apocalypse_triggered_at_ms)
                )
            return "末日仪式已触发！天崩地裂，世间万物归于终结！"
        if obj.monument_call:
            self.monument_calls += 1
            if self._persist_world_meta_fn is not None:
                self._persist_world_meta_fn("monument_calls", str(self.monument_calls))
            return f"纪念碑召唤响彻大地！(第 {self.monument_calls} 次)"
        if obj.monument_step:
            self.monument_steps += 1
            if self._persist_world_meta_fn is not None:
                self._persist_world_meta_fn("monument_steps", str(self.monument_steps))
            return f"纪念碑建设推进了一步！(第 {self.monument_steps} 步)"
        if obj.monument_done:
            return "一座伟大的纪念碑落成！"
        return None

    def _get_hazard_max_rad(self, world_objects: Mapping[int, ServerObjectDef]) -> int:
        objs_id = id(world_objects)
        if self._cached_hazard_objs_id == objs_id:
            return self._cached_hazard_max_rad
        max_rad = 0
        for obj in world_objects.values():
            if is_environmental_hazard(obj) and obj.deadly_distance > max_rad:
                max_rad = min(4, obj.deadly_distance)
                if max_rad == 4:
                    break
        self._cached_hazard_objs_id = objs_id
        self._cached_hazard_max_rad = max_rad
        return max_rad

    @staticmethod
    def _is_wall_at(
        grid: ChunkGrid, world_objects: Mapping[int, ServerObjectDef], x: int, y: int
    ) -> bool:
        return is_wall_at(grid, world_objects, x, y)

    def check_deadly_hazards(
        self,
        entities: EntityTable,
        grid: ChunkGrid,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
        *,
        transition_index: TransitionIndex | None = None,
        schedule_tile_fn: Callable[[int, int, int, int], int] | None = None,
        changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]] | None = None,
        animal_motion: AnimalMotionManager | None = None,
    ) -> list[PlayerEntity]:
        """Trigger lethal bleeding on players within `deadly_distance` of hazardous creatures."""
        return check_deadly_hazards_impl(
            max_rad=self._get_hazard_max_rad(world_objects),
            entities=entities,
            grid=grid,
            world_objects=world_objects,
            now_ms=now_ms,
            transition_index=transition_index,
            schedule_tile_fn=schedule_tile_fn,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            animal_motion=animal_motion,
        )

    @staticmethod
    def heal_bleeding(
        healer: PlayerEntity,
        target: PlayerEntity,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
        *,
        grid: ChunkGrid | None = None,
        transition_index: TransitionIndex | None = None,
        epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
    ) -> tuple[bool, str]:
        """Bandage/treat bleeding on self or adjacent player, consuming the medical item."""
        return heal_bleeding_impl(
            healer,
            target,
            world_objects,
            now_ms,
            grid=grid,
            transition_index=transition_index,
            epoch_seconds=epoch_seconds,
        )

    def try_heal_tile_action(
        self,
        healer: PlayerEntity,
        action: str,
        tx: int,
        ty: int,
        entities: EntityTable,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
        per_session: dict[int, list[bytes]],
        *,
        grid: ChunkGrid | None = None,
        transition_index: TransitionIndex | None = None,
        epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
    ) -> tuple[bool, bool]:
        """Handle clicking self or adjacent bleeding teammate while holding a healing item."""
        return try_heal_tile_action_impl(
            healer,
            action,
            tx,
            ty,
            entities,
            world_objects,
            now_ms,
            per_session,
            grid=grid,
            transition_index=transition_index,
            epoch_seconds=epoch_seconds,
        )
