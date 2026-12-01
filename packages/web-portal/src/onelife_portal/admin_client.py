"""Loopback-only HTTP client for forwarding writes to InternalAdminServer."""

from __future__ import annotations

import json

import anyio
import h11


class InternalAdminClient:
    """Forwards privileged writes to 127.0.0.1 InternalAdminServer via h11."""

    def __init__(self, *, admin_port: int, admin_token: str) -> None:
        self._host = "127.0.0.1"
        self._port = admin_port
        self._token = admin_token

    async def request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, object] | None = None,
    ) -> tuple[int, dict[str, object]]:
        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        headers: list[tuple[bytes, bytes]] = [
            (b"host", f"127.0.0.1:{self._port}".encode("ascii")),
            (b"x-internal-token", self._token.encode("utf-8")),
            (b"connection", b"close"),
        ]
        if payload is not None:
            headers.append((b"content-type", b"application/json; charset=utf-8"))
            headers.append((b"content-length", str(len(body)).encode("ascii")))

        conn = h11.Connection(h11.CLIENT)
        wire = conn.send(
            h11.Request(method=method.encode("ascii"), target=path.encode("ascii"), headers=headers)
        )
        if body:
            wire += conn.send(h11.Data(data=body))
        wire += conn.send(h11.EndOfMessage())

        try:
            stream = await anyio.connect_tcp(self._host, self._port)
        except OSError:
            return 502, {"error": "admin_server_unreachable"}
        resp_status = 502
        resp_body = bytearray()
        try:
            async with stream:
                with anyio.fail_after(5.0):
                    await stream.send(wire)
                    while True:
                        ev = conn.next_event()
                        if ev is h11.NEED_DATA:
                            data = await stream.receive(4096)
                            if not data:
                                break
                            conn.receive_data(data)
                            continue
                        if isinstance(ev, h11.Response):
                            resp_status = ev.status_code
                        elif isinstance(ev, h11.Data):
                            resp_body.extend(ev.data)
                        elif isinstance(ev, h11.EndOfMessage):
                            break
        except (OSError, anyio.EndOfStream, TimeoutError):
            return 502, {"error": "admin_server_error"}
        try:
            decoded: object = json.loads(resp_body.decode("utf-8")) if resp_body else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            return resp_status, {"error": "invalid_upstream_json"}
        if isinstance(decoded, dict):
            from typing import cast

            out: dict[str, object] = {
                str(k): v for k, v in cast(dict[object, object], decoded).items()
            }
            return resp_status, out
        return resp_status, {"data": decoded}
