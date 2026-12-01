"""Non-blocking CI check for module line-count review threshold (400-500 LOC).

Excludes generated code and test fixtures. Emits warnings without failing CI.
"""

from __future__ import annotations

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


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    warnings: list[tuple[int, str]] = []
    for scan_dir in (root / "packages", root / "client", root / "scripts"):
        if not scan_dir.exists():
            continue
        for file_path in sorted(scan_dir.rglob("*")):
            if not file_path.is_file() or not should_scan(file_path):
                continue
            line_count = len(file_path.read_text(encoding="utf-8").splitlines())
            if line_count > WARN_LINES:
                rel = file_path.relative_to(root).as_posix()
                warnings.append((line_count, rel))

    if not warnings:
        print(f"[check_loc] OK: all scanned source files are <= {WARN_LINES} lines.")
        return 0

    for count, rel in warnings:
        severity = "REVIEW_REQUIRED(>500)" if count > TARGET_MAX_LINES else "WARN(>400)"
        print(f"[check_loc] {severity}: {rel} has {count} lines", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
