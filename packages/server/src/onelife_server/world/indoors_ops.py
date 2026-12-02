"""Indoor enclosure BFS and insulation calculation (modeled after OneLife/server/server.cpp)."""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Mapping

from onelife_schema import ServerObjectDef

from onelife_server.world.chunk_grid import ChunkGrid


def compute_indoors_status(
    grid: ChunkGrid,
    world_objects: Mapping[int, ServerObjectDef],
    x: int,
    y: int,
    *,
    radius: int = 6,
) -> tuple[bool, float]:
    """Return `(is_indoors, boundary_avg_r)` via bounded airspace BFS."""
    if radius < 0:
        return False, 0.0
    min_x, max_x = x - radius, x + radius
    min_y, max_y = y - radius, y + radius
    visited: set[tuple[int, int]] = set()
    counted_walls: set[tuple[int, int]] = set()
    queue: deque[tuple[int, int]] = deque([(x, y)])
    visited.add((x, y))

    r_sum = 0.0
    r_count = 0

    while queue:
        cx, cy = queue.popleft()
        tile = grid.get_tile(cx, cy)
        floor_obj = world_objects.get(tile.floor_id) if tile.floor_id > 0 else None
        if floor_obj is not None and math.isfinite(floor_obj.r_value) and floor_obj.r_value > 0.0:
            r_sum += 4.0 * floor_obj.r_value
            r_count += 4
        else:
            return False, 0.0

        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = cx + dx, cy + dy
            if nx < min_x or nx > max_x or ny < min_y or ny > max_y:
                return False, 0.0
            if (nx, ny) in visited:
                continue
            ntile = grid.get_tile(nx, ny)
            nobj = world_objects.get(ntile.object_id) if ntile.object_id > 0 else None
            is_wall = nobj is not None and (
                nobj.wall_layer or (nobj.blocks_walking and nobj.r_value > 0.0)
            )
            if is_wall and nobj is not None:
                if (nx, ny) not in counted_walls:
                    counted_walls.add((nx, ny))
                    if math.isfinite(nobj.r_value) and nobj.r_value > 0.0:
                        r_sum += nobj.r_value
                        r_count += 1
                continue
            visited.add((nx, ny))
            queue.append((nx, ny))

    avg_r = (r_sum / float(r_count)) if r_count > 0 else 0.0
    return True, avg_r
