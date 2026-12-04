"""Private R5 Track B helpers for barriers, vehicle fuel, biomeReq, noBackAccess, and PvP."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping

from onelife_schema import ServerObjectDef

from onelife_server.core.step_types import (
    DEFAULT_EPOCH_SECONDS,
    PlayerSnapshot,
    StepContext,
    TileSnapshot,
)
from onelife_server.core.transition_engine import TransitionIndex, lookup_auto_decay

_PROPERTY_BARRIER_IDS: frozenset[int] = frozenset(
    {
        2959,
        2960,
        2961,
        2962,
        2963,
        3148,
        3151,
        3152,
        2982,
        2985,
        2986,
        2983,
        2984,
        4025,
        4026,
        4027,
        3093,
        3095,
        3096,
        3150,
        3153,
        3154,
    }
)
_NON_ACTIVE_PROPERTY_IDS: frozenset[int] = frozenset(
    {2965, 2966, 2968, 2970, 2971, 2972, 2973, 2974, 2976, 2977, 2978, 3149, 3155, 3156}
    | set(range(3114, 3124))
)

_BIOME_REQ_RE = re.compile(r"\+biomeReq(\d+)", re.IGNORECASE)
_BIOME_CN_NAMES: dict[int, str] = {
    0: "草地",
    1: "沼泽",
    2: "草原",
    3: "荒地",
    4: "雪原",
    5: "沙漠",
    6: "雨林",
}
NO_BACK_ACCESS_HINT = "无法从背面存取该壁挂货架上的物品，请绕到正面操作"


def is_property_barrier_object(oid: int, obj: ServerObjectDef | None) -> bool:
    """Return True if `obj` is an active property fence/gate/box barrier."""
    if oid <= 0 or oid in _NON_ACTIVE_PROPERTY_IDS:
        return False
    if oid in _PROPERTY_BARRIER_IDS:
        return True
    if obj is None or not obj.permanent:
        return False
    text = f"{obj.base_name} {obj.raw_description}".lower()
    if any(
        k in text
        for k in ("rickety", "removal notice", "unsigned", "partial", "proposed", "approved")
    ):
        return False
    if "twigs" in text or "gathering" in text:
        return False
    return (
        "+owned" in text
        or "+tempowned" in text
        or "property fence" in text
        or "property gate" in text
    )


def preserve_vehicle_fuel_decay_eta(
    *,
    src_obj_id: int,
    dst_obj_id: int,
    src_eta_ms: int,
    now_ms: int,
    transition_index: TransitionIndex | None,
    epoch_seconds: int | None = None,
    fallback_eta_fn: Callable[[int], int] | None = None,
) -> int:
    """Preserve remaining auto-decay fuel ETA across parked <-> driving vehicle transitions."""
    if dst_obj_id <= 0:
        return 0

    def _fresh_dst_eta() -> int:
        if fallback_eta_fn is not None:
            return fallback_eta_fn(dst_obj_id)
        if transition_index is None:
            return 0
        rule = lookup_auto_decay(transition_index, dst_obj_id)
        if rule is None:
            return 0
        from onelife_server.world.timing_wheel import compute_decay_duration_ms

        dur = compute_decay_duration_ms(
            rule,
            epoch_seconds=epoch_seconds if epoch_seconds is not None else DEFAULT_EPOCH_SECONDS,
        )
        return (now_ms + dur) if dur > 0 else 0

    fresh_eta = _fresh_dst_eta()
    if src_obj_id <= 0 or src_eta_ms <= now_ms or transition_index is None or fresh_eta <= now_ms:
        return fresh_eta

    src_rule = lookup_auto_decay(transition_index, src_obj_id)
    dst_rule = lookup_auto_decay(transition_index, dst_obj_id)
    if src_rule is None or dst_rule is None:
        return fresh_eta

    dst_dur_ms = fresh_eta - now_ms
    if src_rule.epoch_auto_decay > 0 and dst_rule.epoch_auto_decay > 0:
        if src_rule.epoch_auto_decay == dst_rule.epoch_auto_decay:
            return min(src_eta_ms, now_ms + dst_dur_ms)
        rem_ms = src_eta_ms - now_ms
        scaled = max(1, round(rem_ms * (dst_rule.epoch_auto_decay / src_rule.epoch_auto_decay)))
        return now_ms + min(scaled, dst_dur_ms)

    from onelife_server.world.timing_wheel import compute_decay_duration_ms

    eff_epoch = epoch_seconds if epoch_seconds is not None else DEFAULT_EPOCH_SECONDS
    if epoch_seconds is None and dst_rule.epoch_auto_decay > 0:
        eff_epoch = max(1, round(dst_dur_ms / (1000.0 * dst_rule.epoch_auto_decay)))
    src_dur_ms = compute_decay_duration_ms(src_rule, epoch_seconds=eff_epoch)
    if src_dur_ms <= 0 or dst_dur_ms <= 0:
        return fresh_eta
    rem_ms = src_eta_ms - now_ms
    if src_dur_ms == dst_dur_ms:
        return min(src_eta_ms, now_ms + dst_dur_ms)
    scaled_rem = max(1, round(rem_ms * (dst_dur_ms / src_dur_ms)))
    return now_ms + min(scaled_rem, dst_dur_ms)


def parse_biome_req(raw_description: str) -> tuple[int, ...]:
    """Extract all `+biomeReq<N>` biome IDs from an object's `raw_description`."""
    if "+biomereq" not in raw_description.lower():
        return ()
    return tuple(int(m.group(1)) for m in _BIOME_REQ_RE.finditer(raw_description))


