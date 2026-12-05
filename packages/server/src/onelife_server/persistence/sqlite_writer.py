"""Single-Writer SQLite WAL Persistence Worker on a dedicated OS thread."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_flush_ops import (
    PendingBatch,
    commit_batch_transaction,
    run_periodic_passive_checkpoint,
    run_wal_checkpoint,
    run_worker_flush_loop,
)
from onelife_server.persistence.sqlite_schema import (
    _START_READY_TIMEOUT_SEC,  # pyright: ignore[reportPrivateUsage]
    AppendEvent,
    ChunkCoord,
    FlushStats,
    PropertyClaimRow,
    WriterHealth,
    commit_tutorial_completions,
    load_initial_world_state,
    open_readonly_connection,
    open_wal_connection,
    query_chunk_with_retry,
    query_tutorial_completed_with_retry,
)

__all__ = [
    "AppendEvent",
    "ChunkCoord",
    "FlushStats",
    "PersistenceWorker",
    "PropertyClaimRow",
    "WriterHealth",
]


class PersistenceWorker:
    """Dedicated OS thread owning the sole writable SQLite WAL connection."""

    def __init__(
        self,
        db_path: Path,
        *,
        append_capacity: int = 4096,
        append_high_watermark: int = 3584,
        flush_interval_sec: float = 0.2,
        checkpoint_every_batches: int = 25,
        eager_load_chunks: bool = True,
    ) -> None:
        self._db_path = db_path
        self._append_capacity = append_capacity
        self._append_high_watermark = append_high_watermark
        self._flush_interval_sec = flush_interval_sec
        self._checkpoint_every_batches = max(1, checkpoint_every_batches)
        self._eager_load_chunks = eager_load_chunks
        self._log = get_logger("persistence")

        self._dirty_lock = threading.Lock()
        self._dirty_chunks: dict[ChunkCoord, bytes] = {}
        self._inflight_chunks: dict[ChunkCoord, bytes] = {}
        self._dirty_metadata: dict[int, str] = {}
        self._dirty_curses: dict[tuple[str, str], bool] = {}
        self._dirty_world_meta: dict[str, str] = {}
        self._dirty_property_claims: dict[tuple[int, int], PropertyClaimRow | None] = {}
        self._dirty_tutorials: dict[str, float] = {}
        self._completed_tutorials: set[str] = set()
        self._initial_metadata: dict[int, str] = {}
        self._initial_curses: list[tuple[str, str]] = []
        self._initial_world_meta: dict[str, str] = {}
        self._initial_property_claims: list[PropertyClaimRow] = []

        self._append_lock = threading.Lock()
        self._append_queue: deque[AppendEvent] = deque()

        self._state_lock = threading.Lock()
        self._health: WriterHealth = WriterHealth.STARTING

        self._wake_event, self._ready_event = threading.Event(), threading.Event()
        self._stop_requested = self._started = False
        self._thread: threading.Thread | None = None
        self._startup_error: BaseException | None = None
        self._fatal_error: BaseException | None = None
        self._initial_chunks: dict[ChunkCoord, bytes] = {}

        self._ro_lock = threading.Lock()
        self._ro_conn: sqlite3.Connection | None = None

        self._stats_lock = threading.Lock()
        self._batches_committed = self._chunks_written = 0
        self._events_written = self._checkpoint_runs = 0
        self._clean_shutdown = False

    @property
    def health(self) -> WriterHealth:
        with self._state_lock:
            return self._health

    @property
    def fatal_error(self) -> BaseException | None:
        with self._state_lock:
            return self._fatal_error

    @property
    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _require_healthy_for_write(self, operation: str) -> None:
        with self._state_lock:
            health = self._health
            fatal = self._fatal_error
        if health == WriterHealth.FAILED:
            raise RuntimeError(f"PersistenceWorker is FAILED during {operation}") from fatal
        if health != WriterHealth.HEALTHY:
            raise RuntimeError(f"PersistenceWorker is {health.value}; rejecting {operation}")

    def start(self) -> dict[ChunkCoord, bytes]:
        """Start the dedicated OS thread, initialize SQLite WAL, and return persisted chunks."""
        if self._started:
            raise RuntimeError("PersistenceWorker already started")
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._state_lock:
            self._health = WriterHealth.STARTING
            self._startup_error = None
            self._fatal_error = None
        with self._stats_lock:
            self._clean_shutdown = False
        self._stop_requested = False
        self._ready_event.clear()
        self._thread = threading.Thread(target=self._worker_main, name="onelife-sqlite-writer")
        self._thread.start()
        if not self._ready_event.wait(timeout=_START_READY_TIMEOUT_SEC):
            with self._state_lock:
                self._health = WriterHealth.FAILED
            with self._append_lock:
                self._stop_requested = True
            self._wake_event.set()
            raise TimeoutError(
                f"SQLite writer thread did not become ready within {_START_READY_TIMEOUT_SEC}s"
            )
        if self._startup_error is not None:
            self._thread.join(timeout=5.0)
            raise RuntimeError("SQLite writer failed to start") from self._startup_error
        self._started = True
        return dict(self._initial_chunks)

    def load_advanced_state(self) -> tuple[dict[int, str], list[tuple[str, str]]]:
        """Return persisted `(metadata_texts, [(target_key, giver_key), ...])` loaded at startup."""
        return dict(self._initial_metadata), list(self._initial_curses)

    def _reset_ro_conn_unlocked(self) -> None:
        if self._ro_conn is not None:
            try:
                self._ro_conn.close()
            finally:
                self._ro_conn = None

    def _close_ro_conn(self) -> None:
        with self._ro_lock:
            self._reset_ro_conn_unlocked()

    def _get_ro_conn(self) -> sqlite3.Connection:
        if self._ro_conn is None:
            self._ro_conn = open_readonly_connection(self._db_path)
        return self._ro_conn

    def load_chunk_on_demand(self, coord: ChunkCoord) -> bytes | None:
        """Read a single persisted chunk from pending/inflight buffers or SQLite on demand."""
        with self._dirty_lock:
            if coord in self._dirty_chunks:
                return self._dirty_chunks[coord]
            if coord in self._inflight_chunks:
                return self._inflight_chunks[coord]
        if not self._db_path.exists():
            return None
        with self._ro_lock:
            return query_chunk_with_retry(
                coord, get_conn=self._get_ro_conn, reset_conn=self._reset_ro_conn_unlocked
            )

    def _enqueue_dirty(self, operation: str, mutator: Callable[[], None]) -> None:
        self._require_healthy_for_write(operation)
        with self._dirty_lock:
            if self._stop_requested:
                raise RuntimeError(f"PersistenceWorker is stopping; rejecting {operation}")
            mutator()
        self._wake_event.set()

    def enqueue_metadata_text(self, metadata_id: int, text: str) -> None:
        self._enqueue_dirty(
            "enqueue_metadata_text", lambda: self._dirty_metadata.__setitem__(metadata_id, text)
        )

    def load_world_meta(self) -> dict[str, str]:
        return dict(self._initial_world_meta)

    def enqueue_world_meta(self, key: str, value: str) -> None:
        self._enqueue_dirty(
            "enqueue_world_meta", lambda: self._dirty_world_meta.__setitem__(key, value)
        )

    def enqueue_curse_change(self, target_key: str, giver_key: str, active: bool) -> None:
        self._enqueue_dirty(
            "enqueue_curse_change",
            lambda: self._dirty_curses.update({(target_key, giver_key): active}),
        )

    def load_property_claims(self) -> list[PropertyClaimRow]:
        return list(self._initial_property_claims)

    def enqueue_property_claim(self, row: PropertyClaimRow) -> None:
        self._enqueue_dirty(
            "enqueue_property_claim",
            lambda: self._dirty_property_claims.update({(row.x, row.y): row}),
        )

    def enqueue_property_claim_delete(self, x: int, y: int) -> None:
        self._enqueue_dirty(
            "enqueue_property_claim_delete",
            lambda: self._dirty_property_claims.update({(x, y): None}),
        )

    def enqueue_chunk_snapshot(self, coord: ChunkCoord, payload: bytes) -> None:
        self._enqueue_dirty(
            "enqueue_chunk_snapshot", lambda: self._dirty_chunks.__setitem__(coord, payload)
        )

    def is_tutorial_completed(self, account_key: str) -> bool:
        key = account_key.strip().lower()
        if not key:
            return False
        with self._dirty_lock:
            if key in self._completed_tutorials:
                return True
        if not self._db_path.exists():
            return False
        with self._ro_lock:
            found = query_tutorial_completed_with_retry(
                key, get_conn=self._get_ro_conn, reset_conn=self._reset_ro_conn_unlocked
            )
        if found:
            with self._dirty_lock:
                self._completed_tutorials.add(key)
        return found

    def enqueue_tutorial_completed(self, account_key: str) -> None:
        key = account_key.strip().lower()
        if not key:
            return
        now = time.time()

        def _mark() -> None:
            self._completed_tutorials.add(key)
            self._dirty_tutorials[key] = now

        self._enqueue_dirty("enqueue_tutorial_completed", _mark)

    def can_accept_event(self) -> bool:
        if self.health != WriterHealth.HEALTHY:
            return False
        with self._append_lock:
            return (
                not self._stop_requested and len(self._append_queue) < self._append_high_watermark
            )

    def _try_append_event(self, event: AppendEvent, limit: int) -> bool:
        if self.health != WriterHealth.HEALTHY:
            return False
        with self._append_lock:
            if self._stop_requested or len(self._append_queue) >= limit:
                return False
            self._append_queue.append(event)
        self._wake_event.set()
        return True

    def try_enqueue_event(self, event: AppendEvent, *, respect_high_watermark: bool = True) -> bool:
        """Try to accept and enqueue an append-only event. Returns False if unhealthy/full."""
        limit = self._append_high_watermark if respect_high_watermark else self._append_capacity
        return self._try_append_event(event, limit)

    def enqueue_critical_event(self, event: AppendEvent) -> bool:
        """Enqueue a high-priority business event (life/relation/admin) up to hard cap 2x."""
        return self._try_append_event(event, self._append_capacity * 2)

    def enqueue_accepted_event(self, event: AppendEvent) -> None:
        """Enqueue an event already admitted at ingress; raises on unhealthy or hard cap."""
        self._require_healthy_for_write("enqueue_accepted_event")
        with self._append_lock:
            if self._stop_requested:
                raise RuntimeError("PersistenceWorker is stopping; cannot accept new event")
            if len(self._append_queue) >= self._append_capacity:
                raise OverflowError("Append event queue exceeded hard capacity")
            self._append_queue.append(event)
        self._wake_event.set()

    def pending_counts(self) -> tuple[int, int]:
        """Return (pending_dirty_state_count, append_events_count)."""
        with self._dirty_lock:
            dirty_n = (
                len(self._dirty_chunks.keys() | self._inflight_chunks.keys())
                + len(self._dirty_metadata)
                + len(self._dirty_curses)
                + len(self._dirty_world_meta)
                + len(self._dirty_property_claims)
                + len(self._dirty_tutorials)
            )
        with self._append_lock:
            append_n = len(self._append_queue)
        return dirty_n, append_n

    def get_stats(self) -> FlushStats:
        dirty_n, append_n = self.pending_counts()
        health = self.health
        with self._stats_lock:
            return FlushStats(
                batches_committed=self._batches_committed,
                chunks_written=self._chunks_written,
                events_written=self._events_written,
                checkpoint_runs=self._checkpoint_runs,
                remaining_dirty_chunks=dirty_n,
                remaining_append_events=append_n,
                clean_shutdown=self._clean_shutdown,
                health=health.value,
            )

    def shutdown_and_flush(self, timeout_sec: float = 10.0) -> FlushStats:
        """Signal shutdown, wake writer thread, and block until drained & WAL checkpointed."""
        # Close persistent read-only connection first so WAL TRUNCATE checkpoint is never blocked
        self._close_ro_conn()
        if self._thread is not None and self._started:
            with self._state_lock:
                if self._health == WriterHealth.HEALTHY:
                    self._health = WriterHealth.STOPPING
            with self._dirty_lock, self._append_lock:
                self._stop_requested = True
            self._wake_event.set()
            self._thread.join(timeout=timeout_sec)
            if self._thread.is_alive():
                dirty_n, append_n = self.pending_counts()
                self._log.error(
                    "sqlite_shutdown_timeout",
                    timeout_sec=timeout_sec,
                    remaining_dirty_chunks=dirty_n,
                    remaining_append_events=append_n,
                )
                with self._state_lock:
                    self._health = WriterHealth.FAILED
                self._started = False
                raise TimeoutError(
                    f"PersistenceWorker did not exit within {timeout_sec}s "
                    f"(remaining_dirty_chunks={dirty_n}, remaining_append_events={append_n})"
                )
            self._started = False

        with self._state_lock:
            fatal, health = self._fatal_error, self._health
        with self._stats_lock:
            clean = self._clean_shutdown

        if fatal is not None:
            raise RuntimeError(f"PersistenceWorker failed: {fatal}") from fatal
        if health == WriterHealth.FAILED:
            raise RuntimeError("PersistenceWorker is in FAILED state")
        if self._thread is not None and not clean:
            raise RuntimeError("PersistenceWorker did not complete a clean shutdown")
        return self.get_stats()

    def _open_connection(self) -> sqlite3.Connection:
        return open_wal_connection(self._db_path)

    def _is_stopping(self) -> bool:
        with self._append_lock:
            return self._stop_requested

    def _drain_pending(self) -> PendingBatch:
        with self._dirty_lock:
            chunks, self._dirty_chunks = self._dirty_chunks, {}
            self._inflight_chunks = chunks
            metas, self._dirty_metadata = self._dirty_metadata, {}
            curses, self._dirty_curses = self._dirty_curses, {}
            wmeta, self._dirty_world_meta = self._dirty_world_meta, {}
            pclaims, self._dirty_property_claims = self._dirty_property_claims, {}
        with self._append_lock:
            events = list(self._append_queue)
            self._append_queue.clear()
        return chunks, events, metas, curses, wmeta, pclaims

    def _flush_tutorials_and_clear(self, conn: sqlite3.Connection) -> None:
        with self._dirty_lock:
            pending_tutorials = dict(self._dirty_tutorials)
            self._inflight_chunks = {}
        if not pending_tutorials:
            return
        commit_tutorial_completions(conn, pending_tutorials)
        with self._dirty_lock:
            for key, ts in pending_tutorials.items():
                if self._dirty_tutorials.get(key) == ts:
                    self._dirty_tutorials.pop(key, None)

    def _commit_transaction(
        self,
        conn: sqlite3.Connection,
        chunks: dict[ChunkCoord, bytes],
        events: list[AppendEvent],
        metas: dict[int, str] | None = None,
        curses: dict[tuple[str, str], bool] | None = None,
        wmeta: dict[str, str] | None = None,
        pclaims: dict[tuple[int, int], PropertyClaimRow | None] | None = None,
    ) -> bool:
        if not any((chunks, events, metas, curses, wmeta, pclaims)):
            return False
        commit_batch_transaction(conn, chunks, events, metas, curses, wmeta, pclaims, log=self._log)
        with self._stats_lock:
            self._batches_committed += 1
            self._chunks_written += len(chunks)
            self._events_written += len(events)
            return self._batches_committed % self._checkpoint_every_batches == 0

    def _run_checkpoint(self, conn: sqlite3.Connection, mode: str) -> tuple[int, int, int]:
        """Execute PRAGMA wal_checkpoint and return (busy, log_frames, checkpointed)."""
        busy, log_frames, checkpointed = run_wal_checkpoint(conn, mode, log=self._log)
        with self._stats_lock:
            self._checkpoint_runs += 1
        return busy, log_frames, checkpointed

    def _commit_batch(
        self,
        conn: sqlite3.Connection,
        chunks: dict[ChunkCoord, bytes],
        events: list[AppendEvent],
        metas: dict[int, str] | None = None,
        curses: dict[tuple[str, str], bool] | None = None,
        wmeta: dict[str, str] | None = None,
        pclaims: dict[tuple[int, int], PropertyClaimRow | None] | None = None,
    ) -> None:
        should_ckpt = self._commit_transaction(conn, chunks, events, metas, curses, wmeta, pclaims)
        self._flush_tutorials_and_clear(conn)
        if should_ckpt:
            run_periodic_passive_checkpoint(
                conn, run_checkpoint_fn=self._run_checkpoint, log=self._log
            )

    def _worker_main(self) -> None:
        conn: sqlite3.Connection | None = None
        initialized = False
        try:
            conn = self._open_connection()
            init = load_initial_world_state(conn, eager_load_chunks=self._eager_load_chunks)
            self._initial_chunks = init.chunks
            self._initial_metadata = init.metadata
            self._initial_curses = init.curses
            self._initial_world_meta = init.world_meta
            self._initial_property_claims = init.property_claims
            with self._dirty_lock:
                self._completed_tutorials.update(init.completed_tutorials)
            with self._state_lock:
                self._health = WriterHealth.HEALTHY
            initialized = True
            self._ready_event.set()

            shutdown_err = run_worker_flush_loop(
                conn,
                wake_event=self._wake_event,
                flush_interval_sec=self._flush_interval_sec,
                is_stopping_fn=self._is_stopping,
                drain_pending_fn=self._drain_pending,
                commit_batch_fn=self._commit_batch,
                clear_inflight_fn=lambda: self._flush_tutorials_and_clear(conn),
                run_checkpoint_fn=self._run_checkpoint,
                log=self._log,
            )
            with self._state_lock:
                if shutdown_err is not None:
                    self._fatal_error = shutdown_err
                    self._health = WriterHealth.FAILED
                else:
                    self._health = WriterHealth.STOPPED
            with self._stats_lock:
                self._clean_shutdown = shutdown_err is None
        except BaseException as exc:  # pragma: no cover - defensive boundary
            with self._state_lock:
                if not initialized:
                    self._startup_error = exc
                self._fatal_error = exc
                self._health = WriterHealth.FAILED
            with self._stats_lock:
                self._clean_shutdown = False
            self._ready_event.set()
            self._log.error("sqlite_writer_fatal_error", initialized=initialized, error=str(exc))
        finally:
            if conn is not None:
                conn.close()
