"""Single-Writer SQLite WAL Persistence Worker on a dedicated OS thread."""

from __future__ import annotations

import sqlite3
import threading
import time
import urllib.parse
from collections import deque
from enum import StrEnum
from pathlib import Path

import msgspec

from onelife_server.observability.logging import get_logger

ChunkCoord = tuple[int, int]

_SCHEMA_USER_VERSION: int = 1
_ALLOWED_CHECKPOINT_MODES: frozenset[str] = frozenset({"PASSIVE", "FULL", "RESTART", "TRUNCATE"})
_COMMIT_MAX_RETRIES: int = 5
_SHUTDOWN_CKPT_RETRY_TIMEOUT_SEC: float = 3.0
_SHUTDOWN_CKPT_RETRY_INTERVAL_SEC: float = 0.2
_START_READY_TIMEOUT_SEC: float = 30.0


class WriterHealth(StrEnum):
    """Lifecycle and health state of the dedicated SQLite PersistenceWorker."""

    STARTING = "starting"
    HEALTHY = "healthy"
    STOPPING = "stopping"
    FAILED = "failed"
    STOPPED = "stopped"


class AppendEvent(msgspec.Struct, frozen=True):
    """Immutable append-only audit/world event queued for durable WAL commit."""

    event_type: str
    ts_ms: int
    payload: bytes


class PropertyClaimRow(msgspec.Struct, frozen=True):
    """Persisted property fence/gate/box ownership row in `property_claims`."""

    x: int
    y: int
    owner_account_id: str
    owner_entity_id: int
    owner_lineage_id: int
    owner_name: str = ""
    trusted_accounts_json: str = "[]"
    trusted_entities_json: str = "[]"
    created_ms: int = 0
    expires_ms: int = 0


class FlushStats(msgspec.Struct, frozen=True):
    """Persistence diagnostics and shutdown flush summary."""

    batches_committed: int
    chunks_written: int
    events_written: int
    checkpoint_runs: int
    remaining_dirty_chunks: int
    remaining_append_events: int
    clean_shutdown: bool
    health: str = "stopped"


