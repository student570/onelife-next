"""Loopback-only HTTP client for forwarding writes to InternalAdminServer."""

from __future__ import annotations

import json
from typing import cast

import anyio
import h11

MAX_ADMIN_RESPONSE_BYTES: int = 2 * 1024 * 1024


def _has_ctl_or_crlf(value: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value)


class InternalAdminClient:
    """Forwards privileged writes to 127.0.0.1 InternalAdminServer via h11."""

    def __init__(
        self,
        *,
        admin_port: int,
        admin_token: str,
        timeout_sec: float = 5.0,
    ) -> None:
        if isinstance(admin_port, bool) or not (1 <= admin_port <= 65535):
            raise ValueError(f"Invalid admin_port: {admin_port!r}")
        if _has_ctl_or_crlf(admin_token):
            raise ValueError("Invalid control character in admin token")
        self._host = "127.0.0.1"
        self._port = admin_port
        self._token = admin_token
        self._timeout_sec = max(0.5, float(timeout_sec))

    async def request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, object] | None = None,
    ) -> tuple[int, dict[str, object]]:
        method_upper = method.strip().upper()
        if not method_upper or not method_upper.isascii() or not method_upper.isalpha():
            raise ValueError(f"Invalid HTTP method: {method!r}")
        if (
            not path
            or not path.startswith("/")
            or not path.isascii()
            or _has_ctl_or_crlf(path)
            or " " in path
        ):
            raise ValueError(f"Invalid HTTP path: {path!r}")
        if _has_ctl_or_crlf(self._token):
            raise ValueError("Invalid control character in admin token")

        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        headers: list[tuple[bytes, bytes]] = [
            (b"host", f"127.0.0.1:{self._port}".encode("ascii")),
            (b"x-internal-token", self._token.encode("utf-8")),
            (b"connection", b"close"),
        ]
        if payload is not None:
            headers.append((b"content-type", b"application/json; charset=utf-8"))
            headers.append((b"content-length", str(len(body)).encode("ascii")))

        max_attempts = 2 if method_upper == "GET" else 1
        last_result: tuple[int, dict[str, object]] = (502, {"error": "admin_server_error"})
        for attempt in range(max_attempts):
            conn = h11.Connection(h11.CLIENT)
            wire = conn.send(
                h11.Request(
                    method=method_upper.encode("ascii"),
                    target=path.encode("ascii"),
                    headers=headers,
                )
            )
            if body:
                wire += conn.send(h11.Data(data=body))
            wire += conn.send(h11.EndOfMessage())

            resp_status = 502
            resp_body = bytearray()
            eom_seen = False
            try:
                with anyio.fail_after(self._timeout_sec):
                    try:
                        stream = await anyio.connect_tcp(self._host, self._port)
                    except OSError:
                        last_result = (502, {"error": "admin_server_unreachable"})
                        if attempt + 1 < max_attempts:
                            await anyio.sleep(0.05)
                            continue
                        return last_result
                    async with stream:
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
                                if len(resp_body) + len(ev.data) > MAX_ADMIN_RESPONSE_BYTES:
                                    return 502, {"error": "admin_server_error"}
                                resp_body.extend(ev.data)
                            elif isinstance(ev, h11.EndOfMessage):
                                eom_seen = True
                                break
            except (
                OSError,
                anyio.EndOfStream,
                anyio.BrokenResourceError,
                anyio.ClosedResourceError,
                TimeoutError,
                h11.ProtocolError,
            ):
                last_result = (502, {"error": "admin_server_error"})
                if attempt + 1 < max_attempts:
                    await anyio.sleep(0.05)
                    continue
                return last_result

            if not eom_seen:
                last_result = (502, {"error": "admin_server_error"})
                if attempt + 1 < max_attempts:
                    await anyio.sleep(0.05)
                    continue
                return last_result

            try:
                decoded: object = json.loads(resp_body.decode("utf-8")) if resp_body else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                return resp_status, {"error": "invalid_upstream_json"}
            if isinstance(decoded, dict):
                out: dict[str, object] = {
                    str(k): v for k, v in cast(dict[object, object], decoded).items()
                }
                return resp_status, out
            return resp_status, {"data": decoded}

        return last_result
