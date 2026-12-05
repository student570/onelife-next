"""HTTP request parsing, response encoding, origin validation, and rate-limit helpers."""

from __future__ import annotations

import ipaddress
import json
import math
import time
from collections import deque
from typing import cast
from urllib.parse import unquote, urlsplit

import anyio
import h11
from anyio.abc import SocketStream

MAX_INCOMPLETE_EVENT_SIZE: int = 16384
MAX_BODY_BYTES: int = 65536
READ_TIMEOUT_SEC: float = 5.0
HANDLE_TIMEOUT_SEC: float = 15.0
ERROR_WRITE_TIMEOUT_SEC: float = 2.0
LOGIN_ID_FAIL_THRESHOLD: int = 5
LOGIN_ID_MAX_BACKOFF_SEC: float = 60.0
MAX_LOGIN_ID_BUCKETS: int = 4096
MAX_RATE_BUCKETS: int = 4096

HTML_CSP: bytes = (
    b"default-src 'self'; script-src 'self' 'unsafe-inline'; "
    b"style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    b"base-uri 'none'; frame-ancestors 'none'"
)

COMMON_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cache-control", b"no-store"),
)

BUSY_BODY: bytes = json.dumps({"error": "server_busy"}, ensure_ascii=False).encode("utf-8")
BUSY_RAW_RESPONSE: bytes = (
    b"HTTP/1.1 503 Service Unavailable\r\n"
    b"content-type: application/json; charset=utf-8\r\n"
    b"x-content-type-options: nosniff\r\n"
    b"x-frame-options: DENY\r\n"
    b"referrer-policy: no-referrer\r\n"
    b"cache-control: no-store\r\n"
    b"retry-after: 1\r\n"
    + f"content-length: {len(BUSY_BODY)}\r\n".encode("ascii")
    + b"connection: close\r\n\r\n"
    + BUSY_BODY
)


