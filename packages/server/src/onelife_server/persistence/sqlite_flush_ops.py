"""SQLite WAL batch transaction commit, checkpoint, and worker loop operations."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable

import structlog

from onelife_server.persistence.sqlite_schema import (
    _ALLOWED_CHECKPOINT_MODES,  # pyright: ignore[reportPrivateUsage]
    _COMMIT_MAX_RETRIES,  # pyright: ignore[reportPrivateUsage]
    _SHUTDOWN_CKPT_RETRY_INTERVAL_SEC,  # pyright: ignore[reportPrivateUsage]
    _SHUTDOWN_CKPT_RETRY_TIMEOUT_SEC,  # pyright: ignore[reportPrivateUsage]
    AppendEvent,
    ChunkCoord,
    PropertyClaimRow,
)

RunCheckpointFn = Callable[[sqlite3.Connection, str], tuple[int, int, int]]
PendingBatch = tuple[
    dict[ChunkCoord, bytes],
    list[AppendEvent],
    dict[int, str],
    dict[tuple[str, str], bool],
    dict[str, str],
    dict[tuple[int, int], PropertyClaimRow | None],
]
DrainPendingFn = Callable[[], PendingBatch]
CommitBatchFn = Callable[
    [
        sqlite3.Connection,
        dict[ChunkCoord, bytes],
        list[AppendEvent],
        dict[int, str] | None,
        dict[tuple[str, str], bool] | None,
        dict[str, str] | None,
        dict[tuple[int, int], PropertyClaimRow | None] | None,
    ],
    None,
]


def commit_batch_transaction(
    conn: sqlite3.Connection,
    chunks: dict[ChunkCoord, bytes],
    events: list[AppendEvent],
    metas: dict[int, str] | None,
    curses: dict[tuple[str, str], bool] | None,
    wmeta: dict[str, str] | None,
    pclaims: dict[tuple[int, int], PropertyClaimRow | None] | None,
    *,
    log: structlog.BoundLogger,
) -> None:
    """Commit one batch transaction with exponential retry on transient SQLite lock/busy errors."""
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
                        "INSERT INTO append_events(event_type, ts_ms, payload) VALUES (?, ?, ?)",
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
                            row.owner_ancestor_ids_json,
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
                                trusted_entities, created_ms, expires_ms,
                                owner_ancestor_ids_json
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(x, y) DO UPDATE SET
                                owner_account_id = excluded.owner_account_id,
                                owner_entity_id = excluded.owner_entity_id,
                                owner_lineage_id = excluded.owner_lineage_id,
                                owner_name = excluded.owner_name,
                                trusted_accounts = excluded.trusted_accounts,
                                trusted_entities = excluded.trusted_entities,
                                created_ms = excluded.created_ms,
                                expires_ms = excluded.expires_ms,
                                owner_ancestor_ids_json = excluded.owner_ancestor_ids_json
                            """,
                            upserts,
                        )
                    if deletes:
                        conn.executemany(
                            "DELETE FROM property_claims WHERE x = ? AND y = ?",
                            deletes,
                        )
            return
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            is_transient = "locked" in msg or "busy" in msg
            if is_transient and attempt + 1 < _COMMIT_MAX_RETRIES:
                backoff = min(0.5, 0.05 * (2**attempt))
                log.warning(
                    "sqlite_transaction_retry",
                    attempt=attempt + 1,
                    backoff_sec=backoff,
                    error=str(exc),
                )
                time.sleep(backoff)
                continue
            log.error(
                "sqlite_transaction_failed",
                dirty_chunks=len(chunks),
                append_events=len(events),
                error=str(exc),
            )
            raise
        except BaseException as exc:
            log.error(
                "sqlite_transaction_failed",
                dirty_chunks=len(chunks),
                append_events=len(events),
                error=str(exc),
            )
            raise


def run_wal_checkpoint(
    conn: sqlite3.Connection,
    mode: str,
    *,
    log: structlog.BoundLogger,
) -> tuple[int, int, int]:
    """Execute PRAGMA wal_checkpoint and return (busy, log_frames, checkpointed)."""
    if mode not in _ALLOWED_CHECKPOINT_MODES:
        raise ValueError(f"Unsupported SQLite checkpoint mode: {mode!r}")
    try:
        row = conn.execute(f"PRAGMA wal_checkpoint({mode});").fetchone()
    except BaseException as exc:
        log.error("sqlite_checkpoint_failed", mode=mode, error=str(exc))
        raise
    if row is None or len(row) < 3:
        raise RuntimeError(f"Unexpected wal_checkpoint({mode}) result: {row!r}")
    busy, log_frames, checkpointed = int(row[0]), int(row[1]), int(row[2])
    if busy != 0:
        log.warning(
            "sqlite_checkpoint_busy",
            mode=mode,
            busy=busy,
            log_frames=log_frames,
            checkpointed=checkpointed,
        )
    return busy, log_frames, checkpointed


def run_periodic_passive_checkpoint(
    conn: sqlite3.Connection,
    *,
    run_checkpoint_fn: RunCheckpointFn,
    log: structlog.BoundLogger,
) -> None:
    """Run a best-effort PASSIVE WAL checkpoint, deferring transient lock/busy errors."""
    try:
        run_checkpoint_fn(conn, "PASSIVE")
    except sqlite3.OperationalError as exc:
        msg = str(exc).lower()
        if "locked" in msg or "busy" in msg:
            log.warning("sqlite_periodic_checkpoint_deferred", error=str(exc))
        else:
            raise


def run_worker_flush_loop(
    conn: sqlite3.Connection,
    *,
    wake_event: threading.Event,
    flush_interval_sec: float,
    is_stopping_fn: Callable[[], bool],
    drain_pending_fn: DrainPendingFn,
    commit_batch_fn: CommitBatchFn,
    clear_inflight_fn: Callable[[], None],
    run_checkpoint_fn: RunCheckpointFn,
    log: structlog.BoundLogger,
) -> RuntimeError | None:
    """Run the writer flush loop until stop is requested, then drain and TRUNCATE checkpoint."""
    while True:
        wake_event.wait(timeout=flush_interval_sec)
        wake_event.clear()

        batch = drain_pending_fn()
        if any(batch):
            commit_batch_fn(conn, *batch)
        else:
            clear_inflight_fn()

        if is_stopping_fn():
            while True:
                rem = drain_pending_fn()
                if not any(rem):
                    clear_inflight_fn()
                    break
                commit_batch_fn(conn, *rem)

            ckpt_deadline = time.monotonic() + _SHUTDOWN_CKPT_RETRY_TIMEOUT_SEC
            busy, log_frames, checkpointed = 1, -1, -1
            while True:
                try:
                    busy, log_frames, checkpointed = run_checkpoint_fn(conn, "TRUNCATE")
                except sqlite3.OperationalError as exc:
                    msg = str(exc).lower()
                    if ("locked" in msg or "busy" in msg) and time.monotonic() < ckpt_deadline:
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

            if busy != 0 or log_frames < 0 or checkpointed < 0 or log_frames != checkpointed:
                log.error(
                    "sqlite_shutdown_checkpoint_busy",
                    busy=busy,
                    log_frames=log_frames,
                    checkpointed=checkpointed,
                )
                return RuntimeError(
                    f"WAL truncate checkpoint incomplete: busy={busy}, "
                    f"log={log_frames}, checkpointed={checkpointed}"
                )
            return None
