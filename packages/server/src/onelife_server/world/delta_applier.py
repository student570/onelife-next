"""Apply StepDeltas from step_kernel onto mutable ChunkGrid, EntityTable & DecayTimingWheel."""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping

from onelife_schema import PlayerMove, ServerWorldBundle, TileAction, TileDelta, TransitionRule

from onelife_server.core.containers import compute_effective_speed_mult
from onelife_server.core.movement import MAX_WIDE_BLOCK_RADIUS, iter_line_steps
from onelife_server.core.step_kernel import (
    PlayerSnapshot,
    SimInputCommand,
    StepDeltas,
    TileSnapshot,
)
from onelife_server.core.transition_engine import TransitionIndex
from onelife_server.observability.logging import get_logger
from onelife_server.world.biome_gen import generate_chunk_if_absent
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, TileState, world_to_chunk
from onelife_server.world.decay_ops import drop_item_to_world
from onelife_server.world.entities import CLOTHING_SLOT_ORDER, EntityTable
from onelife_server.world.timing_wheel import DecayTimingWheel

_log = get_logger("delta_applier")
MAX_SNAPSHOT_MOVE_DIST: int = 32
MAX_POSSIBLE_POSITIONS: int = 32
MAX_ALCOHOL_DURATION_MS: int = 120_000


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
            held_decay_time_stretch=e.held_decay_time_stretch,
            clothing_slots=tuple(
                (k, e.clothing_slots[k]) for k in CLOTHING_SLOT_ORDER if k in e.clothing_slots
            ),
            mounted_object_id=e.mounted_object_id,
            mounted_contained_ids=e.mounted_contained_ids,
            mounted_contained_etas_ms=e.mounted_contained_etas_ms,
            mounted_decay_eta_ms=e.mounted_decay_eta_ms,
            mounted_metadata_id=e.mounted_metadata_id,
            speed_mult=e.speed_mult,
            social_speed_bonus=(
                social_speed_bonuses.get(e.entity_id, 0.0) if social_speed_bonuses else 0.0
            ),
            last_move_ms=e.last_move_ms,
            move_budget_tiles=e.move_budget_tiles,
            craving_id=e.craving_id,
            held_player_id=e.held_player_id,
            carried_by_entity_id=e.carried_by_entity_id,
            held_metadata_id=e.held_metadata_id,
            clothing_decay_etas_ms=tuple(
                (k, e.clothing_decay_etas_ms[k])
                for k in CLOTHING_SLOT_ORDER
                if k in e.clothing_decay_etas_ms and e.clothing_decay_etas_ms[k] > 0
            ),
            mounted_decay_time_stretch=e.mounted_decay_time_stretch,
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

    def _snap_wide(x: int, y: int) -> None:
        for dx in range(-MAX_WIDE_BLOCK_RADIUS, MAX_WIDE_BLOCK_RADIUS + 1):
            _snap_coord(x + dx, y)

    def _snap_line_with_corners(x0: int, y0: int, x1: int, y1: int) -> None:
        steps = iter_line_steps(x0, y0, x1, y1)
        if not steps:
            _snap_wide(x1, y1)
            return
        prev_x, prev_y = x0, y0
        for px, py in steps:
            _snap_wide(px, py)
            if px != prev_x and py != prev_y:
                _snap_wide(px, prev_y)
                _snap_wide(prev_x, py)
            prev_x, prev_y = px, py

    possible_positions: dict[int, list[tuple[int, int]]] = {}
    for e in entities.all_entities():
        possible_positions[e.entity_id] = [(e.x, e.y)]
        _snap_wide(e.x, e.y)

    for cmd in commands:
        if isinstance(cmd.msg, TileAction):
            _snap_wide(cmd.msg.x, cmd.msg.y)
            if cmd.msg.action in ("drop", "dismount"):
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        _snap_wide(cmd.msg.x + dx, cmd.msg.y + dy)
            for px, py in possible_positions.get(cmd.entity_id, ()):
                if 1 < max(abs(cmd.msg.x - px), abs(cmd.msg.y - py)) <= MAX_SNAPSHOT_MOVE_DIST:
                    _snap_line_with_corners(px, py, cmd.msg.x, cmd.msg.y)
        elif isinstance(cmd.msg, PlayerMove):
            tx, ty = cmd.msg.target_x, cmd.msg.target_y
            cur_positions = list(possible_positions.get(cmd.entity_id, {(tx, ty)}))
            any_in_range = False
            for sx, sy in cur_positions:
                if max(abs(tx - sx), abs(ty - sy)) > MAX_SNAPSHOT_MOVE_DIST:
                    _snap_wide(tx, ty)
                    continue
                any_in_range = True
                _snap_line_with_corners(sx, sy, tx, ty)
            if any_in_range:
                pos_list = possible_positions.setdefault(cmd.entity_id, [])
                if (tx, ty) not in pos_list:
                    if len(pos_list) >= MAX_POSSIBLE_POSITIONS:
                        del pos_list[1]
                    pos_list.append((tx, ty))
    return players_snap, tiles_snap


