"""Golden gameplay regression test schema (for 200-case Phase 2B/2C suite)."""

from __future__ import annotations

import msgspec


class GoldenCase(msgspec.Struct, frozen=True):
    """Single externally sourced gameplay regression test case.

    Every golden case MUST document `source_ref` pointing to ../OneLife/*.cpp,
    ../OneLifeData7/*, or 002.md specifications.
    """

    id: str
    category: str
    input: dict[str, object]
    expected_output: dict[str, object]
    source_ref: str


class GoldenSuite(msgspec.Struct, frozen=True):
    """Versioned collection of GoldenCase fixtures."""

    schema_version: int
    data_version: int
    cases: tuple[GoldenCase, ...]
