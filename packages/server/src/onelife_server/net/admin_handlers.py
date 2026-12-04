"""Route handlers for loopback InternalAdminServer write/control endpoints."""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import cast

import msgspec
from onelife_schema import RoleLevel

from onelife_server.auth.account_store import (
    AccountExistsError,
    AccountRecord,
    AccountStore,
    SoulAlreadyBoundError,
)
from onelife_server.observability.logging import get_logger
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker

_log = get_logger("admin_handlers")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_MAX_PORTAL_MODULES: int = 64
_ALLOWED_URL_PREFIXES: tuple[str, ...] = ("https://", "http://", "/")


@dataclass
class AdminRouteContext:
    """Shared dependencies for loopback internal admin routes."""

    account_store: AccountStore
    persistence: PersistenceWorker
    portal_modules: list[dict[str, object]] = field(default_factory=list)
    kick_account_fn: Callable[[str, str | None], None] | None = None
    portal_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


def _record_audit(
    persistence: PersistenceWorker,
    action: str,
    detail: dict[str, object],
) -> bool:
    now_ms = int(time.time() * 1000)
    payload = msgspec.msgpack.encode({"action": action, "ts_ms": now_ms, **detail})
    return persistence.enqueue_critical_event(
        AppendEvent(event_type="admin_audit", ts_ms=now_ms, payload=payload),
    )


def _actor(data: dict[str, object]) -> str:
    return (_get_str(data, "actor", "internal") or "internal").strip()[:128]


def _audited_ok(
    ctx: AdminRouteContext,
    action: str,
    detail: dict[str, object],
    response: dict[str, object],
) -> tuple[int, dict[str, object]]:
    if not _record_audit(ctx.persistence, action, detail):
        _log.error("admin_audit_enqueue_failed_after_commit", action=action, detail=detail)
        return 200, {**response, "auditWarning": True}
    return 200, response


def _parse_json_obj(raw: bytes) -> dict[str, object] | None:
    if not raw:
        return {}
    try:
        data: object = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return (
        {str(k): v for k, v in cast(dict[object, object], data).items()}
        if isinstance(data, dict)
        else None
    )


def _get_str(data: dict[str, object], key: str, default: str = "") -> str | None:
    """Strictly extract a string field; returns None if present with non-str / null value."""
    if key not in data:
        return default
    val = data[key]
    return val if isinstance(val, str) else None


def _get_strs(data: dict[str, object], *specs: tuple[str, str]) -> list[str] | None:
    out: list[str] = []
    for key, default in specs:
        val = _get_str(data, key, default)
        if val is None:
            return None
        out.append(val)
    return out


def _has_control_chars(*values: str | None) -> bool:
    return any(v is not None and _CONTROL_CHARS_RE.search(v) is not None for v in values)


def _is_safe_module_url(url: str) -> bool:
    if not url:
        return True
    low = url.lower()
    if _CONTROL_CHARS_RE.search(url) is not None or low.startswith(("//", "/\\")):
        return False
    return any(low.startswith(prefix) for prefix in _ALLOWED_URL_PREFIXES)


def _account_dict(rec: AccountRecord) -> dict[str, object]:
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
    if not ctx.persistence.can_accept_event():
        return 503, {"error": "persistence_backpressure"}

    fields = _get_strs(data, ("email", ""), ("soulId", ""), ("key", ""), ("note", "activated"))
    if fields is None:
        return 400, {"error": "invalid_field_type"}
    raw_email, raw_soul_id, raw_key, raw_note = fields

    email = raw_email.strip().lower()
    soul_id = raw_soul_id.strip()
    key = raw_key.strip() or secrets.token_hex(16).upper()
    note = raw_note[:120]
    if not email or not soul_id:
        return 400, {"error": "email_required" if not email else "soul_id_required"}
    if _has_control_chars(email, soul_id, key, note):
        return 400, {"error": "invalid_control_characters"}

    try:
        rec = ctx.account_store.activate_account(email, key, soul_id=soul_id, note=note)
    except AccountExistsError:
        return 409, {"error": "account_already_exists"}
    except ValueError as exc:
        return 400, {"error": str(exc)}
    body: dict[str, object] = {
        "ok": True,
        "email": rec.email,
        "soulId": rec.soul_id,
        "key": key,
        "role": str(rec.role),
        "status": rec.status,
    }
    return _audited_ok(ctx, "activate", {"email": rec.email, "soul_id": rec.soul_id}, body)


