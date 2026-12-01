"""Pure functional movement speed calculation and anti-teleport rate limiting."""

from __future__ import annotations

import math

import msgspec

BASE_MOVE_SPEED_TPS: float = 4.0
MOVE_BURST_WINDOW_SEC: float = 2.0
MIN_MOVE_BUDGET_TILES: float = 8.0


class MoveValidationResult(msgspec.Struct, frozen=True):
    """Result of validating a single PlayerMove command against speed budget."""

    allowed: bool
    new_x: int
    new_y: int
    new_facing: int
    new_budget_tiles: float
    new_last_move_ms: int


def compute_effective_speed_mult(
    base_speed_mult: float,
    social_speed_bonus: float = 0.0,
) -> float:
    """Combine clothing/mount speed_mult with social bro speed_bonus (+8%)."""
    return max(0.1, base_speed_mult) * (1.0 + max(0.0, social_speed_bonus))


def compute_effective_speed_tps(
    base_speed_mult: float,
    social_speed_bonus: float = 0.0,
) -> float:
    """Return effective movement speed in tiles/sec."""
    return BASE_MOVE_SPEED_TPS * compute_effective_speed_mult(base_speed_mult, social_speed_bonus)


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
) -> MoveValidationResult:
    """Validate PlayerMove using a token-bucket distance budget scaled by effective speed."""
    effective_tps = compute_effective_speed_tps(speed_mult, social_speed_bonus)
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
