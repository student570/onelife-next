"""Connection handshake, upgrade validation, and writer loop helpers for WSGateway."""

from __future__ import annotations

import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import anyio
import structlog
import wsproto
import wsproto.events
from anyio.abc import SocketStream
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from wsproto.frame_protocol import CloseReason
from wsproto.utilities import LocalProtocolError, RemoteProtocolError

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
_TINY_FRAGMENT_BYTES: int = 64
_DEFAULT_IDLE_TIMEOUT_SEC: float = 60.0
_DEFAULT_SEND_TIMEOUT_SEC: float = 5.0
_REJECT_CONCURRENCY_LIMIT: int = 32
_MAX_HANDSHAKE_BYTES: int = 16384
_PRE_CLOSE_DRAIN_SEC: float = 0.16
_POST_CLOSE_GRACE_SEC: float = 0.06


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


def extract_peer_ip(stream: SocketStream) -> str:
    remote = stream.extra(anyio.abc.SocketAttribute.remote_address, None)  # noqa: S610
    if isinstance(remote, (tuple, list)) and remote:
        return str(remote[0])
    return "unknown"


def enable_keepalive(stream: SocketStream) -> None:
    raw_sock = stream.extra(anyio.abc.SocketAttribute.raw_socket, None)  # noqa: S610
    if raw_sock is not None:
        try:
            raw_sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except OSError:
            pass


async def send_close_bounded(ws_send: WsSendFn, code: CloseReason, reason: str) -> None:
    with anyio.move_on_after(1.0):
        await ws_send(wsproto.events.CloseConnection(code=code, reason=reason))


async def reject_over_capacity(
    stream: SocketStream,
    ws: wsproto.WSConnection,
    reject_limiter: anyio.CapacityLimiter,
) -> None:
    try:
        reject_limiter.acquire_nowait()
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
        reject_limiter.release()


def is_origin_allowed(req: wsproto.events.Request, allowed_origins: frozenset[str]) -> bool:
    if not allowed_origins:
        return True
    origins = [
        v.decode("latin-1").strip().lower() for k, v in req.extra_headers if k.lower() == b"origin"
    ]
    if len(origins) != 1:
        return False
    return bool(origins[0]) and origins[0] in allowed_origins


def is_path_allowed(req: wsproto.events.Request, allowed_paths: frozenset[str]) -> bool:
    target_path = req.target.split("?", 1)[0]
    if not target_path.startswith("/"):
        return False
    if not allowed_paths:
        return True
    return target_path in allowed_paths


async def perform_ws_upgrade(
    stream: SocketStream,
    ws: wsproto.WSConnection,
    *,
    handshake_timeout_sec: float,
    allowed_paths: frozenset[str],
    allowed_origins: frozenset[str],
    log: structlog.BoundLogger,
) -> bool:
    try:
        total_handshake_bytes = 0
        with anyio.move_on_after(handshake_timeout_sec) as scope:
            while True:
                data = await stream.receive(4096)
                if not data:
                    return False
                total_handshake_bytes += len(data)
                if total_handshake_bytes > _MAX_HANDSHAKE_BYTES:
                    log.warning(
                        "ws_upgrade_headers_too_large",
                        received_bytes=total_handshake_bytes,
                    )
                    return False
                ws.receive_data(data)
                for ev in ws.events():
                    if isinstance(ev, wsproto.events.Request):
                        if not is_path_allowed(ev, allowed_paths):
                            log.warning("ws_path_rejected", path=ev.target)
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
                        if not is_origin_allowed(ev, allowed_origins):
                            log.warning("ws_origin_rejected")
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
            log.info("ws_upgrade_timeout")
    except (RemoteProtocolError, LocalProtocolError) as exc:
        log.warning("ws_upgrade_protocol_error", error=str(exc))
    except (
        anyio.EndOfStream,
        anyio.ClosedResourceError,
        anyio.BrokenResourceError,
        TimeoutError,
        OSError,
    ):
        pass
    return False


async def run_writer_loop(
    recv_stream: MemoryObjectReceiveStream[bytes],
    ws_send: WsSendFn,
    tg_cancel_scope: anyio.CancelScope,
    log: structlog.BoundLogger,
) -> None:
    try:
        async with recv_stream:
            async for payload in recv_stream:
                await ws_send(wsproto.events.Message(data=payload))
        with anyio.move_on_after(1.0):
            await anyio.sleep(_PRE_CLOSE_DRAIN_SEC)
            await ws_send(
                wsproto.events.CloseConnection(
                    code=CloseReason.NORMAL_CLOSURE, reason="session_ended"
                )
            )
            await anyio.sleep(_POST_CLOSE_GRACE_SEC)
    except (RemoteProtocolError, LocalProtocolError) as exc:
        log.warning("ws_writer_protocol_error", error=str(exc))
    except (anyio.ClosedResourceError, anyio.BrokenResourceError, TimeoutError, OSError):
        pass
    finally:
        tg_cancel_scope.cancel()
