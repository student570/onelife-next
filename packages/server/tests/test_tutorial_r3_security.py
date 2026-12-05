"""Track R3-Fix-1 regression tests: tutorial capacity cap, gateway race & guest kick guards."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import anyio
import pytest
import wsproto
import wsproto.events
from onelife_schema import (
    PROTOCOL_VERSION,
    SERVER_WORLD_SCHEMA_VERSION,
    AuthErrorCode,
    AuthLogin,
    AuthResult,
    ServerMsg,
    ServerWorldBundle,
    WelcomeSnapshot,
    decode_server_msg,
    encode_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.config import ServerConfig
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickBroadcast, TickEngine

_DATA_VER: int = 441


def _make_bundle() -> ServerWorldBundle:
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=_DATA_VER,
        source_commit="tutorial-r3-security",
        objects={},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
    )


class _SpyTickEngine(TickEngine):
    """Strictly-typed TickEngine subclass recording disconnect calls."""

    def __init__(
        self,
        *,
        world_bundle: ServerWorldBundle,
        account_store: AccountStore,
        persistence: PersistenceWorker | None = None,
    ) -> None:
        super().__init__(
            world_bundle=world_bundle, account_store=account_store, persistence=persistence
        )
        self.disconnected_sessions: list[tuple[int, bool]] = []

    def handle_player_disconnect(self, session_id: int, *, force_drop: bool = False) -> None:
        self.disconnected_sessions.append((session_id, force_drop))
        super().handle_player_disconnect(session_id, force_drop=force_drop)


class _EmptyBroadcastTutorialEngine(TickEngine):
    """Tutorial TickEngine returning empty broadcasts to test dispatch_broadcast gating."""

    def __init__(self, *, world_bundle: ServerWorldBundle, account_store: AccountStore) -> None:
        super().__init__(
            world_bundle=world_bundle,
            account_store=account_store,
            is_tutorial=True,
            tutorial_map="tutorial1",
        )
        self.step_calls: int = 0

    def step_once(self) -> TickBroadcast:
        self.step_calls += 1
        return TickBroadcast(
            tick_number=self.step_calls, per_session_packets={}, disconnect_session_ids=()
        )


class _TestableGateway(WSGateway):
    """WSGateway subclass exposing test hooks without private-attribute access."""

    def __init__(
        self,
        *,
        bundle: ServerWorldBundle,
        main_engine: TickEngine,
        persistence: PersistenceWorker,
        factory: Callable[..., TickEngine],
        max_tutorial_engines: int = 16,
    ) -> None:
        super().__init__(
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
            max_tutorial_engines=max_tutorial_engines,
        )
        self.dispatch_calls: int = 0

    def dispatch_broadcast(self, broadcast: TickBroadcast) -> None:
        self.dispatch_calls += 1
        super().dispatch_broadcast(broadcast)

    def mark_tutorial_slots_closing(self) -> None:
        for sid in self._tutorial_engines:
            if (slot := self._sessions.get(sid)) is not None:
                slot.closing = True

    def set_main_disconnect_deadline(self, deadline: float) -> None:
        for sid, slot in self._sessions.items():
            if sid not in self._tutorial_engines:
                slot.disconnect_deadline = deadline


def _make_tut_factory(
    tmp_path: Path, prefix: str, engines_out: list[TickEngine]
) -> Callable[..., TickEngine]:
    def _factory(
        wb: ServerWorldBundle,
        *,
        tutorial_mode: int = 1,
        data7_dir: Path | None = None,
        on_tutorial_completed: Callable[..., None] | None = None,
    ) -> TickEngine:
        _ = (data7_dir, on_tutorial_completed)
        eng = TickEngine(
            world_bundle=wb,
            account_store=AccountStore(tmp_path / f"acc_{prefix}_{len(engines_out)}.tsv"),
            is_tutorial=True,
            tutorial_map=f"tutorial{tutorial_mode}",
        )
        engines_out.append(eng)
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
    """Minimal wsproto client over loopback TCP for gateway security regression tests."""

    def __init__(self, stream: anyio.abc.SocketStream, ws: wsproto.WSConnection) -> None:
        self._stream, self._ws = stream, ws
        self._pending: list[bytes] = []
        self._closed: tuple[int, str] | None = None

    @classmethod
    async def connect(cls, port: int) -> _WsTestClient:
        stream = await anyio.connect_tcp("127.0.0.1", port)
        ws = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
        await stream.send(ws.send(wsproto.events.Request(host="127.0.0.1", target="/")))
        client, accepted = cls(stream, ws), False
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


async def _login_ok(
    port: int, identifier: str, key: str = "", tutorial_mode: int = 0
) -> tuple[_WsTestClient, AuthResult, WelcomeSnapshot]:
    client = await _WsTestClient.connect(port)
    await client.send_msg(_auth_pkt(identifier, key, tutorial_mode))
    auth = await client.recv_server_msg()
    welcome = await client.recv_server_msg()
    assert isinstance(auth, AuthResult) and auth.ok is True
    assert isinstance(welcome, WelcomeSnapshot)
    return client, auth, welcome


async def _wait_conn_count(gw: WSGateway, expected: int) -> None:
    for _ in range(60):
        if gw.connection_count() == expected:
            return
        await anyio.sleep(0.025)
    raise AssertionError(f"Expected connection_count={expected}, got {gw.connection_count()}")


def test_server_config_and_gateway_max_tutorial_engines_validation(tmp_path: Path) -> None:
    """ServerConfig and WSGateway validate max_tutorial_engines >= 1."""
    cfg = ServerConfig(server_world_path=tmp_path / "w.msgpack", db_path=tmp_path / "w.sqlite")
    assert cfg.max_tutorial_engines == 16
    with pytest.raises(ValueError, match="max_tutorial_engines"):
        ServerConfig(
            server_world_path=tmp_path / "w.msgpack",
            db_path=tmp_path / "w.sqlite",
            max_tutorial_engines=0,
        )
    bundle = _make_bundle()
    persistence = PersistenceWorker(tmp_path / "val.sqlite", flush_interval_sec=1.0)
    main_engine = TickEngine(world_bundle=bundle, account_store=AccountStore(tmp_path / "a.tsv"))
    with pytest.raises(ValueError, match="integer limits"):
        WSGateway(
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
            max_tutorial_engines=0,
        )


def test_tutorial_capacity_limit_returns_server_busy(tmp_path: Path) -> None:
    """When max_tutorial_engines=2, the 3rd tutorial login receives AuthErrorCode.SERVER_BUSY."""
    anyio.run(_run_tutorial_capacity_limit, tmp_path)


async def _run_tutorial_capacity_limit(tmp_path: Path) -> None:
    bundle = _make_bundle()
    persistence = PersistenceWorker(tmp_path / "cap.sqlite", flush_interval_sec=0.1)
    persistence.start()
    cap_accounts = AccountStore(tmp_path / "cap_main.tsv", hash_keys=False)
    for _em in (
        "learner1@example.com",
        "learner2@example.com",
        "learner3@example.com",
        "learner4@example.com",
        "main@example.com",
    ):
        cap_accounts.upsert_account(_em, "k-tut")
    main_engine = TickEngine(
        world_bundle=bundle,
        account_store=cap_accounts,
        persistence=persistence,
    )
    tut_engines: list[TickEngine] = []
    gw = _TestableGateway(
        bundle=bundle,
        main_engine=main_engine,
        persistence=persistence,
        factory=_make_tut_factory(tmp_path, "cap", tut_engines),
        max_tutorial_engines=2,
    )
    try:
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)
            c1, _, w1 = await _login_ok(port, "learner1@example.com", "k-tut", tutorial_mode=1)
            c2, _, w2 = await _login_ok(port, "learner2@example.com", "k-tut", tutorial_mode=2)
            assert w1.is_tutorial and w2.is_tutorial

            # 3rd tutorial connection must be rejected with SERVER_BUSY
            c3 = await _WsTestClient.connect(port)
            await c3.send_msg(_auth_pkt("learner3@example.com", "k-tut", tutorial_mode=1))
            a3 = await c3.recv_server_msg()
            assert isinstance(a3, AuthResult) and a3.ok is False
            assert a3.error_code == AuthErrorCode.SERVER_BUSY
            assert a3.message == "当前教程人数较多，请稍后再试"
            assert (await c3.recv_close())[0] == 1013
            await c3.close()
            assert len(tut_engines) == 2

            # Main world login remains unaffected while tutorial capacity is full
            c_main, _, wm = await _login_ok(port, "main@example.com", "k-tut", tutorial_mode=0)
            assert not wm.is_tutorial

            # Closing one tutorial session frees capacity for a new tutorial session
            await c1.close()
            await _wait_conn_count(gw, 2)
            c4, _, w4 = await _login_ok(port, "learner4@example.com", "k-tut", tutorial_mode=1)
            assert w4.is_tutorial

            for client in (c2, c4, c_main):
                await client.close()
            tg.cancel_scope.cancel()
    finally:
        assert persistence.shutdown_and_flush().clean_shutdown is True


def test_kicked_tutorial_session_never_disconnects_main_engine(tmp_path: Path) -> None:
    """Closing a kicked tutorial session must never call main_engine.handle_player_disconnect."""
    anyio.run(_run_kicked_tutorial_no_main_disconnect, tmp_path)


async def _run_kicked_tutorial_no_main_disconnect(tmp_path: Path) -> None:
    bundle = _make_bundle()
    persistence = PersistenceWorker(tmp_path / "kick_iso.sqlite", flush_interval_sec=0.1)
    persistence.start()
    accounts = AccountStore(tmp_path / "kick_iso.tsv", require_local_auth=True, hash_keys=False)
    accounts.upsert_account("alice@example.com", "secret-key")
    main_engine = _SpyTickEngine(
        world_bundle=bundle, account_store=accounts, persistence=persistence
    )
    tut_engines: list[TickEngine] = []
    gw = _TestableGateway(
        bundle=bundle,
        main_engine=main_engine,
        persistence=persistence,
        factory=_make_tut_factory(tmp_path, "kick_iso", tut_engines),
    )
    try:
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)
            c1, _, w1 = await _login_ok(port, "alice@example.com", "secret-key", tutorial_mode=1)
            assert w1.is_tutorial and tut_engines[0].entities.count() == 1

            # Same authenticated account logs into tutorial_mode=2 -> kicks c1
            c2, _, w2 = await _login_ok(port, "alice@example.com", "secret-key", tutorial_mode=2)
            assert w2.is_tutorial
            assert await c1.recv_close() == (4001, "session_replaced")
            await c1.close()
            await _wait_conn_count(gw, 1)
            assert main_engine.disconnected_sessions == []
            assert tut_engines[0].entities.count() == 0 and tut_engines[1].entities.count() == 1

            # Admin kick_account_sessions on c2 must also never touch main_engine
            assert gw.kick_account_sessions("alice@example.com") == 1
            assert (await c2.recv_close())[0] == 1000
            await c2.close()
            await _wait_conn_count(gw, 0)
            assert main_engine.disconnected_sessions == [] and tut_engines[1].entities.count() == 0
            tg.cancel_scope.cancel()
    finally:
        assert persistence.shutdown_and_flush().clean_shutdown is True


def test_unauthenticated_guests_same_name_do_not_kick_each_other(tmp_path: Path) -> None:
    """Unauthenticated guests sharing the same nickname never kick each other."""
    anyio.run(_run_guest_no_mutual_kick, tmp_path)


async def _run_guest_no_mutual_kick(tmp_path: Path) -> None:
    bundle = _make_bundle()
    persistence = PersistenceWorker(tmp_path / "guest.sqlite", flush_interval_sec=0.1)
    persistence.start()
    accounts = AccountStore(tmp_path / "guest.tsv", require_local_auth=False)
    main_engine = TickEngine(world_bundle=bundle, account_store=accounts, persistence=persistence)
    tut_engines: list[TickEngine] = []
    gw = _TestableGateway(
        bundle=bundle,
        main_engine=main_engine,
        persistence=persistence,
        factory=_make_tut_factory(tmp_path, "guest", tut_engines),
    )
    try:
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)
            # Guest login is disabled: unauthenticated guest must be rejected
            g1 = await _WsTestClient.connect(port)
            await g1.send_msg(_auth_pkt("same_guest", "", tutorial_mode=1))
            a1 = await g1.recv_server_msg()
            assert isinstance(a1, AuthResult) and a1.ok is False
            await g1.close()
            assert main_engine.entities.count() == 0 and len(tut_engines) == 0
            await _wait_conn_count(gw, 0)
            tg.cancel_scope.cancel()
    finally:
        assert persistence.shutdown_and_flush().clean_shutdown is True


def test_step_tutorial_engines_skips_closing_slot_and_ignores_main_pending_disconnects(
    tmp_path: Path,
) -> None:
    """step_tutorial_engines skips closing slots and avoids dispatch on empty tutorial ticks."""
    anyio.run(_run_step_tutorial_skip_closing, tmp_path)


async def _run_step_tutorial_skip_closing(tmp_path: Path) -> None:
    bundle = _make_bundle()
    persistence = PersistenceWorker(tmp_path / "step.sqlite", flush_interval_sec=0.1)
    persistence.start()
    main_engine = TickEngine(
        world_bundle=bundle,
        account_store=AccountStore(tmp_path / "step_main.tsv"),
        persistence=persistence,
    )
    tut_engines: list[_EmptyBroadcastTutorialEngine] = []

    def _empty_factory(
        wb: ServerWorldBundle,
        *,
        tutorial_mode: int = 1,
        data7_dir: Path | None = None,
        on_tutorial_completed: Callable[..., None] | None = None,
    ) -> TickEngine:
        _ = (tutorial_mode, data7_dir, on_tutorial_completed)
        eng = _EmptyBroadcastTutorialEngine(
            world_bundle=wb,
            account_store=AccountStore(tmp_path / f"acc_step_{len(tut_engines)}.tsv"),
        )
        tut_engines.append(eng)
        return eng

    gw = _TestableGateway(
        bundle=bundle,
        main_engine=main_engine,
        persistence=persistence,
        factory=_empty_factory,
    )
    try:
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)
            main_engine.account_store.upsert_account("main_pending@example.com", "k-step")
            main_engine.account_store.upsert_account("tut_step@example.com", "k-step")
            c_main, _, _ = await _login_ok(
                port, "main_pending@example.com", "k-step", tutorial_mode=0
            )
            c_tut, _, _ = await _login_ok(port, "tut_step@example.com", "k-step", tutorial_mode=1)

            # Empty tutorial broadcast must NOT trigger dispatch_broadcast despite main pending
            gw.set_main_disconnect_deadline(anyio.current_time() + 60.0)
            assert gw.has_pending_disconnects() is True
            gw.dispatch_calls = 0
            await gw.step_tutorial_engines(1000)
            assert tut_engines[0].step_calls == 1 and gw.dispatch_calls == 0

            # Once marked closing, step_tutorial_engines must skip stepping entirely
            gw.mark_tutorial_slots_closing()
            await gw.step_tutorial_engines(1100)
            assert tut_engines[0].step_calls == 1 and gw.dispatch_calls == 0

            await c_tut.close()
            await c_main.close()
            await _wait_conn_count(gw, 0)
            tg.cancel_scope.cancel()
    finally:
        assert persistence.shutdown_and_flush().clean_shutdown is True
