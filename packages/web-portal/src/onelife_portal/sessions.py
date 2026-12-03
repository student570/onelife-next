"""Strictly isolated dual-cookie HMAC session management (ol_admin_sess vs ol_player_sess)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import cast

ADMIN_COOKIE_NAME: str = "ol_admin_sess"
PLAYER_COOKIE_NAME: str = "ol_player_sess"
DEFAULT_SESSION_TTL_SEC: int = 86400
DEFAULT_ADMIN_SESSION_TTL_SEC: int = 7200


@dataclass(frozen=True)
class PortalSession:
    """Verified session claims extracted from an isolated cookie."""

    kind: str  # "admin" | "player"
    subject: str
    exp: int
    jti: str = ""
    iat: int = 0
    version: int = 0


def _b64_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64_decode(txt: str) -> bytes | None:
    try:
        pad = "=" * (-len(txt) % 4)
        return base64.urlsafe_b64decode((txt + pad).encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return None


def _sign(payload_b64: str, *, secret: bytes, domain_prefix: bytes) -> str:
    mac = hmac.new(secret, domain_prefix + payload_b64.encode("ascii"), hashlib.sha256).digest()
    return _b64_encode(mac)


def _same_site_for_kind(kind: str) -> str:
    return "Strict" if kind == "admin" else "Lax"


def issue_session_cookie(
    *,
    kind: str,
    subject: str,
    secret: str,
    ttl_sec: int | None = None,
    now_sec: int | None = None,
    secure: bool = False,
    version: int = 0,
) -> tuple[str, str]:
    """Issue a signed Set-Cookie header value with HttpOnly, SameSite, and optional Secure."""
    if kind not in ("admin", "player"):
        raise ValueError(f"Unsupported session kind: {kind!r}")
    if isinstance(ttl_sec, bool):
        raise ValueError("ttl_sec must be an int, not bool")
    if isinstance(now_sec, bool):
        raise ValueError("now_sec must be an int, not bool")
    if isinstance(version, bool) or version < 0:
        raise ValueError("version must be a non-negative int")
    effective_ttl = max(
        60,
        ttl_sec
        if ttl_sec is not None
        else (DEFAULT_ADMIN_SESSION_TTL_SEC if kind == "admin" else DEFAULT_SESSION_TTL_SEC),
    )
    cookie_name = ADMIN_COOKIE_NAME if kind == "admin" else PLAYER_COOKIE_NAME
    domain_prefix = b"ol_admin_sess:" if kind == "admin" else b"ol_player_sess:"
    iat = now_sec if now_sec is not None else int(time.time())
    exp = iat + effective_ttl
    jti = secrets.token_urlsafe(16)
    payload = json.dumps(
        {"k": kind, "s": subject, "e": exp, "i": iat, "j": jti, "v": version},
        separators=(",", ":"),
    ).encode("utf-8")
    payload_b64 = _b64_encode(payload)
    sig = _sign(payload_b64, secret=secret.encode("utf-8"), domain_prefix=domain_prefix)
    token = f"{payload_b64}.{sig}"
    same_site = _same_site_for_kind(kind)
    secure_attr = "; Secure" if secure else ""
    header_val = (
        f"{cookie_name}={token}; HttpOnly; Path=/; "
        f"SameSite={same_site}; Max-Age={effective_ttl}{secure_attr}"
    )
    return cookie_name, header_val


def clear_session_cookie(kind: str, *, secure: bool = False) -> str:
    """Return a Set-Cookie header that clears the specified session cookie."""
    if kind not in ("admin", "player"):
        raise ValueError(f"Unsupported session kind: {kind!r}")
    cookie_name = ADMIN_COOKIE_NAME if kind == "admin" else PLAYER_COOKIE_NAME
    same_site = _same_site_for_kind(kind)
    secure_attr = "; Secure" if secure else ""
    return f"{cookie_name}=; HttpOnly; Path=/; SameSite={same_site}; Max-Age=0{secure_attr}"


def parse_cookies(cookie_header: str) -> dict[str, str]:
    """Parse Cookie header keeping only the first occurrence of each cookie name."""
    out: dict[str, str] = {}
    for part in cookie_header.split(";"):
        stripped = part.strip()
        if "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        name = k.strip()
        if name and name not in out:
            out[name] = v.strip()
    return out


def verify_session_cookie(
    cookie_header: str,
    *,
    expected_kind: str,
    secret: str,
    now_sec: int | None = None,
    revoked_jtis: Collection[str] | None = None,
    subject_min_versions: Mapping[str, int] | None = None,
) -> PortalSession | None:
    """Verify ONLY the matching cookie name, domain-separated signature, expiry, and revocation."""
    if expected_kind not in ("admin", "player"):
        return None
    if isinstance(now_sec, bool):
        return None
    cookie_name = ADMIN_COOKIE_NAME if expected_kind == "admin" else PLAYER_COOKIE_NAME
    domain_prefix = b"ol_admin_sess:" if expected_kind == "admin" else b"ol_player_sess:"
    cookies = parse_cookies(cookie_header)
    raw_token = cookies.get(cookie_name, "")
    if "." not in raw_token:
        return None
    payload_b64, provided_sig = raw_token.split(".", 1)
    if not payload_b64.isascii() or not provided_sig.isascii():
        return None
    expected_sig = _sign(payload_b64, secret=secret.encode("utf-8"), domain_prefix=domain_prefix)
    if not hmac.compare_digest(provided_sig.encode("utf-8"), expected_sig.encode("utf-8")):
        return None
    raw_json = _b64_decode(payload_b64)
    if raw_json is None:
        return None
    try:
        raw_claims: object = json.loads(raw_json.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(raw_claims, dict):
        return None

    claims = {str(k): v for k, v in cast(dict[object, object], raw_claims).items()}
    if claims.get("k") != expected_kind:
        return None
    subject = claims.get("s")
    exp = claims.get("e")
    if (
        not isinstance(subject, str)
        or not subject
        or not isinstance(exp, int)
        or isinstance(exp, bool)
    ):
        return None
    cur_sec = now_sec if now_sec is not None else int(time.time())
    if exp <= cur_sec:
        return None

    raw_jti = claims.get("j", "")
    if not isinstance(raw_jti, str):
        return None
    if revoked_jtis is not None and raw_jti and raw_jti in revoked_jtis:
        return None

    raw_iat = claims.get("i", 0)
    if not isinstance(raw_iat, int) or isinstance(raw_iat, bool):
        return None

    raw_ver = claims.get("v", 0)
    if not isinstance(raw_ver, int) or isinstance(raw_ver, bool) or raw_ver < 0:
        return None
    if subject_min_versions is not None:
        min_ver = subject_min_versions.get(subject.strip().lower(), 0)
        if raw_ver < min_ver:
            return None

    return PortalSession(
        kind=expected_kind,
        subject=subject,
        exp=exp,
        jti=raw_jti,
        iat=raw_iat,
        version=raw_ver,
    )
