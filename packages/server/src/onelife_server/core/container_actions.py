"""Pure action handlers for put, take, put_worn, take_worn, wear, unwear, mount, and dismount."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping

from onelife_schema import ServerObjectDef, ServerWorldBundle, TileAction

from onelife_server.core.container_mount_ops import (
    handle_dismount,
    handle_mount,
    try_put_mounted,
    try_take_mounted,
)
from onelife_server.core.container_transfer_ops import handle_put, handle_take
from onelife_server.core.container_wear_ops import (
    align_etas,
    align_subs,
    handle_unwear,
    handle_wear,
    ordered_clothing_contained,
    try_put_worn,
    try_take_worn,
)
from onelife_server.core.step_helpers import (
    DEFAULT_INTERACT_DISTANCE,
    side_access_interact_distance,
)
from onelife_server.core.step_types import (
    AuditEventDelta,
    ClothingChangedDelta,
    HeldChangedDelta,
    MountChangedDelta,
    PlayerSnapshot,
    PropertyAccessGuard,
    TileChangedDelta,
    TileSnapshot,
)
from onelife_server.core.transition_engine import DEFAULT_ACTION_AGE, TransitionIndex


def apply_container_wear_mount_action(
    *,
    msg: TileAction,
    p: PlayerSnapshot,
    coord: tuple[int, int],
    tile: TileSnapshot,
    world_objects: Mapping[int, ServerObjectDef],
    now_ms: int,
    auto_decay_eta_fn: Callable[[int], int],
    local_players: dict[int, PlayerSnapshot],
    local_tiles: dict[tuple[int, int], TileSnapshot],
    tile_changes: list[TileChangedDelta],
    held_changes: list[HeldChangedDelta],
    clothing_changes: list[ClothingChangedDelta],
    mount_changes: list[MountChangedDelta],
    audit_events: list[AuditEventDelta],
    property_guard: PropertyAccessGuard | None = None,
    system_hints: list[tuple[int, str]] | None = None,
    transition_index: TransitionIndex | None = None,
    world_bundle: ServerWorldBundle | None = None,
    sim_rng: random.Random | None = None,
) -> bool:
    """Handle `put`/`take`/`put_worn`/`take_worn`/`wear`/`unwear`/`mount`/`dismount`."""
    cur_obj = tile.object_id
    if msg.action in ("put", "take", "mount", "dismount"):
        target_obj = world_objects.get(cur_obj) if cur_obj > 0 else None
        max_c_dist = (
            DEFAULT_INTERACT_DISTANCE
            if msg.action == "dismount"
            else max(DEFAULT_INTERACT_DISTANCE, side_access_interact_distance(p, msg.y, target_obj))
        )
        if max(abs(msg.x - p.x), abs(msg.y - p.y)) > max_c_dist:
            return False

    if (
        msg.action == "put_worn"
        and p.held_object_id > 0
        and p.held_player_id == 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
        i_obj = world_objects.get(p.held_object_id)
        if i_obj is None:
            return False
        has_sub = any(bool(sub) for sub in p.held_contained_sub_ids)
        return try_put_worn(
            msg=msg,
            p=p,
            i_obj=i_obj,
            has_sub=has_sub,
            world_objects=world_objects,
            now_ms=now_ms,
            auto_decay_eta_fn=auto_decay_eta_fn,
            local_players=local_players,
            held_changes=held_changes,
            clothing_changes=clothing_changes,
            audit_events=audit_events,
            transition_index=transition_index,
            world_bundle=world_bundle,
            sim_rng=sim_rng,
        )

    if (
        msg.action == "take_worn"
        and p.held_object_id == 0
        and p.held_player_id == 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
        return try_take_worn(
            msg=msg,
            p=p,
            world_objects=world_objects,
            now_ms=now_ms,
            auto_decay_eta_fn=auto_decay_eta_fn,
            local_players=local_players,
            held_changes=held_changes,
            clothing_changes=clothing_changes,
            audit_events=audit_events,
            transition_index=transition_index,
            world_bundle=world_bundle,
            sim_rng=sim_rng,
        )

    if (
        msg.action == "take_mounted"
        and p.held_object_id == 0
        and p.held_player_id == 0
        and p.mounted_object_id > 0
        and (msg.x, msg.y) == (p.x, p.y)
        and p.age >= DEFAULT_ACTION_AGE
    ):
        return try_take_mounted(
            msg=msg,
            p=p,
            world_objects=world_objects,
            now_ms=now_ms,
            auto_decay_eta_fn=auto_decay_eta_fn,
            local_players=local_players,
            held_changes=held_changes,
            mount_changes=mount_changes,
            audit_events=audit_events,
        )

    if (
        msg.action == "put"
        and p.held_object_id > 0
        and p.held_player_id == 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
        return handle_put(
            msg=msg,
            p=p,
            coord=coord,
            tile=tile,
            world_objects=world_objects,
            now_ms=now_ms,
            auto_decay_eta_fn=auto_decay_eta_fn,
            local_players=local_players,
            local_tiles=local_tiles,
            tile_changes=tile_changes,
            held_changes=held_changes,
            clothing_changes=clothing_changes,
            mount_changes=mount_changes,
            audit_events=audit_events,
            property_guard=property_guard,
            system_hints=system_hints,
            transition_index=transition_index,
            world_bundle=world_bundle,
            sim_rng=sim_rng,
        )

    if msg.action == "take" and p.held_player_id == 0 and p.age >= DEFAULT_ACTION_AGE:
        return handle_take(
            msg=msg,
            p=p,
            coord=coord,
            tile=tile,
            world_objects=world_objects,
            now_ms=now_ms,
            auto_decay_eta_fn=auto_decay_eta_fn,
            local_players=local_players,
            local_tiles=local_tiles,
            tile_changes=tile_changes,
            held_changes=held_changes,
            clothing_changes=clothing_changes,
            mount_changes=mount_changes,
            audit_events=audit_events,
            property_guard=property_guard,
            system_hints=system_hints,
            transition_index=transition_index,
            world_bundle=world_bundle,
            sim_rng=sim_rng,
        )

    if (
        msg.action == "wear"
        and p.held_object_id > 0
        and p.held_player_id == 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
        return handle_wear(
            msg=msg,
            p=p,
            world_objects=world_objects,
            now_ms=now_ms,
            auto_decay_eta_fn=auto_decay_eta_fn,
            local_players=local_players,
            held_changes=held_changes,
            clothing_changes=clothing_changes,
            audit_events=audit_events,
            system_hints=system_hints,
        )

    if (
        msg.action == "unwear"
        and p.held_object_id == 0
        and p.held_player_id == 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
        return handle_unwear(
            msg=msg,
            p=p,
            world_objects=world_objects,
            now_ms=now_ms,
            auto_decay_eta_fn=auto_decay_eta_fn,
            local_players=local_players,
            held_changes=held_changes,
            clothing_changes=clothing_changes,
            audit_events=audit_events,
        )

    if (
        msg.action == "mount"
        and p.mounted_object_id == 0
        and p.held_player_id == 0
        and cur_obj > 0
        and p.age >= DEFAULT_ACTION_AGE
    ):
        return handle_mount(
            msg=msg,
            p=p,
            coord=coord,
            tile=tile,
            world_objects=world_objects,
            now_ms=now_ms,
            auto_decay_eta_fn=auto_decay_eta_fn,
            local_players=local_players,
            local_tiles=local_tiles,
            tile_changes=tile_changes,
            mount_changes=mount_changes,
            audit_events=audit_events,
            property_guard=property_guard,
            system_hints=system_hints,
        )

    if msg.action == "dismount" and p.mounted_object_id > 0:
        return handle_dismount(
            msg=msg,
            p=p,
            coord=coord,
            tile=tile,
            world_objects=world_objects,
            now_ms=now_ms,
            auto_decay_eta_fn=auto_decay_eta_fn,
            local_players=local_players,
            local_tiles=local_tiles,
            tile_changes=tile_changes,
            mount_changes=mount_changes,
            audit_events=audit_events,
            property_guard=property_guard,
            system_hints=system_hints,
            transition_index=transition_index,
            world_bundle=world_bundle,
            sim_rng=sim_rng,
        )

    return False


__all__ = [
    "align_etas",
    "align_subs",
    "apply_container_wear_mount_action",
    "ordered_clothing_contained",
    "try_put_mounted",
    "try_put_worn",
    "try_take_mounted",
    "try_take_worn",
]
