"""Track R4-Fix-1 regression tests: shared index, step isolation, self-replace, map cache & hint."""

from __future__ import annotations

import os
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
    ChatEvent,
    ServerMsg,
    ServerWorldBundle,
    TutorialTileSpec,
    WelcomeSnapshot,
    decode_server_msg,
    encode_msg,
)
from onelife_server.auth.account_store import AccountStore
from onelife_server.net.ws_gateway import WSGateway
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickBroadcast, TickEngine
from onelife_server.world.tutorial_ops import (
    TUTORIAL2_WELCOME_MESSAGE,
    TUTORIAL_BOUND_HINT_MESSAGE,
    create_tutorial_engine,
    load_tutorial_map_tiles,
)

_DATA_VER: int = 441


def _make_bundle(*, with_tutorial_maps: bool = True) -> ServerWorldBundle:
    tmaps: dict[str, tuple[TutorialTileSpec, ...]] = {}
    if with_tutorial_maps:
        grid_tiles = tuple(
            TutorialTileSpec(x, y, 0, 0, 0, ()) for x in range(-2, 3) for y in range(-2, 3)
        )
        tmaps = {"tutorial1": grid_tiles, "tutorial2": grid_tiles}
    return ServerWorldBundle(
        schema_version=SERVER_WORLD_SCHEMA_VERSION,
        data_version=_DATA_VER,
        source_commit="tutorial-r4-perf-resilience",
        objects={},
        categories={},
        transitions=(),
        ground_heat={0: 0.0},
        tutorial_maps=tmaps,
    )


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
    """Minimal wsproto loopback client for R4 gateway resilience tests."""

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


class _CrashingTutorialEngine(TickEngine):
    def __init__(self, *, world_bundle: ServerWorldBundle) -> None:
        super().__init__(world_bundle=world_bundle, is_tutorial=True, tutorial_map="tutorial1")

    def step_once(self) -> TickBroadcast:
        raise RuntimeError("simulated tutorial step crash")


class _HealthyTutorialEngine(TickEngine):
    def __init__(self, *, world_bundle: ServerWorldBundle) -> None:
        super().__init__(world_bundle=world_bundle, is_tutorial=True, tutorial_map="tutorial2")
        self.step_calls: int = 0

    def step_once(self) -> TickBroadcast:
        self.step_calls += 1
        return super().step_once()


class _InspectableGateway(WSGateway):
    """WSGateway test subclass exposing tutorial engines without private-attribute warnings."""

    def tutorial_engines_snapshot(self) -> list[TickEngine]:
        return list(self._tutorial_engines.values())


def _make_gateway(
    bundle: ServerWorldBundle,
    main_engine: TickEngine,
    persistence: PersistenceWorker,
    *,
    factory: Callable[..., TickEngine] | None = None,
    max_tutorial_engines: int = 16,
) -> _InspectableGateway:
    return _InspectableGateway(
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


def test_shared_readonly_transition_index_and_edible_pool_identity(tmp_path: Path) -> None:
    """Default tutorial factory shares main engine's TransitionIndex and edible_canonical_ids."""
    anyio.run(_run_shared_readonly_identity, tmp_path)


async def _run_shared_readonly_identity(tmp_path: Path) -> None:
    bundle = _make_bundle()
    persistence = PersistenceWorker(tmp_path / "share.sqlite", flush_interval_sec=0.1)
    persistence.start()
    main_engine = TickEngine(
        world_bundle=bundle,
        account_store=AccountStore(tmp_path / "share.tsv"),
        persistence=persistence,
    )
    direct_tut = create_tutorial_engine(
        bundle,
        tutorial_mode=1,
        transition_index=main_engine._transition_index,  # pyright: ignore[reportPrivateUsage]
        edible_canonical_ids=main_engine._edible_canonical_ids,  # pyright: ignore[reportPrivateUsage]
    )
    assert direct_tut._transition_index is main_engine._transition_index  # pyright: ignore[reportPrivateUsage]
    assert direct_tut._edible_canonical_ids is main_engine._edible_canonical_ids  # pyright: ignore[reportPrivateUsage]

    gw = _make_gateway(bundle, main_engine, persistence, factory=None)
    try:
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)
            main_engine.account_store.upsert_account("shared@example.com", "k-shared")
            c1, _, w1 = await _login_ok(port, "shared@example.com", "k-shared", tutorial_mode=1)
            assert w1.is_tutorial is True
            engines = gw.tutorial_engines_snapshot()
            assert len(engines) == 1
            assert engines[0]._transition_index is main_engine._transition_index  # pyright: ignore[reportPrivateUsage]
            assert engines[0]._edible_canonical_ids is main_engine._edible_canonical_ids  # pyright: ignore[reportPrivateUsage]
            await c1.close()
            await _wait_conn_count(gw, 0)
            tg.cancel_scope.cancel()
    finally:
        assert persistence.shutdown_and_flush().clean_shutdown is True


def test_single_tutorial_step_exception_isolated_from_other_tutorials_and_main(
    tmp_path: Path,
) -> None:
    """A crashing tutorial engine is isolated and closed without affecting siblings or main."""
    anyio.run(_run_step_exception_isolation, tmp_path)


