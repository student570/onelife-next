"""Snapshot builder and container/speed helpers for step_kernel delta application."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import cast

from onelife_schema import PlayerMove, ServerObjectDef, TileAction

from onelife_server.core.containers import compute_effective_speed_mult
from onelife_server.core.movement import MAX_WIDE_BLOCK_RADIUS, iter_line_steps
from onelife_server.core.step_kernel import PlayerSnapshot, SimInputCommand, TileSnapshot
from onelife_server.world.chunk_grid import ChunkCoord, ChunkGrid, world_to_chunk
from onelife_server.world.entities import CLOTHING_SLOT_ORDER, EntityTable, PlayerEntity

MAX_SNAPSHOT_MOVE_DIST: int = 32
MAX_POSSIBLE_POSITIONS: int = 32
MAX_ALCOHOL_DURATION_MS: int = 120_000
_SELF_ONLY_TILE_ACTIONS: frozenset[str] = frozenset({"wear", "unwear", "put_worn", "take_worn"})


def compute_player_speed_mult(
    world_objects: Mapping[int, ServerObjectDef],
    ent: PlayerEntity,
) -> float:
    """Compute effective player speed multiplier including clothing, mount, and held object."""
    return compute_effective_speed_mult(
        world_objects, ent.clothing_slots, ent.mounted_object_id, ent.held_object_id
    )


def coerce_nested_int_tuples(raw: object) -> tuple[tuple[int, ...], ...]:
    if not isinstance(raw, (tuple, list)):
        return ()
    outer = cast(tuple[object, ...] | list[object], raw)
    out: list[tuple[int, ...]] = []
    for item in outer:
        if isinstance(item, (tuple, list)):
            inner = cast(tuple[object, ...] | list[object], item)
            out.append(tuple(int(v) for v in inner if isinstance(v, int)))
        else:
            out.append(())
    return tuple(out) if any(out) else ()


def get_clothing_contained_tuples(
    ent: PlayerEntity,
) -> tuple[
    tuple[tuple[str, tuple[int, ...]], ...],
    tuple[tuple[str, tuple[int, ...]], ...],
]:
    out_ids: list[tuple[str, tuple[int, ...]]] = []
    out_etas: list[tuple[str, tuple[int, ...]]] = []
    for k in CLOTHING_SLOT_ORDER:
        val = ent.clothing_contained.get(k)
        if val:
            c_ids = tuple(val)
            out_ids.append((k, c_ids))
            ev = ent.clothing_contained_etas_ms.get(k)
            if ev is not None and len(ev) == len(c_ids):
                out_etas.append((k, tuple(ev)))
            else:
                out_etas.append((k, (0,) * len(c_ids)))
    return tuple(out_ids), tuple(out_etas)


def set_clothing_contained(
    ent: PlayerEntity,
    new_ids: tuple[tuple[str, tuple[int, ...]], ...],
    new_etas: tuple[tuple[str, tuple[int, ...]], ...],
) -> None:
    id_dict = {k: list(v) for k, v in new_ids if v}
    eta_dict = {k: list(v) for k, v in new_etas if k in id_dict}
    ent.clothing_contained = id_dict
    ent.clothing_contained_etas_ms = eta_dict


def build_step_snapshots(
    entities: EntityTable,
    grid: ChunkGrid,
    commands: tuple[SimInputCommand, ...],
    *,
    social_speed_bonuses: Mapping[int, float] | None = None,
    ensure_chunk_fn: Callable[[ChunkCoord], None] | None = None,
) -> tuple[dict[int, PlayerSnapshot], dict[tuple[int, int], TileSnapshot]]:
    """Build immutable PlayerSnapshot and TileSnapshot maps for step_kernel."""
    players_snap: dict[int, PlayerSnapshot] = {}
    for e in entities.all_entities():
        cc_ids, cc_etas = get_clothing_contained_tuples(e)
        players_snap[e.entity_id] = PlayerSnapshot(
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
            clothing_contained_ids=cc_ids,
            clothing_contained_etas_ms=cc_etas,
            held_contained_sub_ids=e.held_contained_sub_ids,
            held_contained_sub_etas_ms=e.held_contained_sub_etas_ms,
            yum_chain=e.yum_chain,
            mounted_contained_sub_ids=e.mounted_contained_sub_ids,
            mounted_contained_sub_etas_ms=e.mounted_contained_sub_etas_ms,
            hazard_immune_until_ms=e.hazard_immune_until_ms,
            disconnected_at_ms=e.disconnected_at_ms,
        )

    tiles_snap: dict[tuple[int, int], TileSnapshot] = {}
    unloaded_snapped: set[tuple[int, int]] = set()

    def _snap_coord(x: int, y: int, *, ensure_chunk: bool = False) -> None:
        cc, _ = world_to_chunk(x, y)
        loaded = grid.has_chunk(cc)
        if ensure_chunk and not loaded and ensure_chunk_fn is not None:
            ensure_chunk_fn(cc)
            loaded = grid.has_chunk(cc)
        if (x, y) not in tiles_snap or (loaded and (x, y) in unloaded_snapped):
            if loaded:
                unloaded_snapped.discard((x, y))
            else:
                unloaded_snapped.add((x, y))
            st = grid.get_tile(x, y)
            tiles_snap[(x, y)] = TileSnapshot(
                st.object_id,
                st.contained_ids,
                st.contained_decay_etas_ms,
                st.decay_eta_ms,
                st.metadata_id,
                st.decay_time_stretch,
                st.floor_id,
                st.contained_sub_ids if st.contained_ids else (),
                st.contained_sub_etas_ms if st.contained_ids else (),
                grid.get_cached_biome(x, y),
            )

    def _snap_wide(x: int, y: int, *, ensure_chunk: bool = False) -> None:
        for dx in range(-MAX_WIDE_BLOCK_RADIUS, MAX_WIDE_BLOCK_RADIUS + 1):
            _snap_coord(x + dx, y, ensure_chunk=ensure_chunk)

    def _snap_line_with_corners(
        x0: int, y0: int, x1: int, y1: int, *, ensure_chunk: bool = False
    ) -> None:
        steps = iter_line_steps(x0, y0, x1, y1)
        if not steps:
            _snap_wide(x1, y1, ensure_chunk=ensure_chunk)
            return
        prev_x, prev_y = x0, y0
        for px, py in steps:
            _snap_wide(px, py, ensure_chunk=ensure_chunk)
            if px != prev_x and py != prev_y:
                _snap_wide(px, prev_y, ensure_chunk=ensure_chunk)
                _snap_wide(prev_x, py, ensure_chunk=ensure_chunk)
            prev_x, prev_y = px, py

    possible_positions: dict[int, list[tuple[int, int]]] = {}
    for e in entities.all_entities():
        possible_positions[e.entity_id] = [(e.x, e.y)]
        _snap_wide(e.x, e.y, ensure_chunk=False)

    for cmd in commands:
        if isinstance(cmd.msg, TileAction):
            in_range = any(
                max(abs(cmd.msg.x - px), abs(cmd.msg.y - py)) <= MAX_SNAPSHOT_MOVE_DIST
                for px, py in possible_positions.get(cmd.entity_id, ())
            )
            _snap_wide(cmd.msg.x, cmd.msg.y, ensure_chunk=in_range)
            if cmd.msg.action in ("drop", "dismount", "use"):
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        _snap_wide(cmd.msg.x + dx, cmd.msg.y + dy, ensure_chunk=in_range)
            for px, py in possible_positions.get(cmd.entity_id, ()):
                if 1 < max(abs(cmd.msg.x - px), abs(cmd.msg.y - py)) <= MAX_SNAPSHOT_MOVE_DIST:
                    _snap_line_with_corners(px, py, cmd.msg.x, cmd.msg.y, ensure_chunk=True)
        elif isinstance(cmd.msg, PlayerMove):
            tx, ty = cmd.msg.target_x, cmd.msg.target_y
            cur_positions = list(possible_positions.get(cmd.entity_id, {(tx, ty)}))
            any_in_range = False
            for sx, sy in cur_positions:
                if max(abs(tx - sx), abs(ty - sy)) > MAX_SNAPSHOT_MOVE_DIST:
                    _snap_wide(tx, ty)
                    continue
                any_in_range = True
                _snap_line_with_corners(sx, sy, tx, ty, ensure_chunk=True)
            if any_in_range:
                pos_list = possible_positions.setdefault(cmd.entity_id, [])
                if (tx, ty) not in pos_list:
                    if len(pos_list) >= MAX_POSSIBLE_POSITIONS:
                        del pos_list[1]
                    pos_list.append((tx, ty))
    return players_snap, tiles_snap


def _line_chunks_loaded(grid: ChunkGrid, x0: int, y0: int, x1: int, y1: int) -> bool:
    steps = iter_line_steps(x0, y0, x1, y1)
    if not steps:
        return grid.has_chunk(world_to_chunk(x1, y1)[0])
    prev_x, prev_y = x0, y0
    for px, py in steps:
        if not grid.has_chunk(world_to_chunk(px, py)[0]):
            return False
        if px != prev_x and py != prev_y:
            if not grid.has_chunk(world_to_chunk(px, prev_y)[0]) or not grid.has_chunk(
                world_to_chunk(prev_x, py)[0]
            ):
                return False
        prev_x, prev_y = px, py
    return True


def filter_unloaded_chunk_commands(
    entities: EntityTable,
    grid: ChunkGrid,
    commands: tuple[SimInputCommand, ...],
) -> tuple[tuple[SimInputCommand, ...], set[int]]:
    """Drop moves/tile actions touching unloaded chunks; return (safe_cmds, rejected_move_eids)."""
    safe_cmds: list[SimInputCommand] = []
    rejected_move_eids: set[int] = set()
    possible_positions: dict[int, list[tuple[int, int]]] = {
        e.entity_id: [(e.x, e.y)] for e in entities.all_entities()
    }
    for cmd in commands:
        ent = entities.get_by_entity_id(cmd.entity_id)
        if ent is None:
            safe_cmds.append(cmd)
            continue
        if isinstance(cmd.msg, PlayerMove):
            tx, ty = cmd.msg.target_x, cmd.msg.target_y
            cur_positions = list(possible_positions.get(cmd.entity_id, [(ent.x, ent.y)]))
            blocked = False
            any_in_range = False
            for sx, sy in cur_positions:
                if max(abs(tx - sx), abs(ty - sy)) > MAX_SNAPSHOT_MOVE_DIST:
                    continue
                any_in_range = True
                if not _line_chunks_loaded(grid, sx, sy, tx, ty):
                    blocked = True
                    break
            if blocked:
                rejected_move_eids.add(cmd.entity_id)
                continue
            safe_cmds.append(cmd)
            if any_in_range:
                pos_list = possible_positions.setdefault(cmd.entity_id, [])
                if (tx, ty) not in pos_list:
                    if len(pos_list) >= MAX_POSSIBLE_POSITIONS:
                        del pos_list[1]
                    pos_list.append((tx, ty))
        elif isinstance(cmd.msg, TileAction):
            action = cmd.msg.action
            if action in _SELF_ONLY_TILE_ACTIONS or (action == "eat" and ent.held_object_id > 0):
                safe_cmds.append(cmd)
                continue
            tx, ty = cmd.msg.x, cmd.msg.y
            if not grid.has_chunk(world_to_chunk(tx, ty)[0]):
                continue
            blocked = False
            for px, py in possible_positions.get(cmd.entity_id, ()):
                if 1 < max(abs(tx - px), abs(ty - py)) <= MAX_SNAPSHOT_MOVE_DIST:
                    if not _line_chunks_loaded(grid, px, py, tx, ty):
                        blocked = True
                        break
            need_neighbors = action in ("drop", "dismount") or (
                action == "use" and any(e.x == tx and e.y == ty for e in entities.all_entities())
            )
            if not blocked and need_neighbors:
                target_tile = grid.get_tile(tx, ty)
                if target_tile.object_id != 0 or target_tile.floor_id != 0:
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            if not grid.has_chunk(world_to_chunk(tx + dx, ty + dy)[0]):
                                blocked = True
                                break
                        if blocked:
                            break
            if blocked:
                continue
            safe_cmds.append(cmd)
        else:
            safe_cmds.append(cmd)
    return tuple(safe_cmds), rejected_move_eids
