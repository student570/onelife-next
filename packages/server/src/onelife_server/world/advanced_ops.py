"""Phase D OneLife mechanics: animal AI, wounds/healing, curses, metadata, emotes, monuments."""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Iterator, Mapping
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ChatEvent, RoleLevel, ServerObjectDef, TileDelta, TransitionRule

from onelife_server.core.movement import is_tile_blocked
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lineage import compute_kinship_label

if TYPE_CHECKING:
    from onelife_server.core.transition_engine import TransitionIndex
    from onelife_server.world.animal_motion import AnimalMotionManager

SUPPORTED_EMOTES: frozenset[str] = frozenset(
    {"happy", "sad", "mad", "ill", "joy", "shock", "love", "wink", "blush"}
)
EMOTE_DURATION_MS: int = 8_000
BLEED_DURATION_MS: int = 30_000
FEVER_DURATION_MS: int = 35_000
YELLOW_FEVER_OBJECT_ID: int = 2155
ANIMAL_SENSE_RADIUS: int = 16
CURSE_MAX_DISTANCE: int = 16
_HEAL_OBJECT_IDS: frozenset[int] = frozenset({192, 1126, 1378, 1389})
_HEAL_KEYWORDS: tuple[str, ...] = (
    "bandage",
    "sterile wool pad",
    "salve",
    "poultice",
    "sanitary pad",
    "gauze pad",
)


class GridTileView(Mapping[tuple[int, int], TileState]):
    """Lightweight read-only view mapping `(x, y)` to `TileState` on a `ChunkGrid`."""

    __slots__ = ("_grid",)

    def __init__(self, grid: ChunkGrid) -> None:
        self._grid = grid

    def __getitem__(self, key: tuple[int, int]) -> TileState:
        return self._grid.get_tile(key[0], key[1])

    def __iter__(self) -> Iterator[tuple[int, int]]:
        return iter(())

    def __len__(self) -> int:
        return 0


def compute_animal_step(
    *,
    x: int,
    y: int,
    rule: TransitionRule,
    players: list[PlayerEntity],
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    rng: random.Random,
    ensure_chunk_fn: Callable[[ChunkCoord], object] | None = None,
    moving_oid: int = 0,
    source_oid: int = 0,
    transition_index: TransitionIndex | None = None,
) -> tuple[int, int]:
    """Compute next `(nx, ny)` for `TransitionRule.move` (1=chase, 2=flee, 3=rand, 4-7=NSEW).

    Walks tile-by-tile up to `desired_move_dist`, stopping before unloaded chunks or
    blocking/occupied tiles, and falling back to the secondary axis when chasing/fleeing.
    """
    _ = ensure_chunk_fn  # Animals never generate uninhabited new chunks
    mode = rule.move
    step_dist = max(1, rule.desired_move_dist)
    candidate_dirs: list[tuple[int, int]] = []
    if mode in (1, 2) and players:
        nearby = [
            p
            for p in players
            if p.disconnected_at_ms == 0 and max(abs(p.x - x), abs(p.y - y)) <= ANIMAL_SENSE_RADIUS
        ]
        if not nearby:
            return x, y
        nearest = min(nearby, key=lambda p: abs(p.x - x) + abs(p.y - y))
        sx = 1 if nearest.x > x else (-1 if nearest.x < x else 0)
        sy = 1 if nearest.y > y else (-1 if nearest.y < y else 0)
        if mode == 2:
            sx, sy = -sx, -sy
        if abs(nearest.x - x) >= abs(nearest.y - y):
            if sx != 0:
                candidate_dirs.append((sx, 0))
            if sy != 0:
                candidate_dirs.append((0, sy))
        else:
            if sy != 0:
                candidate_dirs.append((0, sy))
            if sx != 0:
                candidate_dirs.append((sx, 0))
    elif mode == 3:
        wander_dirs: list[tuple[int, int]] = [(1, 0), (-1, 0), (0, 1), (0, -1)]
        rng.shuffle(wander_dirs)
        candidate_dirs.extend(wander_dirs)
    elif mode == 4:
        candidate_dirs.append((0, 1))
    elif mode == 5:
        candidate_dirs.append((0, -1))
    elif mode == 6:
        candidate_dirs.append((1, 0))
    elif mode == 7:
        candidate_dirs.append((-1, 0))

    if not candidate_dirs:
        return x, y
    cur = grid.get_tile(x, y)
    if cur.object_id <= 0 or cur.object_id not in world_objects:
        return x, y

    tile_view = GridTileView(grid)
    for dx, dy in candidate_dirs:
        cx, cy = x, y
        for _ in range(step_dist):
            nx, ny = cx + dx, cy + dy
            cc, _ = world_to_chunk(nx, ny)
            if not grid.has_chunk(cc):
                break
            dest = grid.get_tile(nx, ny)
            if dest.object_id != 0:
                if transition_index is not None:
                    has_collision = any(
                        oid > 0
                        and (
                            (oid, dest.object_id, False, False) in transition_index.by_key
                            or (oid, dest.object_id, False, True) in transition_index.by_key
                        )
                        for oid in (source_oid, moving_oid)
                    )
                    if has_collision:
                        cx, cy = nx, ny
                        break
                dest_obj = world_objects.get(dest.object_id)
                if dest_obj is not None and dest_obj.wall_layer and not dest_obj.blocks_walking:
                    bx, by = nx + dx, ny + dy
                    bcc, _ = world_to_chunk(bx, by)
                    if not grid.has_chunk(bcc):
                        break
                    beyond = grid.get_tile(bx, by)
                    if beyond.object_id != 0 or is_tile_blocked(bx, by, tile_view, world_objects):
                        break
                    cx, cy = bx, by
                    continue
                break
            if is_tile_blocked(nx, ny, tile_view, world_objects):
                break
            cx, cy = nx, ny
        if (cx, cy) != (x, y):
            return cx, cy
    return x, y


