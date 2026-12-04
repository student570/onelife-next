"""Admin account mutation and portal-module write route handlers."""

from __future__ import annotations

import time
from typing import Protocol, cast

import h11
from anyio.abc import SocketStream

from onelife_portal.admin_client import InternalAdminClient
from onelife_portal.http_helpers import as_clean_str, parse_json_body, send_json

ADMIN_WRITE_FIELD_WHITELIST: dict[str, frozenset[str]] = {
    "/api/accounts/create": frozenset({"email", "key", "role", "status", "soulId", "note"}),
    "/api/accounts/update": frozenset({"email", "key", "role", "status", "soulId", "note"}),
    "/api/accounts/status": frozenset({"identifier", "email", "status"}),
    "/api/accounts/delete": frozenset({"email"}),
    "/api/portal-modules": frozenset({"modules"}),
}


class AdminWriteContext(Protocol):
    """Typed surface exposed by WebPortalServer to admin write route handlers."""

    @property
    def admin_client(self) -> InternalAdminClient: ...

    def clear_admin_verify_cache(self) -> None: ...

    def record_portal_audit_actor(
        self,
        ts_start_ms: int,
        ts_end_ms: int,
        action: str,
        target_email: str | None,
        actor: str,
    ) -> None: ...

    def revoke_subject_sessions(
        self, email: str, *, kinds: tuple[str, ...] = ("player", "admin")
    ) -> None: ...


async def handle_admin_write(
    ctx: AdminWriteContext,
    stream: SocketStream,
    conn: h11.Connection,
    path: str,
    raw_body: bytes,
    actor: str,
) -> None:
    data = parse_json_body(raw_body)
    if data is None:
        await send_json(stream, conn, 400, {"error": "invalid_json"})
        return
    allowed_keys = ADMIN_WRITE_FIELD_WHITELIST[path]
    sanitized: dict[str, object] = {k: v for k, v in data.items() if k in allowed_keys}
    sanitized["actor"] = actor

    if path == "/api/accounts/update":
        await handle_admin_account_update(ctx, stream, conn, sanitized, actor)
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
            fallback_email = as_clean_str(sanitized.get("email"))
            if fallback_email:
                sanitized["identifier"] = fallback_email
        sanitized.pop("email", None)
    upstream, audit_action = upstream_map[path]
    ts_start = int(time.time() * 1000)
    status, resp = await ctx.admin_client.request_json("POST", upstream, sanitized)
    ts_end = int(time.time() * 1000)

    if path in ("/api/accounts/create", "/api/accounts/status", "/api/accounts/delete"):
        ctx.clear_admin_verify_cache()

    target_email: str | None = None
    raw_acc = resp.get("account")
    if isinstance(raw_acc, dict):
        acc_map = {str(k): v for k, v in cast(dict[object, object], raw_acc).items()}
        target_email = as_clean_str(acc_map.get("email")) or None
    if target_email is None:
        target_email = (
            as_clean_str(resp.get("email"))
            or as_clean_str(sanitized.get("email"))
            or as_clean_str(sanitized.get("identifier"))
            or None
        )

    if status == 200:
        ctx.record_portal_audit_actor(ts_start, ts_end, audit_action, target_email, actor)

    if (status == 200 or status >= 500) and target_email is not None:
        if path == "/api/accounts/delete":
            ctx.revoke_subject_sessions(target_email, kinds=("player", "admin"))
        elif path == "/api/accounts/status":
            new_status = as_clean_str(resp.get("status") or sanitized.get("status")).lower()
            if new_status != "active":
                ctx.revoke_subject_sessions(target_email, kinds=("player", "admin"))
        elif path == "/api/accounts/create":
            ctx.revoke_subject_sessions(target_email, kinds=("player", "admin"))

    await send_json(stream, conn, status, resp)


