"""AnyIO + h11 WebPortalServer with strict read-only SQLite and dual-cookie isolation."""

from __future__ import annotations

import logging
import secrets
import time
from collections import deque
from pathlib import Path
from urllib.parse import parse_qs

import anyio
import h11
from anyio.abc import SocketStream

from onelife_portal.admin_client import InternalAdminClient
from onelife_portal.db_readonly import ReadOnlyPortalDB
from onelife_portal.http_helpers import (
    BUSY_RAW_RESPONSE,
    ERROR_WRITE_TIMEOUT_SEC,
    HANDLE_TIMEOUT_SEC,
    MAX_INCOMPLETE_EVENT_SIZE,
    RateLimitTracker,
    is_json_content_type,
    is_same_origin,
    normalize_and_validate_path,
    parse_json_body,
    read_http_request,
    resolve_client_ip,
    send_html,
    send_json,
    send_redirect,
)
from onelife_portal.http_helpers import (
    as_clean_str as _as_clean_str,
)
from onelife_portal.http_helpers import (
    is_json_content_type as _is_json_content_type,
)
from onelife_portal.http_helpers import (
    is_same_origin as _is_same_origin,
)
from onelife_portal.http_helpers import (
    normalize_and_validate_path as _normalize_and_validate_path,
)
from onelife_portal.http_helpers import (
    parse_query_int as _parse_query_int,
)
from onelife_portal.pages import ACTIVATE_HTML, ADMIN_HTML, PORTAL_HTML
from onelife_portal.routes_admin import handle_admin_api
from onelife_portal.routes_portal import handle_activate, handle_portal_api

_MAX_REVOKED_JTIS: int = 10_000
_MAX_SUBJECT_MIN_VERSIONS: int = 10_000
_MAX_CONCURRENT_CONNECTIONS: int = 128
_MAX_PORTAL_AUDIT_ACTORS: int = 1000

logger = logging.getLogger(__name__)

