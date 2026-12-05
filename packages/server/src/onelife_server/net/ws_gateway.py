"""AnyIO + wsproto WebSocket gateway with 64 KiB message cap and slow-client guards."""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import anyio
import msgspec
import structlog.contextvars
import wsproto
import wsproto.events
from anyio.abc import SocketStream
from anyio.streams.memory import MemoryObjectReceiveStream
from onelife_schema import (
    ChunkDeltaBatch,
    DeathSummary,
    RoleLevel,
    ServerWorldBundle,
    decode_client_msg,
    decode_server_msg,
)
from wsproto.connection import ConnectionState
from wsproto.frame_protocol import CloseReason
from wsproto.utilities import LocalProtocolError, RemoteProtocolError

from onelife_server.net import ws_gateway_conn as _conn
from onelife_server.net.ws_auth import (
    LoginRateLimiter,
    handle_unauthenticated_login,
    resolve_tutorial_factory,
)
from onelife_server.net.ws_gateway_conn import WsSendFn
from onelife_server.net.ws_gateway_conn import (
    _SessionSlot as _BaseSessionSlot,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.net.ws_gateway_frame import handle_client_payload, run_reader_loop
from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.entities import PlayerEntity
from onelife_server.world.tick_engine import TickBroadcast, TickEngine

_MAX_PENDING_POST_AUTH_PACKETS: int = 256
_WS_CONN_ERRORS = (
    RemoteProtocolError,
    LocalProtocolError,
    anyio.EndOfStream,
    anyio.ClosedResourceError,
    anyio.BrokenResourceError,
    TimeoutError,
    OSError,
)


def _is_terminal_control_packet(raw: bytes) -> bool:
    try:
        return isinstance(decode_server_msg(raw), DeathSummary)
    except (msgspec.DecodeError, ValueError):
        return False


@dataclass
class _SessionSlot(_BaseSessionSlot):
    pending_post_auth_packets: list[bytes] = field(default_factory=list)
    writer_done: anyio.Event = field(default_factory=anyio.Event)
    is_tutorial: bool = False


def _norm_keys(account_key: str, soul_id: str | None = None) -> frozenset[str]:
    return frozenset(k for k in (account_key.strip().lower(), (soul_id or "").strip().lower()) if k)


class WSGateway:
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
        idle_timeout_sec: float = 60.0,
        max_connections_per_ip: int = 16,
        rate_limit_per_sec: float = 60.0,
        rate_limit_burst: float = 120.0,
        max_fragments_per_msg: int = 32,
        send_timeout_sec: float = 5.0,
        world_bundle: ServerWorldBundle | None = None,
        data7_dir: Path | None = None,
        tutorial_engine_factory: Callable[..., TickEngine] | None = None,
        max_tutorial_engines: int = 16,
    ) -> None:
        iv = (max_connections, max_ws_message_bytes, outbound_queue_size, max_connections_per_ip)
        if min(*iv, max_fragments_per_msg, max_tutorial_engines) < 1:
            raise ValueError("WSGateway integer limits must be >= 1")
        fv = (handshake_timeout_sec, idle_timeout_sec, rate_limit_per_sec, rate_limit_burst)
        if any(not (math.isfinite(v) and v > 0.0) for v in (*fv, send_timeout_sec)):
            raise ValueError("WSGateway float limits must be finite and > 0")
        self._host, self._port, self.bound_port = host, port, port
        self._expected_protocol_version = expected_protocol_version
        self._expected_data_version = expected_data_version
        self._max_connections, self._outbound_queue_size = max_connections, outbound_queue_size
        self._max_connections_per_ip = max_connections_per_ip
        self._handshake_timeout_sec = handshake_timeout_sec
        self._idle_timeout_sec, self._send_timeout_sec = idle_timeout_sec, send_timeout_sec
        self._max_ws_message_bytes = max_ws_message_bytes
        self._tick_engine, self._persistence = tick_engine, persistence
        self._world_bundle, self._data7_dir = world_bundle, data7_dir
        self._tutorial_engine_factory = tutorial_engine_factory
        self._max_tutorial_engines, self._shutting_down = max_tutorial_engines, False
        ao = allowed_origins or ()
        self._allowed_origins = frozenset(o.strip().lower() for o in ao if o.strip())
        self._allowed_paths = frozenset(p.strip() for p in (allowed_paths or ()) if p.strip())
        self._rate_limit_per_sec, self._rate_limit_burst = rate_limit_per_sec, rate_limit_burst
        self._max_fragments_per_msg = max_fragments_per_msg
        self._log, self._session_counter = get_logger("ws_gateway"), itertools.count(1)
        self._sessions: dict[int, _BaseSessionSlot] = {}
        self._tutorial_engines: dict[int, TickEngine] = {}
        self._session_accounts: dict[int, frozenset[str]] = {}
        self._session_close_overrides: dict[int, tuple[int, str]] = {}
        self._ip_counts: dict[str, int] = {}
        self._reject_limiter = anyio.CapacityLimiter(32)
        self._login_rate_limiter = LoginRateLimiter()

    def mark_shutting_down(self) -> None:
        self._shutting_down = True

    def connection_count(self) -> int:
        return len(self._sessions)

    def has_pending_disconnects(self) -> bool:
        return any(s.disconnect_deadline is not None for s in self._sessions.values())

    def kick_account_sessions(
        self,
        account_key: str,
        soul_id: str | None = None,
        *,
        close_code: int | None = None,
        close_reason: str = "account_kicked",
        exclude_session_id: int | None = None,
    ) -> int:
        if not (targets := _norm_keys(account_key, soul_id)):
            return 0
        kicked = 0
        for sid, keys in list(self._session_accounts.items()):
            if sid == exclude_session_id or not (keys & targets):
                continue
            self._session_accounts.pop(sid, None)
            if (tut := self._tutorial_engines.pop(sid, None)) is not None:
                tut.handle_player_disconnect(sid, force_drop=True)
            if (slot := self._sessions.get(sid)) is not None:
                if close_code is not None:
                    self._session_close_overrides[sid] = (close_code, close_reason)
                self._close_slot_gracefully(slot, anyio.current_time())
            kicked += 1
        return kicked

    def _kick_rep(self, k: str, s: str | None, sid: int) -> None:
        self.kick_account_sessions(
            k, s, close_code=4001, close_reason="session_replaced", exclude_session_id=sid
        )

    def _on_account_authenticated(self, sid: int, account_key: str, soul_id: str | None) -> None:
        if keys := _norm_keys(account_key, soul_id):
            self._kick_rep(account_key, soul_id, sid)
            self._session_accounts[sid] = keys

    def _spawn_tutorial_session(
        self,
        session_id: int,
        identifier: str,
        tutorial_mode: int,
        role: RoleLevel,
        soul_id: str | None,
        account_email: str,
        account_key: str,
    ) -> tuple[PlayerEntity, list[ChunkDeltaBatch], TickEngine]:
        if len(self._tutorial_engines) >= self._max_tutorial_engines:
            if (targets := _norm_keys(account_email, soul_id)) and any(
                sid != session_id and (self._session_accounts.get(sid, frozenset()) & targets)
                for sid in self._tutorial_engines
            ):
                self._kick_rep(account_email, soul_id, session_id)
            if len(self._tutorial_engines) >= self._max_tutorial_engines:
                raise RuntimeError("tutorial_capacity_full")
        bundle: object = self._world_bundle or getattr(self._tick_engine, "_world_bundle", None)
        if not isinstance(bundle, ServerWorldBundle):
            raise RuntimeError("ServerWorldBundle unavailable for tutorial engine")
        kw: dict[str, object] = {
            "tutorial_mode": tutorial_mode,
            "data7_dir": self._data7_dir,
            "on_tutorial_completed": lambda k="": (
                self._persistence.enqueue_tutorial_completed(t)
                if (t := k.strip().lower() or account_key)
                else None
            ),
        }
        if self._tutorial_engine_factory is None:
            kw["transition_index"] = self._tick_engine._transition_index  # pyright: ignore[reportPrivateUsage]
            kw["edible_canonical_ids"] = self._tick_engine._edible_canonical_ids  # pyright: ignore[reportPrivateUsage]
        engine = (self._tutorial_engine_factory or resolve_tutorial_factory())(bundle, **kw)
        ent, aoi = engine.spawn_player_session(
            session_id, identifier, role=role, soul_id=soul_id, account_email=account_email
        )
        self._tutorial_engines[session_id] = engine
        if isinstance(slot := self._sessions.get(session_id), _SessionSlot):
            slot.is_tutorial = True
        return ent, aoi, engine

    async def step_tutorial_engines(self, now_ms: int | None = None) -> None:
        _ = now_ms
        for sid, engine in list(self._tutorial_engines.items()):
            if (slot := self._sessions.get(sid)) is None:
                self._tutorial_engines.pop(sid, None)
            elif not slot.closing:
                try:
                    if (b := engine.step_once()).per_session_packets or b.disconnect_session_ids:
                        self.dispatch_broadcast(b)
                except Exception as exc:
                    err = f"{type(exc).__name__}: {exc}"
                    self._log.error("tutorial_engine_step_failed", session_id=sid, error=err)
                    self._tutorial_engines.pop(sid, None)
                    self._close_slot_gracefully(slot, anyio.current_time())

    def _consume_rate_token(self, slot: _BaseSessionSlot) -> bool:
        now = anyio.current_time()
        elapsed = max(0.0, now - slot.rate_last_ts)
        slot.rate_last_ts = now
        tokens = min(self._rate_limit_burst, slot.rate_tokens + elapsed * self._rate_limit_per_sec)
        if tokens < 1.0:
            slot.rate_tokens = tokens
            return False
        slot.rate_tokens = tokens - 1.0
        return True

    def _close_slot_gracefully(self, slot: _BaseSessionSlot, now: float) -> None:
        slot.closing = True
        if isinstance(slot, _SessionSlot) and slot.pending_post_auth_packets:
            term = [p for p in slot.pending_post_auth_packets if _is_terminal_control_packet(p)]
            slot.pending_post_auth_packets.clear()
            for pkt in term:
                try:
                    slot.send_stream.send_nowait(pkt)
                except (anyio.WouldBlock, anyio.ClosedResourceError, anyio.BrokenResourceError):
                    break
        slot.send_stream.close()
        if slot.disconnect_deadline is None:
            slot.disconnect_deadline = now + 1.0

    def _replace_session(self, sid: int, now: float) -> None:
        if (slot := self._sessions.get(sid)) is not None:
            self._session_close_overrides[sid] = (4001, "session_replaced")
            self._close_slot_gracefully(slot, now)

    def _mark_pending_replaced_sessions(self) -> None:
        raw_pending: object = getattr(self._tick_engine, "_pending_replaced_sids", ())
        if isinstance(raw_pending, (list, tuple)):
            now = anyio.current_time()
            for raw_sid in cast(list[object] | tuple[object, ...], raw_pending):
                if isinstance(raw_sid, int):
                    self._replace_session(raw_sid, now)

    def dispatch_broadcast(self, broadcast: TickBroadcast) -> None:
        now = anyio.current_time()
        self._mark_pending_replaced_sessions()
        for sid in broadcast.replaced_session_ids:
            self._replace_session(sid, now)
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
                    self._log.warning("slow_client_post_auth_buffer_overflow", session_id=sid)
                    pending.clear()
                    slot.closing = True
                    slot.send_stream.close()
                    slot.cancel_scope.cancel()
                else:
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
            if (slot := self._sessions.get(sid)) is not None:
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

    async def _handle_connection(self, stream: SocketStream) -> None:
        sid, peer_ip = next(self._session_counter), _conn.extract_peer_ip(stream)
        _conn.enable_keepalive(stream)
        q = self._outbound_queue_size
        send_stream, recv_stream = anyio.create_memory_object_stream[bytes](q)
        ws, send_lock = wsproto.WSConnection(wsproto.ConnectionType.SERVER), anyio.Lock()

        async def _ws_send(event: wsproto.events.Event) -> None:
            async with send_lock:
                is_rc = ws.state == ConnectionState.REMOTE_CLOSING
                if ws.state != ConnectionState.OPEN and not (
                    is_rc and isinstance(event, wsproto.events.CloseConnection)
                ):
                    return
                if wire := ws.send(event):
                    with anyio.fail_after(self._send_timeout_sec):
                        await stream.send(wire)

        with (
            structlog.contextvars.bound_contextvars(session_id=sid, peer_ip=peer_ip),
            anyio.CancelScope() as conn_scope,
        ):
            slot = _SessionSlot(
                sid,
                send_stream,
                conn_scope,
                peer_ip,
                rate_tokens=self._rate_limit_burst,
                rate_last_ts=anyio.current_time(),
            )
            ip_counted = False
            try:
                async with stream:
                    over_ip = self._ip_counts.get(peer_ip, 0) >= self._max_connections_per_ip
                    if len(self._sessions) >= self._max_connections or over_ip:
                        self._log.warning("ws_connection_rejected_capacity", session_id=sid)
                        await _conn.reject_over_capacity(stream, ws, self._reject_limiter)
                        return
                    self._sessions[sid] = slot
                    self._ip_counts[peer_ip] = self._ip_counts.get(peer_ip, 0) + 1
                    ip_counted = True
                    if not await _conn.perform_ws_upgrade(
                        stream,
                        ws,
                        handshake_timeout_sec=self._handshake_timeout_sec,
                        allowed_paths=self._allowed_paths,
                        allowed_origins=self._allowed_origins,
                        log=self._log,
                    ):
                        return
                    async with anyio.create_task_group() as tg:
                        tg.start_soon(
                            self._writer_loop,
                            recv_stream,
                            _ws_send,
                            tg.cancel_scope,
                            sid,
                            slot.writer_done,
                        )
                        await run_reader_loop(
                            stream=stream,
                            ws=ws,
                            slot=slot,
                            ws_send=_ws_send,
                            tg_cancel_scope=tg.cancel_scope,
                            idle_timeout_sec=self._idle_timeout_sec,
                            handshake_timeout_sec=self._handshake_timeout_sec,
                            max_fragments_per_msg=self._max_fragments_per_msg,
                            max_ws_message_bytes=self._max_ws_message_bytes,
                            consume_rate_token=self._consume_rate_token,
                            handle_payload=self._handle_payload,
                            log=self._log,
                        )
                        if slot.closing:
                            with anyio.move_on_after(1.0):
                                await slot.writer_done.wait()
                        tg.cancel_scope.cancel()
            except* _WS_CONN_ERRORS as eg:
                errs = [type(e).__name__ for e in eg.exceptions]
                self._log.debug("ws_connection_closed_with_error", session_id=sid, errors=errs)
            except* Exception as eg:
                errs = [f"{type(e).__name__}: {e}" for e in eg.exceptions]
                self._log.error("ws_connection_unhandled_error", session_id=sid, errors=errs)
            finally:
                self._sessions.pop(sid, None)
                self._session_accounts.pop(sid, None)
                self._session_close_overrides.pop(sid, None)
                slot.pending_post_auth_packets.clear()
                if ip_counted:
                    if (rem := self._ip_counts.get(peer_ip, 1) - 1) <= 0:
                        self._ip_counts.pop(peer_ip, None)
                    else:
                        self._ip_counts[peer_ip] = rem
                send_stream.close()
                recv_stream.close()
                if slot.is_tutorial:
                    if (tut := self._tutorial_engines.pop(sid, None)) is not None:
                        tut.handle_player_disconnect(sid, force_drop=True)
                elif slot.authenticated:
                    self._tick_engine.handle_player_disconnect(sid, force_drop=self._shutting_down)

    async def _writer_loop(
        self,
        recv_stream: MemoryObjectReceiveStream[bytes],
        ws_send: WsSendFn,
        tg_cancel_scope: anyio.CancelScope,
        session_id: int | None = None,
        writer_done: anyio.Event | None = None,
    ) -> None:
        async def _send_ov(ev: wsproto.events.Event) -> None:
            if (
                session_id is not None
                and isinstance(ev, wsproto.events.CloseConnection)
                and (ov := self._session_close_overrides.get(session_id)) is not None
            ):
                ev = wsproto.events.CloseConnection(code=ov[0], reason=ov[1])
            await ws_send(ev)

        try:
            await _conn.run_writer_loop(recv_stream, _send_ov, tg_cancel_scope, self._log)
        finally:
            if writer_done is not None:
                writer_done.set()

    async def _handle_payload(
        self, payload: bytes, slot: _BaseSessionSlot, ws_send: WsSendFn
    ) -> bool:
        pending = slot.pending_post_auth_packets if isinstance(slot, _SessionSlot) else None
        if slot.closing:
            return True
        sid = slot.session_id
        if not slot.authenticated:
            try:
                msg = decode_client_msg(payload)
            except (msgspec.DecodeError, ValueError) as exc:
                self._log.warning("invalid_client_payload", session_id=sid, error=str(exc))
                cr = CloseReason.INVALID_FRAME_PAYLOAD_DATA
                await _conn.send_close_bounded(ws_send, cr, "invalid_msgpack")
                return False
            ok = await handle_unauthenticated_login(
                msg=msg,
                session_id=sid,
                send_stream=slot.send_stream,
                ws_send=ws_send,
                send_close_bounded=_conn.send_close_bounded,
                expected_protocol_version=self._expected_protocol_version,
                expected_data_version=self._expected_data_version,
                persistence=self._persistence,
                tick_engine=self._tick_engine,
                peer_ip=slot.peer_ip,
                rate_limiter=self._login_rate_limiter,
                pending_post_auth_packets=pending,
                spawn_tutorial_fn=self._spawn_tutorial_session,
                on_auth_account=self._on_account_authenticated,
            )
            if ok and not slot.closing:
                slot.authenticated = True
        else:
            ok = await handle_client_payload(
                payload=payload,
                slot=slot,
                ws_send=ws_send,
                expected_protocol_version=self._expected_protocol_version,
                expected_data_version=self._expected_data_version,
                persistence=self._persistence,
                tick_engine=self._tutorial_engines.get(sid, self._tick_engine),
                login_rate_limiter=self._login_rate_limiter,
                log=self._log,
                pending_post_auth_packets=pending,
            )
        self._mark_pending_replaced_sessions()
        return ok
