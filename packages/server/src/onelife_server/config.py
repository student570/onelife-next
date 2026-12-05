"""Server configuration, loopback validation, and ServerWorldBundle loader."""

from __future__ import annotations

import ipaddress
import math
from pathlib import Path

import msgspec
from onelife_schema import PROTOCOL_VERSION, ServerWorldBundle, decode_server_world

LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1"})
MAX_WS_MESSAGE_CAP_BYTES: int = 65536


def validate_loopback_host(host: str) -> str:
    """Enforce that internal admin server binds ONLY to a loopback IP address."""
    try:
        addr = ipaddress.ip_address(host)
    except ValueError as exc:
        raise ValueError(
            f"Internal admin host {host!r} rejected: must be a loopback IP ('127.0.0.1' or '::1')"
        ) from exc
    is_loopback = addr.is_loopback or (
        isinstance(addr, ipaddress.IPv6Address)
        and addr.ipv4_mapped is not None
        and addr.ipv4_mapped.is_loopback
    )
    if not is_loopback:
        raise ValueError(
            f"Internal admin host {host!r} rejected: must be a loopback IP ('127.0.0.1' or '::1')"
        )
    return host


def _validate_finite_positive(name: str, value: float) -> None:
    if not (math.isfinite(value) and value > 0.0):
        raise ValueError(f"{name}={value!r} must be a finite positive number")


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
    expected_data_version: int | None = None
    tick_hz: float = 20.0
    max_connections: int = 128
    handshake_timeout_sec: float = 5.0
    max_ws_message_bytes: int = MAX_WS_MESSAGE_CAP_BYTES
    outbound_queue_size: int = 256
    append_queue_capacity: int = 4096
    append_high_watermark: int = 3584
    writer_flush_interval_sec: float = 0.2
    checkpoint_every_batches: int = 25
    seconds_per_year: float = 60.0
    base_hunger_interval_sec: float = 15.0
    accounts_tsv_path: Path | None = None
    require_local_auth: bool = False
    eager_load_chunks: bool = False
    reconnect_grace_ms: int = 30_000
    idle_timeout_sec: float = 60.0
    allowed_origins: tuple[str, ...] = ()
    allowed_paths: tuple[str, ...] = ()
    max_tutorial_engines: int = 16

    def __post_init__(self) -> None:
        if not self.ws_host or not self.ws_host.strip():
            raise ValueError("ws_host must be non-empty")
        validate_loopback_host(self.admin_host)
        if not (0 <= self.ws_port <= 65535):
            raise ValueError(f"ws_port={self.ws_port} must be in 0..65535")
        if not (0 <= self.admin_port <= 65535):
            raise ValueError(f"admin_port={self.admin_port} must be in 0..65535")
        if self.ws_port != 0 and self.ws_port == self.admin_port:
            raise ValueError(f"ws_port and admin_port cannot be identical ({self.ws_port})")
        if not (1 <= self.max_ws_message_bytes <= MAX_WS_MESSAGE_CAP_BYTES):
            raise ValueError(
                f"max_ws_message_bytes={self.max_ws_message_bytes} must be in 1..65536"
            )
        _validate_finite_positive("tick_hz", self.tick_hz)
        _validate_finite_positive("handshake_timeout_sec", self.handshake_timeout_sec)
        _validate_finite_positive("writer_flush_interval_sec", self.writer_flush_interval_sec)
        _validate_finite_positive("seconds_per_year", self.seconds_per_year)
        _validate_finite_positive("base_hunger_interval_sec", self.base_hunger_interval_sec)
        _validate_finite_positive("idle_timeout_sec", self.idle_timeout_sec)
        if self.max_connections <= 0:
            raise ValueError("max_connections must be > 0")
        if self.max_tutorial_engines < 1:
            raise ValueError("max_tutorial_engines must be >= 1")
        if self.outbound_queue_size <= 0:
            raise ValueError("outbound_queue_size must be > 0")
        if not (1 <= self.append_high_watermark <= self.append_queue_capacity):
            raise ValueError("append_high_watermark must be in 1..append_queue_capacity")
        if self.checkpoint_every_batches < 1:
            raise ValueError("checkpoint_every_batches must be >= 1")
        if self.reconnect_grace_ms < 0:
            raise ValueError("reconnect_grace_ms must be >= 0")
        if self.expected_data_version is not None and self.expected_data_version < 0:
            raise ValueError("expected_data_version must be >= 0 when explicitly set")
        if self.require_local_auth and self.accounts_tsv_path is None:
            raise ValueError("require_local_auth=True requires accounts_tsv_path to be configured")

    def __repr__(self) -> str:
        parts: list[str] = []
        for field_name in self.__struct_fields__:
            val = getattr(self, field_name)
            if field_name == "admin_token":
                rendered = "'***'" if val else "''"
            else:
                rendered = repr(val)
            parts.append(f"{field_name}={rendered}")
        return f"ServerConfig({', '.join(parts)})"


def load_server_world_bundle(config: ServerConfig) -> ServerWorldBundle:
    """Load and validate server_world.msgpack version headers.

    Trusts the bundle header's ``data_version`` when ``config.expected_data_version``
    is ``None``; enforces strict version equality when explicitly configured.
    """
    raw = config.server_world_path.read_bytes()
    return decode_server_world(raw, expected_data_version=config.expected_data_version)
