"""R5 writing metadata & writable->written transition helpers."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from onelife_schema import ServerObjectDef, TileDelta

from onelife_server.core.containers import compute_effective_speed_mult
from onelife_server.core.transition_engine import lookup_auto_decay
from onelife_server.world.advanced_ops_hazards import is_writable_object
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.timing_wheel import (
    DEFAULT_EPOCH_SECONDS,
    DecayTimingWheel,
    compute_decay_duration_ms,
)

if TYPE_CHECKING:
    from onelife_server.core.transition_engine import TransitionIndex


def needs_written_transition(obj: ServerObjectDef | None) -> bool:
    """Return True if object is a blank writable item needing a `(0, oid)` transition."""
    if obj is None or obj.written:
        return False
    return obj.writable or "&writable" in obj.raw_description.lower()


def resolve_written_transition(
    cur_oid: int,
    obj: ServerObjectDef | None,
    transition_index: TransitionIndex | None,
    world_objects: Mapping[int, ServerObjectDef] | None,
    *,
    now_ms: int = 0,
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
) -> tuple[int, int]:
    """Return `(new_oid, next_eta)` if writing transitions `cur_oid`, else `(cur_oid, -1)`."""
    if transition_index is None or not needs_written_transition(obj):
        return cur_oid, -1
    rule = transition_index.by_key.get((0, cur_oid, False, False))
    if rule is None or rule.new_target <= 0 or rule.new_target == cur_oid:
        return cur_oid, -1
    new_oid = rule.new_target
    if world_objects is not None and new_oid not in world_objects:
        return cur_oid, -1
    next_eta = 0
    next_rule = lookup_auto_decay(transition_index, new_oid)
    if next_rule is not None:
        dur = compute_decay_duration_ms(next_rule, epoch_seconds=epoch_seconds)
        if dur > 0:
            next_eta = now_ms + dur
    return new_oid, next_eta


def write_tile_metadata_impl(
    save_text_fn: Callable[[int, str], int],
    grid: ChunkGrid,
    x: int,
    y: int,
    text: str,
    *,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]] | None = None,
    transition_index: TransitionIndex | None = None,
    timing_wheel: DecayTimingWheel | None = None,
    now_ms: int = 0,
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
) -> int:
    """Write metadata text onto a ground tile and run `(0, oid)` writable->written transition."""
    tile = grid.get_tile(x, y)
    if tile.object_id <= 0:
        return 0
    obj = world_objects.get(tile.object_id) if world_objects is not None else None
    if obj is not None and not is_writable_object(obj):
        return 0
    mid = save_text_fn(tile.metadata_id, text)

    final_oid, next_eta = resolve_written_transition(
        tile.object_id,
        obj,
        transition_index,
        world_objects,
        now_ms=now_ms,
        epoch_seconds=epoch_seconds,
    )
    transitioned = final_oid != tile.object_id
    final_decay_eta = next_eta if transitioned else tile.decay_eta_ms
    final_stretch = 1.0 if transitioned else tile.decay_time_stretch

    grid.set_tile(
        x,
        y,
        TileState(
            final_oid,
            tile.contained_ids,
            mid,
            final_decay_eta,
            final_stretch,
            tile.contained_decay_etas_ms,
            tile.floor_id,
            tile.contained_sub_ids,
            tile.contained_sub_etas_ms,
            tile.floor_decay_eta_ms,
        ),
    )
    if transitioned and timing_wheel is not None:
        if final_decay_eta > 0:
            timing_wheel.schedule_tile(x, y, final_oid, final_decay_eta, slot_index=-1)
        else:
            timing_wheel.cancel_tile(x, y, slot_index=-1)
    if changed_tiles_by_chunk is not None:
        cc, _ = world_to_chunk(x, y)
        td = TileDelta(
            x=x,
            y=y,
            object_id=final_oid,
            contained_ids=tile.contained_ids,
            metadata_id=mid,
            floor_id=tile.floor_id,
            contained_sub_ids=tile.contained_sub_ids,
        )
        changed_tiles_by_chunk.setdefault(cc, []).append(td)
    return mid


def write_held_metadata_impl(
    save_text_fn: Callable[[int, str], int],
    actor: PlayerEntity,
    text: str,
    *,
    world_objects: Mapping[int, ServerObjectDef] | None = None,
    transition_index: TransitionIndex | None = None,
    now_ms: int = 0,
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
) -> int:
    """Write metadata text onto a player's held writable item and transition `(0, held_oid)`."""
    if actor.held_object_id <= 0 or world_objects is None:
        return 0
    held_obj = world_objects.get(actor.held_object_id)
    if held_obj is None or not is_writable_object(held_obj):
        return 0
    mid = save_text_fn(actor.held_metadata_id, text)
    actor.held_metadata_id = mid

    final_oid, next_eta = resolve_written_transition(
        actor.held_object_id,
        held_obj,
        transition_index,
        world_objects,
        now_ms=now_ms,
        epoch_seconds=epoch_seconds,
    )
    if final_oid != actor.held_object_id:
        actor.held_object_id = final_oid
        actor.held_decay_eta_ms = next_eta
        actor.held_decay_time_stretch = 1.0
        actor.speed_mult = compute_effective_speed_mult(
            world_objects,
            actor.clothing_slots,
            actor.mounted_object_id,
            actor.held_object_id,
        )
    return mid
