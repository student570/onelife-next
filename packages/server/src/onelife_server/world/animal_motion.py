"""20Hz tile-by-tile animal motion controller, path planning & cyclic natural decay detection."""

from __future__ import annotations

from typing import TYPE_CHECKING

from onelife_schema import ServerWorldBundle, TileDelta

from onelife_server.core.step_kernel import AuditEventDelta
from onelife_server.core.transition_engine import TransitionIndex
from onelife_server.world.animal_motion_path import (
    FLOOR_DECAY_SLOT_INDEX as _FLOOR_DECAY_SLOT_INDEX,
)
from onelife_server.world.animal_motion_path import (
    MAX_ANIMAL_PATH_STEPS,
    MAX_CHASE_PATH_STEPS,
    MIN_ANIMAL_STEP_MS,
    RABBIT_HOLE_OBJECT_ID,
    compute_animal_step_duration_ms,
    is_cyclic_natural_decay,
    lookup_moving_object_transition,
    plan_animal_path,
)
from onelife_server.world.animal_motion_path import (
    can_enter_tile as _can_enter_tile,
)
from onelife_server.world.animal_motion_path import (
    compute_fallback_decay_eta as _compute_fallback_decay_eta,
)
from onelife_server.world.animal_motion_path import (
    has_collision_transition as _has_collision_transition,
)
from onelife_server.world.animal_motion_path import (
    is_passable_doorway as _is_passable_doorway,
)
from onelife_server.world.animal_motion_path import (
    resolve_animal_step_target as _resolve_animal_step_target,
)
from onelife_server.world.animal_motion_step import (
    AnimalMotionTask,
    execute_one_step,
    is_domestic_or_persistent_animal,
    schedule_post_motion_decay,
)
from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkCoord, ChunkGrid
from onelife_server.world.timing_wheel import DecayTimingWheel

if TYPE_CHECKING:
    from onelife_server.world.property_ops import PropertyManager