_WRITABLE_KEYWORDS: tuple[str, ...] = (
    "sign",
    "grave",
    "tombstone",
    "burial",
    "origgrave",
    "notice",
    "plaque",
    "monument",
    "memorial",
    "epitaph",
    "written",
)


def is_writable_object(obj: ServerObjectDef | None) -> bool:
    """Return True for writable signs, notices, plaques, and fresh/aged graves."""
    if obj is None or obj.floor:
        return False
    if obj.writable or obj.written or obj.may_have_metadata or obj.death_marker:
        return True
    low = f"{obj.base_name} {obj.raw_description}".lower()
    return any(kw in low for kw in _WRITABLE_KEYWORDS)


def is_healing_item(obj: ServerObjectDef | None) -> bool:
    """Return True only for real medical bandages/sterile wool pads/salves."""
    if obj is None:
        return False
    if obj.id in _HEAL_OBJECT_IDS:
        return True
    if obj.wall_layer or obj.floor:
        return False
    low = f"{obj.base_name} {obj.raw_description}".lower()
    if "dirty" in low or "bloody" in low:
        return False
    return any(kw in low for kw in _HEAL_KEYWORDS)


def is_environmental_hazard(obj: ServerObjectDef | None) -> bool:
    return _is_environmental_hazard(obj)


def _is_environmental_hazard(obj: ServerObjectDef | None) -> bool:
    """Return True only for permanent living/environmental hazards, excluding ground tools."""
    if obj is None or obj.deadly_distance <= 0 or not obj.permanent:
        return False
    low_name = obj.base_name.lower()
    low_desc = obj.raw_description.lower()
    if "tattoo needle" in low_name or "tattoo needle" in low_desc or "+tool" in low_desc:
        return False
    return True


def _is_mosquito_swarm(obj: ServerObjectDef) -> bool:
    return obj.id == 2156 or obj.base_name.lower() == "mosquito swarm"


