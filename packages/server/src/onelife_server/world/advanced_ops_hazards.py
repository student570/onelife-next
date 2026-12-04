"""Animal stepping, object predicates, deadly hazards, and wound/fever healing helpers."""

from __future__ import annotations

import random
from collections.abc import Callable, Iterator, Mapping
from typing import TYPE_CHECKING

import msgspec
from onelife_schema import ChatEvent, ServerObjectDef, TileDelta, TransitionRule

from onelife_server.core.containers import compute_effective_speed_mult
from onelife_server.core.movement import is_tile_blocked, iter_line_steps
from onelife_server.core.transition_engine import lookup_auto_decay
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.entities import EntityTable, PlayerEntity
from onelife_server.world.timing_wheel import DEFAULT_EPOCH_SECONDS, compute_decay_duration_ms

if TYPE_CHECKING:
    from onelife_server.core.transition_engine import TransitionIndex
    from onelife_server.world.animal_motion import AnimalMotionManager

BLEED_DURATION_MS: int = 30_000
FEVER_DURATION_MS: int = 35_000
YELLOW_FEVER_OBJECT_ID: int = 2155
ANIMAL_SENSE_RADIUS: int = 16
ANTIVENOM_OBJECT_IDS: frozenset[int] = frozenset({1373, 1374, 3605})
HEAL_OBJECT_IDS = frozenset({192, 1126, 1373, 1374, 1386, 3068, 3605, 5860, 5861, 5862, 5863})
_HSRC = (192, 1126, 1373, 1374, 1386, 3068, 3605, 3632, 3647, 3662)
_HDST = (191, 191, 235, 1372, 235, 1376, 3617, 3351, 3351, 3617)
HEAL_EMPTY_CONTAINER_MAP: dict[int, int] = dict(zip(_HSRC, _HDST, strict=True))
_HK = "bandage|sterile wool pad|sterile pad|salve|poultice|sanitary pad|gauze pad|antivenom"
HEAL_KEYWORDS: tuple[str, ...] = tuple(_HK.split("|"))
_WK = (
    "sign|grave|tombstone|burial|origgrave|notice|plaque|monument|memorial|epitaph|written|writable"
)
WRITABLE_KEYWORDS: tuple[str, ...] = tuple(_WK.split("|"))
_CARDINAL_MOVE_DIRS: dict[int, tuple[int, int]] = {4: (0, 1), 5: (0, -1), 6: (1, 0), 7: (-1, 0)}
_LAST_HAZARD_KINDS: dict[int, str] = {}


def pop_last_hazard_kind(entity_id: int) -> str:
    """Return and clear the hazard kind (`fever`/`bleeding`) last triggered for `entity_id`."""
    return _LAST_HAZARD_KINDS.pop(entity_id, "")


