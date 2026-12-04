"""PlayerMove evaluation handler for step_kernel."""

from __future__ import annotations

from collections.abc import Callable, Mapping

import msgspec
from onelife_schema import PlayerMove, ServerObjectDef

from onelife_server.core.movement import (
    is_path_blocked,
    is_path_blocked_by_gate,
    iter_line_steps,
    validate_player_move,
)
from onelife_server.core.step_helpers import tile_floor_speed_mult
from onelife_server.core.step_types import (
    MoveDelta,
    PlayerSnapshot,
    PropertyAccessGuard,
    StepContext,
)


def _is_flying_mount(p: PlayerSnapshot, world_objects: Mapping[int, ServerObjectDef]) -> bool:
    if p.mounted_object_id <= 0:
        return False
    mounted_obj = world_objects.get(p.mounted_object_id)
    if mounted_obj is None:
        return False
    if mounted_obj.can_fly:
        return True
    return "+fly" in mounted_obj.raw_description.replace("#", " ").split()


def handle_player_move(
    ctx: StepContext,
    cmd_seq: int,
    p: PlayerSnapshot,
    msg: PlayerMove,
) -> None:
    """Validate and apply a single PlayerMove command onto `ctx`."""
    if p.carried_by_entity_id > 0 or p.age < 3.0 or p.speed_mult <= 0.0:
        ctx.record_rejected_move(p.entity_id)
        return

    is_flying = _is_flying_mount(p, ctx.world_objects)
    if not is_flying:
        gate_fn: Callable[[int, int], bool | None] | None = None
        if ctx.property_guard is not None:

            def _check_gate(
                gx: int,
                gy: int,
                _pg: PropertyAccessGuard = ctx.property_guard,
                _peid: int = p.entity_id,
            ) -> bool | None:
                return _pg.can_pass_gate(_peid, gx, gy, ctx.local_tiles)

            gate_fn = _check_gate

        if is_path_blocked(
            p.x,
            p.y,
            msg.target_x,
            msg.target_y,
            ctx.local_tiles,
            ctx.world_objects,
            gate_passable_fn=gate_fn,
        ):
            if gate_fn is not None and is_path_blocked_by_gate(
                p.x, p.y, msg.target_x, msg.target_y, gate_fn
            ):
                ctx.system_hints.append((p.entity_id, "该领地大门已锁定，你没有通行权限"))
            ctx.record_rejected_move(p.entity_id)
            return

    if is_flying:
        floor_mult = 1.0
    else:
        steps = iter_line_steps(p.x, p.y, msg.target_x, msg.target_y)
        if steps:
            path = ((p.x, p.y), *steps)
            mults = [
                tile_floor_speed_mult(ctx.local_tiles.get(pos), ctx.world_objects) for pos in path
            ]
            inv_sum = sum(0.5 / mults[i] + 0.5 / mults[i + 1] for i in range(len(steps)))
            floor_mult = float(len(steps)) / inv_sum if inv_sum > 0.0 else 1.0
        else:
            floor_mult = tile_floor_speed_mult(ctx.local_tiles.get((p.x, p.y)), ctx.world_objects)
    mv_res = validate_player_move(
        cur_x=p.x,
        cur_y=p.y,
        cur_facing=p.facing,
        target_x=msg.target_x,
        target_y=msg.target_y,
        now_ms=ctx.now_ms,
        speed_mult=p.speed_mult * floor_mult,
        social_speed_bonus=p.social_speed_bonus,
        last_move_ms=p.last_move_ms,
        move_budget_tiles=p.move_budget_tiles,
        age=p.age,
    )
    if mv_res.allowed:
        ctx.local_players[p.entity_id] = msgspec.structs.replace(
            p,
            x=mv_res.new_x,
            y=mv_res.new_y,
            facing=mv_res.new_facing,
            move_budget_tiles=mv_res.new_budget_tiles,
            last_move_ms=mv_res.new_last_move_ms,
        )
        ctx.moves.append(
            MoveDelta(
                p.entity_id,
                mv_res.new_x,
                mv_res.new_y,
                mv_res.new_facing,
                mv_res.new_budget_tiles,
                mv_res.new_last_move_ms,
                cmd_seq=cmd_seq,
            )
        )
        if p.held_player_id > 0 and (baby := ctx.local_players.get(p.held_player_id)):
            ctx.local_players[baby.entity_id] = msgspec.structs.replace(
                baby,
                x=mv_res.new_x,
                y=mv_res.new_y,
                facing=mv_res.new_facing,
            )
            ctx.moves.append(
                MoveDelta(
                    baby.entity_id,
                    mv_res.new_x,
                    mv_res.new_y,
                    mv_res.new_facing,
                    baby.move_budget_tiles,
                    baby.last_move_ms,
                    cmd_seq=cmd_seq,
                )
            )
    else:
        ctx.record_rejected_move(p.entity_id)