_CURSE_YOU_RE = re.compile(r"^CURSE\s+YOU(?:\s+(.*))?$", re.IGNORECASE)
_CURSE_SHORT_RE = re.compile(r"^CURSE(?:\s+(.*))?$", re.IGNORECASE)
_FORGIVE_RE = re.compile(r"^FORGIVE(?:\s+(.*))?$", re.IGNORECASE)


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
        try:
            self.monument_calls = max(0, int(world_meta.get("monument_calls", "0")))
        except ValueError:
            self.monument_calls = 0
        try:
            self.monument_steps = max(0, int(world_meta.get("monument_steps", "0")))
        except ValueError:
            self.monument_steps = 0
        self.apocalypse_triggered = world_meta.get("apocalypse_triggered", "0") in (
            "1",
            "true",
            "True",
        )
        try:
            self.apocalypse_count = max(0, int(world_meta.get("apocalypse_count", "0")))
        except ValueError:
            self.apocalypse_count = 0
        try:
            self.apocalypse_triggered_at_ms = max(
                0, int(world_meta.get("apocalypse_triggered_at_ms", "0"))
            )
        except ValueError:
            self.apocalypse_triggered_at_ms = 0

    def export_world_meta(self) -> dict[str, str]:
        return {
            "monument_calls": str(self.monument_calls),
            "monument_steps": str(self.monument_steps),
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
            changed_tiles_by_chunk.setdefault(cc, []).append(
                TileDelta(
                    x=x,
                    y=y,
                    object_id=tile.object_id,
                    contained_ids=tile.contained_ids,
                    metadata_id=mid,
                    floor_id=tile.floor_id,
                    contained_sub_ids=tile.contained_sub_ids,
                )
            )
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
            givers = self.curse_givers_by_target.setdefault(target_key, {})
            if givers.get(giver_key, 0) >= 1:
                return False, "你已经诅咒过该玩家"
            if giver.curse_tokens <= 0:
                return False, "没有可用的诅咒代币"
            giver.curse_tokens -= 1
            givers[giver_key] = 1
            if self._persist_curse_fn is not None and giver.soul_id and target.soul_id:
                self._persist_curse_fn(target_key, giver_key, True)
            target.curse_score = sum(givers.values())
            target.cursed = target.curse_score >= 3
            if target.soul_id:
                self.curse_scores_by_soul[target_key] = target.curse_score
            return True, (
                f"已诅咒 {target.character_name or target.identifier} "
                f"(诅咒值: {target.curse_score})"
            )

        # Forgive: only an original curser can revoke their own curse
        givers = self.curse_givers_by_target.get(target_key, {})
        if givers.get(giver_key, 0) <= 0:
            return False, "你未曾诅咒过该玩家，无法代为宽恕"
        givers.pop(giver_key, None)
        if not givers:
            self.curse_givers_by_target.pop(target_key, None)
        if self._persist_curse_fn is not None and giver.soul_id and target.soul_id:
            self._persist_curse_fn(target_key, giver_key, False)
        giver.curse_tokens += 1
        target.curse_score = sum(givers.values())
        target.cursed = target.curse_score >= 3
        if target.soul_id:
            if target.curse_score > 0:
                self.curse_scores_by_soul[target_key] = target.curse_score
            else:
                self.curse_scores_by_soul.pop(target_key, None)
        return True, f"已宽恕 {target.character_name or target.identifier}"

    def set_leader(self, follower: PlayerEntity, leader: PlayerEntity | None) -> tuple[bool, str]:
        if leader is None:
            if follower.leader_entity_id == 0:
                return False, "当前没有跟随任何领袖"
            follower.leader_entity_id = 0
            return True, "已取消跟随领袖"
        if leader.entity_id == follower.entity_id:
            return False, "不能认自己为领袖"
        if follower.entity_id in self.exiled_by_leader.get(leader.entity_id, set()):
            return False, "你已被该领袖流放，无法再次认其为领袖"
        if follower.leader_entity_id == leader.entity_id:
            return False, f"你已经认 {leader.character_name or leader.identifier} 为领袖了"
        follower.leader_entity_id = leader.entity_id
        return True, f"已认 {leader.character_name or leader.identifier} 为领袖"

    def exile_target(self, leader: PlayerEntity, target: PlayerEntity) -> tuple[bool, str]:
        if target.leader_entity_id != leader.entity_id:
            return False, "对方不是你的追随者，无法流放"
        target.leader_entity_id = 0
        self.exiled_by_leader.setdefault(leader.entity_id, set()).add(target.entity_id)
        return True, f"已流放 {target.character_name or target.identifier}"

    def is_exiled_near_leader(self, actor: PlayerEntity, entities: EntityTable) -> bool:
        """Return True if actor is within 8 tiles of a leader who exiled them."""
        for leader_eid, exiled_set in self.exiled_by_leader.items():
            if actor.entity_id not in exiled_set:
                continue
            leader = entities.get_by_entity_id(leader_eid)
            if leader is not None and max(abs(leader.x - actor.x), abs(leader.y - actor.y)) <= 8:
                return True
        return False

    def record_monument_or_apocalypse(self, obj: ServerObjectDef, *, now_ms: int = 0) -> str | None:
        """Track monument calls/steps/completion and apocalypse triggers."""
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
            if _is_environmental_hazard(obj) and obj.deadly_distance > max_rad:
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
        wt = grid.get_tile(x, y)
        if wt.object_id <= 0:
            return False
        wobj = world_objects.get(wt.object_id)
        return wobj is not None and wobj.blocks_walking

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
        injured: list[PlayerEntity] = []
        from onelife_server.core.movement import iter_line_steps

        max_rad = self._get_hazard_max_rad(world_objects)
        if max_rad <= 0:
            return injured
        offsets = range(-max_rad, max_rad + 1)
        for ent in entities.all_entities():
            if (
                ent.disconnected_at_ms > 0
                or ent.bleed_lethal_at_ms > 0
                or ent.bleeding_until_ms > now_ms
                or ent.hazard_immune_until_ms > now_ms
            ):
                continue
            hit = False
            for dy in offsets:
                for dx in offsets:
                    hx, hy = ent.x + dx, ent.y + dy
                    t = grid.get_tile(hx, hy)
                    if t.object_id <= 0:
                        continue
                    obj = world_objects.get(t.object_id)
                    if obj is None or not _is_environmental_hazard(obj):
                        continue
                    is_mosquito = _is_mosquito_swarm(obj)
                    if is_mosquito:
                        if dx != 0 or dy != 0 or ent.fever_until_ms > now_ms:
                            continue
                    else:
                        if dx * dx + dy * dy > obj.deadly_distance * obj.deadly_distance:
                            continue
                    if dx != 0 or dy != 0:
                        blocked_by_wall = False
                        prev_x, prev_y = ent.x, ent.y
                        for sx, sy in iter_line_steps(ent.x, ent.y, hx, hy):
                            if sx != prev_x and sy != prev_y:
                                if self._is_wall_at(
                                    grid, world_objects, sx, prev_y
                                ) and self._is_wall_at(grid, world_objects, prev_x, sy):
                                    blocked_by_wall = True
                                    break
                            if (sx, sy) != (hx, hy) and self._is_wall_at(
                                grid, world_objects, sx, sy
                            ):
                                blocked_by_wall = True
                                break
                            prev_x, prev_y = sx, sy
                        if blocked_by_wall:
                            continue
                    if is_mosquito:
                        ent.fever_until_ms = now_ms + FEVER_DURATION_MS
                        ent.fever_object_id = YELLOW_FEVER_OBJECT_ID
                        ent.emote = "ill"
                        ent.emote_until_ms = now_ms + FEVER_DURATION_MS
                    else:
                        ent.bleeding_until_ms = now_ms + BLEED_DURATION_MS
                        ent.bleed_lethal_at_ms = now_ms + BLEED_DURATION_MS
                    injured.append(ent)
                    # Transition attacking creature into cooldown state (<animal>_0) if defined
                    if transition_index is not None and schedule_tile_fn is not None:
                        cooldown_id = 0
                        attack_rule = transition_index.by_key.get((obj.id, 0, False, False))
                        if attack_rule is not None:
                            cand_id = attack_rule.new_actor
                            if cand_id > 0 and cand_id != obj.id and cand_id in world_objects:
                                cooldown_id = cand_id
                        elif obj.id == 418 and 427 in world_objects:
                            cooldown_id = 427
                        if cooldown_id > 0:
                            if animal_motion is not None:
                                animal_motion.cancel_at(hx, hy)
                            schedule_tile_fn(hx, hy, cooldown_id, now_ms)
                            if changed_tiles_by_chunk is not None:
                                updated = grid.get_tile(hx, hy)
                                cc, _ = world_to_chunk(hx, hy)
                                changed_tiles_by_chunk.setdefault(cc, []).append(
                                    TileDelta(
                                        x=hx,
                                        y=hy,
                                        object_id=cooldown_id,
                                        contained_ids=updated.contained_ids,
                                        metadata_id=updated.metadata_id,
                                        floor_id=updated.floor_id,
                                        contained_sub_ids=updated.contained_sub_ids,
                                    )
                                )
                    hit = True
                    break
                if hit:
                    break
        return injured

    @staticmethod
    def heal_bleeding(
        healer: PlayerEntity,
        target: PlayerEntity,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
    ) -> tuple[bool, str]:
        """Bandage/treat bleeding on self or adjacent player, consuming the medical item."""
        if healer.age < 3.0 or healer.carried_by_entity_id > 0:
            return False, "当前状态无法包扎"
        is_bleeding = target.bleeding_until_ms > now_ms or target.bleed_lethal_at_ms > 0
        has_fever = target.fever_until_ms > now_ms
        if not is_bleeding and not has_fever:
            return False, "目标当前没有流血或发烧"
        if max(abs(healer.x - target.x), abs(healer.y - target.y)) > 2:
            return False, "距离过远，无法包扎"
        held_obj = world_objects.get(healer.held_object_id) if healer.held_object_id > 0 else None
        if not is_healing_item(held_obj):
            return False, "需要手持绷带或无菌羊毛垫才能包扎治疗"
        healer.held_object_id = 0
        healer.held_contained_ids = ()
        healer.held_contained_etas_ms = ()
        healer.held_contained_sub_ids = ()
        healer.held_contained_sub_etas_ms = ()
        healer.held_decay_eta_ms = 0
        healer.held_decay_time_stretch = 1.0
        healer.held_metadata_id = 0
        target.bleeding_until_ms = 0
        target.bleed_lethal_at_ms = 0
        if has_fever:
            target.fever_until_ms = 0
            target.fever_object_id = 0
            if target.emote == "ill":
                target.emote = ""
                target.emote_until_ms = 0
        target.hazard_immune_until_ms = now_ms + 3_000
        tname = target.character_name or target.identifier
        if is_bleeding and has_fever:
            return True, f"已为 {tname} 包扎止血并缓解发烧"
        if has_fever:
            return True, f"已为 {tname} 治疗并缓解黄热病发烧"
        return True, f"已为 {tname} 包扎止血"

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
    ) -> tuple[bool, bool]:
        """Handle clicking self or adjacent bleeding teammate while holding a healing item.

        Returns `(handled, entity_dirty)`.
        """
        if action not in ("use", "interact", "bandage", "heal"):
            return False, False
        if healer.held_object_id <= 0:
            return False, False
        held_obj = world_objects.get(healer.held_object_id)
        if not is_healing_item(held_obj):
            return False, False

        def _is_bleeding(p: PlayerEntity) -> bool:
            return (
                p.bleed_lethal_at_ms > 0
                or p.bleeding_until_ms > now_ms
                or p.fever_until_ms > now_ms
            )

        target: PlayerEntity | None = None
        if healer.x == tx and healer.y == ty and _is_bleeding(healer):
            target = healer
        else:
            for other in entities.all_entities():
                if other.entity_id == healer.entity_id or other.disconnected_at_ms > 0:
                    continue
                if other.x == tx and other.y == ty and _is_bleeding(other):
                    if max(abs(healer.x - other.x), abs(healer.y - other.y)) <= 2:
                        target = other
                        break
        if target is None:
            return False, False

        was_bleeding = target.bleeding_until_ms > now_ms or target.bleed_lethal_at_ms > 0
        had_fever = target.fever_until_ms > now_ms
        ok, msg = self.heal_bleeding(healer, target, world_objects, now_ms)
        if healer.session_id > 0:
            per_session.setdefault(healer.session_id, []).append(
                msgspec.msgpack.encode(ChatEvent(0, "SYSTEM", msg, is_system=True))
            )
        if ok and target.entity_id != healer.entity_id and target.session_id > 0:
            notice_text = _format_healed_notice(
                healer, was_bleeding=was_bleeding, had_fever=had_fever
            )
            notice = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text=notice_text,
                is_system=True,
            )
            per_session.setdefault(target.session_id, []).append(msgspec.msgpack.encode(notice))
        return True, ok


