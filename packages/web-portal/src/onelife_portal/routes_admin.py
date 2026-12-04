"""Admin console authentication, read APIs, and activation token issuance handlers."""

from __future__ import annotations

import re
import secrets
import time
from collections import deque
from typing import Protocol, cast
from urllib.parse import quote

import anyio
import h11
from anyio.abc import SocketStream

from onelife_portal.admin_client import InternalAdminClient
from onelife_portal.db_readonly import ReadOnlyPortalDB
from onelife_portal.http_helpers import (
    as_clean_str,
    parse_json_body,
    parse_query_int,
    send_json,
)
from onelife_portal.routes_admin_accounts import (
    ADMIN_WRITE_FIELD_WHITELIST,
    AdminWriteContext,
    handle_admin_write,
)
from onelife_portal.sessions import (
    clear_session_cookie,
    issue_session_cookie,
    verify_session_cookie,
)

MAX_ACTIVATION_TOKENS: int = 4096
ADMIN_VERIFY_CACHE_TTL_SEC: float = 5.0
MAX_ADMIN_VERIFY_CACHE: int = 1024
_CUSTOM_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")


class AdminRouteContext(AdminWriteContext, Protocol):
    """Typed surface exposed by WebPortalServer to admin route handlers."""

    @property
    def db(self) -> ReadOnlyPortalDB: ...

    @property
    def admin_client(self) -> InternalAdminClient: ...

    @property
    def admin_secret(self) -> str: ...

    @property
    def secure_cookies(self) -> bool: ...

    @property
    def revoked_jtis(self) -> dict[str, int]: ...

    @property
    def admin_min_versions(self) -> dict[str, int]: ...

    @property
    def activation_tokens(self) -> dict[str, tuple[str, float]]: ...

    @property
    def activation_token_ttl_sec(self) -> float: ...

    @property
    def admin_verify_cache(self) -> dict[str, tuple[float, bool]]: ...

    @property
    def portal_audit_actors(self) -> deque[tuple[int, int, str, str | None, str]]: ...

    @property
    def portal_audit_events(self) -> deque[dict[str, object]]: ...

    def check_rate_limit(self, client_ip: str, route: str) -> bool: ...

    def check_identifier_login_blocked(self, identifier: str) -> float: ...

    def record_identifier_login_failure(self, identifier: str) -> None: ...

    def reset_identifier_login_failure(self, *identifiers: str) -> None: ...

    def current_session_version(self, kind: str, email: str) -> int: ...

    def revoke_jti(self, jti: str, exp: int) -> None: ...


def prune_expired_activation_tokens(tokens: dict[str, tuple[str, float]], now_m: float) -> None:
    expired = [tok for tok, (_em, exp) in tokens.items() if exp <= now_m]
    for tok in expired:
        tokens.pop(tok, None)


def mask_token_preview(token: str) -> str:
    if len(token) > 12:
        return f"{token[:6]}...{token[-4:]}"
    if len(token) > 4:
        return f"{token[:3]}..."
    return "***"


def list_activation_tokens_summary(
    tokens: dict[str, tuple[str, float]], ttl_sec: float
) -> dict[str, object]:
    now_m = time.monotonic()
    prune_expired_activation_tokens(tokens, now_m)
    items: list[dict[str, object]] = []
    for tok, (email, exp) in tokens.items():
        items.append(
            {
                "email": email,
                "tokenPreview": mask_token_preview(tok),
                "expiresInSec": max(0, int(exp - now_m)),
            }
        )
    return {"items": items, "total": len(items), "ttlSec": int(ttl_sec)}


def _audit_item_ts_ms(item: dict[str, object]) -> int:
    raw = item.get("tsMs")
    if not isinstance(raw, int) or isinstance(raw, bool):
        raw = item.get("ts_ms")
    return raw if isinstance(raw, int) and not isinstance(raw, bool) else 0


def enrich_audit_actor_item(
    item: dict[str, object],
    portal_audit_actors: deque[tuple[int, int, str, str | None, str]],
) -> dict[str, object]:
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
    for ts_start, ts_end, rec_action, rec_email, rec_actor in reversed(portal_audit_actors):
        if rec_action != action:
            continue
        if rec_email is not None and email_low is not None and rec_email != email_low:
            continue
        if ts_ms == 0 or (ts_start - 2000 <= ts_ms <= ts_end + 5000):
            return {**item, "actor": rec_actor}
    return item


