"""CLI entrypoint `onelife-server` for Phase 2A server runtime."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import anyio

from onelife_server.config import ServerConfig
from onelife_server.observability.logging import configure_logging, get_logger
from onelife_server.runtime import ServerRuntime

_LOG_LEVELS: dict[str, int] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


def _resolve_admin_token(
    parser: argparse.ArgumentParser,
    admin_token: str | None,
    admin_token_file: Path | None,
) -> str:
    if admin_token is not None and admin_token_file is not None:
        parser.error("--admin-token and --admin-token-file are mutually exclusive")
    if admin_token_file is not None:
        try:
            st = admin_token_file.stat()
            if os.name == "posix" and (st.st_mode & 0o077) != 0:
                get_logger("cli").warning(
                    "admin_token_file_permissive_mode",
                    path=str(admin_token_file),
                    mode=oct(st.st_mode & 0o777),
                )
        except OSError:
            pass
        token = admin_token_file.read_text(encoding="utf-8").strip()
        if not token:
            raise ValueError(f"Admin token file {admin_token_file} is empty")
        return token
    if admin_token is not None:
        return admin_token
    return ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OneLife-Next Phase 2A authoritative server")
    parser.add_argument("--world", type=Path, required=True, help="Path to server_world.msgpack")
    parser.add_argument("--db", type=Path, required=True, help="Path to SQLite WAL database")
    parser.add_argument("--ws-host", type=str, default="127.0.0.1")
    parser.add_argument("--ws-port", type=int, default=8005)
    parser.add_argument("--admin-host", type=str, default="127.0.0.1")
    parser.add_argument("--admin-port", type=int, default=8008)
    parser.add_argument("--admin-token", type=str, default=None)
    parser.add_argument(
        "--admin-token-file",
        type=Path,
        default=None,
        help="Path to file containing internal admin token (preferred over --admin-token)",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default="INFO",
        choices=sorted(_LOG_LEVELS.keys()),
        help="Structured logging level",
    )
    parser.add_argument(
        "--data-version",
        type=int,
        default=None,
        help=(
            "Optional expected data_version to enforce against server_world.msgpack "
            "(default: trust bundle header)"
        ),
    )
    parser.add_argument("--tick-hz", type=float, default=20.0)
    parser.add_argument("--seconds-per-year", type=float, default=60.0)
    parser.add_argument("--base-hunger-interval-sec", type=float, default=15.0)
    parser.add_argument("--accounts-tsv", type=Path, default=None)
    parser.add_argument(
        "--require-local-auth",
        action="store_true",
        default=True,
        help="Always enabled: require active email account and matching key",
    )
    args = parser.parse_args(argv)

    configure_logging(level=_LOG_LEVELS[args.log_level])
    log = get_logger("cli")

    try:
        admin_token = _resolve_admin_token(parser, args.admin_token, args.admin_token_file)
        config = ServerConfig(
            server_world_path=args.world,
            db_path=args.db,
            ws_host=args.ws_host,
            ws_port=args.ws_port,
            admin_host=args.admin_host,
            admin_port=args.admin_port,
            admin_token=admin_token,
            expected_data_version=args.data_version,
            tick_hz=args.tick_hz,
            seconds_per_year=args.seconds_per_year,
            base_hunger_interval_sec=args.base_hunger_interval_sec,
            accounts_tsv_path=args.accounts_tsv,
            require_local_auth=True,
        )
        runtime = ServerRuntime(config)
        anyio.run(runtime.run)
        return 0
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError) as exc:
        log.error("cli_startup_or_config_error", error=str(exc))
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        log.error("cli_unhandled_error", error=str(exc), exc_info=True)
        print(f"fatal: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
