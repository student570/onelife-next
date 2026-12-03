"""20Hz tile-by-tile animal motion controller, path planning & cyclic natural decay detection."""

from __future__ import annotations

import math
import random
from collections.abc import Mapping
from dataclasses import dataclass

from onelife_schema import ServerObjectDef, ServerWorldBundle, TileDelta, TransitionRule

from onelife_server.core.movement import BASE_MOVE_SPEED_TPS, is_tile_blocked
from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import (
    TransitionIndex,
    lookup_auto_decay,
    resolve_prob_set,
)
from onelife_server.world.advanced_ops import ANIMAL_SENSE_RADIUS, GridTileView
from onelife_server.world.chunk_grid import (
    CHUNK_SIZE,
    ChunkCoord,
    ChunkGrid,
    TileState,
    world_to_chunk,
)
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.timing_wheel import (
    DecayTimingWheel,
    compute_decay_duration_ms,
    encode_sub_slot_index,
)

RABBIT_HOLE_OBJECT_ID: int = 161
MAX_ANIMAL_PATH_STEPS: int = 16
MAX_CHASE_PATH_STEPS: int = 3
MIN_ANIMAL_STEP_MS: int = 50
_FLOOR_DECAY_SLOT_INDEX: int = -2


def lookup_moving_object_transition(
    transition_index: TransitionIndex,
    moving_oid: int,
    dest_obj: int,
    dest_floor: int,
) -> TransitionRule | None:
    """Lookup leave/collision transition for a moving object stepping onto `(dest_obj, dest_floor)`.

    Priority:
    1. `(moving_oid, dest_obj)` when `dest_obj > 0`
    2. `(moving_oid, dest_floor)` when `dest_obj == 0 and dest_floor > 0`
    3. `(moving_oid, -1)` when `dest_obj == 0`
    """
    if moving_oid <= 0:
        return None
    by_key = transition_index.by_key
    if dest_obj > 0:
        return by_key.get((moving_oid, dest_obj, False, False)) or by_key.get(
            (moving_oid, dest_obj, False, True)
        )
    if dest_floor > 0:
        floor_rule = by_key.get((moving_oid, dest_floor, False, False)) or by_key.get(
            (moving_oid, dest_floor, False, True)
        )
        if floor_rule is not None:
            return floor_rule
    return by_key.get((moving_oid, -1, False, False))


def _has_collision_transition(
    transition_index: TransitionIndex | None,
    moving_oid: int,
    source_oid: int,
    dest_obj: int,
) -> bool:
    if transition_index is None or dest_obj <= 0:
        return False
    by_key = transition_index.by_key
    for oid in (source_oid, moving_oid):
        if oid > 0 and (
            (oid, dest_obj, False, False) in by_key or (oid, dest_obj, False, True) in by_key
        ):
            return True
    return False


def is_cyclic_natural_decay(
    object_id: int,
    rule: TransitionRule,
    transition_index: TransitionIndex | None = None,
) -> bool:
    """Return True if `(object_id, rule)` is a cyclic natural animal or rabbit-hole timer."""
    if rule.move != 0 or object_id == RABBIT_HOLE_OBJECT_ID:
        return True
    if transition_index is not None and rule.new_target > 0:
        if rule.new_target == RABBIT_HOLE_OBJECT_ID:
            return True
        next_rule = lookup_auto_decay(transition_index, rule.new_target)
        if next_rule is not None and (next_rule.move != 0 or next_rule.new_target == object_id):
            return True
    return False


def compute_animal_step_duration_ms(obj: ServerObjectDef | None) -> int:
    """Compute per-tile step duration in ms from `obj.speed_mult`."""
    speed_mult = (
        obj.speed_mult
        if (obj is not None and math.isfinite(obj.speed_mult) and obj.speed_mult > 0.0)
        else 1.0
    )
    tps = BASE_MOVE_SPEED_TPS * max(0.25, min(4.0, speed_mult))
    return max(MIN_ANIMAL_STEP_MS, round(1000.0 / tps))