def parse_query_int(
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
    digits = raw.lstrip("0")
    if not digits:
        val = 0
    elif len(digits) > 18:
        val = max_val
    else:
        val = int(digits)
    return max(min_val, min(val, max_val))


def normalize_and_validate_path(raw_path: str) -> str | None:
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


def as_clean_str(val: object) -> str:
    return val.strip() if isinstance(val, str) else ""


def is_same_origin(headers: dict[str, str]) -> bool:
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


def is_json_content_type(headers: dict[str, str]) -> bool:
    ct = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    return ct == "application/json"


def parse_json_body(raw: bytes) -> dict[str, object] | None:
    if not raw:
        return {}
    try:
        obj: object = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(obj, dict):
        return None
    return {str(k): v for k, v in cast(dict[object, object], obj).items()}


def resolve_client_ip(
    peer_ip: str,
    headers: dict[str, str],
    *,
    trust_proxy_headers: bool,
    trust_cloudflare: bool = False,
) -> str:
    if not trust_proxy_headers or peer_ip not in ("127.0.0.1", "::1"):
        return peer_ip
    if trust_cloudflare:
        raw_cf = headers.get("cf-connecting-ip", "").strip()
        if raw_cf:
            try:
                return str(ipaddress.ip_address(raw_cf))
            except ValueError:
                pass
    raw_real = headers.get("x-real-ip", "").strip()
    if raw_real:
        try:
            return str(ipaddress.ip_address(raw_real))
        except ValueError:
            pass
    raw_xff = headers.get("x-forwarded-for", "").strip()
    if raw_xff:
        parts = [p.strip() for p in raw_xff.split(",") if p.strip()]
        if parts:
            try:
                return str(ipaddress.ip_address(parts[-1]))
            except ValueError:
                pass
    return peer_ip


class RateLimitTracker:
    """In-memory per-IP route rate limiter and per-identifier login backoff tracker."""

    def __init__(self, *, max_requests: int, window_sec: float) -> None:
        self._max_requests = max(1, int(max_requests))
        self._window_sec = max(1.0, float(window_sec))
        self._rate_buckets: dict[tuple[str, str], deque[float]] = {}
        # norm_identifier -> (fail_count, first_fail_ts, blocked_until_ts)
        self._id_login_failures: dict[str, tuple[int, float, float]] = {}

    def check_identifier_login_blocked(self, identifier: str) -> float:
        key = identifier.strip().lower()
        if not key:
            return 0.0
        now_m = time.monotonic()
        entry = self._id_login_failures.get(key)
        if entry is None:
            return 0.0
        _cnt, first_ts, blocked_until = entry
        if now_m < blocked_until:
            return blocked_until - now_m
        if now_m - first_ts > self._window_sec:
            self._id_login_failures.pop(key, None)
        return 0.0

    def record_identifier_login_failure(self, identifier: str) -> None:
        key = identifier.strip().lower()
        if not key:
            return
        now_m = time.monotonic()
        if (
            key not in self._id_login_failures
            and len(self._id_login_failures) >= MAX_LOGIN_ID_BUCKETS
        ):
            expired = [
                k
                for k, (_c, first_ts, blocked_until) in self._id_login_failures.items()
                if now_m - first_ts > self._window_sec and now_m >= blocked_until
            ]
            for k in expired:
                self._id_login_failures.pop(k, None)
            while len(self._id_login_failures) >= MAX_LOGIN_ID_BUCKETS:
                soonest = min(self._id_login_failures, key=lambda k: self._id_login_failures[k][2])
                self._id_login_failures.pop(soonest, None)
        entry = self._id_login_failures.get(key)
        if entry is None or (now_m - entry[1] > self._window_sec and now_m >= entry[2]):
            cnt = 1
            first_ts = now_m
        else:
            cnt = entry[0] + 1
            first_ts = entry[1]
        backoff = 0.0
        if cnt >= LOGIN_ID_FAIL_THRESHOLD:
            exp = min(cnt - LOGIN_ID_FAIL_THRESHOLD, 30)
            backoff = min(LOGIN_ID_MAX_BACKOFF_SEC, float(1 << exp))
        self._id_login_failures[key] = (cnt, first_ts, now_m + backoff)

    def reset_identifier_login_failure(self, *identifiers: str) -> None:
        for ident in identifiers:
            key = ident.strip().lower()
            if key:
                self._id_login_failures.pop(key, None)

    def check_rate_limit(self, client_ip: str, route: str) -> bool:
        now_m = time.monotonic()
        cutoff = now_m - self._window_sec
        key = (client_ip, route)
        if key not in self._rate_buckets and len(self._rate_buckets) >= MAX_RATE_BUCKETS:
            stale_keys = [k for k, q in self._rate_buckets.items() if not q or q[-1] <= cutoff]
            for k in stale_keys:
                self._rate_buckets.pop(k, None)
            while len(self._rate_buckets) >= MAX_RATE_BUCKETS:
                self._rate_buckets.pop(next(iter(self._rate_buckets)), None)
        bucket = self._rate_buckets.setdefault(key, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self._max_requests:
            return False
        bucket.append(now_m)
        return True


async def read_http_request(
    stream: SocketStream, conn: h11.Connection
) -> tuple[h11.Request, bytes] | None:
    request: h11.Request | None = None
    body = bytearray()
    with anyio.move_on_after(READ_TIMEOUT_SEC) as scope:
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
                for raw_k, raw_v in ev.headers:
                    if raw_k.decode("latin-1").lower() == "content-length":
                        try:
                            cl = int(raw_v.decode("ascii").strip())
                        except ValueError:
                            await send_json(stream, conn, 400, {"error": "bad_request"})
                            return None
                        if cl < 0:
                            await send_json(stream, conn, 400, {"error": "bad_request"})
                            return None
                        if cl > MAX_BODY_BYTES:
                            await send_json(stream, conn, 413, {"error": "payload_too_large"})
                            return None
            elif isinstance(ev, h11.Data):
                if len(body) + len(ev.data) > MAX_BODY_BYTES:
                    await send_json(stream, conn, 413, {"error": "payload_too_large"})
                    return None
                body.extend(ev.data)
            elif isinstance(ev, h11.EndOfMessage):
                break
            elif isinstance(ev, h11.ConnectionClosed):
                return None
    if scope.cancelled_caught or request is None:
        return None
    return request, bytes(body)


async def send_redirect(stream: SocketStream, conn: h11.Connection, location: str) -> None:
    hdrs: list[tuple[bytes, bytes]] = [
        (b"location", location.encode("ascii")),
        *COMMON_SECURITY_HEADERS,
        (b"content-length", b"0"),
        (b"connection", b"close"),
    ]
    resp = h11.Response(status_code=302, headers=hdrs)
    await stream.send(conn.send(resp) + conn.send(h11.EndOfMessage()))


async def send_html(
    stream: SocketStream,
    conn: h11.Connection,
    status_code: int,
    html: str,
    *,
    head_only: bool = False,
) -> None:
    raw = html.encode("utf-8")
    hdrs: list[tuple[bytes, bytes]] = [
        (b"content-type", b"text/html; charset=utf-8"),
        *COMMON_SECURITY_HEADERS,
        (b"content-security-policy", HTML_CSP),
        (b"content-length", str(len(raw)).encode("ascii")),
        (b"connection", b"close"),
    ]
    resp = h11.Response(status_code=status_code, headers=hdrs)
    if head_only:
        await stream.send(conn.send(resp) + conn.send(h11.EndOfMessage()))
        return
    await stream.send(
        conn.send(resp) + conn.send(h11.Data(data=raw)) + conn.send(h11.EndOfMessage())
    )


def sanitize_json_value(
    value: object,
    *,
    max_depth: int = 64,
    _depth: int = 0,
    _seen: set[int] | None = None,
) -> object:
    """Recursively coerce non-JSON-serializable values into strict RFC 8259 JSON types."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, memoryview):
        return value.tobytes().hex()
    if isinstance(value, dict):
        raw_map = cast(dict[object, object], value)
        obj_id = id(raw_map)
        seen: set[int] = _seen if _seen is not None else set()
        if obj_id in seen:
            return "[circular_ref]"
        if _depth >= max_depth:
            return "[max_depth_exceeded]"
        seen.add(obj_id)
        try:
            return {
                (k if isinstance(k, str) else str(k)): sanitize_json_value(
                    v, max_depth=max_depth, _depth=_depth + 1, _seen=seen
                )
                for k, v in raw_map.items()
            }
        finally:
            seen.discard(obj_id)
    if isinstance(value, (list, tuple)):
        raw_seq = cast(list[object] | tuple[object, ...], value)
        obj_id = id(raw_seq)
        seen = _seen if _seen is not None else set()
        if obj_id in seen:
            return "[circular_ref]"
        if _depth >= max_depth:
            return "[max_depth_exceeded]"
        seen.add(obj_id)
        try:
            return [
                sanitize_json_value(item, max_depth=max_depth, _depth=_depth + 1, _seen=seen)
                for item in raw_seq
            ]
        finally:
            seen.discard(obj_id)
    return str(value)


async def send_json(
    stream: SocketStream,
    conn: h11.Connection,
    status_code: int,
    payload: dict[str, object],
    *,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
    head_only: bool = False,
) -> None:
    safe_payload = sanitize_json_value(payload)
    raw = json.dumps(safe_payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    hdrs: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json; charset=utf-8"),
        *COMMON_SECURITY_HEADERS,
        (b"content-length", str(len(raw)).encode("ascii")),
        (b"connection", b"close"),
    ]
    if extra_headers:
        hdrs.extend(extra_headers)
    resp = h11.Response(status_code=status_code, headers=hdrs)
    if head_only:
        await stream.send(conn.send(resp) + conn.send(h11.EndOfMessage()))
        return
    await stream.send(
        conn.send(resp) + conn.send(h11.Data(data=raw)) + conn.send(h11.EndOfMessage())
    )
