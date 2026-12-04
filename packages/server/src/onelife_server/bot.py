"""Headless async WebSocket + MessagePack Bot client for Phase 2A vertical-slice tests."""

from __future__ import annotations

import time

import anyio
import wsproto
import wsproto.events
from anyio.abc import SocketStream
from onelife_schema import (
    PROTOCOL_VERSION,
    AuthLogin,
    AuthResult,
    ChunkDeltaBatch,
    ClientMsg,
    DeathSummary,
    EntityDelta,
    EntityDeltaBatch,
    Ping,
    PlayerMove,
    PlayerStatsUpdate,
    ServerMsg,
    TileAction,
    TileDelta,
    WelcomeSnapshot,
    decode_server_msg,
    encode_msg,
)
from onelife_schema.version import DEFAULT_DATA_VERSION
from wsproto.connection import ConnectionState
from wsproto.utilities import LocalProtocolError

_MAX_BOT_MSG_BYTES: int = 4 * 1024 * 1024


class HeadlessBot:
    """Minimal AnyIO + wsproto client speaking Map-tagged MessagePack."""

    def __init__(self, host: str, port: int) -> None:
        self._host = host
        self._port = port
        self._stream: SocketStream | None = None
        self._ws = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
        self._send_lock = anyio.Lock()
        self._seq = 0
        self._msg_buf = bytearray()
        self.auth_result: AuthResult | None = None
        self.welcome: WelcomeSnapshot | None = None
        self.stats: PlayerStatsUpdate | None = None
        self.death_summary: DeathSummary | None = None
        self.known_tiles: dict[tuple[int, int], TileDelta] = {}
        self.entities: dict[int, EntityDelta] = {}

    def _require_stream(self) -> SocketStream:
        if self._stream is None:
            raise RuntimeError("HeadlessBot is not connected")
        return self._stream

    async def connect(self, timeout_sec: float = 5.0) -> None:
        if self._stream is not None:
            await self.close()
        self._ws = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
        self._msg_buf.clear()
        self._seq = 0
        self.auth_result = None
        self.welcome = None
        self.stats = None
        self.death_summary = None
        self.known_tiles.clear()
        self.entities.clear()
        stream: SocketStream | None = None
        try:
            with anyio.fail_after(timeout_sec):
                stream = await anyio.connect_tcp(self._host, self._port)
                self._stream = stream
                wire = self._ws.send(
                    wsproto.events.Request(host=f"{self._host}:{self._port}", target="/")
                )
                async with self._send_lock:
                    await stream.send(wire)
                while True:
                    data = await stream.receive(4096)
                    if not data:
                        raise ConnectionError("EOF during WS upgrade")
                    self._ws.receive_data(data)
                    for ev in self._ws.events():
                        if isinstance(ev, wsproto.events.AcceptConnection):
                            return
                        if isinstance(ev, wsproto.events.RejectConnection):
                            raise ConnectionError(f"WS rejected: {ev.status_code}")
        except BaseException:
            self._stream = None
            if stream is not None:
                with anyio.CancelScope(shield=True):
                    await stream.aclose()
            raise

    async def close(self) -> None:
        stream = self._stream
        if stream is None:
            return
        try:
            with anyio.move_on_after(1.0):
                async with self._send_lock:
                    if self._ws.state in (ConnectionState.OPEN, ConnectionState.REMOTE_CLOSING):
                        wire = self._ws.send(wsproto.events.CloseConnection(code=1000))
                        if wire:
                            await stream.send(wire)
        except (LocalProtocolError, anyio.ClosedResourceError, anyio.BrokenResourceError, OSError):
            pass
        finally:
            self._stream = None
            with anyio.CancelScope(shield=True):
                try:
                    await stream.aclose()
                except (anyio.ClosedResourceError, anyio.BrokenResourceError, OSError):
                    pass

    async def send_raw_bytes(self, payload: bytes) -> None:
        stream = self._require_stream()
        async with self._send_lock:
            wire = self._ws.send(wsproto.events.Message(data=payload))
            await stream.send(wire)

    async def send_msg(self, msg: ClientMsg) -> None:
        await self.send_raw_bytes(encode_msg(msg))

    async def recv_msg(self, timeout_sec: float = 3.0) -> ServerMsg:
        stream = self._require_stream()
        with anyio.fail_after(timeout_sec):
            while True:
                for ev in self._ws.events():
                    if isinstance(ev, wsproto.events.BytesMessage):
                        if len(self._msg_buf) + len(ev.data) > _MAX_BOT_MSG_BYTES:
                            self._msg_buf.clear()
                            raise ValueError(
                                f"Incoming WS message exceeds {_MAX_BOT_MSG_BYTES} bytes"
                            )
                        self._msg_buf.extend(ev.data)
                        if ev.message_finished:
                            raw = bytes(self._msg_buf)
                            self._msg_buf.clear()
                            srv = decode_server_msg(raw)
                            self._apply_local_state(srv)
                            return srv
                    elif isinstance(ev, wsproto.events.Ping):
                        async with self._send_lock:
                            if self._ws.state == ConnectionState.OPEN:
                                await stream.send(self._ws.send(ev.response()))
                    elif isinstance(ev, wsproto.events.CloseConnection):
                        try:
                            with anyio.move_on_after(1.0):
                                async with self._send_lock:
                                    if self._ws.state == ConnectionState.REMOTE_CLOSING:
                                        wire = self._ws.send(ev.response())
                                        if wire:
                                            await stream.send(wire)
                        except (
                            LocalProtocolError,
                            anyio.ClosedResourceError,
                            anyio.BrokenResourceError,
                            OSError,
                        ):
                            pass
                        raise ConnectionError(f"WS closed: {ev.code} {ev.reason}")
                data = await stream.receive(8192)
                if not data:
                    raise ConnectionError("WS EOF")
                self._ws.receive_data(data)

    def _apply_local_state(self, msg: ServerMsg) -> None:
        if isinstance(msg, AuthResult):
            self.auth_result = msg
        elif isinstance(msg, WelcomeSnapshot):
            self.welcome = msg
        elif isinstance(msg, ChunkDeltaBatch):
            for td in msg.tiles:
                self.known_tiles[(td.x, td.y)] = td
        elif isinstance(msg, EntityDeltaBatch):
            for ed in msg.entities:
                self.entities[ed.entity_id] = ed
            for rid in msg.removed_ids:
                self.entities.pop(rid, None)
        elif isinstance(msg, PlayerStatsUpdate):
            self.stats = msg
        elif isinstance(msg, DeathSummary):
            self.death_summary = msg

    async def login(
        self,
        identifier: str,
        key: str = "dev_key",
        *,
        protocol_version: int = PROTOCOL_VERSION,
        data_version: int = DEFAULT_DATA_VERSION,
        timeout_sec: float = 5.0,
    ) -> tuple[AuthResult, WelcomeSnapshot | None]:
        await self.send_msg(
            AuthLogin(
                protocol_version=protocol_version,
                identifier=identifier,
                key=key,
                data_version=data_version,
            )
        )
        auth: AuthResult | None = None
        welcome: WelcomeSnapshot | None = None
        saw_self_entity = False

        deadline = anyio.current_time() + timeout_sec
        while True:
            remaining = deadline - anyio.current_time()
            if remaining <= 0.0:
                break
            try:
                pkt = await self.recv_msg(timeout_sec=remaining)
            except TimeoutError:
                break
            if isinstance(pkt, AuthResult):
                auth = pkt
                if not auth.ok:
                    return auth, None
            elif isinstance(pkt, WelcomeSnapshot):
                welcome = pkt
                if welcome.player_entity_id in self.entities:
                    saw_self_entity = True
            elif isinstance(pkt, EntityDeltaBatch):
                if welcome is not None and any(
                    ed.entity_id == welcome.player_entity_id for ed in pkt.entities
                ):
                    saw_self_entity = True
            if auth is not None and welcome is not None and saw_self_entity:
                return auth, welcome

        if auth is None:
            raise RuntimeError("Login timed out before receiving AuthResult")
        if welcome is None:
            raise RuntimeError("Login timed out before receiving WelcomeSnapshot")
        return auth, welcome

    async def move(self, x: int, y: int) -> None:
        self._seq += 1
        await self.send_msg(PlayerMove(seq=self._seq, target_x=x, target_y=y))

    async def pickup(self, x: int, y: int) -> None:
        self._seq += 1
        await self.send_msg(TileAction(seq=self._seq, action="pickup", x=x, y=y))

    async def drop(self, x: int, y: int) -> None:
        self._seq += 1
        await self.send_msg(TileAction(seq=self._seq, action="drop", x=x, y=y))

    async def use(self, x: int, y: int) -> None:
        self._seq += 1
        await self.send_msg(TileAction(seq=self._seq, action="use", x=x, y=y))

    async def eat(self) -> None:
        self._seq += 1
        await self.send_msg(TileAction(seq=self._seq, action="eat", x=0, y=0))

    async def feed(self, x: int, y: int) -> None:
        self._seq += 1
        await self.send_msg(TileAction(seq=self._seq, action="feed", x=x, y=y))

    async def put(self, x: int, y: int) -> None:
        self._seq += 1
        await self.send_msg(TileAction(seq=self._seq, action="put", x=x, y=y))

    async def take(self, x: int, y: int, slot_index: int = -1) -> None:
        self._seq += 1
        await self.send_msg(
            TileAction(seq=self._seq, action="take", x=x, y=y, slot_index=slot_index)
        )

    async def wear(self) -> None:
        self._seq += 1
        await self.send_msg(TileAction(seq=self._seq, action="wear", x=0, y=0))

    async def unwear(self, slot_index: int = -1) -> None:
        self._seq += 1
        await self.send_msg(
            TileAction(seq=self._seq, action="unwear", x=0, y=0, slot_index=slot_index)
        )

    async def mount(self, x: int, y: int) -> None:
        self._seq += 1
        await self.send_msg(TileAction(seq=self._seq, action="mount", x=x, y=y))

    async def dismount(self, x: int, y: int) -> None:
        self._seq += 1
        await self.send_msg(TileAction(seq=self._seq, action="dismount", x=x, y=y))

    async def ping(self) -> int:
        ts = int(time.time() * 1000)
        await self.send_msg(Ping(client_ts_ms=ts))
        return ts