def cache_admin_verify_entry(
    cache: dict[str, tuple[float, bool]], email: str, now_m: float, is_valid: bool
) -> None:
    if email not in cache and len(cache) >= MAX_ADMIN_VERIFY_CACHE:
        expired = [
            k for k, (ts, _ok) in cache.items() if (now_m - ts) >= ADMIN_VERIFY_CACHE_TTL_SEC
        ]
        for k in expired:
            cache.pop(k, None)
        while len(cache) >= MAX_ADMIN_VERIFY_CACHE:
            cache.pop(next(iter(cache)), None)
    cache[email] = (now_m, is_valid)


async def verify_active_admin_account(ctx: AdminRouteContext, email: str) -> tuple[int, bool]:
    now_m = time.monotonic()
    cached = ctx.admin_verify_cache.get(email)
    if cached is not None and (now_m - cached[0]) < ADMIN_VERIFY_CACHE_TTL_SEC:
        return (200 if cached[1] else 401, cached[1])
    st, resp = await ctx.admin_client.request_json(
        "POST", "/internal/accounts/get", {"identifier": email}
    )
    if st >= 500:
        return (502, False)
    if st == 404 or st != 200:
        cache_admin_verify_entry(ctx.admin_verify_cache, email, now_m, False)
        return (401, False)
    raw_acc = resp.get("account")
    if not isinstance(raw_acc, dict):
        cache_admin_verify_entry(ctx.admin_verify_cache, email, now_m, False)
        return (401, False)
    acc = {str(k): v for k, v in cast(dict[object, object], raw_acc).items()}
    is_valid = acc.get("role") == "admin" and acc.get("status") == "active"
    cache_admin_verify_entry(ctx.admin_verify_cache, email, now_m, is_valid)
    return (200 if is_valid else 401, is_valid)


