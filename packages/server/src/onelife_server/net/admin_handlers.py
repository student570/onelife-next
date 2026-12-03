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
from onelife_server.persistence.sqlite_writer import AppendEvent, PersistenceWorker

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


def _get_str(data: dict[str, object], key: str, default: str = "") -> str | None:
    """Strictly extract a string field; returns None if present with non-str / null value."""
    if key not in data:
        return default
    val = data[key]
    if not isinstance(val, str):
        return None
    return val


def _has_control_chars(*values: str | None) -> bool:
    return any(v is not None and _CONTROL_CHARS_RE.search(v) is not None for v in values)


def _is_safe_module_url(url: str) -> bool:
    if not url:
        return True
    if _CONTROL_CHARS_RE.search(url) is not None:
        return False
    low = url.lower()
    if low.startswith("//") or low.startswith("/\\"):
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

    raw_email = _get_str(data, "email")
    raw_soul_id = _get_str(data, "soulId")
    raw_key = _get_str(data, "key")
    raw_note = _get_str(data, "note", "activated")
    if raw_email is None or raw_soul_id is None or raw_key is None or raw_note is None:
        return 400, {"error": "invalid_field_type"}

    email = raw_email.strip().lower()
    soul_id = raw_soul_id.strip()
    key = raw_key.strip() or secrets.token_hex(16).upper()
    note = raw_note[:120]
    if not email:
        return 400, {"error": "email_required"}
    if not soul_id:
        return 400, {"error": "soul_id_required"}
    if _has_control_chars(email, soul_id, key, note):
        return 400, {"error": "invalid_control_characters"}

    try:
        rec = ctx.account_store.activate_account(
            email,
            key,
            soul_id=soul_id,
            note=note,
        )
    except AccountExistsError:
        return 409, {"error": "account_already_exists"}
    except ValueError as exc:
        return 400, {"error": str(exc)}
    if not _record_audit(ctx.persistence, "activate", {"email": rec.email, "soul_id": rec.soul_id}):
        return 503, {"error": "persistence_backpressure"}
    return 200, {
        "ok": True,
        "email": rec.email,
        "soulId": rec.soul_id,
        "key": key,
        "role": str(rec.role),
        "status": rec.status,
    }


