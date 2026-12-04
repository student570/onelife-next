"""Ground-eat helper for `+useOnContained` containers (e.g. Table, Lab Table)."""

from __future__ import annotations

import msgspec
from onelife_schema import ServerObjectDef, TileAction

from onelife_server.core.containers import (
    stretch_eta_on_put,
    stretch_eta_tuple,
    transform_container_contents_with_subs,
)
from onelife_server.core.physiology import evaluate_eat
from onelife_server.core.step_helpers import (
    auto_decay_eta,
    consume_held_food_id,
    normalize_sub_contents,
)
from onelife_server.core.step_types import (
    AuditEventDelta,
    FoodChangedDelta,
    OverflowDropEntry,
    PlayerSnapshot,
    StepContext,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.step_use_extras import (
    align_etas,
    align_subs,
    candidate_slot_indices,
    has_use_on_contained,
)


def try_eat_contained_on_ground(
    ctx: StepContext,
    p: PlayerSnapshot,
    msg: TileAction,
    coord: tuple[int, int],
    tile: TileSnapshot,
    container_obj: ServerObjectDef,
) -> bool:
    """Eat an edible item directly from a `+useOnContained` container (e.g. Table / Lab Table)."""
    if not has_use_on_contained(container_obj) or not tile.contained_ids:
        return False

    indices = candidate_slot_indices(len(tile.contained_ids), msg.slot_index)
    for idx in indices:
        slot_oid = tile.contained_ids[idx]
        slot_food = ctx.world_objects.get(slot_oid)
        if slot_food is None or slot_food.food_value <= 0:
            continue
        eat_res = evaluate_eat(
            slot_food,
            current_food=p.food,
            max_food=p.max_food,
            yum_bonus=p.yum_bonus,
            eaten_food_ids=p.eaten_food_ids,
            craving_id=p.craving_id,
            yum_chain=p.yum_chain,
        )
        if not eat_res.ate:
            return False

        new_slot_oid, blocked_drops = consume_held_food_id(
            slot_oid,
            ctx.transition_index,
            ctx.world_bundle,
            ctx.sim_rng,
            p.age,
            now_ms=ctx.now_ms,
            epoch_seconds=ctx.epoch_seconds,
        )
        if new_slot_oid == 0 and blocked_drops:
            new_slot_oid = blocked_drops[0][0]

        ids_list = list(tile.contained_ids)
        etas_list = list(align_etas(tile.contained_ids, tile.contained_decay_etas_ms))
        sub_ids_list = align_subs(tile.contained_ids, tile.contained_sub_ids)
        sub_etas_list = align_subs(tile.contained_ids, tile.contained_sub_etas_ms)
        tile_overflow: list[OverflowDropEntry] = []

        if new_slot_oid > 0:
            ids_list[idx] = new_slot_oid
            raw_eta = auto_decay_eta(
                new_slot_oid, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds
            )
            etas_list[idx] = stretch_eta_on_put(
                raw_eta, ctx.now_ms, container_obj.slot_time_stretch
            )
            if sub_ids_list[idx]:
                unstretched_subs = stretch_eta_tuple(
                    sub_etas_list[idx], ctx.now_ms, container_obj.slot_time_stretch, unstretch=True
                )
                kept_s_ids, kept_s_etas, _, _, s_ov = transform_container_contents_with_subs(
                    ctx.world_objects,
                    slot_oid,
                    new_slot_oid,
                    sub_ids_list[idx],
                    unstretched_subs,
                    (),
                    (),
                    ctx.now_ms,
                )
                sub_ids_list[idx] = kept_s_ids
                sub_etas_list[idx] = stretch_eta_tuple(
                    kept_s_etas, ctx.now_ms, container_obj.slot_time_stretch
                )
                tile_overflow.extend(s_ov)
        else:
            if sub_ids_list[idx]:
                unstretched_subs = stretch_eta_tuple(
                    sub_etas_list[idx], ctx.now_ms, container_obj.slot_time_stretch, unstretch=True
                )
                for s_i, s_oid in enumerate(sub_ids_list[idx]):
                    s_eta = unstretched_subs[s_i] if s_i < len(unstretched_subs) else 0
                    tile_overflow.append((s_oid, s_eta, (), ()))
            ids_list.pop(idx)
            etas_list.pop(idx)
            sub_ids_list.pop(idx)
            sub_etas_list.pop(idx)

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
                msg.x,
                msg.y,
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
        new_craving = 0 if eat_res.satisfied_craving else p.craving_id
        ctx.local_players[p.entity_id] = msgspec.structs.replace(
            p,
            food=eat_res.new_food,
            yum_bonus=eat_res.new_yum_bonus,
            eaten_food_ids=eat_res.new_eaten_food_ids,
            craving_id=new_craving,
            yum_chain=eat_res.new_yum_chain,
        )
        ctx.food_changes.append(
            FoodChangedDelta(
                p.entity_id,
                eat_res.new_food,
                eat_res.new_yum_bonus,
                slot_food.id,
                eat_res.new_eaten_food_ids,
                alcohol_value=slot_food.alcohol,
                satisfied_craving=eat_res.satisfied_craving,
                new_yum_chain=eat_res.new_yum_chain,
            )
        )
        ctx.audit_events.append(
            AuditEventDelta(
                "player_eat_ground", ctx.now_ms, p.entity_id, msg.x, msg.y, slot_food.id
            )
        )
        return True
    return False
