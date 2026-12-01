"""CLI entrypoint `onelife-portal` for read-only SQLite web portal."""

from __future__ import annotations

import argparse
import signal
from pathlib import Path

import anyio

from onelife_portal.server import WebPortalServer


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="OneLife-Next read-only SQLite web portal and loopback admin proxy"
    )
    parser.add_argument("--db", type=Path, required=True, help="Path to SQLite WAL database")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="HTTP bind host")
    parser.add_argument("--port", type=int, default=8009, help="HTTP bind port")
    parser.add_argument(
        "--admin-port", type=int, default=8008, help="Loopback InternalAdminServer port"
    )
    parser.add_argument("--admin-token", type=str, default="", help="Bearer token for admin API")
    parser.add_argument(
        "--admin-token-file",
        type=Path,
        default=None,
        help="Optional file containing Bearer token for admin API",
    )
    parser.add_argument(
        "--backup-status-path",
        type=Path,
        default=None,
        help="Optional path to R2 backup status JSON file",
    )
    parser.add_argument("--player-session-secret", type=str, default=None)
    parser.add_argument("--admin-session-secret", type=str, default=None)
    return parser


async def _serve_until_signal(portal: WebPortalServer) -> None:
    async with anyio.create_task_group() as tg:
        await tg.start(portal.serve)
        with anyio.open_signal_receiver(signal.SIGTERM, signal.SIGINT) as signals:
            async for _signum in signals:
                tg.cancel_scope.cancel()
                return


def create_portal_from_args(args: argparse.Namespace) -> WebPortalServer:
    admin_token = str(args.admin_token)
    if not admin_token and args.admin_token_file is not None:
        admin_token = Path(args.admin_token_file).read_text(encoding="utf-8").strip()
    return WebPortalServer(
        host=str(args.host),
        port=int(args.port),
        db_path=Path(args.db),
        admin_port=int(args.admin_port),
        admin_token=admin_token,
        player_session_secret=args.player_session_secret,
        admin_session_secret=args.admin_session_secret,
        backup_status_path=args.backup_status_path,
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    portal = create_portal_from_args(args)
    anyio.run(_serve_until_signal, portal)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