def _compute_fallback_decay_eta(
    oid: int,
    time_stretch: float,
    now_ms: int,
    transition_index: TransitionIndex,
    epoch_seconds: int,
) -> int:
    """Compute a valid post-motion decay ETA so mid-motion eviction never freezes an animal."""
    next_rule = lookup_auto_decay(transition_index, oid)
    if next_rule is None:
        return 0
    dur_ms = compute_decay_duration_ms(
        next_rule, epoch_seconds=epoch_seconds, time_stretch=time_stretch
    )
    return (now_ms + dur_ms) if dur_ms > 0 else 0


def _is_passable_doorway(
    nx: int,
    ny: int,
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
) -> bool:
    """Return True when `(nx, ny)` holds an open doorway (`wall_layer` and non-blocking)."""
    cc, _ = world_to_chunk(nx, ny)
    if not grid.has_chunk(cc):
        return False
    oid = grid.get_tile(nx, ny).object_id
    if oid <= 0:
        return False
    obj = world_objects.get(oid)
    return obj is not None and obj.wall_layer and not obj.blocks_walking


def _can_enter_tile(
    nx: int,
    ny: int,
    grid: ChunkGrid,
    tile_view: GridTileView,
    world_objects: Mapping[int, ServerObjectDef],
    visited: set[tuple[int, int]],
    *,
    moving_oid: int = 0,
    source_oid: int = 0,
    transition_index: TransitionIndex | None = None,
) -> bool:
    if (nx, ny) in visited:
        return False
    cc, _ = world_to_chunk(nx, ny)
    if not grid.has_chunk(cc):
        return False
    dest_oid = grid.get_tile(nx, ny).object_id
    if dest_oid != 0:
        return _has_collision_transition(transition_index, moving_oid, source_oid, dest_oid)
    return not is_tile_blocked(nx, ny, tile_view, world_objects)


def _resolve_animal_step_target(
    cx: int,
    cy: int,
    dx: int,
    dy: int,
    grid: ChunkGrid,
    tile_view: GridTileView,
    world_objects: Mapping[int, ServerObjectDef],
    visited: set[tuple[int, int]],
    *,
    moving_oid: int = 0,
    source_oid: int = 0,
    transition_index: TransitionIndex | None = None,
) -> tuple[int, int] | None:
    """Return next tile `(nx, ny)`, stepping directly through a 1-tile open doorway if clear."""
    nx, ny = cx + dx, cy + dy
    if _can_enter_tile(
        nx,
        ny,
        grid,
        tile_view,
        world_objects,
        visited,
        moving_oid=moving_oid,
        source_oid=source_oid,
        transition_index=transition_index,
    ):
        return (nx, ny)
    if _is_passable_doorway(nx, ny, grid, world_objects):
        bx, by = nx + dx, ny + dy
        if _can_enter_tile(
            bx,
            by,
            grid,
            tile_view,
            world_objects,
            visited,
            moving_oid=moving_oid,
            source_oid=source_oid,
            transition_index=transition_index,
        ):
            return (bx, by)
    return None