def _handle_bind_soul(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    if not ctx.persistence.can_accept_event():
        return 503, {"error": "persistence_backpressure"}

    f = _get_strs(data, ("identifier", ""), ("soulId", ""))
    if f is None:
        return 400, {"error": "invalid_field_type"}
    identifier, soul_id = f[0].strip(), f[1].strip()
    if not identifier or not soul_id:
        return 400, {"error": "identifier_and_soul_id_required"}
    if _has_control_chars(identifier, soul_id):
        return 400, {"error": "invalid_control_characters"}

    try:
        updated = ctx.account_store.bind_soul_id(identifier, soul_id, allow_overwrite=False)
    except KeyError:
        return 404, {"error": "account_not_found"}
    except SoulAlreadyBoundError:
        return 409, {"error": "soul_already_bound"}
    except ValueError as exc:
        return 400, {"error": str(exc)}
    detail: dict[str, object] = {
        "actor": _actor(data),
        "email": updated.email,
        "soul_id": updated.soul_id,
    }
    return _audited_ok(
        ctx,
        "bind_soul",
        detail,
        {
            "ok": True,
            "email": updated.email,
            "soulId": updated.soul_id,
            "account": _account_dict(updated),
        },
    )


def _handle_account_upsert(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    if not ctx.persistence.can_accept_event():
        return 503, {"error": "persistence_backpressure"}
    raw_partial = data.get("partial", False)
    raw_create_only = data.get("createOnly", False)
    if not isinstance(raw_partial, bool) or not isinstance(raw_create_only, bool):
        return 400, {"error": "invalid_field_type"}

    fields = _get_strs(
        data, ("email", ""), ("key", ""), ("role", "player"), ("status", "active"), ("note", "")
    )
    if fields is None:
        return 400, {"error": "invalid_field_type"}
    raw_email, raw_key, raw_role, raw_status, raw_note = fields

    email = raw_email.strip().lower()
    key = raw_key.strip()
    prev_rec = (
        ctx.account_store.get_by_identifier(email)
        if (email and raw_partial)
        else (ctx.account_store.get_by_email(email) if email else None)
    )
    if not email or (not raw_partial and not key and prev_rec is None):
        return 400, {"error": "email_and_key_required"}
    effective_key: str | None = key if key else None

    role_opt: RoleLevel | None = None
    if not raw_partial or "role" in data:
        role_raw = raw_role.strip().lower()
        if role_raw not in ("admin", "player"):
            return 400, {"error": "invalid_role"}
        role_opt = RoleLevel.ADMIN if role_raw == "admin" else RoleLevel.PLAYER

    status_opt: str | None = None
    if not raw_partial or "status" in data:
        st_raw = raw_status.strip().lower()
        if st_raw not in ("active", "banned", "pending", "disabled"):
            return 400, {"error": "invalid_status"}
        status_opt = st_raw

    has_soul = "soulId" in data
    soul_raw = data.get("soulId")
    if soul_raw is None:
        soul_id: str | None = None
    elif isinstance(soul_raw, str):
        soul_id = soul_raw.strip() or None
    else:
        return 400, {"error": "invalid_field_type"}

    note_opt: str | None = raw_note[:120] if (not raw_partial or "note" in data) else None
    if _has_control_chars(raw_email, raw_key, note_opt, soul_id):
        return 400, {"error": "invalid_control_characters"}

    try:
        rec = (
            ctx.account_store.patch_account(
                email,
                key=effective_key,
                role=role_opt,
                status=status_opt,
                soul_id=soul_id,
                update_soul_id=has_soul,
                note=note_opt,
            )
            if raw_partial
            else ctx.account_store.upsert_account(
                email,
                effective_key,
                role=role_opt or RoleLevel.PLAYER,
                status=status_opt or "active",
                soul_id=soul_id,
                note=note_opt or "",
                create_only=raw_create_only,
            )
        )
    except KeyError:
        return 404, {"error": "account_not_found"}
    except AccountExistsError:
        return 409, {"error": "account_already_exists"}
    except ValueError as exc:
        return 400, {"error": str(exc)}
    demoted = (
        prev_rec is not None and prev_rec.role == RoleLevel.ADMIN and rec.role != RoleLevel.ADMIN
    )
    key_rotated = prev_rec is not None and bool(effective_key)
    if (
        rec.status in ("banned", "disabled", "pending") or demoted or key_rotated
    ) and ctx.kick_account_fn:
        ctx.kick_account_fn(rec.email, rec.soul_id)
        if prev_rec is not None and prev_rec.soul_id and prev_rec.soul_id != rec.soul_id:
            ctx.kick_account_fn(rec.email, prev_rec.soul_id)
    detail: dict[str, object] = {
        "actor": _actor(data),
        "email": rec.email,
        "role": str(rec.role),
        "status": rec.status,
    }
    return _audited_ok(ctx, "account_upsert", detail, {"ok": True, "account": _account_dict(rec)})


def _handle_account_status(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    if not ctx.persistence.can_accept_event():
        return 503, {"error": "persistence_backpressure"}

    f = _get_strs(data, ("identifier", ""), ("status", ""))
    if f is None:
        return 400, {"error": "invalid_field_type"}
    identifier, status = f[0].strip(), f[1].strip().lower()
    if not identifier or status not in ("active", "banned", "pending", "disabled"):
        return 400, {"error": "invalid_identifier_or_status"}
    if _has_control_chars(identifier):
        return 400, {"error": "invalid_control_characters"}

    rec = ctx.account_store.set_status(identifier, status)
    if rec is None:
        return 404, {"error": "account_not_found"}
    if rec.status in ("banned", "disabled", "pending") and ctx.kick_account_fn is not None:
        ctx.kick_account_fn(rec.email, rec.soul_id)
    detail: dict[str, object] = {"actor": _actor(data), "email": rec.email, "status": rec.status}
    return _audited_ok(
        ctx,
        "account_status",
        detail,
        {"ok": True, "email": rec.email, "status": rec.status, "account": _account_dict(rec)},
    )


def _handle_account_delete(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    if not ctx.persistence.can_accept_event():
        return 503, {"error": "persistence_backpressure"}

    raw_email = _get_str(data, "email")
    if raw_email is None:
        return 400, {"error": "invalid_field_type"}
    email = raw_email.strip().lower()
    if not email:
        return 400, {"error": "email_required"}
    if _has_control_chars(email):
        return 400, {"error": "invalid_control_characters"}

    rec_before = ctx.account_store.get_by_email(email)
    if not ctx.account_store.delete_account(email):
        return 404, {"error": "account_not_found"}
    if ctx.kick_account_fn is not None:
        ctx.kick_account_fn(email, rec_before.soul_id if rec_before is not None else None)
    return _audited_ok(
        ctx, "account_delete", {"actor": _actor(data), "email": email}, {"ok": True, "email": email}
    )


def _handle_portal_modules_post(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    if not ctx.persistence.can_accept_event():
        return 503, {"error": "persistence_backpressure"}

    raw_mods = data.get("modules")
    if not isinstance(raw_mods, list):
        return 400, {"error": "modules_list_required"}
    raw_list = cast(list[object], raw_mods)
    if len(raw_list) > _MAX_PORTAL_MODULES:
        return 400, {"error": "too_many_modules"}

    normalized: list[dict[str, object]] = []
    seen_ids: set[str] = set()
    for raw_item in raw_list:
        if not isinstance(raw_item, dict):
            return 400, {"error": "invalid_module_entry"}
        item = {str(k): v for k, v in cast(dict[object, object], raw_item).items()}
        mfields = _get_strs(
            item, ("id", ""), ("title", ""), ("badge", ""), ("content", ""), ("url", "")
        )
        if mfields is None:
            return 400, {"error": "invalid_module_field_type"}
        raw_id, raw_title, raw_badge, raw_content, raw_url = mfields

        mod_id = raw_id.strip()[:64]
        title = raw_title.strip()[:120]
        if not mod_id or not title:
            return 400, {"error": "module_id_and_title_required"}
        if _has_control_chars(mod_id, title, raw_badge):
            return 400, {"error": "invalid_control_characters"}
        if mod_id in seen_ids:
            return 400, {"error": "duplicate_module_id"}
        seen_ids.add(mod_id)

        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            return 400, {"error": "invalid_module_enabled"}

        url = raw_url.strip()[:512]
        if not _is_safe_module_url(url):
            return 400, {"error": "invalid_module_url"}

        normalized.append(
            {
                "id": mod_id,
                "title": title,
                "badge": raw_badge[:32],
                "enabled": enabled,
                "type": "link" if item.get("type") == "link" else "markdown",
                "content": raw_content[:4096],
                "url": url,
            }
        )

    try:
        ctx.persistence.enqueue_world_meta(
            "portal_modules", json.dumps(normalized, ensure_ascii=False)
        )
    except RuntimeError:
        return 503, {"error": "persistence_unavailable"}

    with ctx.portal_lock:
        ctx.portal_modules[:] = normalized
        modules_snapshot = list(ctx.portal_modules)
    detail: dict[str, object] = {"actor": _actor(data), "count": len(normalized)}
    return _audited_ok(
        ctx, "portal_modules_update", detail, {"ok": True, "modules": modules_snapshot}
    )


def _handle_auth_verify(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    f = _get_strs(data, ("identifier", ""), ("key", ""))
    if f is None:
        return 400, {"ok": False, "error": "invalid_field_type"}
    identifier, key = f[0].strip(), f[1].strip()
    if not identifier or not key:
        return 400, {"ok": False, "error": "identifier_and_key_required"}
    dec = ctx.account_store.authenticate(identifier, key)
    if not dec.ok or not dec.canonical_email:
        return 401, {"ok": False, "error": dec.error_code or "auth_failed"}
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
        with ctx.portal_lock:
            return 200, {"modules": list(ctx.portal_modules)}

    if method != "POST":
        return None
    data = _parse_json_obj(body)
    if data is None:
        return 400, {"error": "invalid_json"}

    if target == "/internal/accounts/get":
        raw_ident = _get_str(data, "identifier")
        if raw_ident is None or not raw_ident.strip():
            err = "invalid_field_type" if raw_ident is None else "identifier_required"
            return 400, {"error": err}
        rec = ctx.account_store.get_by_identifier(raw_ident.strip())
        if rec is None:
            return 404, {"error": "account_not_found"}
        return 200, {"ok": True, "account": _account_dict(rec)}
    post_routes = {
        "/internal/auth/verify": _handle_auth_verify,
        "/internal/activate": _handle_activate,
        "/internal/bind-soul": _handle_bind_soul,
        "/internal/accounts/upsert": _handle_account_upsert,
        "/internal/accounts/status": _handle_account_status,
        "/internal/accounts/delete": _handle_account_delete,
        "/internal/portal-modules": _handle_portal_modules_post,
    }
    handler = post_routes.get(target)
    return handler(data, ctx) if handler is not None else None
