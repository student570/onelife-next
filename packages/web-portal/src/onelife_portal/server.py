"""AnyIO + h11 WebPortalServer with strict read-only SQLite and dual-cookie isolation."""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from urllib.parse import parse_qs

import anyio
import h11
from anyio.abc import SocketStream

from onelife_portal.admin_client import InternalAdminClient
from onelife_portal.db_readonly import ReadOnlyPortalDB
from onelife_portal.pages import ACTIVATE_HTML, ADMIN_HTML, PORTAL_HTML
from onelife_portal.sessions import (
    clear_session_cookie,
    issue_session_cookie,
    verify_session_cookie,
)


class WebPortalServer:
    """HTTP server for /portal, /activate, /admin and REST APIs."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        db_path: Path,
        admin_port: int,
        admin_token: str,
        player_session_secret: str | None = None,
        admin_session_secret: str | None = None,
        activation_tokens: dict[str, str] | None = None,
        backup_status_path: Path | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._db = ReadOnlyPortalDB(db_path, backup_status_path=backup_status_path)
        self._admin_client = InternalAdminClient(admin_port=admin_port, admin_token=admin_token)
        self._player_secret = player_session_secret or secrets.token_hex(32)
        self._admin_secret = admin_session_secret or secrets.token_hex(32)
        self._activation_tokens: dict[str, str] = dict(activation_tokens or {})
        self.bound_port: int = port

    async def serve(
        self, *, task_status: anyio.abc.TaskStatus[int] = anyio.TASK_STATUS_IGNORED
    ) -> None:
        listener = await anyio.create_tcp_listener(local_host=self._host, local_port=self._port)
        sock_addr = listener.extra(anyio.abc.SocketAttribute.local_address)  # noqa: S610
        self.bound_port = int(sock_addr[1])
        task_status.started(self.bound_port)
        async with listener:
            await listener.serve(self._handle_client)

    async def _handle_client(self, stream: SocketStream) -> None:
        conn = h11.Connection(h11.SERVER)
        async with stream:
            with anyio.move_on_after(5.0):
                await self._process_request(stream, conn)

    async def _process_request(self, stream: SocketStream, conn: h11.Connection) -> None:
        request: h11.Request | None = None
        body = bytearray()
        while True:
            ev = conn.next_event()
            if ev is h11.NEED_DATA:
                data = await stream.receive(4096)
                if not data:
                    return
                conn.receive_data(data)
                continue
            if isinstance(ev, h11.Request):
                request = ev
            elif isinstance(ev, h11.Data):
                if len(body) + len(ev.data) > 65536:
                    await self._send_json(stream, conn, 413, {"error": "payload_too_large"})
                    return
                body.extend(ev.data)
            elif isinstance(ev, h11.EndOfMessage):
                break
            elif isinstance(ev, h11.ConnectionClosed):
                return
        if request is None:
            return

        raw_target = request.target.decode("ascii", errors="replace")
        path, _, query_str = raw_target.partition("?")
        qs = parse_qs(query_str)
        method = request.method.decode("ascii", errors="replace").upper()
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in request.headers}
        cookie_hdr = headers.get("cookie", "")

        if method == "GET" and path in ("/portal", "/admin/portal"):
            await self._send_html(stream, conn, 200, PORTAL_HTML)
            return
        if method == "GET" and path in ("/activate", "/admin/activate"):
            await self._send_html(stream, conn, 200, ACTIVATE_HTML)
            return
        if method == "GET" and path in ("/", "/admin"):
            await self._send_html(stream, conn, 200, ADMIN_HTML)
            return

        api_path = path[6:] if path.startswith("/admin/api/") else path

        if method == "POST" and api_path == "/api/activate":
            await self._handle_activate(stream, conn, bytes(body))
            return

        if api_path.startswith("/api/portal/"):
            await self._handle_portal_api(
                stream, conn, method, api_path, qs, cookie_hdr, bytes(body)
            )
            return

        if api_path.startswith("/api/"):
            await self._handle_admin_api(
                stream, conn, method, api_path, qs, cookie_hdr, bytes(body)
            )
            return

        await self._send_json(stream, conn, 404, {"error": "not_found"})

    def _parse_json(self, raw: bytes) -> dict[str, object] | None:
        if not raw:
            return {}
        try:
            obj: object = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        if not isinstance(obj, dict):
            return None
        from typing import cast

        return {str(k): v for k, v in cast(dict[object, object], obj).items()}

    async def _handle_activate(
        self, stream: SocketStream, conn: h11.Connection, raw_body: bytes
    ) -> None:
        data = self._parse_json(raw_body)
        if data is None:
            await self._send_json(stream, conn, 400, {"error": "invalid_json"})
            return
        token = str(data.get("token", "")).strip()
        soul_id = str(data.get("soulId", "")).strip()
        key = str(data.get("key", "")).strip()
        if not soul_id or not key:
            await self._send_json(stream, conn, 400, {"error": "missing_soul_id_or_key"})
            return
        email = self._activation_tokens.pop(token, None) if token else None
        if email is None:
            await self._send_json(stream, conn, 400, {"error": "invalid_or_expired_token"})
            return
        try:
            status, resp = await self._admin_client.request_json(
                "POST",
                "/internal/activate",
                {"email": email, "soulId": soul_id, "key": key},
            )
        except BaseException:
            self._activation_tokens.setdefault(token, email)
            raise
        if status != 200:
            self._activation_tokens.setdefault(token, email)
        await self._send_json(stream, conn, status, resp)

    async def _handle_portal_api(
        self,
        stream: SocketStream,
        conn: h11.Connection,
        method: str,
        path: str,
        qs: dict[str, list[str]],
        cookie_hdr: str,
        raw_body: bytes,
    ) -> None:
        if method == "POST" and path == "/api/portal/login":
            data = self._parse_json(raw_body)
            if data is None:
                await self._send_json(stream, conn, 400, {"error": "invalid_json"})
                return
            status, resp = await self._admin_client.request_json(
                "POST",
                "/internal/auth/verify",
                {"identifier": data.get("identifier", ""), "key": data.get("key", "")},
            )
            if status != 200 or not resp.get("ok"):
                await self._send_json(stream, conn, 401, {"error": "invalid_credentials"})
                return
            email = str(resp.get("email", ""))
            _, set_cookie = issue_session_cookie(
                kind="player", subject=email, secret=self._player_secret
            )
            await self._send_json(
                stream,
                conn,
                200,
                {"ok": True, "email": email, "soulId": resp.get("soulId")},
                extra_headers=[(b"set-cookie", set_cookie.encode("ascii"))],
            )
            return

        if method == "POST" and path == "/api/portal/logout":
            await self._send_json(
                stream,
                conn,
                200,
                {"ok": True},
                extra_headers=[(b"set-cookie", clear_session_cookie("player").encode("ascii"))],
            )
            return

        if method == "GET" and path == "/api/portal/leaderboards":
            limit = int(qs.get("limit", ["20"])[0]) if qs.get("limit", ["20"])[0].isdigit() else 20
            lb = await anyio.to_thread.run_sync(lambda: self._db.get_leaderboards(limit=limit))
            await self._send_json(stream, conn, 200, lb)
            return

        if method == "GET" and path == "/api/portal/modules":
            status, resp = await self._admin_client.request_json("GET", "/internal/portal-modules")
            await self._send_json(stream, conn, status, resp)
            return

        sess = verify_session_cookie(cookie_hdr, expected_kind="player", secret=self._player_secret)
        if sess is None:
            await self._send_json(stream, conn, 401, {"error": "player_auth_required"})
            return

        if method == "GET" and path == "/api/portal/me":
            from typing import cast

            st_me, acc_resp = await self._admin_client.request_json(
                "POST", "/internal/accounts/get", {"identifier": sess.subject}
            )
            raw_acc = acc_resp.get("account") if st_me == 200 else None
            mine: dict[str, object] | None = (
                {str(k): v for k, v in cast(dict[object, object], raw_acc).items()}
                if isinstance(raw_acc, dict)
                else None
            )
            soul_id = mine.get("soulId") if mine is not None else None
            await self._send_json(
                stream,
                conn,
                200,
                {
                    "authenticated": True,
                    "account": {
                        "email": sess.subject,
                        "soulId": soul_id,
                        "role": mine.get("role", "player") if mine is not None else "player",
                        "stats": await anyio.to_thread.run_sync(
                            self._db.get_player_stats,
                            str(soul_id) if isinstance(soul_id, str) else None,
                        ),
                    },
                },
            )
            return

        if method == "POST" and path == "/api/portal/bind-soul":
            data = self._parse_json(raw_body)
            if data is None:
                await self._send_json(stream, conn, 400, {"error": "invalid_json"})
                return
            status, resp = await self._admin_client.request_json(
                "POST",
                "/internal/bind-soul",
                {"identifier": sess.subject, "soulId": data.get("soulId", "")},
            )
            await self._send_json(stream, conn, status, resp)
            return

        if method == "GET" and path == "/api/portal/history":
            page = int(qs["page"][0]) if "page" in qs and qs["page"][0].isdigit() else 1
            ps = int(qs["pageSize"][0]) if "pageSize" in qs and qs["pageSize"][0].isdigit() else 20
            min_age = int(qs["minAge"][0]) if "minAge" in qs and qs["minAge"][0].isdigit() else 0
            eve_only = qs.get("eveOnly", ["0"])[0] == "1"
            soul_id = qs.get("soulId", [""])[0] or None
            q = qs.get("q", [""])[0]
            hist = await anyio.to_thread.run_sync(
                lambda: self._db.query_history(
                    soul_id=soul_id,
                    q=q,
                    min_age=min_age,
                    eve_only=eve_only,
                    page=page,
                    page_size=ps,
                )
            )
            await self._send_json(stream, conn, 200, hist)
            return

        await self._send_json(stream, conn, 404, {"error": "not_found"})

    async def _handle_admin_api(
        self,
        stream: SocketStream,
        conn: h11.Connection,
        method: str,
        path: str,
        qs: dict[str, list[str]],
        cookie_hdr: str,
        raw_body: bytes,
    ) -> None:
        if method == "POST" and path == "/api/admin/login":
            data = self._parse_json(raw_body)
            if data is None:
                await self._send_json(stream, conn, 400, {"error": "invalid_json"})
                return
            status, resp = await self._admin_client.request_json(
                "POST",
                "/internal/auth/verify",
                {
                    "identifier": data.get("identifier", data.get("email", "")),
                    "key": data.get("key", ""),
                },
            )
            if status != 200 or not resp.get("ok") or resp.get("role") != "admin":
                await self._send_json(stream, conn, 403, {"error": "admin_auth_failed"})
                return
            email = str(resp.get("email", ""))
            _, set_cookie = issue_session_cookie(
                kind="admin", subject=email, secret=self._admin_secret
            )
            await self._send_json(
                stream,
                conn,
                200,
                {"ok": True, "email": email, "role": "admin"},
                extra_headers=[(b"set-cookie", set_cookie.encode("ascii"))],
            )
            return

        if method == "POST" and path == "/api/admin/logout":
            await self._send_json(
                stream,
                conn,
                200,
                {"ok": True},
                extra_headers=[(b"set-cookie", clear_session_cookie("admin").encode("ascii"))],
            )
            return

        sess = verify_session_cookie(cookie_hdr, expected_kind="admin", secret=self._admin_secret)
        if sess is None:
            await self._send_json(stream, conn, 401, {"error": "admin_auth_required"})
            return

        if method == "GET" and path == "/api/overview":
            ov = await anyio.to_thread.run_sync(self._db.get_overview)
            await self._send_json(stream, conn, 200, ov)
            return
        if method == "GET" and path == "/api/audit":
            limit = int(qs.get("limit", ["50"])[0]) if qs.get("limit", ["50"])[0].isdigit() else 50
            items = await anyio.to_thread.run_sync(lambda: self._db.get_audit_log(limit=limit))
            await self._send_json(stream, conn, 200, {"items": items})
            return
        if method == "GET" and path == "/api/backup-status":
            bk = await anyio.to_thread.run_sync(self._db.get_backup_status)
            await self._send_json(stream, conn, 200, bk)
            return
        if method == "GET" and path == "/api/accounts":
            status, resp = await self._admin_client.request_json("GET", "/internal/accounts")
            await self._send_json(stream, conn, status, resp)
            return
        if method == "GET" and path == "/api/portal-modules":
            status, resp = await self._admin_client.request_json("GET", "/internal/portal-modules")
            await self._send_json(stream, conn, status, resp)
            return

        if method == "POST" and path in (
            "/api/accounts/create",
            "/api/accounts/update",
            "/api/accounts/status",
            "/api/accounts/delete",
            "/api/portal-modules",
        ):
            data = self._parse_json(raw_body)
            if data is None:
                await self._send_json(stream, conn, 400, {"error": "invalid_json"})
                return
            upstream = {
                "/api/accounts/create": "/internal/accounts/upsert",
                "/api/accounts/update": "/internal/accounts/upsert",
                "/api/accounts/status": "/internal/accounts/status",
                "/api/accounts/delete": "/internal/accounts/delete",
                "/api/portal-modules": "/internal/portal-modules",
            }[path]
            status, resp = await self._admin_client.request_json("POST", upstream, data)
            await self._send_json(stream, conn, status, resp)
            return

        await self._send_json(stream, conn, 404, {"error": "not_found"})

    async def _send_html(
        self, stream: SocketStream, conn: h11.Connection, status_code: int, html: str
    ) -> None:
        raw = html.encode("utf-8")
        resp = h11.Response(
            status_code=status_code,
            headers=[
                (b"content-type", b"text/html; charset=utf-8"),
                (b"content-length", str(len(raw)).encode("ascii")),
                (b"connection", b"close"),
            ],
        )
        await stream.send(
            conn.send(resp) + conn.send(h11.Data(data=raw)) + conn.send(h11.EndOfMessage())
        )

    async def _send_json(
        self,
        stream: SocketStream,
        conn: h11.Connection,
        status_code: int,
        payload: dict[str, object],
        *,
        extra_headers: list[tuple[bytes, bytes]] | None = None,
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs: list[tuple[bytes, bytes]] = [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"cache-control", b"no-store"),
            (b"content-length", str(len(raw)).encode("ascii")),
            (b"connection", b"close"),
        ]
        if extra_headers:
            hdrs.extend(extra_headers)
        resp = h11.Response(status_code=status_code, headers=hdrs)
        await stream.send(
            conn.send(resp) + conn.send(h11.Data(data=raw)) + conn.send(h11.EndOfMessage())
        )
