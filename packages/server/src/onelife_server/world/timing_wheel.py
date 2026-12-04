"""Persistent, time-stretchable DecayTimingWheel for main tiles & container slots.

Keyed by `(x, y, slot_index)` where `slot_index == -1` is the main tile object and
`slot_index >= 0` is a contained item at that slot index — preventing contained-slot
timers from overwriting the container's own `(x, y, -1)` decay timer.

Distinguishes ephemeral cyclic natural timers (animals, rabbit holes) from persistent
production/decay timers so cold chunks with only natural animal timers can be evicted cleanly.
"""

from __future__ import annotations

import heapq
import itertools
import math
from collections.abc import Callable

import msgspec
from onelife_schema import TransitionRule

from onelife_server.world.chunk_grid import CHUNK_SIZE, ChunkGrid

DEFAULT_EPOCH_SECONDS: int = 3600
TimerKey = tuple[int, int, int]  # (x, y, slot_index)
SUB_SLOT_BASE: int = 1024
SUB_SLOT_STRIDE: int = 1024


def encode_sub_slot_index(parent_idx: int, sub_idx: int) -> int:
    """Encode `(parent_idx, sub_idx)` into a non-negative `slot_index >= SUB_SLOT_BASE`."""
    return SUB_SLOT_BASE + parent_idx * SUB_SLOT_STRIDE + sub_idx


def decode_sub_slot_index(slot_index: int) -> tuple[int, int]:
    """Decode `slot_index >= SUB_SLOT_BASE` back into `(parent_idx, sub_idx)`."""
    rel = slot_index - SUB_SLOT_BASE
    return rel // SUB_SLOT_STRIDE, rel % SUB_SLOT_STRIDE


class DecayTimerEntry(msgspec.Struct, frozen=True):
    """Due decay timer entry emitted by DecayTimingWheel.pop_due()."""

    x: int
    y: int
    expected_object_id: int
    eta_ms: int
    time_stretch: float = 1.0
    slot_index: int = -1


def _safe_time_stretch(val: float) -> float:
    try:
        f = float(val)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(f) or f <= 0.0:
        return 1.0
    return max(0.01, f)


def compute_decay_duration_ms(
    rule: TransitionRule,
    *,
    epoch_seconds: int = DEFAULT_EPOCH_SECONDS,
    time_stretch: float = 1.0,
) -> int:
    """Compute decay duration in milliseconds applying epoch scaling and time_stretch.

    `slotTimeStretch` in `../OneLife/server/server.cpp:30862` and `map.cpp:8244, 8387`
    is a time speed multiplier: `< 1.0` slows decay (container preservation), `> 1.0`
    accelerates decay. Duration is `base_sec / time_stretch`.
    """
    if rule.epoch_auto_decay > 0:
        base_sec = rule.epoch_auto_decay * max(1, epoch_seconds)
    else:
        base_sec = rule.auto_decay_seconds
    if base_sec <= 0:
        return 0
    stretch = _safe_time_stretch(time_stretch)
    return max(1, round((float(base_sec) / stretch) * 1000.0))


