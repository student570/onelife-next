"""AnyIO + wsproto WebSocket gateway with 64 KiB message cap and slow-client guards."""

from __future__ import annotations

import itertools
import math
import socket
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

import anyio
import msgspec
import structlog.contextvars
import wsproto
import wsproto.events
from anyio.abc import SocketStream
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from onelife_schema import (
    AuthLogin,
    Ping,
    Pong,
    decode_client_msg,
    encode_msg,
    validate_client_msg_bounds,
)
from wsproto.connection import ConnectionState
from wsproto.frame_protocol import CloseReason
from wsproto.utilities import LocalProtocolError, RemoteProtocolError

from onelife_server.net.ws_auth import LoginRateLimiter, handle_unauthenticated_login
from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickBroadcast, TickEngine

WsSendFn = Callable[[wsproto.events.Event], Awaitable[None]]

_WS_CONN_ERRORS = (
    RemoteProtocolError,
    LocalProtocolError,
    anyio.EndOfStream,
    anyio.ClosedResourceError,
    anyio.BrokenResourceError,
    TimeoutError,
    OSError,
)

_DEFAULT_MAX_CONNECTIONS_PER_IP: int = 16
_DEFAULT_RATE_LIMIT_PER_SEC: float = 60.0
_DEFAULT_RATE_LIMIT_BURST: float = 120.0
_DEFAULT_MAX_FRAGMENTS_PER_MSG: int = 32
_DEFAULT_IDLE_TIMEOUT_SEC: float = 60.0
_DEFAULT_SEND_TIMEOUT_SEC: float = 5.0
_REJECT_CONCURRENCY_LIMIT: int = 32
_MAX_HANDSHAKE_BYTES: int = 16384


