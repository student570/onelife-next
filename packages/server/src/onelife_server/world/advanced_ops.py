"""Phase D OneLife mechanics: animal AI, wounds/healing, curses, metadata, emotes, monuments."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping

from onelife_schema import ServerObjectDef, TransitionRule

from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lineage import compute_kinship_label

SUPPORTED_EMOTES: frozenset[str] = frozenset(
    {"happy", "sad", "mad", "ill", "joy", "shock", "love", "wink", "blush"}
)
EMOTE_DURATION_MS: int = 8_000
BLEED_DURATION_MS: int = 30_000
_HEAL_KEYWORDS: tuple[str, ...] = ("bandage", "needle", "thread", "salve", "poultice", "pad")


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
) -> tuple[int, int]:
    """Compute next `(nx, ny)` for `TransitionRule.move` (1=chase, 2=flee, 3=rand, 4-7=NSEW).

    Walks tile-by-tile up to `desired_move_dist`, stopping before blocking/occupied tiles
    so animals cannot tunnel through walls, and lazily generates crossed chunks.
    """
    mode = rule.move
    step_dist = max(1, rule.desired_move_dist)
    dx, dy = 0, 0
    if mode in (1, 2) and players:
        nearest = min(players, key=lambda p: abs(p.x - x) + abs(p.y - y))
        sx = 1 if nearest.x > x else (-1 if nearest.x < x else 0)
        sy = 1 if nearest.y > y else (-1 if nearest.y < y else 0)
        if mode == 2:
            sx, sy = -sx, -sy
        dx, dy = (sx, 0) if abs(nearest.x - x) >= abs(nearest.y - y) else (0, sy)
    elif mode == 3:
        dx, dy = rng.choice(((1, 0), (-1, 0), (0, 1), (0, -1)))
    elif mode == 4:
        dy = 1
    elif mode == 5:
        dy = -1
    elif mode == 6:
        dx = 1
    elif mode == 7:
        dx = -1

    if dx == 0 and dy == 0:
        return x, y
    cur = grid.get_tile(x, y)
    if cur.object_id <= 0 or cur.object_id not in world_objects:
        return x, y

    cx, cy = x, y
    for _ in range(step_dist):
        nx, ny = cx + dx, cy + dy
        if ensure_chunk_fn is not None:
            cc, _ = world_to_chunk(nx, ny)
            if not grid.has_chunk(cc):
                ensure_chunk_fn(cc)
        dest = grid.get_tile(nx, ny)
        if dest.object_id != 0:
            break
        cx, cy = nx, ny
    return cx, cy


def is_healing_item(obj: ServerObjectDef | None) -> bool:
    """Return True if object represents a medical bandage/needle/thread/salve."""
    if obj is None:
        return False
    low = f"{obj.base_name} {obj.raw_description}".lower()
    return any(kw in low for kw in _HEAL_KEYWORDS)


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
        self._persist_meta_fn: Callable[[int, str], None] | None = None
        self._persist_curse_fn: Callable[[str, str, bool], None] | None = None

    def bind_persistence(
        self,
        *,
        persist_meta_fn: Callable[[int, str], None],
        persist_curse_fn: Callable[[str, str, bool], None],
    ) -> None:
        self._persist_meta_fn = persist_meta_fn
        self._persist_curse_fn = persist_curse_fn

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
            givers = self.curse_givers_by_target.setdefault(target_key, {})
            givers[giver_key] = givers.get(giver_key, 0) + 1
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
    ) -> int:
        tile = grid.get_tile(x, y)
        if world_objects is not None and tile.object_id > 0:
            obj = world_objects.get(tile.object_id)
            if obj is not None and not (obj.writable or obj.may_have_metadata):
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
            ),
        )
        return mid

    def read_metadata(self, grid: ChunkGrid, x: int, y: int) -> str:
        tile = grid.get_tile(x, y)
        return self.metadata_texts.get(tile.metadata_id, "")

    @staticmethod
    def _curse_key(ent: PlayerEntity) -> str:
        return ent.soul_id if ent.soul_id else f"eid:{ent.entity_id}"

    def apply_curse(
        self, giver: PlayerEntity, target: PlayerEntity, *, delta: int = 1
    ) -> tuple[bool, str]:
        giver_key = self._curse_key(giver)
        target_key = self._curse_key(target)
        givers = self.curse_givers_by_target.setdefault(target_key, {})
        if delta > 0:
            if giver.curse_tokens <= 0:
                return False, "没有可用的诅咒代币"
            giver.curse_tokens -= 1
            givers[giver_key] = givers.get(giver_key, 0) + 1
            if self._persist_curse_fn is not None and target.soul_id:
                self._persist_curse_fn(target_key, giver_key, True)
            target.curse_score = max(target.curse_score + 1, sum(givers.values()))
            target.cursed = target.curse_score >= 3
            if target.soul_id:
                self.curse_scores_by_soul[target.soul_id] = target.curse_score
            return True, (
                f"已诅咒 {target.character_name or target.identifier} "
                f"(诅咒值: {target.curse_score})"
            )

        # Forgive: only an original curser can revoke their own curse
        cur_count = givers.get(giver_key, 0)
        if cur_count <= 0:
            return False, "你未曾诅咒过该玩家，无法代为宽恕"
        if cur_count == 1:
            givers.pop(giver_key, None)
            if self._persist_curse_fn is not None and target.soul_id:
                self._persist_curse_fn(target_key, giver_key, False)
        else:
            givers[giver_key] = cur_count - 1
        target.curse_score = max(0, target.curse_score - 1)
        target.cursed = target.curse_score >= 3
        if target.soul_id:
            self.curse_scores_by_soul[target.soul_id] = target.curse_score
        return True, f"已宽恕 {target.character_name or target.identifier}"

    def set_leader(self, follower: PlayerEntity, leader: PlayerEntity | None) -> str:
        if leader is None:
            follower.leader_entity_id = 0
            return "已取消跟随领袖"
        if leader.entity_id == follower.entity_id:
            return "不能认自己为领袖"
        follower.leader_entity_id = leader.entity_id
        return f"已认 {leader.character_name or leader.identifier} 为领袖"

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

    def record_monument_or_apocalypse(self, obj: ServerObjectDef) -> str | None:
        """Track monument calls/steps/completion and apocalypse triggers."""
        if obj.apocalypse_trigger and not self.apocalypse_triggered:
            self.apocalypse_triggered = True
            return "末日仪式已触发！世界震颤不已！"
        if obj.monument_call:
            self.monument_calls += 1
            return f"纪念碑召唤响彻大地！(第 {self.monument_calls} 次)"
        if obj.monument_step:
            self.monument_steps += 1
            return f"纪念碑建设推进了一步！(第 {self.monument_steps} 步)"
        if obj.monument_done:
            return "一座伟大的纪念碑落成！"
        return None

    def check_deadly_hazards(
        self,
        entities: EntityTable,
        grid: ChunkGrid,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
    ) -> list[PlayerEntity]:
        """Trigger lethal bleeding on players within `deadly_distance` of hazardous objects."""
        injured: list[PlayerEntity] = []
        max_rad = 2
        for obj in world_objects.values():
            if obj.deadly_distance > max_rad:
                max_rad = min(4, obj.deadly_distance)
                if max_rad == 4:
                    break
        offsets = range(-max_rad, max_rad + 1)
        for ent in entities.all_entities():
            if ent.bleeding_until_ms > now_ms or ent.hazard_immune_until_ms > now_ms:
                continue
            hit = False
            for dy in offsets:
                for dx in offsets:
                    if dx == 0 and dy == 0:
                        continue
                    dist = max(abs(dx), abs(dy))
                    t = grid.get_tile(ent.x + dx, ent.y + dy)
                    obj = world_objects.get(t.object_id) if t.object_id > 0 else None
                    if obj is not None and obj.deadly_distance >= dist:
                        ent.bleeding_until_ms = now_ms + BLEED_DURATION_MS
                        ent.bleed_lethal_at_ms = now_ms + BLEED_DURATION_MS
                        injured.append(ent)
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
        """Bandage/treat bleeding on self or adjacent player using a medical item."""
        if target.bleeding_until_ms <= now_ms:
            return False, "目标当前没有流血"
        if max(abs(healer.x - target.x), abs(healer.y - target.y)) > 2:
            return False, "距离过远，无法包扎"
        held_obj = world_objects.get(healer.held_object_id) if healer.held_object_id > 0 else None
        if not is_healing_item(held_obj):
            return False, "需要手持绷带、针线或药膏才能包扎止血"
        target.bleeding_until_ms = 0
        target.bleed_lethal_at_ms = 0
        target.hazard_immune_until_ms = now_ms + 3_000
        return True, f"已为 {target.character_name or target.identifier} 包扎止血"


def handle_advanced_chat(
    state: AdvancedWorldState,
    actor: PlayerEntity,
    txt: str,
    entities: EntityTable,
    grid: ChunkGrid,
    find_target_fn: object,
    *,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
    now_ms: int = 0,
) -> tuple[bool, bool, str | None]:
    """Handle Phase D chat/slash ops: CURSE/FORGIVE, /write, /read, /lead, /exile, /heal, emotes.

    Returns `(handled, entity_dirty, reply_text)`.
    """
    upper = txt.upper()
    if upper.startswith("CURSE YOU ") or upper.startswith("FORGIVE "):
        is_curse = upper.startswith("CURSE YOU ")
        targ_name = txt[10:].strip() if is_curse else txt[8:].strip()
        target = find_target_fn(actor, targ_name, entities)  # type: ignore[operator]
        if not isinstance(target, PlayerEntity):
            return True, False, "未找到目标玩家"
        ok, msg = state.apply_curse(actor, target, delta=1 if is_curse else -1)
        return True, ok, msg
    low = txt.lower()
    if low.startswith("/") and low[1:].split(maxsplit=1)[0] in SUPPORTED_EMOTES:
        emote_name = low[1:].split(maxsplit=1)[0]
        actor.emote = emote_name
        actor.emote_until_ms = (now_ms if now_ms > 0 else 1) + EMOTE_DURATION_MS
        return True, True, f"表情: /{emote_name}"
    if low == "/kin" and world_objects is not None:
        kins: list[str] = []
        for other in entities.all_entities():
            if other.entity_id == actor.entity_id:
                continue
            if max(abs(other.x - actor.x), abs(other.y - actor.y)) <= 12:
                rel = compute_kinship_label(actor, other, world_objects)
                if rel:
                    kins.append(f"{other.character_name or other.identifier}({rel})")
        return True, False, ("附近亲属: " + "、".join(kins) if kins else "附近 12 格内暂无亲属")
    if (low == "/heal" or low.startswith("/heal ")) and world_objects is not None:
        targ_name = txt[5:].strip()
        target = actor
        if targ_name:
            found = find_target_fn(actor, targ_name, entities)  # type: ignore[operator]
            if not isinstance(found, PlayerEntity):
                return True, False, "未找到治疗目标"
            target = found
        ok, msg = state.heal_bleeding(actor, target, world_objects, now_ms)
        return True, ok, msg
    if low.startswith("/write "):
        body = txt[7:].strip()
        if not body:
            return True, False, "用法: /write <铭文内容>"
        mid = state.write_metadata(grid, actor.x, actor.y, body, world_objects=world_objects)
        if mid <= 0:
            return True, False, "当前格的物体不可书写铭文"
        return True, False, f"已写入铭文 #{mid}: {body[:32]}"
    if low == "/read":
        content = state.read_metadata(grid, actor.x, actor.y)
        return True, False, (f"铭文内容: {content}" if content else "当前格没有铭文")
    if low.startswith("/lead "):
        targ_name = txt[6:].strip()
        target = find_target_fn(actor, targ_name, entities)  # type: ignore[operator]
        if not isinstance(target, PlayerEntity):
            return True, False, "未找到领袖目标"
        return True, True, state.set_leader(actor, target)
    if low == "/unfol":
        return True, True, state.set_leader(actor, None)
    if low.startswith("/exile "):
        targ_name = txt[7:].strip()
        target = find_target_fn(actor, targ_name, entities)  # type: ignore[operator]
        if not isinstance(target, PlayerEntity):
            return True, False, "未找到流放目标"
        ok, msg = state.exile_target(actor, target)
        return True, ok, msg
    return False, False, None