def plan_animal_path(
    *,
    x: int,
    y: int,
    rule: TransitionRule,
    players: list[PlayerEntity],
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    rng: random.Random,
    moving_oid: int = 0,
    source_oid: int = 0,
    transition_index: TransitionIndex | None = None,
) -> list[tuple[int, int]]:
    """Plan a tile-by-tile path up to `desired_move_dist` with simple obstacle avoidance.

    - Chase (`move=1`) / Flee (`move=2`): pursues or flees nearest online player within
      `ANIMAL_SENSE_RADIUS` using greedy + detour steps; when no player is nearby, does
      a short 1-2 tile wander.
    - Random (`move=3`) / Cardinal (`move=4..7`): steps up to `desired_move_dist`.
    """
    mode = rule.move
    if mode == 0:
        return []
    max_dist = max(1, min(MAX_ANIMAL_PATH_STEPS, rule.desired_move_dist))
    tile_view = GridTileView(grid)
    visited: set[tuple[int, int]] = {(x, y)}
    path: list[tuple[int, int]] = []
    cx, cy = x, y

    if mode in (1, 2):
        nearby = [
            p
            for p in players
            if p.disconnected_at_ms == 0 and max(abs(p.x - x), abs(p.y - y)) <= ANIMAL_SENSE_RADIUS
        ]
        if not nearby:
            # Low-frequency 1-2 tile wander when no players are in sight
            wander_dist = rng.randint(1, min(2, max_dist))
            dirs: list[tuple[int, int]] = [(1, 0), (-1, 0), (0, 1), (0, -1)]
            rng.shuffle(dirs)
            for dx, dy in dirs:
                for _ in range(wander_dist):
                    nx, ny = cx + dx, cy + dy
                    if not _can_enter_tile(
                        nx,
                        ny,
                        grid,
                        tile_view,
                        world_objects,
                        visited,
                        moving_oid=moving_oid,
                        source_oid=source_oid,
                        transition_index=transition_index,
                    ):
                        break
                    visited.add((nx, ny))
                    path.append((nx, ny))
                    cx, cy = nx, ny
                    if grid.get_tile(nx, ny).object_id != 0:
                        break
                if path:
                    break
            return path

        target = min(nearby, key=lambda p: abs(p.x - x) + abs(p.y - y))
        step_budget = min(max_dist, MAX_CHASE_PATH_STEPS) if mode == 1 else max_dist
        for _ in range(step_budget):
            dx_raw = target.x - cx
            dy_raw = target.y - cy
            if mode == 1 and abs(dx_raw) + abs(dy_raw) <= 1:
                break
            sx = 1 if dx_raw > 0 else (-1 if dx_raw < 0 else 0)
            sy = 1 if dy_raw > 0 else (-1 if dy_raw < 0 else 0)
            if mode == 2:
                sx, sy = -sx, -sy
            candidates: list[tuple[int, int]] = []
            if abs(dx_raw) >= abs(dy_raw):
                if sx != 0:
                    candidates.append((sx, 0))
                if sy != 0:
                    candidates.append((0, sy))
                # Simple detour perpendicular to primary axis
                for perp in ((0, 1), (0, -1)):
                    if perp not in candidates:
                        candidates.append(perp)
            else:
                if sy != 0:
                    candidates.append((0, sy))
                if sx != 0:
                    candidates.append((sx, 0))
                for perp in ((1, 0), (-1, 0)):
                    if perp not in candidates:
                        candidates.append(perp)
            chosen: tuple[int, int] | None = None
            for ddx, ddy in candidates:
                step_dest = _resolve_animal_step_target(
                    cx,
                    cy,
                    ddx,
                    ddy,
                    grid,
                    tile_view,
                    world_objects,
                    visited,
                    moving_oid=moving_oid,
                    source_oid=source_oid,
                    transition_index=transition_index,
                )
                if step_dest is not None:
                    chosen = step_dest
                    break
            if chosen is None:
                break
            visited.add(chosen)
            path.append(chosen)
            cx, cy = chosen
            if grid.get_tile(chosen[0], chosen[1]).object_id != 0:
                break
        return path

    if mode == 3:
        dirs = [(1, 0), (-1, 0), (0, 1), (0, -1)]
        rng.shuffle(dirs)
        steps = rng.randint(1, max_dist)
        for dx, dy in dirs:
            for _ in range(steps):
                nx, ny = cx + dx, cy + dy
                if not _can_enter_tile(
                    nx,
                    ny,
                    grid,
                    tile_view,
                    world_objects,
                    visited,
                    moving_oid=moving_oid,
                    source_oid=source_oid,
                    transition_index=transition_index,
                ):
                    break
                visited.add((nx, ny))
                path.append((nx, ny))
                cx, cy = nx, ny
                if grid.get_tile(nx, ny).object_id != 0:
                    break
            if path:
                break
        return path

    cardinal_map: dict[int, tuple[int, int]] = {
        4: (0, 1),
        5: (0, -1),
        6: (1, 0),
        7: (-1, 0),
    }
    cdir = cardinal_map.get(mode)
    if cdir is None:
        return []
    dx, dy = cdir
    for _ in range(max_dist):
        nx, ny = cx + dx, cy + dy
        if not _can_enter_tile(
            nx,
            ny,
            grid,
            tile_view,
            world_objects,
            visited,
            moving_oid=moving_oid,
            source_oid=source_oid,
            transition_index=transition_index,
        ):
            break
        visited.add((nx, ny))
        path.append((nx, ny))
        cx, cy = nx, ny
        if grid.get_tile(nx, ny).object_id != 0:
            break
    return path


