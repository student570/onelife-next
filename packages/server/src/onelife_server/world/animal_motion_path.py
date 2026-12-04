"""Animal path planning, step duration, collision rules & cyclic natural decay detection."""

from __future__ import annotations

import math
import random
from collections.abc import Mapping

from onelife_schema import ServerObjectDef, TransitionRule

from onelife_server.core.movement import BASE_MOVE_SPEED_TPS, is_tile_blocked
from onelife_server.core.transition_engine import TransitionIndex, lookup_auto_decay
from onelife_server.world.advanced_ops import ANIMAL_SENSE_RADIUS, GridTileView
from onelife_server.world.animal_motion_cyclic import (
    RABBIT_FAMILY_HOLE_OUT_OBJECT_ID,
    RABBIT_HOLE_OBJECT_ID,
    is_cyclic_natural_decay,
)
from onelife_server.world.chunk_grid import ChunkGrid, world_to_chunk
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.timing_wheel import compute_decay_duration_ms

__all__ = [
    "FLOOR_DECAY_SLOT_INDEX",
    "MAX_ANIMAL_PATH_STEPS",
    "MAX_CHASE_PATH_STEPS",
    "MIN_ANIMAL_STEP_MS",
    "RABBIT_FAMILY_HOLE_OUT_OBJECT_ID",
    "RABBIT_HOLE_OBJECT_ID",
    "can_enter_tile",
    "compute_animal_step_duration_ms",
    "compute_fallback_decay_eta",
    "has_collision_transition",
    "is_cyclic_natural_decay",
    "is_passable_doorway",
    "lookup_moving_object_transition",
    "plan_animal_path",
    "resolve_animal_step_target",
]
MAX_ANIMAL_PATH_STEPS: int = 16
MAX_CHASE_PATH_STEPS: int = 3
MIN_ANIMAL_STEP_MS: int = 50
FLOOR_DECAY_SLOT_INDEX: int = -2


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


def has_collision_transition(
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


def compute_animal_step_duration_ms(obj: ServerObjectDef | None) -> int:
    """Compute per-tile step duration in ms from `obj.speed_mult`."""
    speed_mult = (
        obj.speed_mult
        if (obj is not None and math.isfinite(obj.speed_mult) and obj.speed_mult > 0.0)
        else 1.0
    )
    tps = BASE_MOVE_SPEED_TPS * max(0.25, min(4.0, speed_mult))
    return max(MIN_ANIMAL_STEP_MS, round(1000.0 / tps))


def compute_fallback_decay_eta(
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


def is_passable_doorway(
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
    if obj is None or not obj.wall_layer or obj.blocks_walking:
        return False
    if "+blocksMoving" in obj.raw_description or (math.isfinite(obj.r_value) and obj.r_value > 0.0):
        return False
    return True


def can_enter_tile(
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
        return has_collision_transition(transition_index, moving_oid, source_oid, dest_oid)
    return not is_tile_blocked(nx, ny, tile_view, world_objects)


def resolve_animal_step_target(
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
    if can_enter_tile(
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
    if is_passable_doorway(nx, ny, grid, world_objects):
        bx, by = nx + dx, ny + dy
        if can_enter_tile(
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
                    if not can_enter_tile(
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
                needs_separation = source_oid > 0 and (
                    source_oid != moving_oid
                    or (
                        transition_index is not None
                        and (source_oid, -1, False, False) in transition_index.by_key
                    )
                )
                if not path and needs_separation:
                    player_tiles = {(p.x, p.y) for p in nearby}
                    for ddx, ddy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = cx + ddx, cy + ddy
                        if (nx, ny) in player_tiles:
                            continue
                        if can_enter_tile(nx, ny, grid, tile_view, world_objects, visited):
                            path.append((nx, ny))
                            break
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
                step_dest = resolve_animal_step_target(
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
                if not can_enter_tile(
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
        if not can_enter_tile(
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
