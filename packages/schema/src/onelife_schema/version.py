"""Schema versioning, error types, and cross-language numeric bounds."""

from __future__ import annotations

import math
from typing import cast

ASSET_SCHEMA_VERSION: int = 1
SERVER_WORLD_SCHEMA_VERSION: int = 1
CLIENT_CATALOG_SCHEMA_VERSION: int = 1
CLIENT_ANIMATIONS_SCHEMA_VERSION: int = 1
ANIM_TRACK_SCHEMA_VERSION: int = 1
PROTOCOL_VERSION: int = 442

INT64_MIN: int = -(1 << 63)
INT64_MAX: int = (1 << 63) - 1


class SchemaVersionError(ValueError):
    """Raised when a compiled bundle schema/data version does not match expectations."""


class InheritanceCycleError(ValueError):
    """Raised when dummy object parent_id inheritance forms a cycle."""


class MissingParentError(KeyError):
    """Raised when a dummy object references a non-existent parent_id."""


def assert_int64(value: int, field_name: str = "value") -> int:
    """Validate that an integer fits in signed 64-bit two's complement range."""
    if not (INT64_MIN <= value <= INT64_MAX):
        raise ValueError(f"{field_name}={value} exceeds signed int64 range")
    return value


def assert_finite_float64(value: float, field_name: str = "value") -> float:
    """Validate that a floating-point value is finite IEEE-754 float64."""
    if not math.isfinite(value):
        raise ValueError(f"{field_name}={value} is not finite IEEE-754 float64")
    return value


def assert_int64_recursive(obj: object, path: str = "root") -> None:
    """Recursively verify all ints in a msgspec Struct/collection fit signed int64."""
    if isinstance(obj, bool):
        return
    if isinstance(obj, int):
        assert_int64(obj, path)
        return
    if isinstance(obj, float):
        assert_finite_float64(obj, path)
        return
    if isinstance(obj, (list, tuple)):
        seq = cast(list[object] | tuple[object, ...], obj)
        for idx, item in enumerate(seq):
            assert_int64_recursive(item, f"{path}[{idx}]")
        return
    if isinstance(obj, dict):
        mapping = cast(dict[object, object], obj)
        for k, v in mapping.items():
            assert_int64_recursive(k, f"{path}.key")
            assert_int64_recursive(v, f"{path}[{k!r}]")
        return
    struct_fields = cast(tuple[str, ...] | None, getattr(obj, "__struct_fields__", None))
    if struct_fields is not None:
        for field in struct_fields:
            field_val = cast(object, getattr(obj, field))
            assert_int64_recursive(field_val, f"{path}.{field}")
