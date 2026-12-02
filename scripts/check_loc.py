"""Module line-count review check (.gd <= 400, .py <= 500) & GDScript `:=` scanner.

Excludes generated code and test fixtures.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

WARN_LINES = 400
MAX_LINES_BY_SUFFIX: dict[str, int] = {".gd": 400, ".py": 500}
_GDSCRIPT_WALRUS_RE = re.compile(r":=")
_GD_STRING_RE = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')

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


def _strip_gd_comment_and_strings(line: str) -> str:
    no_str = _GD_STRING_RE.sub('""', line)
    return no_str.split("#", 1)[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check module line counts and GDScript rules")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 if any scanned file exceeds max lines or uses banned `:=` in .gd",
    )
    args = parser.parse_args(argv)

    root = Path(__file__).resolve().parent.parent
    warnings: list[tuple[int, int, str]] = []
    syntax_violations: list[tuple[str, int, str]] = []
    for scan_dir in (root / "packages", root / "client", root / "scripts", root / "tests"):
        if not scan_dir.exists():
            continue
        for file_path in sorted(scan_dir.rglob("*")):
            if not file_path.is_file() or not should_scan(file_path):
                continue
            try:
                lines = file_path.read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, OSError) as exc:
                rel = file_path.relative_to(root).as_posix()
                print(f"[check_loc] SKIP({exc.__class__.__name__}): {rel}: {exc}", file=sys.stderr)
                continue
            rel = file_path.relative_to(root).as_posix()
            max_lines = MAX_LINES_BY_SUFFIX.get(file_path.suffix, 500)
            if len(lines) > WARN_LINES:
                warnings.append((len(lines), max_lines, rel))
            if file_path.suffix == ".gd":
                for idx, raw_line in enumerate(lines, start=1):
                    if _GDSCRIPT_WALRUS_RE.search(_strip_gd_comment_and_strings(raw_line)):
                        syntax_violations.append((rel, idx, raw_line.strip()))

    exceeded_max = False
    for count, max_lines, rel in warnings:
        if count > max_lines:
            exceeded_max = True
            severity = f"REVIEW_REQUIRED(>{max_lines})"
        else:
            severity = f"WARN(>{WARN_LINES})"
        print(f"[check_loc] {severity}: {rel} has {count} lines", file=sys.stderr)

    for rel, idx, snippet in syntax_violations:
        print(f"[check_loc] FORBIDDEN_SYNTAX(:=): {rel}:{idx}: {snippet}", file=sys.stderr)

    if not warnings and not syntax_violations:
        print(f"[check_loc] OK: all scanned source files are <= {WARN_LINES} lines and clean.")
        return 0

    if args.strict and (exceeded_max or syntax_violations):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
