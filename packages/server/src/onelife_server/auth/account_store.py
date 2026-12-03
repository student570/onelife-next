"""Local account store with 7-column TSV compatibility, admin cap (<=5), and soul_id."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from onelife_schema import RoleLevel

from onelife_server.observability.logging import get_logger

MAX_ADMIN_ACCOUNTS: int = 5
VALID_ACCOUNT_STATUSES: frozenset[str] = frozenset({"active", "banned", "pending", "disabled"})
_SOUL_ID_RE = re.compile(r"^[A-Za-z0-9_\u4e00-\u9fff-]{2,16}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_PLACEHOLDER_KEY_PREFIX = "REPLACE_WITH_"
_SCRYPT_PREFIX = "scrypt$"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_DUMMY_KEY = "dummy_constant_time_key_value"
_DUMMY_SCRYPT_SALT = b"onelife_dummy_st"

_log = get_logger("account_store")


def _fsync_dir(dir_path: Path) -> None:
    if os.name != "posix":
        return
    try:
        dir_fd = os.open(str(dir_path), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def hash_account_key(plain_key: str) -> str:
    """Derive a salted scrypt key representation (`scrypt$N$r$p$salt_b64$dk_b64`)."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        plain_key.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    dk_b64 = base64.b64encode(dk).decode("ascii")
    return f"{_SCRYPT_PREFIX}{_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${dk_b64}"


def verify_account_key(stored_key: str, candidate_key: str) -> bool:
    """Verify candidate_key against stored_key (supports scrypt$ hashes and legacy plaintext)."""
    if not stored_key or stored_key.startswith(_PLACEHOLDER_KEY_PREFIX):
        hmac.compare_digest(_DUMMY_KEY, candidate_key)
        return False
    if stored_key.startswith(_SCRYPT_PREFIX):
        parts = stored_key.split("$")
        if len(parts) != 6:
            hmac.compare_digest(_DUMMY_KEY, candidate_key)
            return False
        try:
            n_val = int(parts[1])
            r_val = int(parts[2])
            p_val = int(parts[3])
            salt = base64.b64decode(parts[4].encode("ascii"), validate=True)
            expected_dk = base64.b64decode(parts[5].encode("ascii"), validate=True)
            if (
                n_val < 16
                or n_val > (1 << 18)
                or (n_val & (n_val - 1)) != 0
                or not (1 <= r_val <= 32)
                or not (1 <= p_val <= 16)
                or not salt
                or not (16 <= len(expected_dk) <= 128)
            ):
                raise ValueError("scrypt parameters out of safe bounds")
            actual_dk = hashlib.scrypt(
                candidate_key.encode("utf-8"),
                salt=salt,
                n=n_val,
                r=r_val,
                p=p_val,
                dklen=len(expected_dk),
            )
        except (ValueError, TypeError):
            hmac.compare_digest(_DUMMY_KEY, candidate_key)
            return False
        return hmac.compare_digest(actual_dk, expected_dk)
    return hmac.compare_digest(stored_key, candidate_key)


def _reject_control_chars(field_name: str, value: str) -> None:
    if _CONTROL_CHARS_RE.search(value):
        raise ValueError(f"{field_name} contains forbidden control characters")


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


def _parse_role(raw: str) -> RoleLevel:
    val = raw.strip().lower()
    if val in ("owner", "superadmin", "admin", "1", "2"):
        return RoleLevel.ADMIN
    return RoleLevel.PLAYER


