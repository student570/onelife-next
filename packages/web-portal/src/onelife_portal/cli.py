"""CLI entrypoint `onelife-portal` for read-only SQLite web portal."""

from __future__ import annotations

import argparse
import os
import signal
import sys
from pathlib import Path

import anyio

from onelife_portal.server import WebPortalServer

_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost"})


def _read_secret(
    direct: str | None,
    file_path: Path | None,
    env_name: str,
) -> str | None:
    if direct is not None and direct.strip():
        return direct.strip()
    if file_path is not None:
        val = Path(file_path).read_text(encoding="utf-8").strip()
        if val:
            return val
    env_val = os.environ.get(env_name, "").strip()
    return env_val or None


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
        help="Shared internal token (X-Internal-Token) for loopback InternalAdminServer "
        "(or set ONELIFE_ADMIN_TOKEN)",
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
        help="HMAC secret for player sessions (or set ONELIFE_PLAYER_SESSION_SECRET)",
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
        help="HMAC secret for admin sessions (or set ONELIFE_ADMIN_SESSION_SECRET)",
    )
    parser.add_argument(
        "--admin-session-secret-file",
        type=Path,
        default=None,
        help="Optional file containing admin session HMAC secret",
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
        help="Trust CF-Connecting-IP / X-Forwarded-For from loopback reverse proxies",
    )
    return parser


async def _serve_until_signal(portal: WebPortalServer) -> None:
    async with anyio.create_task_group() as tg:
        await tg.start(portal.serve)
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
        "ONELIFE_ADMIN_TOKEN",
    )
    if not admin_token:
        raise ValueError(
            "Missing internal admin token: provide --admin-token, --admin-token-file, "
            "or ONELIFE_ADMIN_TOKEN"
        )

    player_secret = _read_secret(
        args.player_session_secret,
        getattr(args, "player_session_secret_file", None),
        "ONELIFE_PLAYER_SESSION_SECRET",
    )
    admin_secret = _read_secret(
        args.admin_session_secret,
        getattr(args, "admin_session_secret_file", None),
        "ONELIFE_ADMIN_SESSION_SECRET",
    )
    secure_cookies = bool(getattr(args, "secure_cookies", False)) or (
        os.environ.get("ONELIFE_SECURE_COOKIES", "").strip().lower() in ("1", "true", "yes")
    )

    host = str(args.host).strip()
    if host.lower() not in _LOOPBACK_HOSTS:
        print(
            f"[WARNING] Binding web portal to non-loopback host {host!r}; "
            "deploy behind a TLS reverse proxy and enable --secure-cookies.",
            file=sys.stderr,
        )

    return WebPortalServer(
        host=host,
        port=port,
        db_path=Path(args.db),
        admin_port=admin_port,
        admin_token=admin_token,
        player_session_secret=player_secret,
        admin_session_secret=admin_secret,
        backup_status_path=args.backup_status_path,
        secure_cookies=secure_cookies,
        trust_proxy_headers=bool(getattr(args, "trust_proxy_headers", False)),
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        portal = create_portal_from_args(args)
    except (ValueError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    try:
        anyio.run(_serve_until_signal, portal)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