class GridTileView(Mapping[tuple[int, int], TileState]):
    """Read-only `(x, y) -> TileState` view over a `ChunkGrid`."""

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
    """Compute next `(nx, ny)` for `TransitionRule.move` (1=chase, 2=flee, 3=rand, 4-7=NSEW)."""
    _ = ensure_chunk_fn  # Animals never generate uninhabited new chunks
    mode, step_dist, candidate_dirs = (
        rule.move,
        max(1, rule.desired_move_dist),
        list[tuple[int, int]](),
    )
    if mode in (1, 2) and players:
        r = ANIMAL_SENSE_RADIUS
        nearby = [
            p for p in players if not p.disconnected_at_ms and max(abs(p.x - x), abs(p.y - y)) <= r
        ]
        if not nearby:
            return x, y
        n = min(nearby, key=lambda p: abs(p.x - x) + abs(p.y - y))
        sgn = -1 if mode == 2 else 1
        sx = (sgn if n.x > x else -sgn) if n.x != x else 0
        sy = (sgn if n.y > y else -sgn) if n.y != y else 0
        axes = ((sx, 0), (0, sy)) if abs(n.x - x) >= abs(n.y - y) else ((0, sy), (sx, 0))
        candidate_dirs.extend(d for d in axes if d != (0, 0))
    elif mode == 3:
        candidate_dirs = [(1, 0), (-1, 0), (0, 1), (0, -1)]
        rng.shuffle(candidate_dirs)
    elif mode in _CARDINAL_MOVE_DIRS:
        candidate_dirs.append(_CARDINAL_MOVE_DIRS[mode])

    cur_oid = grid.get_tile(x, y).object_id
    if not candidate_dirs or cur_oid <= 0 or cur_oid not in world_objects:
        return x, y

    tile_view = GridTileView(grid)
    for dx, dy in candidate_dirs:
        cx, cy = x, y
        for _ in range(step_dist):
            nx, ny = cx + dx, cy + dy
            if not grid.has_chunk(world_to_chunk(nx, ny)[0]):
                break
            d_id = grid.get_tile(nx, ny).object_id
            if d_id != 0:
                by_k = transition_index.by_key if transition_index is not None else None
                if by_k and any(
                    o > 0 and ((o, d_id, False, False) in by_k or (o, d_id, False, True) in by_k)
                    for o in (source_oid, moving_oid)
                ):
                    cx, cy = nx, ny
                    break
                d_obj = world_objects.get(d_id)
                if (
                    d_obj is not None
                    and d_obj.wall_layer
                    and not d_obj.blocks_walking
                    and d_obj.r_value <= 0.0
                    and "+blocksmoving" not in d_obj.raw_description.lower()
                ):
                    bx, by = nx + dx, ny + dy
                    if not grid.has_chunk(world_to_chunk(bx, by)[0]):
                        break
                    if grid.get_tile(bx, by).object_id != 0 or is_tile_blocked(
                        bx, by, tile_view, world_objects
                    ):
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


def is_writable_object(obj: ServerObjectDef | None) -> bool:
    """Return True for writable signs, notices, plaques, and fresh/aged graves."""
    if obj is None or obj.floor:
        return False
    return (
        obj.writable
        or obj.written
        or obj.may_have_metadata
        or obj.death_marker
        or any(kw in f"{obj.base_name} {obj.raw_description}".lower() for kw in WRITABLE_KEYWORDS)
    )


def _in_ids(obj: ServerObjectDef, ids: frozenset[int]) -> bool:
    return obj.id in ids or (obj.is_use_dummy and obj.use_dummy_parent in ids)


def is_antivenom_item(obj: ServerObjectDef | None) -> bool:
    """Return True for v437 antivenom items used to treat venomous snakebites."""
    if obj is None:
        return False
    if _in_ids(obj, ANTIVENOM_OBJECT_IDS):
        return True
    low = f"{obj.base_name} {obj.raw_description}".lower()
    return not (obj.wall_layer or obj.floor) and "sealed" not in low and "antivenom" in low


def is_healing_item(obj: ServerObjectDef | None) -> bool:
    """Return True only for real medical bandages/sterile wool pads/salves/antivenom."""
    if obj is None:
        return False
    if _in_ids(obj, HEAL_OBJECT_IDS):
        return True
    if obj.wall_layer or obj.floor:
        return False
    low = f"{obj.base_name} {obj.raw_description}".lower()
    if any(b in low for b in ("dirty", "bloody", "sealed")):
        return False
    return any(kw in low for kw in HEAL_KEYWORDS)


def is_environmental_hazard(obj: ServerObjectDef | None) -> bool:
    """Return True only for permanent living/environmental hazards, excluding ground tools."""
    if obj is None or obj.deadly_distance <= 0 or not obj.permanent:
        return False
    if obj.rideable or obj.id == 4762:
        return False
    low = f"{obj.base_name} {obj.raw_description}".lower()
    return "tattoo needle" not in low and "+tool" not in low


def is_mosquito_swarm(obj: ServerObjectDef) -> bool:
    return obj.id == 2156 or obj.base_name.lower() == "mosquito swarm"


