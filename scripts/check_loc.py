"""Module line-count review check (400-500 LOC) with optional --strict mode.

Excludes generated code and test fixtures.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

WARN_LINES = 400
TARGET_MAX_LINES = 500

EXCLUDED_PARTS = {
    ".venv",
    ".godot",
    "dist",
    "build",
    "__pycache__",
    "fixtures",
}

EXCLUDED_NAMES = {
    "generated_protocol.gd",
}


def should_scan(path: Path) -> bool:
    if path.suffix not in {".py", ".gd"}:
        return False
    if path.name in EXCLUDED_NAMES or path.name.startswith("generated_"):
        return False
    return not any(part in EXCLUDED_PARTS for part in path.parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check source module line counts")
    parser.add_argument(
        "--strict",
        action="store_true",
        help=f"Exit with code 1 if any scanned file exceeds {TARGET_MAX_LINES} lines",
    )
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parent.parent
    warnings: list[tuple[int, str]] = []
    for scan_dir in (root / "packages", root / "client", root / "scripts", root / "tests"):
        if not scan_dir.exists():
            continue
        for file_path in sorted(scan_dir.rglob("*")):
            if not file_path.is_file() or not should_scan(file_path):
                continue
            try:
                line_count = len(file_path.read_text(encoding="utf-8").splitlines())
            except (UnicodeDecodeError, OSError) as exc:
                rel = file_path.relative_to(root).as_posix()
                print(f"[check_loc] SKIP({exc.__class__.__name__}): {rel}: {exc}", file=sys.stderr)
                continue
            if line_count > WARN_LINES:
                rel = file_path.relative_to(root).as_posix()
                warnings.append((line_count, rel))

    if not warnings:
        print(f"[check_loc] OK: all scanned source files are <= {WARN_LINES} lines.")
        return 0

    exceeded_max = False
    for count, rel in warnings:
        if count > TARGET_MAX_LINES:
            exceeded_max = True
            severity = "REVIEW_REQUIRED(>500)"
        else:
            severity = "WARN(>400)"
        print(f"[check_loc] {severity}: {rel} has {count} lines", file=sys.stderr)

    if args.strict and exceeded_max:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
