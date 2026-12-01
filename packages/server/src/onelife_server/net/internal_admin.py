"""Loopback-only internal admin HTTP server built on AnyIO + h11 (zero Pydantic)."""

from __future__ import annotations

import hmac
import json
import time
from collections.abc import Callable
from typing import cast

import anyio
import h11
import msgspec
from anyio.abc import SocketStream

from onelife_server.auth.account_store import AccountStore
from onelife_server.config import validate_loopback_host
from onelife_server.net.admin_handlers import AdminRouteContext, dispatch_internal_admin_route
from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker


class AdminStatusSnapshot(msgspec.Struct, frozen=True):
    tick: int
    connections: int


class InternalAdminServer:
    """Internal control HTTP server strictly bound to loopback (127.0.0.1 / ::1)."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        admin_token: str,
        persistence: PersistenceWorker,
        status_provider: Callable[[], AdminStatusSnapshot],
        account_store: AccountStore | None = None,
        kick_account_fn: Callable[[str, str | None], None] | None = None,
    ) -> None:
        self._host = validate_loopback_host(host)
        self._port = port
        self._admin_token = admin_token
        self._persistence = persistence
        self._status_provider = status_provider
        loaded_modules: list[dict[str, object]] = []
        raw_mods_json = persistence.load_world_meta().get("portal_modules", "")
        if raw_mods_json:
            try:
                parsed_mods: object = json.loads(raw_mods_json)
                if isinstance(parsed_mods, list):
                    for m in cast(list[object], parsed_mods):
                        if isinstance(m, dict):
                            m_dict = cast(dict[object, object], m)
                            loaded_modules.append({str(k): v for k, v in m_dict.items()})
            except json.JSONDecodeError:
                pass
        self._route_ctx = AdminRouteContext(
            account_store=account_store if account_store is not None else AccountStore(),
            persistence=persistence,
            portal_modules=loaded_modules,
            kick_account_fn=kick_account_fn,
        )
        self._log = get_logger("internal_admin")
        self.bound_port: int = port

    async def serve(
        self, *, task_status: anyio.abc.TaskStatus[int] = anyio.TASK_STATUS_IGNORED
    ) -> None:
        validate_loopback_host(self._host)
        listener = await anyio.create_tcp_listener(local_host=self._host, local_port=self._port)
        sock_addr = listener.extra(anyio.abc.SocketAttribute.local_address)  # noqa: S610
        self.bound_port = int(sock_addr[1])
        task_status.started(self.bound_port)
        self._log.info("internal_admin_listening", host=self._host, port=self.bound_port)
        async with listener:
            await listener.serve(self._handle_client)

    async def _handle_client(self, stream: SocketStream) -> None:
        conn = h11.Connection(h11.SERVER)
        async with stream:
            with anyio.move_on_after(5.0):
                await self._process_single_request(stream, conn)

    def _is_authorized(self, headers: dict[str, str]) -> bool:
        provided = headers.get("x-internal-token", "")
        if not self._admin_token:
            return False
        return hmac.compare_digest(provided, self._admin_token)

    async def _process_single_request(self, stream: SocketStream, conn: h11.Connection) -> None:
        request: h11.Request | None = None
        body = bytearray()

        while True:
            event = conn.next_event()
            if event is h11.NEED_DATA:
                data = await stream.receive(4096)
                conn.receive_data(data)
                continue
            if isinstance(event, h11.Request):
                request = event
            elif isinstance(event, h11.Data):
                if len(body) + len(event.data) > 65536:
                    await self._send_json(stream, conn, 413, {"error": "payload_too_large"})
                    return
                body.extend(event.data)
            elif isinstance(event, h11.EndOfMessage):
                break
            elif isinstance(event, h11.ConnectionClosed):
                return

        if request is None:
            return

        target = request.target.decode("ascii", errors="replace").split("?", 1)[0]
        method = request.method.decode("ascii", errors="replace").upper()
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in request.headers}

        if method == "GET" and target == "/health":
            from onelife_server.persistence.sqlite_writer import WriterHealth

            st = self._status_provider()
            dirty_n, append_n = self._persistence.pending_counts()
            writer_health = self._persistence.health
            degraded = writer_health == WriterHealth.FAILED
            await self._send_json(
                stream,
                conn,
                503 if degraded else 200,
                {
                    "status": "degraded" if degraded else "ok",
                    "persistence_health": writer_health.value,
                    "tick": st.tick,
                    "connections": st.connections,
                    "dirty_chunks_pending": dirty_n,
                    "append_queue_depth": append_n,
                },
            )
            return

        if target.startswith("/internal/"):
            if not self._is_authorized(headers):
                await self._send_json(stream, conn, 401, {"error": "unauthorized"})
                return

            if method == "GET" and target == "/internal/ping":
                now_ms = int(time.time() * 1000)
                accepted = self._persistence.try_enqueue_event(
                    AppendEvent(
                        event_type="internal_ping",
                        ts_ms=now_ms,
                        payload=msgspec.msgpack.encode({"ts_ms": now_ms}),
                    ),
                    respect_high_watermark=True,
                )
                if not accepted:
                    await self._send_json(stream, conn, 503, {"error": "persistence_backpressure"})
                    return
                await self._send_json(stream, conn, 200, {"ok": True, "ts_ms": now_ms})
                return

            routed = dispatch_internal_admin_route(method, target, bytes(body), self._route_ctx)
            if routed is not None:
                status_code, payload = routed
                await self._send_json(stream, conn, status_code, payload)
                return

        await self._send_json(stream, conn, 404, {"error": "not_found"})

    async def _send_json(
        self,
        stream: SocketStream,
        conn: h11.Connection,
        status_code: int,
        payload: dict[str, object],
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        resp = h11.Response(
            status_code=status_code,
            headers=[
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(raw)).encode("ascii")),
                (b"connection", b"close"),
            ],
        )
        out = conn.send(resp) + conn.send(h11.Data(data=raw)) + conn.send(h11.EndOfMessage())
        await stream.send(out)
