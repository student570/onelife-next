"""Strictly isolated dual-cookie HMAC session management (ol_admin_sess vs ol_player_sess)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass

ADMIN_COOKIE_NAME: str = "ol_admin_sess"
PLAYER_COOKIE_NAME: str = "ol_player_sess"
DEFAULT_SESSION_TTL_SEC: int = 86400


@dataclass(frozen=True)
class PortalSession:
    """Verified session claims extracted from an isolated cookie."""

    kind: str  # "admin" | "player"
    subject: str
    exp: int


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


def issue_session_cookie(
    *,
    kind: str,
    subject: str,
    secret: str,
    ttl_sec: int = DEFAULT_SESSION_TTL_SEC,
    now_sec: int | None = None,
) -> tuple[str, str]:
    """Issue a signed Set-Cookie header value with HttpOnly and SameSite=Lax."""
    if kind not in ("admin", "player"):
        raise ValueError(f"Unsupported session kind: {kind!r}")
    cookie_name = ADMIN_COOKIE_NAME if kind == "admin" else PLAYER_COOKIE_NAME
    domain_prefix = b"ol_admin_sess:" if kind == "admin" else b"ol_player_sess:"
    exp = (now_sec if now_sec is not None else int(time.time())) + max(60, ttl_sec)
    payload = json.dumps({"k": kind, "s": subject, "e": exp}, separators=(",", ":")).encode("utf-8")
    payload_b64 = _b64_encode(payload)
    sig = _sign(payload_b64, secret=secret.encode("utf-8"), domain_prefix=domain_prefix)
    token = f"{payload_b64}.{sig}"
    header_val = (
        f"{cookie_name}={token}; HttpOnly; Path=/; SameSite=Lax; Max-Age={max(60, ttl_sec)}"
    )
    return cookie_name, header_val


def clear_session_cookie(kind: str) -> str:
    cookie_name = ADMIN_COOKIE_NAME if kind == "admin" else PLAYER_COOKIE_NAME
    return f"{cookie_name}=; HttpOnly; Path=/; SameSite=Lax; Max-Age=0"


def parse_cookies(cookie_header: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in cookie_header.split(";"):
        stripped = part.strip()
        if "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def verify_session_cookie(
    cookie_header: str,
    *,
    expected_kind: str,
    secret: str,
    now_sec: int | None = None,
) -> PortalSession | None:
    """Verify ONLY the matching cookie name and domain-separated signature."""
    if expected_kind not in ("admin", "player"):
        return None
    cookie_name = ADMIN_COOKIE_NAME if expected_kind == "admin" else PLAYER_COOKIE_NAME
    domain_prefix = b"ol_admin_sess:" if expected_kind == "admin" else b"ol_player_sess:"
    cookies = parse_cookies(cookie_header)
    raw_token = cookies.get(cookie_name, "")
    if "." not in raw_token:
        return None
    payload_b64, provided_sig = raw_token.split(".", 1)
    expected_sig = _sign(payload_b64, secret=secret.encode("utf-8"), domain_prefix=domain_prefix)
    if not hmac.compare_digest(provided_sig, expected_sig):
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
    from typing import cast

    claims = {str(k): v for k, v in cast(dict[object, object], raw_claims).items()}
    if claims.get("k") != expected_kind:
        return None
    subject = claims.get("s")
    exp = claims.get("e")
    if not isinstance(subject, str) or not subject or not isinstance(exp, int):
        return None
    cur_sec = now_sec if now_sec is not None else int(time.time())
    if exp < cur_sec:
        return None
    return PortalSession(kind=expected_kind, subject=subject, exp=exp)
