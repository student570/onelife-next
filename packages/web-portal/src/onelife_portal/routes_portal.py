"""Player-facing portal and activation HTTP route handlers."""

from __future__ import annotations

import re
import time
from typing import Protocol, cast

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
from onelife_portal.sessions import (
    clear_session_cookie,
    issue_session_cookie,
    verify_session_cookie,
)

ACTIVATE_RESP_WHITELIST: frozenset[str] = frozenset(
    {"ok", "email", "soulId", "role", "status", "error"}
)

SOUL_ID_ERROR_MSG: str = "灵魂名称必须为 2～4 个简体汉字"
_SOUL_ID_RE = re.compile(r"^[\u4e00-\u9fff]{2,4}$")


def is_valid_soul_id(value: str) -> bool:
    """Return True iff value is 2..4 simplified Chinese characters (CJK Unified + GB2312)."""
    if not _SOUL_ID_RE.match(value):
        return False
    try:
        value.encode("gb2312")
    except UnicodeEncodeError:
        return False
    return True


class PortalRouteContext(Protocol):
    """Typed surface exposed by WebPortalServer to player portal route handlers."""

    @property
    def db(self) -> ReadOnlyPortalDB: ...

    @property
    def admin_client(self) -> InternalAdminClient: ...

    @property
    def player_secret(self) -> str: ...

    @property
    def secure_cookies(self) -> bool: ...

    @property
    def revoked_jtis(self) -> dict[str, int]: ...

    @property
    def player_min_versions(self) -> dict[str, int]: ...

    @property
    def activation_tokens(self) -> dict[str, tuple[str, float]]: ...

    def check_rate_limit(self, client_ip: str, route: str) -> bool: ...

    def check_identifier_login_blocked(self, identifier: str) -> float: ...

    def record_identifier_login_failure(self, identifier: str) -> None: ...

    def reset_identifier_login_failure(self, *identifiers: str) -> None: ...

    def current_session_version(self, kind: str, email: str) -> int: ...

    def revoke_jti(self, jti: str, exp: int) -> None: ...


async def handle_activate(
    ctx: PortalRouteContext,
    stream: SocketStream,
    conn: h11.Connection,
    raw_body: bytes,
) -> None:
    data = parse_json_body(raw_body)
    if data is None:
        await send_json(stream, conn, 400, {"error": "invalid_json"})
        return
    token = as_clean_str(data.get("token"))
    soul_id = as_clean_str(data.get("soulId"))
    key = as_clean_str(data.get("key"))
    if not soul_id or not key:
        await send_json(stream, conn, 400, {"error": "missing_soul_id_or_key"})
        return
    if not is_valid_soul_id(soul_id):
        await send_json(stream, conn, 400, {"error": SOUL_ID_ERROR_MSG})
        return
    token_entry = ctx.activation_tokens.pop(token, None) if token else None
    if token_entry is None:
        await send_json(stream, conn, 400, {"error": "invalid_or_expired_token"})
        return
    email, expires_at = token_entry
    if time.monotonic() > expires_at:
        await send_json(stream, conn, 400, {"error": "invalid_or_expired_token"})
        return
    try:
        status, resp = await ctx.admin_client.request_json(
            "POST",
            "/internal/activate",
            {"email": email, "soulId": soul_id, "key": key},
        )
    except BaseException:
        if time.monotonic() <= expires_at:
            ctx.activation_tokens.setdefault(token, (email, expires_at))
        raise
    # Keep token consumed only when activation succeeded (200) or account already exists (409).
    # Restore on 400 validation errors and 5xx transient/database failures if not expired.
    if status not in (200, 409) and time.monotonic() <= expires_at:
        ctx.activation_tokens.setdefault(token, (email, expires_at))
    safe_resp = {k: v for k, v in resp.items() if k in ACTIVATE_RESP_WHITELIST}
    await send_json(stream, conn, status, safe_resp)