__all__ = [
    "_MAX_SUBJECT_MIN_VERSIONS",
    "WebPortalServer",
    "_as_clean_str",
    "_is_json_content_type",
    "_is_same_origin",
    "_normalize_and_validate_path",
    "_parse_query_int",
]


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
        activation_token_ttl_sec: float = 3600.0,
        backup_status_path: Path | None = None,
        secure_cookies: bool = False,
        trust_proxy_headers: bool = False,
        trust_cloudflare: bool = False,
        rate_limit_max_requests: int = 20,
        rate_limit_window_sec: float = 60.0,
        max_concurrent_connections: int = _MAX_CONCURRENT_CONNECTIONS,
    ) -> None:
        self._host = host
        self._port = port
        self._db = ReadOnlyPortalDB(db_path, backup_status_path=backup_status_path)
        self._admin_client = InternalAdminClient(admin_port=admin_port, admin_token=admin_token)
        self._player_secret = player_session_secret or secrets.token_hex(32)
        self._admin_secret = admin_session_secret or secrets.token_hex(32)
        self._secure_cookies = secure_cookies
        self._trust_proxy_headers = trust_proxy_headers
        self._trust_cloudflare = trust_cloudflare
        self._activation_token_ttl_sec = max(1.0, float(activation_token_ttl_sec))
        now_m = time.monotonic()
        self._activation_tokens: dict[str, tuple[str, float]] = {
            tok: (email, now_m + self._activation_token_ttl_sec)
            for tok, email in (activation_tokens or {}).items()
        }
        self._revoked_jtis: dict[str, int] = {}
        self._player_min_versions: dict[str, int] = {}
        self._admin_min_versions: dict[str, int] = {}
        self._portal_audit_actors: deque[tuple[int, int, str, str | None, str]] = deque(
            maxlen=_MAX_PORTAL_AUDIT_ACTORS
        )
        self._portal_audit_events: deque[dict[str, object]] = deque(maxlen=_MAX_PORTAL_AUDIT_ACTORS)
        self._rate_limiter = RateLimitTracker(
            max_requests=rate_limit_max_requests,
            window_sec=rate_limit_window_sec,
        )
        self._admin_verify_cache: dict[str, tuple[float, bool]] = {}
        self._conn_limiter = anyio.CapacityLimiter(max(1, int(max_concurrent_connections)))
        self.bound_port: int = port

    @property
    def host(self) -> str:
        return self._host

    @property
    def db(self) -> ReadOnlyPortalDB:
        return self._db

    @property
    def admin_client(self) -> InternalAdminClient:
        return self._admin_client

    @property
    def player_secret(self) -> str:
        return self._player_secret

    @property
    def admin_secret(self) -> str:
        return self._admin_secret

    @property
    def secure_cookies(self) -> bool:
        return self._secure_cookies

    @property
    def revoked_jtis(self) -> dict[str, int]:
        return self._revoked_jtis

    @property
    def player_min_versions(self) -> dict[str, int]:
        return self._player_min_versions

    @property
    def admin_min_versions(self) -> dict[str, int]:
        return self._admin_min_versions

    @property
    def activation_tokens(self) -> dict[str, tuple[str, float]]:
        return self._activation_tokens

    @property
    def activation_token_ttl_sec(self) -> float:
        return self._activation_token_ttl_sec

    @property
    def admin_verify_cache(self) -> dict[str, tuple[float, bool]]:
        return self._admin_verify_cache

    @property
    def portal_audit_actors(self) -> deque[tuple[int, int, str, str | None, str]]:
        return self._portal_audit_actors

    @property
    def portal_audit_events(self) -> deque[dict[str, object]]:
        return self._portal_audit_events

    @property
    def activation_token_emails(self) -> dict[str, str]:
        return {tok: entry[0] for tok, entry in self._activation_tokens.items()}

    def _check_db_health(self) -> str:
        return self._db.check_health()

    def revoke_jti(self, jti: str, exp: int) -> None:
        if not jti:
            return
        now_sec = int(time.time())
        expired = [k for k, v in self._revoked_jtis.items() if v <= now_sec]
        for k in expired:
            self._revoked_jtis.pop(k, None)
        if jti not in self._revoked_jtis:
            while len(self._revoked_jtis) >= _MAX_REVOKED_JTIS:
                self._revoked_jtis.pop(next(iter(self._revoked_jtis)), None)
        self._revoked_jtis[jti] = exp

    def current_session_version(self, kind: str, email: str) -> int:
        key = email.strip().lower()
        if not key:
            return 0
        if kind == "admin":
            return self._admin_min_versions.get(key, 0)
        return self._player_min_versions.get(key, 0)

    def revoke_subject_sessions(
        self,
        email: str,
        *,
        kinds: tuple[str, ...] = ("player", "admin"),
    ) -> None:
        key = email.strip().lower()
        if not key:
            return
        if "player" in kinds:
            prev_p = self._player_min_versions.pop(key, 0)
            while len(self._player_min_versions) >= _MAX_SUBJECT_MIN_VERSIONS:
                self._player_min_versions.pop(next(iter(self._player_min_versions)), None)
            self._player_min_versions[key] = prev_p + 1
        if "admin" in kinds:
            prev_a = self._admin_min_versions.pop(key, 0)
            while len(self._admin_min_versions) >= _MAX_SUBJECT_MIN_VERSIONS:
                self._admin_min_versions.pop(next(iter(self._admin_min_versions)), None)
            self._admin_min_versions[key] = prev_a + 1
            self._admin_verify_cache.pop(key, None)

    def _revoke_subject_sessions(
        self,
        email: str,
        *,
        kinds: tuple[str, ...] = ("player", "admin"),
    ) -> None:
        self.revoke_subject_sessions(email, kinds=kinds)

    def record_portal_audit_actor(
        self,
        ts_start_ms: int,
        ts_end_ms: int,
        action: str,
        target_email: str | None,
        actor: str,
    ) -> None:
        norm_email = target_email.strip().lower() if target_email and target_email.strip() else None
        self._portal_audit_actors.append((ts_start_ms, ts_end_ms, action, norm_email, actor))
        if action == "activation_token_issue":
            self._portal_audit_events.append(
                {
                    "action": action,
                    "actor": actor,
                    "email": norm_email or "",
                    "tsMs": ts_end_ms,
                    "source": "web_portal",
                }
            )
        logger.info(
            "portal_admin_audit action=%s actor=%s target=%s",
            action,
            actor,
            norm_email or "-",
        )

    def check_identifier_login_blocked(self, identifier: str) -> float:
        return self._rate_limiter.check_identifier_login_blocked(identifier)

    def record_identifier_login_failure(self, identifier: str) -> None:
        self._rate_limiter.record_identifier_login_failure(identifier)

    def reset_identifier_login_failure(self, *identifiers: str) -> None:
        self._rate_limiter.reset_identifier_login_failure(*identifiers)

    def check_rate_limit(self, client_ip: str, route: str) -> bool:
        return self._rate_limiter.check_rate_limit(client_ip, route)

    def clear_admin_verify_cache(self) -> None:
        self._admin_verify_cache.clear()

    async def serve(
        self, *, task_status: anyio.abc.TaskStatus[int] = anyio.TASK_STATUS_IGNORED
    ) -> None:
        listener = await anyio.create_tcp_listener(local_host=self._host, local_port=self._port)
        sock_addr = listener.extra(anyio.abc.SocketAttribute.local_address)  # noqa: S610
        self.bound_port = int(sock_addr[1])
        logger.info("WebPortalServer listening on %s:%s", self._host, self.bound_port)
        task_status.started(self.bound_port)
        async with listener:
            await listener.serve(self._handle_client)

    async def _handle_client(self, stream: SocketStream) -> None:
        conn = h11.Connection(h11.SERVER, max_incomplete_event_size=MAX_INCOMPLETE_EVENT_SIZE)
        peer_addr = stream.extra(anyio.abc.SocketAttribute.remote_address, None)  # noqa: S610
        client_ip = str(peer_addr[0]) if isinstance(peer_addr, tuple) and peer_addr else "unknown"
        async with stream:
            try:
                self._conn_limiter.acquire_nowait()
            except anyio.WouldBlock:
                try:
                    with anyio.move_on_after(1.0):
                        await stream.send(BUSY_RAW_RESPONSE)
                except (OSError, anyio.BrokenResourceError, anyio.ClosedResourceError):
                    pass
                return
            try:
                req_tuple = await read_http_request(stream, conn)
                if req_tuple is None:
                    return
                request, body = req_tuple
                with anyio.move_on_after(HANDLE_TIMEOUT_SEC) as handle_scope:
                    await self._dispatch_request(stream, conn, request, body, client_ip)
                if handle_scope.cancelled_caught and conn.our_state in (
                    h11.IDLE,
                    h11.SEND_RESPONSE,
                ):
                    await self._send_error_safe(stream, conn, 504, "gateway_timeout")
            except h11.RemoteProtocolError:
                if conn.our_state in (h11.IDLE, h11.SEND_RESPONSE):
                    await self._send_error_safe(stream, conn, 400, "bad_request")
            except (
                OSError,
                h11.LocalProtocolError,
                anyio.EndOfStream,
                anyio.BrokenResourceError,
                anyio.ClosedResourceError,
            ):
                return
            except Exception:
                logger.exception("Unhandled error while handling portal request from %s", client_ip)
                if conn.our_state in (h11.IDLE, h11.SEND_RESPONSE):
                    await self._send_error_safe(stream, conn, 500, "internal_server_error")
            finally:
                self._conn_limiter.release()

    @staticmethod
    async def _send_error_safe(
        stream: SocketStream, conn: h11.Connection, status_code: int, error: str
    ) -> None:
        try:
            with anyio.move_on_after(ERROR_WRITE_TIMEOUT_SEC):
                await send_json(stream, conn, status_code, {"error": error})
        except (
            OSError,
            h11.LocalProtocolError,
            anyio.BrokenResourceError,
            anyio.ClosedResourceError,
        ):
            pass

    async def _dispatch_request(
        self,
        stream: SocketStream,
        conn: h11.Connection,
        request: h11.Request,
        raw_body: bytes,
        client_ip: str,
    ) -> None:
        raw_target = request.target.decode("ascii", errors="replace")
        raw_path, _, query_str = raw_target.partition("?")
        method = request.method.decode("ascii", errors="replace").upper()
        is_head = method == "HEAD"
        path = normalize_and_validate_path(raw_path)
        if path is None:
            await send_json(stream, conn, 400, {"error": "invalid_path"}, head_only=is_head)
            return

        qs = parse_qs(query_str)

        headers: dict[str, str] = {}
        cookie_parts: list[str] = []
        for raw_k, raw_v in request.headers:
            k = raw_k.decode("latin-1").lower()
            v = raw_v.decode("latin-1")
            if k == "cookie":
                cookie_parts.append(v)
            elif (
                k in ("origin", "referer", "sec-fetch-site", "content-type", "host")
                and k in headers
            ):
                headers[k] = "\x00duplicate"
            else:
                headers[k] = v
        client_ip = resolve_client_ip(
            client_ip,
            headers,
            trust_proxy_headers=self._trust_proxy_headers,
            trust_cloudflare=self._trust_cloudflare,
        )
        cookie_hdr = "; ".join(cookie_parts)

        if method in ("GET", "HEAD") and path in ("/portal", "/admin/portal"):
            await send_html(stream, conn, 200, PORTAL_HTML, head_only=is_head)
            return
        if method in ("GET", "HEAD") and path in ("/activate", "/admin/activate"):
            await send_html(stream, conn, 200, ACTIVATE_HTML, head_only=is_head)
            return
        if method in ("GET", "HEAD") and path == "/":
            await send_redirect(stream, conn, "/portal")
            return
        if method in ("GET", "HEAD") and path == "/admin":
            await send_html(stream, conn, 200, ADMIN_HTML, head_only=is_head)
            return
        if method in ("GET", "HEAD") and path in ("/health", "/admin/health"):
            db_status = await anyio.to_thread.run_sync(self._check_db_health)
            if db_status == "ok":
                await send_json(stream, conn, 200, {"status": "ok", "db": "ok"}, head_only=is_head)
            else:
                await send_json(
                    stream, conn, 503, {"status": "degraded", "db": db_status}, head_only=is_head
                )
            return

        api_path = path[6:] if path.startswith("/admin/api/") else path
        if is_head:
            if api_path.startswith("/api/"):
                await send_json(stream, conn, 405, {"error": "method_not_allowed"}, head_only=True)
            else:
                await send_json(stream, conn, 404, {"error": "not_found"}, head_only=True)
            return

        if method in ("POST", "PUT", "PATCH", "DELETE"):
            if not is_same_origin(headers):
                await send_json(stream, conn, 403, {"error": "csrf_origin_mismatch"})
                return
            if (
                method == "POST"
                and api_path not in ("/api/portal/logout", "/api/admin/logout")
                and not is_json_content_type(headers)
            ):
                await send_json(stream, conn, 415, {"error": "unsupported_media_type"})
                return

        if method == "POST" and api_path == "/api/activate":
            if not self.check_rate_limit(client_ip, "/api/activate"):
                await send_json(stream, conn, 429, {"error": "rate_limited"})
                return
            await handle_activate(self, stream, conn, raw_body)
            return

        if api_path.startswith("/api/portal/"):
            await handle_portal_api(
                self, stream, conn, method, api_path, qs, cookie_hdr, raw_body, client_ip
            )
            return

        if api_path.startswith("/api/"):
            await handle_admin_api(
                self, stream, conn, method, api_path, qs, cookie_hdr, raw_body, client_ip
            )
            return

        await send_json(stream, conn, 404, {"error": "not_found"})

    def _parse_json(self, raw: bytes) -> dict[str, object] | None:
        return parse_json_body(raw)