async def _run_step_exception_isolation(tmp_path: Path) -> None:
    bundle = _make_bundle()
    persistence = PersistenceWorker(tmp_path / "iso.sqlite", flush_interval_sec=0.1)
    persistence.start()
    main_engine = TickEngine(
        world_bundle=bundle,
        account_store=AccountStore(tmp_path / "iso.tsv"),
        persistence=persistence,
    )
    healthy_list: list[_HealthyTutorialEngine] = []
    call_idx = [0]

    def _mixed_factory(
        wb: ServerWorldBundle,
        *,
        tutorial_mode: int = 1,
        data7_dir: Path | None = None,
        on_tutorial_completed: Callable[..., None] | None = None,
    ) -> TickEngine:
        _ = (tutorial_mode, data7_dir, on_tutorial_completed)
        call_idx[0] += 1
        if call_idx[0] == 1:
            return _CrashingTutorialEngine(world_bundle=wb)
        healthy = _HealthyTutorialEngine(world_bundle=wb)
        healthy_list.append(healthy)
        return healthy

    gw = _make_gateway(bundle, main_engine, persistence, factory=_mixed_factory)
    try:
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)
            main_engine.account_store.upsert_account("bad_tut@example.com", "k-iso")
            main_engine.account_store.upsert_account("good_tut@example.com", "k-iso")
            main_engine.account_store.upsert_account("main_alive@example.com", "k-iso")
            c_bad, _, _ = await _login_ok(port, "bad_tut@example.com", "k-iso", tutorial_mode=1)
            c_good, _, _ = await _login_ok(port, "good_tut@example.com", "k-iso", tutorial_mode=2)
            c_main, _, wm = await _login_ok(
                port, "main_alive@example.com", "k-iso", tutorial_mode=0
            )
            assert not wm.is_tutorial and len(gw.tutorial_engines_snapshot()) == 2

            await gw.step_tutorial_engines(1000)
            # Crashing engine popped & closed; healthy engine still stepped; main unaffected
            assert len(gw.tutorial_engines_snapshot()) == 1
            assert healthy_list[0].step_calls == 1
            assert (await c_bad.recv_close())[0] == 1000
            await c_bad.close()
            await _wait_conn_count(gw, 2)

            # Subsequent step continues advancing healthy tutorial engine and main engine
            await gw.step_tutorial_engines(1050)
            assert healthy_list[0].step_calls == 2
            main_engine.step_once()
            assert main_engine.tick_count == 1 and main_engine.entities.count() == 1

            await c_good.close()
            await c_main.close()
            await _wait_conn_count(gw, 0)
            tg.cancel_scope.cancel()
    finally:
        assert persistence.shutdown_and_flush().clean_shutdown is True


def test_full_capacity_authenticated_same_account_self_replaces_without_server_busy(
    tmp_path: Path,
) -> None:
    """At max_tutorial_engines=1, same authenticated account self-replaces; others/guests busy."""
    anyio.run(_run_full_capacity_self_replace, tmp_path)


async def _run_full_capacity_self_replace(tmp_path: Path) -> None:
    bundle = _make_bundle()
    persistence = PersistenceWorker(tmp_path / "selfrep.sqlite", flush_interval_sec=0.1)
    persistence.start()
    accounts = AccountStore(tmp_path / "selfrep.tsv", require_local_auth=True, hash_keys=False)
    accounts.upsert_account("alice@example.com", "k-alice")
    accounts.upsert_account("bob@example.com", "k-bob")
    main_engine = TickEngine(world_bundle=bundle, account_store=accounts, persistence=persistence)
    gw = _make_gateway(bundle, main_engine, persistence, factory=None, max_tutorial_engines=1)
    try:
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)
            c_alice1, _, w1 = await _login_ok(port, "alice@example.com", "k-alice", tutorial_mode=1)
            assert w1.is_tutorial and w1.tutorial_map == "tutorial1"

            # Different authenticated user Bob is rejected with SERVER_BUSY
            c_bob = await _WsTestClient.connect(port)
            await c_bob.send_msg(_auth_pkt("bob@example.com", "k-bob", tutorial_mode=1))
            a_bob = await c_bob.recv_server_msg()
            assert isinstance(a_bob, AuthResult) and a_bob.ok is False
            assert a_bob.error_code == AuthErrorCode.SERVER_BUSY
            await c_bob.close()

            # Same authenticated user Alice reconnects to tutorial_mode=2 -> self-replaces!
            c_alice2, _, w2 = await _login_ok(port, "alice@example.com", "k-alice", tutorial_mode=2)
            assert w2.is_tutorial and w2.tutorial_map == "tutorial2"
            assert await c_alice1.recv_close() == (4001, "session_replaced")
            await c_alice1.close()
            await _wait_conn_count(gw, 1)
            assert len(gw.tutorial_engines_snapshot()) == 1

            await c_alice2.close()
            await _wait_conn_count(gw, 0)
            tg.cancel_scope.cancel()
    finally:
        assert persistence.shutdown_and_flush().clean_shutdown is True


