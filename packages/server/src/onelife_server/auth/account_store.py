"""Local account store with 7-column TSV compatibility, admin cap (<=5), and soul_id."""

from __future__ import annotations

import hmac
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from onelife_schema import RoleLevel

MAX_ADMIN_ACCOUNTS: int = 5
_SOUL_ID_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fff-]{2,16}$")


@dataclass
class AccountRecord:
    """In-memory account record aligned with 002.md 7-column accounts.tsv."""

    email: str
    key: str
    role: RoleLevel = RoleLevel.PLAYER
    status: str = "active"  # active | banned | pending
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


def _parse_role(raw: str) -> RoleLevel:
    val = raw.strip().lower()
    if val in ("owner", "superadmin", "admin", "1", "2"):
        return RoleLevel.ADMIN
    return RoleLevel.PLAYER


class AccountStore:
    """Authoritative in-memory account store with optional TSV hot-reload."""

    def __init__(self, tsv_path: Path | None = None, *, require_local_auth: bool = False) -> None:
        self._tsv_path = tsv_path
        self._require_local_auth = require_local_auth
        self._by_email: dict[str, AccountRecord] = {}
        self._email_by_soul_lower: dict[str, str] = {}
        self._last_mtime_ns: int = -1
        self._last_size: int = -1
        if tsv_path is not None and tsv_path.is_file():
            self.reload_if_changed()

    @property
    def require_local_auth(self) -> bool:
        return self._require_local_auth

    def admin_count(self) -> int:
        return sum(1 for acc in self._by_email.values() if acc.role == RoleLevel.ADMIN)

    def get_by_identifier(self, identifier: str) -> AccountRecord | None:
        key = identifier.strip().lower()
        if not key:
            return None
        if key in self._by_email:
            return self._by_email[key]
        email = self._email_by_soul_lower.get(key)
        return self._by_email.get(email) if email is not None else None

    def upsert_account(
        self,
        email: str,
        key: str,
        *,
        role: RoleLevel = RoleLevel.PLAYER,
        status: str = "active",
        soul_id: str | None = None,
        note: str = "",
        created_at_ms: int | None = None,
    ) -> AccountRecord:
        norm_email = email.strip().lower()
        if not norm_email:
            raise ValueError("email cannot be empty")
        existing = self._by_email.get(norm_email)
        was_admin = existing is not None and existing.role == RoleLevel.ADMIN
        will_be_admin = role == RoleLevel.ADMIN
        if will_be_admin and not was_admin and self.admin_count() >= MAX_ADMIN_ACCOUNTS:
            raise ValueError(f"Maximum admin account limit ({MAX_ADMIN_ACCOUNTS}) reached")

        norm_soul: str | None = soul_id.strip() if soul_id and soul_id.strip() else None
        if norm_soul is not None:
            self._validate_soul_id(norm_soul, owner_email=norm_email)

        if existing is not None and existing.soul_id is not None:
            self._email_by_soul_lower.pop(existing.soul_id.lower(), None)

        rec = AccountRecord(
            email=norm_email,
            key=key,
            role=role,
            status=status,
            created_at_ms=created_at_ms if created_at_ms is not None else int(time.time() * 1000),
            note=note,
            soul_id=norm_soul,
        )
        self._by_email[norm_email] = rec
        if norm_soul is not None:
            self._email_by_soul_lower[norm_soul.lower()] = norm_email
        self._save_tsv()
        return rec

    def _validate_soul_id(self, soul_id: str, *, owner_email: str) -> None:
        if not _SOUL_ID_RE.match(soul_id):
            raise ValueError("soul_id must be 2..16 valid characters")
        existing_owner = self._email_by_soul_lower.get(soul_id.lower())
        if existing_owner is not None and existing_owner != owner_email:
            raise ValueError(f"soul_id {soul_id!r} is already bound")

    def bind_soul_id(self, identifier: str, soul_id: str) -> AccountRecord:
        rec = self.get_by_identifier(identifier)
        if rec is None:
            raise KeyError(f"Account not found: {identifier}")
        norm_soul = soul_id.strip()
        self._validate_soul_id(norm_soul, owner_email=rec.email)
        if rec.soul_id is not None:
            self._email_by_soul_lower.pop(rec.soul_id.lower(), None)
        rec.soul_id = norm_soul
        self._email_by_soul_lower[norm_soul.lower()] = rec.email
        self._save_tsv()
        return rec

    def delete_account(self, email: str) -> bool:
        norm_email = email.strip().lower()
        rec = self._by_email.pop(norm_email, None)
        if rec is None:
            return False
        if rec.soul_id is not None:
            self._email_by_soul_lower.pop(rec.soul_id.lower(), None)
        self._save_tsv()
        return True

    def list_accounts(self) -> list[AccountRecord]:
        return [self._by_email[k] for k in sorted(self._by_email)]

    def _save_tsv(self) -> None:
        if self._tsv_path is None:
            return
        lines = ["email\tpure_key\trole\tstatus\tcreated_at\tnote\tsoul_id"]
        for rec in sorted(self._by_email.values(), key=lambda r: r.email):
            lines.append(
                "\t".join(
                    [
                        rec.email,
                        rec.key,
                        str(rec.role),
                        rec.status,
                        str(rec.created_at_ms),
                        rec.note,
                        rec.soul_id or "",
                    ]
                )
            )
        tmp = self._tsv_path.with_suffix(".tsv.tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, self._tsv_path)
        st = self._tsv_path.stat()
        self._last_mtime_ns = st.st_mtime_ns
        self._last_size = st.st_size

    def set_status(self, identifier: str, status: str) -> AccountRecord | None:
        rec = self.get_by_identifier(identifier)
        if rec is None:
            return None
        rec.status = status
        self._save_tsv()
        return rec

    def authenticate(self, identifier: str, key: str) -> AuthDecision:
        self.reload_if_changed()
        rec = self.get_by_identifier(identifier)
        if rec is None:
            if self._require_local_auth:
                return AuthDecision(
                    ok=False, error_code="auth_failed", message="Invalid account or key"
                )
            return AuthDecision(
                ok=True,
                role=RoleLevel.PLAYER,
                soul_id=None,
                canonical_email="",
            )
        if rec.status == "banned":
            return AuthDecision(ok=False, error_code="account_banned", message="Account is banned")
        if rec.status != "active":
            return AuthDecision(
                ok=False, error_code="account_inactive", message="Account is not active"
            )
        if not hmac.compare_digest(rec.key, key):
            return AuthDecision(
                ok=False, error_code="auth_failed", message="Invalid account or key"
            )
        return AuthDecision(
            ok=True,
            role=rec.role,
            soul_id=rec.soul_id,
            canonical_email=rec.email,
        )

    def reload_if_changed(self) -> bool:
        """Hot-reload 7-column accounts.tsv if mtime_ns or size changed."""
        if self._tsv_path is None or not self._tsv_path.is_file():
            return False
        st = self._tsv_path.stat()
        if st.st_mtime_ns == self._last_mtime_ns and st.st_size == self._last_size:
            return False
        lines = self._tsv_path.read_text(encoding="utf-8", errors="replace").splitlines()
        new_by_email: dict[str, AccountRecord] = {}
        new_by_soul: dict[str, str] = {}
        admins = 0
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 4:
                continue
            email = parts[0].strip().lower()
            if not email or email == "email":
                continue
            key = parts[1].strip()
            role = _parse_role(parts[2])
            if role == RoleLevel.ADMIN:
                if admins >= MAX_ADMIN_ACCOUNTS:
                    role = RoleLevel.PLAYER
                else:
                    admins += 1
            status = parts[3].strip().lower() or "active"
            created = int(parts[4]) if len(parts) > 4 and parts[4].strip().isdigit() else 0
            note = parts[5].strip() if len(parts) > 5 else ""
            soul = parts[6].strip() if len(parts) > 6 and parts[6].strip() else None
            if soul is not None and soul.lower() in new_by_soul:
                soul = None
            rec = AccountRecord(email, key, role, status, created, note, soul)
            new_by_email[email] = rec
            if soul is not None:
                new_by_soul[soul.lower()] = email
        self._by_email = new_by_email
        self._email_by_soul_lower = new_by_soul
        self._last_mtime_ns = st.st_mtime_ns
        self._last_size = st.st_size
        return True
