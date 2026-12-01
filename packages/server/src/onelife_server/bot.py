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


class HeadlessBot:
    """Minimal AnyIO + wsproto client speaking Map-tagged MessagePack."""

    def __init__(self, host: str, port: int) -> None:
        self._host = host
        self._port = port
        self._stream: SocketStream | None = None
        self._ws = wsproto.WSConnection(wsproto.ConnectionType.CLIENT)
        self._seq = 0
        self._msg_buf = bytearray()
        self.auth_result: AuthResult | None = None
        self.welcome: WelcomeSnapshot | None = None
        self.stats: PlayerStatsUpdate | None = None
        self.death_summary: DeathSummary | None = None
        self.known_tiles: dict[tuple[int, int], TileDelta] = {}
        self.entities: dict[int, EntityDelta] = {}

    async def connect(self) -> None:
        self._stream = await anyio.connect_tcp(self._host, self._port)
        wire = self._ws.send(wsproto.events.Request(host=f"{self._host}:{self._port}", target="/"))
        await self._stream.send(wire)
        while True:
            data = await self._stream.receive(4096)
            if not data:
                raise ConnectionError("EOF during WS upgrade")
            self._ws.receive_data(data)
            for ev in self._ws.events():
                if isinstance(ev, wsproto.events.AcceptConnection):
                    return
                if isinstance(ev, wsproto.events.RejectConnection):
                    raise ConnectionError(f"WS rejected: {ev.status_code}")

    async def close(self) -> None:
        if self._stream is None:
            return
        with anyio.move_on_after(1.0):
            wire = self._ws.send(wsproto.events.CloseConnection(code=1000))
            await self._stream.send(wire)
        await self._stream.aclose()
        self._stream = None

    async def send_raw_bytes(self, payload: bytes) -> None:
        assert self._stream is not None
        wire = self._ws.send(wsproto.events.Message(data=payload))
        await self._stream.send(wire)

    async def send_msg(self, msg: ClientMsg) -> None:
        await self.send_raw_bytes(encode_msg(msg))

    async def recv_msg(self, timeout_sec: float = 3.0) -> ServerMsg:
        assert self._stream is not None
        with anyio.fail_after(timeout_sec):
            while True:
                for ev in self._ws.events():
                    if isinstance(ev, wsproto.events.BytesMessage):
                        self._msg_buf.extend(ev.data)
                        if ev.message_finished:
                            raw = bytes(self._msg_buf)
                            self._msg_buf.clear()
                            srv = decode_server_msg(raw)
                            self._apply_local_state(srv)
                            return srv
                    elif isinstance(ev, wsproto.events.Ping):
                        await self._stream.send(self._ws.send(ev.response()))
                    elif isinstance(ev, wsproto.events.CloseConnection):
                        raise ConnectionError(f"WS closed: {ev.code} {ev.reason}")
                data = await self._stream.receive(8192)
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
        data_version: int = 441,
    ) -> tuple[AuthResult, WelcomeSnapshot | None]:
        await self.send_msg(
            AuthLogin(
                protocol_version=protocol_version,
                identifier=identifier,
                key=key,
                data_version=data_version,
            )
        )
        auth = await self.recv_msg()
        assert isinstance(auth, AuthResult)
        if not auth.ok:
            return auth, None
        welcome = await self.recv_msg()
        assert isinstance(welcome, WelcomeSnapshot)
        # Drain initial AOI chunk batches and entity snapshot until tick delta settles
        with anyio.move_on_after(0.5):
            while True:
                pkt = await self.recv_msg(timeout_sec=0.2)
                if isinstance(pkt, EntityDeltaBatch):
                    break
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
