"""SQLite WAL schema, data models, connection helpers, and initial state loader."""

from __future__ import annotations

import sqlite3
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

import msgspec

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
    owner_ancestor_ids_json: str = "[]"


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


@dataclass(frozen=True)
class InitialWorldState:
    """Persisted world state snapshot loaded during PersistenceWorker startup."""

    chunks: dict[ChunkCoord, bytes]
    metadata: dict[int, str]
    curses: list[tuple[str, str]]
    world_meta: dict[str, str]
    property_claims: list[PropertyClaimRow]
    completed_tutorials: set[str] = field(default_factory=set)


def open_readonly_connection(db_path: Path) -> sqlite3.Connection:
    """Open a read-only SQLite connection preserving Windows drive colons in file URIs."""
    quoted = urllib.parse.quote(db_path.resolve().as_posix(), safe="/:")
    conn = sqlite3.connect(
        f"file:{quoted}?mode=ro",
        uri=True,
        timeout=5.0,
        check_same_thread=False,
    )
    conn.execute("PRAGMA query_only=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def open_wal_connection(db_path: Path) -> sqlite3.Connection:
    """Open the sole writable SQLite WAL connection and ensure schema DDL is initialized."""
    conn = sqlite3.connect(db_path, timeout=5.0)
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
                owner_ancestor_ids_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY (x, y)
            );
            CREATE TABLE IF NOT EXISTS tutorial_completions (
                account_key TEXT PRIMARY KEY,
                completed_at REAL NOT NULL
            );
            """
        )
        pc_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(property_claims)").fetchall()}
        if "owner_ancestor_ids_json" not in pc_cols:
            conn.execute(
                "ALTER TABLE property_claims "
                "ADD COLUMN owner_ancestor_ids_json TEXT NOT NULL DEFAULT '[]'"
            )
        if current_uv < _SCHEMA_USER_VERSION:
            conn.execute(f"PRAGMA user_version={_SCHEMA_USER_VERSION};")
        conn.commit()
        return conn
    except BaseException:
        conn.close()
        raise


def load_initial_world_state(
    conn: sqlite3.Connection,
    *,
    eager_load_chunks: bool,
) -> InitialWorldState:
    """Load persisted chunks, metadata, curses, world_meta, and property_claims on startup."""
    if eager_load_chunks:
        rows = conn.execute("SELECT cx, cy, payload FROM chunks").fetchall()
    else:
        rows = conn.execute(
            "SELECT cx, cy, payload FROM chunks WHERE cx BETWEEN -1 AND 1 AND cy BETWEEN -1 AND 1"
        ).fetchall()
    initial_chunks = {(int(cx), int(cy)): bytes(payload) for cx, cy, payload in rows}
    m_rows = conn.execute("SELECT metadata_id, text FROM metadata_texts").fetchall()
    initial_metadata = {int(mid): str(txt) for mid, txt in m_rows}
    c_rows = conn.execute("SELECT target_key, giver_key FROM soul_curses").fetchall()
    initial_curses = [(str(tk), str(gk)) for tk, gk in c_rows]
    wm_rows = conn.execute("SELECT key, value FROM world_meta").fetchall()
    initial_world_meta = {str(k): str(v) for k, v in wm_rows}
    pc_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(property_claims)").fetchall()}
    has_anc_col = "owner_ancestor_ids_json" in pc_cols
    if has_anc_col:
        pc_rows = conn.execute(
            "SELECT x, y, owner_account_id, owner_entity_id, owner_lineage_id, "
            "owner_name, trusted_accounts, trusted_entities, created_ms, expires_ms, "
            "owner_ancestor_ids_json FROM property_claims"
        ).fetchall()
    else:
        pc_rows = conn.execute(
            "SELECT x, y, owner_account_id, owner_entity_id, owner_lineage_id, "
            "owner_name, trusted_accounts, trusted_entities, created_ms, expires_ms, "
            "'[]' FROM property_claims"
        ).fetchall()
    initial_property_claims = [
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
            owner_ancestor_ids_json=str(r[10]),
        )
        for r in pc_rows
    ]
    tc_rows = conn.execute("SELECT account_key FROM tutorial_completions").fetchall()
    initial_tutorials = {str(r[0]).strip().lower() for r in tc_rows if str(r[0]).strip()}
    return InitialWorldState(
        chunks=initial_chunks,
        metadata=initial_metadata,
        curses=initial_curses,
        world_meta=initial_world_meta,
        property_claims=initial_property_claims,
        completed_tutorials=initial_tutorials,
    )


def query_chunk_with_retry(
    coord: ChunkCoord,
    *,
    get_conn: Callable[[], sqlite3.Connection],
    reset_conn: Callable[[], None],
) -> bytes | None:
    """Query a single chunk payload via read-only connection with 1 reconnect retry."""
    for attempt in range(2):
        try:
            row = (
                get_conn()
                .execute(
                    "SELECT payload FROM chunks WHERE cx = ? AND cy = ?",
                    (coord[0], coord[1]),
                )
                .fetchone()
            )
            return bytes(row[0]) if row is not None else None
        except sqlite3.Error:
            reset_conn()
            if attempt == 1:
                raise
    return None


def commit_tutorial_completions(
    conn: sqlite3.Connection,
    rows: dict[str, float],
) -> None:
    """Persist tutorial completion timestamps with exponential retry on transient lock/busy."""
    if not rows:
        return
    items = list(rows.items())
    for attempt in range(_COMMIT_MAX_RETRIES):
        started = False
        try:
            conn.execute("BEGIN IMMEDIATE")
            started = True
            conn.executemany(
                "INSERT OR REPLACE INTO tutorial_completions(account_key, completed_at) "
                "VALUES (?, ?)",
                items,
            )
            conn.execute("COMMIT")
            return
        except sqlite3.OperationalError as exc:
            if started and getattr(conn, "in_transaction", True):
                conn.execute("ROLLBACK")
            msg = str(exc).lower()
            if ("locked" in msg or "busy" in msg) and attempt + 1 < _COMMIT_MAX_RETRIES:
                time.sleep(min(0.5, 0.05 * (2**attempt)))
                continue
            raise
        except BaseException:
            if started and getattr(conn, "in_transaction", True):
                conn.execute("ROLLBACK")
            raise


def query_tutorial_completed_with_retry(
    account_key: str,
    *,
    get_conn: Callable[[], sqlite3.Connection],
    reset_conn: Callable[[], None],
) -> bool:
    """Check if account_key exists in tutorial_completions via read-only connection."""
    for attempt in range(2):
        try:
            row = (
                get_conn()
                .execute(
                    "SELECT 1 FROM tutorial_completions WHERE account_key = ? LIMIT 1",
                    (account_key,),
                )
                .fetchone()
            )
            return row is not None
        except sqlite3.Error:
            reset_conn()
            if attempt == 1:
                raise
    return False
