"""Cryptographic key hashing, verification, and validation helpers for local accounts."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path

from onelife_schema import RoleLevel

MAX_ADMIN_ACCOUNTS: int = 5
MAX_EMAIL_LEN: int = 254
VALID_ACCOUNT_STATUSES: frozenset[str] = frozenset({"active", "banned", "pending", "disabled"})
EMAIL_ERROR_MSG: str = "请输入有效的邮箱地址"
EMPTY_KEY_ERROR_MSG: str = "请输入账号密钥"
SOUL_ID_ERROR_MSG: str = "灵魂名称必须为 2～4 个简体汉字"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SOUL_ID_RE = re.compile(r"^[\u4e00-\u9fff]{2,4}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_PLACEHOLDER_KEY_PREFIX = "REPLACE_WITH_"
_SCRYPT_PREFIX = "scrypt$"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_DUMMY_KEY = "dummy_constant_time_key_value"
_DUMMY_SCRYPT_SALT = b"onelife_dummy_st"


def is_valid_email(value: str) -> bool:
    """Return True if value is a well-formed email without whitespace or control chars."""
    if not value or len(value) > MAX_EMAIL_LEN or _CONTROL_CHARS_RE.search(value):
        return False
    if value != value.strip() or not _EMAIL_RE.match(value):
        return False
    local, domain = value.rsplit("@", 1)
    if not local or len(local) > 64 or "@" in local:
        return False
    return not (domain.startswith(".") or domain.endswith(".") or ".." in domain)


def is_valid_soul_id(value: str) -> bool:
    """Return True iff value is 2..4 simplified Chinese characters (CJK Unified + GB2312)."""
    if not _SOUL_ID_RE.match(value):
        return False
    try:
        value.encode("gb2312")
    except UnicodeEncodeError:
        return False
    return True


def fsync_dir(dir_path: Path) -> None:
    """Best-effort POSIX directory fsync for durable atomic file replacement."""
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


def const_time_eq(a: str, b: str) -> bool:
    """Constant-time UTF-8 string comparison."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def run_dummy_scrypt(candidate_key: str) -> None:
    """Run a fixed-parameter scrypt derivation to equalize timing on failure paths."""
    hashlib.scrypt(
        candidate_key.encode("utf-8"),
        salt=_DUMMY_SCRYPT_SALT,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )


def verify_account_key(stored_key: str, candidate_key: str) -> bool:
    """Verify candidate_key against stored_key (supports scrypt$ hashes and legacy plaintext)."""
    if not stored_key or stored_key.startswith(_PLACEHOLDER_KEY_PREFIX):
        run_dummy_scrypt(candidate_key)
        const_time_eq(_DUMMY_KEY, candidate_key)
        return False
    if stored_key.startswith(_SCRYPT_PREFIX):
        parts = stored_key.split("$")
        if len(parts) != 6:
            run_dummy_scrypt(candidate_key)
            const_time_eq(_DUMMY_KEY, candidate_key)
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
            run_dummy_scrypt(candidate_key)
            const_time_eq(_DUMMY_KEY, candidate_key)
            return False
        return hmac.compare_digest(actual_dk, expected_dk)
    run_dummy_scrypt(candidate_key)
    return const_time_eq(stored_key, candidate_key)


def reject_control_chars(field_name: str, value: str) -> None:
    """Reject ASCII control characters in TSV-persisted account fields."""
    if _CONTROL_CHARS_RE.search(value):
        raise ValueError(f"{field_name} contains forbidden control characters")


def parse_role(raw: str) -> RoleLevel:
    """Normalize raw role strings from accounts.tsv into RoleLevel."""
    val = raw.strip().lower()
    if val in ("owner", "superadmin", "admin", "1", "2"):
        return RoleLevel.ADMIN
    return RoleLevel.PLAYER