class AccountStore:
    """Authoritative in-memory account store with optional TSV hot-reload."""

    def __init__(
        self,
        tsv_path: Path | None = None,
        *,
        require_local_auth: bool = False,
        hash_keys: bool = False,
    ) -> None:
        self._tsv_path = tsv_path
        self._require_local_auth = require_local_auth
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

    def get_by_identifier(self, identifier: str) -> AccountRecord | None:
        with self._lock:
            self.reload_if_changed()
            return self._get_by_identifier_unlocked(identifier)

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
        create_only: bool = False,
    ) -> AccountRecord:
        with self._lock:
            self.reload_if_changed()
            norm_email = email.strip().lower()
            if not norm_email:
                raise ValueError("email cannot be empty")
            _reject_control_chars("email", norm_email)
            if not key or key.startswith(_PLACEHOLDER_KEY_PREFIX):
                raise ValueError("invalid or placeholder account key")
            _reject_control_chars("key", key)
            norm_status = status.strip().lower()
            if norm_status not in VALID_ACCOUNT_STATUSES:
                raise ValueError(f"invalid account status: {status!r}")
            _reject_control_chars("note", note)

            existing = self._by_email.get(norm_email)
            if create_only and existing is not None:
                raise AccountExistsError("account_already_exists")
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

            stored_key = (
                hash_account_key(key)
                if self._hash_keys and not key.startswith(_SCRYPT_PREFIX)
                else key
            )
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

    def _validate_soul_id(self, soul_id: str, *, owner_email: str) -> None:
        if not _SOUL_ID_RE.match(soul_id):
            raise ValueError("soul_id must be 2..16 valid characters")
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
        lines = ["email\tpure_key\trole\tstatus\tcreated_at\tnote\tsoul_id"]
        for rec in sorted(self._by_email.values(), key=lambda r: r.email):
            fields = [
                rec.email,
                rec.key,
                str(rec.role),
                rec.status,
                str(rec.created_at_ms),
                rec.note,
                rec.soul_id or "",
            ]
            for idx, val in enumerate(fields):
                if _CONTROL_CHARS_RE.search(val):
                    raise ValueError(f"TSV field {idx} contains forbidden control characters")
            lines.append("\t".join(fields))

        payload = ("\n".join(lines) + "\n").encode("utf-8")
        self._tsv_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._tsv_path.parent),
            prefix=f".{self._tsv_path.name}.",
            suffix=".tmp",
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                try:
                    if hasattr(os, "fchmod"):
                        os.fchmod(fh.fileno(), 0o600)
                    else:
                        os.chmod(tmp_path, 0o600)
                except OSError:
                    pass
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self._tsv_path)
            _fsync_dir(self._tsv_path.parent)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        st = self._tsv_path.stat()
        self._last_stat_sig = (st.st_ino, st.st_mtime_ns, st.st_size)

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
        with self._lock:
            self.reload_if_changed()
            rec = self._get_by_identifier_unlocked(identifier)
            if rec is None:
                use_scrypt_dummy = self._hash_keys or any(
                    a.key.startswith(_SCRYPT_PREFIX) for a in self._by_email.values()
                )
                rec_snapshot: tuple[str, str, RoleLevel, str, str | None] | None = None
            else:
                use_scrypt_dummy = False
                rec_snapshot = (rec.email, rec.key, rec.role, rec.status, rec.soul_id)

        if rec_snapshot is None:
            if use_scrypt_dummy:
                hashlib.scrypt(
                    key.encode("utf-8"),
                    salt=_DUMMY_SCRYPT_SALT,
                    n=_SCRYPT_N,
                    r=_SCRYPT_R,
                    p=_SCRYPT_P,
                    dklen=_SCRYPT_DKLEN,
                )
            else:
                hmac.compare_digest(_DUMMY_KEY, key)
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
            new_by_email: dict[str, AccountRecord] = {}
            new_by_soul: dict[str, str] = {}
            admins = 0
            for line_no, line in enumerate(lines, start=1):
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) < 4:
                    _log.warning("accounts_tsv_malformed_line", line_no=line_no, cols=len(parts))
                    continue
                email = parts[0].strip().lower()
                if not email or email == "email":
                    continue
                prev_rec = new_by_email.pop(email, None)
                if prev_rec is not None:
                    _log.warning("accounts_tsv_duplicate_email", line_no=line_no, email=email)
                    if prev_rec.role == RoleLevel.ADMIN:
                        admins = max(0, admins - 1)
                    if prev_rec.soul_id is not None:
                        new_by_soul.pop(prev_rec.soul_id.lower(), None)
                key = parts[1].strip()
                role = _parse_role(parts[2])
                if role == RoleLevel.ADMIN:
                    if admins >= MAX_ADMIN_ACCOUNTS:
                        _log.warning(
                            "accounts_tsv_admin_cap_exceeded",
                            line_no=line_no,
                            email=email,
                            max_admins=MAX_ADMIN_ACCOUNTS,
                        )
                        role = RoleLevel.PLAYER
                    else:
                        admins += 1
                status = parts[3].strip().lower() or "active"
                if status not in VALID_ACCOUNT_STATUSES:
                    _log.warning(
                        "accounts_tsv_invalid_status",
                        line_no=line_no,
                        email=email,
                        status=status,
                    )
                    status = "disabled"
                created = int(parts[4]) if len(parts) > 4 and parts[4].strip().isdigit() else 0
                note = parts[5].strip() if len(parts) > 5 else ""
                soul = parts[6].strip() if len(parts) > 6 and parts[6].strip() else None
                if soul is not None:
                    if not _SOUL_ID_RE.match(soul):
                        _log.warning(
                            "accounts_tsv_invalid_soul_id",
                            line_no=line_no,
                            email=email,
                            soul_id=soul,
                        )
                        soul = None
                    elif soul.lower() in new_by_soul:
                        _log.warning(
                            "accounts_tsv_duplicate_soul_id",
                            line_no=line_no,
                            email=email,
                            soul_id=soul,
                        )
                        soul = None
                rec = AccountRecord(email, key, role, status, created, note, soul)
                new_by_email[email] = rec
                if soul is not None:
                    new_by_soul[soul.lower()] = email
            self._by_email = new_by_email
            self._email_by_soul_lower = new_by_soul
            self._last_stat_sig = sig
            return True