def _handle_bind_soul(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    if not ctx.persistence.can_accept_event():
        return 503, {"error": "persistence_backpressure"}

    raw_identifier = _get_str(data, "identifier")
    raw_soul_id = _get_str(data, "soulId")
    if raw_identifier is None or raw_soul_id is None:
        return 400, {"error": "invalid_field_type"}

    identifier = raw_identifier.strip()
    soul_id = raw_soul_id.strip()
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
    actor = (_get_str(data, "actor", "internal") or "internal").strip()[:128]
    if not _record_audit(
        ctx.persistence,
        "bind_soul",
        {"actor": actor, "email": updated.email, "soul_id": updated.soul_id},
    ):
        return 503, {"error": "persistence_backpressure"}
    return 200, {"ok": True, "email": updated.email, "soulId": updated.soul_id}


def _handle_account_upsert(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    if not ctx.persistence.can_accept_event():
        return 503, {"error": "persistence_backpressure"}

    raw_email = _get_str(data, "email")
    raw_key = _get_str(data, "key", "")
    raw_role = _get_str(data, "role", "player")
    raw_status = _get_str(data, "status", "active")
    raw_note = _get_str(data, "note", "")
    if (
        raw_email is None
        or raw_key is None
        or raw_role is None
        or raw_status is None
        or raw_note is None
    ):
        return 400, {"error": "invalid_field_type"}

    email = raw_email.strip().lower()
    key = raw_key.strip()
    prev_rec = ctx.account_store.get_by_identifier(email) if email else None
    if not email or (not key and prev_rec is None):
        return 400, {"error": "email_and_key_required"}
    effective_key = key if key else (prev_rec.key if prev_rec is not None else "")

    role_raw = raw_role.strip().lower()
    if role_raw not in ("admin", "player"):
        return 400, {"error": "invalid_role"}
    role = RoleLevel.ADMIN if role_raw == "admin" else RoleLevel.PLAYER

    status = raw_status.strip().lower()
    if status not in ("active", "banned", "pending", "disabled"):
        return 400, {"error": "invalid_status"}

    soul_raw = data.get("soulId")
    if soul_raw is None:
        soul_id: str | None = None
    elif isinstance(soul_raw, str):
        soul_id = soul_raw.strip() or None
    else:
        return 400, {"error": "invalid_field_type"}

    note = raw_note[:120]
    if _has_control_chars(email, key, note, soul_id):
        return 400, {"error": "invalid_control_characters"}

    raw_create_only = data.get("createOnly", False)
    if not isinstance(raw_create_only, bool):
        return 400, {"error": "invalid_field_type"}
    try:
        rec = ctx.account_store.upsert_account(
            email,
            effective_key,
            role=role,
            status=status,
            soul_id=soul_id,
            note=note,
            create_only=raw_create_only,
        )
    except AccountExistsError:
        return 409, {"error": "account_already_exists"}
    except ValueError as exc:
        return 400, {"error": str(exc)}
    demoted_from_admin = (
        prev_rec is not None and prev_rec.role == RoleLevel.ADMIN and rec.role != RoleLevel.ADMIN
    )
    if (
        rec.status in ("banned", "disabled", "pending") or demoted_from_admin
    ) and ctx.kick_account_fn is not None:
        ctx.kick_account_fn(rec.email, rec.soul_id)
        if prev_rec is not None and prev_rec.soul_id and prev_rec.soul_id != rec.soul_id:
            ctx.kick_account_fn(rec.email, prev_rec.soul_id)
    actor = (_get_str(data, "actor", "internal") or "internal").strip()[:128]
    if not _record_audit(
        ctx.persistence,
        "account_upsert",
        {"actor": actor, "email": rec.email, "role": str(rec.role), "status": rec.status},
    ):
        return 503, {"error": "persistence_backpressure"}
    return 200, {"ok": True, "account": _account_dict(rec)}


def _handle_account_status(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    if not ctx.persistence.can_accept_event():
        return 503, {"error": "persistence_backpressure"}

    raw_identifier = _get_str(data, "identifier")
    raw_status = _get_str(data, "status")
    if raw_identifier is None or raw_status is None:
        return 400, {"error": "invalid_field_type"}

    identifier = raw_identifier.strip()
    status = raw_status.strip().lower()
    if not identifier or status not in ("active", "banned", "pending", "disabled"):
        return 400, {"error": "invalid_identifier_or_status"}
    if _has_control_chars(identifier):
        return 400, {"error": "invalid_control_characters"}

    rec = ctx.account_store.set_status(identifier, status)
    if rec is None:
        return 404, {"error": "account_not_found"}
    if rec.status in ("banned", "disabled", "pending") and ctx.kick_account_fn is not None:
        ctx.kick_account_fn(rec.email, rec.soul_id)
    actor = (_get_str(data, "actor", "internal") or "internal").strip()[:128]
    if not _record_audit(
        ctx.persistence,
        "account_status",
        {"actor": actor, "email": rec.email, "status": rec.status},
    ):
        return 503, {"error": "persistence_backpressure"}
    return 200, {"ok": True, "email": rec.email, "status": rec.status}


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

    rec_before = ctx.account_store.get_by_identifier(email)
    if not ctx.account_store.delete_account(email):
        return 404, {"error": "account_not_found"}
    if ctx.kick_account_fn is not None:
        ctx.kick_account_fn(email, rec_before.soul_id if rec_before is not None else None)
    actor = (_get_str(data, "actor", "internal") or "internal").strip()[:128]
    if not _record_audit(ctx.persistence, "account_delete", {"actor": actor, "email": email}):
        return 503, {"error": "persistence_backpressure"}
    return 200, {"ok": True, "email": email}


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
        raw_id = _get_str(item, "id")
        raw_title = _get_str(item, "title")
        raw_badge = _get_str(item, "badge", "")
        raw_content = _get_str(item, "content", "")
        raw_url = _get_str(item, "url", "")
        if (
            raw_id is None
            or raw_title is None
            or raw_badge is None
            or raw_content is None
            or raw_url is None
        ):
            return 400, {"error": "invalid_module_field_type"}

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
    actor = (_get_str(data, "actor", "internal") or "internal").strip()[:128]
    if not _record_audit(
        ctx.persistence, "portal_modules_update", {"actor": actor, "count": len(normalized)}
    ):
        return 503, {"error": "persistence_backpressure"}
    return 200, {"ok": True, "modules": modules_snapshot}


def _handle_auth_verify(
    data: dict[str, object],
    ctx: AdminRouteContext,
) -> tuple[int, dict[str, object]]:
    raw_identifier = _get_str(data, "identifier")
    raw_key = _get_str(data, "key")
    if raw_identifier is None or raw_key is None:
        return 400, {"ok": False, "error": "invalid_field_type"}
    identifier = raw_identifier.strip()
    key = raw_key.strip()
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
        if raw_ident is None:
            return 400, {"error": "invalid_field_type"}
        ident = raw_ident.strip()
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
