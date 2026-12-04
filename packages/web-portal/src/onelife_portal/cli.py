"""CLI entrypoint `onelife-portal` for read-only SQLite web portal."""

from __future__ import annotations

import argparse
import logging
import math
import signal
import sys
from pathlib import Path
from typing import cast

import anyio
import msgspec

from onelife_portal.server import WebPortalServer

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})
_LOG_LEVEL_CHOICES: tuple[str, ...] = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

logger = logging.getLogger(__name__)


def _configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logging.getLogger().setLevel(level)


def _read_secret(
    direct: str | None,
    file_path: Path | None,
) -> str | None:
    if direct is not None and direct.strip():
        return direct.strip()
    if file_path is not None:
        val = Path(file_path).read_text(encoding="utf-8").strip()
        if val:
            return val
    return None


def _parse_activation_token_pair(raw: str, *, allow_tab: bool = False) -> tuple[str, str]:
    sep = "=" if "=" in raw else ("\t" if allow_tab and "\t" in raw else "")
    if not sep:
        raise ValueError(f"Invalid activation token entry (expected TOKEN=EMAIL): {raw!r}")
    token_part, email_part = raw.split(sep, 1)
    token = token_part.strip()
    email = email_part.strip()
    if not token or not email:
        raise ValueError(f"Activation token and email must be non-empty: {raw!r}")
    return token, email


def _load_activation_tokens(
    direct_pairs: list[str] | None,
    file_path: Path | None,
) -> dict[str, str]:
    tokens: dict[str, str] = {}
    if file_path is not None:
        raw_text = Path(file_path).read_text(encoding="utf-8").strip()
        if raw_text:
            if raw_text.startswith("{"):
                try:
                    decoded: object = msgspec.json.decode(raw_text.encode("utf-8"))
                except msgspec.DecodeError as exc:
                    raise ValueError(f"Invalid JSON in activation tokens file: {exc}") from exc
                if not isinstance(decoded, dict):
                    raise ValueError("Activation tokens JSON file must be an object mapping")
                raw_map = cast(dict[object, object], decoded)
                for k, v in raw_map.items():
                    if not isinstance(k, str) or not isinstance(v, str):
                        raise ValueError("Activation tokens JSON keys and values must be strings")
                    tok = k.strip()
                    email = v.strip()
                    if not tok or not email:
                        raise ValueError("Activation token and email must be non-empty")
                    tokens[tok] = email
            else:
                for line in raw_text.splitlines():
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#"):
                        continue
                    tok, email = _parse_activation_token_pair(stripped, allow_tab=True)
                    tokens[tok] = email
    for raw_pair in direct_pairs or []:
        tok, email = _parse_activation_token_pair(raw_pair, allow_tab=False)
        tokens[tok] = email
    return tokens


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OneLife-Next read-only SQLite web portal and loopback admin proxy"
    )
    parser.add_argument("--db", type=Path, required=True, help="Path to SQLite WAL database")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="HTTP bind host")
    parser.add_argument("--port", type=int, default=8009, help="HTTP bind port (0..65535)")
    parser.add_argument(
        "--admin-port",
        type=int,
        default=8008,
        help="Loopback InternalAdminServer port (1..65535)",
    )
    parser.add_argument(
        "--admin-token",
        type=str,
        default="",
        help="Shared internal token (X-Internal-Token) for loopback InternalAdminServer ",
    )
    parser.add_argument(
        "--admin-token-file",
        type=Path,
        default=None,
        help="Optional file containing shared internal token (X-Internal-Token) for admin API",
    )
    parser.add_argument(
        "--backup-status-path",
        type=Path,
        default=None,
        help="Optional path to R2 backup status JSON file",
    )
    parser.add_argument(
        "--player-session-secret",
        type=str,
        default=None,
        help="HMAC secret for player sessions",
    )
    parser.add_argument(
        "--player-session-secret-file",
        type=Path,
        default=None,
        help="Optional file containing player session HMAC secret",
    )
    parser.add_argument(
        "--admin-session-secret",
        type=str,
        default=None,
        help="HMAC secret for admin sessions",
    )
    parser.add_argument(
        "--admin-session-secret-file",
        type=Path,
        default=None,
        help="Optional file containing admin session HMAC secret",
    )
    parser.add_argument(
        "--activation-token",
        action="append",
        default=[],
        metavar="TOKEN=EMAIL",
        help="One-time activation token mapping in TOKEN=EMAIL format (repeatable)",
    )
    parser.add_argument(
        "--activation-tokens-file",
        type=Path,
        default=None,
        help="Optional JSON ({token: email}) or TOKEN=EMAIL file containing activation tokens",
    )
    parser.add_argument(
        "--activation-token-ttl",
        type=float,
        default=3600.0,
        help="Activation token TTL in seconds (must be > 0, default: 3600)",
    )
    parser.add_argument(
        "--secure-cookies",
        action="store_true",
        default=False,
        help="Set Secure flag on session cookies (recommended behind HTTPS reverse proxy)",
    )
    parser.add_argument(
        "--trust-proxy-headers",
        action="store_true",
        default=False,
        help="Trust X-Forwarded-For from loopback reverse proxies",
    )
    parser.add_argument(
        "--trust-cloudflare",
        action="store_true",
        default=False,
        help="Trust CF-Connecting-IP from Cloudflare proxies (requires --trust-proxy-headers)",
    )
    parser.add_argument(
        "--log-level",
        type=str.upper,
        default="INFO",
        choices=_LOG_LEVEL_CHOICES,
        help="Logging verbosity level (default: INFO)",
    )
    return parser


