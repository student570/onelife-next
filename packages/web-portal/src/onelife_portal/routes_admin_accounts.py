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

    st_get, get_resp = await ctx.admin_client.request_json(
        "POST", "/internal/accounts/get", {"identifier": email}
    )
    if st_get >= 500:
        await send_json(stream, conn, 502, {"error": "upstream_unavailable"})
        return
    raw_existing = get_resp.get("account") if st_get == 200 else None
    if st_get == 404 or not isinstance(raw_existing, dict):
        await send_json(stream, conn, 404, {"error": "account_not_found"})
        return

    existing = {str(k): v for k, v in cast(dict[object, object], raw_existing).items()}
    target_email = as_clean_str(existing.get("email")).lower()
    if not target_email:
        await send_json(stream, conn, 502, {"error": "invalid_upstream_account"})
        return
    prev_role = as_clean_str(existing.get("role")).lower() or "player"
    prev_status = as_clean_str(existing.get("status")).lower() or "active"
    prev_soul_raw = existing.get("soulId")
    prev_soul: str | None = (
        prev_soul_raw.strip() if isinstance(prev_soul_raw, str) and prev_soul_raw.strip() else None
    )
    prev_note = existing.get("note") if isinstance(existing.get("note"), str) else ""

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

    merged_role = as_clean_str(sanitized["role"]).lower() if "role" in sanitized else prev_role
    merged_status = (
        as_clean_str(sanitized["status"]).lower() if "status" in sanitized else prev_status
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
            await send_json(stream, conn, 200, {"ok": True, "account": existing})
            return
        if status_changed and not role_changed and not soul_changed and not note_changed:
            audit_action = "account_status"
            status, resp = await ctx.admin_client.request_json(
                "POST",
                "/internal/accounts/status",
                {"identifier": target_email, "status": merged_status, "actor": actor},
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
            status, resp = await ctx.admin_client.request_json(
                "POST",
                "/internal/bind-soul",
                {"identifier": target_email, "soulId": merged_soul, "actor": actor},
            )
            if status == 200:
                bound_acc: dict[str, object] = {**existing, "soulId": merged_soul}
                resp = {"ok": True, "account": bound_acc}
        else:
            payload: dict[str, object] = {
                "email": target_email,
                "role": merged_role,
                "status": merged_status,
                "soulId": merged_soul,
                "note": merged_note,
                "actor": actor,
            }
            status, resp = await ctx.admin_client.request_json(
                "POST", "/internal/accounts/upsert", payload
            )
    else:
        payload = {
            "email": target_email,
            "key": key_str,
            "role": merged_role,
            "status": merged_status,
            "soulId": merged_soul,
            "note": merged_note,
            "actor": actor,
        }
        status, resp = await ctx.admin_client.request_json(
            "POST", "/internal/accounts/upsert", payload
        )
    ts_end = int(time.time() * 1000)

    ctx.clear_admin_verify_cache()
    if status == 200:
        ctx.record_portal_audit_actor(ts_start, ts_end, audit_action, target_email, actor)
    if status == 200 or status >= 500:
        if key_provided or merged_status != "active":
            ctx.revoke_subject_sessions(target_email, kinds=("player", "admin"))
        elif prev_role == "admin" and merged_role != "admin":
            ctx.revoke_subject_sessions(target_email, kinds=("admin",))

    await send_json(stream, conn, status, resp)