def _drop_overflow_with_retry(
    *,
    grid: ChunkGrid,
    timing_wheel: DecayTimingWheel,
    transition_index: TransitionIndex,
    epoch_seconds: int,
    cx: int,
    cy: int,
    oid: int,
    eta_ms: int,
    now_ms: int,
    changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None,
) -> None:
    spot = drop_item_to_world(
        grid=grid,
        timing_wheel=timing_wheel,
        transition_index=transition_index,
        epoch_seconds=epoch_seconds,
        cx=cx,
        cy=cy,
        oid=oid,
        eta_ms=eta_ms,
        max_radius=2,
        ensure_chunk_fn=ensure_chunk_fn,
        now_ms=now_ms,
        changed_tiles_by_chunk=changed_tiles_by_chunk,
    )
    if spot is None:
        spot = drop_item_to_world(
            grid=grid,
            timing_wheel=timing_wheel,
            transition_index=transition_index,
            epoch_seconds=epoch_seconds,
            cx=cx,
            cy=cy,
            oid=oid,
            eta_ms=eta_ms,
            max_radius=6,
            ensure_chunk_fn=ensure_chunk_fn,
            now_ms=now_ms,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
        )
    if spot is None:
        _log.warning("overflow_drop_failed", cx=cx, cy=cy, object_id=oid)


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
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
    tick_rng: random.Random | None = None,
) -> None:
    """Mutate authoritative world state from immutable StepDeltas."""
    last_move_seq_by_eid: dict[int, int] = {}
    for mv in deltas.moves:
        if (ent := entities.get_by_entity_id(mv.entity_id)) is not None:
            ent.x, ent.y, ent.facing = mv.new_x, mv.new_y, mv.new_facing
            ent.move_budget_tiles = mv.new_move_budget_tiles
            ent.last_move_ms = mv.new_last_move_ms
            last_move_seq_by_eid[mv.entity_id] = mv.cmd_seq
            for coord in ChunkGrid.iter_aoi_coords(ent.x, ent.y):
                if ensure_chunk_fn is not None:
                    ensure_chunk_fn(coord)
                else:
                    generate_chunk_if_absent(grid, coord, world_bundle, rng_seed)
                    grid.touch_chunk(coord, now_ms)
    for hc in deltas.held_changes:
        if (ent := entities.get_by_entity_id(hc.entity_id)) is not None:
            ent.held_object_id = hc.new_held_object_id
            ent.held_contained_ids = hc.new_held_contained_ids
            ent.held_contained_etas_ms = hc.new_held_contained_etas_ms
            ent.held_decay_eta_ms = hc.new_held_decay_eta_ms
            ent.held_decay_time_stretch = hc.new_held_decay_time_stretch
            ent.held_metadata_id = hc.held_metadata_id
            for ov_oid, ov_eta in hc.overflow_drops:
                _drop_overflow_with_retry(
                    grid=grid,
                    timing_wheel=timing_wheel,
                    transition_index=transition_index,
                    epoch_seconds=epoch_seconds,
                    cx=ent.x,
                    cy=ent.y,
                    oid=ov_oid,
                    eta_ms=ov_eta,
                    now_ms=now_ms,
                    changed_tiles_by_chunk=changed_tiles_by_chunk,
                    ensure_chunk_fn=ensure_chunk_fn,
                )
    for fc in deltas.food_changes:
        if (ent := entities.get_by_entity_id(fc.entity_id)) is not None:
            ent.food, ent.yum_bonus = fc.new_food, fc.new_yum_bonus
            ent.last_ate_id = fc.last_ate_id
            ent.eaten_food_ids = set(fc.new_eaten_food_ids)
            if fc.satisfied_craving:
                ent.satisfied_craving_pending = True
            if ent.food > 0:
                ent.starving_since_ms = 0
            if fc.alcohol_value > 0:
                ent.alcohol_until_ms = min(
                    now_ms + MAX_ALCOHOL_DURATION_MS,
                    max(ent.alcohol_until_ms, now_ms) + fc.alcohol_value * 10_000,
                )
    speed_dirty_eids: set[int] = set()
    for cc in deltas.clothing_changes:
        if (ent := entities.get_by_entity_id(cc.entity_id)) is not None:
            ent.clothing_slots = dict(cc.new_clothing_slots)
            ent.clothing_decay_etas_ms = dict(cc.new_clothing_decay_etas_ms)
            ent.speed_mult = cc.new_speed_mult
            speed_dirty_eids.add(ent.entity_id)
    for mc in deltas.mount_changes:
        if (ent := entities.get_by_entity_id(mc.entity_id)) is not None:
            ent.mounted_object_id = mc.new_mounted_object_id
            ent.mounted_contained_ids = mc.new_mounted_contained_ids
            ent.mounted_contained_etas_ms = mc.new_mounted_contained_etas_ms
            ent.mounted_decay_eta_ms = mc.new_mounted_decay_eta_ms
            ent.mounted_metadata_id = mc.new_mounted_metadata_id
            ent.mounted_decay_time_stretch = mc.new_mounted_decay_time_stretch
            ent.speed_mult = mc.new_speed_mult
            speed_dirty_eids.add(ent.entity_id)
    for eid in speed_dirty_eids:
        if (ent := entities.get_by_entity_id(eid)) is not None:
            ent.speed_mult = compute_effective_speed_mult(
                world_bundle.objects, ent.clothing_slots, ent.mounted_object_id
            )
    for crc in deltas.carry_changes:
        carrier = entities.get_by_entity_id(crc.carrier_entity_id)
        baby = entities.get_by_entity_id(crc.baby_entity_id)
        if crc.carrying:
            if carrier is not None and baby is not None:
                carrier.held_player_id = baby.entity_id
                baby.carried_by_entity_id = carrier.entity_id
                if crc.cmd_seq >= last_move_seq_by_eid.get(baby.entity_id, -1):
                    baby.x, baby.y = carrier.x, carrier.y
        else:
            if carrier is not None and carrier.held_player_id == crc.baby_entity_id:
                carrier.held_player_id = 0
            if baby is not None:
                baby.carried_by_entity_id = 0
                if crc.cmd_seq >= last_move_seq_by_eid.get(baby.entity_id, -1):
                    baby.x, baby.y = crc.drop_x, crc.drop_y

    moved_coords: dict[tuple[int, int], tuple[int, int]] = {}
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
        dest_x, dest_y = tc.x, tc.y
        dest_floor = tc.floor_id
        dest_meta = tc.metadata_id
        grid.set_tile(tc.x, tc.y, st)
        if tc.move_mode > 0 and tc.new_object_id > 0:
            from onelife_server.world.advanced_ops import compute_animal_step

            move_rule = TransitionRule(
                actor=0,
                target=tc.new_object_id,
                new_actor=0,
                new_target=tc.new_object_id,
                auto_decay_seconds=0,
                epoch_auto_decay=0,
                last_use_actor=False,
                last_use_target=False,
                reverse_use_actor=False,
                reverse_use_target=False,
                no_use_actor=False,
                no_use_target=False,
                move=tc.move_mode,
                desired_move_dist=tc.desired_move_dist,
                actor_min_use_fraction=0.0,
                target_min_use_fraction=0.0,
                actor_change_chance=1.0,
                target_change_chance=1.0,
                new_actor_no_change=-1,
                new_target_no_change=-1,
                source_kind="use_move",
            )
            step_rng = (
                tick_rng if tick_rng is not None else random.Random(rng_seed ^ now_ms ^ tc.x ^ tc.y)  # noqa: S311
            )
            step = compute_animal_step(
                x=tc.x,
                y=tc.y,
                rule=move_rule,
                players=entities.all_entities(),
                grid=grid,
                world_objects=world_bundle.objects,
                rng=step_rng,
                ensure_chunk_fn=(
                    ensure_chunk_fn
                    if ensure_chunk_fn is not None
                    else (lambda cc: generate_chunk_if_absent(grid, cc, world_bundle, rng_seed))
                ),
            )
            if step != (tc.x, tc.y):
                dest_x, dest_y = step
                moved_coords[(tc.x, tc.y)] = (dest_x, dest_y)
                grid.set_tile(tc.x, tc.y, TileState(object_id=0, floor_id=tc.floor_id))
                timing_wheel.cancel_tile(tc.x, tc.y, slot_index=-1)
                timing_wheel.cancel_all_slots(tc.x, tc.y)
                orig_cc, _ = world_to_chunk(tc.x, tc.y)
                changed_tiles_by_chunk.setdefault(orig_cc, []).append(
                    TileDelta(tc.x, tc.y, 0, floor_id=tc.floor_id)
                )
                dest_existing = grid.get_tile(dest_x, dest_y)
                dest_floor = dest_existing.floor_id
                dest_meta = tc.metadata_id if tc.metadata_id > 0 else dest_existing.metadata_id
                st = TileState(
                    tc.new_object_id,
                    tc.contained_ids,
                    dest_meta,
                    tc.decay_eta_ms,
                    tc.decay_time_stretch,
                    tc.contained_decay_etas_ms,
                    dest_floor,
                )
                grid.set_tile(dest_x, dest_y, st)
        if tc.decay_eta_ms > 0:
            timing_wheel.schedule_tile(
                dest_x,
                dest_y,
                tc.new_object_id,
                tc.decay_eta_ms,
                slot_index=-1,
                time_stretch=tc.decay_time_stretch,
            )
        else:
            timing_wheel.cancel_tile(dest_x, dest_y, slot_index=-1)
        timing_wheel.cancel_all_slots(dest_x, dest_y)
        for idx, (c_oid, c_eta) in enumerate(
            zip(tc.contained_ids, tc.contained_decay_etas_ms, strict=False)
        ):
            if c_oid > 0 and c_eta > 0:
                timing_wheel.schedule_tile(dest_x, dest_y, c_oid, c_eta, slot_index=idx)
        c_coord, _ = world_to_chunk(dest_x, dest_y)
        td = TileDelta(
            dest_x,
            dest_y,
            tc.new_object_id,
            contained_ids=tc.contained_ids,
            metadata_id=dest_meta,
            floor_id=dest_floor,
        )
        changed_tiles_by_chunk.setdefault(c_coord, []).append(td)
        for ov_oid, ov_eta in tc.overflow_drops:
            _drop_overflow_with_retry(
                grid=grid,
                timing_wheel=timing_wheel,
                transition_index=transition_index,
                epoch_seconds=epoch_seconds,
                cx=dest_x,
                cy=dest_y,
                oid=ov_oid,
                eta_ms=ov_eta,
                now_ms=now_ms,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
                ensure_chunk_fn=ensure_chunk_fn,
            )

    for hmc in deltas.home_changes:
        if (ent := entities.get_by_entity_id(hmc.entity_id)) is not None:
            hx, hy = moved_coords.get((hmc.home_x, hmc.home_y), (hmc.home_x, hmc.home_y))
            ent.home_x = hx
            ent.home_y = hy
            ent.has_home = True