async def _serve_until_signal(portal: WebPortalServer) -> None:
    async with anyio.create_task_group() as tg:
        bound_port = await tg.start(portal.serve)
        logger.info("onelife-portal listening on %s:%s", portal.host, bound_port)
        try:
            with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
                async for _signum in signals:
                    tg.cancel_scope.cancel()
                    return
        except NotImplementedError:
            await anyio.sleep_forever()


def create_portal_from_args(args: argparse.Namespace) -> WebPortalServer:
    port = int(args.port)
    admin_port = int(args.admin_port)
    if not (0 <= port <= 65535):
        raise ValueError(f"--port must be in 0..65535, got {port}")
    if not (1 <= admin_port <= 65535):
        raise ValueError(f"--admin-port must be in 1..65535, got {admin_port}")

    admin_token = _read_secret(
        str(args.admin_token) if args.admin_token else None,
        args.admin_token_file,
    )
    if not admin_token:
        raise ValueError(
            "Missing internal admin token: provide --admin-token or --admin-token-file"
        )

    player_secret = _read_secret(
        args.player_session_secret,
        getattr(args, "player_session_secret_file", None),
    )
    admin_secret = _read_secret(
        args.admin_session_secret,
        getattr(args, "admin_session_secret_file", None),
    )
    activation_tokens = _load_activation_tokens(
        getattr(args, "activation_token", None),
        getattr(args, "activation_tokens_file", None),
    )
    activation_token_ttl = float(getattr(args, "activation_token_ttl", 3600.0))
    if not math.isfinite(activation_token_ttl) or activation_token_ttl <= 0.0:
        raise ValueError(
            f"--activation-token-ttl must be a finite number > 0, got {activation_token_ttl}"
        )
    secure_cookies = bool(getattr(args, "secure_cookies", False))

    host = str(args.host).strip()
    if host.lower() not in _LOOPBACK_HOSTS:
        logger.warning(
            "Binding web portal to non-loopback host %r; "
            "deploy behind a TLS reverse proxy and enable --secure-cookies.",
            host,
        )

    return WebPortalServer(
        host=host,
        port=port,
        db_path=Path(args.db),
        admin_port=admin_port,
        admin_token=admin_token,
        player_session_secret=player_secret,
        admin_session_secret=admin_secret,
        activation_tokens=activation_tokens or None,
        activation_token_ttl_sec=activation_token_ttl,
        backup_status_path=args.backup_status_path,
        secure_cookies=secure_cookies,
        trust_proxy_headers=bool(getattr(args, "trust_proxy_headers", False)),
        trust_cloudflare=bool(getattr(args, "trust_cloudflare", False)),
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _configure_logging(str(getattr(args, "log_level", "INFO")))
    try:
        portal = create_portal_from_args(args)
    except (ValueError, OSError) as exc:
        logger.error("Failed to initialize web portal: %s", exc)
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    try:
        anyio.run(_serve_until_signal, portal)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