async def handle_admin_account_update(
    ctx: AdminWriteContext,
    stream: SocketStream,
    conn: h11.Connection,
    sanitized: dict[str, object],
    actor: str,
) -> None:
    email = as_clean_str(sanitized.get("email")).lower()
    if not email:
        await send_json(stream, conn, 400, {"error": "email_required"})
        return

    if "role" in sanitized and not isinstance(sanitized["role"], str):
        await send_json(stream, conn, 400, {"error": "invalid_field_type"})
        return
    if "status" in sanitized and not isinstance(sanitized["status"], str):
        await send_json(stream, conn, 400, {"error": "invalid_field_type"})
        return
    if "note" in sanitized and not isinstance(sanitized["note"], str):
        await send_json(stream, conn, 400, {"error": "invalid_field_type"})
        return
    if (
        "key" in sanitized
        and sanitized["key"] is not None
        and not isinstance(sanitized["key"], str)
    ):
        await send_json(stream, conn, 400, {"error": "invalid_field_type"})
        return
    if (
        "soulId" in sanitized
        and sanitized["soulId"] is not None
        and not isinstance(sanitized["soulId"], str)
    ):
        await send_json(stream, conn, 400, {"error": "invalid_field_type"})
        return

    has_role = "role" in sanitized
    has_status = "status" in sanitized
    has_note = "note" in sanitized
    has_soul = "soulId" in sanitized
    new_role = as_clean_str(sanitized["role"]).lower() if has_role else ""
    new_status = as_clean_str(sanitized["status"]).lower() if has_status else ""
    new_note = str(sanitized["note"]) if has_note else ""
    new_soul: str | None = None
    if has_soul:
        raw_soul_in = sanitized["soulId"]
        new_soul = raw_soul_in.strip() or None if isinstance(raw_soul_in, str) else None
    raw_key = sanitized.get("key")
    key_str = raw_key.strip() if isinstance(raw_key, str) else ""
    key_provided = bool(key_str)

    ts_start = int(time.time() * 1000)
    audit_action = "account_upsert"
    status: int
    resp: dict[str, object]
    if not key_provided and has_status and not has_role and not has_soul and not has_note:
        audit_action = "account_status"
        status, resp = await ctx.admin_client.request_json(
            "POST",
            "/internal/accounts/status",
            {"identifier": email, "status": new_status, "actor": actor},
        )
    elif (
        not key_provided
        and has_soul
        and new_soul is not None
        and not has_role
        and not has_status
        and not has_note
    ):
        audit_action = "bind_soul"
        status, resp = await ctx.admin_client.request_json(
            "POST",
            "/internal/bind-soul",
            {"identifier": email, "soulId": new_soul, "actor": actor},
        )
        if status == 409 and resp.get("error") == "soul_already_bound":
            audit_action = "account_upsert"
            status, resp = await ctx.admin_client.request_json(
                "POST",
                "/internal/accounts/upsert",
                {"email": email, "partial": True, "soulId": new_soul, "actor": actor},
            )
    else:
        payload: dict[str, object] = {"email": email, "partial": True, "actor": actor}
        if key_provided:
            payload["key"] = key_str
        if has_role:
            payload["role"] = new_role
        if has_status:
            payload["status"] = new_status
        if has_soul:
            payload["soulId"] = new_soul
        if has_note:
            payload["note"] = new_note
        status, resp = await ctx.admin_client.request_json(
            "POST", "/internal/accounts/upsert", payload
        )
    ts_end = int(time.time() * 1000)

    target_email = email
    raw_acc = resp.get("account")
    res_status = new_status
    res_role = new_role
    if isinstance(raw_acc, dict):
        acc_map = {str(k): v for k, v in cast(dict[object, object], raw_acc).items()}
        target_email = as_clean_str(acc_map.get("email")).lower() or email
        res_status = as_clean_str(acc_map.get("status")).lower() or res_status
        res_role = as_clean_str(acc_map.get("role")).lower() or res_role

    ctx.clear_admin_verify_cache()
    if status == 200:
        ctx.record_portal_audit_actor(ts_start, ts_end, audit_action, target_email, actor)
    if status == 200 or status >= 500:
        if (
            key_provided
            or (has_status and new_status != "active")
            or (res_status and res_status != "active")
        ):
            ctx.revoke_subject_sessions(target_email, kinds=("player", "admin"))
        elif has_role and res_role != "admin":
            ctx.revoke_subject_sessions(target_email, kinds=("admin",))

    await send_json(stream, conn, status, resp)