def check_biome_requirement(
    ctx: StepContext,
    target_x: int,
    target_y: int,
    target_tile: TileSnapshot,
    new_target_obj: ServerObjectDef | None,
) -> str | None:
    """Return Chinese denial hint if `new_target_obj` violates `+biomeReq<N>`."""
    if new_target_obj is None:
        return None
    req_biomes = parse_biome_req(new_target_obj.raw_description)
    if not req_biomes:
        return None
    actual_biome = target_tile.biome
    if actual_biome is None and ctx.tile_biome_fn is not None:
        actual_biome = ctx.tile_biome_fn(target_x, target_y)
    if actual_biome is None or actual_biome in req_biomes:
        return None
    names = "、".join(_BIOME_CN_NAMES.get(b, f"群系#{b}") for b in req_biomes)
    return f"该物体只能在{names}群系建造或种植"


def is_no_back_access_blocked(
    obj: ServerObjectDef | None,
    player_y: int,
    target_y: int,
) -> bool:
    """Return True when accessing `+noBackAccess` container from north (`player_y > target_y`)."""
    if obj is None or player_y <= target_y:
        return False
    return "+nobackaccess" in obj.raw_description.lower()


def resolve_pvp_metadata(
    world_objects: Mapping[int, ServerObjectDef],
    new_actor: int,
    new_target: int,
    held_metadata_id: int,
) -> tuple[int, int]:
    """Route weapon `held_metadata_id` between `new_actor` and `new_target` on PvP hit."""
    if held_metadata_id <= 0:
        return 0, 0
    new_actor_obj = world_objects.get(new_actor) if new_actor > 0 else None
    new_target_obj = world_objects.get(new_target) if new_target > 0 else None
    actor_accepts = new_actor_obj is not None and new_actor_obj.may_have_metadata
    target_accepts = new_target_obj is not None and new_target_obj.may_have_metadata
    if target_accepts and not actor_accepts:
        return 0, held_metadata_id
    if new_actor <= 0:
        return 0, held_metadata_id if target_accepts else 0
    if actor_accepts:
        return held_metadata_id, 0
    return 0, held_metadata_id if target_accepts else 0


def reject_back_access(
    obj: ServerObjectDef | None,
    entity_id: int,
    player_y: int,
    target_y: int,
    system_hints: list[tuple[int, str]] | None,
) -> bool:
    """Block `+noBackAccess` container interaction from north/back side and emit hint."""
    if not is_no_back_access_blocked(obj, player_y, target_y):
        return False
    if system_hints is not None:
        system_hints.append((entity_id, NO_BACK_ACCESS_HINT))
    return True


def resolve_use_actor_decay_eta(
    ctx: StepContext,
    p: PlayerSnapshot,
    use_tile: TileSnapshot,
    route_to_mount: bool,
    used_mount_actor: bool,
    old_t_src: int,
    new_obj_id: int,
    new_actor_id: int,
) -> int:
    """Compute post-use actor decay ETA, preserving vehicle fuel on mount/switch."""
    src_id = p.mounted_object_id if used_mount_actor else p.held_object_id
    src_eta = p.mounted_decay_eta_ms if used_mount_actor else p.held_decay_eta_ms
    if new_actor_id == src_id and new_actor_id > 0 and src_eta > 0:
        return src_eta
    if route_to_mount and new_actor_id > 0:
        if (
            not used_mount_actor
            and old_t_src > 0
            and new_obj_id == 0
            and use_tile.decay_eta_ms > ctx.now_ms
        ):
            return preserve_vehicle_fuel_decay_eta(
                src_obj_id=old_t_src,
                dst_obj_id=new_actor_id,
                src_eta_ms=use_tile.decay_eta_ms,
                now_ms=ctx.now_ms,
                transition_index=ctx.transition_index,
                epoch_seconds=ctx.epoch_seconds,
            )
        if used_mount_actor and src_id > 0 and src_eta > ctx.now_ms:
            return preserve_vehicle_fuel_decay_eta(
                src_obj_id=src_id,
                dst_obj_id=new_actor_id,
                src_eta_ms=src_eta,
                now_ms=ctx.now_ms,
                transition_index=ctx.transition_index,
                epoch_seconds=ctx.epoch_seconds,
            )
    from onelife_server.core.step_helpers import auto_decay_eta

    return auto_decay_eta(new_actor_id, ctx.now_ms, ctx.transition_index, ctx.epoch_seconds)


def extract_use_actor_state(
    p: PlayerSnapshot, used_mount_actor: bool
) -> tuple[
    tuple[int, ...],
    tuple[int, ...],
    tuple[tuple[int, ...], ...],
    tuple[tuple[int, ...], ...],
    int,
    int,
    float,
]:
    """Return `(c_ids, c_etas, sub_ids, sub_etas, meta, eta, stretch)` for active use actor."""
    if used_mount_actor:
        return (
            p.mounted_contained_ids,
            p.mounted_contained_etas_ms,
            p.mounted_contained_sub_ids,
            p.mounted_contained_sub_etas_ms,
            p.mounted_metadata_id,
            p.mounted_decay_eta_ms,
            p.mounted_decay_time_stretch,
        )
    return (
        p.held_contained_ids,
        p.held_contained_etas_ms,
        p.held_contained_sub_ids,
        p.held_contained_sub_etas_ms,
        p.held_metadata_id,
        p.held_decay_eta_ms,
        p.held_decay_time_stretch,
    )
