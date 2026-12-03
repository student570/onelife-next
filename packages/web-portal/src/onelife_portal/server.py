"""AnyIO + h11 WebPortalServer with strict read-only SQLite and dual-cookie isolation."""

from __future__ import annotations

import ipaddress
import json
import logging
import secrets
import sqlite3
import time
from collections import deque
from pathlib import Path
from typing import cast
from urllib.parse import parse_qs, quote, unquote, urlsplit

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

_MAX_INCOMPLETE_EVENT_SIZE: int = 16384
_READ_TIMEOUT_SEC: float = 5.0
_HANDLE_TIMEOUT_SEC: float = 15.0
_ADMIN_VERIFY_CACHE_TTL_SEC: float = 5.0
_MAX_REVOKED_JTIS: int = 10_000
_MAX_SUBJECT_MIN_VERSIONS: int = 10_000
_MAX_RATE_BUCKETS: int = 4096
_MAX_ADMIN_VERIFY_CACHE: int = 1024
_MAX_CONCURRENT_CONNECTIONS: int = 128
_MAX_PORTAL_AUDIT_ACTORS: int = 1000
_MAX_ACTIVATION_TOKENS: int = 4096

logger = logging.getLogger(__name__)

_HTML_CSP: bytes = (
    b"default-src 'self'; script-src 'self' 'unsafe-inline'; "
    b"style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    b"base-uri 'none'; frame-ancestors 'none'"
)

_COMMON_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cache-control", b"no-store"),
)

_BUSY_BODY: bytes = json.dumps({"error": "server_busy"}, ensure_ascii=False).encode("utf-8")
_BUSY_RAW_RESPONSE: bytes = (
    b"HTTP/1.1 503 Service Unavailable\r\n"
    b"content-type: application/json; charset=utf-8\r\n"
    b"x-content-type-options: nosniff\r\n"
    b"x-frame-options: DENY\r\n"
    b"referrer-policy: no-referrer\r\n"
    b"cache-control: no-store\r\n"
    b"retry-after: 1\r\n"
    + f"content-length: {len(_BUSY_BODY)}\r\n".encode("ascii")
    + b"connection: close\r\n\r\n"
    + _BUSY_BODY
)

_ACTIVATE_RESP_WHITELIST: frozenset[str] = frozenset(
    {"ok", "email", "soulId", "role", "status", "error"}
)

_ADMIN_WRITE_FIELD_WHITELIST: dict[str, frozenset[str]] = {
    "/api/accounts/create": frozenset({"email", "key", "role", "status", "soulId", "note"}),
    "/api/accounts/update": frozenset({"email", "key", "role", "status", "soulId", "note"}),
    "/api/accounts/status": frozenset({"identifier", "email", "status"}),
    "/api/accounts/delete": frozenset({"email"}),
    "/api/portal-modules": frozenset({"modules"}),
}


def _parse_query_int(
    qs: dict[str, list[str]],
    key: str,
    default: int,
    *,
    min_val: int,
    max_val: int,
) -> int:
    values = qs.get(key)
    if not values:
        return default
    raw = values[0].strip()
    if not raw or not (raw.isascii() and raw.isdigit()):
        return default
    return max(min_val, min(int(raw), max_val))


def _normalize_and_validate_path(raw_path: str) -> str | None:
    if not raw_path or not raw_path.startswith("/"):
        return None
    decoded = unquote(raw_path)
    if "\x00" in raw_path or "\\" in raw_path or "\x00" in decoded or "\\" in decoded:
        return None
    if any(seg == ".." for seg in raw_path.split("/")) or any(
        seg == ".." for seg in decoded.split("/")
    ):
        return None
    if len(raw_path) > 1 and raw_path.endswith("/"):
        return raw_path.rstrip("/") or "/"
    return raw_path


def _as_clean_str(val: object) -> str:
    return val.strip() if isinstance(val, str) else ""


def _is_same_origin(headers: dict[str, str]) -> bool:
    sec_fetch_site = headers.get("sec-fetch-site", "").strip().lower()
    if sec_fetch_site and sec_fetch_site not in ("same-origin", "none"):
        return False
    host = headers.get("host", "").strip().lower()
    origin = headers.get("origin", "").strip()
    referer = headers.get("referer", "").strip()
    if not origin and not referer:
        return True
    if not host:
        return False
    if origin:
        parsed = urlsplit(origin)
        if (
            parsed.scheme.lower() not in ("http", "https")
            or not parsed.netloc
            or parsed.netloc.lower() != host
        ):
            return False
    if referer:
        parsed_ref = urlsplit(referer)
        if (
            parsed_ref.scheme.lower() not in ("http", "https")
            or not parsed_ref.netloc
            or parsed_ref.netloc.lower() != host
        ):
            return False
    return True


