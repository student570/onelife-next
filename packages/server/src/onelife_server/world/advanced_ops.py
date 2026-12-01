"""Phase D OneLife mechanics: animal move AI, wounds, nursing, curses, metadata, leadership."""

from __future__ import annotations

import random
from collections.abc import Mapping

from onelife_schema import ServerObjectDef, TransitionRule

from onelife_server.world.chunk_grid import ChunkGrid, TileState
from onelife_server.world.entities import EntityTable, PlayerEntity


def compute_animal_step(
    *,
    x: int,
    y: int,
    rule: TransitionRule,
    players: list[PlayerEntity],
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    rng: random.Random,
) -> tuple[int, int]:
    """Compute next `(nx, ny)` for `TransitionRule.move` (1=chase, 2=flee, 3=rand, 4-7=NSEW)."""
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

    nx, ny = x + dx * step_dist, y + dy * step_dist
    if (nx, ny) == (x, y):
        return x, y
    dest = grid.get_tile(nx, ny)
    if dest.object_id != 0:
        return x, y
    cur = grid.get_tile(x, y)
    if cur.object_id <= 0 or cur.object_id not in world_objects:
        return x, y
    return nx, ny


class AdvancedWorldState:
    """In-memory state for curses, writable metadata texts, leadership, and monuments."""

    def __init__(self) -> None:
        self.metadata_texts: dict[int, str] = {}
        self.next_metadata_id: int = 1
        self.curse_scores_by_soul: dict[str, int] = {}
        self.exiled_by_leader: dict[int, set[int]] = {}
        self.monument_calls: int = 0
        self.apocalypse_triggered: bool = False

    def write_metadata(self, grid: ChunkGrid, x: int, y: int, text: str) -> int:
        tile = grid.get_tile(x, y)
        mid = tile.metadata_id if tile.metadata_id > 0 else self.next_metadata_id
        if tile.metadata_id <= 0:
            self.next_metadata_id += 1
        self.metadata_texts[mid] = text[:256]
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

    def apply_curse(
        self, giver: PlayerEntity, target: PlayerEntity, *, delta: int = 1
    ) -> tuple[bool, str]:
        if delta > 0 and giver.curse_tokens <= 0:
            return False, "没有可用的诅咒代币"
        if delta > 0:
            giver.curse_tokens -= 1
        target.curse_score = max(0, target.curse_score + delta)
        target.cursed = target.curse_score >= 3
        if target.soul_id:
            self.curse_scores_by_soul[target.soul_id] = target.curse_score
        return True, (
            f"已诅咒 {target.character_name or target.identifier} (诅咒值: {target.curse_score})"
            if delta > 0
            else f"已宽恕 {target.character_name or target.identifier}"
        )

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

    def check_deadly_hazards(
        self,
        entities: EntityTable,
        grid: ChunkGrid,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
    ) -> list[PlayerEntity]:
        """Trigger bleeding on players adjacent to deadly_distance > 0 objects."""
        injured: list[PlayerEntity] = []
        for ent in entities.all_entities():
            if ent.bleeding_until_ms > now_ms:
                continue
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    t = grid.get_tile(ent.x + dx, ent.y + dy)
                    obj = world_objects.get(t.object_id) if t.object_id > 0 else None
                    if obj is not None and obj.deadly_distance > 0:
                        ent.bleeding_until_ms = now_ms + 30_000
                        injured.append(ent)
                        break
                if ent.bleeding_until_ms > now_ms:
                    break
        return injured


def handle_advanced_chat(
    state: AdvancedWorldState,
    actor: PlayerEntity,
    txt: str,
    entities: EntityTable,
    grid: ChunkGrid,
    find_target_fn: object,
) -> tuple[bool, bool, str | None]:
    """Handle Phase D chat/slash ops: CURSE YOU, FORGIVE, /write, /read, /lead, /unfol, /exile.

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
    if low.startswith("/write "):
        body = txt[7:].strip()
        if not body:
            return True, False, "用法: /write <铭文内容>"
        mid = state.write_metadata(grid, actor.x, actor.y, body)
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
