"""Phase D OneLife mechanics: animal AI, wounds/healing, curses, metadata, emotes, monuments."""

from __future__ import annotations

import random
from collections.abc import Callable, Iterator, Mapping

import msgspec
from onelife_schema import ChatEvent, RoleLevel, ServerObjectDef, TileDelta, TransitionRule

from onelife_server.core.movement import is_tile_blocked
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.lineage import compute_kinship_label

SUPPORTED_EMOTES: frozenset[str] = frozenset(
    {"happy", "sad", "mad", "ill", "joy", "shock", "love", "wink", "blush"}
)
EMOTE_DURATION_MS: int = 8_000
BLEED_DURATION_MS: int = 30_000
ANIMAL_SENSE_RADIUS: int = 16
_HEAL_KEYWORDS: tuple[str, ...] = (
    "bandage",
    "needle",
    "thread",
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
            if dest.object_id != 0 or is_tile_blocked(nx, ny, tile_view, world_objects):
                break
            cx, cy = nx, ny
        if (cx, cy) != (x, y):
            return cx, cy
    return x, y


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
        self._cached_hazard_objs_id: int = 0
        self._cached_hazard_max_rad: int = 2

    def clear_entity(self, entity_id: int) -> None:
        """Remove exile and transient entity-scoped curse records for a departing entity."""
        self.exiled_by_leader.pop(entity_id, None)
        for exiled_set in self.exiled_by_leader.values():
            exiled_set.discard(entity_id)
        eid_key = f"eid:{entity_id}"
        self.curse_givers_by_target.pop(eid_key, None)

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
            givers[giver_key] = 1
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
                )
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
        if giver.entity_id == target.entity_id or giver_key == target_key:
            return False, "不能对自己执行诅咒或宽恕"
        givers = self.curse_givers_by_target.setdefault(target_key, {})
        if delta > 0:
            if givers.get(giver_key, 0) >= 1:
                return False, "你已经诅咒过该玩家"
            if giver.curse_tokens <= 0:
                return False, "没有可用的诅咒代币"
            giver.curse_tokens -= 1
            givers[giver_key] = 1
            if self._persist_curse_fn is not None and target.soul_id:
                self._persist_curse_fn(target_key, giver_key, True)
            target.curse_score = sum(givers.values())
            target.cursed = target.curse_score >= 3
            if target.soul_id:
                self.curse_scores_by_soul[target.soul_id] = target.curse_score
            return True, (
                f"已诅咒 {target.character_name or target.identifier} "
                f"(诅咒值: {target.curse_score})"
            )

        # Forgive: only an original curser can revoke their own curse
        if givers.get(giver_key, 0) <= 0:
            return False, "你未曾诅咒过该玩家，无法代为宽恕"
        givers.pop(giver_key, None)
        if not givers:
            self.curse_givers_by_target.pop(target_key, None)
        if self._persist_curse_fn is not None and target.soul_id:
            self._persist_curse_fn(target_key, giver_key, False)
        target.curse_score = sum(givers.values())
        target.cursed = target.curse_score >= 3
        if target.soul_id:
            if target.curse_score > 0:
                self.curse_scores_by_soul[target.soul_id] = target.curse_score
            else:
                self.curse_scores_by_soul.pop(target.soul_id, None)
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

    def _get_hazard_max_rad(self, world_objects: Mapping[int, ServerObjectDef]) -> int:
        objs_id = id(world_objects)
        if self._cached_hazard_objs_id == objs_id:
            return self._cached_hazard_max_rad
        max_rad = 2
        for obj in world_objects.values():
            if obj.deadly_distance > max_rad:
                max_rad = min(4, obj.deadly_distance)
                if max_rad == 4:
                    break
        self._cached_hazard_objs_id = objs_id
        self._cached_hazard_max_rad = max_rad
        return max_rad

    def check_deadly_hazards(
        self,
        entities: EntityTable,
        grid: ChunkGrid,
        world_objects: Mapping[int, ServerObjectDef],
        now_ms: int,
    ) -> list[PlayerEntity]:
        """Trigger lethal bleeding on players within `deadly_distance` of hazardous objects."""
        injured: list[PlayerEntity] = []
        from onelife_server.core.movement import iter_line_steps

        max_rad = self._get_hazard_max_rad(world_objects)
        offsets = range(-max_rad, max_rad + 1)
        for ent in entities.all_entities():
            if (
                ent.bleed_lethal_at_ms > 0
                or ent.bleeding_until_ms > now_ms
                or ent.hazard_immune_until_ms > now_ms
            ):
                continue
            hit = False
            for dy in offsets:
                for dx in offsets:
                    dist = max(abs(dx), abs(dy))
                    t = grid.get_tile(ent.x + dx, ent.y + dy)
                    obj = world_objects.get(t.object_id) if t.object_id > 0 else None
                    if obj is not None and obj.deadly_distance > 0 and obj.deadly_distance >= dist:
                        if dist > 1:
                            blocked_by_wall = False
                            for sx, sy in iter_line_steps(ent.x, ent.y, ent.x + dx, ent.y + dy):
                                if (sx, sy) == (ent.x + dx, ent.y + dy):
                                    continue
                                wt = grid.get_tile(sx, sy)
                                wobj = world_objects.get(wt.object_id) if wt.object_id > 0 else None
                                if wobj is not None and wobj.wall_layer:
                                    blocked_by_wall = True
                                    break
                            if blocked_by_wall:
                                continue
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
        """Bandage/treat bleeding on self or adjacent player, consuming the medical item."""
        if healer.age < 3.0 or healer.carried_by_entity_id > 0:
            return False, "当前状态无法包扎"
        if target.bleeding_until_ms <= now_ms and target.bleed_lethal_at_ms <= 0:
            return False, "目标当前没有流血"
        if max(abs(healer.x - target.x), abs(healer.y - target.y)) > 2:
            return False, "距离过远，无法包扎"
        held_obj = world_objects.get(healer.held_object_id) if healer.held_object_id > 0 else None
        if not is_healing_item(held_obj):
            return False, "需要手持绷带、针线或药膏才能包扎止血"
        healer.held_object_id = 0
        healer.held_contained_ids = ()
        healer.held_contained_etas_ms = ()
        healer.held_decay_eta_ms = 0
        healer.held_decay_time_stretch = 1.0
        healer.held_metadata_id = 0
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
    upper = txt.upper()
    if upper.startswith("CURSE YOU ") or upper.startswith("FORGIVE "):
        is_curse = upper.startswith("CURSE YOU ")
        targ_name = txt[10:].strip() if is_curse else txt[8:].strip()
        target = find_target_fn(actor, targ_name, entities)
        if not isinstance(target, PlayerEntity):
            return True, False, "未找到目标玩家"
        ok, msg = state.apply_curse(actor, target, delta=1 if is_curse else -1)
        return True, ok, msg
    low = txt.lower()
    emote_parts = low[1:].split(maxsplit=1) if low.startswith("/") else []
    if emote_parts and emote_parts[0] in SUPPORTED_EMOTES:
        emote_name = emote_parts[0]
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
    is_bandage = low == "/bandage" or low.startswith("/bandage ")
    is_heal_cmd = low == "/heal" or low.startswith("/heal ")
    if (is_bandage or is_heal_cmd) and world_objects is not None:
        prefix_len = 8 if is_bandage else 5
        targ_name = txt[prefix_len:].strip()
        target = actor
        if targ_name:
            found = find_target_fn(actor, targ_name, entities)
            if not isinstance(found, PlayerEntity):
                if is_heal_cmd and actor.role == RoleLevel.ADMIN:
                    return False, False, None
                return True, False, "未找到治疗目标"
            target = found
        if is_heal_cmd and actor.role == RoleLevel.ADMIN:
            target_bleeding = target.bleeding_until_ms > now_ms or target.bleed_lethal_at_ms > 0
            held_obj = world_objects.get(actor.held_object_id) if actor.held_object_id > 0 else None
            if not (target_bleeding and is_healing_item(held_obj)):
                return False, False, None
        ok, msg = state.heal_bleeding(actor, target, world_objects, now_ms)
        if ok and per_session is not None and target.entity_id != actor.entity_id:
            if target.session_id > 0:
                notice = ChatEvent(
                    speaker_entity_id=0,
                    speaker_name="SYSTEM",
                    text=f"{actor.character_name or f'#{actor.entity_id}'} 为你包扎止血了",
                    is_system=True,
                )
                per_session.setdefault(target.session_id, []).append(msgspec.msgpack.encode(notice))
        return True, ok, msg
    if low.startswith("/write "):
        body = txt[7:].strip()
        if not body:
            return True, False, "用法: /write <铭文内容>"
        mid = state.write_metadata(
            grid,
            actor.x,
            actor.y,
            body,
            world_objects=world_objects,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
        )
        if mid <= 0:
            return True, False, "当前格没有可书写铭文的物体"
        return True, False, f"已写入铭文 #{mid}: {body[:32]}"
    if low == "/read":
        content = state.read_metadata(grid, actor.x, actor.y)
        return True, False, (f"铭文内容: {content}" if content else "当前格没有铭文")
    if low.startswith("/lead "):
        targ_name = txt[6:].strip()
        target = find_target_fn(actor, targ_name, entities)
        if not isinstance(target, PlayerEntity):
            return True, False, "未找到领袖目标"
        return True, True, state.set_leader(actor, target)
    if low == "/unfol":
        return True, True, state.set_leader(actor, None)
    if low.startswith("/exile "):
        targ_name = txt[7:].strip()
        target = find_target_fn(actor, targ_name, entities)
        if not isinstance(target, PlayerEntity):
            return True, False, "未找到流放目标"
        ok, msg = state.exile_target(actor, target)
        return True, ok, msg
    return False, False, None
