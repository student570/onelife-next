"""Phase B2 regression tests: tutorial gateway routing, 20Hz stepping & SQLite persistence."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import cast

import anyio
import pytest
import wsproto
import wsproto.events
from onelife_schema import (
    PROTOCOL_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    AuthLogin,
    AuthResult,
    SayChat,
    ServerMsg,
    ServerWorldBundle,
    WelcomeSnapshot,
    decode_server_msg,
    encode_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.persistence.sqlite_schema import (
    commit_tutorial_completions,
    open_wal_connection,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickEngine

_DATA_VER: int = 441


def _make_bundle() -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=_DATA_VER,
        source_commit="tutorial-b2-test",
        objects={},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )


def _make_engine(
    tmp_path: Path,
    bundle: ServerWorldBundle,
    *,
    persistence: PersistenceWorker | None = None,
    account_store: AccountStore | None = None,
    is_tutorial: bool = False,
    tutorial_map: str = "",
    name: str = "main",
) -> TickEngine:
    accounts = account_store or AccountStore(tmp_path / f"accounts_{name}.tsv")
    return TickEngine(
        world_bundle=bundle,
        account_store=accounts,
        persistence=persistence,
        is_tutorial=is_tutorial,
        tutorial_map=tutorial_map,
    )


def _make_gateway(
    bundle: ServerWorldBundle,
    main_engine: TickEngine,
    persistence: PersistenceWorker,
    factory: Callable[..., TickEngine],
) -> WSGateway:
    return WSGateway(
        host="127.0.0.1",
        port=0,
        expected_protocol_version=PROTOCOL_VERSION,
        expected_data_version=_DATA_VER,
        max_connections=16,
        handshake_timeout_sec=5.0,
        max_ws_message_bytes=65536,
        outbound_queue_size=128,
        tick_engine=main_engine,
        persistence=persistence,
        world_bundle=bundle,
        tutorial_engine_factory=factory,
    )


def _make_tut_factory(
    tmp_path: Path,
    prefix: str,
    engines_out: list[TickEngine],
    callbacks_out: list[Callable[..., None]] | None = None,
) -> Callable[..., TickEngine]:
    def _factory(
        wb: ServerWorldBundle,
        *,
        tutorial_mode: int = 1,
        data7_dir: Path | None = None,
        on_tutorial_completed: Callable[..., None] | None = None,
    ) -> TickEngine:
        _ = data7_dir
        eng = _make_engine(
            tmp_path,
            wb,
            is_tutorial=True,
            tutorial_map=f"tutorial{tutorial_mode}",
            name=f"{prefix}_{len(engines_out)}",
        )
        engines_out.append(eng)
        if callbacks_out is not None and on_tutorial_completed is not None:
            callbacks_out.append(on_tutorial_completed)
        return eng

    return _factory


def _auth_pkt(identifier: str, key: str = "", tutorial_mode: int = 0) -> bytes:
    return encode_msg(
        AuthLogin(
            protocol_version=PROTOCOL_VERSION,
            data_version=_DATA_VER,
            identifier=identifier,
            key=key,
            tutorial_mode=tutorial_mode,
        )
    )


class _WsTestClient:
    """Minimal wsproto client over loopback TCP for end-to-end WSGateway verification."""

    def __init__(self, stream: anyio.abc.SocketStream, ws: wsproto.WSConnection) -> None:
        self._stream = stream
        self._ws = ws
        self._pending: list[bytes] = []
        self._closed: tuple[int, str] | None = None

    @classmethod
    async def connect(cls, port: int) -> _WsTestClient:
        stream = await anyio.connect_tcp("127.0.0.1", port)
        ws = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
        await stream.send(ws.send(wsproto.events.Request(host="127.0.0.1", target="/")))
        client = cls(stream, ws)
        accepted = False
        with anyio.fail_after(5.0):
            while not accepted:
                data = await stream.receive(8192)
                if not data:
                    raise RuntimeError("Unexpected EOF during WS handshake")
                ws.receive_data(data)
                for ev in ws.events():
                    if isinstance(ev, wsproto.events.AcceptConnection):
                        accepted = True
                    elif isinstance(ev, wsproto.events.BytesMessage):
                        client._pending.append(bytes(ev.data))
        return client

    async def send_msg(self, raw: bytes) -> None:
        await self._stream.send(self._ws.send(wsproto.events.BytesMessage(data=raw)))

    async def recv_server_msg(self, timeout_sec: float = 5.0) -> ServerMsg:
        with anyio.fail_after(timeout_sec):
            while not self._pending:
                data = await self._stream.receive(8192)
                if not data:
                    raise RuntimeError("WebSocket closed before expected message")
                self._ws.receive_data(data)
                for ev in self._ws.events():
                    if isinstance(ev, wsproto.events.BytesMessage):
                        self._pending.append(bytes(ev.data))
                    elif isinstance(ev, wsproto.events.CloseConnection):
                        self._closed = (int(ev.code), ev.reason or "")
        return decode_server_msg(self._pending.pop(0))

    async def recv_close(self, timeout_sec: float = 5.0) -> tuple[int, str]:
        with anyio.fail_after(timeout_sec):
            while self._closed is None:
                data = await self._stream.receive(8192)
                if not data:
                    return (1006, "")
                self._ws.receive_data(data)
                for ev in self._ws.events():
                    if isinstance(ev, wsproto.events.CloseConnection):
                        self._closed = (int(ev.code), ev.reason or "")
        return self._closed

    async def close(self) -> None:
        try:
            await self._stream.send(
                self._ws.send(wsproto.events.CloseConnection(code=1000, reason="done"))
            )
        except OSError:
            pass
        await self._stream.aclose()


def test_tutorial_completion_persistence_memory_and_cold_restart(tmp_path: Path) -> None:
    """enqueue_tutorial_completed is visible immediately in memory and survives SQLite restart."""
    db_path = tmp_path / "world_tutorial.sqlite"
    worker = PersistenceWorker(db_path, flush_interval_sec=5.0)
    worker.start()
    try:
        assert not worker.is_tutorial_completed("") and not worker.is_tutorial_completed("   ")
        assert not worker.is_tutorial_completed("Alice@Example.com")
        worker.enqueue_tutorial_completed("   ")
        assert not worker.is_tutorial_completed("   ")
        worker.enqueue_tutorial_completed("  Alice@Example.com  ")
        assert worker.is_tutorial_completed("alice@example.com")
        assert worker.is_tutorial_completed("ALICE@EXAMPLE.COM")
    finally:
        stats = worker.shutdown_and_flush()
    assert stats.clean_shutdown is True

    # Verify row exists directly in SQLite table
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT account_key, completed_at FROM tutorial_completions WHERE account_key = ?",
            ("alice@example.com",),
        ).fetchone()
    finally:
        conn.close()
    assert row is not None and row[0] == "alice@example.com" and float(row[1]) > 0.0

    # Cold restart with a brand-new PersistenceWorker
    restarted = PersistenceWorker(db_path, flush_interval_sec=0.1)
    restarted.start()
    try:
        assert restarted.is_tutorial_completed("alice@example.com")
        assert not restarted.is_tutorial_completed("bob@example.com")
    finally:
        restarted.shutdown_and_flush()


def test_tutorial_gateway_routing_isolation_completion_and_cleanup(tmp_path: Path) -> None:
    """Tutorial login isolates from main world, ticks at 20Hz, persists completion & cleans up."""
    anyio.run(_run_tutorial_gateway_e2e, tmp_path)


async def _run_tutorial_gateway_e2e(tmp_path: Path) -> None:
    db_path = tmp_path / "world_gw.sqlite"
    bundle = _make_bundle()
    persistence = PersistenceWorker(db_path, flush_interval_sec=0.1)
    persistence.start()

    main_engine = _make_engine(tmp_path, bundle, persistence=persistence, name="main")
    main_engine.account_store.upsert_account("learner@example.com", "k1")
    main_engine.account_store.upsert_account("learner2@example.com", "k2")
    created_engines: list[TickEngine] = []
    completion_callbacks: list[Callable[..., None]] = []

    _factory = _make_tut_factory(tmp_path, "tut", created_engines, completion_callbacks)

    gateway = _make_gateway(bundle, main_engine, persistence, _factory)

    try:
        async with anyio.create_task_group() as tg:
            port = await tg.start(gateway.serve)

            # 1. Tutorial login (tutorial_mode=1) -> isolated engine, zero main-world contamination
            c1 = await _WsTestClient.connect(port)
            await c1.send_msg(_auth_pkt("learner@example.com", "k1", tutorial_mode=1))
            auth1 = await c1.recv_server_msg()
            welcome1 = await c1.recv_server_msg()
            assert isinstance(auth1, AuthResult) and auth1.ok and not auth1.tutorial_done
            assert isinstance(welcome1, WelcomeSnapshot) and welcome1.is_tutorial
            assert welcome1.tutorial_map == "tutorial1"

            # Main world must remain completely untouched
            assert main_engine.entities.count() == 0 and main_engine.tick_count == 0
            assert len(created_engines) == 1 and created_engines[0].entities.count() == 1

            # 2. Post-auth command routes to tutorial engine and step_tutorial_engines ticks it
            await c1.send_msg(encode_msg(SayChat(text="hello tutorial")))
            await anyio.sleep(0.05)
            await gateway.step_tutorial_engines(1000)
            assert created_engines[0].tick_count == 1
            assert main_engine.tick_count == 0

            # 3. Trigger tutorial completion callback -> persists immediately & on SQLite
            assert len(completion_callbacks) == 1
            completion_callbacks[0]("learner@example.com")
            assert persistence.is_tutorial_completed("learner@example.com") is True

            # 4. Concurrent second tutorial session (tutorial_mode=2)
            c2 = await _WsTestClient.connect(port)
            await c2.send_msg(_auth_pkt("learner2@example.com", "k2", tutorial_mode=2))
            auth2 = await c2.recv_server_msg()
            welcome2 = await c2.recv_server_msg()
            assert isinstance(auth2, AuthResult) and auth2.ok is True
            assert isinstance(welcome2, WelcomeSnapshot) and welcome2.is_tutorial is True
            assert welcome2.tutorial_map == "tutorial2"
            assert main_engine.entities.count() == 0

            # Disconnect both tutorial sessions -> zero leaks in gateway
            await c1.close()
            await c2.close()
            for _ in range(40):
                if gateway.connection_count() == 0:
                    break
                await anyio.sleep(0.025)
            assert gateway.connection_count() == 0
            assert created_engines[0].entities.count() == 0
            # Stepping when empty is a no-op
            await gateway.step_tutorial_engines(2000)

            # 5. Re-login to main world -> AuthResult.tutorial_done is True, is_tutorial is False
            c3 = await _WsTestClient.connect(port)
            await c3.send_msg(_auth_pkt("learner@example.com", "k1"))
            auth3 = await c3.recv_server_msg()
            welcome3 = await c3.recv_server_msg()
            assert isinstance(auth3, AuthResult) and auth3.ok and auth3.tutorial_done
            assert isinstance(welcome3, WelcomeSnapshot) and not welcome3.is_tutorial
            assert welcome3.tutorial_map == ""
            assert main_engine.entities.count() == 1
            await c3.close()

            tg.cancel_scope.cancel()
    finally:
        stats = persistence.shutdown_and_flush()
        assert stats.clean_shutdown is True

    # 6. Cold-restart SQLite worker and verify completion persisted on disk
    restarted = PersistenceWorker(db_path, flush_interval_sec=0.1)
    restarted.start()
    try:
        assert restarted.is_tutorial_completed("learner@example.com") is True
        assert restarted.is_tutorial_completed("learner2@example.com") is False
    finally:
        restarted.shutdown_and_flush()


def test_tutorial_done_persists_after_binding_soul_id(tmp_path: Path) -> None:
    """Completing tutorial under email persists tutorial_done=True even after binding soul_id."""
    anyio.run(_run_soul_id_binding_e2e, tmp_path)


async def _run_soul_id_binding_e2e(tmp_path: Path) -> None:
    bundle = _make_bundle()
    persistence = PersistenceWorker(tmp_path / "soul_bind.sqlite", flush_interval_sec=0.1)
    persistence.start()
    accounts = AccountStore(
        tmp_path / "accounts_bind.tsv", require_local_auth=True, hash_keys=False
    )
    accounts.upsert_account("alice@example.com", "secret-key")
    main_engine = _make_engine(
        tmp_path, bundle, persistence=persistence, account_store=accounts, name="bind_main"
    )
    callbacks: list[Callable[..., None]] = []

    _factory = _make_tut_factory(tmp_path, "bind_tut", [], callbacks)

    gw = _make_gateway(bundle, main_engine, persistence, _factory)
    try:
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)
            c1 = await _WsTestClient.connect(port)
            await c1.send_msg(_auth_pkt("alice@example.com", "secret-key", tutorial_mode=1))
            auth1, welcome1 = await c1.recv_server_msg(), await c1.recv_server_msg()
            assert isinstance(auth1, AuthResult) and auth1.ok and not auth1.tutorial_done
            assert isinstance(welcome1, WelcomeSnapshot) and welcome1.tutorial_map == "tutorial1"
            callbacks[0]()
            await c1.close()

            accounts.upsert_account("alice@example.com", "secret-key", soul_id="爱丽丝")
            c2 = await _WsTestClient.connect(port)
            await c2.send_msg(_auth_pkt("alice@example.com", "secret-key"))
            auth2, welcome2 = await c2.recv_server_msg(), await c2.recv_server_msg()
            assert isinstance(auth2, AuthResult) and auth2.ok and auth2.tutorial_done is True
            assert isinstance(welcome2, WelcomeSnapshot) and welcome2.tutorial_map == ""
            await c2.close()
            tg.cancel_scope.cancel()
    finally:
        assert persistence.shutdown_and_flush().clean_shutdown is True


def test_tutorial_single_session_replacement_and_gateway_kick(tmp_path: Path) -> None:
    """Same account kicks prior tutorial/main session with 4001 and gateway kick clears tutorial."""
    anyio.run(_run_replacement_and_kick_e2e, tmp_path)


async def _run_replacement_and_kick_e2e(tmp_path: Path) -> None:
    bundle = _make_bundle()
    persistence = PersistenceWorker(tmp_path / "kick.sqlite", flush_interval_sec=0.1)
    persistence.start()
    acc = AccountStore(tmp_path / "kick_acc.tsv", require_local_auth=True, hash_keys=False)
    acc.upsert_account("dup@example.com", "k1")
    acc.upsert_account("kickme@example.com", "k2")
    main_engine = _make_engine(
        tmp_path, bundle, persistence=persistence, account_store=acc, name="kick_main"
    )
    tut_engines: list[TickEngine] = []
    gw = _make_gateway(
        bundle, main_engine, persistence, _make_tut_factory(tmp_path, "kick_tut", tut_engines)
    )
    try:
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)
            c1 = await _WsTestClient.connect(port)
            await c1.send_msg(_auth_pkt("dup@example.com", "k1", tutorial_mode=1))
            assert isinstance(await c1.recv_server_msg(), AuthResult)
            assert isinstance(await c1.recv_server_msg(), WelcomeSnapshot)
            assert tut_engines[0].entities.count() == 1
            c2 = await _WsTestClient.connect(port)
            await c2.send_msg(_auth_pkt("dup@example.com", "k1", tutorial_mode=2))
            assert isinstance(await c2.recv_server_msg(), AuthResult)
            assert isinstance(await c2.recv_server_msg(), WelcomeSnapshot)
            assert await c1.recv_close() == (4001, "session_replaced")
            assert tut_engines[0].entities.count() == 0 and tut_engines[1].entities.count() == 1
            await c1.close()
            c3 = await _WsTestClient.connect(port)
            await c3.send_msg(_auth_pkt("dup@example.com", "k1"))
            assert isinstance(await c3.recv_server_msg(), AuthResult)
            assert isinstance(await c3.recv_server_msg(), WelcomeSnapshot)
            assert await c2.recv_close() == (4001, "session_replaced")
            assert tut_engines[1].entities.count() == 0 and main_engine.entities.count() == 1
            await c2.close()
            await c3.close()
            c4 = await _WsTestClient.connect(port)
            await c4.send_msg(_auth_pkt("kickme@example.com", "k2", tutorial_mode=1))
            assert isinstance(await c4.recv_server_msg(), AuthResult)
            assert isinstance(await c4.recv_server_msg(), WelcomeSnapshot)
            assert tut_engines[2].entities.count() == 1
            assert gw.kick_account_sessions("kickme@example.com") == 1
            assert tut_engines[2].entities.count() == 0
            assert (await c4.recv_close())[0] == 1000
            await c4.close()
            tg.cancel_scope.cancel()
    finally:
        assert persistence.shutdown_and_flush().clean_shutdown is True


class _FlakyLockConn:
    def __init__(self, inner: sqlite3.Connection, fail_times: int) -> None:
        self._inner = inner
        self.fail_times = fail_times
        self.attempts = 0

    @property
    def in_transaction(self) -> bool:
        return self._inner.in_transaction

    def execute(self, sql: str) -> sqlite3.Cursor:
        if sql == "BEGIN IMMEDIATE":
            self.attempts += 1
            if self.fail_times > 0:
                self.fail_times -= 1
                raise sqlite3.OperationalError("database is locked")
        return self._inner.execute(sql)

    def executemany(self, sql: str, seq: list[tuple[str, float]]) -> sqlite3.Cursor:
        return self._inner.executemany(sql, seq)


class _TestableWorker(PersistenceWorker):
    def flush_tutorials(self, conn: sqlite3.Connection) -> None:
        self._flush_tutorials_and_clear(conn)


def _noop_sleep(_sec: float) -> None:
    return None


def test_commit_tutorial_completions_retries_transient_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """commit_tutorial_completions retries transient lock and preserves dirty rows on error."""
    db_path = tmp_path / "retry_tutorial.sqlite"
    conn = open_wal_connection(db_path)
    monkeypatch.setattr("onelife_server.persistence.sqlite_schema.time.sleep", _noop_sleep)
    flaky = _FlakyLockConn(conn, fail_times=2)
    flaky_conn = cast(sqlite3.Connection, flaky)
    try:
        commit_tutorial_completions(flaky_conn, {"retry@example.com": 123.5})
        assert flaky.attempts == 3
        row = conn.execute(
            "SELECT completed_at FROM tutorial_completions WHERE account_key = ?",
            ("retry@example.com",),
        ).fetchone()
        assert row is not None and float(row[0]) == 123.5
        worker = _TestableWorker(db_path, flush_interval_sec=5.0)
        worker.start()
        try:
            worker.enqueue_tutorial_completed("keep@example.com")
            flaky.fail_times = 10
            with pytest.raises(sqlite3.OperationalError):
                worker.flush_tutorials(flaky_conn)
            assert worker.pending_counts()[0] >= 1
            flaky.fail_times = 0
            worker.flush_tutorials(flaky_conn)
            assert worker.pending_counts()[0] == 0
        finally:
            assert worker.shutdown_and_flush().clean_shutdown is True
    finally:
        conn.close()