def _format_healed_notice(healer: PlayerEntity, *, was_bleeding: bool, had_fever: bool) -> str:
    healer_label = healer.character_name or f"#{healer.entity_id}"
    if was_bleeding and had_fever:
        return f"{healer_label} 为你包扎止血并缓解了发烧"
    if had_fever:
        return f"{healer_label} 为你治疗并缓解了黄热病发烧"
    return f"{healer_label} 为你包扎止血了"


def handle_advanced_chat(
    state: AdvancedWorldState,
    actor: PlayerEntity,
    txt: str,
    entities: EntityTable,
    grid: ChunkGrid,
    find_target_fn: Callable[[PlayerEntity, str, EntityTable], PlayerEntity | None],
    *,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
    now_ms: int = 0,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]] | None = None,
    per_session: dict[int, list[bytes]] | None = None,
) -> tuple[bool, bool, str | None]:
    """Handle Phase D chat/slash ops: CURSE/FORGIVE, /write, /read, /lead, /exile, /bandage, emotes.

    Returns `(handled, entity_dirty, reply_text)`.
    """
    stripped = txt.strip()
    if not stripped:
        return False, False, None

    curse_you_m = _CURSE_YOU_RE.match(stripped)
    curse_short_m = _CURSE_SHORT_RE.match(stripped) if curse_you_m is None else None
    forgive_m = (
        _FORGIVE_RE.match(stripped) if (curse_you_m is None and curse_short_m is None) else None
    )
    if curse_you_m is not None or curse_short_m is not None or forgive_m is not None:
        if actor.age < 3.0:
            return True, False, "未满 3 岁无法执行该指令"
        is_curse = forgive_m is None
        matched = curse_you_m or curse_short_m or forgive_m
        targ_name = (matched.group(1) or "").strip() if matched is not None else ""
        if not targ_name:
            usage = (
                "用法: CURSE <玩家名|ID> 或 CURSE YOU <玩家名|ID>"
                if is_curse
                else "用法: FORGIVE <玩家名|ID>"
            )
            return True, False, usage
        target = find_target_fn(actor, targ_name, entities)
        if not isinstance(target, PlayerEntity):
            return True, False, "未找到目标玩家"
        ok, msg = state.apply_curse(actor, target, delta=1 if is_curse else -1)
        if ok and is_curse and per_session is not None:
            speaker_label = (
                actor.character_name.upper()[:32] if actor.character_name else actor.identifier
            )
            curse_evt = ChatEvent(
                speaker_entity_id=actor.entity_id,
                speaker_name=speaker_label,
                text=stripped[:128],
                is_curse=True,
            )
            curse_pkt = msgspec.msgpack.encode(curse_evt)
            notified_sids: set[int] = set()
            if target.session_id > 0:
                per_session.setdefault(target.session_id, []).append(curse_pkt)
                notified_sids.add(target.session_id)
            for other in entities.all_entities():
                if other.session_id <= 0 or other.session_id in notified_sids:
                    continue
                near_actor = max(abs(other.x - actor.x), abs(other.y - actor.y)) <= 24
                near_target = max(abs(other.x - target.x), abs(other.y - target.y)) <= 24
                if near_actor or near_target:
                    per_session.setdefault(other.session_id, []).append(curse_pkt)
                    notified_sids.add(other.session_id)
        return True, ok, msg

    if not stripped.startswith("/"):
        return False, False, None

    parts = stripped.split(maxsplit=1)
    head = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    cmd_name = head[1:]

    if cmd_name in SUPPORTED_EMOTES:
        actor.emote = cmd_name
        actor.emote_until_ms = (now_ms if now_ms > 0 else 1) + EMOTE_DURATION_MS
        return True, True, f"表情: /{cmd_name}"
    if head == "/kin" and world_objects is not None:
        kins: list[str] = []
        for other in entities.all_entities():
            if other.entity_id == actor.entity_id:
                continue
            if max(abs(other.x - actor.x), abs(other.y - actor.y)) <= 12:
                rel = compute_kinship_label(actor, other, world_objects)
                if rel:
                    kins.append(f"{other.character_name or other.identifier}({rel})")
        return True, False, ("附近亲属: " + "、".join(kins) if kins else "附近 12 格内暂无亲属")
    is_bandage = head == "/bandage"
    is_heal_cmd = head == "/heal"
    if is_heal_cmd and actor.role == RoleLevel.ADMIN:
        return False, False, None
    if (is_bandage or is_heal_cmd) and world_objects is not None:
        target = actor
        if arg:
            found = find_target_fn(actor, arg, entities)
            if not isinstance(found, PlayerEntity):
                return True, False, "未找到治疗目标"
            target = found
        was_bleeding = target.bleeding_until_ms > now_ms or target.bleed_lethal_at_ms > 0
        had_fever = target.fever_until_ms > now_ms
        ok, msg = state.heal_bleeding(actor, target, world_objects, now_ms)
        if ok and per_session is not None and target.entity_id != actor.entity_id:
            if target.session_id > 0:
                notice = ChatEvent(
                    speaker_entity_id=0,
                    speaker_name="SYSTEM",
                    text=_format_healed_notice(
                        actor, was_bleeding=was_bleeding, had_fever=had_fever
                    ),
                    is_system=True,
                )
                per_session.setdefault(target.session_id, []).append(msgspec.msgpack.encode(notice))
        return True, ok, msg
    if head in ("/write", "/lead", "/follow", "/exile") and actor.age < 3.0:
        return True, False, "未满 3 岁无法执行该指令"
    if head == "/write":
        if not arg:
            return True, False, "用法: /write <铭文内容>"
        write_coords = (
            (actor.x, actor.y),
            (actor.x, actor.y - 1),
            (actor.x, actor.y + 1),
            (actor.x - 1, actor.y),
            (actor.x + 1, actor.y),
        )
        mid = 0
        for wx, wy in write_coords:
            mid = state.write_metadata(
                grid,
                wx,
                wy,
                arg,
                world_objects=world_objects,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
            )
            if mid > 0:
                break
        if mid <= 0:
            return True, False, "当前格及相邻格没有可书写铭文的物体"
        return True, False, f"已写入铭文 #{mid}: {arg[:32]}"
    if head == "/read":
        read_coords = (
            (actor.x, actor.y),
            (actor.x, actor.y - 1),
            (actor.x, actor.y + 1),
            (actor.x - 1, actor.y),
            (actor.x + 1, actor.y),
        )
        content = ""
        for rx, ry in read_coords:
            content = state.read_metadata(grid, rx, ry)
            if content:
                break
        return True, False, (f"铭文内容: {content}" if content else "当前格及相邻格没有铭文")
    if head in ("/lead", "/follow"):
        if not arg:
            return True, False, f"用法: {head} <玩家名|ID>"
        target = find_target_fn(actor, arg, entities)
        if not isinstance(target, PlayerEntity):
            return True, False, "未找到领袖目标"
        ok, msg = state.set_leader(actor, target)
        return True, ok, msg
    if head == "/unfol":
        ok, msg = state.set_leader(actor, None)
        return True, ok, msg
    if head == "/exile":
        if not arg:
            return True, False, "用法: /exile <玩家名|ID>"
        target = find_target_fn(actor, arg, entities)
        if not isinstance(target, PlayerEntity):
            return True, False, "未找到流放目标"
        ok, msg = state.exile_target(actor, target)
        if ok and per_session is not None and target.session_id > 0:
            exile_notice = ChatEvent(
                speaker_entity_id=0,
                speaker_name="SYSTEM",
                text=(
                    f"你已被 {actor.character_name or f'#{actor.entity_id}'} 流放，"
                    "在对方 8 格内将无法执行交互操作"
                ),
                is_system=True,
            )
            per_session.setdefault(target.session_id, []).append(
                msgspec.msgpack.encode(exile_notice)
            )
        return True, ok, msg
    return False, False, None
