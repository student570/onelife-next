"""Server configuration, loopback validation, and ServerWorldBundle loader."""

from __future__ import annotations

from pathlib import Path

import msgspec
from onelife_schema import PROTOCOL_VERSION, ServerWorldBundle, decode_server_world

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1"})
MAX_WS_MESSAGE_CAP_BYTES: int = 65536


def validate_loopback_host(host: str) -> str:
    """Enforce that internal admin server binds ONLY to loopback (127.0.0.1 or ::1)."""
    if host not in LOOPBACK_HOSTS:
        raise ValueError(
            f"Internal admin host {host!r} rejected: must be loopback ('127.0.0.1' or '::1')"
        )
    return host


class ServerConfig(msgspec.Struct, frozen=True):
    """Validated immutable configuration for Phase 2A server runtime."""

    server_world_path: Path
    db_path: Path
    ws_host: str = "127.0.0.1"
    ws_port: int = 8005
    admin_host: str = "127.0.0.1"
    admin_port: int = 8008
    admin_token: str = ""
    expected_protocol_version: int = PROTOCOL_VERSION
    expected_data_version: int = 441
    tick_hz: float = 20.0
    max_connections: int = 128
    handshake_timeout_sec: float = 5.0
    max_ws_message_bytes: int = MAX_WS_MESSAGE_CAP_BYTES
    outbound_queue_size: int = 64
    append_queue_capacity: int = 4096
    append_high_watermark: int = 3584
    writer_flush_interval_sec: float = 0.2
    checkpoint_every_batches: int = 25
    seconds_per_year: float = 60.0
    base_hunger_interval_sec: float = 15.0
    accounts_tsv_path: Path | None = None
    require_local_auth: bool = False

    def __post_init__(self) -> None:
        validate_loopback_host(self.admin_host)
        if not (1 <= self.max_ws_message_bytes <= MAX_WS_MESSAGE_CAP_BYTES):
            raise ValueError(
                f"max_ws_message_bytes={self.max_ws_message_bytes} must be in 1..65536"
            )
        if self.tick_hz <= 0.0:
            raise ValueError("tick_hz must be > 0")
        if self.max_connections <= 0:
            raise ValueError("max_connections must be > 0")
        if self.outbound_queue_size <= 0:
            raise ValueError("outbound_queue_size must be > 0")
        if not (1 <= self.append_high_watermark <= self.append_queue_capacity):
            raise ValueError("append_high_watermark must be in 1..append_queue_capacity")


def load_server_world_bundle(config: ServerConfig) -> ServerWorldBundle:
    """Load and strictly validate server_world.msgpack version headers."""
    raw = config.server_world_path.read_bytes()
    return decode_server_world(raw, expected_data_version=config.expected_data_version)
