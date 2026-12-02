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
DEFAULT_DATA_VERSION: int = 441

INT64_MIN: int = -(1 << 63)
INT64_MAX: int = (1 << 63) - 1
MAX_RECURSION_DEPTH: int = 64


class SchemaVersionError(ValueError):
    """Raised when a compiled bundle schema/data version does not match expectations."""


class BundleCorruptError(ValueError):
    """Raised when a compiled bundle is corrupt, oversized, or violates integrity bounds."""


class InheritanceCycleError(ValueError):
    """Raised when dummy object parent_id inheritance forms a cycle."""


class MissingParentError(KeyError):
    """Raised when a dummy object references a non-existent parent_id."""


def assert_int64(value: int, field_name: str = "value") -> int:
    """Validate that an integer (excluding bool) fits in signed 64-bit two's complement range."""
    if isinstance(value, bool) or not isinstance(value, int):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValueError(f"{field_name}={value!r} must be an int (not bool)")
    if not (INT64_MIN <= value <= INT64_MAX):
        raise ValueError(f"{field_name}={value} exceeds signed int64 range")
    return value


def assert_finite_float64(value: float, field_name: str = "value") -> float:
    """Validate that a floating-point value is finite IEEE-754 float64."""
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))  # pyright: ignore[reportUnnecessaryIsInstance]
        or not math.isfinite(value)
    ):
        raise ValueError(f"{field_name}={value!r} is not finite IEEE-754 float64")
    return float(value)


def assert_int64_recursive(
    obj: object,
    path: str = "root",
    *,
    max_depth: int = MAX_RECURSION_DEPTH,
    _depth: int = 0,
    _active_ids: set[int] | None = None,
) -> None:
    """Recursively verify all ints/floats in a msgspec Struct or collection fit wire bounds."""
    if _depth > max_depth:
        raise ValueError(f"{path}: recursion depth exceeded {max_depth}")
    if isinstance(obj, bool):
        return
    if isinstance(obj, int):
        assert_int64(obj, path)
        return
    if isinstance(obj, float):
        assert_finite_float64(obj, path)
        return

    active: set[int] = _active_ids if _active_ids is not None else set()
    obj_id = id(obj)

    if isinstance(obj, (list, tuple, set, frozenset)):
        if obj_id in active:
            raise ValueError(f"{path}: cyclic reference detected")
        active.add(obj_id)
        try:
            seq = cast(
                list[object] | tuple[object, ...] | set[object] | frozenset[object],
                obj,
            )
            for idx, item in enumerate(seq):
                assert_int64_recursive(
                    item,
                    f"{path}[{idx}]",
                    max_depth=max_depth,
                    _depth=_depth + 1,
                    _active_ids=active,
                )
        finally:
            active.discard(obj_id)
        return

    if isinstance(obj, dict):
        if obj_id in active:
            raise ValueError(f"{path}: cyclic reference detected")
        active.add(obj_id)
        try:
            mapping = cast(dict[object, object], obj)
            for k, v in mapping.items():
                assert_int64_recursive(
                    k,
                    f"{path}.key",
                    max_depth=max_depth,
                    _depth=_depth + 1,
                    _active_ids=active,
                )
                assert_int64_recursive(
                    v,
                    f"{path}[{k!r}]",
                    max_depth=max_depth,
                    _depth=_depth + 1,
                    _active_ids=active,
                )
        finally:
            active.discard(obj_id)
        return

    struct_fields = cast(tuple[str, ...] | None, getattr(obj, "__struct_fields__", None))
    if struct_fields is not None:
        if obj_id in active:
            raise ValueError(f"{path}: cyclic reference detected")
        active.add(obj_id)
        try:
            for field in struct_fields:
                field_val = cast(object, getattr(obj, field))
                assert_int64_recursive(
                    field_val,
                    f"{path}.{field}",
                    max_depth=max_depth,
                    _depth=_depth + 1,
                    _active_ids=active,
                )
        finally:
            active.discard(obj_id)