def _is_json_content_type(headers: dict[str, str]) -> bool:
    ct = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    return ct == "application/json"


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
        self._rate_limit_max = max(1, int(rate_limit_max_requests))
        self._rate_limit_window = max(1.0, float(rate_limit_window_sec))
        self._rate_buckets: dict[tuple[str, str], deque[float]] = {}
        self._admin_verify_cache: dict[str, tuple[float, bool]] = {}
        self._conn_limiter = anyio.CapacityLimiter(max(1, int(max_concurrent_connections)))
        self.bound_port: int = port

    @property
    def host(self) -> str:
        return self._host

    @property
    def activation_token_ttl_sec(self) -> float:
        return self._activation_token_ttl_sec

    @property
    def activation_token_emails(self) -> dict[str, str]:
        return {tok: entry[0] for tok, entry in self._activation_tokens.items()}

    def _check_db_health(self) -> bool:
        conn = self._db.connect_ro()
        if conn is None:
            return False
        try:
            conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False
        finally:
            conn.close()

    def _prune_expired_activation_tokens(self, now_m: float) -> None:
        expired = [tok for tok, (_em, exp) in self._activation_tokens.items() if exp <= now_m]
        for tok in expired:
            self._activation_tokens.pop(tok, None)

    @staticmethod
    def _mask_token_preview(token: str) -> str:
        if len(token) > 12:
            return f"{token[:6]}...{token[-4:]}"
        if len(token) > 4:
            return f"{token[:3]}..."
        return "***"

    def _list_activation_tokens_summary(self) -> dict[str, object]:
        now_m = time.monotonic()
        self._prune_expired_activation_tokens(now_m)
        items: list[dict[str, object]] = []
        for tok, (email, exp) in self._activation_tokens.items():
            items.append(
                {
                    "email": email,
                    "tokenPreview": self._mask_token_preview(tok),
                    "expiresInSec": max(0, int(exp - now_m)),
                }
            )
        return {
            "items": items,
            "total": len(items),
            "ttlSec": int(self._activation_token_ttl_sec),
        }

    def _revoke_jti(self, jti: str, exp: int) -> None:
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

    def _current_session_version(self, kind: str, email: str) -> int:
        key = email.strip().lower()
        if not key:
            return 0
        if kind == "admin":
            return self._admin_min_versions.get(key, 0)
        return self._player_min_versions.get(key, 0)

    def _revoke_subject_sessions(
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

    def _record_portal_audit_actor(
        self,
        ts_start_ms: int,
        ts_end_ms: int,
        action: str,
        target_email: str | None,
        actor: str,
    ) -> None:
        norm_email = target_email.strip().lower() if target_email and target_email.strip() else None
        self._portal_audit_actors.append((ts_start_ms, ts_end_ms, action, norm_email, actor))
        logger.info(
            "portal_admin_audit action=%s actor=%s target=%s",
            action,
            actor,
            norm_email or "-",
        )

    def _enrich_audit_actor(self, item: dict[str, object]) -> dict[str, object]:
        existing_actor = item.get("actor")
        if isinstance(existing_actor, str) and existing_actor.strip():
            return item
        action = str(item.get("action", ""))
        raw_email = item.get("email")
        email_low = (
            raw_email.strip().lower() if isinstance(raw_email, str) and raw_email.strip() else None
        )
        raw_ts = item.get("tsMs")
        if not isinstance(raw_ts, int) or isinstance(raw_ts, bool):
            raw_ts = item.get("ts_ms")
        ts_ms = raw_ts if isinstance(raw_ts, int) and not isinstance(raw_ts, bool) else 0
        for ts_start, ts_end, rec_action, rec_email, rec_actor in reversed(
            self._portal_audit_actors
        ):
            if rec_action != action:
                continue
            if rec_email is not None and email_low is not None and rec_email != email_low:
                continue
            if ts_ms == 0 or (ts_start - 2000 <= ts_ms <= ts_end + 5000):
                return {**item, "actor": rec_actor}
        return item

    def _resolve_client_ip(self, peer_ip: str, headers: dict[str, str]) -> str:
        if not self._trust_proxy_headers or peer_ip not in ("127.0.0.1", "::1"):
            return peer_ip
        for header_name in ("cf-connecting-ip", "x-forwarded-for"):
            raw = headers.get(header_name, "").strip()
            if not raw:
                continue
            candidate = raw.split(",", 1)[0].strip()
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                continue
        return peer_ip

    def _check_rate_limit(self, client_ip: str, route: str) -> bool:
        now_m = time.monotonic()
        cutoff = now_m - self._rate_limit_window
        key = (client_ip, route)
        if key not in self._rate_buckets and len(self._rate_buckets) >= _MAX_RATE_BUCKETS:
            stale_keys = [k for k, q in self._rate_buckets.items() if not q or q[-1] <= cutoff]
            for k in stale_keys:
                self._rate_buckets.pop(k, None)
            while len(self._rate_buckets) >= _MAX_RATE_BUCKETS:
                self._rate_buckets.pop(next(iter(self._rate_buckets)), None)
        bucket = self._rate_buckets.setdefault(key, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self._rate_limit_max:
            return False
        bucket.append(now_m)
        return True

    def _cache_admin_verify(self, email: str, now_m: float, is_valid: bool) -> None:
        if email not in self._admin_verify_cache and (
            len(self._admin_verify_cache) >= _MAX_ADMIN_VERIFY_CACHE
        ):
            expired = [
                k
                for k, (ts, _ok) in self._admin_verify_cache.items()
                if (now_m - ts) >= _ADMIN_VERIFY_CACHE_TTL_SEC
            ]
            for k in expired:
                self._admin_verify_cache.pop(k, None)
            while len(self._admin_verify_cache) >= _MAX_ADMIN_VERIFY_CACHE:
                self._admin_verify_cache.pop(next(iter(self._admin_verify_cache)), None)
        self._admin_verify_cache[email] = (now_m, is_valid)

    async def _verify_active_admin(self, email: str) -> tuple[int, bool]:
        now_m = time.monotonic()
        cached = self._admin_verify_cache.get(email)
        if cached is not None and (now_m - cached[0]) < _ADMIN_VERIFY_CACHE_TTL_SEC:
            return (200 if cached[1] else 401, cached[1])
        st, resp = await self._admin_client.request_json(
            "POST", "/internal/accounts/get", {"identifier": email}
        )
        if st >= 500:
            return (502, False)
        if st == 404 or st != 200:
            self._cache_admin_verify(email, now_m, False)
            return (401, False)
        raw_acc = resp.get("account")
        if not isinstance(raw_acc, dict):
            self._cache_admin_verify(email, now_m, False)
            return (401, False)
        acc = {str(k): v for k, v in cast(dict[object, object], raw_acc).items()}
        is_valid = acc.get("role") == "admin" and acc.get("status") == "active"
        self._cache_admin_verify(email, now_m, is_valid)
        return (200 if is_valid else 401, is_valid)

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
        conn = h11.Connection(h11.SERVER, max_incomplete_event_size=_MAX_INCOMPLETE_EVENT_SIZE)
        peer_addr = stream.extra(anyio.abc.SocketAttribute.remote_address, None)  # noqa: S610
        client_ip = str(peer_addr[0]) if isinstance(peer_addr, tuple) and peer_addr else "unknown"
        async with stream:
            try:
                self._conn_limiter.acquire_nowait()
            except anyio.WouldBlock:
                try:
                    with anyio.move_on_after(1.0):
                        await stream.send(_BUSY_RAW_RESPONSE)
                except (
                    OSError,
                    anyio.BrokenResourceError,
                    anyio.ClosedResourceError,
                ):
                    pass
                return
            try:
                req_tuple = await self._read_request(stream, conn)
                if req_tuple is None:
                    return
                request, body = req_tuple
                with anyio.move_on_after(_HANDLE_TIMEOUT_SEC) as handle_scope:
                    await self._dispatch_request(stream, conn, request, body, client_ip)
                if handle_scope.cancelled_caught and conn.our_state is h11.IDLE:
                    try:
                        await self._send_json(stream, conn, 504, {"error": "gateway_timeout"})
                    except (
                        OSError,
                        h11.LocalProtocolError,
                        anyio.BrokenResourceError,
                        anyio.ClosedResourceError,
                    ):
                        pass
            except h11.RemoteProtocolError:
                if conn.our_state is h11.IDLE:
                    try:
                        await self._send_json(stream, conn, 400, {"error": "bad_request"})
                    except (
                        OSError,
                        h11.LocalProtocolError,
                        anyio.BrokenResourceError,
                        anyio.ClosedResourceError,
                    ):
                        pass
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
                if conn.our_state is h11.IDLE:
                    try:
                        await self._send_json(stream, conn, 500, {"error": "internal_server_error"})
                    except (
                        OSError,
                        h11.LocalProtocolError,
                        anyio.BrokenResourceError,
                        anyio.ClosedResourceError,
                    ):
                        pass
            finally:
                self._conn_limiter.release()

    async def _read_request(
        self, stream: SocketStream, conn: h11.Connection
    ) -> tuple[h11.Request, bytes] | None:
        request: h11.Request | None = None
        body = bytearray()
        with anyio.move_on_after(_READ_TIMEOUT_SEC) as scope:
            while True:
                ev = conn.next_event()
                if ev is h11.NEED_DATA:
                    data = await stream.receive(4096)
                    if not data:
                        return None
                    conn.receive_data(data)
                    continue
                if isinstance(ev, h11.Request):
                    request = ev
                elif isinstance(ev, h11.Data):
                    if len(body) + len(ev.data) > 65536:
                        await self._send_json(stream, conn, 413, {"error": "payload_too_large"})
                        return None
                    body.extend(ev.data)
                elif isinstance(ev, h11.EndOfMessage):
                    break
                elif isinstance(ev, h11.ConnectionClosed):
                    return None
        if scope.cancelled_caught or request is None:
            return None
        return request, bytes(body)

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
        path = _normalize_and_validate_path(raw_path)
        if path is None:
            await self._send_json(stream, conn, 400, {"error": "invalid_path"})
            return

        qs = parse_qs(query_str)
        method = request.method.decode("ascii", errors="replace").upper()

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
        client_ip = self._resolve_client_ip(client_ip, headers)
        cookie_hdr = "; ".join(cookie_parts)

        if method == "GET" and path in ("/portal", "/admin/portal"):
            await self._send_html(stream, conn, 200, PORTAL_HTML)
            return
        if method == "GET" and path in ("/activate", "/admin/activate"):
            await self._send_html(stream, conn, 200, ACTIVATE_HTML)
            return
        if method == "GET" and path == "/":
            await self._send_redirect(stream, conn, "/portal")
            return
        if method == "GET" and path == "/admin":
            await self._send_html(stream, conn, 200, ADMIN_HTML)
            return
        if method == "GET" and path in ("/health", "/admin/health"):
            db_ok = await anyio.to_thread.run_sync(self._check_db_health)
            if db_ok:
                await self._send_json(stream, conn, 200, {"status": "ok", "db": "ok"})
            else:
                await self._send_json(
                    stream, conn, 503, {"status": "degraded", "db": "unavailable"}
                )
            return

        api_path = path[6:] if path.startswith("/admin/api/") else path

        if method in ("POST", "PUT", "PATCH", "DELETE"):
            if not _is_same_origin(headers):
                await self._send_json(stream, conn, 403, {"error": "csrf_origin_mismatch"})
                return
            if (
                method == "POST"
                and api_path not in ("/api/portal/logout", "/api/admin/logout")
                and not _is_json_content_type(headers)
            ):
                await self._send_json(stream, conn, 415, {"error": "unsupported_media_type"})
                return

        if method == "POST" and api_path == "/api/activate":
            if not self._check_rate_limit(client_ip, "/api/activate"):
                await self._send_json(stream, conn, 429, {"error": "rate_limited"})
                return
            await self._handle_activate(stream, conn, raw_body)
            return

        if api_path.startswith("/api/portal/"):
            await self._handle_portal_api(
                stream, conn, method, api_path, qs, cookie_hdr, raw_body, client_ip
            )
            return

        if api_path.startswith("/api/"):
            await self._handle_admin_api(
                stream, conn, method, api_path, qs, cookie_hdr, raw_body, client_ip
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
        return {str(k): v for k, v in cast(dict[object, object], obj).items()}

    async def _handle_activate(
        self, stream: SocketStream, conn: h11.Connection, raw_body: bytes
    ) -> None:
        data = self._parse_json(raw_body)
        if data is None:
            await self._send_json(stream, conn, 400, {"error": "invalid_json"})
            return
        token = _as_clean_str(data.get("token"))
        soul_id = _as_clean_str(data.get("soulId"))
        key = _as_clean_str(data.get("key"))
        if not soul_id or not key:
            await self._send_json(stream, conn, 400, {"error": "missing_soul_id_or_key"})
            return
        token_entry = self._activation_tokens.pop(token, None) if token else None
        if token_entry is None:
            await self._send_json(stream, conn, 400, {"error": "invalid_or_expired_token"})
            return
        email, expires_at = token_entry
        if time.monotonic() > expires_at:
            await self._send_json(stream, conn, 400, {"error": "invalid_or_expired_token"})
            return
        try:
            status, resp = await self._admin_client.request_json(
                "POST",
                "/internal/activate",
                {"email": email, "soulId": soul_id, "key": key},
            )
        except BaseException:
            if time.monotonic() <= expires_at:
                self._activation_tokens.setdefault(token, (email, expires_at))
            raise
        # Keep token consumed only when activation succeeded (200) or account already exists (409).
        # Restore on 400 validation errors and 5xx transient/database failures if not expired.
        if status not in (200, 409) and time.monotonic() <= expires_at:
            self._activation_tokens.setdefault(token, (email, expires_at))
        safe_resp = {k: v for k, v in resp.items() if k in _ACTIVATE_RESP_WHITELIST}
        await self._send_json(stream, conn, status, safe_resp)

    async def _handle_portal_api(
        self,
        stream: SocketStream,
        conn: h11.Connection,
        method: str,
        path: str,
        qs: dict[str, list[str]],
        cookie_hdr: str,
        raw_body: bytes,
        client_ip: str,
    ) -> None:
        if method == "POST" and path == "/api/portal/login":
            if not self._check_rate_limit(client_ip, "/api/portal/login"):
                await self._send_json(stream, conn, 429, {"error": "rate_limited"})
                return
            data = self._parse_json(raw_body)
            if data is None:
                await self._send_json(stream, conn, 400, {"error": "invalid_json"})
                return
            raw_id = data.get("identifier")
            identifier = (
                _as_clean_str(raw_id)
                if isinstance(raw_id, str) and raw_id.strip()
                else _as_clean_str(data.get("email"))
            )
            raw_key = data.get("key")
            key_str = raw_key if isinstance(raw_key, str) else ""
            status, resp = await self._admin_client.request_json(
                "POST",
                "/internal/auth/verify",
                {"identifier": identifier, "key": key_str},
            )
            if status != 200 or resp.get("ok") is not True:
                await self._send_json(stream, conn, 401, {"error": "invalid_credentials"})
                return
            email = _as_clean_str(resp.get("email"))
            if not email:
                await self._send_json(stream, conn, 502, {"error": "invalid_upstream_account"})
                return
            _, set_cookie = issue_session_cookie(
                kind="player",
                subject=email,
                secret=self._player_secret,
                secure=self._secure_cookies,
                version=self._current_session_version("player", email),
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
            cur_sess = verify_session_cookie(
                cookie_hdr,
                expected_kind="player",
                secret=self._player_secret,
                revoked_jtis=self._revoked_jtis,
                subject_min_versions=self._player_min_versions,
            )
            if cur_sess is not None and cur_sess.jti:
                self._revoke_jti(cur_sess.jti, cur_sess.exp)
            await self._send_json(
                stream,
                conn,
                200,
                {"ok": True},
                extra_headers=[
                    (
                        b"set-cookie",
                        clear_session_cookie("player", secure=self._secure_cookies).encode("ascii"),
                    )
                ],
            )
            return

        if method == "GET" and path == "/api/portal/leaderboards":
            limit = _parse_query_int(qs, "limit", 20, min_val=1, max_val=100)
            lb = await anyio.to_thread.run_sync(lambda: self._db.get_leaderboards(limit=limit))
            await self._send_json(stream, conn, 200, lb)
            return

        if method == "GET" and path == "/api/portal/modules":
            status, resp = await self._admin_client.request_json("GET", "/internal/portal-modules")
            await self._send_json(stream, conn, status, resp)
            return

        sess = verify_session_cookie(
            cookie_hdr,
            expected_kind="player",
            secret=self._player_secret,
            revoked_jtis=self._revoked_jtis,
            subject_min_versions=self._player_min_versions,
        )
        if sess is None:
            await self._send_json(stream, conn, 401, {"error": "player_auth_required"})
            return

        st_me, acc_resp = await self._admin_client.request_json(
            "POST", "/internal/accounts/get", {"identifier": sess.subject}
        )
        if st_me >= 500:
            await self._send_json(stream, conn, 502, {"error": "upstream_unavailable"})
            return
        raw_acc = acc_resp.get("account") if st_me == 200 else None
        mine: dict[str, object] | None = (
            {str(k): v for k, v in cast(dict[object, object], raw_acc).items()}
            if isinstance(raw_acc, dict)
            else None
        )
        if st_me == 404 or mine is None or mine.get("status") != "active":
            if sess.jti:
                self._revoke_jti(sess.jti, sess.exp)
            await self._send_json(
                stream,
                conn,
                401,
                {"error": "account_inactive_or_missing"},
                extra_headers=[
                    (
                        b"set-cookie",
                        clear_session_cookie("player", secure=self._secure_cookies).encode("ascii"),
                    )
                ],
            )
            return

        if method == "GET" and path == "/api/portal/me":
            soul_id = mine.get("soulId")
            await self._send_json(
                stream,
                conn,
                200,
                {
                    "authenticated": True,
                    "account": {
                        "email": sess.subject,
                        "soulId": soul_id,
                        "role": mine.get("role", "player"),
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
            soul_id_str = _as_clean_str(data.get("soulId"))
            status, resp = await self._admin_client.request_json(
                "POST",
                "/internal/bind-soul",
                {"identifier": sess.subject, "soulId": soul_id_str},
            )
            await self._send_json(stream, conn, status, resp)
            return

        if method == "GET" and path == "/api/portal/history":
            page = _parse_query_int(qs, "page", 1, min_val=1, max_val=100000)
            ps = _parse_query_int(qs, "pageSize", 20, min_val=1, max_val=100)
            min_age = _parse_query_int(qs, "minAge", 0, min_val=0, max_val=1000)
            eve_only = qs.get("eveOnly", ["0"])[0] == "1"
            req_soul = qs.get("soulId", [""])[0].strip()[:128]
            q = qs.get("q", [""])[0][:128]
            is_admin = mine.get("role") == "admin"
            my_soul = _as_clean_str(mine.get("soulId"))

            effective_soul: str | None
            rel_soul: str | None = None
            if is_admin:
                effective_soul = req_soul or None
            elif req_soul:
                if my_soul and req_soul.lower() == my_soul.lower():
                    effective_soul = my_soul
                    rel_soul = my_soul
                elif my_soul and await anyio.to_thread.run_sync(
                    self._db.are_souls_bonded, my_soul, req_soul
                ):
                    effective_soul = req_soul
                    rel_soul = my_soul
                else:
                    await self._send_json(stream, conn, 403, {"error": "forbidden_soul_query"})
                    return
            else:
                if not my_soul:
                    await self._send_json(
                        stream,
                        conn,
                        200,
                        {
                            "total": 0,
                            "relationsTotal": 0,
                            "page": page,
                            "pageSize": ps,
                            "items": [],
                            "relations": [],
                        },
                    )
                    return
                effective_soul = my_soul
                rel_soul = my_soul

            hist = await anyio.to_thread.run_sync(
                lambda: self._db.query_history(
                    soul_id=effective_soul,
                    relations_soul_id=rel_soul,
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

    async def _handle_admin_write(
        self,
        stream: SocketStream,
        conn: h11.Connection,
        path: str,
        raw_body: bytes,
        actor: str,
    ) -> None:
        data = self._parse_json(raw_body)
        if data is None:
            await self._send_json(stream, conn, 400, {"error": "invalid_json"})
            return
        allowed_keys = _ADMIN_WRITE_FIELD_WHITELIST[path]
        sanitized: dict[str, object] = {k: v for k, v in data.items() if k in allowed_keys}
        sanitized["actor"] = actor

        if path == "/api/accounts/update":
            await self._handle_admin_account_update(stream, conn, sanitized, actor)
            return

        upstream_map = {
            "/api/accounts/create": ("/internal/accounts/upsert", "account_upsert"),
            "/api/accounts/status": ("/internal/accounts/status", "account_status"),
            "/api/accounts/delete": ("/internal/accounts/delete", "account_delete"),
            "/api/portal-modules": ("/internal/portal-modules", "portal_modules_update"),
        }
        if path == "/api/accounts/create":
            sanitized["createOnly"] = True
        if path == "/api/accounts/status":
            raw_status_id = sanitized.get("identifier")
            if not (isinstance(raw_status_id, str) and raw_status_id.strip()):
                fallback_email = _as_clean_str(sanitized.get("email"))
                if fallback_email:
                    sanitized["identifier"] = fallback_email
            sanitized.pop("email", None)
        upstream, audit_action = upstream_map[path]
        ts_start = int(time.time() * 1000)
        status, resp = await self._admin_client.request_json("POST", upstream, sanitized)
        ts_end = int(time.time() * 1000)

        if path in ("/api/accounts/create", "/api/accounts/status", "/api/accounts/delete"):
            self._admin_verify_cache.clear()

        if status == 200:
            target_email: str | None = None
            raw_acc = resp.get("account")
            if isinstance(raw_acc, dict):
                acc_map = {str(k): v for k, v in cast(dict[object, object], raw_acc).items()}
                target_email = _as_clean_str(acc_map.get("email")) or None
            if target_email is None:
                target_email = (
                    _as_clean_str(resp.get("email"))
                    or _as_clean_str(sanitized.get("email"))
                    or _as_clean_str(sanitized.get("identifier"))
                    or None
                )
            self._record_portal_audit_actor(ts_start, ts_end, audit_action, target_email, actor)

            if target_email is not None:
                if path == "/api/accounts/delete":
                    self._revoke_subject_sessions(target_email, kinds=("player", "admin"))
                elif path == "/api/accounts/status":
                    new_status = _as_clean_str(
                        resp.get("status") or sanitized.get("status")
                    ).lower()
                    if new_status != "active":
                        self._revoke_subject_sessions(target_email, kinds=("player", "admin"))
                elif path == "/api/accounts/create":
                    self._revoke_subject_sessions(target_email, kinds=("player", "admin"))

        await self._send_json(stream, conn, status, resp)

    async def _handle_admin_account_update(
        self,
        stream: SocketStream,
        conn: h11.Connection,
        sanitized: dict[str, object],
        actor: str,
    ) -> None:
        email = _as_clean_str(sanitized.get("email")).lower()
        if not email:
            await self._send_json(stream, conn, 400, {"error": "email_required"})
            return

        st_get, get_resp = await self._admin_client.request_json(
            "POST", "/internal/accounts/get", {"identifier": email}
        )
        if st_get >= 500:
            await self._send_json(stream, conn, 502, {"error": "upstream_unavailable"})
            return
        raw_existing = get_resp.get("account") if st_get == 200 else None
        if st_get == 404 or not isinstance(raw_existing, dict):
            await self._send_json(stream, conn, 404, {"error": "account_not_found"})
            return

        existing = {str(k): v for k, v in cast(dict[object, object], raw_existing).items()}
        prev_role = _as_clean_str(existing.get("role")).lower() or "player"
        prev_status = _as_clean_str(existing.get("status")).lower() or "active"
        prev_soul_raw = existing.get("soulId")
        prev_soul: str | None = (
            prev_soul_raw.strip()
            if isinstance(prev_soul_raw, str) and prev_soul_raw.strip()
            else None
        )
        prev_note = existing.get("note") if isinstance(existing.get("note"), str) else ""

        if "role" in sanitized and not isinstance(sanitized["role"], str):
            await self._send_json(stream, conn, 400, {"error": "invalid_field_type"})
            return
        if "status" in sanitized and not isinstance(sanitized["status"], str):
            await self._send_json(stream, conn, 400, {"error": "invalid_field_type"})
            return
        if "note" in sanitized and not isinstance(sanitized["note"], str):
            await self._send_json(stream, conn, 400, {"error": "invalid_field_type"})
            return
        if (
            "key" in sanitized
            and sanitized["key"] is not None
            and not isinstance(sanitized["key"], str)
        ):
            await self._send_json(stream, conn, 400, {"error": "invalid_field_type"})
            return
        if (
            "soulId" in sanitized
            and sanitized["soulId"] is not None
            and not isinstance(sanitized["soulId"], str)
        ):
            await self._send_json(stream, conn, 400, {"error": "invalid_field_type"})
            return

        merged_role = _as_clean_str(sanitized["role"]).lower() if "role" in sanitized else prev_role
        merged_status = (
            _as_clean_str(sanitized["status"]).lower() if "status" in sanitized else prev_status
        )
        merged_note = str(sanitized["note"]) if "note" in sanitized else prev_note
        if "soulId" in sanitized:
            raw_soul_in = sanitized["soulId"]
            merged_soul: str | None = (
                raw_soul_in.strip() or None if isinstance(raw_soul_in, str) else None
            )
        else:
            merged_soul = prev_soul

        raw_key = sanitized.get("key")
        key_str = raw_key.strip() if isinstance(raw_key, str) else ""
        key_provided = bool(key_str)

        role_changed = merged_role != prev_role
        status_changed = merged_status != prev_status
        soul_changed = merged_soul != prev_soul
        note_changed = merged_note != prev_note

        ts_start = int(time.time() * 1000)
        audit_action = "account_upsert"
        status: int
        resp: dict[str, object]
        if not key_provided:
            if not role_changed and not status_changed and not soul_changed and not note_changed:
                await self._send_json(stream, conn, 200, {"ok": True, "account": existing})
                return
            if status_changed and not role_changed and not soul_changed and not note_changed:
                audit_action = "account_status"
                status, resp = await self._admin_client.request_json(
                    "POST",
                    "/internal/accounts/status",
                    {"identifier": email, "status": merged_status, "actor": actor},
                )
                if status == 200:
                    updated_acc: dict[str, object] = {**existing, "status": merged_status}
                    resp = {"ok": True, "account": updated_acc}
            elif (
                soul_changed
                and prev_soul is None
                and merged_soul is not None
                and not role_changed
                and not status_changed
                and not note_changed
            ):
                audit_action = "bind_soul"
                status, resp = await self._admin_client.request_json(
                    "POST",
                    "/internal/bind-soul",
                    {"identifier": email, "soulId": merged_soul, "actor": actor},
                )
                if status == 200:
                    bound_acc: dict[str, object] = {**existing, "soulId": merged_soul}
                    resp = {"ok": True, "account": bound_acc}
            else:
                payload: dict[str, object] = {
                    "email": email,
                    "role": merged_role,
                    "status": merged_status,
                    "soulId": merged_soul,
                    "note": merged_note,
                    "actor": actor,
                }
                status, resp = await self._admin_client.request_json(
                    "POST", "/internal/accounts/upsert", payload
                )
        else:
            payload = {
                "email": email,
                "key": key_str,
                "role": merged_role,
                "status": merged_status,
                "soulId": merged_soul,
                "note": merged_note,
                "actor": actor,
            }
            status, resp = await self._admin_client.request_json(
                "POST", "/internal/accounts/upsert", payload
            )
        ts_end = int(time.time() * 1000)

        self._admin_verify_cache.clear()
        if status == 200:
            self._record_portal_audit_actor(ts_start, ts_end, audit_action, email, actor)
            if key_provided or merged_status != "active":
                self._revoke_subject_sessions(email, kinds=("player", "admin"))
            elif prev_role == "admin" and merged_role != "admin":
                self._revoke_subject_sessions(email, kinds=("admin",))

        await self._send_json(stream, conn, status, resp)

    async def _handle_admin_api(
        self,
        stream: SocketStream,
        conn: h11.Connection,
        method: str,
        path: str,
        qs: dict[str, list[str]],
        cookie_hdr: str,
        raw_body: bytes,
        client_ip: str,
    ) -> None:
        if method == "POST" and path == "/api/admin/login":
            if not self._check_rate_limit(client_ip, "/api/admin/login"):
                await self._send_json(stream, conn, 429, {"error": "rate_limited"})
                return
            data = self._parse_json(raw_body)
            if data is None:
                await self._send_json(stream, conn, 400, {"error": "invalid_json"})
                return
            raw_id = data.get("identifier")
            identifier = (
                _as_clean_str(raw_id)
                if isinstance(raw_id, str) and raw_id.strip()
                else _as_clean_str(data.get("email"))
            )
            raw_key = data.get("key")
            key_str = raw_key if isinstance(raw_key, str) else ""
            status, resp = await self._admin_client.request_json(
                "POST",
                "/internal/auth/verify",
                {
                    "identifier": identifier,
                    "key": key_str,
                },
            )
            if status != 200 or resp.get("ok") is not True or resp.get("role") != "admin":
                await self._send_json(stream, conn, 403, {"error": "admin_auth_failed"})
                return
            email = _as_clean_str(resp.get("email"))
            if not email:
                await self._send_json(stream, conn, 502, {"error": "invalid_upstream_account"})
                return
            self._cache_admin_verify(email, time.monotonic(), True)
            _, set_cookie = issue_session_cookie(
                kind="admin",
                subject=email,
                secret=self._admin_secret,
                secure=self._secure_cookies,
                version=self._current_session_version("admin", email),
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
            cur_sess = verify_session_cookie(
                cookie_hdr,
                expected_kind="admin",
                secret=self._admin_secret,
                revoked_jtis=self._revoked_jtis,
                subject_min_versions=self._admin_min_versions,
            )
            if cur_sess is not None and cur_sess.jti:
                self._revoke_jti(cur_sess.jti, cur_sess.exp)
            await self._send_json(
                stream,
                conn,
                200,
                {"ok": True},
                extra_headers=[
                    (
                        b"set-cookie",
                        clear_session_cookie("admin", secure=self._secure_cookies).encode("ascii"),
                    )
                ],
            )
            return

        sess = verify_session_cookie(
            cookie_hdr,
            expected_kind="admin",
            secret=self._admin_secret,
            revoked_jtis=self._revoked_jtis,
            subject_min_versions=self._admin_min_versions,
        )
        if sess is None:
            await self._send_json(stream, conn, 401, {"error": "admin_auth_required"})
            return

        verify_status, is_active_admin = await self._verify_active_admin(sess.subject)
        if verify_status >= 500:
            await self._send_json(stream, conn, 502, {"error": "upstream_unavailable"})
            return
        if not is_active_admin:
            if sess.jti:
                self._revoke_jti(sess.jti, sess.exp)
            await self._send_json(
                stream,
                conn,
                401,
                {"error": "admin_account_revoked"},
                extra_headers=[
                    (
                        b"set-cookie",
                        clear_session_cookie("admin", secure=self._secure_cookies).encode("ascii"),
                    )
                ],
            )
            return

        if method == "GET" and path == "/api/overview":
            ov = await anyio.to_thread.run_sync(self._db.get_overview)
            await self._send_json(stream, conn, 200, ov)
            return
        if method == "GET" and path == "/api/audit":
            limit = _parse_query_int(qs, "limit", 50, min_val=1, max_val=200)
            items = await anyio.to_thread.run_sync(lambda: self._db.get_audit_log(limit=limit))
            enriched = [self._enrich_audit_actor(item) for item in items]
            await self._send_json(stream, conn, 200, {"items": enriched})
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
        if method == "GET" and path == "/api/activation-tokens":
            await self._send_json(stream, conn, 200, self._list_activation_tokens_summary())
            return
        if method == "POST" and path == "/api/activation-tokens":
            await self._handle_admin_issue_activation_token(stream, conn, raw_body, sess.subject)
            return

        if method == "POST" and path in _ADMIN_WRITE_FIELD_WHITELIST:
            await self._handle_admin_write(stream, conn, path, raw_body, sess.subject)
            return

        await self._send_json(stream, conn, 404, {"error": "not_found"})

    async def _handle_admin_issue_activation_token(
        self,
        stream: SocketStream,
        conn: h11.Connection,
        raw_body: bytes,
        actor: str,
    ) -> None:
        data = self._parse_json(raw_body)
        if data is None:
            await self._send_json(stream, conn, 400, {"error": "invalid_json"})
            return
        email = _as_clean_str(data.get("email")).lower()
        if not email or any(ch.isspace() for ch in email) or len(email) > 254:
            await self._send_json(stream, conn, 400, {"error": "invalid_email"})
            return
        raw_token = data.get("token")
        if raw_token is not None and not isinstance(raw_token, str):
            await self._send_json(stream, conn, 400, {"error": "invalid_token"})
            return
        token = raw_token.strip() if isinstance(raw_token, str) and raw_token.strip() else ""
        if token:
            if any(ch.isspace() for ch in token) or len(token) > 256:
                await self._send_json(stream, conn, 400, {"error": "invalid_token"})
                return
        else:
            token = secrets.token_urlsafe(24)

        now_m = time.monotonic()
        self._prune_expired_activation_tokens(now_m)
        if token not in self._activation_tokens:
            while len(self._activation_tokens) >= _MAX_ACTIVATION_TOKENS:
                self._activation_tokens.pop(next(iter(self._activation_tokens)), None)
        self._activation_tokens[token] = (email, now_m + self._activation_token_ttl_sec)
        ts_ms = int(time.time() * 1000)
        self._record_portal_audit_actor(ts_ms, ts_ms, "activation_token_issue", email, actor)
        activate_url = f"/activate#token={quote(token, safe='')}"
        await self._send_json(
            stream,
            conn,
            200,
            {
                "ok": True,
                "email": email,
                "token": token,
                "activateUrl": activate_url,
                "expiresInSec": int(self._activation_token_ttl_sec),
            },
        )

    async def _send_redirect(
        self, stream: SocketStream, conn: h11.Connection, location: str
    ) -> None:
        hdrs: list[tuple[bytes, bytes]] = [
            (b"location", location.encode("ascii")),
            *_COMMON_SECURITY_HEADERS,
            (b"content-length", b"0"),
            (b"connection", b"close"),
        ]
        resp = h11.Response(status_code=302, headers=hdrs)
        await stream.send(conn.send(resp) + conn.send(h11.EndOfMessage()))

    async def _send_html(
        self, stream: SocketStream, conn: h11.Connection, status_code: int, html: str
    ) -> None:
        raw = html.encode("utf-8")
        hdrs: list[tuple[bytes, bytes]] = [
            (b"content-type", b"text/html; charset=utf-8"),
            *_COMMON_SECURITY_HEADERS,
            (b"content-security-policy", _HTML_CSP),
            (b"content-length", str(len(raw)).encode("ascii")),
            (b"connection", b"close"),
        ]
        resp = h11.Response(status_code=status_code, headers=hdrs)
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
            *_COMMON_SECURITY_HEADERS,
            (b"content-length", str(len(raw)).encode("ascii")),
            (b"connection", b"close"),
        ]
        if extra_headers:
            hdrs.extend(extra_headers)
        resp = h11.Response(status_code=status_code, headers=hdrs)
        await stream.send(
            conn.send(resp) + conn.send(h11.Data(data=raw)) + conn.send(h11.EndOfMessage())
        )
