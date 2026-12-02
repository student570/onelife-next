"""Structured logging setup using structlog with sensitive field redaction."""

from __future__ import annotations

import logging
from collections.abc import MutableMapping
from typing import Any, cast

import structlog

_SENSITIVE_EXACT_KEYS: frozenset[str] = frozenset(
    {
        "key",
        "pure_key",
        "token",
        "admin_token",
        "x-internal-token",
        "secret",
        "secret_access_key",
        "access_key_id",
        "password",
        "passwd",
        "authorization",
        "cookie",
        "set-cookie",
        "api_key",
    }
)
_SENSITIVE_SUBSTRINGS: tuple[str, ...] = (
    "secret",
    "password",
    "passwd",
    "token",
    "authorization",
    "pure_key",
    "api_key",
)


def _is_sensitive_key(key: str) -> bool:
    low = key.lower()
    if low in _SENSITIVE_EXACT_KEYS:
        return True
    return any(sub in low for sub in _SENSITIVE_SUBSTRINGS)


def _redact_value(value: object, *, _depth: int = 0) -> object:
    if _depth >= 16:
        if isinstance(value, (dict, list, tuple)):
            return "<max_depth_redacted>"
        return value
    if isinstance(value, dict):
        raw_dict = cast(dict[object, object], value)
        return {
            k: "***"
            if (
                (isinstance(k, str) and _is_sensitive_key(k))
                or (isinstance(k, bytes) and _is_sensitive_key(k.decode("latin-1")))
            )
            else _redact_value(v, _depth=_depth + 1)
            for k, v in raw_dict.items()
        }
    if isinstance(value, list):
        raw_list = cast(list[object], value)
        return [_redact_value(item, _depth=_depth + 1) for item in raw_list]
    if isinstance(value, tuple):
        raw_tuple = cast(tuple[object, ...], value)
        return tuple(_redact_value(item, _depth=_depth + 1) for item in raw_tuple)
    return value


def _redact_sensitive(
    _logger: Any,
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    for key in list(event_dict.keys()):
        if _is_sensitive_key(key):
            event_dict[key] = "***"
        else:
            val: object = event_dict[key]
            event_dict[key] = _redact_value(val)
    return event_dict


def configure_logging(*, level: int = logging.INFO) -> None:
    """Configure structlog JSON logging and bridge stdlib logging once for the server process."""
    shared_processors: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _redact_sensitive,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    structlog.reset_defaults()
    structlog.configure(
        processors=[
            *shared_processors,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
    )
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)


def get_logger(name: str) -> structlog.BoundLogger:
    """Return a bound structlog logger."""
    return cast(structlog.BoundLogger, structlog.get_logger(service=name))
