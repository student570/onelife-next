"""Route handlers for loopback InternalAdminServer write/control endpoints."""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import cast

import msgspec
from onelife_schema import RoleLevel

from onelife_server.auth.account_store import AccountStore
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker


@dataclass
class AdminRouteContext:
    """Shared dependencies for loopback internal admin routes."""

    account_store: AccountStore
    persistence: PersistenceWorker
    portal_modules: list[dict[str, object]] = field(default_factory=list)
    kick_account_fn: Callable[[str, str | None], None] | None = None


def _record_audit(
    persistence: PersistenceWorker,
    action: str,
    detail: dict[str, object],
) -> bool:
    now_ms = int(time.time() * 1000)
    payload = msgspec.msgpack.encode({"action": action, "ts_ms": now_ms, **detail})
    return persistence.try_enqueue_event(
        AppendEvent(event_type="admin_audit", ts_ms=now_ms, payload=payload),
        respect_high_watermark=True,
    )


def _parse_json_obj(raw: bytes) -> dict[str, object] | None:
    if not raw:
        return {}
    try:
        data: object = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    raw_map = cast(dict[object, object], data)
    return {str(k): v for k, v in raw_map.items()}


def _account_dict(rec: object) -> dict[str, object]:
    from onelife_server.auth.account_store import AccountRecord

    assert isinstance(rec, AccountRecord)
    return {
        "email": rec.email,
        "role": str(rec.role),
        "status": rec.status,
        "createdAtMs": rec.created_at_ms,
        "note": rec.note,
        "soulId": rec.soul_id,
    }