@dataclass
class _SessionSlot:
    session_id: int
    send_stream: MemoryObjectSendStream[bytes]
    cancel_scope: anyio.CancelScope
    peer_ip: str = ""
    authenticated: bool = False
    rate_tokens: float = _DEFAULT_RATE_LIMIT_BURST
    rate_last_ts: float = 0.0
    disconnect_deadline: float | None = None
    closing: bool = False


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
        self._sessions: dict[int, _SessionSlot] = {}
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

    def _consume_rate_token(self, slot: _SessionSlot) -> bool:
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

    def dispatch_broadcast(self, broadcast: TickBroadcast) -> None:
        """Push per-session packets non-blockingly; disconnect slow clients or dead sessions."""
        now = anyio.current_time()
        # Force-cancel any previously marked disconnecting sessions whose grace expired
        for sid, slot in list(self._sessions.items()):
            if slot.disconnect_deadline is not None and now >= slot.disconnect_deadline:
                self._log.warning("force_evict_blocked_session", session_id=sid)
                slot.cancel_scope.cancel()

        for sid, packets in broadcast.per_session_packets.items():
            slot = self._sessions.get(sid)
            if slot is None or slot.closing:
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
            slot.closing = True
            slot.send_stream.close()
            if sid not in broadcast.per_session_packets or slot.disconnect_deadline is not None:
                slot.cancel_scope.cancel()
            else:
                slot.disconnect_deadline = now + 1.0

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
        remote = stream.extra(anyio.abc.SocketAttribute.remote_address, None)  # noqa: S610
        if isinstance(remote, (tuple, list)) and remote:
            return str(remote[0])
        return "unknown"

    @staticmethod
    def _enable_keepalive(stream: SocketStream) -> None:
        raw_sock = stream.extra(anyio.abc.SocketAttribute.raw_socket, None)  # noqa: S610
        if raw_sock is not None:
            try:
                raw_sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            except OSError:
                pass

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
                        tg.start_soon(self._writer_loop, recv_stream, _ws_send, tg.cancel_scope)
                        await self._reader_loop(stream, ws, slot, _ws_send, tg.cancel_scope)
                        tg.cancel_scope.cancel()
            except* _WS_CONN_ERRORS as eg:
                self._log.debug(
                    "ws_connection_closed_with_error",
                    session_id=session_id,
                    errors=[type(e).__name__ for e in eg.exceptions],
                )
            finally:
                self._sessions.pop(session_id, None)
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
        try:
            self._reject_limiter.acquire_nowait()
        except anyio.WouldBlock:
            return
        try:
            with anyio.move_on_after(1.0):
                data = await stream.receive(4096)
                if not data:
                    return
                ws.receive_data(data)
                for ev in ws.events():
                    if isinstance(ev, wsproto.events.Request):
                        wire = ws.send(
                            wsproto.events.RejectConnection(
                                status_code=503,
                                headers=[(b"content-type", b"text/plain")],
                                has_body=True,
                            )
                        )
                        wire += ws.send(
                            wsproto.events.RejectData(data=b"server_full", body_finished=True)
                        )
                        await stream.send(wire)
                        return
        except _WS_CONN_ERRORS:
            return
        finally:
            self._reject_limiter.release()

    def _is_origin_allowed(self, req: wsproto.events.Request) -> bool:
        if not self._allowed_origins:
            return True
        origins = [
            v.decode("latin-1").strip().lower()
            for k, v in req.extra_headers
            if k.lower() == b"origin"
        ]
        if len(origins) != 1:
            return False
        return bool(origins[0]) and origins[0] in self._allowed_origins

    def _is_path_allowed(self, req: wsproto.events.Request) -> bool:
        target_path = req.target.split("?", 1)[0]
        if not target_path.startswith("/"):
            return False
        if not self._allowed_paths:
            return True
        return target_path in self._allowed_paths

    async def _perform_ws_upgrade(
        self,
        stream: SocketStream,
        ws: wsproto.WSConnection,
    ) -> bool:
        try:
            total_handshake_bytes = 0
            with anyio.move_on_after(self._handshake_timeout_sec) as scope:
                while True:
                    data = await stream.receive(4096)
                    if not data:
                        return False
                    total_handshake_bytes += len(data)
                    if total_handshake_bytes > _MAX_HANDSHAKE_BYTES:
                        self._log.warning(
                            "ws_upgrade_headers_too_large",
                            received_bytes=total_handshake_bytes,
                        )
                        return False
                    ws.receive_data(data)
                    for ev in ws.events():
                        if isinstance(ev, wsproto.events.Request):
                            if not self._is_path_allowed(ev):
                                self._log.warning("ws_path_rejected", path=ev.target)
                                wire = ws.send(
                                    wsproto.events.RejectConnection(
                                        status_code=404,
                                        headers=[(b"content-type", b"text/plain")],
                                        has_body=True,
                                    )
                                )
                                wire += ws.send(
                                    wsproto.events.RejectData(
                                        data=b"path_not_allowed", body_finished=True
                                    )
                                )
                                await stream.send(wire)
                                return False
                            if not self._is_origin_allowed(ev):
                                self._log.warning("ws_origin_rejected")
                                wire = ws.send(
                                    wsproto.events.RejectConnection(
                                        status_code=403,
                                        headers=[(b"content-type", b"text/plain")],
                                        has_body=True,
                                    )
                                )
                                wire += ws.send(
                                    wsproto.events.RejectData(
                                        data=b"origin_not_allowed", body_finished=True
                                    )
                                )
                                await stream.send(wire)
                                return False
                            wire = ws.send(wsproto.events.AcceptConnection())
                            await stream.send(wire)
                            return True
            if scope.cancelled_caught:
                self._log.info("ws_upgrade_timeout")
        except (RemoteProtocolError, LocalProtocolError) as exc:
            self._log.warning("ws_upgrade_protocol_error", error=str(exc))
        except (
            anyio.EndOfStream,
            anyio.ClosedResourceError,
            anyio.BrokenResourceError,
            TimeoutError,
            OSError,
        ):
            pass
        return False

    async def _writer_loop(
        self,
        recv_stream: MemoryObjectReceiveStream[bytes],
        ws_send: WsSendFn,
        tg_cancel_scope: anyio.CancelScope,
    ) -> None:
        try:
            async with recv_stream:
                async for payload in recv_stream:
                    await ws_send(wsproto.events.Message(data=payload))
            with anyio.move_on_after(1.0):
                await ws_send(
                    wsproto.events.CloseConnection(
                        code=CloseReason.NORMAL_CLOSURE, reason="session_ended"
                    )
                )
        except (RemoteProtocolError, LocalProtocolError) as exc:
            self._log.warning("ws_writer_protocol_error", error=str(exc))
        except (anyio.ClosedResourceError, anyio.BrokenResourceError, TimeoutError, OSError):
            pass
        finally:
            tg_cancel_scope.cancel()

    async def _reader_loop(
        self,
        stream: SocketStream,
        ws: wsproto.WSConnection,
        slot: _SessionSlot,
        ws_send: WsSendFn,
        tg_cancel_scope: anyio.CancelScope,
    ) -> None:
        msg_buf = bytearray()
        frag_count = 0
        awaiting_pong = False
        half_idle_sec = self._idle_timeout_sec / 2.0
        now_start = anyio.current_time()
        auth_deadline = now_start + self._handshake_timeout_sec
        last_activity = now_start

        try:
            while True:
                # Drain any already-buffered / pipelined WS events before awaiting more bytes
                for ev in ws.events():
                    if isinstance(ev, wsproto.events.Pong):
                        if not self._consume_rate_token(slot):
                            self._log.warning("ws_rate_limited", session_id=slot.session_id)
                            await self._send_close_bounded(
                                ws_send, CloseReason.POLICY_VIOLATION, "rate_limit_exceeded"
                            )
                            return
                        if slot.authenticated:
                            awaiting_pong = False
                            last_activity = anyio.current_time()
                    elif isinstance(ev, wsproto.events.Ping):
                        if not self._consume_rate_token(slot):
                            self._log.warning("ws_rate_limited", session_id=slot.session_id)
                            await self._send_close_bounded(
                                ws_send, CloseReason.POLICY_VIOLATION, "rate_limit_exceeded"
                            )
                            return
                        if slot.authenticated:
                            awaiting_pong = False
                            last_activity = anyio.current_time()
                            await ws_send(ev.response())
                        else:
                            with anyio.move_on_at(auth_deadline) as ping_scope:
                                await ws_send(ev.response())
                            if ping_scope.cancelled_caught:
                                await self._send_close_bounded(
                                    ws_send, CloseReason.POLICY_VIOLATION, "auth_timeout"
                                )
                                return
                    elif isinstance(ev, wsproto.events.CloseConnection):
                        with anyio.move_on_after(1.0):
                            await ws_send(ev.response())
                        return
                    elif isinstance(ev, wsproto.events.TextMessage):
                        await self._send_close_bounded(
                            ws_send, CloseReason.UNSUPPORTED_DATA, "binary_msgpack_only"
                        )
                        return
                    elif isinstance(ev, wsproto.events.BytesMessage):
                        frag_count += 1
                        if frag_count > self._max_fragments_per_msg:
                            self._log.warning(
                                "ws_too_many_fragments",
                                session_id=slot.session_id,
                                frag_count=frag_count,
                            )
                            await self._send_close_bounded(
                                ws_send, CloseReason.POLICY_VIOLATION, "too_many_fragments"
                            )
                            return
                        if len(msg_buf) + len(ev.data) > self._max_ws_message_bytes:
                            self._log.warning(
                                "ws_message_too_large",
                                session_id=slot.session_id,
                                accumulated_bytes=len(msg_buf) + len(ev.data),
                            )
                            await self._send_close_bounded(
                                ws_send,
                                CloseReason.MESSAGE_TOO_BIG,
                                f"message_exceeds_{self._max_ws_message_bytes}_bytes",
                            )
                            return
                        msg_buf.extend(ev.data)
                        if ev.message_finished:
                            payload = bytes(msg_buf)
                            msg_buf.clear()
                            frag_count = 0
                            if not self._consume_rate_token(slot):
                                self._log.warning("ws_rate_limited", session_id=slot.session_id)
                                await self._send_close_bounded(
                                    ws_send, CloseReason.POLICY_VIOLATION, "rate_limit_exceeded"
                                )
                                return
                            if not slot.authenticated:
                                keep_open = False
                                with anyio.move_on_at(auth_deadline) as handle_scope:
                                    keep_open = await self._handle_payload(payload, slot, ws_send)
                                if handle_scope.cancelled_caught:
                                    self._log.info("ws_auth_timeout", session_id=slot.session_id)
                                    await self._send_close_bounded(
                                        ws_send, CloseReason.POLICY_VIOLATION, "auth_timeout"
                                    )
                                    return
                                if keep_open and slot.authenticated:
                                    awaiting_pong = False
                                    last_activity = anyio.current_time()
                            else:
                                awaiting_pong = False
                                last_activity = anyio.current_time()
                                keep_open = await self._handle_payload(payload, slot, ws_send)
                            if not keep_open:
                                return

                chunk = b""
                if not slot.authenticated:
                    with anyio.move_on_at(auth_deadline) as auth_scope:
                        chunk = await stream.receive(8192)
                    if auth_scope.cancelled_caught:
                        self._log.info("ws_auth_timeout", session_id=slot.session_id)
                        await self._send_close_bounded(
                            ws_send, CloseReason.POLICY_VIOLATION, "auth_timeout"
                        )
                        return
                else:
                    idle_deadline = last_activity + (
                        self._idle_timeout_sec if awaiting_pong else half_idle_sec
                    )
                    with anyio.move_on_at(idle_deadline) as idle_scope:
                        chunk = await stream.receive(8192)
                    if idle_scope.cancelled_caught:
                        if not awaiting_pong:
                            awaiting_pong = True
                            await ws_send(wsproto.events.Ping(payload=b"keepalive"))
                            continue
                        self._log.info(
                            "ws_idle_timeout",
                            session_id=slot.session_id,
                            peer_ip=slot.peer_ip,
                        )
                        await self._send_close_bounded(
                            ws_send, CloseReason.GOING_AWAY, "idle_timeout"
                        )
                        return

                if not chunk:
                    return
                ws.receive_data(chunk)
        except (RemoteProtocolError, LocalProtocolError) as exc:
            self._log.warning(
                "ws_reader_protocol_error", session_id=slot.session_id, error=str(exc)
            )
        except (
            anyio.EndOfStream,
            anyio.ClosedResourceError,
            anyio.BrokenResourceError,
            TimeoutError,
            OSError,
        ):
            pass
        finally:
            tg_cancel_scope.cancel()

    async def _send_close_bounded(self, ws_send: WsSendFn, code: CloseReason, reason: str) -> None:
        with anyio.move_on_after(1.0):
            await ws_send(wsproto.events.CloseConnection(code=code, reason=reason))

    async def _handle_payload(
        self,
        payload: bytes,
        slot: _SessionSlot,
        ws_send: WsSendFn,
    ) -> bool:
        if slot.closing:
            return True
        try:
            msg = decode_client_msg(payload)
        except (msgspec.DecodeError, ValueError) as exc:
            self._log.warning("invalid_client_payload", session_id=slot.session_id, error=str(exc))
            await self._send_close_bounded(
                ws_send, CloseReason.INVALID_FRAME_PAYLOAD_DATA, "invalid_msgpack"
            )
            return False

        if slot.authenticated and isinstance(msg, AuthLogin):
            self._log.warning("duplicate_auth_login", session_id=slot.session_id)
            await self._send_close_bounded(
                ws_send, CloseReason.POLICY_VIOLATION, "already_authenticated"
            )
            return False

        try:
            validate_client_msg_bounds(msg)
        except ValueError as exc:
            self._log.warning("invalid_client_payload", session_id=slot.session_id, error=str(exc))
            await self._send_close_bounded(
                ws_send, CloseReason.INVALID_FRAME_PAYLOAD_DATA, "invalid_msgpack"
            )
            return False

        if not slot.authenticated:
            ok = await handle_unauthenticated_login(
                msg=msg,
                session_id=slot.session_id,
                send_stream=slot.send_stream,
                ws_send=ws_send,
                send_close_bounded=self._send_close_bounded,
                expected_protocol_version=self._expected_protocol_version,
                expected_data_version=self._expected_data_version,
                persistence=self._persistence,
                tick_engine=self._tick_engine,
                peer_ip=slot.peer_ip,
                rate_limiter=self._login_rate_limiter,
            )
            if ok:
                slot.authenticated = True
            return ok

        if isinstance(msg, Ping):
            try:
                with anyio.fail_after(1.0):
                    await slot.send_stream.send(
                        encode_msg(
                            Pong(
                                client_ts_ms=msg.client_ts_ms,
                                server_ts_ms=int(time.time() * 1000),
                            )
                        )
                    )
            except (TimeoutError, anyio.ClosedResourceError, anyio.BrokenResourceError):
                return False
            return True

        # Admission Control before accepting state-mutating commands that emit append events
        from onelife_schema import PlayerMove, SayChat

        is_state_mutating_say = False
        if isinstance(msg, SayChat):
            s_txt = msg.text.strip()
            s_up = s_txt.upper()
            is_state_mutating_say = bool(s_txt) and (
                s_txt.startswith("/")
                or s_up.startswith("I AM")
                or s_up.startswith("YOU ARE")
                or s_up.startswith("CURSE")
                or s_up.startswith("FORGIVE")
            )
        bp_exempt = isinstance(msg, PlayerMove) or (
            isinstance(msg, SayChat) and not is_state_mutating_say
        )
        if not bp_exempt and not self._persistence.can_accept_event():
            await self._send_close_bounded(
                ws_send, CloseReason.TRY_AGAIN_LATER, "persistence_backpressure"
            )
            return False

        self._tick_engine.enqueue_command(slot.session_id, msg)
        return True
