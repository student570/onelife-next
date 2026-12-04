"""WebSocket frame reader loop and MessagePack payload dispatch for WSGateway."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable

import anyio
import msgspec
import structlog
import wsproto
import wsproto.events
from anyio.abc import SocketStream
from onelife_schema import (
    AuthLogin,
    Ping,
    PlayerMove,
    Pong,
    SayChat,
    decode_client_msg,
    encode_msg,
)
from wsproto.frame_protocol import CloseReason
from wsproto.utilities import LocalProtocolError, RemoteProtocolError

from onelife_server.net.ws_auth import LoginRateLimiter, handle_unauthenticated_login
from onelife_server.net.ws_gateway_conn import (
    _TINY_FRAGMENT_BYTES,  # pyright: ignore[reportPrivateUsage]
    WsSendFn,
    _SessionSlot,  # pyright: ignore[reportPrivateUsage]
    send_close_bounded,
)
from onelife_server.persistence.sqlite_writer import PersistenceWorker
from onelife_server.world.tick_engine import TickEngine

ConsumeRateTokenFn = Callable[[_SessionSlot], bool]
HandlePayloadFn = Callable[[bytes, _SessionSlot, WsSendFn], Awaitable[bool]]
_MAX_TOTAL_FRAGMENTS_PER_MSG: int = 128


async def run_reader_loop(
    *,
    stream: SocketStream,
    ws: wsproto.WSConnection,
    slot: _SessionSlot,
    ws_send: WsSendFn,
    tg_cancel_scope: anyio.CancelScope,
    idle_timeout_sec: float,
    handshake_timeout_sec: float,
    max_fragments_per_msg: int,
    max_ws_message_bytes: int,
    consume_rate_token: ConsumeRateTokenFn,
    handle_payload: HandlePayloadFn,
    log: structlog.BoundLogger,
) -> None:
    msg_buf = bytearray()
    tiny_frag_count = 0
    total_frag_count = 0
    max_total_fragments = max(_MAX_TOTAL_FRAGMENTS_PER_MSG, max_fragments_per_msg)
    awaiting_pong = False
    half_idle_sec = idle_timeout_sec / 2.0
    now_start = anyio.current_time()
    auth_deadline = now_start + handshake_timeout_sec
    last_activity = now_start

    try:
        while True:
            # Drain any already-buffered / pipelined WS events before awaiting more bytes
            for ev in ws.events():
                if isinstance(ev, wsproto.events.Pong):
                    if not consume_rate_token(slot):
                        log.warning("ws_rate_limited", session_id=slot.session_id)
                        await send_close_bounded(
                            ws_send, CloseReason.POLICY_VIOLATION, "rate_limit_exceeded"
                        )
                        return
                    if slot.authenticated:
                        awaiting_pong = False
                        last_activity = anyio.current_time()
                elif isinstance(ev, wsproto.events.Ping):
                    if not consume_rate_token(slot):
                        log.warning("ws_rate_limited", session_id=slot.session_id)
                        await send_close_bounded(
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
                            await send_close_bounded(
                                ws_send, CloseReason.POLICY_VIOLATION, "auth_timeout"
                            )
                            return
                elif isinstance(ev, wsproto.events.CloseConnection):
                    with anyio.move_on_after(1.0):
                        await ws_send(ev.response())
                    return
                elif isinstance(ev, wsproto.events.TextMessage):
                    await send_close_bounded(
                        ws_send, CloseReason.UNSUPPORTED_DATA, "binary_msgpack_only"
                    )
                    return
                elif isinstance(ev, wsproto.events.BytesMessage):
                    if not ev.message_finished:
                        total_frag_count += 1
                        if total_frag_count > max_total_fragments:
                            log.warning(
                                "ws_too_many_fragments",
                                session_id=slot.session_id,
                                frag_count=total_frag_count,
                            )
                            await send_close_bounded(
                                ws_send, CloseReason.POLICY_VIOLATION, "too_many_fragments"
                            )
                            return
                        if len(ev.data) < _TINY_FRAGMENT_BYTES:
                            tiny_frag_count += 1
                            if tiny_frag_count > max_fragments_per_msg:
                                log.warning(
                                    "ws_too_many_fragments",
                                    session_id=slot.session_id,
                                    frag_count=tiny_frag_count,
                                )
                                await send_close_bounded(
                                    ws_send, CloseReason.POLICY_VIOLATION, "too_many_fragments"
                                )
                                return
                    if len(msg_buf) + len(ev.data) > max_ws_message_bytes:
                        log.warning(
                            "ws_message_too_large",
                            session_id=slot.session_id,
                            accumulated_bytes=len(msg_buf) + len(ev.data),
                        )
                        await send_close_bounded(
                            ws_send,
                            CloseReason.MESSAGE_TOO_BIG,
                            f"message_exceeds_{max_ws_message_bytes}_bytes",
                        )
                        return
                    msg_buf.extend(ev.data)
                    if ev.message_finished:
                        payload = bytes(msg_buf)
                        msg_buf.clear()
                        tiny_frag_count = 0
                        total_frag_count = 0
                        if not consume_rate_token(slot):
                            log.warning("ws_rate_limited", session_id=slot.session_id)
                            await send_close_bounded(
                                ws_send, CloseReason.POLICY_VIOLATION, "rate_limit_exceeded"
                            )
                            return
                        if not slot.authenticated:
                            keep_open = False
                            with anyio.move_on_at(auth_deadline) as handle_scope:
                                keep_open = await handle_payload(payload, slot, ws_send)
                            if handle_scope.cancelled_caught:
                                log.info("ws_auth_timeout", session_id=slot.session_id)
                                await send_close_bounded(
                                    ws_send, CloseReason.POLICY_VIOLATION, "auth_timeout"
                                )
                                return
                            if keep_open and slot.authenticated:
                                awaiting_pong = False
                                last_activity = anyio.current_time()
                        else:
                            awaiting_pong = False
                            last_activity = anyio.current_time()
                            keep_open = await handle_payload(payload, slot, ws_send)
                        if not keep_open:
                            return

            chunk = b""
            if not slot.authenticated:
                with anyio.move_on_at(auth_deadline) as auth_scope:
                    chunk = await stream.receive(8192)
                if auth_scope.cancelled_caught:
                    log.info("ws_auth_timeout", session_id=slot.session_id)
                    await send_close_bounded(ws_send, CloseReason.POLICY_VIOLATION, "auth_timeout")
                    return
            else:
                idle_deadline = last_activity + (
                    idle_timeout_sec if awaiting_pong else half_idle_sec
                )
                with anyio.move_on_at(idle_deadline) as idle_scope:
                    chunk = await stream.receive(8192)
                if idle_scope.cancelled_caught:
                    if not awaiting_pong:
                        awaiting_pong = True
                        await ws_send(wsproto.events.Ping(payload=b"keepalive"))
                        continue
                    log.info(
                        "ws_idle_timeout",
                        session_id=slot.session_id,
                        peer_ip=slot.peer_ip,
                    )
                    await send_close_bounded(ws_send, CloseReason.GOING_AWAY, "idle_timeout")
                    return

            if not chunk:
                return
            ws.receive_data(chunk)
    except (RemoteProtocolError, LocalProtocolError) as exc:
        log.warning("ws_reader_protocol_error", session_id=slot.session_id, error=str(exc))
    except (
        anyio.EndOfStream,
        anyio.ClosedResourceError,
        anyio.BrokenResourceError,
        TimeoutError,
        OSError,
    ):
        pass
    except Exception as exc:
        log.error(
            "ws_reader_unhandled_error",
            session_id=slot.session_id,
            error=str(exc),
            exc_info=True,
        )
    finally:
        if slot.closing:
            writer_done: object = getattr(slot, "writer_done", None)
            if isinstance(writer_done, anyio.Event):
                with anyio.move_on_after(1.0):
                    await writer_done.wait()
        tg_cancel_scope.cancel()


async def handle_client_payload(
    *,
    payload: bytes,
    slot: _SessionSlot,
    ws_send: WsSendFn,
    expected_protocol_version: int,
    expected_data_version: int,
    persistence: PersistenceWorker,
    tick_engine: TickEngine,
    login_rate_limiter: LoginRateLimiter,
    log: structlog.BoundLogger,
    pending_post_auth_packets: list[bytes] | None = None,
) -> bool:
    if slot.closing:
        return True
    try:
        msg = decode_client_msg(payload)
    except (msgspec.DecodeError, ValueError) as exc:
        log.warning("invalid_client_payload", session_id=slot.session_id, error=str(exc))
        await send_close_bounded(ws_send, CloseReason.INVALID_FRAME_PAYLOAD_DATA, "invalid_msgpack")
        return False

    if slot.authenticated and isinstance(msg, AuthLogin):
        log.warning("duplicate_auth_login", session_id=slot.session_id)
        await send_close_bounded(ws_send, CloseReason.POLICY_VIOLATION, "already_authenticated")
        return False

    if not slot.authenticated:
        ok = await handle_unauthenticated_login(
            msg=msg,
            session_id=slot.session_id,
            send_stream=slot.send_stream,
            ws_send=ws_send,
            send_close_bounded=send_close_bounded,
            expected_protocol_version=expected_protocol_version,
            expected_data_version=expected_data_version,
            persistence=persistence,
            tick_engine=tick_engine,
            peer_ip=slot.peer_ip,
            rate_limiter=login_rate_limiter,
            pending_post_auth_packets=pending_post_auth_packets,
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
    is_state_mutating_say = False
    if isinstance(msg, SayChat):
        s_txt = msg.text.replace("\u3000", " ").strip()
        if s_txt.startswith("／"):
            s_txt = "/" + s_txt[1:]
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
    if not bp_exempt and not persistence.can_accept_event():
        await send_close_bounded(ws_send, CloseReason.TRY_AGAIN_LATER, "persistence_backpressure")
        return False

    tick_engine.enqueue_command(slot.session_id, msg)
    return True