async def handle_admin_api(
    ctx: AdminRouteContext,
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
        if not ctx.check_rate_limit(client_ip, "/api/admin/login"):
            await send_json(stream, conn, 429, {"error": "rate_limited"})
            return
        data = parse_json_body(raw_body)
        if data is None:
            await send_json(stream, conn, 400, {"error": "invalid_json"})
            return
        raw_id = data.get("identifier")
        identifier = (
            as_clean_str(raw_id)
            if isinstance(raw_id, str) and raw_id.strip()
            else as_clean_str(data.get("email"))
        )
        if identifier and ctx.check_identifier_login_blocked(identifier) > 0.0:
            await send_json(stream, conn, 429, {"error": "rate_limited"})
            return
        raw_key = data.get("key")
        key_str = raw_key if isinstance(raw_key, str) else ""
        status, resp = await ctx.admin_client.request_json(
            "POST",
            "/internal/auth/verify",
            {"identifier": identifier, "key": key_str},
        )
        if status == 502:
            await send_json(stream, conn, 502, {"error": "admin_upstream_unreachable"})
            return
        if status != 200 or resp.get("ok") is not True or resp.get("role") != "admin":
            if status in (200, 400, 401, 403):
                ctx.record_identifier_login_failure(identifier)
            await send_json(stream, conn, 403, {"error": "admin_auth_failed"})
            return
        email = as_clean_str(resp.get("email"))
        if not email:
            await send_json(stream, conn, 502, {"error": "invalid_upstream_account"})
            return
        ctx.reset_identifier_login_failure(identifier, email)
        cache_admin_verify_entry(ctx.admin_verify_cache, email, time.monotonic(), True)
        _, set_cookie = issue_session_cookie(
            kind="admin",
            subject=email,
            secret=ctx.admin_secret,
            secure=ctx.secure_cookies,
            version=ctx.current_session_version("admin", email),
        )
        await send_json(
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
            secret=ctx.admin_secret,
            revoked_jtis=ctx.revoked_jtis,
            subject_min_versions=ctx.admin_min_versions,
        )
        if cur_sess is not None and cur_sess.jti:
            ctx.revoke_jti(cur_sess.jti, cur_sess.exp)
        await send_json(
            stream,
            conn,
            200,
            {"ok": True},
            extra_headers=[
                (
                    b"set-cookie",
                    clear_session_cookie("admin", secure=ctx.secure_cookies).encode("ascii"),
                )
            ],
        )
        return

    sess = verify_session_cookie(
        cookie_hdr,
        expected_kind="admin",
        secret=ctx.admin_secret,
        revoked_jtis=ctx.revoked_jtis,
        subject_min_versions=ctx.admin_min_versions,
    )
    if sess is None:
        await send_json(stream, conn, 401, {"error": "admin_auth_required"})
        return

    verify_status, is_active_admin = await verify_active_admin_account(ctx, sess.subject)
    if verify_status >= 500:
        await send_json(stream, conn, 502, {"error": "upstream_unavailable"})
        return
    if not is_active_admin:
        if sess.jti:
            ctx.revoke_jti(sess.jti, sess.exp)
        await send_json(
            stream,
            conn,
            401,
            {"error": "admin_account_revoked"},
            extra_headers=[
                (
                    b"set-cookie",
                    clear_session_cookie("admin", secure=ctx.secure_cookies).encode("ascii"),
                )
            ],
        )
        return

    if method == "GET" and path == "/api/overview":
        ov = await anyio.to_thread.run_sync(ctx.db.get_overview)
        await send_json(stream, conn, 200, ov)
        return
    if method == "GET" and path == "/api/audit":
        limit = parse_query_int(qs, "limit", 50, min_val=1, max_val=200)
        items = await anyio.to_thread.run_sync(lambda: ctx.db.get_audit_log(limit=limit))
        merged: list[dict[str, object]] = [
            enrich_audit_actor_item(item, ctx.portal_audit_actors) for item in items
        ]
        merged.extend(dict(ev) for ev in reversed(ctx.portal_audit_events))
        merged.sort(key=_audit_item_ts_ms, reverse=True)
        await send_json(stream, conn, 200, {"items": merged[:limit]})
        return
    if method == "GET" and path == "/api/backup-status":
        bk = await anyio.to_thread.run_sync(ctx.db.get_backup_status)
        await send_json(stream, conn, 200, bk)
        return
    if method == "GET" and path == "/api/accounts":
        status, resp = await ctx.admin_client.request_json("GET", "/internal/accounts")
        await send_json(stream, conn, status, resp)
        return
    if method == "GET" and path == "/api/portal-modules":
        status, resp = await ctx.admin_client.request_json("GET", "/internal/portal-modules")
        await send_json(stream, conn, status, resp)
        return
    if method == "GET" and path == "/api/activation-tokens":
        summary = list_activation_tokens_summary(
            ctx.activation_tokens, ctx.activation_token_ttl_sec
        )
        await send_json(stream, conn, 200, summary)
        return
    if method == "POST" and path == "/api/activation-tokens":
        await handle_admin_issue_activation_token(ctx, stream, conn, raw_body, sess.subject)
        return

    if method == "POST" and path in ADMIN_WRITE_FIELD_WHITELIST:
        await handle_admin_write(ctx, stream, conn, path, raw_body, sess.subject)
        return

    await send_json(stream, conn, 404, {"error": "not_found"})


async def handle_admin_issue_activation_token(
    ctx: AdminRouteContext,
    stream: SocketStream,
    conn: h11.Connection,
    raw_body: bytes,
    actor: str,
) -> None:
    data = parse_json_body(raw_body)
    if data is None:
        await send_json(stream, conn, 400, {"error": "invalid_json"})
        return
    raw_email = data.get("email")
    if not isinstance(raw_email, str) or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_email):
        await send_json(stream, conn, 400, {"error": "invalid_email"})
        return
    email = raw_email.strip().lower()
    if (
        not email
        or email.startswith("#")
        or email == "email"
        or any(ch.isspace() for ch in email)
        or len(email) > 254
    ):
        await send_json(stream, conn, 400, {"error": "invalid_email"})
        return
    raw_token = data.get("token")
    if raw_token is not None and (
        not isinstance(raw_token, str) or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_token)
    ):
        await send_json(stream, conn, 400, {"error": "invalid_token"})
        return
    token = raw_token.strip() if isinstance(raw_token, str) and raw_token.strip() else ""
    if token:
        if not _CUSTOM_TOKEN_RE.fullmatch(token):
            await send_json(stream, conn, 400, {"error": "invalid_token"})
            return
    else:
        token = secrets.token_urlsafe(24)

    now_m = time.monotonic()
    prune_expired_activation_tokens(ctx.activation_tokens, now_m)
    existing = ctx.activation_tokens.get(token)
    if existing is not None and existing[0].strip().lower() != email:
        await send_json(stream, conn, 409, {"error": "token_already_exists"})
        return
    if token not in ctx.activation_tokens:
        while len(ctx.activation_tokens) >= MAX_ACTIVATION_TOKENS:
            ctx.activation_tokens.pop(next(iter(ctx.activation_tokens)), None)
    ctx.activation_tokens[token] = (email, now_m + ctx.activation_token_ttl_sec)
    ts_ms = int(time.time() * 1000)
    ctx.record_portal_audit_actor(ts_ms, ts_ms, "activation_token_issue", email, actor)
    activate_url = f"/activate#token={quote(token, safe='')}"
    await send_json(
        stream,
        conn,
        200,
        {
            "ok": True,
            "email": email,
            "token": token,
            "activateUrl": activate_url,
            "expiresInSec": int(ctx.activation_token_ttl_sec),
        },
    )