@dataclass
class AnimalMotionTask:
    """In-flight tile-by-tile animal movement task executed at 20Hz."""

    x: int
    y: int
    object_id: int
    path: list[tuple[int, int]]
    step_duration_ms: int
    next_step_at_ms: int
    time_stretch: float = 1.0
    ephemeral: bool = True
    facing: int = 1
    source_object_id: int = 0


class AnimalMotionManager:
    """Manages active 20Hz step-by-step animal movements and cancels on hunt/eviction."""

    def __init__(self) -> None:
        self._tasks: dict[tuple[int, int], AnimalMotionTask] = {}

    def active_count(self) -> int:
        return len(self._tasks)

    def has_task_at(self, x: int, y: int) -> bool:
        return (x, y) in self._tasks

    def has_tasks_in_chunk(self, coord: ChunkCoord) -> bool:
        cx, cy = coord
        return any((pos[0] // CHUNK_SIZE, pos[1] // CHUNK_SIZE) == (cx, cy) for pos in self._tasks)

    def cancel_at(self, x: int, y: int) -> None:
        self._tasks.pop((x, y), None)

    def cancel_chunk(self, coord: ChunkCoord) -> None:
        cx, cy = coord
        for pos in list(self._tasks.keys()):
            if (pos[0] // CHUNK_SIZE, pos[1] // CHUNK_SIZE) == (cx, cy):
                self._tasks.pop(pos, None)

    def _schedule_post_motion_decay(
        self,
        *,
        x: int,
        y: int,
        oid: int,
        time_stretch: float,
        now_ms: int,
        grid: ChunkGrid,
        timing_wheel: DecayTimingWheel,
        transition_index: TransitionIndex,
        epoch_seconds: int,
    ) -> None:
        cur = grid.get_tile(x, y)
        if cur.object_id != oid:
            return
        next_rule = lookup_auto_decay(transition_index, oid)
        if next_rule is None:
            return
        dur_ms = compute_decay_duration_ms(
            next_rule, epoch_seconds=epoch_seconds, time_stretch=time_stretch
        )
        if dur_ms <= 0:
            return
        next_eta = now_ms + dur_ms
        ephemeral = is_cyclic_natural_decay(oid, next_rule, transition_index)
        grid.set_tile(
            x,
            y,
            TileState(
                object_id=cur.object_id,
                contained_ids=cur.contained_ids,
                metadata_id=cur.metadata_id,
                decay_eta_ms=next_eta,
                decay_time_stretch=time_stretch,
                contained_decay_etas_ms=cur.contained_decay_etas_ms,
                floor_id=cur.floor_id,
                contained_sub_ids=cur.contained_sub_ids,
                contained_sub_etas_ms=cur.contained_sub_etas_ms,
                floor_decay_eta_ms=cur.floor_decay_eta_ms,
            ),
            mark_dirty=not ephemeral,
        )
        timing_wheel.schedule_tile(
            x,
            y,
            oid,
            next_eta,
            slot_index=-1,
            time_stretch=time_stretch,
            ephemeral=ephemeral,
        )

    def _execute_one_step(
        self,
        task: AnimalMotionTask,
        *,
        now_ms: int,
        grid: ChunkGrid,
        timing_wheel: DecayTimingWheel,
        transition_index: TransitionIndex,
        world_bundle: ServerWorldBundle,
        epoch_seconds: int,
        changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
        decay_events: list[AuditEventDelta],
    ) -> bool:
        """Advance `task` by one tile. Returns True if task should remain active."""
        cur = grid.get_tile(task.x, task.y)
        if cur.object_id != task.object_id:
            # Animal was hunted, picked up, or altered mid-path -> cancel immediately
            return False
        if not task.path:
            self._schedule_post_motion_decay(
                x=task.x,
                y=task.y,
                oid=task.object_id,
                time_stretch=task.time_stretch,
                now_ms=now_ms,
                grid=grid,
                timing_wheel=timing_wheel,
                transition_index=transition_index,
                epoch_seconds=epoch_seconds,
            )
            return False

        nx, ny = task.path.pop(0)
        dest_cc, _ = world_to_chunk(nx, ny)
        tile_view = GridTileView(grid)
        mid_door_closed = False
        if abs(nx - task.x) + abs(ny - task.y) == 2 and (nx == task.x or ny == task.y):
            mid_x = (task.x + nx) // 2
            mid_y = (task.y + ny) // 2
            mid_door_closed = not _is_passable_doorway(mid_x, mid_y, grid, world_bundle.objects)
        dest_existing = grid.get_tile(nx, ny) if grid.has_chunk(dest_cc) else TileState(object_id=0)
        move_rule: TransitionRule | None = None
        if grid.has_chunk(dest_cc):
            if task.source_object_id > 0 and task.source_object_id != task.object_id:
                move_rule = lookup_moving_object_transition(
                    transition_index,
                    task.source_object_id,
                    dest_existing.object_id,
                    dest_existing.floor_id,
                )
            if move_rule is None:
                move_rule = lookup_moving_object_transition(
                    transition_index,
                    task.object_id,
                    dest_existing.object_id,
                    dest_existing.floor_id,
                )
        has_collision_rule = dest_existing.object_id != 0 and move_rule is not None
        if (
            mid_door_closed
            or not grid.has_chunk(dest_cc)
            or (dest_existing.object_id != 0 and not has_collision_rule)
            or (not has_collision_rule and is_tile_blocked(nx, ny, tile_view, world_bundle.objects))
        ):
            self._schedule_post_motion_decay(
                x=task.x,
                y=task.y,
                oid=task.object_id,
                time_stretch=task.time_stretch,
                now_ms=now_ms,
                grid=grid,
                timing_wheel=timing_wheel,
                transition_index=transition_index,
                epoch_seconds=epoch_seconds,
            )
            return False

        orig_x, orig_y = task.x, task.y
        orig_cc, _ = world_to_chunk(orig_x, orig_y)
        cross_chunk = orig_cc != dest_cc
        facing = 1 if nx > orig_x else (-1 if nx < orig_x else task.facing)
        task.facing = facing
        task.source_object_id = 0

        orig_new_oid = 0
        orig_new_eta = 0
        orig_new_floor = cur.floor_id
        orig_new_floor_eta = cur.floor_decay_eta_ms
        dest_new_oid = task.object_id
        dest_new_floor = dest_existing.floor_id
        dest_new_floor_eta = dest_existing.floor_decay_eta_ms

        if move_rule is not None:
            step_rng = random.Random(now_ms ^ (orig_x * 73856093) ^ (orig_y * 19349663))  # noqa: S311
            new_actor = move_rule.new_actor
            if move_rule.actor_change_chance < 1.0 and (
                move_rule.actor_change_chance <= 0.0
                or step_rng.random() >= move_rule.actor_change_chance
            ):
                new_actor = (
                    move_rule.new_actor_no_change if move_rule.new_actor_no_change >= 0 else 0
                )
            new_actor = resolve_prob_set(new_actor, world_bundle.categories, step_rng)
            new_target = move_rule.new_target
            if move_rule.target_change_chance < 1.0 and (
                move_rule.target_change_chance <= 0.0
                or step_rng.random() >= move_rule.target_change_chance
            ):
                new_target = (
                    move_rule.new_target_no_change
                    if move_rule.new_target_no_change >= 0
                    else task.object_id
                )
            new_target = resolve_prob_set(new_target, world_bundle.categories, step_rng)

            if new_actor > 0:
                na_obj = world_bundle.objects.get(new_actor)
                if na_obj is not None and na_obj.floor:
                    orig_new_oid = 0
                    orig_new_floor = new_actor
                    orig_new_floor_eta = _compute_fallback_decay_eta(
                        new_actor, 1.0, now_ms, transition_index, epoch_seconds
                    )
                else:
                    orig_new_oid = new_actor
                    orig_new_eta = _compute_fallback_decay_eta(
                        new_actor, 1.0, now_ms, transition_index, epoch_seconds
                    )
            if new_target > 0:
                nt_obj = world_bundle.objects.get(new_target)
                if nt_obj is not None and nt_obj.floor:
                    dest_new_oid = 0
                    dest_new_floor = new_target
                    dest_new_floor_eta = _compute_fallback_decay_eta(
                        new_target, 1.0, now_ms, transition_index, epoch_seconds
                    )
                else:
                    dest_new_oid = new_target
            else:
                dest_new_oid = 0

        # Always mark both origin and destination chunks dirty when crossing chunk boundaries
        # or when a leave/collision transition mutates terrain/objects.
        mark_dirty = (not task.ephemeral) or cross_chunk or (move_rule is not None)
        fallback_eta = (
            _compute_fallback_decay_eta(
                dest_new_oid, task.time_stretch, now_ms, transition_index, epoch_seconds
            )
            if dest_new_oid > 0
            else 0
        )

        # Update origin tile (either cleared or left behind by leave/collision transition)
        grid.set_tile(
            orig_x,
            orig_y,
            TileState(
                object_id=orig_new_oid,
                decay_eta_ms=orig_new_eta,
                floor_id=orig_new_floor,
                floor_decay_eta_ms=orig_new_floor_eta,
            ),
            mark_dirty=mark_dirty,
        )
        timing_wheel.cancel_all_slots(orig_x, orig_y)
        if orig_new_oid > 0 and orig_new_eta > 0:
            orig_rule = lookup_auto_decay(transition_index, orig_new_oid)
            orig_eph = (
                is_cyclic_natural_decay(orig_new_oid, orig_rule, transition_index)
                if orig_rule is not None
                else False
            )
            timing_wheel.schedule_tile(
                orig_x,
                orig_y,
                orig_new_oid,
                orig_new_eta,
                slot_index=-1,
                time_stretch=1.0,
                ephemeral=orig_eph,
            )
        else:
            timing_wheel.cancel_tile(orig_x, orig_y, slot_index=-1)
        if orig_new_floor != cur.floor_id:
            if orig_new_floor > 0 and orig_new_floor_eta > 0:
                timing_wheel.schedule_tile(
                    orig_x,
                    orig_y,
                    orig_new_floor,
                    orig_new_floor_eta,
                    slot_index=_FLOOR_DECAY_SLOT_INDEX,
                )
            else:
                timing_wheel.cancel_tile(orig_x, orig_y, slot_index=_FLOOR_DECAY_SLOT_INDEX)
        changed_tiles_by_chunk.setdefault(orig_cc, []).append(
            TileDelta(x=orig_x, y=orig_y, object_id=orig_new_oid, floor_id=orig_new_floor)
        )

        # Place moving object (or transformed result) on destination tile
        dest_contained_ids = cur.contained_ids if dest_new_oid == task.object_id else ()
        dest_contained_etas = cur.contained_decay_etas_ms if dest_new_oid == task.object_id else ()
        dest_sub_ids = cur.contained_sub_ids if dest_new_oid == task.object_id else ()
        dest_sub_etas = cur.contained_sub_etas_ms if dest_new_oid == task.object_id else ()
        dest_meta = cur.metadata_id if cur.metadata_id > 0 else dest_existing.metadata_id
        if dest_new_oid == 0:
            dest_meta = 0
        grid.set_tile(
            nx,
            ny,
            TileState(
                object_id=dest_new_oid,
                contained_ids=dest_contained_ids,
                metadata_id=dest_meta,
                decay_eta_ms=fallback_eta,
                decay_time_stretch=task.time_stretch if dest_new_oid > 0 else 1.0,
                contained_decay_etas_ms=dest_contained_etas,
                floor_id=dest_new_floor,
                contained_sub_ids=dest_sub_ids,
                contained_sub_etas_ms=dest_sub_etas,
                floor_decay_eta_ms=dest_new_floor_eta,
            ),
            mark_dirty=mark_dirty,
        )
        if cross_chunk:
            grid.touch_chunk(dest_cc, now_ms)
        timing_wheel.cancel_all_slots(nx, ny)
        if dest_new_oid == 0:
            timing_wheel.cancel_tile(nx, ny, slot_index=-1)
        if dest_new_floor != dest_existing.floor_id:
            if dest_new_floor > 0 and dest_new_floor_eta > 0:
                timing_wheel.schedule_tile(
                    nx,
                    ny,
                    dest_new_floor,
                    dest_new_floor_eta,
                    slot_index=_FLOOR_DECAY_SLOT_INDEX,
                )
            else:
                timing_wheel.cancel_tile(nx, ny, slot_index=_FLOOR_DECAY_SLOT_INDEX)
        for idx, (c_oid, c_eta) in enumerate(
            zip(dest_contained_ids, dest_contained_etas, strict=False)
        ):
            if c_oid > 0 and c_eta > 0:
                timing_wheel.schedule_tile(nx, ny, c_oid, c_eta, slot_index=idx)
        for p_idx, (s_ids, s_etas) in enumerate(zip(dest_sub_ids, dest_sub_etas, strict=False)):
            for s_idx, (s_oid, s_eta) in enumerate(zip(s_ids, s_etas, strict=False)):
                if s_oid > 0 and s_eta > 0:
                    timing_wheel.schedule_tile(
                        nx, ny, s_oid, s_eta, slot_index=encode_sub_slot_index(p_idx, s_idx)
                    )

        changed_tiles_by_chunk.setdefault(dest_cc, []).append(
            TileDelta(
                x=nx,
                y=ny,
                object_id=dest_new_oid,
                contained_ids=dest_contained_ids,
                metadata_id=dest_meta,
                floor_id=dest_new_floor,
                from_x=orig_x,
                from_y=orig_y,
                move_duration_ms=task.step_duration_ms,
                facing=facing,
                contained_sub_ids=dest_sub_ids,
            )
        )
        decay_events.append(AuditEventDelta("animal_step", now_ms, 0, nx, ny, dest_new_oid))

        transformed = dest_new_oid != task.object_id
        task.object_id = dest_new_oid
        task.x, task.y = nx, ny
        task.next_step_at_ms = now_ms + task.step_duration_ms
        if transformed:
            task.path.clear()

        if dest_new_oid <= 0:
            return False

        if not task.path:
            self._schedule_post_motion_decay(
                x=nx,
                y=ny,
                oid=dest_new_oid,
                time_stretch=task.time_stretch,
                now_ms=now_ms,
                grid=grid,
                timing_wheel=timing_wheel,
                transition_index=transition_index,
                epoch_seconds=epoch_seconds,
            )
            return False
        return True

    def start_motion(
        self,
        *,
        x: int,
        y: int,
        object_id: int,
        path: list[tuple[int, int]],
        now_ms: int,
        time_stretch: float,
        ephemeral: bool,
        grid: ChunkGrid,
        timing_wheel: DecayTimingWheel,
        transition_index: TransitionIndex,
        world_bundle: ServerWorldBundle,
        epoch_seconds: int,
        changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
        decay_events: list[AuditEventDelta],
        source_object_id: int = 0,
    ) -> None:
        """Start a new multi-step animal motion task and execute its first step immediately."""
        self._tasks.pop((x, y), None)
        step_ms = compute_animal_step_duration_ms(world_bundle.objects.get(object_id))
        task = AnimalMotionTask(
            x=x,
            y=y,
            object_id=object_id,
            path=list(path),
            step_duration_ms=step_ms,
            next_step_at_ms=now_ms,
            time_stretch=time_stretch,
            ephemeral=ephemeral,
            source_object_id=source_object_id,
        )
        keep = self._execute_one_step(
            task,
            now_ms=now_ms,
            grid=grid,
            timing_wheel=timing_wheel,
            transition_index=transition_index,
            world_bundle=world_bundle,
            epoch_seconds=epoch_seconds,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            decay_events=decay_events,
        )
        if keep:
            self._tasks[(task.x, task.y)] = task

    def step_all(
        self,
        *,
        now_ms: int,
        grid: ChunkGrid,
        timing_wheel: DecayTimingWheel,
        transition_index: TransitionIndex,
        world_bundle: ServerWorldBundle,
        epoch_seconds: int,
        changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
        decay_events: list[AuditEventDelta],
    ) -> None:
        """Advance all due animal motion tasks by at most one tile per 20Hz tick."""
        if not self._tasks:
            return
        due_keys = [pos for pos, t in self._tasks.items() if now_ms >= t.next_step_at_ms]
        for pos in due_keys:
            task = self._tasks.pop(pos, None)
            if task is None:
                continue
            keep = self._execute_one_step(
                task,
                now_ms=now_ms,
                grid=grid,
                timing_wheel=timing_wheel,
                transition_index=transition_index,
                world_bundle=world_bundle,
                epoch_seconds=epoch_seconds,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
                decay_events=decay_events,
            )
            if keep:
                self._tasks[(task.x, task.y)] = task
