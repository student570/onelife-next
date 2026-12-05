"""Extra `use` & ground-eat helpers: `+useOnContained`, `+hungryWork<N>`, container shrink guard."""

from __future__ import annotations

import re

import msgspec
from onelife_schema import ServerObjectDef, TileAction

from onelife_server.core.containers import (
    compute_effective_speed_mult,
    stretch_eta_on_put,
    stretch_eta_tuple,
    transform_container_contents_with_subs,
)
from onelife_server.core.step_helpers import (
    auto_decay_eta,
    is_single_or_last_use,
    normalize_sub_contents,
)
from onelife_server.core.step_types import (
    AuditEventDelta,
    FoodChangedDelta,
    HeldChangedDelta,
    OverflowDropEntry,
    PlayerSnapshot,
    StepContext,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.transition_engine import (
    TransitionIndex,
    evaluate_transition,
    lookup_auto_decay,
)

_HUNGRY_WORK_RE = re.compile(r"\+hungryWork(\d+)")


def has_use_on_contained(obj: ServerObjectDef | None) -> bool:
    """Return True if container supports `+useOnContained` direct interaction/eating."""
    if obj is None:
        return False
    if obj.use_on_contained:
        return True
    return "+useOnContained" in obj.raw_description.replace("#", " ").split()


def get_hungry_work_cost(obj: ServerObjectDef | None) -> int:
    """Return `+hungryWork<N>` food cost from structured field or raw_description fallback."""
    if obj is None:
        return 0
    if obj.hungry_work_cost > 0:
        return obj.hungry_work_cost
    match = _HUNGRY_WORK_RE.search(obj.raw_description)
    return int(match.group(1)) if match else 0


def check_hungry_work_cost(
    ctx: StepContext,
    p: PlayerSnapshot,
    new_actor_obj: ServerObjectDef | None,
    new_target_obj: ServerObjectDef | None,
) -> tuple[bool, int]:
    """Validate whether player has enough `food + yum_bonus` for a `+hungryWork<N>` transition."""
    cost = get_hungry_work_cost(new_actor_obj) + get_hungry_work_cost(new_target_obj)
    if cost <= 0:
        return True, 0
    total_food = p.food + p.yum_bonus
    if total_food < cost:
        ctx.system_hints.append(
            (
                p.entity_id,
                f"饱食度不足（需要 {cost} 点体力，当前仅有 {total_food} 点），无法完成该重体力工作",
            )
        )
        return False, cost
    return True, cost


def apply_hungry_work_cost(
    ctx: StepContext,
    entity_id: int,
    cost: int,
    coord: tuple[int, int],
    object_id: int,
) -> None:
    """Deduct `+hungryWork<N>` cost from `yum_bonus` first then `food`, emitting deltas."""
    if cost <= 0:
        return
    cur_p = ctx.local_players.get(entity_id)
    if cur_p is None:
        return
    yum_used = min(cur_p.yum_bonus, cost)
    new_yum = cur_p.yum_bonus - yum_used
    new_food = max(0, cur_p.food - (cost - yum_used))
    ctx.local_players[entity_id] = msgspec.structs.replace(
        cur_p,
        food=new_food,
        yum_bonus=new_yum,
    )
    ctx.food_changes.append(
        FoodChangedDelta(
            entity_id=entity_id,
            new_food=new_food,
            new_yum_bonus=new_yum,
            last_ate_id=0,
            new_eaten_food_ids=cur_p.eaten_food_ids,
            new_yum_chain=cur_p.yum_chain,
        )
    )
    ctx.audit_events.append(
        AuditEventDelta("hungry_work", ctx.now_ms, entity_id, coord[0], coord[1], object_id)
    )


def should_reject_container_shrink(
    *,
    use_tile: TileSnapshot,
    actor_obj: ServerObjectDef | None,
    src_actor_id: int,
    new_actor_id: int,
    new_actor_obj: ServerObjectDef | None,
    new_obj_id: int,
    new_target_obj: ServerObjectDef | None,
    used_floor_target: bool,
) -> bool:
    """Reject transforming a non-empty container into a smaller-slot object (except dismantle)."""
    if used_floor_target or not use_tile.contained_ids:
        return False
    if new_obj_id <= 0 or new_target_obj is None:
        return False
    num_contained = len(use_tile.contained_ids)
    if new_target_obj.num_slots > 0:
        return False
    if new_actor_obj is not None and new_actor_obj.num_slots >= num_contained:
        return False
    # Allow explicit reusable tool dismantling (e.g. Bow Saw +tool dismantling a Table)
    if (
        actor_obj is not None
        and new_actor_id == src_actor_id
        and "+tool" in actor_obj.raw_description.replace("#", " ").split()
    ):
        return False
    return True


def candidate_slot_indices(num_slots: int, preferred_slot: int) -> list[int]:
    if 0 <= preferred_slot < num_slots:
        return [preferred_slot, *(i for i in range(num_slots - 1, -1, -1) if i != preferred_slot)]
    return list(range(num_slots - 1, -1, -1))


def try_use_on_contained(
    ctx: StepContext,
    p: PlayerSnapshot,
    msg: TileAction,
    coord: tuple[int, int],
    tile: TileSnapshot,
    actor_obj: ServerObjectDef | None,
    target_obj: ServerObjectDef | None,
    cheb_dist: int,
) -> bool:
    """Handle `+useOnContained` fallback when top-level `use` on a table/container misses."""
    if (
        ctx.transition_index is None
        or ctx.world_bundle is None
        or target_obj is None
        or not has_use_on_contained(target_obj)
        or not tile.contained_ids
    ):
        return False

    actor_use_dist = actor_obj.use_distance if actor_obj is not None else 0
    target_use_dist = target_obj.use_distance
    side_access_dist = (
        1 + max(0, target_obj.left_blocking_radius, target_obj.right_blocking_radius)
        if (target_obj.side_access and p.y == msg.y)
        else 0
    )
    if cheb_dist > max(2, actor_use_dist, target_use_dist, side_access_dist):
        return False

    indices = candidate_slot_indices(len(tile.contained_ids), msg.slot_index)
    for idx in indices:
        slot_oid = tile.contained_ids[idx]
        slot_obj = ctx.world_objects.get(slot_oid)
        cand = evaluate_transition(
            ctx.transition_index,
            ctx.world_bundle,
            actor_id=p.held_object_id,
            target_id=slot_oid,
            rng=ctx.sim_rng,
            player_age=p.age,
            last_use_actor=is_single_or_last_use(actor_obj),
            last_use_target=is_single_or_last_use(slot_obj),
            var_serial_counters=ctx.var_serial_counters,
        )
        if not cand.matched:
            continue

        new_actor_obj = ctx.world_objects.get(cand.new_actor) if cand.new_actor > 0 else None
        new_slot_obj = ctx.world_objects.get(cand.new_target) if cand.new_target > 0 else None
        hw_ok, hw_cost = check_hungry_work_cost(ctx, p, new_actor_obj, new_slot_obj)
        if not hw_ok:
            return True

        ids_list = list(tile.contained_ids)
        etas_list = list(align_etas(tile.contained_ids, tile.contained_decay_etas_ms))
        sub_ids_list = align_subs(tile.contained_ids, tile.contained_sub_ids)
        sub_etas_list = align_subs(tile.contained_ids, tile.contained_sub_etas_ms)
        tile_overflow: list[OverflowDropEntry] = []

        if cand.new_target <= 0:
            if sub_ids_list[idx]:
                unstretched_subs = stretch_eta_tuple(
                    sub_etas_list[idx], ctx.now_ms, target_obj.slot_time_stretch, unstretch=True
                )
                for s_i, s_oid in enumerate(sub_ids_list[idx]):
                    s_eta = unstretched_subs[s_i] if s_i < len(unstretched_subs) else 0
                    tile_overflow.append((s_oid, s_eta, (), ()))
            ids_list.pop(idx)
            etas_list.pop(idx)
            sub_ids_list.pop(idx)
            sub_etas_list.pop(idx)
        else:
            ids_list[idx] = cand.new_target
            if cand.new_target != slot_oid:
                raw_eta = auto_decay_eta(
                    cand.new_target, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds
                )
                etas_list[idx] = stretch_eta_on_put(
                    raw_eta, ctx.now_ms, target_obj.slot_time_stretch
                )
                if sub_ids_list[idx]:
                    unstretched_subs = stretch_eta_tuple(
                        sub_etas_list[idx],
                        ctx.now_ms,
                        target_obj.slot_time_stretch,
                        unstretch=True,
                    )
                    kept_s_ids, kept_s_etas, _, _, s_ov = transform_container_contents_with_subs(
                        ctx.world_objects,
                        slot_oid,
                        cand.new_target,
                        sub_ids_list[idx],
                        unstretched_subs,
                        (),
                        (),
                        ctx.now_ms,
                    )
                    sub_ids_list[idx] = kept_s_ids
                    sub_etas_list[idx] = stretch_eta_tuple(
                        kept_s_etas, ctx.now_ms, target_obj.slot_time_stretch
                    )
                    tile_overflow.extend(s_ov)

        new_c_ids = tuple(ids_list)
        new_c_etas = tuple(etas_list)
        norm_sub_ids, norm_sub_etas = normalize_sub_contents(
            tuple(sub_ids_list), tuple(sub_etas_list)
        )
        ctx.local_tiles[coord] = TileSnapshot(
            object_id=tile.object_id,
            contained_ids=new_c_ids,
            contained_decay_etas_ms=new_c_etas,
            decay_eta_ms=tile.decay_eta_ms,
            metadata_id=tile.metadata_id,
            decay_time_stretch=tile.decay_time_stretch,
            floor_id=tile.floor_id,
            contained_sub_ids=norm_sub_ids,
            contained_sub_etas_ms=norm_sub_etas,
        )
        ctx.tile_changes.append(
            TileChangedDelta(
                coord[0],
                coord[1],
                tile.object_id,
                decay_eta_ms=tile.decay_eta_ms,
                decay_time_stretch=tile.decay_time_stretch,
                contained_ids=new_c_ids,
                contained_decay_etas_ms=new_c_etas,
                metadata_id=tile.metadata_id,
                overflow_drops=tuple(tile_overflow),
                floor_id=tile.floor_id,
                contained_sub_ids=norm_sub_ids,
                contained_sub_etas_ms=norm_sub_etas,
                actor_entity_id=p.entity_id,
            )
        )

        kept_h_ids, kept_h_etas, kept_h_sub_ids, kept_h_sub_etas, h_ov = (
            transform_container_contents_with_subs(
                ctx.world_objects,
                p.held_object_id,
                cand.new_actor,
                p.held_contained_ids,
                p.held_contained_etas_ms,
                p.held_contained_sub_ids,
                p.held_contained_sub_etas_ms,
                ctx.now_ms,
            )
        )
        norm_h_sub_ids, norm_h_sub_etas = normalize_sub_contents(kept_h_sub_ids, kept_h_sub_etas)
        held_changed = (
            cand.new_actor != p.held_object_id
            or kept_h_ids != p.held_contained_ids
            or norm_h_sub_ids != p.held_contained_sub_ids
            or bool(h_ov)
        )
        if held_changed:
            new_h_eta = (
                p.held_decay_eta_ms
                if (
                    cand.new_actor == p.held_object_id
                    and cand.new_actor > 0
                    and p.held_decay_eta_ms > 0
                )
                else auto_decay_eta(
                    cand.new_actor, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds
                )
            )
            new_h_stretch = 1.0 if cand.new_actor != p.held_object_id else p.held_decay_time_stretch
            new_h_meta = p.held_metadata_id if cand.new_actor == p.held_object_id else 0
            new_speed = compute_effective_speed_mult(
                ctx.world_objects,
                dict(p.clothing_slots),
                p.mounted_object_id,
                held_object_id=cand.new_actor,
            )
            ctx.local_players[p.entity_id] = msgspec.structs.replace(
                p,
                held_object_id=cand.new_actor,
                held_contained_ids=kept_h_ids,
                held_contained_etas_ms=kept_h_etas,
                held_decay_eta_ms=new_h_eta,
                held_decay_time_stretch=new_h_stretch,
                held_metadata_id=new_h_meta,
                held_contained_sub_ids=norm_h_sub_ids,
                held_contained_sub_etas_ms=norm_h_sub_etas,
                speed_mult=new_speed,
            )
            ctx.held_changes.append(
                HeldChangedDelta(
                    p.entity_id,
                    cand.new_actor,
                    kept_h_ids,
                    kept_h_etas,
                    new_held_decay_eta_ms=new_h_eta,
                    new_held_decay_time_stretch=new_h_stretch,
                    overflow_drops=h_ov,
                    held_metadata_id=new_h_meta,
                    new_held_contained_sub_ids=norm_h_sub_ids,
                    new_held_contained_sub_etas_ms=norm_h_sub_etas,
                )
            )

        if hw_cost > 0:
            apply_hungry_work_cost(
                ctx, p.entity_id, hw_cost, coord, cand.new_target or cand.new_actor
            )
        ctx.audit_events.append(
            AuditEventDelta(
                "tile_use_contained",
                ctx.now_ms,
                p.entity_id,
                coord[0],
                coord[1],
                cand.new_target or cand.new_actor,
            )
        )
        return True
    return False


def is_animal_target(
    transition_index: TransitionIndex,
    target_oid: int,
    target_obj: ServerObjectDef | None,
) -> bool:
    if target_obj is None:
        return False
    auto_rule = lookup_auto_decay(transition_index, target_oid)
    return (auto_rule is not None and auto_rule.move != 0) or (
        target_obj.deadly_distance > 0
        and "+tool" not in target_obj.raw_description.lower()
        and "tattoo needle" not in target_obj.base_name.lower()
    )


def align_etas(contained_ids: tuple[int, ...], etas: tuple[int, ...]) -> list[int]:
    out = list(etas[: len(contained_ids)])
    while len(out) < len(contained_ids):
        out.append(0)
    return out


def align_subs(
    contained_ids: tuple[int, ...],
    subs: tuple[tuple[int, ...], ...],
) -> list[tuple[int, ...]]:
    out = list(subs[: len(contained_ids)])
    while len(out) < len(contained_ids):
        out.append(())
    return out


def maybe_append_bare_hand_animal_hint(
    ctx: StepContext,
    p: PlayerSnapshot,
    cur_obj: int,
    target_obj: ServerObjectDef | None,
    used_floor_target: bool,
) -> None:
    if (
        p.held_object_id == 0
        and target_obj is not None
        and target_obj.permanent
        and not used_floor_target
        and ctx.transition_index is not None
        and is_animal_target(ctx.transition_index, cur_obj, target_obj)
    ):
        label = target_obj.base_name or "动物"
        ctx.system_hints.append(
            (p.entity_id, f"无法空手猎杀 {label}，请手持弓箭、小刀或套索等工具进行互动")
        )


CLEAR_HELD_FIELDS: dict[str, object] = {
    "held_object_id": 0,
    "held_contained_ids": (),
    "held_contained_etas_ms": (),
    "held_decay_eta_ms": 0,
    "held_decay_time_stretch": 1.0,
    "held_metadata_id": 0,
    "held_contained_sub_ids": (),
    "held_contained_sub_etas_ms": (),
}
CLEAR_MOUNT_FIELDS: dict[str, object] = {
    "mounted_object_id": 0,
    "mounted_contained_ids": (),
    "mounted_contained_etas_ms": (),
    "mounted_decay_eta_ms": 0,
    "mounted_metadata_id": 0,
    "mounted_decay_time_stretch": 1.0,
    "mounted_contained_sub_ids": (),
    "mounted_contained_sub_etas_ms": (),
}