async def handle_portal_api(
    ctx: PortalRouteContext,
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
        if not ctx.check_rate_limit(client_ip, "/api/portal/login"):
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
        if status != 200 or resp.get("ok") is not True:
            if status in (400, 401, 403):
                ctx.record_identifier_login_failure(identifier)
            await send_json(stream, conn, 401, {"error": "invalid_credentials"})
            return
        email = as_clean_str(resp.get("email"))
        if not email:
            await send_json(stream, conn, 502, {"error": "invalid_upstream_account"})
            return
        ctx.reset_identifier_login_failure(identifier, email)
        _, set_cookie = issue_session_cookie(
            kind="player",
            subject=email,
            secret=ctx.player_secret,
            secure=ctx.secure_cookies,
            version=ctx.current_session_version("player", email),
        )
        await send_json(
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
            secret=ctx.player_secret,
            revoked_jtis=ctx.revoked_jtis,
            subject_min_versions=ctx.player_min_versions,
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
                    clear_session_cookie("player", secure=ctx.secure_cookies).encode("ascii"),
                )
            ],
        )
        return

    if method == "GET" and path == "/api/portal/leaderboards":
        limit = parse_query_int(qs, "limit", 20, min_val=1, max_val=100)
        lb = await anyio.to_thread.run_sync(lambda: ctx.db.get_leaderboards(limit=limit))
        await send_json(stream, conn, 200, lb)
        return

    if method == "GET" and path == "/api/portal/modules":
        status, resp = await ctx.admin_client.request_json("GET", "/internal/portal-modules")
        if status == 200 and isinstance(resp.get("modules"), list):
            raw_mods = cast(list[object], resp["modules"])
            filtered_mods: list[object] = [
                m
                for m in raw_mods
                if isinstance(m, dict)
                and cast(dict[object, object], m).get("enabled", True) is not False
            ]
            resp = {**resp, "modules": filtered_mods}
        await send_json(stream, conn, status, resp)
        return

    sess = verify_session_cookie(
        cookie_hdr,
        expected_kind="player",
        secret=ctx.player_secret,
        revoked_jtis=ctx.revoked_jtis,
        subject_min_versions=ctx.player_min_versions,
    )
    if sess is None:
        await send_json(stream, conn, 401, {"error": "player_auth_required"})
        return

    st_me, acc_resp = await ctx.admin_client.request_json(
        "POST", "/internal/accounts/get", {"identifier": sess.subject}
    )
    if st_me >= 500:
        await send_json(stream, conn, 502, {"error": "upstream_unavailable"})
        return
    raw_acc = acc_resp.get("account") if st_me == 200 else None
    mine: dict[str, object] | None = (
        {str(k): v for k, v in cast(dict[object, object], raw_acc).items()}
        if isinstance(raw_acc, dict)
        else None
    )
    if st_me == 404 or mine is None or mine.get("status") != "active":
        if sess.jti:
            ctx.revoke_jti(sess.jti, sess.exp)
        await send_json(
            stream,
            conn,
            401,
            {"error": "account_inactive_or_missing"},
            extra_headers=[
                (
                    b"set-cookie",
                    clear_session_cookie("player", secure=ctx.secure_cookies).encode("ascii"),
                )
            ],
        )
        return

    if method == "GET" and path == "/api/portal/me":
        soul_id = mine.get("soulId")
        await send_json(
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
                        ctx.db.get_player_stats,
                        str(soul_id) if isinstance(soul_id, str) else None,
                    ),
                },
            },
        )
        return

    if method == "POST" and path == "/api/portal/bind-soul":
        if not ctx.check_rate_limit(client_ip, "/api/portal/bind-soul"):
            await send_json(stream, conn, 429, {"error": "rate_limited"})
            return
        data = parse_json_body(raw_body)
        if data is None:
            await send_json(stream, conn, 400, {"error": "invalid_json"})
            return
        soul_id_str = as_clean_str(data.get("soulId"))
        if not is_valid_soul_id(soul_id_str):
            await send_json(stream, conn, 400, {"error": SOUL_ID_ERROR_MSG})
            return
        status, resp = await ctx.admin_client.request_json(
            "POST",
            "/internal/bind-soul",
            {"identifier": sess.subject, "soulId": soul_id_str, "actor": sess.subject},
        )
        if status != 200:
            err_code = "bind_soul_unavailable" if status >= 500 else "bind_soul_failed"
            await send_json(stream, conn, status, {"error": err_code})
            return
        raw_bound = resp.get("account")
        bound_acc: dict[str, object] = (
            {str(k): v for k, v in cast(dict[object, object], raw_bound).items()}
            if isinstance(raw_bound, dict)
            else {}
        )
        safe_resp: dict[str, object] = {
            "ok": bool(resp.get("ok", True)),
            "email": resp.get("email", bound_acc.get("email", sess.subject)),
            "soulId": resp.get("soulId", bound_acc.get("soulId", soul_id_str)),
            "account": {
                "email": bound_acc.get("email", sess.subject),
                "soulId": bound_acc.get("soulId", resp.get("soulId", soul_id_str)),
                "role": bound_acc.get("role", mine.get("role", "player")),
                "status": bound_acc.get("status", "active"),
            },
        }
        await send_json(stream, conn, 200, safe_resp)
        return

    if method == "GET" and path == "/api/portal/history":
        await _handle_portal_history(ctx, stream, conn, qs, mine)
        return

    await send_json(stream, conn, 404, {"error": "not_found"})


async def _handle_portal_history(
    ctx: PortalRouteContext,
    stream: SocketStream,
    conn: h11.Connection,
    qs: dict[str, list[str]],
    mine: dict[str, object],
) -> None:
    page = parse_query_int(qs, "page", 1, min_val=1, max_val=100000)
    ps = parse_query_int(qs, "pageSize", 20, min_val=1, max_val=100)
    min_age = parse_query_int(qs, "minAge", 0, min_val=0, max_val=1000)
    eve_only = qs.get("eveOnly", ["0"])[0] == "1"
    req_soul = qs.get("soulId", [""])[0].strip()[:128]
    q = qs.get("q", [""])[0][:128]
    is_admin = mine.get("role") == "admin"
    my_soul = as_clean_str(mine.get("soulId"))

    effective_soul: str | None
    rel_soul: str | None = None
    if is_admin:
        effective_soul = req_soul or None
    elif req_soul:
        if my_soul and req_soul.lower() == my_soul.lower():
            effective_soul = my_soul
            rel_soul = my_soul
        elif my_soul and await anyio.to_thread.run_sync(ctx.db.are_souls_bonded, my_soul, req_soul):
            effective_soul = req_soul
            rel_soul = my_soul
        else:
            await send_json(stream, conn, 403, {"error": "forbidden_soul_query"})
            return
    else:
        if not my_soul:
            await send_json(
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
        lambda: ctx.db.query_history(
            soul_id=effective_soul,
            relations_soul_id=rel_soul,
            q=q,
            min_age=min_age,
            eve_only=eve_only,
            page=page,
            page_size=ps,
        )
    )
    await send_json(stream, conn, 200, hist)