def public_label(ent: PlayerEntity) -> str:
    """Return safe public player label without ever exposing private `identifier`."""
    return ent.character_name.upper()[:32] if ent.character_name else f"#{ent.entity_id}"


def format_healed_notice(
    healer: PlayerEntity, *, was_bleeding: bool, had_fever: bool, used_antivenom: bool = False
) -> str:
    _ = (was_bleeding, had_fever)
    lbl = public_label(healer)
    pfx = f"{lbl} 使用抗蛇毒道具为你" if used_antivenom else f"{lbl} 为你"
    return f"{pfx}{'解毒止血了' if used_antivenom else '包扎止血了'}"


def is_wall_at(
    grid: ChunkGrid, world_objects: Mapping[int, ServerObjectDef], x: int, y: int
) -> bool:
    oid = grid.get_tile(x, y).object_id
    return oid > 0 and (w := world_objects.get(oid)) is not None and w.blocks_walking


def has_wall_between(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    x0: int,
    y0: int,
    x1: int,
    y1: int,
) -> bool:
    """Return True if a `blocks_walking` wall obstructs line-of-sight between two tiles."""
    if x0 == x1 and y0 == y1:
        return False
    px, py = x0, y0
    for sx, sy in iter_line_steps(x0, y0, x1, y1):
        if (
            sx != px
            and sy != py
            and is_wall_at(grid, world_objects, sx, py)
            and is_wall_at(grid, world_objects, px, sy)
        ):
            return True
        if (sx, sy) != (x1, y1) and is_wall_at(grid, world_objects, sx, sy):
            return True
        px, py = sx, sy
    return False


def _next_healing_item_id(
    held_obj: ServerObjectDef,
    world_objects: Mapping[int, ServerObjectDef],
    transition_index: TransitionIndex | None = None,
) -> int:
    """Step down a multi-use medical item or return its empty container on final use."""
    if held_obj.use_dummy_ids and held_obj.use_dummy_ids[-1] in world_objects:
        return held_obj.use_dummy_ids[-1]
    parent_id = (
        held_obj.use_dummy_parent
        if held_obj.is_use_dummy and held_obj.use_dummy_parent > 0
        else held_obj.id
    )
    parent = (
        world_objects.get(parent_id)
        if held_obj.is_use_dummy and held_obj.use_dummy_parent > 0
        else None
    )
    dummies = parent.use_dummy_ids if parent is not None else ()
    if dummies:
        idx = held_obj.use_dummy_index
        if not (0 <= idx < len(dummies) and dummies[idx] == held_obj.id):
            idx = dummies.index(held_obj.id) if held_obj.id in dummies else 0
        if idx > 0 and dummies[idx - 1] in world_objects:
            return dummies[idx - 1]
    if transition_index is not None:
        for t_id in (0, -1):
            r = transition_index.by_key.get((held_obj.id, t_id, False, False))
            if r and r.new_actor > 0 and r.new_actor in world_objects:
                return r.new_actor
    empty_id = HEAL_EMPTY_CONTAINER_MAP.get(parent_id, 0)
    return empty_id if empty_id in world_objects else 0


