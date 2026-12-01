"""Apply StepDeltas from step_kernel onto mutable ChunkGrid, EntityTable & DecayTimingWheel."""

from __future__ import annotations

from collections.abc import Mapping

from onelife_schema import ServerWorldBundle, TileAction, TileDelta

from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    StepDeltas,
    TileSnapshot,
)
from onelife_server.core.transition_engine import TransitionIndex
from onelife_server.world.biome_gen import generate_chunk_if_absent
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.decay_ops import drop_item_to_world
from onelife_server.world.entities import CLOTHING_SLOT_ORDER, EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel


def build_step_snapshots(
    entities: EntityTable,
    grid: ChunkGrid,
    commands: tuple[SimInputCommand, ...],
    *,
    social_speed_bonuses: Mapping[int, float] | None = None,
) -> tuple[dict[int, PlayerSnapshot], dict[tuple[int, int], TileSnapshot]]:
    """Build immutable PlayerSnapshot and TileSnapshot maps for step_kernel."""
    players_snap: dict[int, PlayerSnapshot] = {
        e.entity_id: PlayerSnapshot(
            entity_id=e.entity_id,
            x=e.x,
            y=e.y,
            facing=e.facing,
            held_object_id=e.held_object_id,
            age=e.age,
            food=e.food,
            max_food=e.max_food,
            yum_bonus=e.yum_bonus,
            eaten_food_ids=frozenset(e.eaten_food_ids),
            held_contained_ids=e.held_contained_ids,
            held_contained_etas_ms=e.held_contained_etas_ms,
            held_decay_eta_ms=e.held_decay_eta_ms,
            clothing_slots=tuple(
                (k, e.clothing_slots[k]) for k in CLOTHING_SLOT_ORDER if k in e.clothing_slots
            ),
            mounted_object_id=e.mounted_object_id,
            speed_mult=e.speed_mult,
            social_speed_bonus=(
                social_speed_bonuses.get(e.entity_id, 0.0) if social_speed_bonuses else 0.0
            ),
            last_move_ms=e.last_move_ms,
            move_budget_tiles=e.move_budget_tiles,
        )
        for e in entities.all_entities()
    }
    tiles_snap: dict[tuple[int, int], TileSnapshot] = {}

    def _snap_coord(x: int, y: int) -> None:
        if (x, y) not in tiles_snap:
            st = grid.get_tile(x, y)
            tiles_snap[(x, y)] = TileSnapshot(
                st.object_id,
                st.contained_ids,
                st.contained_decay_etas_ms,
                st.decay_eta_ms,
                st.metadata_id,
                st.decay_time_stretch,
                st.floor_id,
            )

    for e in entities.all_entities():
        _snap_coord(e.x, e.y)
    for cmd in commands:
        if isinstance(cmd.msg, TileAction):
            _snap_coord(cmd.msg.x, cmd.msg.y)
            if cmd.msg.action == "drop":
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        _snap_coord(cmd.msg.x + dx, cmd.msg.y + dy)
        elif hasattr(cmd.msg, "target_x") and hasattr(cmd.msg, "target_y"):
            tx = int(cmd.msg.target_x)  # type: ignore[union-attr]
            ty = int(cmd.msg.target_y)  # type: ignore[union-attr]
            _snap_coord(tx, ty)
            _snap_coord(tx - 1, ty)
            _snap_coord(tx + 1, ty)
    return players_snap, tiles_snap


def apply_step_deltas(
    *,
    deltas: StepDeltas,
    entities: EntityTable,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    world_bundle: ServerWorldBundle,
    rng_seed: int,
    epoch_seconds: int,
    now_ms: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
) -> None:
    """Mutate authoritative world state from immutable StepDeltas."""
    for mv in deltas.moves:
        if (ent := entities.get_by_entity_id(mv.entity_id)) is not None:
            ent.x, ent.y, ent.facing = mv.new_x, mv.new_y, mv.new_facing
            ent.move_budget_tiles = mv.new_move_budget_tiles
            ent.last_move_ms = mv.new_last_move_ms
            for coord in ChunkGrid.iter_aoi_coords(ent.x, ent.y):
                generate_chunk_if_absent(grid, coord, world_bundle, rng_seed)
    for hc in deltas.held_changes:
        if (ent := entities.get_by_entity_id(hc.entity_id)) is not None:
            ent.held_object_id = hc.new_held_object_id
            ent.held_contained_ids = hc.new_held_contained_ids
            ent.held_contained_etas_ms = hc.new_held_contained_etas_ms
            ent.held_decay_eta_ms = hc.new_held_decay_eta_ms
    for fc in deltas.food_changes:
        if (ent := entities.get_by_entity_id(fc.entity_id)) is not None:
            ent.food, ent.yum_bonus = fc.new_food, fc.new_yum_bonus
            ent.last_ate_id = fc.last_ate_id
            ent.eaten_food_ids = set(fc.new_eaten_food_ids)
    for cc in deltas.clothing_changes:
        if (ent := entities.get_by_entity_id(cc.entity_id)) is not None:
            ent.clothing_slots = dict(cc.new_clothing_slots)
            ent.speed_mult = cc.new_speed_mult
    for mc in deltas.mount_changes:
        if (ent := entities.get_by_entity_id(mc.entity_id)) is not None:
            ent.mounted_object_id = mc.new_mounted_object_id
            ent.speed_mult = mc.new_speed_mult

    for tc in deltas.tile_changes:
        st = TileState(
            tc.new_object_id,
            tc.contained_ids,
            tc.metadata_id,
            tc.decay_eta_ms,
            tc.decay_time_stretch,
            tc.contained_decay_etas_ms,
            tc.floor_id,
        )
        grid.set_tile(tc.x, tc.y, st)
        if tc.decay_eta_ms > 0:
            timing_wheel.schedule_tile(
                tc.x,
                tc.y,
                tc.new_object_id,
                tc.decay_eta_ms,
                slot_index=-1,
                time_stretch=tc.decay_time_stretch,
            )
        else:
            timing_wheel.cancel_tile(tc.x, tc.y, slot_index=-1)
        timing_wheel.cancel_all_slots(tc.x, tc.y)
        for idx, (c_oid, c_eta) in enumerate(
            zip(tc.contained_ids, tc.contained_decay_etas_ms, strict=False)
        ):
            if c_oid > 0 and c_eta > 0:
                timing_wheel.schedule_tile(tc.x, tc.y, c_oid, c_eta, slot_index=idx)
        c_coord, _ = world_to_chunk(tc.x, tc.y)
        td = TileDelta(
            tc.x,
            tc.y,
            tc.new_object_id,
            contained_ids=tc.contained_ids,
            metadata_id=tc.metadata_id,
            floor_id=tc.floor_id,
        )
        changed_tiles_by_chunk.setdefault(c_coord, []).append(td)
        for ov_oid, ov_eta in tc.overflow_drops:
            drop_item_to_world(
                grid=grid,
                timing_wheel=timing_wheel,
                transition_index=transition_index,
                epoch_seconds=epoch_seconds,
                cx=tc.x,
                cy=tc.y,
                oid=ov_oid,
                eta_ms=ov_eta,
                now_ms=now_ms,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
            )