class DecayTimingWheel:
    """Min-heap timing wheel with O(1) lazy cancellation, compaction, and cold-restart rebuild."""

    def __init__(
        self,
        *,
        compaction_factor: int = 4,
        min_compaction_heap_size: int = 1024,
    ) -> None:
        self._heap: list[tuple[int, int, int, int, int, int, float]] = []
        # key -> (eta_ms, seq, object_id, time_stretch, ephemeral)
        self._active: dict[TimerKey, tuple[int, int, int, float, bool]] = {}
        self._slots_by_coord: dict[tuple[int, int], set[int]] = {}
        self._chunk_timer_counts: dict[tuple[int, int], int] = {}
        self._persistent_chunk_timer_counts: dict[tuple[int, int], int] = {}
        self._chunk_keys: dict[tuple[int, int], set[TimerKey]] = {}
        self._seq = itertools.count(1)
        self._compaction_factor = max(2, compaction_factor)
        self._min_compaction_heap_size = max(1, min_compaction_heap_size)

    def active_count(self) -> int:
        return len(self._active)

    @property
    def heap_size(self) -> int:
        return len(self._heap)

    def _inc_chunk_count(self, key: TimerKey, *, ephemeral: bool) -> None:
        cc = (key[0] // CHUNK_SIZE, key[1] // CHUNK_SIZE)
        self._chunk_timer_counts[cc] = self._chunk_timer_counts.get(cc, 0) + 1
        self._chunk_keys.setdefault(cc, set()).add(key)
        if not ephemeral:
            self._persistent_chunk_timer_counts[cc] = (
                self._persistent_chunk_timer_counts.get(cc, 0) + 1
            )

    def _dec_chunk_count(self, key: TimerKey, *, ephemeral: bool) -> None:
        cc = (key[0] // CHUNK_SIZE, key[1] // CHUNK_SIZE)
        cur = self._chunk_timer_counts.get(cc, 0)
        if cur <= 1:
            self._chunk_timer_counts.pop(cc, None)
        else:
            self._chunk_timer_counts[cc] = cur - 1
        keys = self._chunk_keys.get(cc)
        if keys is not None:
            keys.discard(key)
            if not keys:
                self._chunk_keys.pop(cc, None)
        if not ephemeral:
            p_cur = self._persistent_chunk_timer_counts.get(cc, 0)
            if p_cur <= 1:
                self._persistent_chunk_timer_counts.pop(cc, None)
            else:
                self._persistent_chunk_timer_counts[cc] = p_cur - 1

    def _maybe_compact(self) -> None:
        threshold = self._compaction_factor * max(self._min_compaction_heap_size, len(self._active))
        if len(self._heap) > threshold:
            self._heap = [
                (eta_ms, seq, x, y, slot_idx, oid, stretch)
                for (x, y, slot_idx), (eta_ms, seq, oid, stretch, _eph) in self._active.items()
            ]
            heapq.heapify(self._heap)

    def schedule_tile(
        self,
        x: int,
        y: int,
        object_id: int,
        eta_ms: int,
        *,
        slot_index: int = -1,
        time_stretch: float = 1.0,
        ephemeral: bool = False,
    ) -> None:
        """Schedule or replace an active decay timer for `(x, y, slot_index)`."""
        if object_id <= 0 or eta_ms <= 0:
            self.cancel_tile(x, y, slot_index=slot_index)
            return
        seq = next(self._seq)
        stretch = _safe_time_stretch(time_stretch)
        key: TimerKey = (x, y, slot_index)
        prev = self._active.get(key)
        self._active[key] = (eta_ms, seq, object_id, stretch, ephemeral)
        if prev is None:
            self._inc_chunk_count(key, ephemeral=ephemeral)
        elif prev[4] != ephemeral:
            cc = (x // CHUNK_SIZE, y // CHUNK_SIZE)
            if ephemeral:
                p_cur = self._persistent_chunk_timer_counts.get(cc, 0)
                if p_cur <= 1:
                    self._persistent_chunk_timer_counts.pop(cc, None)
                else:
                    self._persistent_chunk_timer_counts[cc] = p_cur - 1
            else:
                self._persistent_chunk_timer_counts[cc] = (
                    self._persistent_chunk_timer_counts.get(cc, 0) + 1
                )
        if slot_index >= 0:
            self._slots_by_coord.setdefault((x, y), set()).add(slot_index)
        heapq.heappush(self._heap, (eta_ms, seq, x, y, slot_index, object_id, stretch))
        self._maybe_compact()

    def cancel_tile(self, x: int, y: int, *, slot_index: int = -1) -> None:
        """Cancel any pending decay timer at `(x, y, slot_index)` via lazy invalidation."""
        key: TimerKey = (x, y, slot_index)
        removed = self._active.pop(key, None)
        if removed is not None:
            self._dec_chunk_count(key, ephemeral=removed[4])
        if slot_index >= 0:
            slots = self._slots_by_coord.get((x, y))
            if slots is not None:
                slots.discard(slot_index)
                if not slots:
                    self._slots_by_coord.pop((x, y), None)
        self._maybe_compact()

    def cancel_all_slots(self, x: int, y: int) -> None:
        """Cancel all contained-slot timers at `(x, y)` (slot_index >= 0) in O(k) amortized."""
        slots = self._slots_by_coord.pop((x, y), None)
        if not slots:
            return
        for s_idx in slots:
            key: TimerKey = (x, y, s_idx)
            removed = self._active.pop(key, None)
            if removed is not None:
                self._dec_chunk_count(key, ephemeral=removed[4])
        self._maybe_compact()

    def cancel_chunk_timers(self, coord: tuple[int, int]) -> int:
        """Cancel all active timers in chunk `coord` (used during cold chunk eviction)."""
        keys = self._chunk_keys.pop(coord, None)
        if not keys:
            self._chunk_timer_counts.pop(coord, None)
            self._persistent_chunk_timer_counts.pop(coord, None)
            return 0
        cancelled = 0
        for key in list(keys):
            removed = self._active.pop(key, None)
            if removed is not None:
                cancelled += 1
            if key[2] >= 0:
                self._slots_by_coord.pop((key[0], key[1]), None)
        self._chunk_timer_counts.pop(coord, None)
        self._persistent_chunk_timer_counts.pop(coord, None)
        self._maybe_compact()
        return cancelled

    def pop_due(self, now_ms: int, *, max_items: int = 0) -> list[DecayTimerEntry]:
        """Pop non-stale timers with `eta_ms <= now_ms` in deterministic order."""
        due: list[DecayTimerEntry] = []
        while self._heap and self._heap[0][0] <= now_ms:
            if max_items > 0 and len(due) >= max_items:
                break
            eta_ms, seq, x, y, slot_idx, oid, stretch = heapq.heappop(self._heap)
            key: TimerKey = (x, y, slot_idx)
            cur = self._active.get(key)
            if cur is None or cur[1] != seq:
                continue
            self._active.pop(key, None)
            self._dec_chunk_count(key, ephemeral=cur[4])
            if slot_idx >= 0:
                slots = self._slots_by_coord.get((x, y))
                if slots is not None:
                    slots.discard(slot_idx)
                    if not slots:
                        self._slots_by_coord.pop((x, y), None)
            due.append(
                DecayTimerEntry(
                    x=x,
                    y=y,
                    expected_object_id=oid,
                    eta_ms=eta_ms,
                    time_stretch=stretch,
                    slot_index=slot_idx,
                )
            )
        self._maybe_compact()
        return due

    def rebuild_from_grid(
        self,
        grid: ChunkGrid,
        is_ephemeral_fn: Callable[[int], bool] | None = None,
    ) -> int:
        """Rebuild active main-tile and contained-slot timers from persisted ChunkGrid in O(N)."""
        self._heap.clear()
        self._active.clear()
        self._slots_by_coord.clear()
        self._chunk_timer_counts.clear()
        self._persistent_chunk_timer_counts.clear()
        self._chunk_keys.clear()
        restored = 0
        for x, y, state in grid.iter_non_empty_tiles():
            cc = (x // CHUNK_SIZE, y // CHUNK_SIZE)
            if state.object_id > 0 and state.decay_eta_ms > 0:
                seq = next(self._seq)
                stretch = _safe_time_stretch(state.decay_time_stretch)
                ephemeral = (
                    not state.contained_ids
                    and state.metadata_id == 0
                    and bool(is_ephemeral_fn(state.object_id))
                    if is_ephemeral_fn is not None
                    else False
                )
                key: TimerKey = (x, y, -1)
                self._active[key] = (state.decay_eta_ms, seq, state.object_id, stretch, ephemeral)
                self._heap.append((state.decay_eta_ms, seq, x, y, -1, state.object_id, stretch))
                self._chunk_timer_counts[cc] = self._chunk_timer_counts.get(cc, 0) + 1
                if not ephemeral:
                    self._persistent_chunk_timer_counts[cc] = (
                        self._persistent_chunk_timer_counts.get(cc, 0) + 1
                    )
                self._chunk_keys.setdefault(cc, set()).add(key)
                restored += 1
            for idx, (c_oid, c_eta) in enumerate(
                zip(state.contained_ids, state.contained_decay_etas_ms, strict=False)
            ):
                if c_oid > 0 and c_eta > 0:
                    seq = next(self._seq)
                    key = (x, y, idx)
                    self._active[key] = (c_eta, seq, c_oid, 1.0, False)
                    self._slots_by_coord.setdefault((x, y), set()).add(idx)
                    self._heap.append((c_eta, seq, x, y, idx, c_oid, 1.0))
                    self._chunk_timer_counts[cc] = self._chunk_timer_counts.get(cc, 0) + 1
                    self._persistent_chunk_timer_counts[cc] = (
                        self._persistent_chunk_timer_counts.get(cc, 0) + 1
                    )
                    self._chunk_keys.setdefault(cc, set()).add(key)
                    restored += 1
            for parent_idx, (sub_ids, sub_etas) in enumerate(
                zip(state.contained_sub_ids, state.contained_sub_etas_ms, strict=False)
            ):
                for sub_idx, (s_oid, s_eta) in enumerate(zip(sub_ids, sub_etas, strict=False)):
                    if s_oid > 0 and s_eta > 0:
                        seq = next(self._seq)
                        s_slot = encode_sub_slot_index(parent_idx, sub_idx)
                        key = (x, y, s_slot)
                        self._active[key] = (s_eta, seq, s_oid, 1.0, False)
                        self._slots_by_coord.setdefault((x, y), set()).add(s_slot)
                        self._heap.append((s_eta, seq, x, y, s_slot, s_oid, 1.0))
                        self._chunk_timer_counts[cc] = self._chunk_timer_counts.get(cc, 0) + 1
                        self._persistent_chunk_timer_counts[cc] = (
                            self._persistent_chunk_timer_counts.get(cc, 0) + 1
                        )
                        self._chunk_keys.setdefault(cc, set()).add(key)
                        restored += 1
            if state.floor_id > 0 and state.floor_decay_eta_ms > 0:
                seq = next(self._seq)
                key = (x, y, -2)
                self._active[key] = (state.floor_decay_eta_ms, seq, state.floor_id, 1.0, False)
                self._heap.append((state.floor_decay_eta_ms, seq, x, y, -2, state.floor_id, 1.0))
                self._chunk_timer_counts[cc] = self._chunk_timer_counts.get(cc, 0) + 1
                self._persistent_chunk_timer_counts[cc] = (
                    self._persistent_chunk_timer_counts.get(cc, 0) + 1
                )
                self._chunk_keys.setdefault(cc, set()).add(key)
                restored += 1
        heapq.heapify(self._heap)
        return restored

    def has_timers_in_chunk(self, coord: tuple[int, int]) -> bool:
        """Return True if any active timer resides within 32x32 chunk `coord` in O(1)."""
        return self._chunk_timer_counts.get(coord, 0) > 0

    def has_persistent_timers_in_chunk(self, coord: tuple[int, int]) -> bool:
        """Return True if any non-ephemeral timer resides within chunk `coord` in O(1)."""
        return self._persistent_chunk_timer_counts.get(coord, 0) > 0