def _handle_activate(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    email = str(data.get("email", "")).strip().lower()
    soul_id = str(data.get("soulId", "")).strip()
    raw_key = str(data.get("key", "")).strip()
    key = raw_key or secrets.token_hex(10).upper()
    if not email:
        return 400, {"error": "email_required"}
    if not soul_id:
        return 400, {"error": "soul_id_required"}
    try:
        rec = ctx.account_store.upsert_account(
            email,
            key,
            role=RoleLevel.PLAYER,
            status="active",
            soul_id=soul_id,
            note=str(data.get("note", "activated"))[:120],
        )
    except ValueError as exc:
        return 400, {"error": str(exc)}
    if not _record_audit(ctx.persistence, "activate", {"email": rec.email, "soul_id": rec.soul_id}):
        return 503, {"error": "persistence_backpressure"}
    return 200, {
        "ok": True,
        "email": rec.email,
        "soulId": rec.soul_id,
        "key": rec.key,
        "role": str(rec.role),
        "status": rec.status,
    }


def _handle_bind_soul(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    identifier = str(data.get("identifier", "")).strip()
    soul_id = str(data.get("soulId", "")).strip()
    if not identifier or not soul_id:
        return 400, {"error": "identifier_and_soul_id_required"}
    rec = ctx.account_store.get_by_identifier(identifier)
    if rec is None:
        return 404, {"error": "account_not_found"}
    if rec.soul_id is not None:
        return 409, {"error": "soul_already_bound"}
    try:
        updated = ctx.account_store.bind_soul_id(rec.email, soul_id)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    if not _record_audit(
        ctx.persistence, "bind_soul", {"email": updated.email, "soul_id": updated.soul_id}
    ):
        return 503, {"error": "persistence_backpressure"}
    return 200, {"ok": True, "email": updated.email, "soulId": updated.soul_id}


def _handle_account_upsert(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    email = str(data.get("email", "")).strip().lower()
    key = str(data.get("key", "")).strip()
    if not email or not key:
        return 400, {"error": "email_and_key_required"}
    role_raw = str(data.get("role", "player")).strip().lower()
    role = RoleLevel.ADMIN if role_raw == "admin" else RoleLevel.PLAYER
    status = str(data.get("status", "active")).strip().lower()
    if status not in ("active", "banned", "pending"):
        return 400, {"error": "invalid_status"}
    soul_raw = data.get("soulId")
    soul_id = str(soul_raw).strip() if isinstance(soul_raw, str) and soul_raw.strip() else None
    note = str(data.get("note", ""))[:120]
    try:
        rec = ctx.account_store.upsert_account(
            email, key, role=role, status=status, soul_id=soul_id, note=note
        )
    except ValueError as exc:
        return 400, {"error": str(exc)}
    if not _record_audit(
        ctx.persistence,
        "account_upsert",
        {"email": rec.email, "role": str(rec.role), "status": rec.status},
    ):
        return 503, {"error": "persistence_backpressure"}
    return 200, {"ok": True, "account": _account_dict(rec)}


def _handle_account_status(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    identifier = str(data.get("identifier", "")).strip()
    status = str(data.get("status", "")).strip().lower()
    if not identifier or status not in ("active", "banned", "pending"):
        return 400, {"error": "invalid_identifier_or_status"}
    rec = ctx.account_store.set_status(identifier, status)
    if rec is None:
        return 404, {"error": "account_not_found"}
    if rec.status == "banned" and ctx.kick_account_fn is not None:
        ctx.kick_account_fn(rec.email, rec.soul_id)
    if not _record_audit(
        ctx.persistence, "account_status", {"email": rec.email, "status": rec.status}
    ):
        return 503, {"error": "persistence_backpressure"}
    return 200, {"ok": True, "email": rec.email, "status": rec.status}


def _handle_account_delete(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    email = str(data.get("email", "")).strip().lower()
    if not email:
        return 400, {"error": "email_required"}
    rec_before = ctx.account_store.get_by_identifier(email)
    if not ctx.account_store.delete_account(email):
        return 404, {"error": "account_not_found"}
    if ctx.kick_account_fn is not None:
        ctx.kick_account_fn(email, rec_before.soul_id if rec_before is not None else None)
    if not _record_audit(ctx.persistence, "account_delete", {"email": email}):
        return 503, {"error": "persistence_backpressure"}
    return 200, {"ok": True, "email": email}


def _handle_portal_modules_post(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    raw_mods = data.get("modules")
    if not isinstance(raw_mods, list):
        return 400, {"error": "modules_list_required"}
    raw_list = cast(list[object], raw_mods)
    normalized: list[dict[str, object]] = []
    for raw_item in raw_list:
        if not isinstance(raw_item, dict):
            return 400, {"error": "invalid_module_entry"}
        item = {str(k): v for k, v in cast(dict[object, object], raw_item).items()}
        mod_id = str(item.get("id", "")).strip()
        title = str(item.get("title", "")).strip()
        if not mod_id or not title:
            return 400, {"error": "module_id_and_title_required"}
        normalized.append(
            {
                "id": mod_id[:64],
                "title": title[:120],
                "badge": str(item.get("badge", ""))[:32],
                "enabled": bool(item.get("enabled", True)),
                "type": "link" if item.get("type") == "link" else "markdown",
                "content": str(item.get("content", ""))[:4096],
                "url": str(item.get("url", ""))[:512],
            }
        )
    ctx.portal_modules[:] = normalized
    ctx.persistence.enqueue_world_meta("portal_modules", json.dumps(normalized, ensure_ascii=False))
    if not _record_audit(ctx.persistence, "portal_modules_update", {"count": len(normalized)}):
        return 503, {"error": "persistence_backpressure"}
    return 200, {"ok": True, "modules": list(ctx.portal_modules)}


def _handle_auth_verify(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    identifier = str(data.get("identifier", "")).strip()
    key = str(data.get("key", "")).strip()
    if not identifier or not key:
        return 400, {"ok": False, "error": "identifier_and_key_required"}
    ctx.account_store.reload_if_changed()
    rec = ctx.account_store.get_by_identifier(identifier)
    if rec is None:
        return 401, {"ok": False, "error": "auth_failed"}
    dec = ctx.account_store.authenticate(identifier, key)
    if not dec.ok:
        return 401, {"ok": False, "error": dec.error_code}
    return 200, {
        "ok": True,
        "email": dec.canonical_email,
        "role": str(dec.role),
        "soulId": dec.soul_id,
    }


def dispatch_internal_admin_route(
    method: str,
    target: str,
    body: bytes,
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]] | None:
    """Dispatch authenticated /internal/* management routes. Returns None if unmatched."""
    if method == "GET" and target == "/internal/accounts":
        return 200, {"accounts": [_account_dict(r) for r in ctx.account_store.list_accounts()]}
    if method == "GET" and target == "/internal/portal-modules":
        return 200, {"modules": list(ctx.portal_modules)}

    if method != "POST":
        return None
    data = _parse_json_obj(body)
    if data is None:
        return 400, {"error": "invalid_json"}

    if target == "/internal/accounts/get":
        ident = str(data.get("identifier", "")).strip()
        if not ident:
            return 400, {"error": "identifier_required"}
        rec = ctx.account_store.get_by_identifier(ident)
        if rec is None:
            return 404, {"error": "account_not_found"}
        return 200, {"ok": True, "account": _account_dict(rec)}
    if target == "/internal/auth/verify":
        return _handle_auth_verify(data, ctx)
    if target == "/internal/activate":
        return _handle_activate(data, ctx)
    if target == "/internal/bind-soul":
        return _handle_bind_soul(data, ctx)
    if target == "/internal/accounts/upsert":
        return _handle_account_upsert(data, ctx)
    if target == "/internal/accounts/status":
        return _handle_account_status(data, ctx)
    if target == "/internal/accounts/delete":
        return _handle_account_delete(data, ctx)
    if target == "/internal/portal-modules":
        return _handle_portal_modules_post(data, ctx)
    return None