class PersistenceWorker:
    """Dedicated OS thread owning the sole writable SQLite WAL connection.

    Dual-model persistence isolation:
    1. Chunk state (Latest-State-Wins): `enqueue_chunk_snapshot()` stores immutable
       serialized chunk bytes in a short-lock coalescing dict and wakes the writer.
    2. Append-only events: `try_enqueue_event()` / `enqueue_accepted_event()` use a
       bounded deque with ingress Admission Control (`can_accept_event()`); accepted
       events are never silently dropped and are fully drained on shutdown.
    """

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
        self._initial_metadata: dict[int, str] = {}
        self._initial_curses: list[tuple[str, str]] = []
        self._initial_world_meta: dict[str, str] = {}
        self._initial_property_claims: list[PropertyClaimRow] = []

        self._append_lock = threading.Lock()
        self._append_queue: deque[AppendEvent] = deque()

        self._state_lock = threading.Lock()
        self._health: WriterHealth = WriterHealth.STARTING

        self._wake_event = threading.Event()
        self._ready_event = threading.Event()
        self._stop_requested = False
        self._started = False
        self._thread: threading.Thread | None = None
        self._startup_error: BaseException | None = None
        self._fatal_error: BaseException | None = None
        self._initial_chunks: dict[ChunkCoord, bytes] = {}

        self._ro_lock = threading.Lock()
        self._ro_conn: sqlite3.Connection | None = None

        self._stats_lock = threading.Lock()
        self._batches_committed = 0
        self._chunks_written = 0
        self._events_written = 0
        self._checkpoint_runs = 0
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
        self._thread = threading.Thread(
            target=self._worker_main,
            name="onelife-sqlite-writer",
            daemon=False,
        )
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

    def _close_ro_conn(self) -> None:
        with self._ro_lock:
            if self._ro_conn is not None:
                try:
                    self._ro_conn.close()
                finally:
                    self._ro_conn = None

    def _get_ro_conn(self) -> sqlite3.Connection:
        if self._ro_conn is None:
            quoted = urllib.parse.quote(self._db_path.resolve().as_posix(), safe="/:")
            conn = sqlite3.connect(
                f"file:{quoted}?mode=ro",
                uri=True,
                timeout=5.0,
                check_same_thread=False,
            )
            conn.execute("PRAGMA query_only=ON;")
            conn.execute("PRAGMA busy_timeout=5000;")
            self._ro_conn = conn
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
            for attempt in range(2):
                try:
                    conn = self._get_ro_conn()
                    row = conn.execute(
                        "SELECT payload FROM chunks WHERE cx = ? AND cy = ?",
                        (coord[0], coord[1]),
                    ).fetchone()
                    return bytes(row[0]) if row is not None else None
                except sqlite3.Error:
                    if self._ro_conn is not None:
                        try:
                            self._ro_conn.close()
                        finally:
                            self._ro_conn = None
                    if attempt == 1:
                        raise
        return None

    def enqueue_metadata_text(self, metadata_id: int, text: str) -> None:
        self._require_healthy_for_write("enqueue_metadata_text")
        with self._dirty_lock:
            self._dirty_metadata[metadata_id] = text
        self._wake_event.set()

    def load_world_meta(self) -> dict[str, str]:
        return dict(self._initial_world_meta)

    def enqueue_world_meta(self, key: str, value: str) -> None:
        self._require_healthy_for_write("enqueue_world_meta")
        with self._dirty_lock:
            self._dirty_world_meta[key] = value
        self._wake_event.set()

    def enqueue_curse_change(self, target_key: str, giver_key: str, active: bool) -> None:
        self._require_healthy_for_write("enqueue_curse_change")
        with self._dirty_lock:
            self._dirty_curses[(target_key, giver_key)] = active
        self._wake_event.set()

    def load_property_claims(self) -> list[PropertyClaimRow]:
        """Return persisted property claim rows loaded at startup."""
        return list(self._initial_property_claims)

    def enqueue_property_claim(self, row: PropertyClaimRow) -> None:
        self._require_healthy_for_write("enqueue_property_claim")
        with self._dirty_lock:
            self._dirty_property_claims[(row.x, row.y)] = row
        self._wake_event.set()

    def enqueue_property_claim_delete(self, x: int, y: int) -> None:
        self._require_healthy_for_write("enqueue_property_claim_delete")
        with self._dirty_lock:
            self._dirty_property_claims[(x, y)] = None
        self._wake_event.set()

    def enqueue_chunk_snapshot(self, coord: ChunkCoord, payload: bytes) -> None:
        """Coalesce latest immutable chunk snapshot bytes without blocking the Tick loop."""
        self._require_healthy_for_write("enqueue_chunk_snapshot")
        with self._dirty_lock:
            self._dirty_chunks[coord] = payload
        self._wake_event.set()

    def can_accept_event(self) -> bool:
        """Ingress Admission Control predicate against writer health and high watermark."""
        if self.health != WriterHealth.HEALTHY:
            return False
        with self._append_lock:
            return (
                not self._stop_requested and len(self._append_queue) < self._append_high_watermark
            )

    def try_enqueue_event(self, event: AppendEvent, *, respect_high_watermark: bool = True) -> bool:
        """Try to accept and enqueue an append-only event. Returns False if unhealthy/full."""
        if self.health != WriterHealth.HEALTHY:
            return False
        limit = self._append_high_watermark if respect_high_watermark else self._append_capacity
        with self._append_lock:
            if self._stop_requested or len(self._append_queue) >= limit:
                return False
            self._append_queue.append(event)
        self._wake_event.set()
        return True

    def enqueue_critical_event(self, event: AppendEvent) -> bool:
        """Enqueue a high-priority business event (life/relation/admin) up to hard cap 2x."""
        if self.health != WriterHealth.HEALTHY:
            return False
        hard_limit = self._append_capacity * 2
        with self._append_lock:
            if self._stop_requested or len(self._append_queue) >= hard_limit:
                return False
            self._append_queue.append(event)
        self._wake_event.set()
        return True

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
        """Signal shutdown, wake writer thread, and block until drained & WAL checkpointed.

        Must be called via `await anyio.to_thread.run_sync(...)` when invoked from AnyIO.
        Raises RuntimeError if the writer failed at runtime or did not cleanly checkpoint.
        """
        # Close persistent read-only connection first so WAL TRUNCATE checkpoint is never blocked
        self._close_ro_conn()
        if self._thread is not None and self._started:
            with self._state_lock:
                if self._health == WriterHealth.HEALTHY:
                    self._health = WriterHealth.STOPPING
            with self._append_lock:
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
            fatal = self._fatal_error
            health = self._health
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
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        try:
            mode_row = conn.execute("PRAGMA journal_mode=WAL;").fetchone()
            if mode_row is None or str(mode_row[0]).lower() != "wal":
                raise RuntimeError(f"Failed to enable SQLite WAL mode: got {mode_row!r}")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA journal_size_limit=67108864;")
            conn.execute("PRAGMA foreign_keys=ON;")

            uv_row = conn.execute("PRAGMA user_version;").fetchone()
            current_uv = int(uv_row[0]) if uv_row is not None else 0
            if current_uv > _SCHEMA_USER_VERSION:
                raise RuntimeError(
                    f"Unsupported SQLite schema user_version={current_uv} > {_SCHEMA_USER_VERSION}"
                )

            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS chunks (
                    cx INTEGER NOT NULL,
                    cy INTEGER NOT NULL,
                    payload BLOB NOT NULL,
                    updated_ms INTEGER NOT NULL,
                    PRIMARY KEY (cx, cy)
                );
                CREATE TABLE IF NOT EXISTS append_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    ts_ms INTEGER NOT NULL,
                    payload BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_append_events_type_seq
                    ON append_events(event_type, seq DESC);
                CREATE TABLE IF NOT EXISTS world_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS metadata_texts (
                    metadata_id INTEGER PRIMARY KEY,
                    text TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS soul_curses (
                    target_key TEXT NOT NULL,
                    giver_key TEXT NOT NULL,
                    PRIMARY KEY (target_key, giver_key)
                );
                CREATE TABLE IF NOT EXISTS property_claims (
                    x INTEGER NOT NULL,
                    y INTEGER NOT NULL,
                    owner_account_id TEXT NOT NULL,
                    owner_entity_id INTEGER NOT NULL,
                    owner_lineage_id INTEGER NOT NULL,
                    owner_name TEXT NOT NULL DEFAULT '',
                    trusted_accounts TEXT NOT NULL DEFAULT '[]',
                    trusted_entities TEXT NOT NULL DEFAULT '[]',
                    created_ms INTEGER NOT NULL DEFAULT 0,
                    expires_ms INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (x, y)
                );
                """
            )
            if current_uv < _SCHEMA_USER_VERSION:
                conn.execute(f"PRAGMA user_version={_SCHEMA_USER_VERSION};")
            conn.commit()
            return conn
        except BaseException:
            conn.close()
            raise

    def _drain_pending(
        self,
    ) -> tuple[
        dict[ChunkCoord, bytes],
        list[AppendEvent],
        dict[int, str],
        dict[tuple[str, str], bool],
        dict[str, str],
        dict[tuple[int, int], PropertyClaimRow | None],
    ]:
        with self._dirty_lock:
            chunks = self._dirty_chunks
            self._dirty_chunks = {}
            self._inflight_chunks = chunks
            metas = self._dirty_metadata
            self._dirty_metadata = {}
            curses = self._dirty_curses
            self._dirty_curses = {}
            wmeta = self._dirty_world_meta
            self._dirty_world_meta = {}
            pclaims = self._dirty_property_claims
            self._dirty_property_claims = {}
        with self._append_lock:
            events = list(self._append_queue)
            self._append_queue.clear()
        return chunks, events, metas, curses, wmeta, pclaims

    def _clear_inflight_chunks(self) -> None:
        with self._dirty_lock:
            self._inflight_chunks = {}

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
        """Commit one batch transaction. Returns True if periodic PASSIVE checkpoint is due."""
        if not chunks and not events and not metas and not curses and not wmeta and not pclaims:
            return False
        now_ms = int(time.time() * 1000)

        for attempt in range(_COMMIT_MAX_RETRIES):
            try:
                with conn:
                    if chunks:
                        conn.executemany(
                            """
                            INSERT INTO chunks(cx, cy, payload, updated_ms)
                            VALUES (?, ?, ?, ?)
                            ON CONFLICT(cx, cy) DO UPDATE SET
                                payload = excluded.payload,
                                updated_ms = excluded.updated_ms
                            """,
                            [(cx, cy, payload, now_ms) for (cx, cy), payload in chunks.items()],
                        )
                    if events:
                        conn.executemany(
                            "INSERT INTO append_events(event_type, ts_ms, payload) "
                            "VALUES (?, ?, ?)",
                            [(ev.event_type, ev.ts_ms, ev.payload) for ev in events],
                        )
                    if metas:
                        conn.executemany(
                            "INSERT INTO metadata_texts(metadata_id, text) VALUES (?, ?) "
                            "ON CONFLICT(metadata_id) DO UPDATE SET text = excluded.text",
                            list(metas.items()),
                        )
                    if curses:
                        adds = [(tk, gk) for (tk, gk), act in curses.items() if act]
                        dels = [(tk, gk) for (tk, gk), act in curses.items() if not act]
                        if adds:
                            conn.executemany(
                                "INSERT OR IGNORE INTO soul_curses(target_key, giver_key) "
                                "VALUES (?, ?)",
                                adds,
                            )
                        if dels:
                            conn.executemany(
                                "DELETE FROM soul_curses WHERE target_key = ? AND giver_key = ?",
                                dels,
                            )
                    if wmeta:
                        conn.executemany(
                            "INSERT INTO world_meta(key, value) VALUES (?, ?) "
                            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            list(wmeta.items()),
                        )
                    if pclaims:
                        upserts = [
                            (
                                row.x,
                                row.y,
                                row.owner_account_id,
                                row.owner_entity_id,
                                row.owner_lineage_id,
                                row.owner_name,
                                row.trusted_accounts_json,
                                row.trusted_entities_json,
                                row.created_ms,
                                row.expires_ms,
                            )
                            for row in pclaims.values()
                            if row is not None
                        ]
                        deletes = [coord for coord, row in pclaims.items() if row is None]
                        if upserts:
                            conn.executemany(
                                """
                                INSERT INTO property_claims(
                                    x, y, owner_account_id, owner_entity_id,
                                    owner_lineage_id, owner_name, trusted_accounts,
                                    trusted_entities, created_ms, expires_ms
                                )
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                ON CONFLICT(x, y) DO UPDATE SET
                                    owner_account_id = excluded.owner_account_id,
                                    owner_entity_id = excluded.owner_entity_id,
                                    owner_lineage_id = excluded.owner_lineage_id,
                                    owner_name = excluded.owner_name,
                                    trusted_accounts = excluded.trusted_accounts,
                                    trusted_entities = excluded.trusted_entities,
                                    created_ms = excluded.created_ms,
                                    expires_ms = excluded.expires_ms
                                """,
                                upserts,
                            )
                        if deletes:
                            conn.executemany(
                                "DELETE FROM property_claims WHERE x = ? AND y = ?",
                                deletes,
                            )
                break
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                is_transient = "locked" in msg or "busy" in msg
                if is_transient and attempt + 1 < _COMMIT_MAX_RETRIES:
                    backoff = min(0.5, 0.05 * (2**attempt))
                    self._log.warning(
                        "sqlite_transaction_retry",
                        attempt=attempt + 1,
                        backoff_sec=backoff,
                        error=str(exc),
                    )
                    time.sleep(backoff)
                    continue
                self._log.error(
                    "sqlite_transaction_failed",
                    dirty_chunks=len(chunks),
                    append_events=len(events),
                    error=str(exc),
                )
                raise
            except BaseException as exc:
                self._log.error(
                    "sqlite_transaction_failed",
                    dirty_chunks=len(chunks),
                    append_events=len(events),
                    error=str(exc),
                )
                raise

        with self._stats_lock:
            self._batches_committed += 1
            self._chunks_written += len(chunks)
            self._events_written += len(events)
            return self._batches_committed % self._checkpoint_every_batches == 0

    def _run_checkpoint(self, conn: sqlite3.Connection, mode: str) -> tuple[int, int, int]:
        """Execute PRAGMA wal_checkpoint and return (busy, log_frames, checkpointed)."""
        if mode not in _ALLOWED_CHECKPOINT_MODES:
            raise ValueError(f"Unsupported SQLite checkpoint mode: {mode!r}")
        try:
            row = conn.execute(f"PRAGMA wal_checkpoint({mode});").fetchone()
        except BaseException as exc:
            self._log.error("sqlite_checkpoint_failed", mode=mode, error=str(exc))
            raise
        if row is None or len(row) < 3:
            raise RuntimeError(f"Unexpected wal_checkpoint({mode}) result: {row!r}")
        busy, log_frames, checkpointed = int(row[0]), int(row[1]), int(row[2])
        if busy != 0:
            self._log.warning(
                "sqlite_checkpoint_busy",
                mode=mode,
                busy=busy,
                log_frames=log_frames,
                checkpointed=checkpointed,
            )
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
        self._clear_inflight_chunks()
        if should_ckpt:
            try:
                self._run_checkpoint(conn, "PASSIVE")
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if "locked" in msg or "busy" in msg:
                    self._log.warning("sqlite_periodic_checkpoint_deferred", error=str(exc))
                else:
                    raise

    def _worker_main(self) -> None:
        conn: sqlite3.Connection | None = None
        initialized = False
        try:
            conn = self._open_connection()
            if self._eager_load_chunks:
                rows = conn.execute("SELECT cx, cy, payload FROM chunks").fetchall()
            else:
                rows = conn.execute(
                    "SELECT cx, cy, payload FROM chunks "
                    "WHERE cx BETWEEN -1 AND 1 AND cy BETWEEN -1 AND 1"
                ).fetchall()
            self._initial_chunks = {(int(cx), int(cy)): bytes(payload) for cx, cy, payload in rows}
            m_rows = conn.execute("SELECT metadata_id, text FROM metadata_texts").fetchall()
            self._initial_metadata = {int(mid): str(txt) for mid, txt in m_rows}
            c_rows = conn.execute("SELECT target_key, giver_key FROM soul_curses").fetchall()
            self._initial_curses = [(str(tk), str(gk)) for tk, gk in c_rows]
            wm_rows = conn.execute("SELECT key, value FROM world_meta").fetchall()
            self._initial_world_meta = {str(k): str(v) for k, v in wm_rows}
            pc_rows = conn.execute(
                "SELECT x, y, owner_account_id, owner_entity_id, owner_lineage_id, "
                "owner_name, trusted_accounts, trusted_entities, created_ms, expires_ms "
                "FROM property_claims"
            ).fetchall()
            self._initial_property_claims = [
                PropertyClaimRow(
                    x=int(r[0]),
                    y=int(r[1]),
                    owner_account_id=str(r[2]),
                    owner_entity_id=int(r[3]),
                    owner_lineage_id=int(r[4]),
                    owner_name=str(r[5]),
                    trusted_accounts_json=str(r[6]),
                    trusted_entities_json=str(r[7]),
                    created_ms=int(r[8]),
                    expires_ms=int(r[9]),
                )
                for r in pc_rows
            ]
            with self._state_lock:
                self._health = WriterHealth.HEALTHY
            initialized = True
            self._ready_event.set()

            while True:
                self._wake_event.wait(timeout=self._flush_interval_sec)
                self._wake_event.clear()

                chunks, events, metas, curses, wmeta, pclaims = self._drain_pending()
                if chunks or events or metas or curses or wmeta or pclaims:
                    self._commit_batch(conn, chunks, events, metas, curses, wmeta, pclaims)
                else:
                    self._clear_inflight_chunks()

                with self._append_lock:
                    stopping = self._stop_requested
                if stopping:
                    while True:
                        (
                            rem_chunks,
                            rem_events,
                            rem_metas,
                            rem_curses,
                            rem_wm,
                            rem_pc,
                        ) = self._drain_pending()
                        if (
                            not rem_chunks
                            and not rem_events
                            and not rem_metas
                            and not rem_curses
                            and not rem_wm
                            and not rem_pc
                        ):
                            self._clear_inflight_chunks()
                            break
                        self._commit_batch(
                            conn, rem_chunks, rem_events, rem_metas, rem_curses, rem_wm, rem_pc
                        )

                    ckpt_deadline = time.monotonic() + _SHUTDOWN_CKPT_RETRY_TIMEOUT_SEC
                    busy, log_frames, checkpointed = 1, -1, -1
                    while True:
                        try:
                            busy, log_frames, checkpointed = self._run_checkpoint(conn, "TRUNCATE")
                        except sqlite3.OperationalError as exc:
                            msg = str(exc).lower()
                            if (
                                "locked" in msg or "busy" in msg
                            ) and time.monotonic() < ckpt_deadline:
                                time.sleep(_SHUTDOWN_CKPT_RETRY_INTERVAL_SEC)
                                continue
                            raise
                        if (
                            busy == 0
                            and log_frames >= 0
                            and checkpointed >= 0
                            and log_frames == checkpointed
                        ):
                            break
                        if time.monotonic() >= ckpt_deadline:
                            break
                        time.sleep(_SHUTDOWN_CKPT_RETRY_INTERVAL_SEC)

                    if (
                        busy != 0
                        or log_frames < 0
                        or checkpointed < 0
                        or log_frames != checkpointed
                    ):
                        self._log.error(
                            "sqlite_shutdown_checkpoint_busy",
                            busy=busy,
                            log_frames=log_frames,
                            checkpointed=checkpointed,
                        )
                        with self._state_lock:
                            self._fatal_error = RuntimeError(
                                f"WAL truncate checkpoint incomplete: busy={busy}, "
                                f"log={log_frames}, checkpointed={checkpointed}"
                            )
                            self._health = WriterHealth.FAILED
                        with self._stats_lock:
                            self._clean_shutdown = False
                        break

                    with self._stats_lock:
                        self._clean_shutdown = True
                    with self._state_lock:
                        self._health = WriterHealth.STOPPED
                    break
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