class AnimalMotionManager:
    """Manages active 20Hz step-by-step animal movements and cancels on hunt/eviction."""

    def __init__(self) -> None:
        self._tasks: dict[tuple[int, int], AnimalMotionTask] = {}
        self._deferred_dirty_chunks: set[ChunkCoord] = set()

    def is_deferred_dirty_chunk(self, coord: ChunkCoord) -> bool:
        return coord in self._deferred_dirty_chunks

    def pop_deferred_dirty_chunk(self, coord: ChunkCoord) -> bool:
        if coord in self._deferred_dirty_chunks:
            self._deferred_dirty_chunks.discard(coord)
            return True
        return False

    def drain_deferred_dirty_chunks(self) -> list[ChunkCoord]:
        coords = list(self._deferred_dirty_chunks)
        self._deferred_dirty_chunks.clear()
        return coords

    def active_task_chunks(self) -> set[ChunkCoord]:
        return {(pos[0] // CHUNK_SIZE, pos[1] // CHUNK_SIZE) for pos in self._tasks}

    def active_count(self) -> int:
        return len(self._tasks)

    def has_task_at(self, x: int, y: int) -> bool:
        return (x, y) in self._tasks

    def has_tasks_in_chunk(self, coord: ChunkCoord) -> bool:
        cx, cy = coord
        return any((pos[0] // CHUNK_SIZE, pos[1] // CHUNK_SIZE) == (cx, cy) for pos in self._tasks)

    def cancel_at(self, x: int, y: int) -> None:
        self._tasks.pop((x, y), None)

    def cancel_chunk(self, coord: ChunkCoord) -> None:
        cx, cy = coord
        for pos in list(self._tasks.keys()):
            if (pos[0] // CHUNK_SIZE, pos[1] // CHUNK_SIZE) == (cx, cy):
                self._tasks.pop(pos, None)

    def _schedule_post_motion_decay(
        self,
        *,
        x: int,
        y: int,
        oid: int,
        time_stretch: float,
        now_ms: int,
        grid: ChunkGrid,
        timing_wheel: DecayTimingWheel,
        transition_index: TransitionIndex,
        epoch_seconds: int,
    ) -> None:
        schedule_post_motion_decay(
            x=x,
            y=y,
            oid=oid,
            time_stretch=time_stretch,
            now_ms=now_ms,
            grid=grid,
            timing_wheel=timing_wheel,
            transition_index=transition_index,
            epoch_seconds=epoch_seconds,
        )

    def _execute_one_step(
        self,
        task: AnimalMotionTask,
        *,
        now_ms: int,
        grid: ChunkGrid,
        timing_wheel: DecayTimingWheel,
        transition_index: TransitionIndex,
        world_bundle: ServerWorldBundle,
        epoch_seconds: int,
        changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
        decay_events: list[AuditEventDelta],
        property_manager: PropertyManager | None = None,
    ) -> bool:
        """Advance `task` by one tile. Returns True if task should remain active."""
        return execute_one_step(
            task,
            now_ms=now_ms,
            grid=grid,
            timing_wheel=timing_wheel,
            transition_index=transition_index,
            world_bundle=world_bundle,
            epoch_seconds=epoch_seconds,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            decay_events=decay_events,
            deferred_dirty_chunks=self._deferred_dirty_chunks,
            property_manager=property_manager,
        )

    def start_motion(
        self,
        *,
        x: int,
        y: int,
        object_id: int,
        path: list[tuple[int, int]],
        now_ms: int,
        time_stretch: float,
        ephemeral: bool,
        grid: ChunkGrid,
        timing_wheel: DecayTimingWheel,
        transition_index: TransitionIndex,
        world_bundle: ServerWorldBundle,
        epoch_seconds: int,
        changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
        decay_events: list[AuditEventDelta],
        source_object_id: int = 0,
        property_manager: PropertyManager | None = None,
    ) -> bool:
        """Start a new multi-step animal motion task and execute its first step immediately."""
        self._tasks.pop((x, y), None)
        step_ms = compute_animal_step_duration_ms(world_bundle.objects.get(object_id))
        task = AnimalMotionTask(
            x=x,
            y=y,
            object_id=object_id,
            path=list(path),
            step_duration_ms=step_ms,
            next_step_at_ms=now_ms,
            time_stretch=time_stretch,
            ephemeral=ephemeral,
            source_object_id=source_object_id,
        )
        orig_x, orig_y = task.x, task.y
        keep = self._execute_one_step(
            task,
            now_ms=now_ms,
            grid=grid,
            timing_wheel=timing_wheel,
            transition_index=transition_index,
            world_bundle=world_bundle,
            epoch_seconds=epoch_seconds,
            changed_tiles_by_chunk=changed_tiles_by_chunk,
            decay_events=decay_events,
            property_manager=property_manager,
        )
        moved_first = (task.x, task.y) != (orig_x, orig_y)
        if moved_first:
            self._tasks.pop((task.x, task.y), None)
        if keep:
            self._tasks[(task.x, task.y)] = task
        return moved_first

    def step_all(
        self,
        *,
        now_ms: int,
        grid: ChunkGrid,
        timing_wheel: DecayTimingWheel,
        transition_index: TransitionIndex,
        world_bundle: ServerWorldBundle,
        epoch_seconds: int,
        changed_tiles_by_chunk: dict[ChunkCoord, list[TileDelta]],
        decay_events: list[AuditEventDelta],
        property_manager: PropertyManager | None = None,
    ) -> None:
        """Advance all due animal motion tasks by at most one tile per 20Hz tick."""
        if not self._tasks:
            return
        due_keys = [pos for pos, t in self._tasks.items() if now_ms >= t.next_step_at_ms]
        for pos in due_keys:
            task = self._tasks.get(pos)
            if task is None or now_ms < task.next_step_at_ms:
                continue
            self._tasks.pop(pos, None)
            orig_x, orig_y = task.x, task.y
            keep = self._execute_one_step(
                task,
                now_ms=now_ms,
                grid=grid,
                timing_wheel=timing_wheel,
                transition_index=transition_index,
                world_bundle=world_bundle,
                epoch_seconds=epoch_seconds,
                changed_tiles_by_chunk=changed_tiles_by_chunk,
                decay_events=decay_events,
                property_manager=property_manager,
            )
            if (task.x, task.y) != (orig_x, orig_y):
                self._tasks.pop((task.x, task.y), None)
            if keep:
                self._tasks[(task.x, task.y)] = task


__all__ = [
    "MAX_ANIMAL_PATH_STEPS",
    "MAX_CHASE_PATH_STEPS",
    "MIN_ANIMAL_STEP_MS",
    "RABBIT_HOLE_OBJECT_ID",
    "_FLOOR_DECAY_SLOT_INDEX",
    "AnimalMotionManager",
    "AnimalMotionTask",
    "_can_enter_tile",
    "_compute_fallback_decay_eta",
    "_has_collision_transition",
    "_is_passable_doorway",
    "_resolve_animal_step_target",
    "compute_animal_step_duration_ms",
    "is_cyclic_natural_decay",
    "is_domestic_or_persistent_animal",
    "lookup_moving_object_transition",
    "plan_animal_path",
]