def check_deadly_hazards_impl(
    *,
    max_rad: int,
    entities: EntityTable,
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    transition_index: TransitionIndex | None = None,
    schedule_tile_fn: Callable[[int, int, int, int], int] | None = None,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]] | None = None,
    animal_motion: AnimalMotionManager | None = None,
) -> list[PlayerEntity]:
    """Trigger lethal bleeding on players within `deadly_distance` of hazardous creatures."""
    _LAST_HAZARD_KINDS.clear()
    injured: list[PlayerEntity] = []
    if max_rad <= 0:
        return injured
    offsets = range(-max_rad, max_rad + 1)
    for ent in entities.all_entities():
        if ent.disconnected_at_ms > 0 or ent.hazard_immune_until_ms > now_ms:
            continue
        already_bleeding = ent.bleed_lethal_at_ms > 0 or ent.bleeding_until_ms > now_ms
        already_fever = ent.fever_until_ms > now_ms
        if already_bleeding and already_fever:
            continue
        hit = False
        for dy in offsets:
            for dx in offsets:
                hx, hy = ent.x + dx, ent.y + dy
                oid = grid.get_tile(hx, hy).object_id
                obj = world_objects.get(oid) if oid > 0 else None
                if obj is None or not is_environmental_hazard(obj):
                    continue
                if dx * dx + dy * dy > obj.deadly_distance * obj.deadly_distance:
                    continue
                is_mosquito = is_mosquito_swarm(obj)
                if (is_mosquito and already_fever) or (not is_mosquito and already_bleeding):
                    continue
                if (dx or dy) and has_wall_between(grid, world_objects, ent.x, ent.y, hx, hy):
                    continue
                if is_mosquito:
                    ent.fever_until_ms = ent.emote_until_ms = now_ms + FEVER_DURATION_MS
                    ent.fever_object_id, ent.emote = YELLOW_FEVER_OBJECT_ID, "ill"
                    _LAST_HAZARD_KINDS[ent.entity_id] = "fever"
                else:
                    ent.bleeding_until_ms = ent.bleed_lethal_at_ms = now_ms + BLEED_DURATION_MS
                    ent.last_hazard_object_id, ent.last_attacker_entity_id = obj.id, 0
                    _LAST_HAZARD_KINDS[ent.entity_id] = "bleeding"
                injured.append(ent)
                if transition_index is not None and schedule_tile_fn is not None:
                    cooldown_id = 0
                    ar = transition_index.by_key.get((obj.id, 0, False, False))
                    if (
                        ar
                        and ar.new_actor > 0
                        and ar.new_actor != obj.id
                        and ar.new_actor in world_objects
                    ):
                        cooldown_id = ar.new_actor
                    elif obj.id == 418 and 427 in world_objects:
                        cooldown_id = 427
                    if cooldown_id > 0:
                        if animal_motion is not None:
                            animal_motion.cancel_at(hx, hy)
                        schedule_tile_fn(hx, hy, cooldown_id, now_ms)
                        if changed_tiles_by_chunk is not None:
                            u = grid.get_tile(hx, hy)
                            cc, _ = world_to_chunk(hx, hy)
                            td = TileDelta(
                                hx,
                                hy,
                                cooldown_id,
                                u.contained_ids,
                                u.metadata_id,
                                u.floor_id,
                                contained_sub_ids=u.contained_sub_ids,
                            )
                            changed_tiles_by_chunk.setdefault(cc, []).append(td)
                hit = True
                break
            if hit:
                break
    return injured


