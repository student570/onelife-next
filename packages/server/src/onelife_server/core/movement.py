"""Pure functional movement speed calculation, path blocking & anti-teleport rate limiting."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Protocol

import msgspec
from onelife_schema import ServerObjectDef

BASE_MOVE_SPEED_TPS: float = 4.0
MOVE_BURST_WINDOW_SEC: float = 2.0
MIN_MOVE_BUDGET_TILES: float = 8.0
MAX_WIDE_BLOCK_RADIUS: int = 3


class _TileLike(Protocol):
    @property
    def object_id(self) -> int: ...


class MoveValidationResult(msgspec.Struct, frozen=True):
    """Result of validating a single PlayerMove command against speed budget."""

    allowed: bool
    new_x: int
    new_y: int
    new_facing: int
    new_budget_tiles: float
    new_last_move_ms: int


def compute_age_speed_mult(age: float) -> float:
    """Return OHOL age-based movement speed multiplier (slow toddler, peak adult, slower elder)."""
    if age < 3.0:
        return 0.6 + 0.1 * max(0.0, age)
    if age < 14.0:
        return 0.9 + 0.1 * ((age - 3.0) / 11.0)
    if age <= 45.0:
        return 1.0
    if age < 60.0:
        return max(0.75, 1.0 - 0.25 * ((age - 45.0) / 15.0))
    return 0.75


def compute_effective_speed_mult(
    base_speed_mult: float,
    social_speed_bonus: float = 0.0,
    *,
    age: float | None = None,
) -> float:
    """Combine clothing/mount speed_mult, optional age curve, and social bro speed_bonus (+8%)."""
    age_mult = compute_age_speed_mult(age) if age is not None else 1.0
    return max(0.1, base_speed_mult) * age_mult * (1.0 + max(0.0, social_speed_bonus))


def compute_effective_speed_tps(
    base_speed_mult: float,
    social_speed_bonus: float = 0.0,
    *,
    age: float | None = None,
) -> float:
    """Return effective movement speed in tiles/sec."""
    return BASE_MOVE_SPEED_TPS * compute_effective_speed_mult(
        base_speed_mult, social_speed_bonus, age=age
    )


def iter_line_steps(x0: int, y0: int, x1: int, y1: int) -> list[tuple[int, int]]:
    """Return grid cells along Bresenham line from `(x0, y0)` to `(x1, y1)` (excl. start)."""
    if x0 == x1 and y0 == y1:
        return []
    steps: list[tuple[int, int]] = []
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x1 > x0 else -1
    sy = 1 if y1 > y0 else -1
    err = dx - dy
    cx, cy = x0, y0
    while cx != x1 or cy != y1:
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            cx += sx
        if e2 < dx:
            err += dx
            cy += sy
        steps.append((cx, cy))
        if len(steps) > 64:
            break
    return steps


def is_tile_blocked(
    x: int,
    y: int,
    tiles: Mapping[tuple[int, int], _TileLike],
    world_objects: Mapping[int, ServerObjectDef],
) -> bool:
    """Check if `(x, y)` is blocked directly or by neighbor `left/right_blocking_radius`."""
    cur = tiles.get((x, y))
    if (
        cur is not None
        and cur.object_id > 0
        and (obj := world_objects.get(cur.object_id)) is not None
        and obj.blocks_walking
    ):
        return True
    for r in range(1, MAX_WIDE_BLOCK_RADIUS + 1):
        left_tile = tiles.get((x - r, y))
        if (
            left_tile is not None
            and left_tile.object_id > 0
            and (l_obj := world_objects.get(left_tile.object_id)) is not None
            and l_obj.blocks_walking
            and l_obj.right_blocking_radius >= r
        ):
            return True
        right_tile = tiles.get((x + r, y))
        if (
            right_tile is not None
            and right_tile.object_id > 0
            and (r_obj := world_objects.get(right_tile.object_id)) is not None
            and r_obj.blocks_walking
            and r_obj.left_blocking_radius >= r
        ):
            return True
    return False


def validate_player_move(
    *,
    cur_x: int,
    cur_y: int,
    cur_facing: int,
    target_x: int,
    target_y: int,
    now_ms: int,
    speed_mult: float = 1.0,
    social_speed_bonus: float = 0.0,
    last_move_ms: int = 0,
    move_budget_tiles: float = MIN_MOVE_BUDGET_TILES,
    age: float | None = None,
) -> MoveValidationResult:
    """Validate PlayerMove using a token-bucket distance budget scaled by effective speed."""
    effective_tps = compute_effective_speed_tps(speed_mult, social_speed_bonus, age=age)
    max_budget = max(MIN_MOVE_BUDGET_TILES, effective_tps * MOVE_BURST_WINDOW_SEC)
    if last_move_ms <= 0:
        refilled = max_budget
    else:
        dt_sec = max(0.0, (now_ms - last_move_ms) / 1000.0)
        refilled = min(max_budget, move_budget_tiles + dt_sec * effective_tps)

    dist = math.hypot(target_x - cur_x, target_y - cur_y)
    dx = target_x - cur_x
    new_facing = 1 if dx > 0 else (-1 if dx < 0 else cur_facing)
    if dist <= refilled + 1e-6:
        return MoveValidationResult(
            allowed=True,
            new_x=target_x,
            new_y=target_y,
            new_facing=new_facing,
            new_budget_tiles=max(0.0, refilled - dist),
            new_last_move_ms=now_ms,
        )
    return MoveValidationResult(
        allowed=False,
        new_x=cur_x,
        new_y=cur_y,
        new_facing=cur_facing,
        new_budget_tiles=refilled,
        new_last_move_ms=last_move_ms,
    )
