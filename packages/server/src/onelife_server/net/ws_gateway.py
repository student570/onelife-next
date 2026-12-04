"""AnyIO + wsproto WebSocket gateway with 64 KiB message cap and slow-client guards."""

from __future__ import annotations

import itertools
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import cast

import anyio
import msgspec
import structlog.contextvars
import wsproto
import wsproto.events
from anyio.abc import SocketStream
from anyio.streams.memory import MemoryObjectReceiveStream
from onelife_schema import DeathSummary, decode_server_msg
from wsproto.connection import ConnectionState
from wsproto.frame_protocol import CloseReason

from onelife_server.net.ws_auth import LoginRateLimiter
from onelife_server.net.ws_gateway_conn import (
    _DEFAULT_IDLE_TIMEOUT_SEC as _DEFAULT_IDLE_TIMEOUT_SEC,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import (
    _DEFAULT_MAX_CONNECTIONS_PER_IP as _DEFAULT_MAX_CONNECTIONS_PER_IP,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import (
    _DEFAULT_MAX_FRAGMENTS_PER_MSG as _DEFAULT_MAX_FRAGMENTS_PER_MSG,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import (
    _DEFAULT_RATE_LIMIT_BURST as _DEFAULT_RATE_LIMIT_BURST,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import (
    _DEFAULT_RATE_LIMIT_PER_SEC as _DEFAULT_RATE_LIMIT_PER_SEC,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import (
    _DEFAULT_SEND_TIMEOUT_SEC as _DEFAULT_SEND_TIMEOUT_SEC,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import (
    _MAX_HANDSHAKE_BYTES as _MAX_HANDSHAKE_BYTES,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import (
    _REJECT_CONCURRENCY_LIMIT as _REJECT_CONCURRENCY_LIMIT,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import (
    _TINY_FRAGMENT_BYTES as _TINY_FRAGMENT_BYTES,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import (
    _WS_CONN_ERRORS as _WS_CONN_ERRORS,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import (
    WsSendFn as WsSendFn,
)
from onelife_server.net.ws_gateway_conn import (
    _SessionSlot as _BaseSessionSlot,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_conn import (
    enable_keepalive,
    extract_peer_ip,
    is_origin_allowed,
    is_path_allowed,
    perform_ws_upgrade,
    reject_over_capacity,
    run_writer_loop,
    send_close_bounded,
)
from onelife_server.net.ws_gateway_frame import handle_client_payload, run_reader_loop
from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickBroadcast, TickEngine

_MAX_PENDING_POST_AUTH_PACKETS: int = 256


def _is_terminal_control_packet(raw: bytes) -> bool:
    try:
        return isinstance(decode_server_msg(raw), DeathSummary)
    except (msgspec.DecodeError, ValueError):
        return False


@dataclass
class _SessionSlot(_BaseSessionSlot):
    pending_post_auth_packets: list[bytes] = field(default_factory=list)
    writer_done: anyio.Event = field(default_factory=anyio.Event)


class WSGateway:
    """WebSocket + Map-tagged MessagePack gateway with strict resource guards."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        expected_protocol_version: int,
        expected_data_version: int,
        max_connections: int,
        handshake_timeout_sec: float,
        max_ws_message_bytes: int,
        outbound_queue_size: int,
        tick_engine: TickEngine,
        persistence: PersistenceWorker,
        allowed_origins: Iterable[str] | None = None,
        allowed_paths: Iterable[str] | None = None,
        idle_timeout_sec: float = _DEFAULT_IDLE_TIMEOUT_SEC,
        max_connections_per_ip: int = _DEFAULT_MAX_CONNECTIONS_PER_IP,
        rate_limit_per_sec: float = _DEFAULT_RATE_LIMIT_PER_SEC,
        rate_limit_burst: float = _DEFAULT_RATE_LIMIT_BURST,
        max_fragments_per_msg: int = _DEFAULT_MAX_FRAGMENTS_PER_MSG,
        send_timeout_sec: float = _DEFAULT_SEND_TIMEOUT_SEC,
    ) -> None:
        if max_connections < 1:
            raise ValueError(f"max_connections must be >= 1, got {max_connections}")
        if max_ws_message_bytes < 1:
            raise ValueError(f"max_ws_message_bytes must be >= 1, got {max_ws_message_bytes}")
        if outbound_queue_size < 1:
            raise ValueError(f"outbound_queue_size must be >= 1, got {outbound_queue_size}")
        if max_connections_per_ip < 1:
            raise ValueError(f"max_connections_per_ip must be >= 1, got {max_connections_per_ip}")
        if max_fragments_per_msg < 1:
            raise ValueError(f"max_fragments_per_msg must be >= 1, got {max_fragments_per_msg}")
        for _name, _val in (
            ("handshake_timeout_sec", handshake_timeout_sec),
            ("idle_timeout_sec", idle_timeout_sec),
            ("rate_limit_per_sec", rate_limit_per_sec),
            ("rate_limit_burst", rate_limit_burst),
            ("send_timeout_sec", send_timeout_sec),
        ):
            if not (math.isfinite(_val) and _val > 0.0):
                raise ValueError(f"{_name} must be finite and > 0, got {_val!r}")
        self._host = host
        self._port = port
        self._expected_protocol_version = expected_protocol_version
        self._expected_data_version = expected_data_version
        self._max_connections = max_connections
        self._handshake_timeout_sec = handshake_timeout_sec
        self._max_ws_message_bytes = max_ws_message_bytes
        self._outbound_queue_size = outbound_queue_size
        self._tick_engine = tick_engine
        self._persistence = persistence
        self._allowed_origins: frozenset[str] = frozenset(
            o.strip().lower() for o in (allowed_origins or ()) if o.strip()
        )
        self._allowed_paths: frozenset[str] = frozenset(
            p.strip() for p in (allowed_paths or ()) if p.strip()
        )
        self._idle_timeout_sec = idle_timeout_sec
        self._max_connections_per_ip = max_connections_per_ip
        self._rate_limit_per_sec = rate_limit_per_sec
        self._rate_limit_burst = rate_limit_burst
        self._max_fragments_per_msg = max_fragments_per_msg
        self._send_timeout_sec = send_timeout_sec
        self._log = get_logger("ws_gateway")

        self._session_counter = itertools.count(1)
        self._sessions: dict[int, _BaseSessionSlot] = {}
        self._session_close_overrides: dict[int, tuple[int, str]] = {}
        self._ip_counts: dict[str, int] = {}
        self._reject_limiter = anyio.CapacityLimiter(_REJECT_CONCURRENCY_LIMIT)
        self._login_rate_limiter = LoginRateLimiter()
        self._shutting_down: bool = False
        self.bound_port: int = port

    def mark_shutting_down(self) -> None:
        self._shutting_down = True

    def connection_count(self) -> int:
        return len(self._sessions)

    def has_pending_disconnects(self) -> bool:
        return any(s.disconnect_deadline is not None for s in self._sessions.values())

    def _consume_rate_token(self, slot: _BaseSessionSlot) -> bool:
        now = anyio.current_time()
        elapsed = max(0.0, now - slot.rate_last_ts)
        slot.rate_last_ts = now
        slot.rate_tokens = min(
            self._rate_limit_burst,
            slot.rate_tokens + elapsed * self._rate_limit_per_sec,
        )
        if slot.rate_tokens < 1.0:
            return False
        slot.rate_tokens -= 1.0
        return True

    def _close_slot_gracefully(self, slot: _BaseSessionSlot, now: float) -> None:
        slot.closing = True
        if isinstance(slot, _SessionSlot) and slot.pending_post_auth_packets:
            terminal = [
                pkt for pkt in slot.pending_post_auth_packets if _is_terminal_control_packet(pkt)
            ]
            slot.pending_post_auth_packets.clear()
            for pkt in terminal:
                try:
                    slot.send_stream.send_nowait(pkt)
                except (anyio.WouldBlock, anyio.ClosedResourceError, anyio.BrokenResourceError):
                    break
        slot.send_stream.close()
        if slot.disconnect_deadline is None:
            slot.disconnect_deadline = now + 1.0

    def _mark_pending_replaced_sessions(self) -> None:
        raw_pending: object = getattr(self._tick_engine, "_pending_replaced_sids", ())
        if not isinstance(raw_pending, (list, tuple)):
            return
        now = anyio.current_time()
        for raw_sid in cast(list[object] | tuple[object, ...], raw_pending):
            if not isinstance(raw_sid, int):
                continue
            slot = self._sessions.get(raw_sid)
            if slot is None:
                continue
            self._session_close_overrides[raw_sid] = (4001, "session_replaced")
            self._close_slot_gracefully(slot, now)

    def dispatch_broadcast(self, broadcast: TickBroadcast) -> None:
        """Push per-session packets non-blockingly; disconnect slow clients or dead sessions."""
        now = anyio.current_time()
        self._mark_pending_replaced_sessions()
        for sid in broadcast.replaced_session_ids:
            slot = self._sessions.get(sid)
            if slot is None:
                continue
            self._session_close_overrides[sid] = (4001, "session_replaced")
            self._close_slot_gracefully(slot, now)
        # Force-cancel any previously marked disconnecting sessions whose grace expired
        for sid, slot in list(self._sessions.items()):
            if slot.disconnect_deadline is not None and now >= slot.disconnect_deadline:
                self._log.warning("force_evict_blocked_session", session_id=sid)
                slot.cancel_scope.cancel()

        for sid, packets in broadcast.per_session_packets.items():
            slot = self._sessions.get(sid)
            if slot is None or slot.closing:
                continue
            if not slot.authenticated:
                if not packets or not isinstance(slot, _SessionSlot):
                    continue
                pending = slot.pending_post_auth_packets
                if len(pending) + len(packets) > _MAX_PENDING_POST_AUTH_PACKETS:
                    self._log.warning(
                        "slow_client_post_auth_buffer_overflow",
                        session_id=sid,
                        buffered=len(pending),
                        incoming=len(packets),
                    )
                    pending.clear()
                    slot.closing = True
                    slot.send_stream.close()
                    slot.cancel_scope.cancel()
                    continue
                pending.extend(packets)
                continue
            for raw in packets:
                try:
                    slot.send_stream.send_nowait(raw)
                except (anyio.WouldBlock, anyio.ClosedResourceError, anyio.BrokenResourceError):
                    self._log.warning("slow_client_disconnected", session_id=sid)
                    slot.closing = True
                    slot.cancel_scope.cancel()
                    break

        for sid in broadcast.disconnect_session_ids:
            slot = self._sessions.get(sid)
            if slot is None:
                continue
            self._close_slot_gracefully(slot, now)

    async def serve(
        self, *, task_status: anyio.abc.TaskStatus[int] = anyio.TASK_STATUS_IGNORED
    ) -> None:
        listener = await anyio.create_tcp_listener(local_host=self._host, local_port=self._port)
        sock_addr = listener.extra(anyio.abc.SocketAttribute.local_address)  # noqa: S610
        self.bound_port = int(sock_addr[1])
        task_status.started(self.bound_port)
        self._log.info("ws_gateway_listening", host=self._host, port=self.bound_port)
        async with listener:
            await listener.serve(self._handle_connection)

    @staticmethod
    def _extract_peer_ip(stream: SocketStream) -> str:
        return extract_peer_ip(stream)

    @staticmethod
    def _enable_keepalive(stream: SocketStream) -> None:
        enable_keepalive(stream)

    async def _handle_connection(self, stream: SocketStream) -> None:
        session_id = next(self._session_counter)
        peer_ip = self._extract_peer_ip(stream)
        self._enable_keepalive(stream)

        send_stream, recv_stream = anyio.create_memory_object_stream[bytes](
            max_buffer_size=self._outbound_queue_size
        )
        ws = wsproto.WSConnection(wsproto.ConnectionType.SERVER)
        send_lock = anyio.Lock()

        async def _ws_send(event: wsproto.events.Event) -> None:
            async with send_lock:
                if isinstance(event, wsproto.events.CloseConnection):
                    if ws.state not in (
                        ConnectionState.OPEN,
                        ConnectionState.REMOTE_CLOSING,
                    ):
                        return
                elif ws.state != ConnectionState.OPEN:
                    return
                wire = ws.send(event)
                if wire:
                    with anyio.fail_after(self._send_timeout_sec):
                        await stream.send(wire)

        with (
            structlog.contextvars.bound_contextvars(session_id=session_id, peer_ip=peer_ip),
            anyio.CancelScope() as conn_scope,
        ):
            slot = _SessionSlot(
                session_id=session_id,
                send_stream=send_stream,
                cancel_scope=conn_scope,
                peer_ip=peer_ip,
                rate_tokens=self._rate_limit_burst,
                rate_last_ts=anyio.current_time(),
            )
            ip_counted = False
            try:
                async with stream:
                    if (
                        len(self._sessions) >= self._max_connections
                        or self._ip_counts.get(peer_ip, 0) >= self._max_connections_per_ip
                    ):
                        self._log.warning(
                            "ws_connection_rejected_capacity",
                            session_id=session_id,
                            peer_ip=peer_ip,
                            total_connections=len(self._sessions),
                            ip_connections=self._ip_counts.get(peer_ip, 0),
                        )
                        await self._reject_over_capacity(stream, ws)
                        return

                    self._sessions[session_id] = slot
                    self._ip_counts[peer_ip] = self._ip_counts.get(peer_ip, 0) + 1
                    ip_counted = True

                    accepted = await self._perform_ws_upgrade(stream, ws)
                    if not accepted:
                        return

                    async with anyio.create_task_group() as tg:
                        tg.start_soon(
                            self._writer_loop,
                            recv_stream,
                            _ws_send,
                            tg.cancel_scope,
                            session_id,
                            slot.writer_done,
                        )
                        await self._reader_loop(stream, ws, slot, _ws_send, tg.cancel_scope)
                        if slot.closing:
                            with anyio.move_on_after(1.0):
                                await slot.writer_done.wait()
                        tg.cancel_scope.cancel()
            except* _WS_CONN_ERRORS as eg:
                self._log.debug(
                    "ws_connection_closed_with_error",
                    session_id=session_id,
                    errors=[type(e).__name__ for e in eg.exceptions],
                )
            except* Exception as eg:
                self._log.error(
                    "ws_connection_unhandled_error",
                    session_id=session_id,
                    errors=[f"{type(e).__name__}: {e}" for e in eg.exceptions],
                    exc_info=True,
                )
            finally:
                self._sessions.pop(session_id, None)
                self._session_close_overrides.pop(session_id, None)
                slot.pending_post_auth_packets.clear()
                if ip_counted:
                    rem = self._ip_counts.get(peer_ip, 1) - 1
                    if rem <= 0:
                        self._ip_counts.pop(peer_ip, None)
                    else:
                        self._ip_counts[peer_ip] = rem
                send_stream.close()
                recv_stream.close()
                if slot.authenticated:
                    self._tick_engine.handle_player_disconnect(
                        session_id, force_drop=self._shutting_down
                    )

    async def _reject_over_capacity(self, stream: SocketStream, ws: wsproto.WSConnection) -> None:
        await reject_over_capacity(stream, ws, self._reject_limiter)

    def _is_origin_allowed(self, req: wsproto.events.Request) -> bool:
        return is_origin_allowed(req, self._allowed_origins)

    def _is_path_allowed(self, req: wsproto.events.Request) -> bool:
        return is_path_allowed(req, self._allowed_paths)

    async def _perform_ws_upgrade(
        self,
        stream: SocketStream,
        ws: wsproto.WSConnection,
    ) -> bool:
        return await perform_ws_upgrade(
            stream,
            ws,
            handshake_timeout_sec=self._handshake_timeout_sec,
            allowed_paths=self._allowed_paths,
            allowed_origins=self._allowed_origins,
            log=self._log,
        )

    async def _writer_loop(
        self,
        recv_stream: MemoryObjectReceiveStream[bytes],
        ws_send: WsSendFn,
        tg_cancel_scope: anyio.CancelScope,
        session_id: int | None = None,
        writer_done: anyio.Event | None = None,
    ) -> None:
        async def _send_with_close_override(event: wsproto.events.Event) -> None:
            if session_id is not None and isinstance(event, wsproto.events.CloseConnection):
                override = self._session_close_overrides.get(session_id)
                if override is not None:
                    code, reason = override
                    event = wsproto.events.CloseConnection(code=code, reason=reason)
            await ws_send(event)

        try:
            await run_writer_loop(
                recv_stream, _send_with_close_override, tg_cancel_scope, self._log
            )
        finally:
            if writer_done is not None:
                writer_done.set()

    async def _reader_loop(
        self,
        stream: SocketStream,
        ws: wsproto.WSConnection,
        slot: _SessionSlot,
        ws_send: WsSendFn,
        tg_cancel_scope: anyio.CancelScope,
    ) -> None:
        await run_reader_loop(
            stream=stream,
            ws=ws,
            slot=slot,
            ws_send=ws_send,
            tg_cancel_scope=tg_cancel_scope,
            idle_timeout_sec=self._idle_timeout_sec,
            handshake_timeout_sec=self._handshake_timeout_sec,
            max_fragments_per_msg=self._max_fragments_per_msg,
            max_ws_message_bytes=self._max_ws_message_bytes,
            consume_rate_token=self._consume_rate_token,
            handle_payload=self._handle_payload,
            log=self._log,
        )

    async def _send_close_bounded(self, ws_send: WsSendFn, code: CloseReason, reason: str) -> None:
        await send_close_bounded(ws_send, code, reason)

    async def _handle_payload(
        self,
        payload: bytes,
        slot: _BaseSessionSlot,
        ws_send: WsSendFn,
    ) -> bool:
        pending = slot.pending_post_auth_packets if isinstance(slot, _SessionSlot) else None
        ok = await handle_client_payload(
            payload=payload,
            slot=slot,
            ws_send=ws_send,
            expected_protocol_version=self._expected_protocol_version,
            expected_data_version=self._expected_data_version,
            persistence=self._persistence,
            tick_engine=self._tick_engine,
            login_rate_limiter=self._login_rate_limiter,
            log=self._log,
            pending_post_auth_packets=pending,
        )
        self._mark_pending_replaced_sessions()
        return ok