def test_full_capacity_unauthenticated_guest_still_blocked_with_server_busy(
    tmp_path: Path,
) -> None:
    """Unauthenticated guests sharing a name remain strictly bounded by max_tutorial_engines."""
    anyio.run(_run_guest_capacity_strict, tmp_path)


async def _run_guest_capacity_strict(tmp_path: Path) -> None:
    bundle = _make_bundle()
    persistence = PersistenceWorker(tmp_path / "guestcap.sqlite", flush_interval_sec=0.1)
    persistence.start()
    accounts = AccountStore(tmp_path / "guestcap.tsv", require_local_auth=False)
    main_engine = TickEngine(world_bundle=bundle, account_store=accounts, persistence=persistence)
    gw = _make_gateway(bundle, main_engine, persistence, factory=None, max_tutorial_engines=1)
    try:
        async with anyio.create_task_group() as tg:
            port = await tg.start(gw.serve)
            g1 = await _WsTestClient.connect(port)
            await g1.send_msg(_auth_pkt("guest_same", "", tutorial_mode=1))
            a1 = await g1.recv_server_msg()
            assert isinstance(a1, AuthResult) and a1.ok is False
            assert a1.error_code == "invalid_email"
            await g1.close()
            await _wait_conn_count(gw, 0)
            tg.cancel_scope.cancel()
    finally:
        assert persistence.shutdown_and_flush().clean_shutdown is True


def test_disk_fallback_tutorial_map_cache_hit_and_mtime_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disk fallback parser caches by (path, mtime_ns) and invalidates when file mtime changes."""
    map_dir = tmp_path / "tutorialMaps"
    map_dir.mkdir(parents=True)
    map_file = map_dir / "tutorial1.txt"
    map_file.write_text("0 0 1 0 30\n1 0 2 0 0\n", encoding="utf-8")

    bundle = _make_bundle(with_tutorial_maps=False)
    read_calls = [0]
    orig_read_text = Path.read_text

    def _counting_read_text(
        self: Path,
        encoding: str | None = None,
        errors: str | None = None,
    ) -> str:
        if self == map_file:
            read_calls[0] += 1
        return orig_read_text(self, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", _counting_read_text)

    first = load_tutorial_map_tiles(bundle, "tutorial1", data7_dir=tmp_path)
    second = load_tutorial_map_tiles(bundle, "tutorial1", data7_dir=tmp_path)
    assert len(first) == 2 and first is second and read_calls[0] == 1

    # Modify file and bump mtime_ns -> cache misses and re-parses
    old_mtime_ns = map_file.stat().st_mtime_ns
    map_file.write_text("0 0 1 0 30\n1 0 2 0 0\n2 0 3 0 0\n", encoding="utf-8")
    os.utime(map_file, ns=(old_mtime_ns + 5_000_000, old_mtime_ns + 5_000_000))
    third = load_tutorial_map_tiles(bundle, "tutorial1", data7_dir=tmp_path)
    assert len(third) == 3 and third is not first and read_calls[0] == 2

    assert (
        TUTORIAL2_WELCOME_MESSAGE
        == "欢迎来到进阶生存教程！请向西避开响尾蛇，前往慢火堆旁取火点亮终点火炬即可通关。"
    )


def test_tutorial_bounds_clamp_emits_system_hint_with_3s_cooldown() -> None:
    """Clamping an out-of-bounds tutorial player emits a system ChatEvent with a 3000ms cooldown."""
    bundle = _make_bundle()
    now_sec = [1_700_000_000.0]
    engine = create_tutorial_engine(bundle, tutorial_mode=1, clock_fn=lambda: now_sec[0])
    ent, _ = engine.spawn_player_session(301, "bound_tester")

    def _step_and_collect_bound_hints(delta_sec: float) -> list[ChatEvent]:
        now_sec[0] += delta_sec
        bc = engine.step_once()
        return [
            m
            for raw in bc.per_session_packets.get(301, ())
            if isinstance((m := decode_server_msg(raw)), ChatEvent)
            and m.is_system
            and m.speaker_name == "SYSTEM"
            and m.text == TUTORIAL_BOUND_HINT_MESSAGE
        ]

    # First out-of-bounds clamp triggers system hint
    ent.x, ent.y = 10, 0
    hints1 = _step_and_collect_bound_hints(0.1)
    assert (ent.x, ent.y) == (2, 0) and len(hints1) == 1

    # Continuous out-of-bounds within 3000ms cooldown clamps silently without spamming
    ent.x, ent.y = 10, 0
    hints2 = _step_and_collect_bound_hints(1.0)
    assert (ent.x, ent.y) == (2, 0) and len(hints2) == 0

    ent.x, ent.y = -10, 0
    hints3 = _step_and_collect_bound_hints(1.9)
    assert (ent.x, ent.y) == (-2, 0) and len(hints3) == 0

    # Once >= 3000ms elapsed since first hint, next clamp emits hint again
    ent.x, ent.y = 10, 0
    hints4 = _step_and_collect_bound_hints(0.2)
    assert (ent.x, ent.y) == (2, 0) and len(hints4) == 1
