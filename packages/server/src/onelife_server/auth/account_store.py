"""Local account store with 7-column TSV compatibility, admin cap (<=5), and soul_id."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path

from onelife_schema import RoleLevel

from onelife_server.auth.account_crypto import (
    _CONTROL_CHARS_RE as _CONTROL_CHARS_RE,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.auth.account_crypto import (
    _DUMMY_KEY as _DUMMY_KEY,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.auth.account_crypto import (
    _DUMMY_SCRYPT_SALT as _DUMMY_SCRYPT_SALT,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.auth.account_crypto import (
    _PLACEHOLDER_KEY_PREFIX as _PLACEHOLDER_KEY_PREFIX,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.auth.account_crypto import (
    _SCRYPT_DKLEN as _SCRYPT_DKLEN,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.auth.account_crypto import (
    _SCRYPT_N as _SCRYPT_N,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.auth.account_crypto import (
    _SCRYPT_P as _SCRYPT_P,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.auth.account_crypto import (
    _SCRYPT_PREFIX as _SCRYPT_PREFIX,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.auth.account_crypto import (
    _SCRYPT_R as _SCRYPT_R,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.auth.account_crypto import (
    _SOUL_ID_RE as _SOUL_ID_RE,  # pyright: ignore[reportPrivateUsage]
)
from onelife_server.auth.account_crypto import (
    EMAIL_ERROR_MSG as EMAIL_ERROR_MSG,
)
from onelife_server.auth.account_crypto import (
    EMPTY_KEY_ERROR_MSG as EMPTY_KEY_ERROR_MSG,
)
from onelife_server.auth.account_crypto import (
    MAX_ADMIN_ACCOUNTS as MAX_ADMIN_ACCOUNTS,
)
from onelife_server.auth.account_crypto import (
    SOUL_ID_ERROR_MSG as SOUL_ID_ERROR_MSG,
)
from onelife_server.auth.account_crypto import (
    VALID_ACCOUNT_STATUSES as VALID_ACCOUNT_STATUSES,
)
from onelife_server.auth.account_crypto import (
    const_time_eq as _const_time_eq,
)
from onelife_server.auth.account_crypto import (
    hash_account_key as hash_account_key,
)
from onelife_server.auth.account_crypto import (
    is_valid_email as is_valid_email,
)
from onelife_server.auth.account_crypto import (
    is_valid_soul_id as is_valid_soul_id,
)
from onelife_server.auth.account_crypto import (
    reject_control_chars as _reject_control_chars,
)
from onelife_server.auth.account_crypto import (
    run_dummy_scrypt as _run_dummy_scrypt,
)
from onelife_server.auth.account_crypto import (
    verify_account_key as verify_account_key,
)
from onelife_server.auth.account_tsv import parse_accounts_tsv_lines, write_accounts_tsv_atomic
from onelife_server.observability.logging import get_logger

_log = get_logger("account_store")


class AccountExistsError(ValueError):
    """Raised when create_only=True or activate_account hits an existing account."""


class SoulAlreadyBoundError(ValueError):
    """Raised when bind_soul_id(allow_overwrite=False) targets an already-bound account."""


@dataclass
class AccountRecord:
    """In-memory account record aligned with 002.md 7-column accounts.tsv."""

    email: str
    key: str
    role: RoleLevel = RoleLevel.PLAYER
    status: str = "active"  # active | banned | pending | disabled
    created_at_ms: int = 0
    note: str = ""
    soul_id: str | None = None


@dataclass(frozen=True)
class AuthDecision:
    """Result of authenticating a login attempt."""

    ok: bool
    role: RoleLevel = RoleLevel.PLAYER
    soul_id: str | None = None
    canonical_email: str = ""
    error_code: str = ""
    message: str = ""


class AccountStore:
    """Authoritative in-memory account store with optional TSV hot-reload."""

    def __init__(
        self,
        tsv_path: Path | None = None,
        *,
        require_local_auth: bool = True,
        hash_keys: bool = True,
    ) -> None:
        self._tsv_path = tsv_path
        # Guest login is permanently disabled; local email + key auth is always required.
        self._require_local_auth = bool(require_local_auth) or True
        self._hash_keys = hash_keys
        self._lock = threading.RLock()
        self._by_email: dict[str, AccountRecord] = {}
        self._email_by_soul_lower: dict[str, str] = {}
        self._last_stat_sig: tuple[int, int, int] | None = None
        if tsv_path is not None and tsv_path.is_file():
            self.reload_if_changed()

    @property
    def require_local_auth(self) -> bool:
        return self._require_local_auth

    def _admin_count_unlocked(self) -> int:
        return sum(1 for acc in self._by_email.values() if acc.role == RoleLevel.ADMIN)

    def admin_count(self) -> int:
        with self._lock:
            self.reload_if_changed()
            return self._admin_count_unlocked()

    def _get_by_identifier_unlocked(self, identifier: str) -> AccountRecord | None:
        key = identifier.strip().lower()
        if not key:
            return None
        if key in self._by_email:
            return self._by_email[key]
        email = self._email_by_soul_lower.get(key)
        return self._by_email.get(email) if email is not None else None

    def get_by_email(self, email: str) -> AccountRecord | None:
        with self._lock:
            self.reload_if_changed()
            norm = email.strip().lower()
            if not norm:
                return None
            return self._by_email.get(norm)

    def get_by_identifier(self, identifier: str) -> AccountRecord | None:
        with self._lock:
            self.reload_if_changed()
            return self._get_by_identifier_unlocked(identifier)

    def upsert_account(
        self,
        email: str,
        key: str | None = None,
        *,
        role: RoleLevel = RoleLevel.PLAYER,
        status: str = "active",
        soul_id: str | None = None,
        note: str = "",
        created_at_ms: int | None = None,
        create_only: bool = False,
        key_is_hashed: bool = False,
    ) -> AccountRecord:
        with self._lock:
            self.reload_if_changed()
            _reject_control_chars("email", email)
            norm_email = email.strip().lower()
            if not norm_email:
                raise ValueError("email cannot be empty")
            if norm_email == "email":
                raise ValueError("email cannot be reserved header name 'email'")
            if norm_email.startswith("#"):
                raise ValueError("email cannot start with '#'")
            if not is_valid_email(norm_email):
                raise ValueError(EMAIL_ERROR_MSG)
            norm_status = status.strip().lower()
            if norm_status not in VALID_ACCOUNT_STATUSES:
                raise ValueError(f"invalid account status: {status!r}")
            _reject_control_chars("note", note)

            existing = self._by_email.get(norm_email)
            if create_only and existing is not None:
                raise AccountExistsError("account_already_exists")
            if key is None:
                if existing is None:
                    raise ValueError("invalid or placeholder account key")
                stored_key = existing.key
            else:
                if not key or not key.strip() or key.startswith(_PLACEHOLDER_KEY_PREFIX):
                    raise ValueError("invalid or placeholder account key")
                _reject_control_chars("key", key)
                stored_key = (
                    hash_account_key(key) if (self._hash_keys and not key_is_hashed) else key
                )

            was_admin = existing is not None and existing.role == RoleLevel.ADMIN
            will_be_admin = role == RoleLevel.ADMIN
            if (
                will_be_admin
                and not was_admin
                and self._admin_count_unlocked() >= MAX_ADMIN_ACCOUNTS
            ):
                raise ValueError(f"Maximum admin account limit ({MAX_ADMIN_ACCOUNTS}) reached")

            norm_soul: str | None = soul_id.strip() if soul_id and soul_id.strip() else None
            if norm_soul is not None:
                _reject_control_chars("soul_id", norm_soul)
                self._validate_soul_id(norm_soul, owner_email=norm_email)
            eff_created = (
                created_at_ms
                if created_at_ms is not None
                else (existing.created_at_ms if existing is not None else int(time.time() * 1000))
            )

            rec = AccountRecord(
                email=norm_email,
                key=stored_key,
                role=role,
                status=norm_status,
                created_at_ms=eff_created,
                note=note,
                soul_id=norm_soul,
            )

            prev_by_email = dict(self._by_email)
            prev_by_soul = dict(self._email_by_soul_lower)
            try:
                if existing is not None and existing.soul_id is not None:
                    self._email_by_soul_lower.pop(existing.soul_id.lower(), None)
                self._by_email[norm_email] = rec
                if norm_soul is not None:
                    self._email_by_soul_lower[norm_soul.lower()] = norm_email
                self._save_tsv()
            except BaseException:
                self._by_email = prev_by_email
                self._email_by_soul_lower = prev_by_soul
                raise
            return rec

    def patch_account(
        self,
        email: str,
        *,
        key: str | None = None,
        role: RoleLevel | None = None,
        status: str | None = None,
        soul_id: str | None = None,
        update_soul_id: bool = False,
        note: str | None = None,
        key_is_hashed: bool = False,
    ) -> AccountRecord:
        """Atomically update only explicitly provided fields of an existing account under lock."""
        with self._lock:
            self.reload_if_changed()
            _reject_control_chars("email", email)
            norm_email = email.strip().lower()
            if not norm_email:
                raise ValueError("email cannot be empty")
            if norm_email == "email":
                raise ValueError("email cannot be reserved header name 'email'")
            if norm_email.startswith("#"):
                raise ValueError("email cannot start with '#'")
            existing = self._get_by_identifier_unlocked(norm_email)
            if existing is None:
                raise KeyError(f"Account not found: {norm_email}")
            return self.upsert_account(
                existing.email,
                key=key,
                role=existing.role if role is None else role,
                status=existing.status if status is None else status,
                soul_id=soul_id if update_soul_id else existing.soul_id,
                note=existing.note if note is None else note,
                created_at_ms=existing.created_at_ms,
                key_is_hashed=key_is_hashed,
            )

    def _validate_soul_id(self, soul_id: str, *, owner_email: str) -> None:
        if not is_valid_soul_id(soul_id):
            raise ValueError(SOUL_ID_ERROR_MSG)
        existing_owner = self._email_by_soul_lower.get(soul_id.lower())
        if existing_owner is not None and existing_owner != owner_email:
            raise ValueError(f"soul_id {soul_id!r} is already bound")

    def activate_account(
        self,
        email: str,
        key: str,
        *,
        soul_id: str,
        note: str = "activated",
    ) -> AccountRecord:
        """Atomically activate a new or pending account under lock (prevents TOCTOU)."""
        with self._lock:
            self.reload_if_changed()
            norm_email = email.strip().lower()
            if not norm_email:
                raise ValueError("email cannot be empty")
            if not is_valid_email(norm_email):
                raise ValueError(EMAIL_ERROR_MSG)
            existing = self._by_email.get(norm_email)
            if existing is not None and existing.status != "pending":
                raise AccountExistsError("account_already_exists")
            return self.upsert_account(
                norm_email,
                key,
                role=RoleLevel.PLAYER,
                status="active",
                soul_id=soul_id,
                note=note,
            )

    def bind_soul_id(
        self,
        identifier: str,
        soul_id: str,
        *,
        allow_overwrite: bool = False,
    ) -> AccountRecord:
        with self._lock:
            self.reload_if_changed()
            rec = self._get_by_identifier_unlocked(identifier)
            if rec is None:
                raise KeyError(f"Account not found: {identifier}")
            if not allow_overwrite and rec.soul_id is not None:
                raise SoulAlreadyBoundError("soul_id is already bound")
            norm_soul = soul_id.strip()
            _reject_control_chars("soul_id", norm_soul)
            self._validate_soul_id(norm_soul, owner_email=rec.email)

            prev_soul = rec.soul_id
            prev_by_soul = dict(self._email_by_soul_lower)
            try:
                if rec.soul_id is not None:
                    self._email_by_soul_lower.pop(rec.soul_id.lower(), None)
                rec.soul_id = norm_soul
                self._email_by_soul_lower[norm_soul.lower()] = rec.email
                self._save_tsv()
            except BaseException:
                rec.soul_id = prev_soul
                self._email_by_soul_lower = prev_by_soul
                raise
            return rec

    def delete_account(self, email: str) -> bool:
        with self._lock:
            self.reload_if_changed()
            norm_email = email.strip().lower()
            if norm_email not in self._by_email:
                return False
            prev_by_email = dict(self._by_email)
            prev_by_soul = dict(self._email_by_soul_lower)
            try:
                rec = self._by_email.pop(norm_email)
                if rec.soul_id is not None:
                    self._email_by_soul_lower.pop(rec.soul_id.lower(), None)
                self._save_tsv()
            except BaseException:
                self._by_email = prev_by_email
                self._email_by_soul_lower = prev_by_soul
                raise
            return True

    def list_accounts(self) -> list[AccountRecord]:
        with self._lock:
            self.reload_if_changed()
            return [self._by_email[k] for k in sorted(self._by_email)]

    def _save_tsv(self) -> None:
        if self._tsv_path is None:
            return
        rows = [
            (
                rec.email,
                rec.key,
                str(rec.role),
                rec.status,
                str(rec.created_at_ms),
                rec.note,
                rec.soul_id or "",
            )
            for rec in sorted(self._by_email.values(), key=lambda r: r.email)
        ]
        self._last_stat_sig = write_accounts_tsv_atomic(self._tsv_path, rows)

    def set_status(self, identifier: str, status: str) -> AccountRecord | None:
        with self._lock:
            self.reload_if_changed()
            norm_status = status.strip().lower()
            if norm_status not in VALID_ACCOUNT_STATUSES:
                raise ValueError(f"invalid account status: {status!r}")
            rec = self._get_by_identifier_unlocked(identifier)
            if rec is None:
                return None
            prev_status = rec.status
            try:
                rec.status = norm_status
                self._save_tsv()
            except BaseException:
                rec.status = prev_status
                raise
            return rec

    def authenticate(self, identifier: str, key: str) -> AuthDecision:
        raw_id = identifier.strip() if identifier else ""
        if not raw_id or _CONTROL_CHARS_RE.search(identifier):
            _run_dummy_scrypt(key or "")
            _const_time_eq(_DUMMY_KEY, key or "")
            return AuthDecision(ok=False, error_code="invalid_email", message=EMAIL_ERROR_MSG)
        if not key or not key.strip() or _CONTROL_CHARS_RE.search(key):
            _run_dummy_scrypt(key or "")
            _const_time_eq(_DUMMY_KEY, key or "")
            return AuthDecision(ok=False, error_code="empty_key", message=EMPTY_KEY_ERROR_MSG)

        norm_lower = raw_id.lower()
        is_email = is_valid_email(norm_lower)
        is_soul = (not is_email) and is_valid_soul_id(raw_id)
        if not is_email and not is_soul:
            _run_dummy_scrypt(key)
            _const_time_eq(_DUMMY_KEY, key)
            return AuthDecision(ok=False, error_code="invalid_email", message=EMAIL_ERROR_MSG)

        with self._lock:
            self.reload_if_changed()
            rec = (
                self._by_email.get(norm_lower)
                if is_email
                else self._get_by_identifier_unlocked(raw_id)
            )
            rec_snapshot: tuple[str, str, RoleLevel, str, str | None] | None = (
                (rec.email, rec.key, rec.role, rec.status, rec.soul_id) if rec is not None else None
            )

        if rec_snapshot is None:
            _run_dummy_scrypt(key)
            _const_time_eq(_DUMMY_KEY, key)
            return AuthDecision(
                ok=False, error_code="auth_failed", message="Invalid account or key"
            )

        rec_email, rec_key, rec_role, rec_status, rec_soul_id = rec_snapshot
        if not verify_account_key(rec_key, key):
            return AuthDecision(
                ok=False, error_code="auth_failed", message="Invalid account or key"
            )
        if rec_status == "banned":
            return AuthDecision(ok=False, error_code="account_banned", message="Account is banned")
        if rec_status != "active":
            return AuthDecision(
                ok=False, error_code="account_inactive", message="Account is not active"
            )
        return AuthDecision(
            ok=True,
            role=rec_role,
            soul_id=rec_soul_id,
            canonical_email=rec_email,
        )

    def reload_if_changed(self) -> bool:
        """Hot-reload 7-column accounts.tsv if (st_ino, st_mtime_ns, st_size) changed."""
        with self._lock:
            if self._tsv_path is None or not self._tsv_path.is_file():
                return False
            st = self._tsv_path.stat()
            sig = (st.st_ino, st.st_mtime_ns, st.st_size)
            if sig == self._last_stat_sig:
                return False
            lines = self._tsv_path.read_text(encoding="utf-8", errors="replace").splitlines()
            parsed_by_email, new_by_soul = parse_accounts_tsv_lines(lines)
            self._by_email = {email: AccountRecord(*row) for email, row in parsed_by_email.items()}
            self._email_by_soul_lower = new_by_soul
            self._last_stat_sig = sig
            return True
