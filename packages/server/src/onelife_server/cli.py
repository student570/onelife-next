"""CLI entrypoint `onelife-server` for Phase 2A server runtime."""

from __future__ import annotations

import argparse
from pathlib import Path

import anyio

from onelife_server.config import ServerConfig
from onelife_server.observability.logging import configure_logging
from onelife_server.runtime import ServerRuntime


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OneLife-Next Phase 2A authoritative server")
    parser.add_argument("--world", type=Path, required=True, help="Path to server_world.msgpack")
    parser.add_argument("--db", type=Path, required=True, help="Path to SQLite WAL database")
    parser.add_argument("--ws-host", type=str, default="127.0.0.1")
    parser.add_argument("--ws-port", type=int, default=8005)
    parser.add_argument("--admin-host", type=str, default="127.0.0.1")
    parser.add_argument("--admin-port", type=int, default=8008)
    parser.add_argument("--admin-token", type=str, default="")
    parser.add_argument("--data-version", type=int, default=441)
    parser.add_argument("--tick-hz", type=float, default=20.0)
    parser.add_argument("--seconds-per-year", type=float, default=60.0)
    parser.add_argument("--base-hunger-interval-sec", type=float, default=15.0)
    parser.add_argument("--accounts-tsv", type=Path, default=None)
    parser.add_argument(
        "--require-local-auth",
        action="store_true",
        help="Require active account and matching key in accounts.tsv",
    )
    args = parser.parse_args(argv)

    configure_logging()
    config = ServerConfig(
        server_world_path=args.world,
        db_path=args.db,
        ws_host=args.ws_host,
        ws_port=args.ws_port,
        admin_host=args.admin_host,
        admin_port=args.admin_port,
        admin_token=args.admin_token,
        expected_data_version=args.data_version,
        tick_hz=args.tick_hz,
        seconds_per_year=args.seconds_per_year,
        base_hunger_interval_sec=args.base_hunger_interval_sec,
        accounts_tsv_path=args.accounts_tsv,
        require_local_auth=args.require_local_auth,
    )
    runtime = ServerRuntime(config)
    anyio.run(runtime.run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