def heal_bleeding_impl(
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
    if healer.age < 3.0 or healer.carried_by_entity_id > 0:
        return False, "当前状态无法包扎"
    if target.disconnected_at_ms > 0:
        return False, "目标已离线，无法包扎治疗"
    is_bleeding = target.bleeding_until_ms > now_ms or target.bleed_lethal_at_ms > 0
    has_fever = target.fever_until_ms > now_ms
    if not is_bleeding:
        if has_fever:
            return False, "黄热病无法通过包扎或缝合治愈，请保持避热进食等待自然消退"
        return False, "目标当前没有流血"
    if max(abs(healer.x - target.x), abs(healer.y - target.y)) > 2:
        return False, "距离过远，无法包扎"
    if grid and healer.entity_id != target.entity_id:
        if has_wall_between(grid, world_objects, healer.x, healer.y, target.x, target.y):
            return False, "隔墙无法包扎治疗"
    held_obj = world_objects.get(healer.held_object_id) if healer.held_object_id > 0 else None
    if held_obj is None or not is_healing_item(held_obj):
        return False, "需要手持绷带、无菌羊毛垫或抗蛇毒道具才能包扎治疗"
    used_antivenom = is_antivenom_item(held_obj)
    is_snakebite = is_bleeding and target.last_hazard_object_id == 764
    if is_snakebite and not used_antivenom:
        return False, "响尾蛇咬伤需要使用抗蛇毒道具解毒"
    known_non_snake = (
        not is_bleeding or target.last_hazard_object_id > 0 or target.last_attacker_entity_id > 0
    )
    if used_antivenom and not is_snakebite and known_non_snake:
        return False, "抗蛇毒道具仅用于治疗响尾蛇咬伤"
    new_held = _next_healing_item_id(held_obj, world_objects, transition_index)
    healer.held_object_id, healer.held_metadata_id, healer.held_decay_time_stretch = (
        new_held,
        0,
        1.0,
    )
    healer.held_contained_ids = healer.held_contained_sub_ids = ()
    healer.held_contained_etas_ms = healer.held_contained_sub_etas_ms = ()
    nr = (
        lookup_auto_decay(transition_index, new_held)
        if (new_held > 0 and transition_index)
        else None
    )
    dur = compute_decay_duration_ms(nr, epoch_seconds=epoch_seconds) if nr is not None else 0
    healer.held_decay_eta_ms = (now_ms + dur) if dur > 0 else 0
    healer.speed_mult = compute_effective_speed_mult(
        world_objects, healer.clothing_slots, healer.mounted_object_id, healer.held_object_id
    )
    target.bleeding_until_ms = target.bleed_lethal_at_ms = 0
    target.last_attacker_entity_id = target.last_hazard_object_id = 0
    target.hazard_immune_until_ms = now_ms + 3_000
    tname = public_label(target)
    prefix = f"已使用抗蛇毒道具为 {tname} " if used_antivenom else f"已为 {tname} "
    return True, f"{prefix}{'解毒止血' if used_antivenom else '包扎止血'}"


def try_heal_tile_action_impl(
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
    if action not in ("use", "interact", "bandage", "heal") or healer.held_object_id <= 0:
        return False, False
    held_obj = world_objects.get(healer.held_object_id)
    if not is_healing_item(held_obj):
        return False, False

    def _needs_heal(p: PlayerEntity) -> bool:
        return p.bleed_lethal_at_ms > 0 or p.bleeding_until_ms > now_ms or p.fever_until_ms > now_ms

    target: PlayerEntity | None = (
        healer if healer.x == tx and healer.y == ty and _needs_heal(healer) else None
    )
    if target is None and max(abs(healer.x - tx), abs(healer.y - ty)) <= 2:
        target = next(
            (
                o
                for o in entities.all_entities()
                if o.entity_id != healer.entity_id
                and not o.disconnected_at_ms
                and (o.x, o.y) == (tx, ty)
                and _needs_heal(o)
            ),
            None,
        )
    if target is None:
        return False, False
    was_bleeding = target.bleeding_until_ms > now_ms or target.bleed_lethal_at_ms > 0
    had_fever, used_antivenom = target.fever_until_ms > now_ms, is_antivenom_item(held_obj)
    ok, msg = heal_bleeding_impl(
        healer,
        target,
        world_objects,
        now_ms,
        grid=grid,
        transition_index=transition_index,
        epoch_seconds=epoch_seconds,
    )
    enc = msgspec.msgpack.encode
    if healer.session_id > 0:
        pkt = enc(ChatEvent(0, "SYSTEM", msg, is_system=True))
        per_session.setdefault(healer.session_id, []).append(pkt)
    if ok and target.entity_id != healer.entity_id and target.session_id > 0:
        txt = format_healed_notice(
            healer, was_bleeding=was_bleeding, had_fever=had_fever, used_antivenom=used_antivenom
        )
        per_session.setdefault(target.session_id, []).append(
            enc(ChatEvent(0, "SYSTEM", txt, is_system=True))
        )
    return True, ok
